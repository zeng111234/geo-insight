"""优化任务的状态机与状态推导（唯一口径）。

## 为什么单独一个模块

和 `domain/article_stage.py` 同一取舍：状态集合是**产品定义**，不是数据库约束。
数据库只存字符串（`022_task_entity.py` 刻意不写 CHECK），加状态不用重建表。
前端读接口下发的状态与标签，不自己写一套字符串常量——否则两处各写一份必然漂移。

## 任务 / 文章 / 发布是三层，不要压成一层

- **任务**＝意图与归口：让哪个问题被提到，谁负责，什么时候要，做到什么程度算成功；
- **文章**＝产物：一个任务可因审核打回产出多版；
- **发布**＝投放：一篇文章可发多个渠道。

`article.status` 只有 draft/review/published 三态，六阶段进度在 `article_stage`。
任务状态从这三者**推导**出来，不让人手工维护第二份真相。

## 推导的两条硬规则

1. **只降级不升级**：数据算出来比人工设定的更靠前时，采用数据的结论——
   文章已经真发出去了，任务就不能还停在「写作中」装作没发生。
   反过来，数据算出来更靠后（比如文章回到草稿）时保留人工值，因为
   「打回重写」是人的判断，不是数据能替的。
2. **结案必须带结论**：没有已发布记录的任务不允许 `closed`。
   「未证明有效」和「根本没做」是两件事，混在一起就没法复盘。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

# ---- 状态词表 -------------------------------------------------------------

TODO = "todo"
WRITING = "writing"
REVIEW = "review"
PUBLISHING = "publishing"
OBSERVING = "observing"
BLOCKED = "blocked"
CLOSED = "closed"
CANCELLED = "cancelled"

# 顺序即看板列顺序。看板是横向滚动，终态放最后。
STATUSES: tuple[tuple[str, str], ...] = (
    (TODO, "待写"),
    (WRITING, "写作中"),
    (REVIEW, "待审"),
    (PUBLISHING, "发布中"),
    (OBSERVING, "观察中"),
    (BLOCKED, "受阻"),
    (CLOSED, "已结案"),
    (CANCELLED, "已取消"),
)
STATUS_KEYS: frozenset[str] = frozenset(key for key, _ in STATUSES)
STATUS_LABELS: dict[str, str] = dict(STATUSES)

# 看板列：除「已取消」外全部状态。已取消不进看板（取消的任务不该长期占一列），
# 但「受阻」必须进——渠道没连是运营最需要一眼看到的事，藏起来等于假装能发。
KANBAN_STATUSES: tuple[str, ...] = tuple(key for key, _ in STATUSES if key != CANCELLED)

TERMINAL = frozenset({CLOSED, CANCELLED})

# 结案结论：与 content_service._verdict 的口径对齐，不另造一套词。
VERDICT_PROVED = "proved"
VERDICT_NOT_PROVED = "not_proved"
VERDICT_ABANDONED = "abandoned"
VALID_VERDICTS = frozenset({VERDICT_PROVED, VERDICT_NOT_PROVED, VERDICT_ABANDONED})
VERDICT_LABELS = {
    VERDICT_PROVED: "已证明有效",
    VERDICT_NOT_PROVED: "未证明有效",
    VERDICT_ABANDONED: "主动放弃",
}

PRIORITIES = ("high", "normal", "low")
PRIORITY_LABELS = {"high": "高", "normal": "中", "low": "低"}

# ---- 允许的流转 -----------------------------------------------------------

# 显式列出，不用「任意跳转」：非法迁移要能被 409 拒掉，
# 否则状态历史就失去意义（和 article_stage 拒绝把 done 阶段设为 active 同理）。
ALLOWED: dict[str, frozenset[str]] = {
    TODO: frozenset({WRITING, CANCELLED}),
    WRITING: frozenset({REVIEW, TODO, CANCELLED}),
    REVIEW: frozenset({PUBLISHING, WRITING, CANCELLED}),
    PUBLISHING: frozenset({OBSERVING, BLOCKED, REVIEW, CANCELLED}),
    BLOCKED: frozenset({PUBLISHING, CANCELLED}),
    OBSERVING: frozenset({CLOSED, CANCELLED}),
    # 终态：要重开只能新建任务。允许「重开」会让历史结论被覆盖。
    CLOSED: frozenset(),
    CANCELLED: frozenset(),
}


def is_known_status(value: object) -> bool:
    return value in STATUS_KEYS


def label(status: str) -> str:
    return STATUS_LABELS.get(status, status)


def can_transition(current: str, target: str) -> bool:
    """两个状态之间是否允许直接迁移。未知状态一律拒绝（不猜）。"""
    return target in ALLOWED.get(current, frozenset())


def transitions_from(current: str) -> list[str]:
    """当前状态可去的状态列表，按 STATUSES 顺序（界面按这个顺序出按钮）。"""
    allowed = ALLOWED.get(current, frozenset())
    return [key for key, _ in STATUSES if key in allowed]


# ---- 状态推导 -------------------------------------------------------------

# publication 各状态归到推导用的三档。词表见迁移 007。
_PUB_RUNNING = frozenset({"queued", "running"})
_PUB_OK = frozenset({"published"})
# draft_saved 是「存进平台草稿箱」，还没对外可见，因此既不算发布成功、
# 也不算失败——它属于「差最后一步」，归到 REVIEW 由人去点发表。
_PUB_DRAFT = frozenset({"draft_saved"})
_PUB_FAILED = frozenset({"blocked", "failed", "unknown"})


def derive_status(
    article: dict | None,
    publications: list[dict] | None,
    *,
    manual: str | None = None,
    observe_days: int = 14,
    today: date | None = None,
) -> str:
    """从文章与发布记录推导任务状态。纯函数，不碰数据库，便于直接单测。

    参数：
    - `article`：`None` 表示还没写稿；否则至少要有 `status`，可带 `stage`（当前阶段）。
    - `publications`：该文章的发布记录，每项至少要有 `status`，已发布的要有 `published_at`。
    - `manual`：人工设定的状态。按「只降级不升级」合并（见模块文档）。
    - `observe_days`：发布后观察多少天算「观察结束」。默认 14，对齐
      `docs/effect-pilot-plan.md` 的判定规则；由 settings 下发，不在这里写死。
    - `today`：注入当天日期，便于测边界（第 14 天 vs 第 15 天）。默认取本地自然日。
    """
    derived = _derive_from_data(article, publications or [], observe_days, today)
    return _merge(manual, derived)


def _derive_from_data(
    article: dict | None,
    publications: list[dict],
    observe_days: int,
    today: date | None,
) -> str:
    if article is None:
        return TODO

    published = [p for p in publications if p.get("status") in _PUB_OK]
    if published:
        # 有已发布记录就不再受「文章状态回退」影响：发出去了就是发出去了。
        # 观察期满了也仍然是 OBSERVING——结案要人来点（见 _observed_enough）。
        return OBSERVING

    running = [p for p in publications if p.get("status") in _PUB_RUNNING]
    if running:
        return PUBLISHING

    drafts = [p for p in publications if p.get("status") in _PUB_DRAFT]
    if drafts:
        # 存进平台草稿箱：对外还看不见，等人在平台后台点发表。
        # 归 REVIEW 而不是 PUBLISHING——后者会让人以为还在跑。
        return REVIEW

    failed = [p for p in publications if p.get("status") in _PUB_FAILED]
    if failed:
        # 全部失败才算受阻。混着 queued 的情况上面已经返回 PUBLISHING 了。
        return BLOCKED

    # 没有任何发布记录：看文章走到哪一步。
    status = (article.get("status") or "draft")
    if status == "published":
        # 文章标了 published 但没有任何 publication 行——种子数据的常见形态。
        # 没有发布记录就没有观察依据，按观察中处理（不假装结案）。
        return OBSERVING
    if status == "review":
        return REVIEW
    stage = article.get("stage")
    if stage in ("review", "channel", "publish"):
        # 六阶段里已经走到审核之后，但 article.status 还是 draft：
        # 以阶段为准——阶段是真实推进痕迹，status 只是三态摘要。
        return REVIEW if stage == "review" else PUBLISHING
    return WRITING


def _observed_enough(published: list[dict], observe_days: int, today: date | None) -> bool:
    """观察期是否已满。满了也还是 OBSERVING——结案要人来点。

    这个函数只用来给界面提供「可以结案了」的提示，不自动结案：
    自动结案会把「没人看过」和「看过了没效果」混为一谈。
    """
    days = _published_days(published)
    if days is None:
        return False
    end = days + timedelta(days=max(0, observe_days))
    return _today(today) >= end


def observation_complete(
    publications: list[dict] | None, observe_days: int = 14, today: date | None = None
) -> bool:
    """观察期是否已满，供界面提示「可以结案了」。没有发布记录返回 False。"""
    published = [p for p in (publications or []) if p.get("status") in _PUB_OK]
    return _observed_enough(published, observe_days, today)


def _published_days(published: list[dict]) -> date | None:
    """最早一次发布发生在哪天。日期解析失败返回 None（不猜）。"""
    stamps = []
    for p in published:
        raw = (p.get("published_at") or "").strip()
        if not raw:
            continue
        try:
            stamps.append(date.fromisoformat(raw[:10]))
        except ValueError:
            continue
    return min(stamps) if stamps else None


def _today(today: date | None) -> date:
    if today is not None:
        return today
    return datetime.now(timezone(timedelta(hours=8))).date()


def observe_ends_on(
    publications: list[dict] | None, observe_days: int = 14
) -> date | None:
    """观察期结束日，给界面显示「X 天后可结案」。没有发布记录返回 None。"""
    published = [p for p in (publications or []) if p.get("status") in _PUB_OK]
    days = _published_days(published)
    if days is None:
        return None
    return days + timedelta(days=max(0, observe_days))


# 人工设定与推导结果的合并顺序：越靠前越「靠后」（越接近完成）。
# 用于实现「只降级不升级」：取两者中更靠后的那个。
_PROGRESS = {
    TODO: 0,
    WRITING: 1,
    REVIEW: 2,
    PUBLISHING: 3,
    BLOCKED: 3,  # 受阻与发布中同层：都是「已经在投放环节」
    OBSERVING: 4,
    CLOSED: 5,
    CANCELLED: 5,
}


def _merge(manual: str | None, derived: str) -> str:
    """合并人工状态与推导状态。

    规则：**数据更靠后时采用数据**（文章已经发出去了，任务不能装作没发生）；
    数据更靠后但人工设了终态（已结案/已取消）时保留人工——结论是人下的。
    人工更靠后时保留人工（人可以先手工标「发布中」再去连渠道）。
    """
    if not manual or manual not in STATUS_KEYS:
        return derived
    if manual in TERMINAL:
        return manual
    if _PROGRESS.get(derived, 0) >= _PROGRESS.get(manual, 0):
        return derived
    return manual