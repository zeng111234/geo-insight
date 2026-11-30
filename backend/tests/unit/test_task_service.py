"""优化任务服务：建任务幂等、状态推导、流转校验、结案门槛、真实/演示过滤。

这些断言都指向「页面显示的数字与库里真实发生的事一致」。
最容易退化的三处：
1. 「生成任务」连点两次建出两条（索引会拦，但服务层要先给出 existing）；
2. 任务页显示「待写」而稿子其实已经发出去了（推导没接上发布记录）；
3. 「仅真实」开关是装饰——过滤条件写错时页面看起来一样，只有断言能抓。
"""

import tempfile
import unittest
from pathlib import Path

from geo.domain import task_status as ts
from geo.repositories import sqlite_repository as repo
from geo.services import task_service
from tests import fixtures

TENANT = fixtures.TENANT
TRACKER = fixtures.TRACKER
QUESTION = fixtures.QUESTION
NOW = fixtures.NOW


class TaskTestMixin:
    """共用夹具。

    刻意不继承 `unittest.TestCase`：继承的话 pytest 会把基类本身也当测试类收集，
    同一批断言在四个子类里各跑一遍。这里只提供 setUp/tearDown 与造数据方法。
    """

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "task.db"
        self.conn = fixtures.build_minimal_db(self.db_path)

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    # ---- 造数据 ---------------------------------------------------------

    def _article(self, aid, *, status="draft", origin="manual", tracker_id=TRACKER):
        self.conn.execute(
            """INSERT INTO article(id, tenant_id, tracker_id, question_id, title, body,
                                   status, version, origin, created_at, updated_at)
               VALUES (?, ?, ?, ?, '稿子', '正文', ?, 1, ?, ?, ?)""",
            (aid, TENANT, tracker_id, QUESTION, status, origin, NOW, NOW),
        )
        self.conn.commit()

    def _stage(self, aid, stage, status):
        self.conn.execute(
            """INSERT INTO article_stage(article_id, stage, status, updated_at)
               VALUES (?, ?, ?, ?)""",
            (aid, stage, status, NOW),
        )
        self.conn.commit()

    def _channel(self, cid="ch1"):
        self.conn.execute(
            """INSERT INTO channel_account(id, tenant_id, platform_key, platform_name,
                                           account_name, status, login_mode, last_checked_at)
               VALUES (?, ?, 'zhihu', '知乎', '企业号', 'connected', 'browser', ?)""",
            (cid, TENANT, NOW),
        )
        self.conn.commit()
        return cid

    def _publication(self, aid, status, *, published_at=None, origin="real", cid="ch1"):
        self.conn.execute(
            """INSERT INTO publication(id, article_id, channel_id, status, published_url,
                                       published_at, origin, created_at)
               VALUES (?, ?, ?, ?, 'https://zhuanlan.zhihu.com/p/1', ?, ?, ?)""",
            (f"pub-{aid}-{status}", aid, cid, status, published_at, origin, NOW),
        )
        self.conn.commit()

    def _create(self, **payload):
        data = {"title": "让这个问题被提到"}
        data.update(payload)
        return task_service.create_task(self.conn, TRACKER, TENANT, data)

    def _published_task(self, *, article_id="a1", status="published", title=None):
        """造一条已经真发布过的任务，返回 task_id。

        注意：库里人工值仍是 todo，但推导状态是 observing——
        这正是真实场景：人不会手工去点每一步。
        """
        task = self._create(title=title) if title else self._create()
        self._article(article_id, status=status)
        self._channel()
        task_service.attach_article(self.conn, task["id"], TENANT, article_id)
        self._publication(
            article_id, "published", published_at="2026-11-01T10:00:00+08:00"
        )
        return task["id"]


