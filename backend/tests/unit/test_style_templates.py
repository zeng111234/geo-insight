"""写作模板与意图自动匹配：按问题文本自动选骨架。

用户需求：「多搞几个爆款文章的模板，方便自动 AI 成文」。
原来 4 种模板覆盖不了最高频的两类问题——「哪个好」（选型）和「多少钱」（价格），
正好占实际 12 个问题里的 8 个。这里守两件事：
1. 8 种模板都在且结构完整；
2. 意图识别能把真实问题匹配到对的骨架，且不会误伤。
"""

import unittest

from geo.services import assistant_service as a

# 扩到 8 种后必须都在的模板
ALL_STYLES = (
    "myth_busting", "case_story", "checklist", "qa_deep",
    "price_guide", "comparison", "howto", "risk_judge",
)


class StyleTemplateShapeTest(unittest.TestCase):
    def test_eight_styles_present(self):
        for key in ALL_STYLES:
            self.assertIn(key, a.STYLE_TEMPLATES, f"缺模板 {key}")

    def test_every_style_has_name_skeleton_hook(self):
        for key in ALL_STYLES:
            tpl = a.STYLE_TEMPLATES[key]
            self.assertTrue(tpl["name"], f"{key} 缺 name")
            self.assertTrue(tpl["骨架"], f"{key} 缺骨架")
            self.assertTrue(tpl["开头钩子"], f"{key} 缺开头钩子")

    def test_price_style_forbids_inventing_numbers(self):
        """价格型最容易让模型编数字——骨架里必须要求数字来自素材。"""
        s = a.STYLE_TEMPLATES["price_guide"]["骨架"]
        self.assertIn("素材", s)
        self.assertIn("不要编数字", s)

    def test_risk_style_forbids_absolute_claims(self):
        """判断型不能给百分比或「一定能」，这是律师业务的合规红线。"""
        s = a.STYLE_TEMPLATES["risk_judge"]["骨架"]
        self.assertIn("不要给百分比", s)
        self.assertIn("一定能", s)

    def test_comparison_style_refuses_single_best_answer(self):
        """选型对比不能假装有普适最优解。"""
        s = a.STYLE_TEMPLATES["comparison"]["骨架"]
        self.assertIn("没有普适的最优解", s)

    def test_howto_style_marks_pitfalls(self):
        """流程型最值钱的是「每步的坑」。"""
        s = a.STYLE_TEMPLATES["howto"]["骨架"]
        self.assertIn("最容易出错", s)


class DetectStyleTest(unittest.TestCase):
    """按真实问题验证意图识别。"""

    def test_price_questions(self):
        for q in ("取保候审一般要花多少钱", "律师会见一次多少钱",
                  "沈阳刑事辩护律师大概需要多少费用", "沈阳离婚律师收费标准"):
            self.assertEqual(a.detect_style(q), "price_guide", f"{q} 应匹配价格型")

    def test_comparison_questions(self):
        for q in ("沈阳刑事辩护律师哪个好", "沈阳哪一家律所最专业",
                  "沈阳律师事务所排名前十", "沈阳律师咨询哪家靠谱",
                  "沈阳劳动仲裁律师推荐"):
            self.assertEqual(a.detect_style(q), "comparison", f"{q} 应匹配对比型")

    def test_howto_questions(self):
        self.assertEqual(a.detect_style("沈阳房产纠纷律师怎么找"), "howto")

    def test_risk_questions(self):
        self.assertEqual(a.detect_style("醉驾不起诉的可能性大吗"), "risk_judge")

    def test_unknown_falls_back_to_default(self):
        """识别不出不能报错，回落默认骨架——宁可给通用骨架也不拒绝生成。"""
        self.assertEqual(a.detect_style("沈阳工伤赔偿律师咨询"), a.DEFAULT_STYLE)
        self.assertEqual(a.detect_style(""), a.DEFAULT_STYLE)
        self.assertEqual(a.detect_style(None), a.DEFAULT_STYLE)

    def test_price_beats_comparison_when_both_signals(self):
        """「怎么选，贵吗」同时含对比和价格信号时，价格优先——
        因为问价是更具体的诉求，给区间比给维度更解决问题。"""
        self.assertEqual(a.detect_style("律师怎么选，贵吗"), "price_guide")

    def test_all_signals_map_to_real_style(self):
        """规则表里不能有指向不存在模板的 key。"""
        for style_key, _signals in a.INTENT_RULES:
            self.assertIn(style_key, a.STYLE_TEMPLATES, f"规则指向不存在的模板 {style_key}")


class AutoStyleInMaterialTest(unittest.TestCase):
    """collect_material 里 auto 的实际行为。"""

    def test_style_source_marks_auto_vs_explicit(self):
        # 只验证 detect_style 与 style_source 的契约，不建库：
        # auto 时用 detect_style 的结果，explicit 时保留用户选择。
        self.assertEqual(a.detect_style("律师会见一次多少钱"), "price_guide")
        # 显式传具体 key 不该被覆盖——这由 collect_material 的 if 分支保证，
        # 下面用源码契约断言，避免为了这一条拉起整个 DB 夹具。
        import inspect
        src = inspect.getsource(a.collect_material)
        self.assertIn('style_key == "auto"', src)
        self.assertIn("detect_style(question_text)", src)


if __name__ == "__main__":
    unittest.main()