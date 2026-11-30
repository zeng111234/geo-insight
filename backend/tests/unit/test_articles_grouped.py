"""按客户分组列文章：一屏看完全部客户的文章分布（含空客户）。

用户反馈：内容工作室要跟客户公司搭边分类，不是一股脑堆在一起。
原来 /v1/trackers/{id}/articles 一次只查一个对象，19 个客户各看各的，
没有一处能看到「谁还没开工、谁的稿子堆着没发」。这里守分组查询的语义。
"""

import tempfile
import unittest
from pathlib import Path

from tests import fixtures
from geo.repositories import sqlite_repository as repo

TENANT = fixtures.TENANT


class GroupedArticlesTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "grouped.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        # 三个客户：两个不同行业 + 一个同行业，其中两个是空客户。
        self.clients = [
            ("t-law-1", "辽征律所", "律师事务所", "沈阳"),
            ("t-law-2", "启明法律", "律师事务所", "北京"),
            ("t-edu-1", "华辰教育", "教育培训", "北京"),
        ]
        for tid, name, industry, region in self.clients:
            self.conn.execute(
                """INSERT INTO tracker(id, tenant_id, brand_id, name, industry, region,
                                       status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
                (tid, TENANT, fixtures.BRAND, name, industry, region, fixtures.NOW, fixtures.NOW),
            )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def _add_article(self, aid, tracker_id, title, status="draft", updated="2026-11-30T10:00:00+08:00"):
        self.conn.execute(
            """INSERT INTO article(id, tenant_id, tracker_id, title, body, status, version,
                                   created_at, updated_at)
               VALUES (?, ?, ?, ?, '正文', ?, 1, ?, ?)""",
            (aid, TENANT, tracker_id, title, status, updated, updated),
        )
        self.conn.commit()

    def test_all_clients_returned_including_empty(self):
        """空客户也必须返回——「0 篇」本身就是运营要看的信息。

        fixtures.build_minimal_db 自带 1 个 tracker（测试监控），加上这里建的 3 个。
        """
        got = repo.list_articles_grouped(self.conn, TENANT)
        self.assertEqual(len(got), 4)
        names = {c["name"] for c in got}
        self.assertTrue({"辽征律所", "启明法律", "华辰教育"}.issubset(names))
        # 新建的 3 个客户都没有文章
        for c in got:
            if c["tracker_id"] in {"t-law-1", "t-law-2", "t-edu-1"}:
                self.assertEqual(c["article_count"], 0)
                self.assertEqual(c["articles"], [])

    def test_articles_grouped_under_right_client(self):
        """文章只能出现在自己客户块下，不能串到别家。"""
        self._add_article("a1", "t-law-1", "刑事律师怎么选")
        self._add_article("a2", "t-law-1", "取保候审材料")
        self._add_article("a3", "t-edu-1", "教培机构怎么选")
        got = {c["tracker_id"]: c for c in repo.list_articles_grouped(self.conn, TENANT)}

        self.assertEqual(got["t-law-1"]["article_count"], 2)
        self.assertEqual({a["id"] for a in got["t-law-1"]["articles"]}, {"a1", "a2"})
        self.assertEqual(got["t-edu-1"]["article_count"], 1)
        self.assertEqual(got["t-law-2"]["article_count"], 0)

    def test_industry_carried_for_filtering(self):
        """行业要带出来，前端才能按行业筛选。"""
        got = {c["tracker_id"]: c for c in repo.list_articles_grouped(self.conn, TENANT)}
        self.assertEqual(got["t-law-1"]["industry"], "律师事务所")
        self.assertEqual(got["t-edu-1"]["industry"], "教育培训")

    def test_missing_industry_falls_back(self):
        """industry 为空时不能返回 None，否则前端筛选会漏掉这个客户。"""
        self.conn.execute("UPDATE tracker SET industry=NULL WHERE id='t-law-1'")
        self.conn.commit()
        got = {c["tracker_id"]: c for c in repo.list_articles_grouped(self.conn, TENANT)}
        self.assertEqual(got["t-law-1"]["industry"], "未分类")

    def test_pending_and_published_counts(self):
        """待处理与已发布要分开计数：运营关心的是「还有多少没发」。"""
        self._add_article("a1", "t-law-1", "草稿一", status="draft")
        self._add_article("a2", "t-law-1", "待审一", status="review")
        self._add_article("a3", "t-law-1", "已发一", status="published")
        got = {c["tracker_id"]: c for c in repo.list_articles_grouped(self.conn, TENANT)}
        c = got["t-law-1"]
        self.assertEqual(c["article_count"], 3)
        self.assertEqual(c["pending_count"], 2)
        self.assertEqual(c["published_count"], 1)

    def test_clients_with_articles_sort_before_empty(self):
        """有稿子的客户排前面，空客户垫底——先看有活的。"""
        self._add_article("a1", "t-edu-1", "教培稿")
        got = repo.list_articles_grouped(self.conn, TENANT)
        self.assertEqual(got[0]["tracker_id"], "t-edu-1", "有文章的客户应排第一")
        # 其余全是空客户
        self.assertTrue(all(c["article_count"] == 0 for c in got[1:]))

    def test_tenant_isolation(self):
        """别的租户的客户和文章不能出现。"""
        other = "other-tenant"
        other_brand = "b0000000-0000-0000-0000-0000000000ff"
        self.conn.execute(
            """INSERT INTO tenant(id, name, slug, plan, status, created_at)
               VALUES (?, '别家租户', 'other', 'standard', 'active', ?)""",
            (other, fixtures.NOW),
        )
        self.conn.execute(
            """INSERT INTO brand(id, tenant_id, name, created_at)
               VALUES (?, ?, '别家品牌', ?)""",
            (other_brand, other, fixtures.NOW),
        )
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, industry, status, created_at, updated_at)
               VALUES ('t-x', ?, ?, '别家客户', '其他', 'active', ?, ?)""",
            (other, other_brand, fixtures.NOW, fixtures.NOW),
        )
        self.conn.execute(
            """INSERT INTO article(id, tenant_id, tracker_id, title, body, status, version,
                                   created_at, updated_at)
               VALUES ('a-x', ?, 't-x', '别家文章', '正文', 'draft', 1, ?, ?)""",
            (other, fixtures.NOW, fixtures.NOW),
        )
        self.conn.commit()
        got = repo.list_articles_grouped(self.conn, TENANT)
        self.assertEqual(len(got), 4)
        self.assertNotIn("t-x", {c["tracker_id"] for c in got})


if __name__ == "__main__":
    unittest.main()