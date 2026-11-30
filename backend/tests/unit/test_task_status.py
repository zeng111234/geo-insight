"""任务状态机与状态推导（P0 口径测试）。

守三件事，每件都能被变异打红：
1. **迁移矩阵**：非法流转必须被拒。去掉 ALLOWED 里任何一条，这里会红。
2. **推导优先级**：发布记录比文章状态更权威；六阶段比 article.status 更权威。
3. **只降级不升级的合并规则**：数据更靠后时用数据，人工终态不被数据覆盖。
"""

import unittest
from datetime import date

from geo.domain import task_status as ts


class TransitionMatrixTest(unittest.TestCase):
    def test_all_statuses_have_rule_entry(self):
        """每个状态都要在 ALLOWED 里有条目，否则 can_transition 静默返回 False。"""
        for key, _ in ts.STATUSES:
            self.assertIn(key, ts.ALLOWED, f"{key} 缺流转规则")

    def test_terminal_states_have_no_exit(self):
        """已结案/已取消是终态。允许重开会覆盖历史结论。"""
        self.assertEqual(ts.ALLOWED[ts.CLOSED], frozenset())
        self.assertEqual(ts.ALLOWED[ts.CANCELLED], frozenset())

    def test_happy_path(self):
        path = [ts.TODO, ts.WRITING, ts.REVIEW, ts.PUBLISHING, ts.OBSERVING, ts.CLOSED]
        for current, target in zip(path, path[1:]):
            self.assertTrue(ts.can_transition(current, target), f"{current}→{target} 应允许")

    def test_reject_skipping_review(self):
        """写作中不能直接跳发布：没审就发是这类系统最该拦的动作。"""
        self.assertFalse(ts.can_transition(ts.WRITING, ts.PUBLISHING))

    def test_reject_todo_to_observing(self):
        self.assertFalse(ts.can_transition(ts.TODO, ts.OBSERVING))

    def test_reject_unknown_states(self):
        self.assertFalse(ts.can_transition("nope", ts.WRITING))
        self.assertFalse(ts.can_transition(ts.TODO, "nope"))

    def test_send_back_allowed(self):
        """审核打回、发布失败回头改稿都是真实动作，必须允许。"""
        self.assertTrue(ts.can_transition(ts.REVIEW, ts.WRITING))
        self.assertTrue(ts.can_transition(ts.PUBLISHING, ts.REVIEW))

    def test_blocked_is_not_dead_end(self):
        """渠道连上后要能重试，否则受阻任务只能取消。"""
        self.assertTrue(ts.can_transition(ts.BLOCKED, ts.PUBLISHING))

    def test_transitions_from_is_ordered(self):
        """界面按这个顺序出按钮，顺序来自 STATUSES，不是字典序。"""
        self.assertEqual(ts.transitions_from(ts.WRITING), [ts.TODO, ts.REVIEW, ts.CANCELLED])

    def test_labels_cover_all(self):
        for key, text in ts.STATUSES:
            self.assertEqual(ts.label(key), text)

    def test_kanban_excludes_cancelled(self):
        """已取消不进看板——否则取消的任务长期占一列。"""
        self.assertNotIn(ts.CANCELLED, ts.KANBAN_STATUSES)
        self.assertIn(ts.CLOSED, ts.KANBAN_STATUSES)


class DeriveStatusTest(unittest.TestCase):
    def test_no_article_is_todo(self):
        self.assertEqual(ts.derive_status(None, []), ts.TODO)

    def test_article_draft_is_writing(self):
        self.assertEqual(ts.derive_status({"status": "draft"}, []), ts.WRITING)

    def test_article_review_is_review(self):
        self.assertEqual(ts.derive_status({"status": "review"}, []), ts.REVIEW)

    def test_stage_review_overrides_draft_status(self):
        """六阶段走到审核，但 article.status 还是 draft：以阶段为准。

        阶段是真实推进痕迹，status 只是三态摘要。这条守住「阶段优先」，
        否则工作室里推到审核阶段，任务页还显示「写作中」。
        """
        self.assertEqual(
            ts.derive_status({"status": "draft", "stage": "review"}, []), ts.REVIEW
        )

    def test_stage_publish_is_publishing(self):
        self.assertEqual(
            ts.derive_status({"status": "draft", "stage": "publish"}, []), ts.PUBLISHING
        )

    def test_stage_research_stays_writing(self):
        """信源研究/事实证据/正文编辑都算写作中，不要提前显示待审。"""
        for stage in ("research", "evidence", "draft"):
            self.assertEqual(
                ts.derive_status({"status": "draft", "stage": stage}, []), ts.WRITING
            )

    def test_queued_publication_is_publishing(self):
        self.assertEqual(
            ts.derive_status({"status": "review"}, [{"status": "queued"}]), ts.PUBLISHING
        )

    def test_running_publication_is_publishing(self):
        self.assertEqual(
            ts.derive_status({"status": "review"}, [{"status": "running"}]), ts.PUBLISHING
        )

    def test_published_is_observing(self):
        self.assertEqual(
            ts.derive_status(
                {"status": "published"},
                [{"status": "published", "published_at": "2026-11-20T10:00:00+08:00"}],
            ),
            ts.OBSERVING,
        )

    def test_published_wins_over_draft_article(self):
        """文章状态回退到草稿，但已经真发出去过——任务不能装作没发。

        这条是「只降级不升级」的核心：数据比人工设定更靠后时采用数据。
        """
        self.assertEqual(
            ts.derive_status(
                {"status": "draft"},
                [{"status": "published", "published_at": "2026-11-20T10:00:00+08:00"}],
            ),
            ts.OBSERVING,
        )

    def test_draft_saved_is_review_not_publishing(self):
        """存进平台草稿箱对外还看不见，等人在后台点发表。

        归 REVIEW 而不是 PUBLISHING——后者会让人以为还在跑。
        """
        self.assertEqual(
            ts.derive_status({"status": "review"}, [{"status": "draft_saved"}]), ts.REVIEW
        )

    def test_all_failed_is_blocked(self):
        self.assertEqual(
            ts.derive_status(
                {"status": "review"}, [{"status": "failed"}, {"status": "blocked"}]
            ),
            ts.BLOCKED,
        )

    def test_unknown_publication_is_blocked(self):
        """unknown 需要人工到后台确认，不该显示成发布中。"""
        self.assertEqual(
            ts.derive_status({"status": "review"}, [{"status": "unknown"}]), ts.BLOCKED
        )

    def test_mixed_running_and_failed_is_publishing(self):
        """一条还在跑、一条失败：整体仍在投放环节，不是受阻。"""
        self.assertEqual(
            ts.derive_status(
                {"status": "review"}, [{"status": "running"}, {"status": "failed"}]
            ),
            ts.PUBLISHING,
        )

    def test_article_published_without_publication_rows_is_observing(self):
        """种子数据常见形态：文章标了 published 但没有 publication 行。

        没有发布记录就没有观察依据，但也不能假装结案。
        """
        self.assertEqual(ts.derive_status({"status": "published"}, []), ts.OBSERVING)


