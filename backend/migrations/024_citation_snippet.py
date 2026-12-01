"""写作素材：把 AI 回答引用的正文片段存进 citation.snippet。

为什么需要：DeepSeek 原始响应里每条引用都带 ``snippet``（搜索结果的内容摘要），
但采集解析时只留了 URL / site_name / page_age，正文片段被丢了。结果写稿时
喂给模型的素材只有「标题 + URL」，模型看不到信源到底说了什么，只能写出
空泛的通稿——「素材太薄」的直接原因。

把 snippet 落到 citation 上（而不是另开表），因为它是「这条引用」的属性：
一条引用 = 一个 URL + 它在答案里的位置 + 这条信源的内容摘要。

可空、有长度上限：
- 老库没有这个字段，历史引用的 snippet 拿不回来（原始响应落盘还在，但不回填），
  留 NULL，写作侧按「没有片段」处理，不臆造。
- 平台返回的 snippet 长短不一，落库前截断到 600 字，防止 prompt 被少数长文撑爆。
"""

from __future__ import annotations

import sqlite3


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def apply(conn: sqlite3.Connection) -> None:
    cols = _columns(conn, "citation")
    if "snippet" not in cols:
        conn.execute("ALTER TABLE citation ADD COLUMN snippet TEXT")
