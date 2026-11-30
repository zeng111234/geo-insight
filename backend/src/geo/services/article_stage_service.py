"""文章六阶段流水线的读写与推进（E3）。

不自己 commit：调用方可能要在同一事务里写文章正文和阶段状态。
「完成当前阶段」与「设为下一阶段 active」必须在同一事务里，
否则中途失败会留下两个 active 或一个都没有。
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone

from geo.domain import article_stage as stages

# 本地时区口径：阶段时间给人看，不用 UTC
_TZ = timezone(timedelta(hours=8))


class StageError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(_TZ).isoformat(timespec="seconds")


def ensure_stages(conn: sqlite3.Connection, article_id: str, now: str | None = None) -> None:
    """文章若没有阶段行（迁移之后新建的），补齐六行。幂等。"""
    exists = conn.execute(
        "SELECT 1 FROM article_stage WHERE article_id = ? LIMIT 1", (article_id,)
    ).fetchone()
    if exists:
        return
    stamp = now or _now()
    for key, _ in stages.STAGES:
        conn.execute(
            """INSERT OR IGNORE INTO article_stage(article_id, stage, status, updated_at)
               VALUES (?, ?, ?, ?)""",
            (article_id, key, stages.initial_status("draft", key), stamp),
        )


def get_stages(conn: sqlite3.Connection, article_id: str) -> dict:
    """返回六阶段状态；缺行时按文章状态补出初始态（不改数据库，只是读时兜住）。

    为什么缺行要补出 active 而不是全 pending：演示库/历史库里直接 INSERT 的文章
    没有阶段行，若一律回 pending，`current` 就是 None，界面步骤条没有任何高亮，
    用户看不出该从哪一步开始。`initial_status` 已定义正确口径（未发布=第一步
    active，已发布=全 done），这里必须用它兜住，否则「读时兜底」等于没兜。
    """
    rows = {
        r["stage"]: dict(r)
        for r in conn.execute(
            "SELECT stage, status, updated_at FROM article_stage WHERE article_id = ?",
            (article_id,),
        ).fetchall()
    }
    article_status = _article_status(conn, article_id)
    items = []
    for key, label in stages.STAGES:
        row = rows.get(key)
        if row and row["status"] in stages.VALID_STATUSES:
            status = row["status"]
        else:
            status = stages.initial_status(article_status, key)
        items.append(
            {
                "key": key,
                "label": label,
                "status": status,
                "updated_at": row["updated_at"] if row else None,
            }
        )
    current = next((x["key"] for x in items if x["status"] == stages.ACTIVE), None)
    return {
        "items": items,
        "current": current,
        "completed": sum(1 for x in items if x["status"] == stages.DONE),
        "total": len(items),
    }


def _article_status(conn: sqlite3.Connection, article_id: str) -> str:
    """文章状态；查不到按 draft 处理（新建文章走的就是这条路）。"""
    try:
        row = conn.execute(
            "SELECT status FROM article WHERE id = ?", (article_id,)
        ).fetchone()
    except sqlite3.OperationalError:
        return "draft"
    return (row["status"] if row else "draft") or "draft"


def set_current(conn: sqlite3.Connection, article_id: str, stage_key: str) -> dict:
    """把某阶段设为当前（active），其余阶段不改动 done 状态。

    只允许把「未 done」的阶段设为 active：已经做完的阶段要回退，得显式重开，
    不能靠点一下步骤条就把历史状态抹掉。往回跳到 pending 阶段是允许的
    （审核打回时确实要回头），但目标阶段若是 done 就拒绝。
    """
    if not stages.is_known_stage(stage_key):
        raise StageError("UNKNOWN_STAGE", f"未知阶段：{stage_key}")
    ensure_stages(conn, article_id)
    rows = {
        r["stage"]: r["status"]
        for r in conn.execute(
            "SELECT stage, status FROM article_stage WHERE article_id = ?", (article_id,)
        ).fetchall()
    }
    if rows.get(stage_key) == stages.DONE:
        raise StageError("STAGE_DONE", "这个阶段已完成，不能退回")
    if rows.get(stage_key) == stages.ACTIVE:
        return get_stages(conn, article_id)

    # 先把旧的 active 降回 pending。不能降级为 done——没完成就别标完成。
    conn.execute(
        "UPDATE article_stage SET status = ?, updated_at = ? "
        "WHERE article_id = ? AND status = ?",
        (stages.PENDING, _now(), article_id, stages.ACTIVE),
    )
    conn.execute(
        "UPDATE article_stage SET status = ?, updated_at = ? "
        "WHERE article_id = ? AND stage = ?",
        (stages.ACTIVE, _now(), article_id, stage_key),
    )
    return get_stages(conn, article_id)


def complete_current(conn: sqlite3.Connection, article_id: str) -> dict:
    """完成当前阶段，并推进到下一阶段。最后一阶段完成后没有 current。"""
    # 自建阶段行：历史文章或绕过 create_article 入口进来的文章都可能没有，
    # 读到空状态就报错会让流水线在最常见的情况下卡死。
    ensure_stages(conn, article_id)
    current = get_stages(conn, article_id)["current"]
    if current is None:
        raise StageError("NO_CURRENT", "没有进行中的阶段")
    nxt = stages.next_stage(current)
    stamp = _now()
    conn.execute(
        "UPDATE article_stage SET status = ?, updated_at = ? "
        "WHERE article_id = ? AND stage = ?",
        (stages.DONE, stamp, article_id, current),
    )
    if nxt:
        # 下一阶段若是 done（审核打回后重走），重置为 active——否则没有
        # 进行中的阶段，流水线会卡死。updated_at 记下这次重走的时间，
        # 「曾经做完」的事实仍在流水线的推进记录里，不会凭空消失。
        conn.execute(
            "UPDATE article_stage SET status = ?, updated_at = ? "
            "WHERE article_id = ? AND stage = ?",
            (stages.ACTIVE, stamp, article_id, nxt),
        )
    return get_stages(conn, article_id)


def stage_warnings(conn: sqlite3.Connection, article_id: str, stage_key: str) -> list[str]:
    """检查某阶段是否「看起来还没做完」，返回给人看的提醒。

    这是**软门槛**：只返回提醒文本，不阻止推进。理由——
    - 自用系统的六阶段是自律工具，不是安全边界；
    - 硬门槛会在赶时间时挡住自己（想跳过审核直接发就被拦住），反而碍事；
    - 但完全不提醒又会让「六阶段全绿」变成点六下的形式主义。

    所以：点了「完成本阶段」时把这些话摆给用户看，他确认要继续就继续。
    """
    warnings: list[str] = []
    article = _article_row(conn, article_id)
    status = (article["status"] if article else "draft") or "draft"

    if stage_key == stages.RESEARCH:
        # 信源研究：至少引用过一条信源，否则这篇没有素材根基。
        cites = conn.execute(
            """SELECT COUNT(*) FROM citation c
               JOIN answer a ON a.id = c.answer_id
               WHERE a.tracker_id = ? AND c.url IS NOT NULL AND c.url != ''""",
            (article["tracker_id"] if article else "",),
        ).fetchone()[0]
        if not cites:
            warnings.append("该客户还没有任何引用信源，这篇没有可核验的素材根基")

    elif stage_key == stages.EVIDENCE:
        # 事实与证据：最该看的一步——待核实的事实一条都还没处理。
        row = conn.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN verdict = 'pending' THEN 1 ELSE 0 END) AS pend
               FROM article_fact WHERE article_id = ?""",
            (article_id,),
        ).fetchone()
        total, pend = (row["total"] or 0), (row["pend"] or 0)
        if total == 0:
            warnings.append("这篇文章还没有任何事实条目，无法核对依据")
        elif pend:
            warnings.append(f"还有 {pend} 条事实处于「待核实」，未确认也未驳回")

    elif stage_key == stages.DRAFT:
        # 正文编辑：标题或正文为空等于没写。
        if not (article["title"] or "").strip():
            warnings.append("文章标题为空")
        if not (article["body"] or "").strip():
            warnings.append("正文为空")

    elif stage_key == stages.REVIEW:
        # 质量审核：正文里的绝对化表述没清掉就发布，是合规风险。
        body = (article["body"] or "") if article else ""
        hits = [w for w in _RISK_WORDS if w in body]
        if hits:
            warnings.append("正文仍有绝对化表述：" + "、".join(hits))

    elif stage_key == stages.CHANNEL:
        # 渠道稿：没选渠道就没法发。
        pubs = conn.execute(
            "SELECT COUNT(*) FROM publication WHERE article_id = ?", (article_id,)
        ).fetchone()[0]
        if not pubs:
            warnings.append("还没有为这篇文章选择任何发布渠道")

    elif stage_key == stages.PUBLISH:
        # 发布：最关键的一步——没有成功记录就不该标「已发布」。
        ok = conn.execute(
            """SELECT COUNT(*) FROM publication
               WHERE article_id = ? AND status IN ('published', 'draft_saved')""",
            (article_id,),
        ).fetchone()[0]
        if not ok:
            warnings.append("还没有任何渠道发布成功（published / draft_saved），此时标完成与事实不符")
        if status != "published":
            warnings.append("文章状态还不是「已发布」")

    return warnings


