"""SQLite read model for the MVP.

The SQL is intentionally close to what the ClickHouse repository will do:
filter by tenant/tracker/date/model/channel, then aggregate. Swapping the
storage only replaces this module.
"""

import json
import sqlite3
import uuid
from typing import Any

from geo.repositories.sqlutil import day_of


def active_question_clause(alias: str = "a") -> str:
    """「当前生效问题集」谓词——所有按口径取数的查询都必须挂上它。

    H2-6(003 FR-003):指标口径跟生效问题集走。相关子查询挂在 {alias}.tracker_id
    上(该列已被外层绑定参数约束),所以不新增绑定参数;active 为 NULL 时集合为空
    (无集可依)。抽成一处是为了让 models_in_period 之类的辅助查询不会漏挂——
    漏挂会让非生效集的样本混进来(典型案例:报告可比性被无关模型误判成不可比)。
    """
    return (
        f"{alias}.question_id IN (SELECT q.id FROM question q "
        f"WHERE q.question_set_id = (SELECT t.active_question_set_id FROM tracker t "
        f"WHERE t.id = {alias}.tracker_id))"
    )


def _filters(
    tracker_id: str,
    start: str,
    end: str,
    model: str | None,
    channel: str | None,
    client: str | None = None,
    alias: str = "a",
) -> tuple[str, list[Any]]:
    clauses = [
        f"{alias}.tracker_id = ?",
        f"{alias}.is_valid = 1",
        f"{day_of(alias + '.collected_at')} BETWEEN ? AND ?",
        active_question_clause(alias),
    ]
    params: list[Any] = [tracker_id, start, end]
    if model:
        clauses.append(f"{alias}.model_key = ?")
        params.append(model)
    if channel:
        clauses.append(f"{alias}.channel = ?")
        params.append(channel)
    if client:
        clauses.append(f"{alias}.client = ?")
        params.append(client)
    return " AND ".join(clauses), params


def get_tracker(conn: sqlite3.Connection, tracker_id: str, tenant_id: str) -> dict | None:
    row = conn.execute(
        """
        SELECT t.*, b.name AS brand_name
        FROM tracker t JOIN brand b ON b.id = t.brand_id
        WHERE t.id = ? AND t.tenant_id = ?
        """,
        (tracker_id, tenant_id),
    ).fetchone()
    return dict(row) if row else None


