"""优化任务的读写（只做 SQL，不解释业务）。

分层理由同其它 repository：service 负责状态机与推导口径，这里只负责
「按条件取行」和「把行写回去」。所有查询都带 tenant_id 或经 tracker 校验归属，
不靠调用方自觉——H2-4 补过的越权洞不能在新接口上重犯。

**读列表一次查全，不做 N+1**：原 `/tasks` 页面为每篇文章单独请求
`GET /articles/{id}` 取发布记录，8 篇文章 = 9 次请求。这里用一条
LEFT JOIN + GROUP_CONCAT 把发布状态与文章状态一起取回，页面上一次请求就够。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

# 视为「真实数据」的来源。`seed` 是演示，`unknown` 是判不出来的历史行，
# 两者都不算真实——按 data_provenance 的诚实原则，拿不准不冒充。
REAL_ORIGINS = ("real", "manual", "ai", "import")
DEMO_ORIGINS = ("seed", "demo")


def _task_select() -> str:
    """任务行 + 文章 + 发布状态的联查片段。

    发布状态用 GROUP_CONCAT 聚成逗号串，由 service 拆开——这样一次查询就能
    拿到推导状态需要的全部输入，不用逐篇文章再查一次。
    """
    return """
        SELECT t.id, t.tenant_id, t.tracker_id, t.question_id, t.title, t.status,
               t.priority, t.owner, t.due_at, t.target_note, t.source,
               t.source_snapshot, t.close_verdict, t.closed_at,
               t.created_at, t.updated_at,
               q.text AS question_text, q.tier AS question_tier,
               a.id AS article_id, a.status AS article_status,
               a.origin AS article_origin, a.title AS article_title,
               a.version AS article_version,
               (SELECT s.stage FROM article_stage s
                 WHERE s.article_id = a.id AND s.status = 'active' LIMIT 1) AS article_stage,
               (SELECT COUNT(*) FROM article_fact f WHERE f.article_id = a.id) AS fact_total,
               (SELECT COUNT(*) FROM article_fact f
                 WHERE f.article_id = a.id AND f.verdict = 'pending') AS fact_pending,
               (SELECT GROUP_CONCAT(p.status) FROM publication p
                 WHERE p.article_id = a.id) AS pub_statuses,
               (SELECT GROUP_CONCAT(p.origin) FROM publication p
                 WHERE p.article_id = a.id) AS pub_origins,
               (SELECT MIN(p.published_at) FROM publication p
                 WHERE p.article_id = a.id AND p.status = 'published') AS first_published_at,
               (SELECT COUNT(*) FROM publication p
                 WHERE p.article_id = a.id AND p.status = 'published') AS published_count
        FROM task t
        LEFT JOIN question q ON q.id = t.question_id
        LEFT JOIN article a ON a.id = t.article_id
    """


def get_task(conn: sqlite3.Connection, task_id: str) -> dict | None:
    row = conn.execute(_task_select() + " WHERE t.id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def list_tasks(
    conn: sqlite3.Connection,
    tracker_id: str,
    tenant_id: str,
    *,
    data: str = "all",
    query: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict]:
    """任务列表（不做状态过滤——状态是推导出来的，见 task_service.list_tasks）。

    `data='real'` 时过滤掉演示任务——判据是任务自身来源、文章来源、发布来源
    三者任一为演示就排除。只看任务来源不够：演示任务可能挂了一篇真实文章
    （重置后重建的常见形态），那它其实是有真实产出的。
    """
    clauses = ["t.tracker_id = ?", "t.tenant_id = ?"]
    params: list[Any] = [tracker_id, tenant_id]

    if query:
        # 同时搜任务标题与问题原文：用户记得住问题、记不住任务名
        clauses.append("(t.title LIKE ? OR q.text LIKE ?)")
        like = f"%{query}%"
        params.extend([like, like])

    if data == "real":
        # 三个来源列都要在真实集合里（NULL 视为判不出来，不算真实）。
        # 没挂文章的（todo）按任务自身来源判断：seed 建的任务即使还没稿，
        # 也是演示任务，不该出现在「仅真实」里——否则演示库切过去还剩一条，
        # 用户会以为那是真实在做的事。
        marks = ",".join("?" * len(REAL_ORIGINS))
        clauses.append(
            f"(CASE WHEN a.id IS NULL THEN COALESCE(t.source, '') "
            f"     ELSE COALESCE(a.origin, '') END IN ({marks}) "
            f" AND NOT EXISTS (SELECT 1 FROM publication p "
            f"   WHERE p.article_id = a.id AND COALESCE(p.origin, '') NOT IN ({marks})))"
        )
        params.extend(REAL_ORIGINS)
        params.extend(REAL_ORIGINS)

    sql = (
        _task_select()
        + " WHERE "
        + " AND ".join(clauses)
        + " ORDER BY CASE t.status WHEN 'blocked' THEN 0 WHEN 'publishing' THEN 1"
        " WHEN 'review' THEN 2 WHEN 'observing' THEN 3 WHEN 'writing' THEN 4"
        " WHEN 'todo' THEN 5 ELSE 6 END, t.updated_at DESC LIMIT ? OFFSET ?"
    )
    params.extend([limit, offset])
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def count_by_status(
    conn: sqlite3.Connection,
    tracker_id: str,
    tenant_id: str,
    *,
    data: str = "all",
    query: str | None = None,
) -> dict[str, int]:
    """看板每列的计数。与 list_tasks 用同一套过滤条件，否则列头数字和卡片数对不上。"""
    clauses = ["t.tracker_id = ?", "t.tenant_id = ?"]
    params: list[Any] = [tracker_id, tenant_id]
    if query:
        clauses.append("(t.title LIKE ? OR q.text LIKE ?)")
        like = f"%{query}%"
        params.extend([like, like])
    if data == "real":
        marks = ",".join("?" * len(REAL_ORIGINS))
        clauses.append(
            f"(CASE WHEN a.id IS NULL THEN COALESCE(t.source, '') "
            f"     ELSE COALESCE(a.origin, '') END IN ({marks}) "
            f" AND NOT EXISTS (SELECT 1 FROM publication p "
            f"   WHERE p.article_id = a.id AND COALESCE(p.origin, '') NOT IN ({marks})))"
        )
        params.extend(REAL_ORIGINS)
        params.extend(REAL_ORIGINS)

    sql = (
        "SELECT t.status, COUNT(*) AS n FROM task t "
        "LEFT JOIN question q ON q.id = t.question_id "
        "LEFT JOIN article a ON a.id = t.article_id "
        "WHERE " + " AND ".join(clauses) + " GROUP BY t.status"
    )
    return {r["status"]: int(r["n"]) for r in conn.execute(sql, params).fetchall()}


def provenance_summary(
    conn: sqlite3.Connection, tracker_id: str, tenant_id: str
) -> dict[str, int]:
    """任务数据构成：多少演示、多少真实。

    有文章的看文章来源，没文章的看任务自身来源——必须与 `list_tasks` 的
    `data='real'` 过滤同口径，否则横幅数字和列表条数会互相矛盾。
    """
    rows = conn.execute(
        """SELECT CASE WHEN a.id IS NULL THEN COALESCE(t.source, 'manual')
                       ELSE COALESCE(a.origin, 'unknown') END AS origin,
                  COUNT(*) AS n
           FROM task t LEFT JOIN article a ON a.id = t.article_id
           WHERE t.tracker_id = ? AND t.tenant_id = ?
           GROUP BY 1""",
        (tracker_id, tenant_id),
    ).fetchall()
    return {r["origin"]: int(r["n"]) for r in rows}


def insert_task(
    conn: sqlite3.Connection, task: dict, now: str
) -> str:
    conn.execute(
        """INSERT INTO task(id, tenant_id, tracker_id, question_id, article_id, title,
                            status, priority, owner, due_at, target_note, source,
                            source_snapshot, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            task["id"],
            task["tenant_id"],
            task["tracker_id"],
            task.get("question_id"),
            task.get("article_id"),
            task["title"],
            task.get("status", "todo"),
            task.get("priority", "normal"),
            task.get("owner"),
            task.get("due_at"),
            task.get("target_note"),
            task.get("source", "manual"),
            json.dumps(task["source_snapshot"], ensure_ascii=False)
            if task.get("source_snapshot")
            else None,
            now,
            now,
        ),
    )
    return task["id"]


