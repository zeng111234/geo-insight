"""所有指标查询必须跟随「当前生效问题集」（2026-12-01 审查 P1）。

旧实现只有 overview/trend 挂了谓词，channels/sentiment/竞品排行等仍在统计
非生效集的样本——页面会出现「竞品占比 8%」但「有效样本 0」的自相矛盾。
这里切换到一个空问题集后逐接口对账，全部应为 0。
"""

import unittest
from contextlib import closing

from geo import db, seed
from geo.repositories import sqlite_repository as repo
from geo.services import metric_service

TRACKER = "11111111-1111-1111-1111-111111111111"
START, END = "2026-11-01", "2026-11-30"


class MetricScopeConsistencyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = seed.seed()

    @staticmethod
    def _empty_set_id(conn):
        row = conn.execute(
            "SELECT id FROM question_set WHERE tracker_id=? ORDER BY created_at DESC LIMIT 1",
            (TRACKER,),
        ).fetchone()
        return row["id"] if row else None

    def test_all_queries_zero_when_active_set_has_no_samples(self):
        # 找一个在该周期没有样本的问题集：直接建一个空集并切过去。
        with closing(db.connect()) as conn:
            empty_id = "qs-empty-scope-test"
            conn.execute(
                """INSERT OR REPLACE INTO question_set(id,tenant_id,tracker_id,name,created_at)
                   VALUES (?,?,?,?,?)""",
                (empty_id, "00000000-0000-0000-0000-000000000001", TRACKER,
                 "空集-口径测试", "2026-11-01T08:00:00+08:00"),
            )
            original = conn.execute(
                "SELECT active_question_set_id FROM tracker WHERE id=?", (TRACKER,)
            ).fetchone()[0]
            conn.execute(
                "UPDATE tracker SET active_question_set_id=? WHERE id=?", (empty_id, TRACKER)
            )
            conn.commit()
        try:
            with closing(db.connect()) as conn:
                self.assertEqual(
                    repo.window_counts(conn, TRACKER, START, END),
                    {"valid_total": 0, "mention_total": 0},
                    "window_counts 仍统计非生效集",
                )
                self.assertEqual(repo.competitor_ranking_rows(conn, TRACKER, START, END), [],
                                 "竞品排行仍统计非生效集")
                self.assertEqual(repo.competitor_cooccurrence_rows(conn, TRACKER, START, END), [],
                                 "竞品共现仍统计非生效集")
                self.assertEqual(repo.sentiment_by_model_rows(conn, TRACKER, START, END), [],
                                 "情感分布仍统计非生效集")
                self.assertEqual(repo.channel_sample_rows(conn, TRACKER, START, END), [],
                                 "渠道样本仍统计非生效集")
        finally:
            with closing(db.connect()) as conn:
                conn.execute(
                    "UPDATE tracker SET active_question_set_id=? WHERE id=?", (original, TRACKER)
                )
                conn.execute("DELETE FROM question_set WHERE id=?", (empty_id,))
                conn.commit()


if __name__ == "__main__":
    unittest.main()