def list_trackers(conn: sqlite3.Connection, tenant_id: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT t.*, b.name AS brand_name
        FROM tracker t JOIN brand b ON b.id = t.brand_id
        WHERE t.tenant_id = ?
        ORDER BY t.created_at
        """,
        (tenant_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def question_summary(conn: sqlite3.Connection, tracker_id: str) -> dict:
    row = conn.execute(
        """
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN q.tier = 'core' THEN 1 ELSE 0 END) AS core,
               SUM(CASE WHEN q.tier = 'long_tail' THEN 1 ELSE 0 END) AS long_tail
        FROM question q JOIN question_set qs ON qs.id = q.question_set_id
        WHERE qs.tracker_id = ? AND q.status = 'active'
           AND qs.id = (SELECT t.active_question_set_id FROM tracker t WHERE t.id = qs.tracker_id)
        """,
        (tracker_id,),
    ).fetchone()
    return {"total": row["total"] or 0, "core": row["core"] or 0, "long_tail": row["long_tail"] or 0}


def active_question_texts(conn: sqlite3.Connection, tracker_id: str, limit: int = 50) -> list[str]:
    """按创建顺序取活跃问题文本，供采集脚本遍历。"""
    rows = conn.execute(
        """
        SELECT q.text
        FROM question q JOIN question_set qs ON qs.id = q.question_set_id
        WHERE qs.tracker_id = ? AND q.status = 'active'
           AND qs.id = (SELECT t.active_question_set_id FROM tracker t WHERE t.id = qs.tracker_id)
        ORDER BY q.created_at, q.id
        LIMIT ?
        """,
        (tracker_id, limit),
    ).fetchall()
    return [r["text"] for r in rows]


def sampling_plan_of(conn: sqlite3.Connection, tracker_id: str) -> dict | None:
    """取当前生效的采样计划。

    首版只支持一个计划：一个监控对象一份，多份时取 effective_from 最新的那份。
    真要做多计划并存，等有人真的需要再说。
    """
    row = conn.execute(
        """SELECT * FROM sampling_plan WHERE tracker_id = ?
           ORDER BY effective_from DESC, rowid DESC LIMIT 1""",
        (tracker_id,),
    ).fetchone()
    return dict(row) if row else None


def active_questions(conn: sqlite3.Connection, tracker_id: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT q.id, q.text, q.tier
        FROM question q JOIN question_set qs ON qs.id = q.question_set_id
        WHERE qs.tracker_id = ? AND q.status = 'active'
           AND qs.id = (SELECT t.active_question_set_id FROM tracker t WHERE t.id = qs.tracker_id)
        ORDER BY q.tier, q.created_at, q.id
        """,
        (tracker_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def sample_counts(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str
) -> dict[tuple[str, str, str], int]:
    """(本地日期, question_id, model_key) -> 已有有效样本数。

    渠道不参与分组：人工用网页问、或脚本用接口问，都算"这天采到了"。
    """
    rows = conn.execute(
        f"""
        SELECT {day_of('collected_at')} AS day, question_id, model_key, COUNT(*) AS n
        FROM answer
        WHERE tracker_id = ? AND is_valid = 1
          AND {day_of('collected_at')} BETWEEN ? AND ?
        GROUP BY day, question_id, model_key
        """,
        (tracker_id, start, end),
    ).fetchall()
    return {(r["day"], r["question_id"], r["model_key"]): int(r["n"]) for r in rows}


def overview_counts(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    model: str | None,
    channel: str | None,
    client: str | None = None,
) -> dict:
    where, params = _filters(tracker_id, start, end, model, channel, client)

    sample_row = conn.execute(
        f"SELECT COUNT(*) AS sample_total FROM answer a WHERE {where}",
        params,
    ).fetchone()

    valid_row = conn.execute(
        f"SELECT COUNT(*) AS valid_total FROM answer a WHERE {where}",
        params,
    ).fetchone()

    mention_rows = conn.execute(
        f"""
        SELECT a.id AS answer_id, a.question_id, m.position, m.sentiment
        FROM answer a
        JOIN mention m ON m.answer_id = a.id
        WHERE {where} AND m.subject_type = 'own'
        """,
        params,
    ).fetchall()

    seen: dict[str, dict] = {}
    for r in mention_rows:
        seen[r["answer_id"]] = dict(r)
    rows = list(seen.values())

    active_row = conn.execute(
        """
        SELECT COUNT(*) AS active_questions
        FROM question q JOIN question_set qs ON qs.id = q.question_set_id
        WHERE qs.tracker_id = ? AND q.status = 'active'
           AND qs.id = (SELECT t.active_question_set_id FROM tracker t WHERE t.id = qs.tracker_id)
        """,
        (tracker_id,),
    ).fetchone()

    return {
        "sample_total": sample_row["sample_total"] or 0,
        "valid_total": valid_row["valid_total"] or 0,
        "mention_total": len(rows),
        "positions": [r["position"] for r in rows if r["position"] is not None],
        "sentiments": [r["sentiment"] for r in rows],
        "covered_questions": len({r["question_id"] for r in rows}),
        "active_questions": active_row["active_questions"] or 0,
    }


def trend_rows(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    model: str | None,
    channel: str | None,
    client: str | None = None,
) -> list[dict]:
    where, params = _filters(tracker_id, start, end, model, channel, client)
    rows = conn.execute(
        f"""
        SELECT {day_of('a.collected_at')} AS day,
               COUNT(*) AS valid_total,
               COUNT(DISTINCT m.answer_id) AS mention_total,
               SUM(CASE WHEN m.position IS NOT NULL THEN 1 ELSE 0 END) AS ranked_total,
               SUM(COALESCE(m.position, 0)) AS position_sum
        FROM answer a
        LEFT JOIN mention m ON m.answer_id = a.id AND m.subject_type = 'own'
        WHERE {where}
        GROUP BY day
        ORDER BY day
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def list_answers(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    model: str | None,
    question_id: str | None,
    citation_scope: str,
    page: int,
    limit: int,
    cite_type: str | None = None,
    cite_view: str = "all",
    client: str | None = None,
) -> tuple[list[dict], int]:
    where, params = _filters(tracker_id, start, end, model, None, client)
    if question_id:
        where += " AND a.question_id = ?"
        params.append(question_id)

    total = conn.execute(f"SELECT COUNT(*) AS n FROM answer a WHERE {where}", params).fetchone()["n"]
    offset = (page - 1) * limit
    rows = conn.execute(
        f"""
        SELECT a.*, q.text AS question_text
        FROM answer a JOIN question q ON q.id = a.question_id
        WHERE {where}
        ORDER BY a.collected_at DESC, a.id
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()

    items = []
    for r in rows:
        item = dict(r)
        # P2：人工纠正与自动识别分列返回，互不覆盖。前端据此回显"已纠正"标记。
        item["correction"] = _correction_of(conn, r["id"])
        item["mentions"] = [
            dict(m)
            for m in conn.execute(
                "SELECT m.*, b.name AS brand_name FROM mention m JOIN brand b ON b.id = m.brand_id WHERE m.answer_id = ?",
                (r["id"],),
            ).fetchall()
        ]
        scope_clause = ""
        scope_params: list[Any] = [r["id"]]
        if citation_scope in {"brand", "competitor", "media"}:
            scope_clause += " AND owner_type = ?"
            scope_params.append(citation_scope)
        if cite_type:  # 合法值由 domain.citation.citation_type_filter 保证（T005 同一份口径）
            scope_clause += " AND cite_type = ?"
            scope_params.append(cite_type)
        # 已监控视图依赖「已监控信源名单」，这套名单还没接入；
        # 宁可返回空并在响应里说明，也不能拿全部引用冒充「监控到的引用」。
        item["citations"] = (
            [
                dict(c)
                for c in conn.execute(
                    f"SELECT * FROM citation WHERE answer_id = ?{scope_clause} ORDER BY position",
                    scope_params,
                ).fetchall()
            ]
            if cite_view == "all"
            else []
        )
        items.append(item)
    return items, total


def citation_summary(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    model: str | None,
    channel: str | None,
    client: str | None = None,
    cite_type: str | None = None,
) -> dict:
    where, params = _filters(tracker_id, start, end, model, channel, client)
    if cite_type:  # H2-7:合法值由 domain.citation.citation_type_filter 保证
        where += " AND c.cite_type = ?"
        params = [*params, cite_type]
    base = f"""
        FROM citation c JOIN answer a ON a.id = c.answer_id
        WHERE {where}
    """
    totals = conn.execute(
        f"""
        SELECT COUNT(*) AS total_citations,
               COUNT(DISTINCT c.domain) AS unique_domains,
               COUNT(DISTINCT c.url_hash) AS unique_urls,
               SUM(CASE WHEN c.cite_type = 'video' THEN 1 ELSE 0 END) AS video_count,
               SUM(CASE WHEN c.published_at_unknown = 1 THEN 1 ELSE 0 END) AS unknown_count
        {base}
        """,
        params,
    ).fetchone()

    total = totals["total_citations"] or 0
    by_type = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT c.media_type, COUNT(*) AS count
            {base}
            GROUP BY c.media_type ORDER BY count DESC
            """,
            params,
        ).fetchall()
    ]
    for r in by_type:
        r["share"] = round(r["count"] / total, 4) if total else None

    # 媒体排行返回全部（不再 LIMIT 10）：前端要全部展示 + 可点击筛选 + 分页，
    # 截到 10 个会让「共 58 个媒体」只显示 10 个，点了也没法筛剩下的。
    # 媒体数受域名基数约束（实测几十个），一次返回可控。
    top_media = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT COALESCE(c.media_name, c.domain) AS media_name, COUNT(*) AS count
            {base}
            GROUP BY media_name ORDER BY count DESC
            """,
            params,
        ).fetchall()
    ]
    for r in top_media:
        r["share"] = round(r["count"] / total, 4) if total else None

    freshness = _published_freshness(conn, base, params)

    return {
        "total_citations": total,
        "unique_domains": totals["unique_domains"] or 0,
        "unique_urls": totals["unique_urls"] or 0,
        "video_share": round((totals["video_count"] or 0) / total, 4) if total else None,
        "unknown_published_share": round((totals["unknown_count"] or 0) / total, 4) if total else None,
        "freshness": freshness,
        "by_type": by_type,
        "top_media": top_media,
    }


