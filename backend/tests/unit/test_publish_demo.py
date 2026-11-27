"""发布页演示数据展示契约（守 publish.html 源码接线）。

用户反馈任务发布页「很多失败日志和假数据」：种子 demo 记录（辽征主对象，
已验收基线不改数据）的假回链曾让统计显示「其中成功 4 条」，与别处
「演示回链非真实发布」自相矛盾；5 条长篇技术失败原因直铺红字铺满整页。

修复是展示层的三处改动，本契约守住它们不被退回：
1. 统计卡片只把有真回链的 published 算「成功」，假回链单列「演示」
2. 失败原因渲染成 details 默认折叠 + 摘要定性词
3. 种子数据顶部有演示提示条

不碰隔壁在途的 test_ui_contract.py——独立文件避免冲突。
"""
import unittest

from geo.settings import PROJECT_ROOT

HTML = (PROJECT_ROOT / "frontend" / "static" / "publish.html").read_text(encoding="utf-8")


class PublishDemoDisplayTest(unittest.TestCase):
    def test_stat_counts_only_real_backlinks_as_success(self):
        """统计里 published 必须叠加 isValidUrl 才算成功，假回链不能算。"""
        self.assertIn(
            'x.p.status === "published" && isValidUrl(x.p.published_url)',
            HTML,
            "统计仍把所有 published 当成功——假回链会又被算成真发布",
        )
        self.assertIn("demoCount", HTML, "没有单列演示数")
        self.assertIn('真实发布 " + okCount', HTML)
        self.assertIn('· 演示 " + demoCount', HTML)
        self.assertNotIn('"其中成功 " + okCount', HTML, "旧的自相矛盾文案还在")

    def test_failure_reason_collapsed_with_summary(self):
        """失败原因用 details 折叠，摘要取定性词，不直铺长篇红字。"""
        self.assertIn("function failSummary", HTML)
        self.assertIn('<details class="pub-fail"><summary>', HTML)
        self.assertIn('class="fail-text"', HTML)
        self.assertNotIn("'<div class=\"pub-fail\">失败原因：'", HTML, "失败原因又直铺了")

    def test_demo_notice_present(self):
        """种子数据有顶部演示提示条，识别文章 id 5555 或 demo-article 回链。"""
        self.assertIn("demo-note", HTML)
        self.assertIn("演示种子数据", HTML)
        self.assertIn("/^5555/.test(r.article.id)", HTML)
        self.assertIn("/demo-article/i.test(p.published_url)", HTML)

    def test_collapse_css_present(self):
        """折叠态样式：details 默认收起、摘要可点、展开箭头。"""
        self.assertIn(".pub-fail summary", HTML)
        self.assertIn(".pub-fail[open] summary::before", HTML)


if __name__ == "__main__":
    unittest.main()
