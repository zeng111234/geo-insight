"""优化任务的业务口径：状态推导、流转校验、结案门槛。

## 为什么状态是「推导」而不是「存储」

任务的真实进度已经分散在三处：`article`（写没写）、`article_stage`（六阶段走到哪）、
`publication`（发没发）。再让人手工维护一个 `task.status` 就等于存在两份真相，
而两份真相一定会漂移——工作室里稿子推到审核了，任务页还写着「待写」。

所以 `task.status` 只存**人工设定的意图**（比如「我先标成发布中，再去连渠道」），
读接口时用 `domain.task_status.derive_status` 把人工值与数据推导值合并后下发。
合并规则（只降级不升级）在 domain 里，本模块不重复实现。

## 结案必须有结论

没有已发布记录的任务不允许 `closed`。理由：`docs/effect-pilot-plan.md` 的判定
规则里，「未证明有效」和「根本没做」是两件事，混在一起就没法复盘。
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from geo.domain import task_status as ts
from geo.repositories import sqlite_repository as repo
from geo.repositories import task_repository as task_repo
from geo.repositories.task_repository import DEMO_ORIGINS, REAL_ORIGINS
from geo.settings import settings

# 本地时区口径：任务时间是给人看的，不用 UTC（同 article_stage_service）
_TZ = timezone(timedelta(hours=8))


class TaskError(Exception):
    """任务操作失败。code 用于接口层映射 HTTP 状态码。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(_TZ).isoformat(timespec="seconds")


def _split_concat(raw: str | None) -> list[str]:
    """GROUP_CONCAT 出来的逗号串拆成列表。NULL 与空串都返回空列表。"""
    if not raw:
        return []
    return [part for part in str(raw).split(",") if part]


