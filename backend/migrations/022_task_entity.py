"""优化任务实体 + 数据来源标注（「优化任务」页从文章列表升级为任务看板）。

## 为什么要建 task 表

`/tasks` 原先展示的是 `article`（文章），页面名叫「优化任务」但没有任务实体——
`docs/GEO-Insight-整体方案.md` 的 3.6 设计过 `task` 表，首版没建。结果是三层压成一层：

- **任务**＝意图与归口（「让这个问题被提到」），有负责人、截止日、目标；
- **文章**＝产物（可因审核打回产出多版）；
- **发布**＝投放（一篇发多个渠道）。

没有任务层，页面就无法回答「哪些事在做、卡在谁手上、值不值得继续」，只能列出稿子。

`article_id` 是任务与产物的绑定：任务可以有稿（writing 之后）也可以还没有（todo）。
一个任务挂一篇主稿——多稿并行的场景（同一问题写了两个版本）用「新建任务」表达，
不在一行里塞数组：数组字段会让「这个任务发出去没有」这种问题无法用 SQL 回答。

## 为什么 task_event 单独一张表

任务页最常被问的是「这篇为什么卡住了」。只有当前状态答不了，
要能回答就得留流转痕迹。与 `audit_log` 同一取舍：只记状态流转，不记读。

## 为什么要给 article / publication 加 origin

库里的文章与发布记录混着两类：`seed.py` 造出来的演示数据，和真实链路产生的。
界面上看起来一模一样，用户分不清哪些能当真——这正是 `geo/data_provenance.py`
要消灭的问题，但它此前只覆盖了 `answer`。这里把同一原则扩展到内容侧。

**默认值是 `unknown` 而不是 `seed`**：老库升级上来时，历史行既可能是种子文章、
也可能是手写的，无法区分。按 data_provenance 的诚实原则，拿不准就标未知，
不批量假设成演示。新建时由写入端显式给值（seed→seed / 手建→manual /
AI 生成→ai / 真发布→real）。

## 可重跑

已应用的迁移不许改（checksum 会拦），未应用的必须能安全重跑。
SQLite 的 `ALTER TABLE ADD COLUMN` 不支持 `IF NOT EXISTS`，所以先用
`PRAGMA table_info` 查列，再决定加不加。
"""

from __future__ import annotations

import sqlite3

# 任务状态词表不在数据库做 CHECK：它是产品定义，写在 domain/task_status.py，
# 将来加状态不用重建表（同 018_article_stage 对阶段集合的取舍）。
TASK_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS task (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    tracker_id TEXT NOT NULL REFERENCES tracker(id),
    question_id TEXT REFERENCES question(id),
    article_id TEXT REFERENCES article(id),
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'todo',
    priority TEXT NOT NULL DEFAULT 'normal',
    owner TEXT,
    due_at TEXT,
    target_note TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    source_snapshot TEXT,
    close_verdict TEXT,
    closed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

TASK_EVENT_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS task_event (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    from_status TEXT,
    to_status TEXT NOT NULL,
    actor_id TEXT,
    note TEXT,
    created_at TEXT NOT NULL
)
"""

TASK_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_task_tracker ON task(tracker_id, status, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_task_question ON task(tracker_id, question_id)",
    "CREATE INDEX IF NOT EXISTS idx_task_event_task ON task_event(task_id, created_at)",
    # 同一问题不允许并存两个「进行中」任务。靠部分唯一索引兜底而不是靠代码判重：
    # 「生成任务」是会被连点的操作，代码判重在并发下会漏，索引是数据库层的真相。
    # 与 ux_article_stage_active（018）同一套路。
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_task_open_question "
    "ON task(tracker_id, question_id) "
    "WHERE status NOT IN ('closed', 'cancelled') AND question_id IS NOT NULL",
)

# article / publication 的来源标注列
ORIGIN_COLUMNS = (
    ("article", "origin"),
    ("publication", "origin"),
)


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    # 用位置索引取列名：迁移入口的连接不一定设了 row_factory，
    # 不能假设拿到的是 Row 对象（018 踩过同样的坑）。
    return any(row[1] == column for row in rows)


def apply(conn: sqlite3.Connection) -> None:
    conn.execute(TASK_TABLE_SQL)
    conn.execute(TASK_EVENT_TABLE_SQL)
    for stmt in TASK_INDEX_SQL:
        conn.execute(stmt)

    for table, column in ORIGIN_COLUMNS:
        if _has_column(conn, table, column):
            continue
        # 老行默认 unknown：既可能是种子也可能是手写，不猜。
        conn.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT 'unknown'"
        )

    conn.commit()