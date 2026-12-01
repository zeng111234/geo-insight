"""问题写路径的租户隔离与审计（2026-12-01 审查 P0-2）。

旧路由只凭 question_id 就改/删，知道 id 就能动别人的数据，删除还不留审计。
这里走真实 TestClient 栈验证：跨租户改/删必须 404，本租户可删且写审计。
"""

import unittest
from contextlib import closing

try:
    from starlette.testclient import TestClient
except ModuleNotFoundError:
    raise unittest.SkipTest("环境里没有 starlette，跳过 HTTP 层测试")

from geo import db, seed
from geo.api.app import app
from geo.services import audit_service, auth_service
from geo.settings import settings

FORM = {"Content-Type": "application/x-www-form-urlencoded"}
TENANT = "00000000-0000-0000-0000-000000000001"
OTHER_TENANT = "00000000-0000-0000-0000-000000000099"


@unittest.skipUnless(settings.auth_required, "GEO_AUTH_REQUIRED=0，鉴权被显式关闭")
class QuestionOwnershipHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        seed.seed()
        with closing(db.connect()) as conn:
            auth_service.ensure_admin_password(conn)
            cls._create_other_tenant_question(conn)
        cls.client = TestClient(app)
        body = f"email={settings.admin_email}&password={settings.admin_password}"
        cls.client.post("/login", content=body, headers=FORM, follow_redirects=False)
        cls.client.headers.update({"X-CSRF-Token": cls.client.cookies.get("geo_csrf", "")})

    @staticmethod
    def _create_other_tenant_question(conn):
        """另建一个租户+对象+问题集+问题，模拟“看到别人 question_id”。"""
        conn.execute(
            "INSERT OR IGNORE INTO tenant(id,name,slug,created_at) VALUES (?,?,?,?)",
            (OTHER_TENANT, "其它租户", "other", "2026-12-01T10:00:00+08:00"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO brand(id,tenant_id,name,created_at) VALUES (?,?,?,?)",
            ("b9999999-9999-9999-9999-999999999999", OTHER_TENANT, "别家品牌", "2026-12-01T10:00:00+08:00"),
        )
        conn.execute(
            """INSERT OR IGNORE INTO tracker(id,tenant_id,brand_id,name,created_at,updated_at)
               VALUES (?,?,?,?,?,?)""",
            ("t9999999-9999-9999-9999-999999999999", OTHER_TENANT,
             "b9999999-9999-9999-9999-999999999999", "别家对象",
             "2026-12-01T10:00:00+08:00", "2026-12-01T10:00:00+08:00"),
        )
        conn.execute(
            """INSERT OR IGNORE INTO question_set(id,tenant_id,tracker_id,name,created_at)
               VALUES (?,?,?,?,?)""",
            ("qs999999-9999-9999-9999-999999999999", OTHER_TENANT,
             "t9999999-9999-9999-9999-999999999999", "别家问题集", "2026-12-01T10:00:00+08:00"),
        )
        conn.execute(
            """INSERT OR IGNORE INTO question(id,tenant_id,question_set_id,text,normalized_text,tier,status,created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            ("q9999999-9999-9999-9999-999999999999", OTHER_TENANT,
             "qs999999-9999-9999-9999-999999999999", "别家的隐私问题",
             "别家的隐私问题", "core", "active", "2026-12-01T10:00:00+08:00"),
        )
        conn.commit()

    def test_cross_tenant_patch_is_404(self):
        # 目标问题本来是 core，改成 long_tail——去掉校验时断言才会真的红。
        resp = self.client.patch(
            "/v1/questions/q9999999-9999-9999-9999-999999999999", json={"tier": "long_tail"}
        )
        self.assertEqual(resp.status_code, 404, "跨租户改问题必须按 404 处理")
        with closing(db.connect()) as conn:
            tier = conn.execute(
                "SELECT tier FROM question WHERE id=?", ("q9999999-9999-9999-9999-999999999999",)
            ).fetchone()["tier"]
        self.assertEqual(tier, "core", "跨租户改问题不能真的改成功")

    def test_cross_tenant_delete_is_404_and_keeps_data(self):
        resp = self.client.delete("/v1/questions/q9999999-9999-9999-9999-999999999999")
        self.assertEqual(resp.status_code, 404, "跨租户删问题必须按 404 处理")
        with closing(db.connect()) as conn:
            row = conn.execute(
                "SELECT id FROM question WHERE id=?", ("q9999999-9999-9999-9999-999999999999",)
            ).fetchone()
        self.assertIsNotNone(row, "跨租户删除不能真删掉")

    def test_delete_writes_audit(self):
        with closing(db.connect()) as conn:
            qid = conn.execute("SELECT id FROM question WHERE tenant_id=? LIMIT 1", (TENANT,)).fetchone()["id"]
            before = audit_service.count(conn, TENANT)
        resp = self.client.delete(f"/v1/questions/{qid}")
        self.assertEqual(resp.status_code, 200)
        with closing(db.connect()) as conn:
            after = audit_service.count(conn, TENANT)
            self.assertGreater(after, before, "删问题必须写审计，事后能追溯")
            rows = audit_service.recent(conn, TENANT, 10)
            self.assertTrue(any(r["action"] == "question.delete" for r in rows))


if __name__ == "__main__":
    unittest.main()
