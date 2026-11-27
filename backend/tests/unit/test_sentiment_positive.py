"""情感判断增量：保守正面线索 + 负面优先（口径变更 2026-11-27）。

v1 口径「正面不做规则猜测、一律 neu」让真采集对象情感全是中性。本测试守
增强后的三态规则：neg 优先不变、强评价词才 pos、中性描述词不误判、
别家好评/跨句好评不串味。规则只作用于新计算，历史 mention 不回填。
"""

import unittest

from geo.domain.mention_parser import POSITIVE_CUES, detect

BRAND = "辽宁勋证"


class SentimentPositiveTest(unittest.TestCase):
    def hit(self, text):
        return detect(text, [BRAND])

    def test_neutral_description_not_positive(self):
        """中性介绍词（专业/专注/定位）绝不能判成正面——这是造假的入口。"""
        for text in (
            "辽宁勋证是一家专业的律所，专注刑事辩护。",
            "辽宁勋证定位为本地合伙制律所。",
            "辽宁勋证以刑事辩护为特色。",
        ):
            with self.subTest(text=text):
                h = self.hit(text)
                self.assertIsNotNone(h)
                self.assertEqual(h.sentiment, "neu")

    def test_clear_praise_is_positive(self):
        """明确的强评价词判 pos，置信度低于 neg（正面更保守）。"""
        for text in (
            "辽宁勋证口碑很好，值得推荐。",
            "辽宁勋证是行业领先的律所。",
            "辽宁勋证表现出色，实力强劲。",
        ):
            with self.subTest(text=text):
                h = self.hit(text)
                self.assertEqual(h.sentiment, "pos")
                self.assertEqual(h.sentiment_confidence, 0.55)

    def test_negative_always_wins(self):
        """负面线索优先于正面——同时出现好评和否定，判 neg。"""
        h = self.hit("辽宁勋证口碑很好，但不建议选。")
        self.assertEqual(h.sentiment, "neg")
        self.assertEqual(h.sentiment_confidence, 0.6)

    def test_other_subject_praise_not_attributed(self):
        """别家的好评不能串到本品牌：隔断逗号的评价不算。"""
        for text in (
            "别家口碑很好，相比之下辽宁勋证中规中矩。",
            "A公司行业领先，辽宁勋证专注刑事辩护。",
        ):
            with self.subTest(text=text):
                h = self.hit(text)
                self.assertEqual(h.sentiment, "neu")

    def test_cross_sentence_praise_not_attributed(self):
        """跨句的好评不串味。"""
        h = self.hit("这家口碑很好。辽宁勋证定位为本地律所。")
        self.assertEqual(h.sentiment, "neu")

    def test_own_praise_after_comma_still_positive(self):
        """品牌后隔逗号的好评仍是给它自己的（「辽宁勋证，口碑很好」）。"""
        h = self.hit("辽宁勋证，口碑很好。")
        self.assertEqual(h.sentiment, "pos")

    def test_positive_cues_exclude_weak_descriptors(self):
        """词表本身不能含中性描述词——防止以后误扩充。"""
        for weak in ("专业", "专注", "特色", "定位", "知名", "深耕", "实力"):
            self.assertNotIn(weak, POSITIVE_CUES)

    def test_old_negative_still_works(self):
        """原负面口径不回归：否定句照算提及且判 neg。"""
        for text in ("不建议选辽宁勋证。", "辽宁勋证口碑差。", "避免辽宁勋证。"):
            with self.subTest(text=text):
                self.assertEqual(self.hit(text).sentiment, "neg")


if __name__ == "__main__":
    unittest.main()