def hydrate(conn: sqlite3.Connection, row: dict) -> dict:
    """把 repository 的联查行补成接口要下发的完整任务对象。

    推导状态需要「文章状态 + 当前阶段 + 发布记录」，这三样在行里已经齐了
    （当前阶段由 SQL 子查询取出），不再逐条查库——列表页 200 条任务
    逐条查会变成 200 次往返，这是原页面 N+1 的老毛病。
    """
    pub_statuses = _split_concat(row.get("pub_statuses"))
    publications = [{"status": s} for s in pub_statuses]
    article = None
    if row.get("article_id"):
        article = {
            "id": row["article_id"],
            "status": row.get("article_status") or "draft",
            "stage": row.get("article_stage"),
            "title": row.get("article_title"),
        }

    manual = row.get("status")
    derived = ts.derive_status(
        article,
        publications,
        manual=manual,
        observe_days=settings.task_observe_days,
    )

    first_published = row.get("first_published_at")
    pubs_for_window = (
        [{"status": "published", "published_at": first_published}] if first_published else []
    )

    snapshot = None
    raw_snapshot = row.get("source_snapshot")
    if raw_snapshot:
        import json

        try:
            snapshot = json.loads(raw_snapshot)
        except (ValueError, TypeError):
            # 坏 JSON 不该让整页 500，归 None 并在来源里体现「快照丢了」
            snapshot = None

    return {
        "id": row["id"],
        "tracker_id": row["tracker_id"],
        "question_id": row.get("question_id"),
        "question_text": row.get("question_text"),
        "question_tier": row.get("question_tier"),
        "title": row["title"],
        "status": derived,
        "manual_status": manual,
        "status_label": ts.label(derived),
        # 人工设定与推导不一致时页面要能解释「为什么显示的不是我设的」
        "status_overridden": manual != derived,
        "priority": row.get("priority") or "normal",
        "owner": row.get("owner"),
        "due_at": row.get("due_at"),
        "target_note": row.get("target_note"),
        "source": row.get("source") or "manual",
        "source_snapshot": snapshot,
        "close_verdict": row.get("close_verdict"),
        "close_verdict_label": ts.VERDICT_LABELS.get(row.get("close_verdict") or ""),
        "closed_at": row.get("closed_at"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "article": (
            {
                "id": article["id"],
                "title": article["title"],
                "status": article["status"],
                "stage": article["stage"],
                "version": row.get("article_version"),
                "origin": row.get("article_origin") or "unknown",
                "fact_total": int(row.get("fact_total") or 0),
                "fact_pending": int(row.get("fact_pending") or 0),
            }
            if article
            else None
        ),
        "publications": {
            "total": len(pub_statuses),
            "published": int(row.get("published_count") or 0),
            "statuses": pub_statuses,
            "origins": _split_concat(row.get("pub_origins")),
            "first_published_at": first_published,
        },
        "observation": {
            "days": settings.task_observe_days,
            "ends_on": (
                ts.observe_ends_on(pubs_for_window, settings.task_observe_days).isoformat()
                if pubs_for_window
                else None
            ),
            "complete": ts.observation_complete(
                pubs_for_window, settings.task_observe_days
            ),
        },
        "allowed_transitions": ts.transitions_from(derived),
        "provenance": _provenance_of(row, derived),
    }


def _provenance_of(row: dict, derived: str) -> dict:
    """这条任务的数据来源。演示任务必须能自报家门。

    没挂文章时看任务自身来源：seed 建的任务即使还没稿，也是演示任务。
    这与 repository 里 `data='real'` 的过滤条件必须一致，否则
    「横幅说 7 个演示」和「仅真实里还剩 1 条」会同时成立。
    """
    origin = row.get("article_origin")
    if not row.get("article_id"):
        kind = "none" if (row.get("source") or "manual") in REAL_ORIGINS else "demo"
    elif origin in REAL_ORIGINS:
        kind = "real"
    elif origin in DEMO_ORIGINS:
        kind = "demo"
    else:
        kind = "unknown"
    return {
        "kind": kind,
        "article_origin": origin or None,
        "labels": {"none": "尚无产出", "real": "真实", "demo": "演示", "unknown": "来源未知"},
    }


def list_tasks(
    conn: sqlite3.Connection,
    tracker_id: str,
    tenant_id: str,
    *,
    status: str | None = None,
    data: str = "all",
    query: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict:
    """任务列表 + 看板列计数 + 数据构成，一次给全。

    **状态过滤在推导之后做，不在 SQL 里做**：库里存的是人工设定的意图，
    页面显示的是「人工值 + 数据推导」合并后的结果。若在 SQL 里按
    `t.status = ?` 过滤，会出现「看板列头写着 2，点进去一条都没有」——
    因为那条任务库里是 todo、实际已经发出去了，显示在观察中。
    代价是取全量再分页；任务表规模是「一个人一天看几十条」的量级，
    这个取舍比让数字对不上要划算。

    页面上「看板列头数字」和「明细表行数」必须来自同一套过滤条件，
    否则切到「仅真实」时列头还写着 8、卡片只有 2，看起来像 bug。
    """
    if status and not ts.is_known_status(status):
        raise TaskError("UNKNOWN_STATUS", f"未知任务状态：{status}")
    if data not in ("all", "real"):
        raise TaskError("VALIDATION_ERROR", "data must be all or real")

    rows = task_repo.list_tasks(
        conn, tracker_id, tenant_id, data=data, query=query, limit=10000, offset=0
    )
    hydrated = [hydrate(conn, row) for row in rows]

    columns = {key: 0 for key in ts.KANBAN_STATUSES}
    cancelled = 0
    for item in hydrated:
        if item["status"] in columns:
            columns[item["status"]] += 1
        elif item["status"] == ts.CANCELLED:
            cancelled += 1

    selected = [x for x in hydrated if x["status"] == status] if status else hydrated
    page = selected[offset : offset + limit]

    return {
        "items": page,
        "total": len(selected),
        "all_total": len(hydrated),
        "columns": [
            {"key": key, "label": ts.label(key), "count": columns.get(key, 0)}
            for key in ts.KANBAN_STATUSES
        ],
        "cancelled": cancelled,
        "filters": {"status": status, "data": data, "query": query},
        "provenance": task_repo.provenance_summary(conn, tracker_id, tenant_id),
        "observe_days": settings.task_observe_days,
    }


def get_task(conn: sqlite3.Connection, task_id: str, tenant_id: str) -> dict:
    """任务详情：含事件时间线。跨租户按 404 处理，不泄露存在性。"""
    row = task_repo.get_task(conn, task_id)
    if not row or row["tenant_id"] != tenant_id:
        raise TaskError("NOT_FOUND", "task not found")
    task = hydrate(conn, row)
    task["events"] = [
        {**e, "from_label": ts.label(e["from_status"]) if e["from_status"] else None,
         "to_label": ts.label(e["to_status"])}
        for e in task_repo.list_events(conn, task_id)
    ]
    return task


def create_task(
    conn: sqlite3.Connection,
    tracker_id: str,
    tenant_id: str,
    payload: dict,
    *,
    actor_id: str | None = None,
) -> dict:
    """建任务。同一问题已有进行中任务时返回既有任务（幂等，不报错）。

    为什么幂等而不是 409：机会页的「生成任务」是会被连点的操作。
    连点两次给用户一个错误提示，不如直接告诉他「已经有了」并跳到那个任务。
    """
    if not repo.get_tracker(conn, tracker_id, tenant_id):
        raise TaskError("NOT_FOUND", "tracker not found")

    question_id = payload.get("question_id") or None
    if question_id:
        # 问题必须属于本对象当前生效问题集，否则归因会算到另一套问题上
        belongs = conn.execute(
            """SELECT 1 FROM question q
               JOIN question_set qs ON qs.id = q.question_set_id
               JOIN tracker t ON t.active_question_set_id = qs.id
               WHERE q.id = ? AND t.id = ? AND t.tenant_id = ?""",
            (question_id, tracker_id, tenant_id),
        ).fetchone()
        if not belongs:
            raise TaskError("QUESTION_NOT_FOUND", "question not in this tracker's active question set")
        existing = task_repo.find_open_task_for_question(conn, tracker_id, question_id)
        if existing:
            return {**get_task(conn, existing["id"], tenant_id), "existing": True}

    title = str(payload.get("title") or "").strip()
    if not title and question_id:
        row = conn.execute("SELECT text FROM question WHERE id = ?", (question_id,)).fetchone()
        title = (row["text"] if row else "").strip()
    if not title or len(title) > 200:
        raise TaskError("VALIDATION_ERROR", "title must be 1-200 characters")

    priority = payload.get("priority") or "normal"
    if priority not in ts.PRIORITIES:
        raise TaskError("VALIDATION_ERROR", f"priority must be one of {', '.join(ts.PRIORITIES)}")

    source = payload.get("source") or "manual"
    if source not in ("manual", "opportunity", "assistant"):
        raise TaskError("VALIDATION_ERROR", "source must be manual|opportunity|assistant")

    task_id = str(uuid.uuid4())
    now = _now()
    article_id = payload.get("article_id") or None
    if article_id:
        article = repo.get_article(conn, article_id)
        if not article or article["tenant_id"] != tenant_id:
            raise TaskError("NOT_FOUND", "article not found")
        if article["tracker_id"] != tracker_id:
            raise TaskError("VALIDATION_ERROR", "article belongs to another tracker")

    task_repo.insert_task(
        conn,
        {
            "id": task_id,
            "tenant_id": tenant_id,
            "tracker_id": tracker_id,
            "question_id": question_id,
            "article_id": article_id,
            "title": title,
            "status": ts.WRITING if article_id else ts.TODO,
            "priority": priority,
            "owner": (payload.get("owner") or "").strip() or None,
            "due_at": payload.get("due_at") or None,
            "target_note": (payload.get("target_note") or "").strip() or None,
            "source": source,
            "source_snapshot": payload.get("source_snapshot") or None,
        },
        now,
    )
    task_repo.add_event(
        conn,
        event_id=str(uuid.uuid4()),
        task_id=task_id,
        from_status=None,
        to_status=ts.TODO,
        actor_id=actor_id,
        note=f"由 {source} 创建",
        now=now,
    )
    conn.commit()
    return {**get_task(conn, task_id, tenant_id), "existing": False}


def update_task(
    conn: sqlite3.Connection, task_id: str, tenant_id: str, payload: dict
) -> dict:
    """改负责人/截止日/优先级/标题/目标说明。状态不在这里改（必须走 advance）。"""
    current = get_task(conn, task_id, tenant_id)

    fields: dict = {}
    if "title" in payload:
        title = str(payload["title"] or "").strip()
        if not title or len(title) > 200:
            raise TaskError("VALIDATION_ERROR", "title must be 1-200 characters")
        fields["title"] = title
    if "priority" in payload:
        if payload["priority"] not in ts.PRIORITIES:
            raise TaskError("VALIDATION_ERROR", "invalid priority")
        fields["priority"] = payload["priority"]
    for key in ("owner", "due_at", "target_note"):
        if key in payload:
            value = payload[key]
            fields[key] = (str(value).strip() or None) if value is not None else None
    if "article_id" in payload:
        article_id = payload["article_id"] or None
        if article_id:
            article = repo.get_article(conn, article_id)
            if not article or article["tenant_id"] != tenant_id:
                raise TaskError("NOT_FOUND", "article not found")
            if article["tracker_id"] != current["tracker_id"]:
                raise TaskError("VALIDATION_ERROR", "article belongs to another tracker")
        fields["article_id"] = article_id

    if current["status"] in ts.TERMINAL and fields:
        # 已结案的任务改字段会让「当时为什么这么判断」失去依据
        raise TaskError("STATE_CONFLICT", "任务已结案或已取消，不能再修改")

    task_repo.update_task_fields(conn, task_id, fields, _now())
    conn.commit()
    return get_task(conn, task_id, tenant_id)


def advance(
    conn: sqlite3.Connection,
    task_id: str,
    tenant_id: str,
    target: str,
    *,
    verdict: str | None = None,
    note: str | None = None,
    actor_id: str | None = None,
) -> dict:
    """状态流转。非法迁移 409；结案必须有结论且必须真发布过。

    校验的起点是**推导后的当前状态**而不是库里的 `task.status`：
    文章已经发出去了，推导状态是 observing，而库里人工值还停在 todo——
    这时要允许「结案」，否则那条任务永远结不了。反过来，人不能借
    「推进」把状态改到比数据更靠后的位置以外的地方，非法迁移照样拒。
    """
    current = get_task(conn, task_id, tenant_id)

    if not ts.is_known_status(target):
        raise TaskError("UNKNOWN_STATUS", f"未知任务状态：{target}")
    if not ts.can_transition(current["status"], target):
        raise TaskError(
            "ILLEGAL_TRANSITION",
            f"不能从「{ts.label(current['status'])}」直接到「{ts.label(target)}」",
        )

    if target == ts.CLOSED:
        if current["publications"]["published"] == 0:
            raise TaskError(
                "NOT_PUBLISHED",
                "没有已发布记录的任务不能结案——「未证明有效」和「根本没做」是两件事",
            )
        if verdict not in ts.VALID_VERDICTS:
            raise TaskError(
                "VERDICT_REQUIRED",
                f"结案必须带结论：{' / '.join(ts.VALID_VERDICTS)}",
            )

    now = _now()
    # 存**推导后的目标**：库里存人工值，若存了 target 就等于人工确认了这个状态，
    # 之后数据更靠后时 derive 仍会升级，不会被这个值锁死。
    task_repo.set_status(conn, task_id, target, now, verdict=verdict)
    task_repo.add_event(
        conn,
        event_id=str(uuid.uuid4()),
        task_id=task_id,
        from_status=current["status"],
        to_status=target,
        actor_id=actor_id,
        note=note,
        now=now,
    )
    conn.commit()
    return get_task(conn, task_id, tenant_id)


def attach_article(
    conn: sqlite3.Connection, task_id: str, tenant_id: str, article_id: str
) -> dict:
    """把已有文章绑到任务上，并推进 todo → writing。

    工作室建稿后回写任务用这个，不重写 `content_service.create_article`——
    建稿逻辑（问题归属校验、六阶段初始化）只该有一份。
    """
    current = get_task(conn, task_id, tenant_id)
    article = repo.get_article(conn, article_id)
    if not article or article["tenant_id"] != tenant_id:
        raise TaskError("NOT_FOUND", "article not found")
    if article["tracker_id"] != current["tracker_id"]:
        raise TaskError("VALIDATION_ERROR", "article belongs to another tracker")

    task_repo.update_task_fields(conn, task_id, {"article_id": article_id}, _now())
    conn.commit()

    refreshed = get_task(conn, task_id, tenant_id)
    if refreshed["status"] == ts.TODO and ts.can_transition(ts.TODO, ts.WRITING):
        return advance(
            conn, task_id, tenant_id, ts.WRITING, note=f"绑定文章 {article_id}", actor_id=None
        )
    return refreshed


def delete_task(
    conn: sqlite3.Connection, task_id: str, tenant_id: str, *, actor_id: str | None = None
) -> dict:
    """删任务。已发布过的拒删——保住归因链（同 delete_channel 的取舍）。"""
    current = get_task(conn, task_id, tenant_id)
    if current["publications"]["published"] > 0:
        raise TaskError(
            "HAS_PUBLICATIONS",
            "该任务已有发布记录，删除会丢失效果归因；请改为取消或结案",
        )
    snapshot = {
        "id": current["id"],
        "title": current["title"],
        "status": current["status"],
        "tracker_id": current["tracker_id"],
        "question_id": current["question_id"],
    }
    task_repo.delete_task(conn, task_id)
    conn.commit()
    return snapshot


def question_task_map(
    conn: sqlite3.Connection, tracker_id: str, tenant_id: str
) -> dict[str, dict]:
    """每个问题上的任务概况，给机会页显示「已派任务」用。"""
    return task_repo.task_counts_by_question(conn, tracker_id, tenant_id)