class TaskServiceTest(TaskTestMixin, unittest.TestCase):
    # ---- 建任务 ---------------------------------------------------------

    def test_create_returns_todo(self):
        task = self._create()
        self.assertEqual(task["status"], ts.TODO)
        self.assertFalse(task["existing"])
        self.assertEqual(task["status_label"], "待写")

    def test_create_from_question_uses_question_text_as_title(self):
        """机会转任务不给标题时用问题原文——用户记不住自己起的名，记得住问题。"""
        task = task_service.create_task(
            self.conn, TRACKER, TENANT, {"question_id": QUESTION}
        )
        self.assertEqual(task["title"], fixtures.QUESTION_TEXT)

    def test_create_rejects_unknown_priority(self):
        with self.assertRaises(task_service.TaskError) as ctx:
            self._create(priority="urgent")
        self.assertEqual(ctx.exception.code, "VALIDATION_ERROR")

    def test_create_rejects_question_from_other_tracker(self):
        """问题必须属于本对象当前生效问题集，否则归因会算到另一套问题上。"""
        self.conn.execute(
            """INSERT INTO question_set(id, tenant_id, tracker_id, name, created_at)
               VALUES ('qs-other', ?, ?, '别的问题集', ?)""",
            (TENANT, TRACKER, NOW),
        )
        self.conn.execute(
            """INSERT INTO question(id, tenant_id, question_set_id, text, normalized_text,
                                    tier, created_at)
               VALUES ('q-other', ?, 'qs-other', '别的问题', '别的问题', 'core', ?)""",
            (TENANT, NOW),
        )
        self.conn.commit()
        with self.assertRaises(task_service.TaskError) as ctx:
            self._create(question_id="q-other")
        self.assertEqual(ctx.exception.code, "QUESTION_NOT_FOUND")

    def test_create_is_idempotent_per_question(self):
        """连点「生成任务」只建一个。这是会被真的连点的操作。"""
        first = self._create(question_id=QUESTION)
        second = self._create(question_id=QUESTION)
        self.assertFalse(first["existing"])
        self.assertTrue(second["existing"])
        self.assertEqual(first["id"], second["id"])
        count = self.conn.execute("SELECT COUNT(*) FROM task").fetchone()[0]
        self.assertEqual(count, 1)

    def test_can_create_again_after_close(self):
        """结案后同一问题允许再派任务——迭代一次是正常动作。"""
        first_id = self._published_task()
        task_service.advance(
            self.conn, first_id, TENANT, ts.CLOSED, verdict=ts.VERDICT_NOT_PROVED
        )
        second = self._create(question_id=QUESTION)
        self.assertFalse(second["existing"])
        self.assertNotEqual(first_id, second["id"])

    # ---- 状态推导 -------------------------------------------------------

    def test_status_follows_article_stage(self):
        """工作室把稿子推到审核，任务页必须跟着变，不能还写「写作中」。"""
        task = self._create()
        self._article("a1", status="draft")
        self._stage("a1", "research", "done")
        self._stage("a1", "evidence", "done")
        self._stage("a1", "draft", "done")
        self._stage("a1", "review", "active")
        task_service.attach_article(self.conn, task["id"], TENANT, "a1")
        self.assertEqual(
            task_service.get_task(self.conn, task["id"], TENANT)["status"], ts.REVIEW
        )

    def test_status_follows_publication(self):
        task = self._create()
        self._article("a1", status="review")
        self._channel()
        task_service.attach_article(self.conn, task["id"], TENANT, "a1")
        self._publication("a1", "queued")
        self.assertEqual(
            task_service.get_task(self.conn, task["id"], TENANT)["status"], ts.PUBLISHING
        )

    def test_published_overrides_stale_manual_status(self):
        """人工停在「写作中」，但文章已经真发出去了 → 显示观察中。

        这条是「只降级不升级」的核心行为，变异掉合并逻辑会红。
        """
        task = self._create()
        self._article("a1", status="published")
        self._channel()
        task_service.attach_article(self.conn, task["id"], TENANT, "a1")
        self._publication("a1", "published", published_at="2026-11-01T10:00:00+08:00")
        got = task_service.get_task(self.conn, task["id"], TENANT)
        self.assertEqual(got["status"], ts.OBSERVING)
        self.assertTrue(got["status_overridden"])
        self.assertNotEqual(got["manual_status"], got["status"])

    def test_attach_article_advances_to_writing(self):
        task = self._create()
        self._article("a1")
        got = task_service.attach_article(self.conn, task["id"], TENANT, "a1")
        self.assertEqual(got["status"], ts.WRITING)
        self.assertEqual(got["article"]["id"], "a1")

    def test_attach_article_rejects_other_tenant_article(self):
        task = self._create()
        # 另一个对象下的文章：任务不能挂上去，否则归因会算错对象
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, created_at, updated_at)
               VALUES ('t-other', ?, ?, '另一个对象', ?, ?)""",
            (TENANT, fixtures.BRAND, NOW, NOW),
        )
        self.conn.commit()
        self._article("a-other", tracker_id="t-other")
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.attach_article(self.conn, task["id"], TENANT, "a-other")
        self.assertEqual(ctx.exception.code, "VALIDATION_ERROR")

    # ---- 流转 -----------------------------------------------------------

    def test_advance_rejects_illegal_transition(self):
        task = self._create()
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.advance(self.conn, task["id"], TENANT, ts.OBSERVING)
        self.assertEqual(ctx.exception.code, "ILLEGAL_TRANSITION")

    def test_advance_rejects_unknown_status(self):
        task = self._create()
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.advance(self.conn, task["id"], TENANT, "done")
        self.assertEqual(ctx.exception.code, "UNKNOWN_STATUS")

    def test_close_requires_publication(self):
        """没发过就不能结案。「未证明有效」和「根本没做」是两件事。

        走的是唯一合法入口（observing → closed）：即使状态被推到观察中，
        没有发布记录也不许结案。
        """
        task = self._create()
        task_service.advance(self.conn, task["id"], TENANT, ts.WRITING)
        task_service.advance(self.conn, task["id"], TENANT, ts.REVIEW)
        task_service.advance(self.conn, task["id"], TENANT, ts.PUBLISHING)
        task_service.advance(self.conn, task["id"], TENANT, ts.OBSERVING)
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.advance(self.conn, task["id"], TENANT, ts.CLOSED)
        self.assertEqual(ctx.exception.code, "NOT_PUBLISHED")

    def test_illegal_shortcut_to_closed_is_rejected(self):
        """publishing 直接跳结案是非法迁移，连门槛都到不了。"""
        task = self._create()
        task_service.advance(self.conn, task["id"], TENANT, ts.WRITING)
        task_service.advance(self.conn, task["id"], TENANT, ts.REVIEW)
        task_service.advance(self.conn, task["id"], TENANT, ts.PUBLISHING)
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.advance(self.conn, task["id"], TENANT, ts.CLOSED)
        self.assertEqual(ctx.exception.code, "ILLEGAL_TRANSITION")

    def test_close_requires_verdict(self):
        task_id = self._published_task()
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.advance(self.conn, task_id, TENANT, ts.CLOSED)
        self.assertEqual(ctx.exception.code, "VERDICT_REQUIRED")

    def test_close_with_verdict_records_it(self):
        task_id = self._published_task()
        closed = task_service.advance(
            self.conn, task_id, TENANT, ts.CLOSED, verdict=ts.VERDICT_PROVED
        )
        self.assertEqual(closed["status"], ts.CLOSED)
        self.assertEqual(closed["close_verdict"], ts.VERDICT_PROVED)
        self.assertEqual(closed["close_verdict_label"], "已证明有效")
        self.assertIsNotNone(closed["closed_at"])

    def test_advance_writes_event(self):
        """「这篇为什么卡住了」只能靠事件回答，不记读但必须记流转。"""
        task = self._create()
        task_service.advance(self.conn, task["id"], TENANT, ts.WRITING, note="开始写")
        got = task_service.get_task(self.conn, task["id"], TENANT)
        self.assertEqual(len(got["events"]), 2)  # 创建 + 流转
        self.assertEqual(got["events"][0]["to_status"], ts.WRITING)
        self.assertEqual(got["events"][0]["note"], "开始写")

    # ---- 编辑与删除 -----------------------------------------------------

    def test_update_changes_owner_and_due(self):
        task = self._create()
        got = task_service.update_task(
            self.conn, task["id"], TENANT, {"owner": "张伟", "due_at": "2026-12-01"}
        )
        self.assertEqual(got["owner"], "张伟")
        self.assertEqual(got["due_at"], "2026-12-01")

    def test_update_cannot_change_status(self):
        """status 必须走 advance，否则事件时间线会缺口。"""
        task = self._create()
        got = task_service.update_task(self.conn, task["id"], TENANT, {"status": ts.CLOSED})
        self.assertEqual(got["status"], ts.TODO)

    def test_update_rejected_after_close(self):
        task_id = self._published_task()
        task_service.advance(
            self.conn, task_id, TENANT, ts.CLOSED, verdict=ts.VERDICT_ABANDONED
        )
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.update_task(self.conn, task_id, TENANT, {"owner": "别人"})
        self.assertEqual(ctx.exception.code, "STATE_CONFLICT")

    def test_delete_refuses_when_published(self):
        """删掉有发布记录的任务会丢效果归因，必须拦住并给出替代动作。"""
        task = self._create()
        self._article("a1", status="published")
        self._channel()
        task_service.attach_article(self.conn, task["id"], TENANT, "a1")
        self._publication("a1", "published", published_at="2026-11-01T10:00:00+08:00")
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.delete_task(self.conn, task["id"], TENANT)
        self.assertEqual(ctx.exception.code, "HAS_PUBLICATIONS")

    def test_delete_removes_events(self):
        task = self._create()
        task_service.delete_task(self.conn, task["id"], TENANT)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM task").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM task_event").fetchone()[0], 0)

    # ---- 跨租户 ---------------------------------------------------------

    def test_get_task_other_tenant_is_404(self):
        """知道 id 也读不了别人的任务（H2-4 补过的洞不能在新接口上重犯）。"""
        task = self._create()
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.get_task(self.conn, task["id"], "other-tenant")
        self.assertEqual(ctx.exception.code, "NOT_FOUND")

    def test_delete_task_other_tenant_is_404(self):
        task = self._create()
        with self.assertRaises(task_service.TaskError) as ctx:
            task_service.delete_task(self.conn, task["id"], "other-tenant")
        self.assertEqual(ctx.exception.code, "NOT_FOUND")


class ProvenanceFilterTest(TaskTestMixin, unittest.TestCase):
    """「仅真实」开关：演示任务必须真的被过滤掉，不能只是视觉变化。"""

    def test_demo_article_task_excluded_from_real_view(self):
        task = self._create()
        self._article("a-demo", origin="seed")
        task_service.attach_article(self.conn, task["id"], TENANT, "a-demo")

        all_view = task_service.list_tasks(self.conn, TRACKER, TENANT, data="all")
        real_view = task_service.list_tasks(self.conn, TRACKER, TENANT, data="real")
        self.assertEqual(all_view["total"], 1)
        self.assertEqual(real_view["total"], 0)

    def test_real_article_task_kept_in_real_view(self):
        task = self._create()
        self._article("a-real", origin="manual")
        task_service.attach_article(self.conn, task["id"], TENANT, "a-real")
        real_view = task_service.list_tasks(self.conn, TRACKER, TENANT, data="real")
        self.assertEqual(real_view["total"], 1)

    def test_unknown_origin_not_counted_as_real(self):
        """判不出来就不冒充真实——这是 data_provenance 的诚实原则。"""
        task = self._create()
        self._article("a-unknown", origin="unknown")
        task_service.attach_article(self.conn, task["id"], TENANT, "a-unknown")
        real_view = task_service.list_tasks(self.conn, TRACKER, TENANT, data="real")
        self.assertEqual(real_view["total"], 0)

    def test_demo_publication_excludes_task_from_real_view(self):
        """真实文章上挂了演示发布记录，整体也不算真实。"""
        task = self._create()
        self._article("a1", origin="manual")
        self._channel()
        task_service.attach_article(self.conn, task["id"], TENANT, "a1")
        self._publication("a1", "published", published_at="2026-11-01T10:00:00+08:00", origin="seed")
        real_view = task_service.list_tasks(self.conn, TRACKER, TENANT, data="real")
        self.assertEqual(real_view["total"], 0)

    def test_todo_task_without_article_is_demo(self):
        """还没写稿的演示任务不算真实：否则演示库切「仅真实」还剩一条，
        用户会以为那是真实在做的事。"""
        self.conn.execute(
            """INSERT INTO task(id, tenant_id, tracker_id, question_id, title, status,
                                source, created_at, updated_at)
               VALUES ('t-seed', ?, ?, NULL, '演示任务', 'todo', 'seed', ?, ?)""",
            (TENANT, TRACKER, NOW, NOW),
        )
        self.conn.commit()
        real_view = task_service.list_tasks(self.conn, TRACKER, TENANT, data="real")
        self.assertEqual(real_view["total"], 0)

    def test_todo_task_created_manually_is_real(self):
        """手建的无稿任务是真实在办的事，必须出现在「仅真实」里。"""
        task_service.create_task(
            self.conn, TRACKER, TENANT, {"title": "手建任务", "source": "manual"}
        )
        real_view = task_service.list_tasks(self.conn, TRACKER, TENANT, data="real")
        self.assertEqual(real_view["total"], 1)

    def test_provenance_kind_per_task(self):
        demo = self._create(title="演示任务")
        self._article("a-demo", origin="seed")
        task_service.attach_article(self.conn, demo["id"], TENANT, "a-demo")
        got = task_service.get_task(self.conn, demo["id"], TENANT)
        self.assertEqual(got["provenance"]["kind"], "demo")

        real = self._create(title="真实任务")
        self._article("a-real", origin="manual")
        task_service.attach_article(self.conn, real["id"], TENANT, "a-real")
        got = task_service.get_task(self.conn, real["id"], TENANT)
        self.assertEqual(got["provenance"]["kind"], "real")

    def test_provenance_summary_counts(self):
        self._create(title="手建无稿")
        task = self._create(title="演示")
        self._article("a-demo", origin="seed")
        task_service.attach_article(self.conn, task["id"], TENANT, "a-demo")
        listing = task_service.list_tasks(self.conn, TRACKER, TENANT)
        # 有稿的按文章来源算演示，无稿的按任务来源算（manual=真实）
        self.assertEqual(listing["provenance"].get("seed"), 1)
        self.assertEqual(listing["provenance"].get("manual"), 1)


class ListAndBoardTest(TaskTestMixin, unittest.TestCase):
    def test_columns_match_items(self):
        """看板列头数字必须等于明细行数，否则切筛选时看起来像 bug。"""
        for i in range(3):
            self._create(title=f"任务{i}")
        listing = task_service.list_tasks(self.conn, TRACKER, TENANT)
        total = sum(c["count"] for c in listing["columns"]) + listing["cancelled"]
        self.assertEqual(total, 3)
        self.assertEqual(
            [c["key"] for c in listing["columns"]], list(ts.KANBAN_STATUSES)
        )

    def test_column_counts_use_derived_status(self):
        """库里存的是人工值，看板显示的是推导值，两者不能混用。"""
        task = self._create(title="已发")
        self._article("a1", status="published")
        self._channel()
        task_service.attach_article(self.conn, task["id"], TENANT, "a1")
        self._publication("a1", "published", published_at="2026-11-01T10:00:00+08:00")
        listing = task_service.list_tasks(self.conn, TRACKER, TENANT)
        observing = next(c for c in listing["columns"] if c["key"] == ts.OBSERVING)
        self.assertEqual(observing["count"], 1)

    def test_cancelled_not_on_board(self):
        task = self._create()
        task_service.advance(self.conn, task["id"], TENANT, ts.CANCELLED)
        listing = task_service.list_tasks(self.conn, TRACKER, TENANT)
        self.assertEqual(listing["cancelled"], 1)
        self.assertEqual(sum(c["count"] for c in listing["columns"]), 0)

    def test_query_matches_question_text(self):
        """用户记得住问题原文，记不住自己起的任务名。"""
        task = self._create(question_id=QUESTION)
        task_service.update_task(self.conn, task["id"], TENANT, {"title": "随便起的名字"})
        listing = task_service.list_tasks(self.conn, TRACKER, TENANT, query="律所")
        self.assertEqual(listing["total"], 1)

    def test_status_filter(self):
        self._create(title="待写")
        writing = self._create(title="写作中")
        self._article("a1")
        task_service.attach_article(self.conn, writing["id"], TENANT, "a1")
        listing = task_service.list_tasks(self.conn, TRACKER, TENANT, status=ts.WRITING)
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["items"][0]["title"], "写作中")

    def test_unknown_status_filter_rejected(self):
        with self.assertRaises(task_service.TaskError):
            task_service.list_tasks(self.conn, TRACKER, TENANT, status="done")

    def test_observation_window_reported(self):
        task = self._create()
        self._article("a1", status="published")
        self._channel()
        task_service.attach_article(self.conn, task["id"], TENANT, "a1")
        self._publication("a1", "published", published_at="2026-11-01T10:00:00+08:00")
        got = task_service.get_task(self.conn, task["id"], TENANT)
        self.assertEqual(got["observation"]["ends_on"], "2026-11-15")
        self.assertTrue(got["observation"]["complete"])

    def test_allowed_transitions_match_state(self):
        task = self._create()
        got = task_service.get_task(self.conn, task["id"], TENANT)
        self.assertEqual(got["allowed_transitions"], ts.transitions_from(ts.TODO))


class QuestionTaskMapTest(TaskTestMixin, unittest.TestCase):
    def test_map_reports_open_tasks(self):
        """机会页要靠这个显示「已派任务」，避免反复点生成。"""
        self._create(question_id=QUESTION)
        mapping = task_service.question_task_map(self.conn, TRACKER, TENANT)
        self.assertEqual(mapping[QUESTION]["total"], 1)
        self.assertEqual(mapping[QUESTION]["open"], 1)


if __name__ == "__main__":
    unittest.main()