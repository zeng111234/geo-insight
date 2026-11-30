"""阶段软门槛与手工事实录入。

两个用户需求：
1. 六阶段原来是六个空按钮——连点 6 次就「全部完成」，事实一条没核实、也没发布。
   这里守软门槛：不满足时返回提醒，但不阻止推进（自用系统的阶段是自律工具，
   硬拦会在赶时间时挡住自己）。
2. 事实原来只能从 AI 生成或导入进来，手写文章没法补录依据，审核那一步永远没东西可审。
"""

import tempfile
import unittest
from pathlib import Path

from tests import fixtures
from geo.services import article_stage_service as st
from geo.services import fact_service

TENANT = fixtures.TENANT


class StageWarningTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "stage.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        # 造一篇文章 + 六阶段行
        self.article_id = "art-warn-1"
        self.conn.execute(
            """INSERT INTO article(id, tenant_id, tracker_id, title, body, status, version,
                                   created_at, updated_at)
               VALUES (?, ?, ?, '', '', 'draft', 1, ?, ?)""",
            (self.article_id, TENANT, fixtures.TRACKER, fixtures.NOW, fixtures.NOW),
        )
        self.conn.commit()
        st.ensure_stages(self.conn, self.article_id)

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def test_evidence_stage_warns_on_pending_facts(self):
        """事实还有待核实的，进「正文编辑」前要提醒。"""
        self.conn.execute(
            """INSERT INTO article_fact(id, article_id, claim, verdict, source_ref, position)
               VALUES ('f1', ?, '待核实的事实', 'pending', NULL, 0)""",
            (self.article_id,),
        )
        self.conn.commit()
        warns = st.stage_warnings(self.conn, self.article_id, "evidence")
        self.assertTrue(any("待核实" in w for w in warns), f"应提醒待核实，实际：{warns}")

    def test_evidence_stage_silent_when_all_reviewed(self):
        """事实都核实过了就不该再唠叨。"""
        self.conn.execute(
            """INSERT INTO article_fact(id, article_id, claim, verdict, source_ref, position)
               VALUES ('f1', ?, '已确认', 'confirmed', '客户档案', 0)""",
            (self.article_id,),
        )
        self.conn.commit()
        self.assertEqual(st.stage_warnings(self.conn, self.article_id, "evidence"), [])

    def test_evidence_stage_warns_when_no_facts_at_all(self):
        """一条事实都没有也要提醒——没依据可核对。"""
        warns = st.stage_warnings(self.conn, self.article_id, "evidence")
        self.assertTrue(any("没有任何事实条目" in w for w in warns), f"实际：{warns}")

    def test_draft_stage_warns_on_empty_title_and_body(self):
        warns = st.stage_warnings(self.conn, self.article_id, "draft")
        self.assertTrue(any("标题为空" in w for w in warns))
        self.assertTrue(any("正文为空" in w for w in warns))

    def test_review_stage_warns_on_risk_words(self):
        """正文有绝对化表述，质量审核这一步要提醒。"""
        self.conn.execute(
            "UPDATE article SET title='T', body='我们保证胜诉' WHERE id = ?",
            (self.article_id,),
        )
        self.conn.commit()
        warns = st.stage_warnings(self.conn, self.article_id, "review")
        self.assertTrue(any("绝对化" in w for w in warns), f"实际：{warns}")

    def test_publish_stage_warns_when_never_published(self):
        """最关键的一条：没真发布就标完成，与事实不符。"""
        self.conn.execute(
            "UPDATE article SET title='T', body='正文' WHERE id = ?", (self.article_id,)
        )
        self.conn.commit()
        warns = st.stage_warnings(self.conn, self.article_id, "publish")
        self.assertTrue(
            any("没有任何渠道发布成功" in w for w in warns), f"实际：{warns}"
        )

    def test_publish_stage_silent_after_real_publish(self):
        """真发布过就不提醒。"""
        self.conn.execute(
            "UPDATE article SET title='T', body='正文', status='published' WHERE id = ?",
            (self.article_id,),
        )
        channel = self.conn.execute("SELECT id FROM channel_account LIMIT 1").fetchone()
        cid = channel["id"] if channel else "ch-x"
        if not channel:
            self.conn.execute(
                """INSERT INTO channel_account(id, tenant_id, platform_key, platform_name,
                                               account_name, status)
                   VALUES (?, ?, 'zhihu', '知乎', '测试号', 'connected')""",
                (cid, TENANT),
            )
        self.conn.execute(
            """INSERT INTO publication(id, article_id, channel_id, status, published_at, created_at)
               VALUES ('pub-1', ?, ?, 'published', ?, ?)""",
            (self.article_id, cid, fixtures.NOW, fixtures.NOW),
        )
        self.conn.commit()
        self.assertEqual(st.stage_warnings(self.conn, self.article_id, "publish"), [])

    def test_warnings_never_block_progress(self):
        """软门槛的核心：有提醒也照样能推进。"""
        warns = st.stage_warnings(self.conn, self.article_id, "draft")
        self.assertTrue(warns, "这里应当有提醒")
        # 不传 confirm 的阻断逻辑在 API 层；service 层 complete_current 必须照常推进。
        result = st.complete_current(self.conn, self.article_id)
        self.assertEqual(result["completed"], 1, "有提醒也必须能完成，不能被挡住")


class AddFactTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "fact.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        self.article_id = "art-fact-1"
        self.conn.execute(
            """INSERT INTO article(id, tenant_id, tracker_id, title, body, status, version,
                                   created_at, updated_at)
               VALUES (?, ?, ?, 'T', '正文', 'draft', 1, ?, ?)""",
            (self.article_id, TENANT, fixtures.TRACKER, fixtures.NOW, fixtures.NOW),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def test_add_fact_defaults_to_pending(self):
        got = fact_service.add_fact(self.conn, self.article_id, "团队只做刑事案件")
        self.assertEqual(got["verdict"], "pending")
        self.assertEqual(got["claim"], "团队只做刑事案件")
        self.assertIsNone(got["source_ref"])

    def test_add_fact_with_source(self):
        got = fact_service.add_fact(
            self.conn, self.article_id, "成立 12 年", source_ref="客户档案"
        )
        self.assertEqual(got["source_ref"], "客户档案")

    def test_empty_claim_rejected(self):
        with self.assertRaises(fact_service.FactError) as ctx:
            fact_service.add_fact(self.conn, self.article_id, "   ")
        self.assertEqual(ctx.exception.code, "CLAIM_REQUIRED")

    def test_unknown_article_rejected(self):
        with self.assertRaises(fact_service.FactError) as ctx:
            fact_service.add_fact(self.conn, "no-such-article", "某条事实")
        self.assertEqual(ctx.exception.code, "NOT_FOUND")

    def test_facts_append_in_order(self):
        fact_service.add_fact(self.conn, self.article_id, "第一条")
        fact_service.add_fact(self.conn, self.article_id, "第二条")
        rows = self.conn.execute(
            "SELECT claim, position FROM article_fact WHERE article_id = ? ORDER BY position",
            (self.article_id,),
        ).fetchall()
        self.assertEqual([r["claim"] for r in rows], ["第一条", "第二条"])
        self.assertEqual([r["position"] for r in rows], [0, 1])

    def test_delete_fact(self):
        got = fact_service.add_fact(self.conn, self.article_id, "要删掉的")
        fact_service.delete_fact(self.conn, self.article_id, got["id"])
        left = self.conn.execute(
            "SELECT COUNT(*) FROM article_fact WHERE article_id = ?", (self.article_id,)
        ).fetchone()[0]
        self.assertEqual(left, 0)

    def test_delete_wrong_article_rejected(self):
        """事实必须属于目标文章才能删——防止跨文章误删。"""
        got = fact_service.add_fact(self.conn, self.article_id, "某条")
        with self.assertRaises(fact_service.FactError):
            fact_service.delete_fact(self.conn, "other-article", got["id"])

    def test_added_fact_can_be_reviewed(self):
        """手工加的事实走同一套三态审核，不能只读不改。"""
        got = fact_service.add_fact(self.conn, self.article_id, "某条事实")
        reviewed = fact_service.review_fact(
            self.conn, self.article_id, got["id"], "confirmed", source_ref="客户档案"
        )
        self.assertEqual(reviewed["verdict"], "confirmed")
        self.assertEqual(reviewed["source_ref"], "客户档案")


if __name__ == "__main__":
    unittest.main()