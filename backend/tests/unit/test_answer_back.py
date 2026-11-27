"""答案详情返回导航契约：从问题监控点进证据详情，返回该回问题监控。

用户反馈「从问题监控点进证据详情，我要返回出去，不应该直接到工作台，太蠢了」。
原 answer.html 返回按钮写死 href="/"。修复：读 document.referrer，同源白名单
决定返回目标（/monitor、/opportunities、/），兜底工作台。行为层由 backcheck.mjs
真浏览器覆盖（真点链接、referrer 判定、直接打开兜底）。这里守源码接线不被退回。
"""

import unittest

from geo.settings import PROJECT_ROOT

ANSWER = (PROJECT_ROOT / "frontend" / "static" / "answer.html").read_text(encoding="utf-8")


class AnswerBackNavContractTest(unittest.TestCase):
    def test_back_button_has_id(self):
        """返回按钮有 id，才能被脚本动态设置目标。"""
        self.assertIn('id="backBtn"', ANSWER)

    def test_back_link_reads_referrer(self):
        """返回目标读 document.referrer，不再写死单一 href。"""
        self.assertIn("document.referrer", ANSWER)
        self.assertIn("new URL(document.referrer", ANSWER)

    def test_back_link_sets_href_and_label(self):
        """脚本同时设置 href 与文案，让返回目标一眼可见。"""
        self.assertIn("back.href = dest", ANSWER)
        self.assertIn('back.textContent = "← 返回" + label', ANSWER)

    def test_source_whitelist(self):
        """来源白名单含问题监控/机会发现/工作台，且校验同源。"""
        self.assertIn('"/monitor": "问题监控"', ANSWER)
        self.assertIn('"/opportunities": "机会发现"', ANSWER)
        self.assertIn('"/": "工作台"', ANSWER)
        self.assertIn("ref.origin === location.origin", ANSWER)

    def test_not_hardcoded_to_dashboard(self):
        """返回按钮的初始 HTML 不能再是写死的单一目标而无脚本接管。"""
        self.assertIn("setupBackLink", ANSWER)


if __name__ == "__main__":
    unittest.main()
