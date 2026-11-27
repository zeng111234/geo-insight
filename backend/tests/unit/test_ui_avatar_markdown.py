"""UI 修复契约：DeepSeek 鲸鱼头像 + AI 助手 markdown 渲染。

用户反馈两个真实问题：① DeepSeek 头像用了字母 D，但它的标志是鲸鱼；
② 助手回复里 #、**、* 等 markdown 标记没渲染，原样显示。
CSS/markdown 不会被 python 单测执行，这里用源码断言守住关键字符串，
防止回退成字母 D 或把 renderMd 换回裸 esc。行为层由 uifixcheck.mjs 真浏览器覆盖。
"""

import unittest

from geo.settings import PROJECT_ROOT

STATIC = PROJECT_ROOT / "frontend" / "static"
APP_JS = STATIC / "app.js"
INDEX = STATIC / "index.html"
ANSWER = STATIC / "answer.html"


class WhaleAvatarContractTest(unittest.TestCase):
    """DeepSeek 鲸鱼官方 logo。原断言锁死在 app.js/answer.html 的内联副本，
    现 8 家 logo 已集中到 model-logos.js（单一数据源，消除两张皮），断言随之迁移。"""

    @classmethod
    def setUpClass(cls):
        cls.app_js = APP_JS.read_text(encoding="utf-8")
        cls.index = INDEX.read_text(encoding="utf-8")
        cls.answer = ANSWER.read_text(encoding="utf-8")
        cls.logos = (STATIC / "model-logos.js").read_text(encoding="utf-8")

    def test_official_logo_in_single_source(self):
        """8 家官方 logo 集中在 model-logos.js，app.js 与 answer.html 都从这里取。"""
        self.assertIn("window.UIModelLogos", self.app_js)
        self.assertIn("window.UIModelLogos", self.answer)
        self.assertIn("deepseek:", self.logos)
        self.assertIn("doubao:", self.logos)

    def test_whale_svg_is_inline_not_external_image(self):
        """鲸鱼用内联 SVG（离线可用、无版权图片依赖），不是外链图片。"""
        self.assertIn("<svg viewBox=", self.logos)
        self.assertNotIn("deepseek-logo.png", self.logos)

    def test_whale_uses_official_path_not_handdrawn(self):
        """用 DeepSeek 官方 logo 的 path（Simple Icons 收录），不是手画剪影。

        官方 path 以 M23.748 开头；手画版以 M2.6 开头。锁住官方特征防止回退。
        """
        self.assertIn("M23.748 4.651c", self.logos)
        self.assertNotIn("M2.6 13.9c", self.logos)

    def test_both_renderers_use_avatar_html_helper(self):
        """两个头像渲染点都从单一数据源取 modelAvatarHtml。"""
        self.assertIn("modelAvatarHtml", self.app_js)
        self.assertIn("modelAvatarHtml", self.answer)
        self.assertIn("modelAvatarHtml", self.logos)

    def test_other_models_use_official_logos_not_letters(self):
        """用户要求所有模型用官方 logo，不再用字母/汉字——豆包不能是「豆」。"""
        for key in ("kimi", "qwen", "yuanbao", "wenxin", "quark", "bing"):
            self.assertIn("%s:" % key, self.logos, "%s 缺官方 logo" % key)
        self.assertNotIn('"豆"', self.logos, "豆包不能用「豆」字冒充官方 logo")


class AssistantMarkdownContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        # renderMd 已抽到公共 markdown.js（答案详情页也要用），不再内联在 index.html；
        # 助手气泡的组装逻辑又抽到 assistant-ui.js，首页与全站顶栏共用同一份。
        cls.md = (STATIC / "markdown.js").read_text(encoding="utf-8")
        cls.ui = (STATIC / "assistant-ui.js").read_text(encoding="utf-8")

    def test_render_md_exists_and_escapes_first(self):
        """公共 renderMd 先 esc 转义再替换——XSS 防线的顺序不能反。"""
        self.assertIn("function renderMd(text)", self.md)
        self.assertIn("var out = esc(text);", self.md)

    def test_assistant_reply_uses_render_md(self):
        """助手正文走 renderMd，不能退回裸 esc(m.text)。"""
        self.assertIn('m.role === "assistant" ? renderBody(m.text) : esc(m.text)', self.ui)
        self.assertIn("window.renderMd", self.ui, "renderBody 必须真的转给公共 renderMd")

    def test_user_input_still_plain_esc(self):
        """用户自己的输入仍按纯文本转义，不当 markdown 解释。"""
        self.assertIn(": esc(m.text);", self.ui)

    def test_markdown_subset_present(self):
        """标题/列表/粗体/行内码四类替换规则都在公共文件里。"""
        self.assertIn('#{1,6}', self.md)            # 标题
        self.assertIn('[-*]', self.md)              # 列表
        self.assertIn('\\*\\*(.+?)\\*\\*', self.md)    # 粗体
        self.assertIn("`([^`]+)`", self.md)         # 行内码


if __name__ == "__main__":
    unittest.main()