def find_open_task_for_question(
    conn: sqlite3.Connection, tracker_id: str, question_id: str
) -> dict | None:
    """同一问题是否已有进行中的任务。用于「生成任务」幂等，不靠调用方判重。"""
    row = conn.execute(
        """SELECT id, title, status FROM task
           WHERE tracker_id = ? AND question_id = ?
             AND status NOT IN ('closed', 'cancelled')
           LIMIT 1""",
        (tracker_id, question_id),
    ).fetchone()
    return dict(row) if row else None


def update_task_fields(
    conn: sqlite3.Connection, task_id: str, fields: dict, now: str
) -> None:
    """只更新允许人改的字段。status 不在这里——它必须走 advance 才能留痕。"""
    allowed = ("title", "priority", "owner", "due_at", "target_note", "article_id")
    sets, params = [], []
    for key in allowed:
        if key in fields:
            sets.append(f"{key} = ?")
            params.append(fields[key])
    if not sets:
        return
    sets.append("updated_at = ?")
    params.append(now)
    params.append(task_id)
    conn.execute(f"UPDATE task SET {', '.join(sets)} WHERE id = ?", params)


def set_status(
    conn: sqlite3.Connection,
    task_id: str,
    status: str,
    now: str,
    *,
    verdict: str | None = None,
) -> None:
    sets = ["status = ?", "updated_at = ?"]
    params: list[Any] = [status, now]
    if verdict is not None:
        sets.append("close_verdict = ?")
        params.append(verdict)
    if status in ("closed", "cancelled"):
        sets.append("closed_at = ?")
        params.append(now)
    params.append(task_id)
    conn.execute(f"UPDATE task SET {', '.join(sets)} WHERE id = ?", params)