class MergeTest(unittest.TestCase):
    def test_manual_terminal_survives_data(self):
        """已结案/已取消不被数据覆盖：结论是人下的。"""
        self.assertEqual(
            ts.derive_status(
                {"status": "published"},
                [{"status": "published", "published_at": "2026-11-20T10:00:00+08:00"}],
                manual=ts.CLOSED,
            ),
            ts.CLOSED,
        )

    def test_data_forward_wins_over_manual_backward(self):
        """人工设「写作中」，但已经真发出去了 → 用数据（观察中）。"""
        self.assertEqual(
            ts.derive_status(
                {"status": "draft"},
                [{"status": "published", "published_at": "2026-11-20T10:00:00+08:00"}],
                manual=ts.WRITING,
            ),
            ts.OBSERVING,
        )

    def test_manual_forward_kept(self):
        """人工先标「发布中」再去连渠道：数据算出来是待写，保留人工值。"""
        self.assertEqual(
            ts.derive_status({"status": "draft"}, [], manual=ts.PUBLISHING), ts.PUBLISHING
        )

    def test_invalid_manual_falls_back_to_derived(self):
        self.assertEqual(
            ts.derive_status({"status": "draft"}, [], manual="garbage"), ts.WRITING
        )


class ObservationWindowTest(unittest.TestCase):
    PUBS = [{"status": "published", "published_at": "2026-11-01T10:00:00+08:00"}]

    def test_not_complete_before_window(self):
        """第 13 天（14 天窗口）还不算观察结束。"""
        self.assertFalse(ts.observation_complete(self.PUBS, 14, date(2026, 11, 14)))

    def test_complete_on_boundary_day(self):
        """第 14 天正好满：边界包含当天，不能差一天。"""
        self.assertTrue(ts.observation_complete(self.PUBS, 14, date(2026, 11, 15)))

    def test_complete_after_window(self):
        self.assertTrue(ts.observation_complete(self.PUBS, 14, date(2026, 11, 30)))

    def test_no_publication_is_not_complete(self):
        self.assertFalse(ts.observation_complete([], 14, date(2026, 12, 31)))

    def test_unpublished_rows_ignored(self):
        """只有已发布的记录才算观察起点。"""
        self.assertFalse(
            ts.observation_complete(
                [{"status": "queued", "published_at": "2026-11-01T10:00:00+08:00"}],
                14,
                date(2026, 12, 31),
            )
        )

    def test_bad_date_does_not_crash(self):
        """日期格式坏了归 False，不猜、不抛。"""
        self.assertFalse(
            ts.observation_complete(
                [{"status": "published", "published_at": "not-a-date"}], 14, date(2026, 12, 31)
            )
        )

    def test_observe_ends_on(self):
        self.assertEqual(
            ts.observe_ends_on(self.PUBS, 14), date(2026, 11, 15)
        )

    def test_observe_ends_on_without_publish(self):
        self.assertIsNone(ts.observe_ends_on([], 14))

    def test_earliest_publish_is_the_start(self):
        """多条发布取最早一次作为观察起点，不是最后一次。"""
        pubs = [
            {"status": "published", "published_at": "2026-11-10T10:00:00+08:00"},
            {"status": "published", "published_at": "2026-11-01T10:00:00+08:00"},
        ]
        self.assertEqual(ts.observe_ends_on(pubs, 14), date(2026, 11, 15))


class VerdictTest(unittest.TestCase):
    def test_verdicts_are_closed_set(self):
        self.assertEqual(
            ts.VALID_VERDICTS,
            {ts.VERDICT_PROVED, ts.VERDICT_NOT_PROVED, ts.VERDICT_ABANDONED},
        )

    def test_every_verdict_has_label(self):
        for key in ts.VALID_VERDICTS:
            self.assertIn(key, ts.VERDICT_LABELS)


if __name__ == "__main__":
    unittest.main()