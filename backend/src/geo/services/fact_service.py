"""文章事实条目的审核核实（补规格 002 FR-005 的人工三态缺口）。

事实条目由 AI 生成或人工导入时默认是 pending。此前全项目没有任何
把 verdict 改成 confirmed/rejected 的路径——前端只读展示、后端无写入口，
规格 FR-005 要求的「已确认 / 待核实 / 驳回」三态只实现了一态，
导致 AI 草稿的事实永远停在待核实，审核闭环断裂。

本模块提供唯一的写入口：review_fact。规则：
  - verdict 必须是 confirmed / pending / rejected 之一；
  - 事实必须存在且属于目标文章（防跨文章改 verdict）；
  - confirmed / rejected 可附 source_ref 作为核实依据，留痕；未附也允许，
    但记成「人工核实（未附来源）」而非伪造一个来源；
  - 幂等：同一 verdict + 同一 source_ref 重复提交不报错、不产生额外副作用。
不自己 commit：由调用方在同一事务里提交。
"""

from __future__ import annotations

import re
import sqlite3
import uuid

VALID_VERDICTS = frozenset({"confirmed", "pending", "rejected"})
CONFIRMABLE = frozenset({"confirmed", "rejected"})


class FactError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def add_fact(
    conn: sqlite3.Connection,
    article_id: str,
    claim: str,
    source_ref: str | None = None,
) -> dict:
    """手工添加一条事实，默认待核实。

    为什么需要：事实原来只能从 AI 生成或导入进来，手写的文章完全没法补录依据，
    审核那一步就永远没有东西可审。手工录入的事实与 AI 生成的走同一套三态审核。

    claim 必填（空事实没有意义）；source_ref 选填，留空就是「人工提供、待补来源」。
    追加到末尾（position 取当前最大值 +1），不打乱已有顺序。
    """
    text = (claim or "").strip()
    if not text:
        raise FactError("CLAIM_REQUIRED", "事实内容不能为空")

    # 文章必须存在，否则会写出一条孤儿事实。
    exists = conn.execute("SELECT 1 FROM article WHERE id = ?", (article_id,)).fetchone()
    if not exists:
        raise FactError("NOT_FOUND", "文章不存在")

    row = conn.execute(
        "SELECT COALESCE(MAX(position), -1) AS mx FROM article_fact WHERE article_id = ?",
        (article_id,),
    ).fetchone()
    position = int(row["mx"]) + 1
    fact_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO article_fact(id, article_id, claim, verdict, source_ref, position)
           VALUES (?, ?, ?, 'pending', ?, ?)""",
        (fact_id, article_id, text, (source_ref or "").strip() or None, position),
    )
    added = conn.execute(
        "SELECT id, article_id, claim, verdict, source_ref, position "
        "FROM article_fact WHERE id = ?",
        (fact_id,),
    ).fetchone()
    return dict(added)


def delete_fact(conn: sqlite3.Connection, article_id: str, fact_id: str) -> None:
    """删除一条事实。手输错了要能撤掉，否则只能留着脏数据。"""
    row = conn.execute(
        "SELECT id FROM article_fact WHERE id = ? AND article_id = ?",
        (fact_id, article_id),
    ).fetchone()
    if not row:
        raise FactError("NOT_FOUND", "事实条目不存在或不属于该文章")
    conn.execute("DELETE FROM article_fact WHERE id = ?", (fact_id,))


def review_fact(
    conn: sqlite3.Connection,
    article_id: str,
    fact_id: str,
    verdict: str,
    source_ref: str | None = None,
) -> dict:
    """把一条事实的 verdict 改成审核结果。返回更新后的事实。"""
    if verdict not in VALID_VERDICTS:
        raise FactError("INVALID_VERDICT", f"不支持的事实状态：{verdict}")

    row = conn.execute(
        "SELECT id, article_id, claim, verdict, source_ref, position "
        "FROM article_fact WHERE id = ? AND article_id = ?",
        (fact_id, article_id),
    ).fetchone()
    if not row:
        raise FactError("NOT_FOUND", "事实条目不存在或不属于该文章")

    if verdict in CONFIRMABLE:
        # 未给来源时保留原 source_ref（可能已有），没有就如实标注人工核实。
        evidence = (source_ref or "").strip() or (row["source_ref"] or "").strip()
        if not evidence:
            evidence = "人工核实（未附来源）"
    else:
        # 退回 pending 不覆盖原来源——保留核实线索。
        evidence = (source_ref or "").strip() or (row["source_ref"] or "").strip() or None

    if row["verdict"] != verdict or (evidence or None) != (row["source_ref"] or None):
        conn.execute(
            "UPDATE article_fact SET verdict = ?, source_ref = ? WHERE id = ?",
            (verdict, evidence, fact_id),
        )

    updated = conn.execute(
        "SELECT id, article_id, claim, verdict, source_ref, position "
        "FROM article_fact WHERE id = ?",
        (fact_id,),
    ).fetchone()
    return dict(updated)
