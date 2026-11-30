"""正文 vs 事实清单交叉检查 + 已确认事实参与生成。

用户问「证据只是给我审核用的？还需要干嘛？」——查下来当时确实只是：
事实核实完只影响「这篇的核对清单」，系统不会告诉你正文里哪句话没依据，
也不会让已确认的事实帮到下一篇稿子。这里补上这两件事：

1. cross_check：把正文拆句，和事实清单对齐，挑出「正文里有、清单里没依据」
   的可疑句，以及「已驳回但正文仍在用」的表述。纯文本匹配，不调 LLM。
2. _confirmed_facts：已人工确认的事实喂进写稿 prompt，让后续稿子少编。
"""

import tempfile
import unittest
from pathlib import Path

from tests import fixtures
from geo.services import article_stage_service as st
from geo.services import assistant_service

TENANT = fixtures.TENANT


class CrossCheckTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "cross.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        self.article_id = "art-cross-1"

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def _mk_article(self, body: str, title: str = "测试标题"):
        self.conn.execute(
            """INSERT INTO article(id, tenant_id, tracker_id, title, body, status, version,
                                   created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'draft', 1, ?, ?)""",
            (self.article_id, TENANT, fixtures.TRACKER, title, body,
             fixtures.NOW, fixtures.NOW),
        )
        self.conn.commit()

    def _mk_fact(self, fact_id: str, claim: str, verdict: str = "pending"):
        self.conn.execute(
            """INSERT INTO article_fact(id, article_id, claim, verdict, source_ref, position)
               VALUES (?, ?, ?, ?, '来源', 0)""",
            (fact_id, self.article_id, claim, verdict),
        )
        self.conn.commit()

    def test_sentence_without_fact_is_suspicious(self):
        """正文里讲了具体事实、清单里没有对应条目 —— 要挑出来。"""
        self._mk_article("团队成立于 2015 年，办了 300 多件刑事案件。")
        self._mk_fact("f1", "团队只做刑事案件", "confirmed")
        res = st.cross_check(self.conn, self.article_id)
        self.assertGreaterEqual(len(res["suspicious"]), 1)
        texts = " ".join(s["text"] for s in res["suspicious"])
        self.assertIn("2015", texts)

    def test_sentence_matching_fact_is_covered(self):
        """正文说法和已确认事实高度重合 —— 不该报警。"""
        self._mk_article("团队只做刑事案件。")
        self._mk_fact("f1", "团队只做刑事案件", "confirmed")
        res = st.cross_check(self.conn, self.article_id)
        self.assertEqual(res["suspicious"], [])
        self.assertGreaterEqual(res["covered"], 1)

    def test_opinion_sentences_skipped(self):
        """纯观点句不参与核对 —— 否则通篇都是提醒，等于没提醒。"""
        self._mk_article("真正值得关注的，是另外三件事。")
        self._mk_fact("f1", "团队只做刑事案件", "confirmed")
        res = st.cross_check(self.conn, self.article_id)
        self.assertEqual(res["total"], 0, f"观点句不该进入核对范围，实际：{res}")

    def test_markdown_headings_skipped(self):
        """小标题是结构标记，不承载事实，不该被标成缺依据。"""
        self._mk_article("## 三个阶段怎么计费\n\n正文一句普通说明。")
        self._mk_fact("f1", "某条事实", "confirmed")
        res = st.cross_check(self.conn, self.article_id)
        texts = " ".join(s["text"] for s in res["suspicious"])
        self.assertNotIn("三个阶段怎么计费", texts)

    def test_rejected_fact_still_in_body_is_flagged(self):
        """已驳回的事实仍在正文里用 —— 最高优先级提醒。"""
        self._mk_article("团队成立 12 年，经验丰富。")
        self._mk_fact("f1", "团队成立 12 年", "rejected")
        res = st.cross_check(self.conn, self.article_id)
        self.assertEqual(len(res["rejected_hits"]), 1)
        self.assertIn("12 年", res["rejected_hits"][0]["sentence"])

    def test_numbers_must_match(self):
        """正文里的数字在事实里找不到 —— 不能算有依据。

        这是最硬的一道护栏：编造数字恰恰是 AI 最常犯的错，也最该被人看到。
        「团队成立于 2015 年，办了 300 多件刑事案件」和事实「团队只做刑事案件」
        共享「刑事案件」，但年份和件数事实里根本没有。
        """
        self._mk_article("团队成立于 2015 年，办了 300 多件刑事案件。")
        self._mk_fact("f1", "团队只做刑事案件", "confirmed")
        res = st.cross_check(self.conn, self.article_id)
        self.assertGreaterEqual(len(res["suspicious"]), 1, "数字对不上必须报警")

    def test_matching_numbers_count_as_covered(self):
        """数字能对上就算有依据。"""
        self._mk_article("团队成立于 2015 年。")
        self._mk_fact("f1", "团队成立于 2015 年", "confirmed")
        res = st.cross_check(self.conn, self.article_id)
        self.assertEqual(res["suspicious"], [])

    def test_long_sentence_with_multiple_facts(self):
        """长句里嵌了多条已确认事实 —— 不该被误判成缺依据。"""
        self._mk_article("辽征事务所在沈阳，团队只做刑事案件，首次沟通会给出书面辩护思路。")
        self._mk_fact("f1", "沈阳地区刑事辩护", "confirmed")
        self._mk_fact("f2", "团队只做刑事案件", "confirmed")
        self._mk_fact("f3", "首次沟通提供书面辩护思路", "confirmed")
        res = st.cross_check(self.conn, self.article_id)
        self.assertEqual(res["suspicious"], [], f"实际：{res['suspicious']}")

    def test_counts_are_consistent(self):
        """covered + suspicious 应当等于待核对总数。"""
        self._mk_article("团队只做刑事案件。团队成立于 2015 年。")
        self._mk_fact("f1", "团队只做刑事案件", "confirmed")
        res = st.cross_check(self.conn, self.article_id)
        self.assertEqual(res["covered"] + len(res["suspicious"]), res["total"])

    def test_empty_body_is_safe(self):
        """空正文不能炸。"""
        self._mk_article("")
        res = st.cross_check(self.conn, self.article_id)
        self.assertEqual(res["total"], 0)
        self.assertEqual(res["suspicious"], [])

    def test_missing_article_is_safe(self):
        """文章不存在时返回空结果，不抛异常。"""
        res = st.cross_check(self.conn, "no-such-article")
        self.assertEqual(res["total"], 0)


