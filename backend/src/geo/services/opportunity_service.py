"""按问题算「值不值得先投一篇」的机会分。

只用已有样本能算出来的三件事，不做语义推断：

1. **gap**：本品牌在这题上没被提及的比例。越大越值得投——已经次次被提的问题不需要再写。
2. **competitor_rate**：这题里出现竞品的答案占比。AI 已经在给品牌答案，说明位置存在；
   竞品也 0 的问题，多半是问法不带品牌意图（「怎么写起诉状」），投内容也换不来提及。
3. **publishable**：引用里来自「我们已接入的发布平台」的比例。比例高说明这题的信源池
   本来就收我们能发的站，发进去才可能被引；全是裁判文书和百科的题，发公众号没用。

三项加权，权重写死在 ``OPPORTUNITY_WEIGHTS``。**这不是效果预测**，是排序依据：
它回答「先写哪一篇」，不回答「写了会不会涨」。

口径修订（2026-11-27）：
- **不可投降后**：引用池里没有可发平台 = 发进去没人引，feasible=False、排序降到
  可投项之后。分数照算（全给 None 会让机会页全是「—」、失去排序参考价值），
  但「不可投」标记 + next_action 明确指出别投，杜绝「排最前却建议别投」。
- **样本不足不给分**：1 条样本算出的分比 3 条还高，是误导，统一不显示。
- **未配竞品不白扣 25%**：没配竞品时把 competitor 权重按 gap:publishable 原比例
  分摊（总分仍归一），并在 reasons 说明「竞品率不代表真实在场」。
- 排序：可投 ok → 可投但样本不足 → 不可投 → 无样本；同档按分数、竞品在场率。
"""

from __future__ import annotations

import sqlite3

from geo.repositories import config_repository as config_repo
from geo.repositories import opportunity_repository as opp_repo
from geo.repositories import sqlite_repository as repo
from geo.settings import settings

# 分数权重。改这里要同时改 docs 里的口径说明，否则前端展示的公式会和实现不一致。
OPPORTUNITY_WEIGHTS = {"gap": 0.4, "competitor": 0.25, "publishable": 0.35}

# 已接入发布适配器的平台（backend/src/geo/publishers/）。
# 域名里出现这些词就算「发得进去」——zhuanlan.zhihu.com、mp.weixin.qq.com、
# www.sohu.com/a/xxx 都能命中；wechat 与 weixin 视为同一个。
PUBLISHABLE_PLATFORMS = {
    "zhihu": "知乎",
    "weixin": "公众号",
    "sohu": "搜狐",
    "toutiao": "头条",
    "douyin": "抖音",
    "xiaohongshu": "小红书",
}
_PLATFORM_LABELS = frozenset(PUBLISHABLE_PLATFORMS)