# 发布时间新鲜度分档：以答案采集日为基准，衡量「被引用的内容当时有多新」。
# 用今天当基准会把旧答案里当时很新的信源误判成过时，故不用 date.today()。
FRESHNESS_BUCKETS = ("day", "week", "month", "older", "unknown")


def _published_freshness(conn: sqlite3.Connection, base: str, params: list) -> dict:
    """真实发布时间分档。未知单列，不推测；无引用时各档为 0、占比 None。"""
    from datetime import datetime

    rows = conn.execute(
        f"SELECT c.published_at, c.published_at_unknown, {day_of('a.collected_at')} AS day {base}",
        params,
    ).fetchall()
    counts = {k: 0 for k in FRESHNESS_BUCKETS}
    for r in rows:
        if r["published_at_unknown"] == 1 or not r["published_at"]:
            counts["unknown"] += 1
            continue
        try:
            published = datetime.fromisoformat(str(r["published_at"]))
            collected = datetime.fromisoformat(str(r["day"]))
        except (ValueError, TypeError):
            counts["unknown"] += 1
            continue
        age = (collected.date() - published.date()).days
        if age < 0:
            # 发布时间晚于采集日：数据异常，按未知处理，不推测、不算「1 天内」。
            counts["unknown"] += 1
        elif age <= 1:
            counts["day"] += 1
        elif age <= 7:
            counts["week"] += 1
        elif age <= 30:
            counts["month"] += 1
        else:
            counts["older"] += 1
    total = len(rows)
    return {
        "counts": counts,
        "shares": {k: (round(v / total, 4) if total else None) for k, v in counts.items()},
        "basis": "答案采集日与信源发布时间之差；未知不推测",
    }


# ---------------------------------------------------------------------------
# 002 内容工作室
# ---------------------------------------------------------------------------

def list_channels(conn: sqlite3.Connection, tenant_id: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, platform_key, platform_name, account_name, status, login_mode,
               last_checked_at, last_check_note
        FROM channel_account WHERE tenant_id = ?
        ORDER BY CASE status WHEN 'connected' THEN 0 WHEN 'connecting' THEN 1
                             WHEN 'expired' THEN 2 ELSE 3 END, platform_name
        """,
        (tenant_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_channel(conn: sqlite3.Connection, channel_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM channel_account WHERE id = ?", (channel_id,)).fetchone()
    return dict(row) if row else None


def create_channel(
    conn: sqlite3.Connection,
    tenant_id: str,
    platform_key: str,
    platform_name: str,
    account_name: str | None,
) -> dict:
    """在同一平台下新增一个发布账号（007 已去掉 UNIQUE(tenant,platform)）。

    登录态由 platform_key 决定（浏览器 profile 按平台共享），新账号初始为
    disconnected，需单独连接；account_name 只作区分标注，不代表独立登录态。
    """
    channel_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO channel_account
           (id, tenant_id, platform_key, platform_name, account_name, status, login_mode)
           VALUES (?, ?, ?, ?, ?, 'disconnected', NULL)""",
        (channel_id, tenant_id, platform_key, platform_name, account_name or None),
    )
    conn.commit()
    return get_channel(conn, channel_id)  # type: ignore[return-value]


def channel_has_publications(conn: sqlite3.Connection, channel_id: str) -> bool:
    """该账号是否已有发布记录——有则不能删（publication 有 FK，删会断链）。"""
    row = conn.execute(
        "SELECT 1 FROM publication WHERE channel_id = ? LIMIT 1", (channel_id,)
    ).fetchone()
    return row is not None


def delete_channel(conn: sqlite3.Connection, tenant_id: str, channel_id: str) -> bool:
    """删除账号；有发布记录时拒绝（保住归因链）。数据完整性守在仓库层。"""
    if channel_has_publications(conn, channel_id):
        return False
    cur = conn.execute(
        "DELETE FROM channel_account WHERE id = ? AND tenant_id = ?", (channel_id, tenant_id)
    )
    conn.commit()
    return cur.rowcount > 0


