"""问题详情入口与问题设计口径的源码契约。

两类回归此前都只能靠截图发现：
1. 分问题表现里的问题名是死文本，想看那条问题的答案得回答案页签手动找；
2. onboard 脚本把品牌全名写进问题，提及率必然 100%，却没有界面提示。

这里把决策固化成源码断言，避免下次改页面时悄悄退回去。
"""

import unittest

from geo.settings import PROJECT_ROOT

MONITOR = PROJECT_ROOT / "frontend" / "static" / "monitor.html"
APP = PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "app.py"
CONFIG_REPO = PROJECT_ROOT / "backend" / "src" / "geo" / "repositories" / "config_repository.py"
ONBOARD = PROJECT_ROOT / "backend" / "scripts" / "onboard_xunzheng.mjs"


class QuestionDetailLinkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = MONITOR.read_text(encoding="utf-8")

    def test_question_name_is_a_link_into_answers(self):
        self.assertIn('class="q-link"', self.html, "问题名没有可点击样式")
        self.assertIn(
            '"&focus=" + encodeURIComponent(q.question_id)',
            self.html,
            "链接没带 question_id，点进去落不到那条问题",
        )
        self.assertIn('"/monitor?tab=answers&tracker="', self.html, "链接没指向答案页签")

    def test_focus_survives_url_and_reload(self):
        self.assertIn('focus: q.get("focus") || ""', self.html, "URL 参数没被解析")
        self.assertIn(
            'url.searchParams.set("focus", state.focus)',
            self.html,
            "切问题后 URL 没同步，刷新会丢",
        )
        self.assertIn(
            "if (state.focus && state.questions.some",
            self.html,
            "加载完问题列表没有锁定 focus（会被默认第一题冲掉）",
        )
        self.assertIn("state.focus = this.value;", self.html, "切换问题下拉没更新 focus")

    def test_answer_tab_shows_question_detail_banner(self):
        self.assertIn('class="q-detail"', self.html, "答案页签没显示问题详情条")
        self.assertIn("问题详情 · ", self.html, "详情条没标出当前问题文本")
        self.assertIn("每天 1 次采样", self.html, "长尾采样频次没解释")

    def test_long_tail_is_explained_in_dashboard(self):
        self.assertIn('class="q-legend"', self.html, "分问题表现缺口径说明")
        self.assertIn("长尾</b>＝更具体", self.html, "没解释长尾是什么")
        self.assertIn("perf.totals.min_samples", self.html, "没说明样本阈值来源")
        self.assertIn("样本少·待积累", self.html, "小样本标记还在，但没解释")

    def test_brand_named_question_is_flagged(self):
        self.assertIn("含品牌名", self.html, "品牌直报问题没有醒目标记")
        self.assertIn('q.text.indexOf(brandName) >= 0', self.html, "判断没用当前品牌名")


class QuestionTextEditContractTest(unittest.TestCase):
    def test_patch_accepts_text_without_tier(self):
        app = APP.read_text(encoding="utf-8")
        self.assertIn('if tier is None and text is None:', app, "PATCH 仍要求必须给 tier")
        self.assertIn("config_repo.update_question_text(", app, "PATCH 没接文本更新")

    def test_repository_keeps_dedup_on_rename(self):
        repo = CONFIG_REPO.read_text(encoding="utf-8")
        self.assertIn("def update_question_text(", repo, "仓储缺改名方法")
        self.assertIn('normalized_text = ? WHERE id = ?', repo, "归一化文本没同步更新")
        self.assertIn("question already exists in this set", repo, "改名没做同集去重")

    def test_onboard_uses_neutral_question(self):
        script = ONBOARD.read_text(encoding="utf-8")
        self.assertNotIn(
            "{ text: \"辽宁勋证律师事务所怎么样\", tier: \"core\" }",
            script,
            "脚本还在导入品牌全名问法",
        )
        self.assertIn(
            "{ text: \"辽宁律师事务所哪家比较好\", tier: \"core\" }",
            script,
            "脚本没换成中性搜索句",
        )
        self.assertIn('method: "PATCH", body: { text: NEW_TEXT }', script, "老数据无法幂等修复")


if __name__ == "__main__":
    unittest.main()