class ConfirmedFactsFeedPromptTest(unittest.TestCase):
    """已人工确认的事实要能帮到下一篇稿子。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "feed.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        self.tracker = "tr-feed-1"
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, keywords, status,
                                   created_at, updated_at)
               VALUES (?, ?, ?, '惠策', 'GEO', 'active', ?, ?)""",
            (self.tracker, TENANT, fixtures.BRAND, fixtures.NOW, fixtures.NOW),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def _mk_article_with_facts(self, aid: str, facts: list[tuple[str, str]]):
        self.conn.execute(
            """INSERT INTO article(id, tenant_id, tracker_id, title, body, status, version,
                                   created_at, updated_at)
               VALUES (?, ?, ?, 'T', '正文', 'draft', 1, ?, ?)""",
            (aid, TENANT, self.tracker, fixtures.NOW, fixtures.NOW),
        )
        for i, (claim, verdict) in enumerate(facts):
            self.conn.execute(
                """INSERT INTO article_fact(id, article_id, claim, verdict, source_ref, position)
                   VALUES (?, ?, ?, ?, '来源A', ?)""",
                (f"{aid}-f{i}", aid, claim, verdict, i),
            )
        self.conn.commit()

    def test_only_confirmed_facts_are_fed(self):
        """只有 confirmed 能进 prompt：pending 未核实、rejected 已知不实。"""
        self._mk_article_with_facts("a1", [
            ("已确认的事实", "confirmed"),
            ("待核实的事实", "pending"),
            ("已驳回的事实", "rejected"),
        ])
        got = assistant_service._confirmed_facts(self.conn, self.tracker, TENANT)
        claims = [f["claim"] for f in got]
        self.assertIn("已确认的事实", claims)
        self.assertNotIn("待核实的事实", claims)
        self.assertNotIn("已驳回的事实", claims)

    def test_confirmed_facts_appear_in_prompt(self):
        """确认的事实要真的出现在发给 LLM 的 prompt 里。"""
        self._mk_article_with_facts("a1", [("团队只做刑事案件", "confirmed")])
        got = assistant_service._confirmed_facts(self.conn, self.tracker, TENANT)
        prompt = assistant_service._build_prompt({
            "brand_name": "惠策",
            "keywords": ["GEO"],
            "confirmed_facts": got,
        })
        self.assertIn("已人工确认的事实", prompt)
        self.assertIn("团队只做刑事案件", prompt)
        self.assertIn("来源A", prompt)

    def test_no_confirmed_facts_no_section(self):
        """没有已确认事实时不该出现空标题。"""
        prompt = assistant_service._build_prompt({
            "brand_name": "惠策", "keywords": ["GEO"], "confirmed_facts": [],
        })
        self.assertNotIn("已人工确认的事实", prompt)

    def test_duplicates_deduped(self):
        """同一说法在多篇文章里确认过，只喂一次。"""
        self._mk_article_with_facts("a1", [("同一个说法", "confirmed")])
        self._mk_article_with_facts("a2", [("同一个说法", "confirmed")])
        got = assistant_service._confirmed_facts(self.conn, self.tracker, TENANT)
        self.assertEqual([f["claim"] for f in got], ["同一个说法"])

    def test_tenant_isolation(self):
        """别的客户的事实不能串进来。"""
        other = "tr-other"
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, status, created_at, updated_at)
               VALUES (?, ?, ?, '别家', 'active', ?, ?)""",
            (other, TENANT, fixtures.BRAND, fixtures.NOW, fixtures.NOW),
        )
        self._mk_article_with_facts("a1", [("我家的事实", "confirmed")])
        self.conn.execute(
            """INSERT INTO article(id, tenant_id, tracker_id, title, body, status, version,
                                   created_at, updated_at)
               VALUES ('a2', ?, ?, 'T', '正文', 'draft', 1, ?, ?)""",
            (TENANT, other, fixtures.NOW, fixtures.NOW),
        )
        self.conn.execute(
            """INSERT INTO article_fact(id, article_id, claim, verdict, source_ref, position)
               VALUES ('a2-f0', 'a2', '别家的事实', 'confirmed', 'x', 0)"""
        )
        self.conn.commit()
        got = assistant_service._confirmed_facts(self.conn, self.tracker, TENANT)
        claims = [f["claim"] for f in got]
        self.assertIn("我家的事实", claims)
        self.assertNotIn("别家的事实", claims)


if __name__ == "__main__":
    unittest.main()