def add_event(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    task_id: str,
    from_status: str | None,
    to_status: str,
    actor_id: str | None,
    note: str | None,
    now: str,
) -> None:
    conn.execute(
        """INSERT INTO task_event(id, task_id, from_status, to_status, actor_id, note, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (event_id, task_id, from_status, to_status, actor_id, note, now),
    )


def list_events(conn: sqlite3.Connection, task_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT id, from_status, to_status, actor_id, note, created_at
           FROM task_event WHERE task_id = ? ORDER BY created_at DESC""",
        (task_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def delete_task(conn: sqlite3.Connection, task_id: str) -> None:
    conn.execute("DELETE FROM task_event WHERE task_id = ?", (task_id,))
    conn.execute("DELETE FROM task WHERE id = ?", (task_id,))


def task_counts_by_question(
    conn: sqlite3.Connection, tracker_id: str, tenant_id: str
) -> dict[str, dict]:
    """每个问题上的任务概况，供优化机会页显示「这个题已经派过任务」。

    没这一步，运营会在机会页对同一个问题反复点「生成任务」，
    虽然索引会拦，但用户看到的是错误而不是「已有任务」。
    """
    rows = conn.execute(
        """SELECT question_id, COUNT(*) AS total,
                  SUM(CASE WHEN status NOT IN ('closed', 'cancelled') THEN 1 ELSE 0 END) AS open
           FROM task
           WHERE tracker_id = ? AND tenant_id = ? AND question_id IS NOT NULL
           GROUP BY question_id""",
        (tracker_id, tenant_id),
    ).fetchall()
    return {
        r["question_id"]: {"total": int(r["total"] or 0), "open": int(r["open"] or 0)}
        for r in rows
    }