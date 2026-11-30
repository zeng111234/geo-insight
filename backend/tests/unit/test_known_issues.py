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
