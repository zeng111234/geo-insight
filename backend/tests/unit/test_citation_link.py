"""引用链接展示契约：示例链接不可点、真实链接照常可点。

用户反馈「引用还有个未知的，还打不开」。取证：demo 种子答案的引用全是
*.example.com / example-news.com 占位域名（RFC 2606 保留、无真实页面），
原来渲染成能点的「打开」链接，点了必然失败。真采集引用域名不含 example。
修展示层（不改已验收的 demo 数据）：公共 isExampleCitationUrl 识别占位域名，
citationLinkHtml 把示例链接渲染成不可点的「示例」标注，真实链接保持 <a>。
"""
import unittest

from geo.settings import PROJECT_ROOT

STATIC = PROJECT_ROOT / "frontend" / "static"


class CitationLinkContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.md = (STATIC / "markdown.js").read_text(encoding="utf-8")
        cls.css = (STATIC / "app.css").read_text(encoding="utf-8")
        cls.pages = {
            name: (STATIC / f"{name}.html").read_text(encoding="utf-8")
            for name in ("answer", "monitor", "sources", "pilot", "publish")
        }

    def test_public_helpers_exist(self):
        """公共函数挂到全局，供各页复用（一处定义，不再各页内联漂移）。"""
        self.assertIn("function isExampleCitationUrl", self.md)
        self.assertIn("function citationLinkHtml", self.md)
        self.assertIn("global.isExampleCitationUrl", self.md)
        self.assertIn("global.citationLinkHtml", self.md)

    def test_example_detection_covers_real_seed_domains(self):
        """判定规则覆盖实测的 12 个 demo 域名形态（含连字符 example-news）。"""
        self.assertIn(r"/(^|\.)example\.(com|net|org)$/", self.md)
        self.assertIn(r"/^example-[\w-]+\.(com|net|org)$/", self.md)

    def test_example_link_not_clickable(self):
        """示例链接渲染成无 href 的 span + 「示例」标记，不能是能点的 <a>。"""
        self.assertIn('class="cite-mock"', self.md)
        self.assertIn("cite-mock-tag", self.md)
        self.assertIn('<span class="cite-mock-tag">示例</span>', self.md)
        # 示例分支在前、真实 <a> 分支在后；示例分支 return 的是 span 不是 a
        self.assertLess(self.md.index("cite-mock-tag"), self.md.index('return \'<a href="\''))
        self.assertIn('return \'<a href="\'', self.md)  # 真实链接分支仍是 <a>

    def test_mock_css_exists(self):
        self.assertIn(".cite-mock", self.css)
        self.assertIn(".cite-mock-tag", self.css)

    def test_all_citation_pages_use_public_helper(self):
        """所有渲染引用链接的页面都接了公共函数——避免改一处漏一处。"""
        for name, html in self.pages.items():
            with self.subTest(page=name):
                self.assertIn('src="/static/markdown.js"', html, f"{name} 未引入 markdown.js")
                self.assertIn("citationLinkHtml(", html, f"{name} 未用公共 citationLinkHtml")

    def test_no_page_leaks_raw_example_href(self):
        """各页不应再有直接拼 example 链接的裸 <a href=esc(url)> 形式。"""
        for name, html in self.pages.items():
            with self.subTest(page=name):
                # 允许公共函数内部的 <a href（在 md.js 里，不在页面里）
                self.assertNotIn('href="' + "${esc(c.url)}" + '"', html,
                                 f"{name} 仍有裸 c.url 链接")
                self.assertNotIn('href="' + "' + esc(s.url)" + '"', html,
                                 f"{name} 仍有裸 s.url 链接")


if __name__ == "__main__":
    unittest.main()
