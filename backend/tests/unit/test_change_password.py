"""修改密码：单元行为 + 界面/接口契约。

改密码是不可逆操作，断言要具体到"哪种坏输入必须被拒绝"，
并且确认失败时旧密码仍然有效（不能半途把 hash 改坏了）。
"""

import sqlite3
import unittest

from geo.services import auth_service
from geo.settings import PROJECT_ROOT


class ChangePasswordTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            """CREATE TABLE app_user (
                   id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, email TEXT NOT NULL,
                   display_name TEXT NOT NULL, role TEXT NOT NULL,
                   status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL,
                   password_hash TEXT)"""
        )
        self.conn.execute(
            """INSERT INTO app_user
               (id, tenant_id, email, display_name, role, status, created_at, password_hash)
               VALUES ('u1', 't1', 'admin@example.com', '管理员', 'admin', 'active', '2026-01-01', ?)""",
            (auth_service.hash_password("admin123"),),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def _stored(self):
        return self.conn.execute(
            "SELECT password_hash FROM app_user WHERE id = 'u1'"
        ).fetchone()[0]

    def test_success_replaces_hash(self):
        auth_service.change_password(self.conn, "u1", "admin123", "newpass123")
        self.assertTrue(auth_service.verify_password("newpass123", self._stored()))
        self.assertFalse(auth_service.verify_password("admin123", self._stored()))

    def test_wrong_current_leaves_password_untouched(self):
        with self.assertRaises(ValueError) as ctx:
            auth_service.change_password(self.conn, "u1", "wrong", "newpass123")
        self.assertIn("当前密码", str(ctx.exception))
        self.assertTrue(auth_service.verify_password("admin123", self._stored()))

    def test_short_new_password_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            auth_service.change_password(self.conn, "u1", "admin123", "short")
        self.assertIn("至少 8 位", str(ctx.exception))
        self.assertTrue(auth_service.verify_password("admin123", self._stored()))

    def test_same_as_current_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            auth_service.change_password(self.conn, "u1", "admin123", "admin123")
        self.assertIn("不能与当前密码相同", str(ctx.exception))

    def test_unknown_user_rejected(self):
        with self.assertRaises(ValueError):
            auth_service.change_password(self.conn, "nobody", "admin123", "newpass123")


class ChangePasswordContractTest(unittest.TestCase):
    def test_sidebar_has_button_and_dialog(self):
        nav = (PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "nav.py").read_text(encoding="utf-8")
        self.assertIn('id="changePwdBtn"', nav, "左下角没有修改密码按钮")
        self.assertIn('id="pwdDialog"', nav, "缺修改密码弹层")
        self.assertIn("X-CSRF-Token", nav, "写请求没带 CSRF")
        self.assertNotIn("alert(", nav, "成功提示不能用 alert 阻塞自动化")

    def test_api_uses_session_identity(self):
        app = (PROJECT_ROOT / "backend" / "src" / "geo" / "api" / "app.py").read_text(encoding="utf-8")
        self.assertIn("async def change_password(", app, "缺改密接口")
        self.assertIn("request.state", app, "没从会话取用户身份")
        self.assertIn("auth/change-password", app, "改密路由没注册")

    def test_dialog_styled(self):
        css = (PROJECT_ROOT / "frontend" / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn(".pwd-dialog", css, "弹层没有样式")
        self.assertIn(".pwd-toast", css, "成功提示没有样式")


if __name__ == "__main__":
    unittest.main()
