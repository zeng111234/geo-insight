"""上轮全站审查列出的 4 个已知问题的源码契约。

1. 渠道状态陈旧：connected 但超过 24h 未检测要标「待复核」，统计不能算进可直接发帖。
2. AI 生成重复文章：同问题已有 2+ 篇时要先确认，避免堆雷同稿。
3. 采样计划 108 的口径要说清（题数×次数×模型数）。
4. 看板 7 列在 1680 宽屏不能被截。
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PUBLISH = (ROOT / "frontend" / "static" / "publish.html").read_text(encoding="utf-8")
STUDIO = (ROOT / "frontend" / "static" / "studio.html").read_text(encoding="utf-8")
ASSETS = (ROOT / "frontend" / "static" / "assets.html").read_text(encoding="utf-8")
TASKS = (ROOT / "frontend" / "static" / "tasks.html").read_text(encoding="utf-8")


class KnownIssuesContract(unittest.TestCase):
    # --- 1. 渠道陈旧 ---
    def test_stale_threshold_defined(self):
        self.assertIn("STALE_CHECK_MS", PUBLISH, "缺陈旧检测阈值")

    def test_stale_shows_review_tag(self):
        self.assertIn('text: "待复核"', PUBLISH, "陈旧渠道没有待复核标记")
        self.assertIn("登录态可能过期", PUBLISH, "缺陈旧提示文案")

    def test_stale_excluded_from_connected_count(self):
        self.assertIn("channelStatus(c).staleDays === 0", PUBLISH, "陈旧渠道仍被算作可直接发帖")

    # --- 2. AI 生成重复 ---
    def test_duplicate_check_before_generate(self):
        self.assertIn("existingDraftCount", STUDIO, "缺同问题草稿数查询")
        self.assertIn("duplicateArmed", STUDIO, "重复生成没有二次确认机制")
        self.assertIn("再点一次确认", STUDIO, "二次确认没有可见提示")
        # 项目约定：禁用阻塞式 confirm（会卡住自动化，且 UX 差）
        self.assertNotIn("window.confirm", STUDIO, "不该用阻塞式 confirm")

    def test_duplicate_check_uses_question_id(self):
        self.assertIn("a.question_id === questionId", STUDIO, "查重没有按问题ID匹配")

    def test_article_list_really_returns_question_id(self):
        """前端按 a.question_id 查重，接口必须真返回这列——否则防护永远不触发。

        2026-12-01 审查：上次只测了前端有这行代码，没测接口字段，防护静默失效，
        库里同问题堆了 14 篇。这条是「提示语↔实现」交叉断言。
        """
        import tempfile

        from geo import db, migrate
        from geo.repositories import sqlite_repository as repo
        from geo.services import content_service
        from geo.settings import settings

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old_path = settings.database_path
        object.__setattr__(settings, "database_path", str(Path(tmp.name) / "geo.db"))
        try:
            conn = db.connect()
            try:
                migrate.apply(conn)
                conn.execute("INSERT INTO tenant(id,name,slug,created_at) VALUES ('t','x','x','2026-12-01')")
                conn.execute("INSERT INTO brand(id,tenant_id,name,created_at) VALUES ('b','t','x','2026-12-01')")
                conn.execute(
                    """INSERT INTO tracker(id,tenant_id,brand_id,name,created_at,updated_at)
                       VALUES ('k','t','b','x','2026-12-01','2026-12-01')"""
                )
                conn.commit()
                content_service.create_article(
                    conn, "k", "t", {"title": "测试标题", "body": "正文", "question_id": None}
                )
            finally:
                conn.close()
            check = db.connect()
            try:
                items = repo.list_articles(check, "k", "t")
            finally:
                check.close()
            self.assertTrue(items, "该对象应有文章")
            self.assertIn("question_id", items[0], "list_articles 必须返回 question_id，否则前端查重恒为 0")
        finally:
            object.__setattr__(settings, "database_path", old_path)

    # --- 3. 采样口径 ---
    def test_sampling_formula_visible(self):
        self.assertIn("个模型 × (", ASSETS, "采样数公式没显示")
        self.assertIn("core_times", ASSETS, "公式没用核心次数")
        self.assertIn("long_tail_times", ASSETS, "公式没用长尾次数")

    # --- 4. 看板七列 ---
    def test_kanban_seven_columns_fit(self):
        self.assertIn("repeat(7, minmax(180px, 1fr))", TASKS, "七列宽度仍会截断")


if __name__ == "__main__":
    unittest.main()