# 与前端 checkCompliance 保持同一份词表口径：这些词在律师业务里属违规表述。
_RISK_WORDS = ("保证胜诉", "百分百", "包赢", "最低价", "全网最便宜", "稳赚")


def _article_row(conn: sqlite3.Connection, article_id: str) -> sqlite3.Row | None:
    """取文章的标题/正文/状态/对象，供阶段检查用。查不到返回 None。"""
    try:
        return conn.execute(
            "SELECT id, tracker_id, title, body, status FROM article WHERE id = ?",
            (article_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None


# ---------- 正文 vs 事实清单的交叉检查 ----------
#
# 为什么需要：事实核实原来纯粹是人工眼力活——系统不告诉你「正文里哪句话在
# 事实清单里找不到依据」。而 AI 编造的内容恰恰是那些「读起来很顺、但清单里
# 没有对应条目」的句子。这个检查把两者对齐，把可疑句子挑出来给人看。
#
# 为什么不用 AI：纯文本匹配零成本、可预测、可测试；用 LLM 判「这句话有没有
# 依据」既费钱又引入不确定性，而且这一步本来就该由人下判断，工具只负责缩小范围。

# 拆句：中文标点 + 换行。保留小标题与清单项（它们也承载事实）。
_SENT_SPLIT = re.compile(r"[。！？；\n]+")
# 判定「这句话是否在讲事实」：含具体数字、金额、时间跨度、资质等硬信息才值得核对。
# 纯观点句（「真正能当场验证的，是另外三件事」）和小标题不该被标出来——
# 提醒太多等于没提醒。
#
# 除了数字类信号，还要认「断言型」表述：像「团队只做刑事案件」「按阶段固定收费」
# 这类不含数字、但陈述了可核实事实的句子，同样需要核对依据。
_FACTUAL_HINTS = re.compile(
    r"\d+|[一二三四五六七八九十百千两]+(?:年|个月|天|次|件|人|家|条|位|份|阶段)"
    r"|元|万元|%|成立|注册|资质|认证|执业|胜诉|退费|计费|收费标准|多少钱"
    r"|只做|专做|专注|主营|位于|隶属于|属于|包含|包括|分为|采用|提供|支持"
)

# 纯观点/过渡句的强信号：命中这些就跳过，即使句中有数字。
# 例：「三件事」「三个阶段」里的数字是计数，不是可核对的事实。
_OPINION_HINTS = re.compile(
    r"^(?:真正|其实|当然|因此|所以|但是|不过|另外|总之|换句话说|也就是说)"
    r"|值得|应该|必须|建议|不妨|最好|恐怕|未必|不一定"
)
# 匹配用的停用词：这些字在中文里太常见，参与相似度会拉高无关句子的分数。
_STOP = set("的了是在和与或及等这那有为以对其之也就都而但很更最我你他她它个些什么怎样如何可以需要应该")

_MIN_OVERLAP = 0.34  # 句子关键词重合度阈值：低于它算「清单里没有依据」
# 双向门槛：句子得有相当比例被事实覆盖（不是只共享一两个通用词），
# 同时事实本身也要被句子用到（否则只是沾边）。
_MIN_SENT_COVERAGE = 0.30
_MIN_CLAIM_COVERAGE = 0.50


def _bigrams(text: str) -> set[str]:
    """取中文二元组作为特征。中文没有空格，二元组比单字更能表达词。"""
    clean = re.sub(r"[^\u4e00-\u9fff0-9a-zA-Z]", "", text or "")
    return {clean[i:i + 2] for i in range(len(clean) - 1)}


def _overlap(sentence: str, claim: str) -> float:
    """句子与事实条目的相似度：共有二元组 / 句子二元组数。

    用「句子的二元组有多少比例出现在事实里」而不是 Jaccard：
    事实通常比句子短，Jaccard 会被事实的长度拖低，导致本该匹配的判不匹配。
    """
    a, b = _bigrams(sentence), _bigrams(claim)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a)


def _claim_coverage(sentence: str, claim: str) -> float:
    """事实条目有多少比例被这句话覆盖。

    长句里嵌了多条事实时（「团队只做刑事案件，首次沟通会给出书面辩护思路」），
    单个事实相对整句的占比很小，_overlap 会低到阈值以下、被误判成缺依据。
    这里换一个方向：看这条事实本身是否被句子覆盖了大半——是就说明句子确实
    在用这条事实。
    """
    a, b = _bigrams(sentence), _bigrams(claim)
    if not a or not b:
        return 0.0
    return len(a & b) / len(b)


def _best_fact(sentence: str, facts) -> tuple:
    """找出这句话最可能依据的事实条目，取两种相似度的较大值。

    返回 (fact_row, score)。

    单看任一方向都会被「共享通用词」骗过：正文「团队成立于 2015 年，办了 300 多件
    刑事案件」和事实「团队只做刑事案件」共有「刑事案件」，事实覆盖率很高，
    但前者讲的是年份与件数，后者根本没提——不能算有依据。

    三道门槛：
    1. 句子得有相当比例被事实覆盖（不是只共享通用词）；
    2. 事实本身也要被句子用到（否则只是沾边）；
    3. **数字必须对得上**：正文里的数字若在事实里找不到，直接判定无依据。
       这一条最硬——编造的数字恰恰是 AI 最常犯的错，且最该被人看到。
    """
    sent_nums = _numbers(sentence)
    units = [sentence] + [
        p.strip() for p in re.split(r"[，,、]", sentence) if len(p.strip()) >= 4
    ]
    best, best_score = None, 0.0
    for f in facts:
        # 数字护栏：正文有数字、事实里一个都没有 → 这条事实支撑不了这句。
        if sent_nums and not (sent_nums & _numbers(f["claim"])):
            continue
        claim_cov = max(_claim_coverage(u, f["claim"]) for u in units)
        sent_cov = max(_overlap(u, f["claim"]) for u in units)
        if sent_cov < _MIN_SENT_COVERAGE or claim_cov < _MIN_CLAIM_COVERAGE:
            continue
        score = max(sent_cov, claim_cov)
        if score > best_score:
            best, best_score = f, score
    return best, best_score


_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    """抽出文本里的数字（含中文数字量词前的阿拉伯数字）。用于「数字必须对得上」的护栏。"""
    return set(_NUM_RE.findall(text or ""))


def cross_check(conn: sqlite3.Connection, article_id: str) -> dict:
    """把正文拆句，逐句找事实清单里最接近的条目，挑出没有依据的可疑句。

    返回：
      - sentences: 每个可疑句 {text, best_match, score}（best_match 为 None 表示
        清单里完全没有相关条目；有值但分数低表示「有点像但不足以支撑」）
      - covered / total: 有依据的句子数 / 待核对句子总数
      - rejected_hits: 正文里仍在使用的、已被驳回的事实表述（这些最该改）

    只检查「讲硬信息」的句子，纯观点句不参与——否则通篇都是提醒，等于没提醒。
    """
    article = _article_row(conn, article_id)
    body = (article["body"] or "") if article else ""
    facts = conn.execute(
        "SELECT claim, verdict, source_ref FROM article_fact WHERE article_id = ? "
        "ORDER BY position",
        (article_id,),
    ).fetchall()

    confirmed = [f for f in facts if f["verdict"] == "confirmed"]
    rejected = [f for f in facts if f["verdict"] == "rejected"]

    # 已驳回的事实若仍在正文里出现，是最高优先级的提醒——这条内容已知不实。
    rejected_hits = []
    for f in rejected:
        for sent in _split_sentences(body):
            if _overlap(sent, f["claim"]) >= 0.5:
                rejected_hits.append({"sentence": sent, "claim": f["claim"]})
                break

    suspicious, covered, total = [], 0, 0
    for sent in _split_sentences(body):
        if not _looks_factual(sent):
            continue
        total += 1
        # 已确认的事实优先作为依据；待核实的也算「有对应条目」，但另行标注。
        # best 为 None 表示没有任何事实同时满足双向门槛 = 这句话缺依据。
        best, best_score = _best_fact(sent, facts)
        if best is not None:
            covered += 1
            continue
        # 找出「最接近但不达标」的那条，供人工判断为什么没算有依据。
        near, near_score = None, 0.0
        for f in facts:
            sc = _overlap(sent, f["claim"])
            if sc > near_score:
                near, near_score = f, sc
        best, best_score = near, near_score
        suspicious.append({
            "text": sent,
            "best_match": best["claim"] if best is not None else None,
            "best_verdict": best["verdict"] if best is not None else None,
            "score": round(best_score, 2),
        })

    return {
        "suspicious": suspicious,
        "rejected_hits": rejected_hits,
        "covered": covered,
        "total": total,
        "fact_total": len(facts),
        "confirmed_total": len(confirmed),
    }


def _split_sentences(body: str) -> list[str]:
    """拆句并清掉 markdown 标记，返回值得核对的非空句子。

    小标题（markdown 的 ## 行）整行跳过：它们是结构标记，不承载事实。
    """
    out = []
    for raw in (body or "").split("\n"):
        # 小标题整行不要——「三、收费有没有写进合同」不是待核对的事实陈述。
        if re.match(r"^\s{0,3}#{1,6}\s", raw):
            continue
        for piece in _SENT_SPLIT.split(raw):
            s = piece.strip()
            s = re.sub(r"^[>*\-\s]+", "", s)
            s = s.replace("**", "").replace("`", "")
            s = s.strip()
            if len(s) >= 6:  # 太短的片段（「一、」「问法」）不参与核对
                out.append(s)
    return out


def _looks_factual(sentence: str) -> bool:
    """这句话是否在讲可核对的事实（而非纯观点/过渡/小标题）。

    两个条件都要满足：有硬信息信号，且不是明显的观点句。
    收紧过滤的理由：提醒太多等于没提醒——如果通篇都被标红，人就不看了。
    """
    if _OPINION_HINTS.search(sentence):
        return False
    return bool(_FACTUAL_HINTS.search(sentence))