def platform_of(domain: str) -> str | None:
    """域名归到已接入平台；归不上返回 None。

    按标签匹配而不是 `endswith('zhihu.com')`：演示库和测试库里的域名是
    `zhihu.example.com` 这种占位，真实库里是 `zhuanlan.zhihu.com`，两种都该认出来。
    标签直接等于平台 key 才算（`mp.weixin.qq.com` 命中 weixin），不做同义词映射——
    多一条映射就多一条没人验证的分支。
    """
    host = (domain or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return None
    for label in host.split("."):
        if label in _PLATFORM_LABELS:
            return label
    return None


def _rate(numerator: int, denominator: int) -> float | None:
    if not denominator:
        return None
    return round(numerator / denominator, 4)


def _score(
    gap: float,
    competitor_rate: float | None,
    publishable_share: float | None,
    *,
    competitors_configured: bool = True,
) -> float:
    """三因子加权。竞品未配置时，把它的权重按比例分给 gap 和 publishable。

    「没配竞品」和「配了竞品但没出现」是两回事：前者不该拿 0 分白白扣掉 25%，
    后者才是真的「位置不存在」。未配置时把 0.25 按 gap:publishable 原比例
    （0.4:0.35）摊进去，权重总和仍是 1，分数仍可解释。
    """
    w_gap, w_comp, w_pub = (
        OPPORTUNITY_WEIGHTS["gap"],
        OPPORTUNITY_WEIGHTS["competitor"],
        OPPORTUNITY_WEIGHTS["publishable"],
    )
    if not competitors_configured:
        share = w_gap + w_pub
        w_gap += w_comp * w_gap / share
        w_pub += w_comp * w_pub / share
        w_comp = 0.0
    return round(
        100
        * (
            w_gap * gap
            + w_comp * (competitor_rate or 0.0)
            + w_pub * (publishable_share or 0.0)
        ),
        1,
    )


def _next_action(
    *, samples: int, own_rate: float | None, competitor_rate: float | None, publishable: int
) -> str:
    floor = settings.min_samples
    if samples == 0:
        return "该问题本期没有样本，先补采样再谈机会"
    if samples < floor:
        return f"样本 {samples} 条，低于 {floor} 条，先补样本"
    if not publishable:
        return "引用池里没有可发布平台，发公众号/知乎进去也没人引，先换渠道或换问法"
    if own_rate == 0 and (competitor_rate or 0) > 0:
        return "AI 已经在给品牌答案但没提我们——最适合先投一篇"
    if own_rate == 0:
        return "AI 对这题基本不给品牌答案，投内容前先确认问法带不带品牌意图"
    if (own_rate or 0) >= 0.5:
        return "已被稳定提及，优先级低"
    if (own_rate or 0) < 0.3:
        return "提及率偏低，优先补一篇"
    return "有提升空间，可排期"


def build_opportunities(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    *,
    limit: int | None = None,
    client: str | None = None,
) -> dict:
    rows = repo.question_performance_rows(conn, tracker_id, start, end, client)
    competitors = opp_repo.competitor_rows(conn, tracker_id, start, end, client)
    domain_rows = opp_repo.citation_domain_rows(conn, tracker_id, start, end, client)
    # 是否配置过竞品：没配的话 competitor_rate=0 不代表「竞品不在场」，只是没得比。
    # 不区分会造成 25% 权重被「未配置」悄悄当成「真不在场」，把问题排得比实际更该投。
    competitors_configured = bool(config_repo.list_competitors(conn, tracker_id).get("items"))

    # 引用按问题聚合：总数、可发布平台条数、各平台明细
    citations: dict[str, dict] = {}
    for row in domain_rows:
        slot = citations.setdefault(row["question_id"], {"total": 0, "by_platform": {}})
        slot["total"] += row["n"]
        key = platform_of(row["domain"])
        if key:
            slot["by_platform"][key] = slot["by_platform"].get(key, 0) + row["n"]

    items: list[dict] = []
    for row in rows:
        question_id = row["question_id"]
        samples = int(row["samples"] or 0)
        mentions = int(row["mentions"] or 0)
        own_rate = _rate(mentions, samples)

        competitor = competitors.get(question_id, {"answers": 0, "mentions": 0})
        competitor_rate = _rate(competitor["answers"], samples)

        cite = citations.get(question_id, {"total": 0, "by_platform": {}})
        publishable = sum(cite["by_platform"].values())
        publishable_share = _rate(publishable, cite["total"])

        gap = None if own_rate is None else round(1 - own_rate, 4)

        if samples == 0:
            status = "no_samples"
        elif samples < settings.min_samples:
            status = "insufficient_samples"
        else:
            status = "ok"

        # 样本不足时分数不可信（1 条样本算出的 100 分 > 3 条样本的 40 分，纯属误导），
        # 统一不显示分数（None），与 no_samples 一致。排序仍按 status 降级，逻辑不变。
        # 样本够才算分——避免用户拿一个基于 1 条样本的高分去决定先写哪篇。
        # 可执行性：引用池里没有可发平台 = 发进去也没人引，不该投。
        # 处理：score 照算（保留排序信息，避免全页都是「—」失去参考价值），
        # 但 feasible=False 让它排到可投项之后，并配「不可投」标记 + next_action 说明。
        # 样本不足则真的算不了，score 置 None。
        feasible = publishable > 0
        score = (
            None
            if status != "ok" or gap is None
            else _score(
                gap, competitor_rate, publishable_share,
                competitors_configured=competitors_configured,
            )
        )

        reasons = [
            f"本品牌 {mentions}/{samples} 条提及"
            + ("" if own_rate is None else f"（{own_rate * 100:.1f}%）"),
            f"竞品出现在 {competitor['answers']}/{samples} 条答案里"
            + ("" if competitor_rate is None else f"（{competitor_rate * 100:.1f}%）"),
        ]
        if not competitors_configured:
            reasons.append("该对象未配置竞品，竞品率不代表真实在场——先在监控配置里补竞品名单")
        if cite["total"]:
            detail = "、".join(
                f"{PUBLISHABLE_PLATFORMS[key]} {count}"
                for key, count in sorted(cite["by_platform"].items(), key=lambda kv: -kv[1])
            )
            reasons.append(
                f"引用里 {publishable}/{cite['total']} 条来自可发布平台"
                + (f"（{publishable_share * 100:.1f}%）：{detail}" if detail else "（0%）")
                + ("；可发占比偏低，发进去被引的机会有限" if 0 < (publishable_share or 0) < 0.2 else "")
            )
        else:
            reasons.append("该问题本期没有引用数据，判断不了发进去有没有人引")

        items.append(
            {
                "question_id": question_id,
                "text": row["question_text"],
                "tier": row["tier"],
                "status": status,
                "samples": samples,
                "mentions": mentions,
                "own_rate": own_rate,
                "competitor_answers": competitor["answers"],
                "competitor_rate": competitor_rate,
                "competitors_configured": competitors_configured,
                "citations": cite["total"],
                "publishable_citations": publishable,
                "publishable_share": publishable_share,
                "gap": gap,
                "feasible": feasible,
                "score": score,
                "next_action": _next_action(
                    samples=samples,
                    own_rate=own_rate,
                    competitor_rate=competitor_rate,
                    publishable=publishable,
                ),
                "reasons": reasons,
            }
        )

    # 排序优先级（用户要「先写哪一篇」，可投是硬前提）：
    # 1. 可投且分数高的（status=ok + feasible）
    # 2. 可投但样本不足（数据不够，先补）
    # 3. 不可投（引用池没有可发平台，发进去没人引——先解决渠道，不是写稿问题）
    # 4. 无样本
    # 同档内分数高者在前，分数相同按竞品在场率——位置存在的证据比什么都强。
    def rank(item):
        if item["status"] == "no_samples":
            return 3
        if not item["feasible"]:
            return 2
        if item["status"] == "insufficient_samples":
            return 1
        return 0

    items.sort(
        key=lambda item: (
            rank(item),
            -(item["score"] if item["score"] is not None else -1),
            -(item["competitor_rate"] or 0),
        )
    )
    if limit is not None:
        items = items[:limit]

    return {
        "metric_version": settings.metric_version,
        "period": {"from": start, "to": end},
        "weights": dict(OPPORTUNITY_WEIGHTS),
        "min_samples": settings.min_samples,
        "publishable_platforms": [
            {"key": key, "name": name} for key, name in PUBLISHABLE_PLATFORMS.items()
        ],
        "items": items,
        "notes": [
            "机会分只用于排序「先写哪一篇」，不是效果预测，也不构成因果结论",
            "可发布平台按域名判定，来自已接入的渠道适配器；域名判不出来的一律不算",
            "无发布平台（发进去没人引）的题标记「不可投」并排在可投项之后（分数照算仅供排序参考）；样本不足显示「—」表示算不了",
            "未配置竞品的对象，竞品率不代表真实在场，其权重按比例分摊给差距与可发性，避免白白扣分",
        ],
    }