def list_articles(conn: sqlite3.Connection, tracker_id: str, tenant_id: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT a.id, a.title, a.template_key, a.status, a.version, a.goal, a.updated_at,
               a.question_id,
               (SELECT COUNT(*) FROM article_fact f WHERE f.article_id = a.id) AS fact_total,
               (SELECT COUNT(*) FROM article_fact f WHERE f.article_id = a.id AND f.verdict = 'pending') AS fact_pending,
               (SELECT COUNT(*) FROM publication p WHERE p.article_id = a.id) AS publication_total
        FROM article a
        WHERE a.tracker_id = ? AND a.tenant_id = ?
        ORDER BY CASE a.status WHEN 'published' THEN 0 WHEN 'review' THEN 1 ELSE 2 END, a.updated_at DESC
        """,
        (tracker_id, tenant_id),
    ).fetchall()
    return [dict(r) for r in rows]


def list_articles_grouped(conn: sqlite3.Connection, tenant_id: str) -> list[dict]:
    """租户下全部客户的文章，按客户分组，带行业标签。

    为什么需要：内容工作室原来一次只绑一个 tracker，19 个客户的稿子各看各的，
    没有一处能一眼看到「哪个客户还没开工、谁的稿子堆着没发」。这里一次查全，
    由前端按客户分区块渲染。

    空客户也要返回（articles 为空数组）——「0 篇」本身就是运营要看的信息。
    """
    trackers = conn.execute(
        """SELECT t.id, t.name, t.industry, t.region, b.name AS brand_name
           FROM tracker t JOIN brand b ON b.id = t.brand_id
           WHERE t.tenant_id = ?
           ORDER BY t.name""",
        (tenant_id,),
    ).fetchall()

    rows = conn.execute(
        """
        SELECT a.id, a.tracker_id, a.title, a.template_key, a.status, a.version,
               a.goal, a.updated_at,
               (SELECT COUNT(*) FROM article_fact f WHERE f.article_id = a.id) AS fact_total,
               (SELECT COUNT(*) FROM article_fact f WHERE f.article_id = a.id AND f.verdict = 'pending') AS fact_pending,
               (SELECT COUNT(*) FROM publication p WHERE p.article_id = a.id) AS publication_total
        FROM article a
        WHERE a.tenant_id = ?
        ORDER BY CASE a.status WHEN 'published' THEN 0 WHEN 'review' THEN 1 ELSE 2 END,
                 a.updated_at DESC
        """,
        (tenant_id,),
    ).fetchall()

    by_tracker: dict[str, list[dict]] = {}
    for r in rows:
        item = dict(r)
        # 保留 tracker_id 在文章项里：前端分页列表（实际生效的那个渲染路径）
        # 要按当前成稿客户过滤，没有这个字段就只能靠 client 分组反推，容易两套口径不一致。
        by_tracker.setdefault(item["tracker_id"], []).append(item)

    clients = []
    for t in trackers:
        items = by_tracker.get(t["id"], [])
        clients.append({
            "tracker_id": t["id"],
            "name": t["name"],
            "brand_name": t["brand_name"],
            "industry": t["industry"] or "未分类",
            "region": t["region"] or "",
            "article_count": len(items),
            # 待处理＝草稿+审核中；发布数单列，运营关心的是「还有多少没发」
            "pending_count": sum(1 for a in items if a["status"] != "published"),
            "published_count": sum(1 for a in items if a["status"] == "published"),
            "articles": items,
        })

    # 有稿子的客户排前面，同组内按最新更新时间倒序；空客户按名字垫底。
    def sort_key(c: dict):
        latest = max((a["updated_at"] or "" for a in c["articles"]), default="")
        return (0 if c["article_count"] else 1, _desc_key(latest), c["name"])

    clients.sort(key=sort_key)
    return clients


def _desc_key(s: str) -> tuple:
    """把「更新时间倒序」变成可正序排序的键（时间越大排越前）。"""
    return tuple(-ord(ch) for ch in s)


def _parse_article_images(raw) -> list[str]:
    """DB 里的 images 是 JSON 字符串;空/坏数据一律当空列表,不让坏值 500。"""
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x) for x in parsed if isinstance(x, (str, int, float))]


def update_article_images(
    conn: sqlite3.Connection, article_id: str, images: list[str], updated_at: str
) -> dict | None:
    """只改 images 列,不碰 title/body/version——上传图片不算新版本。"""
    conn.execute(
        "UPDATE article SET images = ?, updated_at = ? WHERE id = ?",
        (json.dumps(images, ensure_ascii=False), updated_at, article_id),
    )
    conn.commit()
    return get_article(conn, article_id)


def get_article(conn: sqlite3.Connection, article_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM article WHERE id = ?", (article_id,)).fetchone()
    if not row:
        return None
    article = dict(row)
    # 迁移 019 之后 images 是 JSON 字符串;老库(迁移未跑)可能没有这一列,
    # 用 get 兜底成空列表,不让详情接口因为升级中间态 500。
    article["images"] = _parse_article_images(article.get("images"))
    article["facts"] = [
        dict(r)
        for r in conn.execute(
            """SELECT id, claim, verdict, source_ref, position FROM article_fact
               WHERE article_id = ?
               ORDER BY CASE verdict WHEN 'pending' THEN 0 WHEN 'rejected' THEN 1 ELSE 2 END, position""",
            (article_id,),
        ).fetchall()
    ]
    article["publications"] = [
        dict(r)
        for r in conn.execute(
            """SELECT p.id, p.status, p.published_url, p.published_at, p.failure_reason,
                      c.platform_key, c.platform_name
               FROM publication p JOIN channel_account c ON c.id = p.channel_id
               WHERE p.article_id = ? ORDER BY p.created_at""",
            (article_id,),
        ).fetchall()
    ]
    return article


def update_article(conn: sqlite3.Connection, article_id: str, title: str, body: str, updated_at: str) -> dict | None:
    conn.execute(
        "UPDATE article SET title = ?, body = ?, version = version + 1, updated_at = ? WHERE id = ?",
        (title, body, updated_at, article_id),
    )
    conn.commit()
    return get_article(conn, article_id)


def create_publications(
    conn: sqlite3.Connection, article_id: str, channels: list[dict], created_at: str
) -> tuple[list[str], list[str], list[str]]:
    """为「文章 × 渠道」建待发布记录(FR-011 幂等 + 真实化的重试语义)。

    返回 (created, requeued, existing):
    - created   新建的 queued 记录,本轮要派发;
    - requeued  上一轮跑到终态 failed/blocked/unknown 的记录被重置回 queued,
                本轮要重新派发(重试同一行,不违反 UNIQUE(article_id, channel_id));
    - existing  queued/running/published/draft_saved 的记录,不动也不重复派发。
    """
    created: list[str] = []
    requeued: list[str] = []
    existing: list[str] = []
    for ch in channels:
        row = conn.execute(
            "SELECT id, status FROM publication WHERE article_id = ? AND channel_id = ?",
            (article_id, ch["id"]),
        ).fetchone()
        if row is None:
            pub_id = uuid.uuid4().hex
            # origin='real'：这一行是真实发布链路建的（浏览器自动化派发），
            # 与 seed.py 写的 demo-article 假记录区分开。任务页「仅真实」
            # 靠这一列判断，写错就等于那个开关失效。
            conn.execute(
                """INSERT INTO publication(id, article_id, channel_id, status, origin, created_at)
                   VALUES (?, ?, ?, 'queued', 'real', ?)""",
                (pub_id, article_id, ch["id"], created_at),
            )
            created.append(pub_id)
        elif row["status"] in ("failed", "blocked", "unknown"):
            # 重试:清掉上一轮的结果字段,回到 queued
            conn.execute(
                """UPDATE publication
                   SET status = 'queued', published_url = NULL, published_at = NULL, failure_reason = NULL
                   WHERE id = ?""",
                (row["id"],),
            )
            requeued.append(row["id"])
        else:
            existing.append(row["id"])
    conn.commit()
    return created, requeued, existing


def update_channel_status(
    conn: sqlite3.Connection,
    channel_id: str,
    status: str,
    checked_at: str,
    *,
    login_mode: str | None = None,
    note: str | None = None,
) -> dict | None:
    """真实检测/登录结果落库。login_mode 传 None 表示沿用原值(只改状态)。"""
    if login_mode is None:
        conn.execute(
            "UPDATE channel_account SET status = ?, last_checked_at = ?, last_check_note = ? WHERE id = ?",
            (status, checked_at, note, channel_id),
        )
    else:
        conn.execute(
            """UPDATE channel_account
               SET status = ?, login_mode = ?, last_checked_at = ?, last_check_note = ? WHERE id = ?""",
            (status, login_mode, checked_at, note, channel_id),
        )
    conn.commit()
    return get_channel(conn, channel_id)


def update_publication_status(
    conn: sqlite3.Connection,
    publication_id: str,
    status: str,
    *,
    published_url: str | None = None,
    failure_reason: str | None = None,
    published_at: str | None = None,
) -> None:
    """发布 worker 回写结果。只改给定的字段,没给的不覆盖(避免把 URL 清空)。"""
    conn.execute(
        """UPDATE publication
           SET status = ?,
               published_url = COALESCE(?, published_url),
               published_at = COALESCE(?, published_at),
               failure_reason = ?
           WHERE id = ?""",
        (status, published_url, published_at, failure_reason, publication_id),
    )
    conn.commit()


def sweep_stale_publications(conn: sqlite3.Connection, note: str) -> int:
    """启动清扫:上一进程遗留的 running / queued 记录标记为 failed。

    服务重启会杀掉 worker 线程,没人再把结果写回库——记录停在 running 是"发布中"的谎,
    停在 queued 是"排队中"的谎。全局并发闸门让记录可能在 queued 停留很久,
    重启时遗留排队的概率大幅上升,所以两种状态一起清。本函数只在 create_app
    启动时、任何 worker 派发之前调用,此刻的 queued 一定是上个进程留下的,不会误伤。
    """
    cur = conn.execute(
        "UPDATE publication SET status = 'failed', failure_reason = ? "
        "WHERE status IN ('running', 'queued')",
        (note,),
    )
    conn.commit()
    return cur.rowcount


def sweep_stale_connecting(conn: sqlite3.Connection, note: str) -> int:
    """启动清扫:connecting 渠道回 disconnected(登录监控线程随进程死了,
    就算登录子进程还在跑,也没人把结果写回库)。返回清扫条数。"""
    cur = conn.execute(
        "UPDATE channel_account SET status = 'disconnected', last_check_note = ? WHERE status = 'connecting'",
        (note,),
    )
    conn.commit()
    return cur.rowcount


def get_publication_channels(conn: sqlite3.Connection, pub_ids: list[str]) -> list[dict]:
    """pub_id → 渠道映射(id/channel_id/platform_key),发布派发定位 worker 用。"""
    if not pub_ids:
        return []
    marks = ",".join("?" * len(pub_ids))
    rows = conn.execute(
        f"""SELECT p.id, p.channel_id, c.platform_key
            FROM publication p JOIN channel_account c ON c.id = p.channel_id
            WHERE p.id IN ({marks})""",
        pub_ids,
    ).fetchall()
    return [dict(r) for r in rows]


def window_counts(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str,
    client: str | None = None,
) -> dict:
    row = conn.execute(
        f"""
        SELECT COUNT(*) AS valid_total,
               SUM(CASE WHEN m.id IS NULL THEN 0 ELSE 1 END) AS mention_total
        FROM answer a
        LEFT JOIN mention m ON m.answer_id = a.id AND m.subject_type = 'own'
        WHERE a.tracker_id = ? AND a.is_valid = 1
          AND {active_question_clause("a")}
          AND {day_of('a.collected_at')} BETWEEN ? AND ?
          {'AND a.client = ?' if client else ''}
        """,
        (tracker_id, start, end) + ((client,) if client else ()),
    ).fetchone()
    return {"valid_total": int(row["valid_total"] or 0), "mention_total": int(row["mention_total"] or 0)}


def data_date_range(conn: sqlite3.Connection, tracker_id: str) -> tuple[str | None, str | None]:
    row = conn.execute(
        f"SELECT MIN({day_of('collected_at')}) AS first_day, MAX({day_of('collected_at')}) AS last_day FROM answer WHERE tracker_id = ?",
        (tracker_id,),
    ).fetchone()
    return (row["first_day"], row["last_day"]) if row else (None, None)


# ---------------------------------------------------------------------------
# 下钻、答案详情、导出（FR-022 / FR-023 / FR-034）
# ---------------------------------------------------------------------------

def metric_sample_rows(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    model: str | None,
    channel: str | None,
    client: str | None = None,
) -> list[dict]:
    """一条答案一行，带提及信息；由服务层按指标决定谁进入分母。"""
    where, params = _filters(tracker_id, start, end, model, channel, client)
    rows = conn.execute(
        f"""
        SELECT a.id AS answer_id, a.question_id, q.text AS question_text, q.tier,
               a.model_key, a.channel, {day_of('a.collected_at')} AS day, a.collected_at,
               m.id AS mention_id, m.position, m.sentiment, m.snippet
        FROM answer a
        JOIN question q ON q.id = a.question_id
        LEFT JOIN mention m ON m.answer_id = a.id AND m.subject_type = 'own'
        WHERE {where}
        ORDER BY a.collected_at DESC, a.id
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def coverage_rows(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    model: str | None,
    channel: str | None,
    client: str | None = None,
) -> list[dict]:
    """以问题为分母：没有样本的问题也必须在列表里，否则覆盖率会被高估。"""
    on_clause = f"a.question_id = q.id AND a.is_valid = 1 AND {day_of('a.collected_at')} BETWEEN ? AND ?"
    params: list[Any] = [start, end]
    if model:
        on_clause += " AND a.model_key = ?"
        params.append(model)
    if channel:
        on_clause += " AND a.channel = ?"
        params.append(channel)
    if client:
        on_clause += " AND a.client = ?"
        params.append(client)
    params.append(tracker_id)
    rows = conn.execute(
        f"""
        SELECT q.id AS question_id, q.text AS question_text, q.tier,
               COUNT(a.id) AS valid_total,
               COUNT(DISTINCT m.answer_id) AS mention_total
        FROM question q
        JOIN question_set qs ON qs.id = q.question_set_id
        LEFT JOIN answer a ON {on_clause}
        LEFT JOIN mention m ON m.answer_id = a.id AND m.subject_type = 'own'
        WHERE qs.tracker_id = ? AND q.status = 'active'
           AND qs.id = (SELECT t.active_question_set_id FROM tracker t WHERE t.id = qs.tracker_id)
        GROUP BY q.id
        ORDER BY q.text
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def _correction_of(conn: sqlite3.Connection, answer_id: str) -> dict | None:
    """P2：一条回答的人工纠正记录（不存在返回 None）。单独函数，列表与详情共用同一口径。"""
    row = conn.execute(
        """SELECT own_mentioned, sentiment, position, note, corrected_by, created_at, updated_at
           FROM answer_correction WHERE answer_id = ?""",
        (answer_id,),
    ).fetchone()
    return dict(row) if row else None


def get_answer_detail(conn: sqlite3.Connection, answer_id: str, tenant_id: str) -> dict | None:
    row = conn.execute(
        """
        SELECT a.*, q.text AS question_text, q.tier, t.name AS tracker_name, b.name AS brand_name
        FROM answer a
        JOIN question q ON q.id = a.question_id
        JOIN tracker t ON t.id = a.tracker_id
        JOIN brand b ON b.id = t.brand_id
        WHERE a.id = ? AND a.tenant_id = ?
        """,
        (answer_id, tenant_id),
    ).fetchone()
    if not row:
        return None
    detail = dict(row)
    detail["correction"] = _correction_of(conn, answer_id)
    detail["mentions"] = [
        dict(r)
        for r in conn.execute(
            """SELECT m.*, b.name AS brand_name FROM mention m JOIN brand b ON b.id = m.brand_id
               WHERE m.answer_id = ? ORDER BY m.subject_type, m.position""",
            (answer_id,),
        ).fetchall()
    ]
    detail["citations"] = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM citation WHERE answer_id = ? ORDER BY position", (answer_id,)
        ).fetchall()
    ]
    detail["blocks"] = [
        dict(r)
        for r in conn.execute(
            "SELECT seq, block_type, text, list_index FROM answer_block WHERE answer_id = ? ORDER BY seq",
            (answer_id,),
        ).fetchall()
    ]
    return detail


def export_answer_rows(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str,
    client: str | None = None,
) -> list[dict]:
    where, params = _filters(tracker_id, start, end, None, None, client)
    rows = conn.execute(
        f"""
        SELECT a.id AS answer_id, {day_of('a.collected_at')} AS day, a.collected_at,
               a.question_id, q.text AS question_text, q.tier,
               a.model_key, a.channel, a.client, a.is_valid, a.text,
               CASE WHEN m.id IS NULL THEN 0 ELSE 1 END AS mentioned,
               m.position, m.sentiment, m.snippet,
               (SELECT COUNT(*) FROM citation c WHERE c.answer_id = a.id) AS citation_count
        FROM answer a
        JOIN question q ON q.id = a.question_id
        LEFT JOIN mention m ON m.answer_id = a.id AND m.subject_type = 'own'
        WHERE {where}
        ORDER BY a.collected_at DESC, a.id
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def models_in_period(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str
) -> list[str]:
    # 口径必须和 _filters / 各指标查询一致:只认当前生效问题集的样本。
    # 漏挂这条会让非生效集里的模型混进可比性判定,把本可比的报告判成不可比、
    # delta_pp 被置空——指标明明对得上账,报告却说没法比。
    rows = conn.execute(
        f"""SELECT DISTINCT model_key FROM answer
           WHERE tracker_id = ? AND is_valid = 1 AND {day_of('collected_at')} BETWEEN ? AND ?
           AND {active_question_clause('answer')}
           ORDER BY model_key""",
        (tracker_id, start, end),
    ).fetchall()
    return [r["model_key"] for r in rows]


def url_dedup_citations(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    limit: int = 100,
    offset: int = 0,
    media_type: str | None = None,
    client: str | None = None,
    cite_type: str | None = None,
    media: str | None = None,
) -> dict:
    """FR-020：内容明细按 URL 去重，次数仍按出现次数累计。

    totals 是全量口径（不是当前页）；items 按 limit/offset 分页，默认 100 行。
    以前 totals 在 LIMIT 后的行上求和，数据一厚就出现「3254 次引用只报 100 次出现」。
    media：媒体排行点选后按媒体名精确筛选；排行里 media_name 为 NULL 时用 domain，
    所以这里两个字段都要匹配。
    """
    where, params = _filters(tracker_id, start, end, None, None, client)
    if media_type:
        where += " AND c.media_type = ?"
        params = [*params, media_type]
    if cite_type:  # H2-7:合法值由 domain.citation.citation_type_filter 保证
        where += " AND c.cite_type = ?"
        params = [*params, cite_type]
    if media:
        where += " AND (c.media_name = ? OR c.domain = ?)"
        params = [*params, media, media]
    totals = conn.execute(
        f"""
        SELECT COUNT(DISTINCT c.url) AS total_urls, COUNT(*) AS total_occurrences
        FROM citation c JOIN answer a ON a.id = c.answer_id
        WHERE {where}
        """,
        params,
    ).fetchone()
    rows = conn.execute(
        f"""
        SELECT c.url, c.domain, c.media_name, c.media_type,
               COUNT(*) AS times,
               MIN({day_of('a.collected_at')}) AS first_seen
        FROM citation c JOIN answer a ON a.id = c.answer_id
        WHERE {where}
        GROUP BY c.url
        ORDER BY times DESC, first_seen DESC
        LIMIT ? OFFSET ?
        """,
        [*params, int(limit), int(offset)],
    ).fetchall()
    return {
        "items": [dict(r) for r in rows],
        "total_urls": totals["total_urls"],
        "total_occurrences": totals["total_occurrences"],
    }


def competitor_ranking_rows(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str,
    client: str | None = None,
) -> list[dict]:
    """竞品在答案里的表现：出现次数、平均位次、情感分布。

    位次只统计有列表的提及（position 非空），和本方品牌的口径一致 ——
    没有列表的答案里，竞品也可能被点名，但那是"提到"不是"排第几"。
    """
    rows = conn.execute(
        f"""
        SELECT b.id AS brand_id, b.name AS name,
               COUNT(*) AS mentions,
               SUM(CASE WHEN m.position IS NOT NULL THEN 1 ELSE 0 END) AS ranked,
               AVG(m.position) AS avg_position,
               SUM(CASE WHEN m.sentiment = 'pos' THEN 1 ELSE 0 END) AS pos,
               SUM(CASE WHEN m.sentiment = 'neu' THEN 1 ELSE 0 END) AS neu,
               SUM(CASE WHEN m.sentiment = 'neg' THEN 1 ELSE 0 END) AS neg
        FROM mention m
        JOIN answer a ON a.id = m.answer_id
        JOIN brand b ON b.id = m.brand_id
        WHERE a.tracker_id = ? AND a.is_valid = 1 AND m.subject_type = 'competitor'
          AND {active_question_clause("a")}
          AND {day_of('a.collected_at')} BETWEEN ? AND ?
          {'AND a.client = ?' if client else ''}
        GROUP BY b.id, b.name
        ORDER BY mentions DESC, avg_position ASC
        """,
        (tracker_id, start, end) + ((client,) if client else ()),
    ).fetchall()
    return [dict(r) for r in rows]


def competitor_cooccurrence_rows(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str,
    client: str | None = None,
) -> list[dict]:
    """同一答案里同时出现的品牌对（含本方品牌）。

    ``m1.brand_id < m2.brand_id`` 让每一对只算一次，也顺手排除了自配对。
    """
    rows = conn.execute(
        f"""
        SELECT b1.name AS left_name, b2.name AS right_name, COUNT(*) AS times
        FROM mention m1
        JOIN mention m2 ON m2.answer_id = m1.answer_id AND m1.brand_id < m2.brand_id
        JOIN answer a ON a.id = m1.answer_id
        JOIN brand b1 ON b1.id = m1.brand_id
        JOIN brand b2 ON b2.id = m2.brand_id
        WHERE a.tracker_id = ? AND a.is_valid = 1
          AND {active_question_clause("a")}
          AND {day_of('a.collected_at')} BETWEEN ? AND ?
          {'AND a.client = ?' if client else ''}
        GROUP BY b1.name, b2.name
        """,
        (tracker_id, start, end) + ((client,) if client else ()),
    ).fetchall()
    return [dict(r) for r in rows]


def sentiment_by_model_rows(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str,
    client: str | None = None,
) -> list[dict]:
    """按模型拆情感：只统计本方品牌的提及。

    从 answer 出发左连 mention，所以「一次都没提及」的模型也会出现
    （mentions=0），这本身就是要看的结论 —— 不能因为没数据就从列表里消失。

    分母是"有提及的样本"，不是有效样本 —— 没提到品牌的答案没有情感可言。
    位次一并带出来，方便对照「情感差的模型是不是也排得靠后」。
    """
    rows = conn.execute(
        f"""
        SELECT a.model_key,
               COUNT(m.id) AS mentions,
               SUM(CASE WHEN m.sentiment = 'pos' THEN 1 ELSE 0 END) AS pos,
               SUM(CASE WHEN m.sentiment = 'neu' THEN 1 ELSE 0 END) AS neu,
               SUM(CASE WHEN m.sentiment = 'neg' THEN 1 ELSE 0 END) AS neg,
               SUM(CASE WHEN m.position IS NOT NULL THEN 1 ELSE 0 END) AS ranked,
               AVG(m.position) AS avg_position
        FROM answer a
        LEFT JOIN mention m ON m.answer_id = a.id AND m.subject_type = 'own'
        WHERE a.tracker_id = ? AND a.is_valid = 1
          AND {active_question_clause("a")}
          AND {day_of('a.collected_at')} BETWEEN ? AND ?
          {'AND a.client = ?' if client else ''}
        GROUP BY a.model_key
        ORDER BY a.model_key
        """,
        (tracker_id, start, end) + ((client,) if client else ()),
    ).fetchall()
    return [dict(r) for r in rows]


def latest_import_at(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str
) -> str | None:
    """区间内最后一次成功的导入时间；没有则 None（不要伪造时间）。"""
    row = conn.execute(
        f"""
        SELECT MAX(started_at) AS last
        FROM import_batch
        WHERE tracker_id = ? AND status = 'completed'
          AND {day_of('started_at')} BETWEEN ? AND ?
        """,
        (tracker_id, start, end),
    ).fetchone()
    return row["last"] if row and row["last"] else None


def tab_count_rows(
    conn: sqlite3.Connection,
    tracker_id: str,
    start: str,
    end: str,
    question_id: str | None = None,
    model: str | None = None,
    client: str | None = None,
) -> dict:
    """一次查询给工作台 10 个 tab 的计数。

    为什么合在一起：切筛选要同步刷新 10 个 tab，逐个请求会在页面上此起彼伏地
    跳数字。一个请求拿到全部，筛选变化时数字一起换。

    各口径都挂同一套样本条件（有效 + 周期 + 问题集 + 可选问题/模型），
    避免 tab 之间分母不一致——那比数字旧一点更让人困惑。
    """
    clauses = [
        "a.tracker_id = ?",
        "a.is_valid = 1",
        f"{day_of('a.collected_at')} BETWEEN ? AND ?",
        "a.question_id IN (SELECT q.id FROM question q WHERE q.question_set_id = "
        "(SELECT t.active_question_set_id FROM tracker t WHERE t.id = a.tracker_id))",
    ]
    params: list[Any] = [tracker_id, start, end]
    if question_id:
        clauses.append("a.question_id = ?")
        params.append(question_id)
    if model:
        clauses.append("a.model_key = ?")
        params.append(model)
    if client:
        clauses.append("a.client = ?")
        params.append(client)
    where = " AND ".join(clauses)

    row = conn.execute(
        f"""
        SELECT
          COUNT(*) AS samples,
          COUNT(DISTINCT a.question_id) AS questions,
          COUNT(DISTINCT {day_of('a.collected_at')}) AS days,
          SUM(CASE WHEN m.id IS NOT NULL THEN 1 ELSE 0 END) AS mentions,
          SUM(CASE WHEN m.subject_type = 'competitor' THEN 1 ELSE 0 END) AS competitor_mentions,
          SUM(CASE WHEN m.sentiment = 'pos' THEN 1 ELSE 0 END) AS pos_mentions,
          SUM(CASE WHEN m.sentiment = 'neu' THEN 1 ELSE 0 END) AS neu_mentions,
          SUM(CASE WHEN m.sentiment = 'neg' THEN 1 ELSE 0 END) AS neg_mentions,
          (SELECT COUNT(*) FROM citation c JOIN answer ca ON ca.id = c.answer_id WHERE {where.replace('a.', 'ca.')}) AS citations,
          (SELECT COUNT(*) FROM citation c JOIN answer ca ON ca.id = c.answer_id
            WHERE {where.replace('a.', 'ca.')} AND c.media_type IN ('video', 'image')) AS media_citations,
          (SELECT COUNT(DISTINCT cp.id) FROM competitor cp
            JOIN competitor_set cs ON cs.id = cp.competitor_set_id
            JOIN tracker t ON t.competitor_set_id = cs.id WHERE t.id = ?) AS competitors
        FROM answer a
        LEFT JOIN mention m ON m.answer_id = a.id
        WHERE {where}
        """,
        # SELECT 列表里的两个子查询先求值，再是竞品集合，最后才是主查询的 WHERE。
        # 绑定参数按 ? 出现顺序走，不能按代码阅读顺序想当然。
        params + params + [tracker_id] + params,
    ).fetchone()
    return dict(row)


def channel_sample_rows(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str
) -> list[dict]:
    """按 (model_key, client) 聚合样本与提及。

    两个端各自成一行，同日同模型也不会合并——这正是 E2 的验收点。
    只返回有数据的组合；没数据的格子由 channels 清单显式补「未接入 / 无样本」，
    不在 SQL 里造零行，免得把「没有采集线」和「采了但没提到」混成同一个 0。
    """
    rows = conn.execute(
        f"""
        SELECT a.model_key, a.client,
               COUNT(*) AS samples,
               SUM(CASE WHEN m.id IS NOT NULL THEN 1 ELSE 0 END) AS mentions
        FROM answer a
        LEFT JOIN mention m ON m.answer_id = a.id AND m.subject_type = 'own'
        WHERE a.tracker_id = ? AND a.is_valid = 1
          AND {active_question_clause("a")}
          AND {day_of('a.collected_at')} BETWEEN ? AND ?
        GROUP BY a.model_key, a.client
        """,
        (tracker_id, start, end),
    ).fetchall()
    return [dict(r) for r in rows]


def question_performance_rows(
    conn: sqlite3.Connection, tracker_id: str, start: str, end: str,
    client: str | None = None,
) -> list[dict]:
    """按问题聚合：有效样本、本方提及、有位次的条数、平均位次。

    从 question 出发左连，所以周期内一条样本都没有的问题也会出现（samples=0）。
    这类问题不是"表现差"，是"没数据"，前端要能区分开。
    """
    rows = conn.execute(
        f"""
        SELECT q.id AS question_id, q.text AS question_text, q.tier,
               COUNT(a.id) AS samples,
               SUM(CASE WHEN m.id IS NOT NULL THEN 1 ELSE 0 END) AS mentions,
               SUM(CASE WHEN m.position IS NOT NULL THEN 1 ELSE 0 END) AS ranked,
               AVG(m.position) AS avg_position
        FROM question q
        JOIN question_set qs ON qs.id = q.question_set_id
        LEFT JOIN answer a
               ON a.question_id = q.id AND a.is_valid = 1
              AND {day_of('a.collected_at')} BETWEEN ? AND ?
              {'AND a.client = ?' if client else ''}
        LEFT JOIN mention m ON m.answer_id = a.id AND m.subject_type = 'own'
        WHERE qs.tracker_id = ? AND q.status = 'active'
           AND qs.id = (SELECT t.active_question_set_id FROM tracker t WHERE t.id = qs.tracker_id)
        GROUP BY q.id, q.text, q.tier
        ORDER BY q.tier, q.created_at, q.id
        """,
        (start, end) + ((client,) if client else ()) + (tracker_id,),
    ).fetchall()
    return [dict(r) for r in rows]
