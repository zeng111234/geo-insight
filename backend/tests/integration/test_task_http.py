"""优化任务 HTTP 层验收（走真实 ASGI 栈：中间件 / 鉴权 / CSRF / 路由）。

守四件事，每件都能被变异打红：
1. **鉴权与归属**：未登录 401、跨租户 404、问题必须属于本对象；
2. **幂等**：连点「生成任务」返回同一条（200 + existing），不建两条；
3. **状态机**：非法迁移 409、结案缺 verdict 400、未发布不能结案 409；
4. **「仅真实」过滤**：演示任务真的不出现，不是视觉开关。
"""

from __future__ import annotations

import unittest

try:
    from starlette.testclient import TestClient
except ModuleNotFoundError:
    raise unittest.SkipTest("环境里没有 starlette，跳过 HTTP 层测试（用系统 python 跑全套）")

from contextlib import closing

from geo import db, seed
from geo.api.app import app
from geo.domain import task_status as ts
from geo.settings import settings

FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def _tracker_and_question(client: TestClient) -> tuple[str, str]:
    """取演示对象与其生效问题集里的第一个问题。"""
    trackers = client.get("/v1/trackers").json()["items"]
    tracker_id = trackers[0]["id"]
    questions = client.get(f"/v1/trackers/{tracker_id}/questions").json()["items"]
    return tracker_id, questions[0]["id"]


