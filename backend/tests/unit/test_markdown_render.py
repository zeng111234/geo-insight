"""公共 markdown 渲染契约：答案详情页与首页助手都引用同一份 markdown.js。

用户反馈"*# 太多影响观感"——答案详情页的 30 条真实采集答案全是 #/** 标记，
原样显示在 textarea 样式的气泡里。此前 renderMd 只内联在 index.html，answer.html
没有。抽成公共 markdown.js 后两处共用，这里守住两处都引用、不再内联复制。
行为层由 mdrendercheck.mjs 真浏览器覆盖（标题/粗体/列表/XSS）。
"""

import unittest

from geo.settings import PROJECT_ROOT

STATIC = PROJECT_ROOT / "frontend" / "static"
MD_JS = STATIC / "markdown.js"
INDEX = STATIC / "index.html"
ANSWER = STATIC / "answer.html"


class MarkdownRenderContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.md = MD_JS.read_text(encoding="utf-8")
        cls.index = INDEX.read_text(encoding="utf-8")
        cls.answer = ANSWER.read_text(encoding="utf-8")

    def test_both_pages_reference_shared_markdown_js(self):
        """两个展示 AI 文本的页面都引用公共文件，不许各写一份内联版。"""
        self.assertIn('/static/markdown.js', self.index)
        self.assertIn('/static/markdown.js', self.answer)

    def test_shared_file_defines_render_md(self):
        """公共文件导出 renderMd 到 window。"""
        self.assertIn("function renderMd(text)", self.md)
        self.assertIn("global.renderMd = renderMd", self.md)

    def test_index_has_no_inline_render_md(self):
        """index.html 不再内联定义 renderMd（避免两处维护漂移）。"""
        self.assertNotIn("function renderMd(text)", self.index)

    def test_escape_comes_before_replace(self):
        """安全顺序：先 esc 再替换，XSS 防线不能反。"""
        self.assertLess(self.md.index("var out = esc(text)"),
                        self.md.index("out.replace(/`([^`]+)`/g"))

    def test_answer_body_uses_render_md(self):
        """答案详情页的 AI 气泡正文走 renderMd，不再裸 esc(d.text)。"""
        self.assertIn('<div class="bubble ai">${renderMd(d.text)}</div>', self.answer)
        self.assertNotIn('<div class="bubble ai">${esc(d.text)}</div>', self.answer)

    def test_md_body_styles_present_in_both(self):
        """两处都要有 md-body 样式，否则渲染后的 h4/ul 没排版。"""
        self.assertIn(".md-body h4", self.index)
        self.assertIn(".md-body h4", self.answer)

    def test_table_rendering_present(self):
        """LLM 常用表格回答（DeepSeek 会把一行拆成多段），必须有表格重组+渲染分支。"""
        self.assertIn("function splitCells", self.md)
        self.assertIn("function isSepLine", self.md)
        self.assertIn('table class="md-table"', self.md)
        self.assertIn("isSepLine(lines[i + 1])", self.md)  # 表头+分隔行检测

    def test_broken_line_table_handled(self):
        """句号被换行拆成 '。 | 广州' 残行时，表格不能被截断——两种畸形都要覆盖。"""
        self.assertIn("function junkCell", self.md)
        self.assertIn("function isTableDataLine", self.md)
        # 数据行判定含标点残片分支（不能只认 | 开头）
        self.assertIn("^[。，、；：！？,.!?;:)", self.md)

    def test_lone_punctuation_line_skipped(self):
        """正文里孤立的 '。' 独立成行是流式残片，不能渲染成段落/列表项。"""
        self.assertIn("junkCell(line.trim())", self.md)
        # 跳过时不 closeList——列表项之间的句号残片不应切断 <ul>
        self.assertIn("跳过且不 closeList", self.md)

    def test_table_css_present(self):
        """表格样式在公共 app.css（所有页面共用），否则渲染出的表格没排版。"""
        css = (STATIC / "app.css").read_text(encoding="utf-8")
        self.assertIn(".md-body table.md-table", css)
        self.assertIn(".md-body .md-table th", css)


if __name__ == "__main__":
    unittest.main()