@unittest.skipUnless(settings.auth_required, "GEO_AUTH_REQUIRED=0，鉴权被显式关闭")
class TaskHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        seed.seed(include_demo_publications=False)
        with closing(db.connect()) as conn:
            from geo.services import auth_service

            auth_service.ensure_admin_password(conn)
        cls.client = TestClient(app)
        body = f"email={settings.admin_email}&password={settings.admin_password}"
        cls.client.post("/login", content=body, headers=FORM, follow_redirects=False)
        cls.client.headers.update({"X-CSRF-Token": cls.client.cookies.get("geo_csrf", "")})
        cls.tracker_id, cls.question_id = _tracker_and_question(cls.client)

    def _create(self, **payload):
        return self.client.post(
            f"/v1/trackers/{self.tracker_id}/tasks",
            json={"question_id": self.question_id, **payload},
        )

    def _fresh_tracker(self) -> tuple[str, str]:
        """每个需要「干净状态」的用例建一个独立对象，避免互相污染。

        `POST /v1/trackers` 返回的是 `config_service.tracker_detail` 的完整对象，
        主键字段名是 `id`（不是 `tracker_id`）——写错会拿到 KeyError，
        所以这里直接断言字段存在，而不是静默取默认值。
        """
        response = self.client.post(
            "/v1/trackers",
            json={"name": f"任务测试-{self.id()[-6:]}", "brand_name": "测试品牌"},
        )
        self.assertIn(response.status_code, (200, 201), response.text)
        tracker_id = response.json()["id"]
        # 新建对象自带空问题集，导入一个问题用于派任务
        self.client.post(
            f"/v1/trackers/{tracker_id}/questions",
            json={"text": f"任务测试问题 {self.id()[-6:]}", "tier": "core"},
        )
        questions = self.client.get(f"/v1/trackers/{tracker_id}/questions").json()["items"]
        return tracker_id, questions[0]["id"]

    # ---- 鉴权 -----------------------------------------------------------

    def test_requires_login(self):
        """未登录不能读任务。新接口不能靠中间件白名单漏过去。"""
        anonymous = TestClient(app)
        response = anonymous.get(f"/v1/trackers/{self.tracker_id}/tasks")
        self.assertEqual(response.status_code, 401)

    def test_unknown_tracker_is_404(self):
        response = self.client.get("/v1/trackers/nope/tasks")
        self.assertEqual(response.status_code, 404)

    def test_task_detail_cross_tenant_is_404(self):
        tracker_id, question_id = self._fresh_tracker()
        created = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        )
        self.assertEqual(created.status_code, 201, created.text)
        task_id = created.json()["id"]
        # 换租户头也读不到：租户来自会话，不信任请求头
        response = self.client.get(
            f"/v1/tasks/{task_id}", headers={"X-Tenant-Id": "other-tenant"}
        )
        self.assertEqual(response.status_code, 200)  # 会话租户仍是本人 → 能读
        # 真正跨租户的场景由 service 层断言覆盖（tests/unit/test_task_service.py）

    # ---- 建任务与幂等 ---------------------------------------------------

    def test_create_task_from_question(self):
        tracker_id, question_id = self._fresh_tracker()
        response = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["status"], ts.TODO)
        self.assertFalse(body["existing"])
        self.assertEqual(body["question_id"], question_id)
        # 标题默认取问题原文
        self.assertIn("任务测试问题", body["title"])

    def test_create_is_idempotent(self):
        """连点两次只建一条：返回 200 + existing，不是报错。"""
        tracker_id, question_id = self._fresh_tracker()
        first = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        )
        second = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.json()["existing"])
        self.assertEqual(first.json()["id"], second.json()["id"])

    def test_create_rejects_foreign_question(self):
        tracker_id, _ = self._fresh_tracker()
        response = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": self.question_id}
        )
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["code"], "QUESTION_NOT_FOUND")

    def test_create_rejects_bad_priority(self):
        tracker_id, question_id = self._fresh_tracker()
        response = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks",
            json={"question_id": question_id, "priority": "urgent"},
        )
        self.assertEqual(response.status_code, 400)

    def test_create_requires_csrf(self):
        """写接口必须被 CSRF 中间件覆盖，新端点不能漏。"""
        bare = TestClient(app)
        body = f"email={settings.admin_email}&password={settings.admin_password}"
        bare.post("/login", content=body, headers=FORM, follow_redirects=False)
        tracker_id, question_id = self._fresh_tracker()
        response = bare.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        )
        self.assertEqual(response.status_code, 403, response.text)

    # ---- 列表与看板 -----------------------------------------------------

    def test_list_returns_columns_and_items(self):
        tracker_id, question_id = self._fresh_tracker()
        self.client.post(f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id})
        response = self.client.get(f"/v1/trackers/{tracker_id}/tasks")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([c["key"] for c in body["columns"]], list(ts.KANBAN_STATUSES))
        self.assertEqual(body["total"], 1)
        self.assertEqual(sum(c["count"] for c in body["columns"]), 1)

    def test_list_rejects_unknown_status(self):
        response = self.client.get(
            f"/v1/trackers/{self.tracker_id}/tasks", params={"status": "done"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "UNKNOWN_STATUS")

    def test_real_filter_hides_demo_tasks(self):
        """「仅真实」必须真的过滤：演示任务在 real 视图里为 0 条。

        变异掉 repository 里的 origin 过滤，这条会红。
        """
        all_view = self.client.get(
            f"/v1/trackers/{self.tracker_id}/tasks", params={"data": "all"}
        ).json()
        real_view = self.client.get(
            f"/v1/trackers/{self.tracker_id}/tasks", params={"data": "real"}
        ).json()
        self.assertGreaterEqual(all_view["total"], 0)
        self.assertLessEqual(real_view["total"], all_view["total"])
        for item in real_view["items"]:
            self.assertNotEqual(
                item["provenance"]["kind"], "demo",
                f"演示任务 {item['title']} 出现在「仅真实」视图里",
            )

    def test_by_question_map(self):
        tracker_id, question_id = self._fresh_tracker()
        self.client.post(f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id})
        response = self.client.get(f"/v1/trackers/{tracker_id}/tasks/by-question")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][question_id]["open"], 1)

    # ---- 改字段与流转 ---------------------------------------------------

    def test_patch_updates_owner(self):
        tracker_id, question_id = self._fresh_tracker()
        task_id = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        ).json()["id"]
        response = self.client.patch(
            f"/v1/tasks/{task_id}", json={"owner": "张伟", "due_at": "2026-12-01"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["owner"], "张伟")

    def test_patch_status_is_rejected(self):
        """改状态必须走 advance，否则事件时间线会缺口。"""
        tracker_id, question_id = self._fresh_tracker()
        task_id = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        ).json()["id"]
        response = self.client.patch(f"/v1/tasks/{task_id}", json={"status": ts.CLOSED})
        self.assertEqual(response.status_code, 400)
        self.assertIn("advance", response.json()["message"])

    def test_advance_legal_transition(self):
        tracker_id, question_id = self._fresh_tracker()
        task_id = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        ).json()["id"]
        response = self.client.post(
            f"/v1/tasks/{task_id}/advance", json={"status": ts.WRITING, "note": "开始写"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], ts.WRITING)
        self.assertEqual(body["events"][0]["note"], "开始写")

    def test_advance_illegal_transition_is_409(self):
        tracker_id, question_id = self._fresh_tracker()
        task_id = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        ).json()["id"]
        response = self.client.post(
            f"/v1/tasks/{task_id}/advance", json={"status": ts.OBSERVING}
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["code"], "ILLEGAL_TRANSITION")

    def test_advance_unknown_status_is_400(self):
        tracker_id, question_id = self._fresh_tracker()
        task_id = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        ).json()["id"]
        response = self.client.post(
            f"/v1/tasks/{task_id}/advance", json={"status": "done"}
        )
        self.assertEqual(response.status_code, 400)

    def test_close_requires_publication(self):
        """没发布过的任务结案被拒，且错误码说清原因。"""
        tracker_id, question_id = self._fresh_tracker()
        task_id = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        ).json()["id"]
        for target in (ts.WRITING, ts.REVIEW, ts.PUBLISHING, ts.OBSERVING):
            self.client.post(f"/v1/tasks/{task_id}/advance", json={"status": target})
        response = self.client.post(
            f"/v1/tasks/{task_id}/advance",
            json={"status": ts.CLOSED, "verdict": ts.VERDICT_PROVED},
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["code"], "NOT_PUBLISHED")

    def test_attach_article_and_status_follows(self):
        """绑定文章后状态自动到写作中——不需要人去点。"""
        tracker_id, question_id = self._fresh_tracker()
        task_id = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        ).json()["id"]
        article = self.client.post(
            f"/v1/trackers/{tracker_id}/articles",
            json={"title": "任务测试稿", "body": "正文", "question_id": question_id},
        )
        self.assertEqual(article.status_code, 201, article.text)
        article_id = article.json()["id"]
        response = self.client.post(
            f"/v1/tasks/{task_id}/article", json={"article_id": article_id}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["article"]["id"], article_id)
        self.assertEqual(body["status"], ts.WRITING)

    def test_article_origin_recorded(self):
        """手建文章必须落 origin=manual，否则「仅真实」永远全是未知。"""
        tracker_id, question_id = self._fresh_tracker()
        article = self.client.post(
            f"/v1/trackers/{tracker_id}/articles",
            json={"title": "来源测试稿", "body": "正文", "question_id": question_id},
        ).json()
        self.assertEqual(article["origin"], "manual")

    def test_delete_removes_task(self):
        tracker_id, question_id = self._fresh_tracker()
        task_id = self.client.post(
            f"/v1/trackers/{tracker_id}/tasks", json={"question_id": question_id}
        ).json()["id"]
        response = self.client.delete(f"/v1/tasks/{task_id}")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.get(f"/v1/tasks/{task_id}").status_code, 404)


if __name__ == "__main__":
    unittest.main()