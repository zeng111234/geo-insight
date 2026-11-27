"""密码哈希与本地持久化 session。

这些是安全相关的最小单元，断言要具体到"哪种坏输入必须被拒绝"，
而不是"能登录就行"。
"""

import json
import tempfile
import time
import unittest
from pathlib import Path

from geo.services import auth_service
from geo.settings import PROJECT_ROOT, settings


class PasswordTest(unittest.TestCase):
    def test_roundtrip(self):
        stored = auth_service.hash_password("correct horse battery staple")
        self.assertTrue(auth_service.verify_password("correct horse battery staple", stored))

    def test_wrong_password_rejected(self):
        stored = auth_service.hash_password("right")
        self.assertFalse(auth_service.verify_password("wrong", stored))
        self.assertFalse(auth_service.verify_password("", stored))

    def test_same_password_gets_different_salt(self):
        first = auth_service.hash_password("same")
        second = auth_service.hash_password("same")
        self.assertNotEqual(first, second)
        self.assertTrue(auth_service.verify_password("same", first))
        self.assertTrue(auth_service.verify_password("same", second))

    def test_stored_format_is_self_describing(self):
        stored = auth_service.hash_password("x")
        parts = stored.split("$")
        self.assertEqual(len(parts), 6)
        self.assertEqual(parts[0], "scrypt")
        self.assertEqual(int(parts[1]), auth_service.SCRYPT_N)

    def test_malformed_or_missing_hash_is_rejected_not_crashed(self):
        for bad in (None, "", "plaintext", "bcrypt$1$2$3$4$5", "scrypt$bad$$$$"):
            self.assertFalse(auth_service.verify_password("x", bad), bad)

    def test_tampered_digest_is_rejected(self):
        stored = auth_service.hash_password("x")
        head, digest = stored.rsplit("$", 1)
        tampered = head + "$" + ("0" * len(digest))
        self.assertFalse(auth_service.verify_password("x", tampered))

    def test_empty_password_cannot_be_hashed(self):
        with self.assertRaises(ValueError):
            auth_service.hash_password("")


class SessionTest(unittest.TestCase):
    def setUp(self):
        auth_service.clear_sessions()
        self.addCleanup(auth_service.clear_sessions)
        self.user = {
            "id": "u1",
            "email": "a@b.c",
            "role": "admin",
            "tenant_id": "t1",
        }

    def test_create_and_get(self):
        token, ttl = auth_service.create_session(self.user)
        self.assertGreater(ttl, 0)
        session = auth_service.get_session(token)
        self.assertEqual(session["email"], "a@b.c")
        self.assertEqual(session["tenant_id"], "t1")

    def test_unknown_token_returns_none(self):
        self.assertIsNone(auth_service.get_session("nope"))
        self.assertIsNone(auth_service.get_session(None))

    def test_destroy(self):
        token, _ = auth_service.create_session(self.user)
        self.assertTrue(auth_service.destroy_session(token))
        self.assertIsNone(auth_service.get_session(token))
        self.assertFalse(auth_service.destroy_session(token))

    def test_expired_session_is_rejected_and_cleaned(self):
        token, _ = auth_service.create_session(self.user)
        # 直接把过期时间拨到过去：这是唯一需要碰内部状态的用例，
        # 因为 settings 是 frozen dataclass，改不了 session_hours。
        auth_service._SESSIONS[token]["expires_at"] = time.time() - 1

        self.assertIsNone(auth_service.get_session(token))
        self.assertNotIn(token, auth_service._SESSIONS)

    def test_tokens_are_not_guessable(self):
        first, _ = auth_service.create_session(self.user)
        second, _ = auth_service.create_session(self.user)
        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(first), 32)


class SessionPersistenceTest(unittest.TestCase):
    """会话跨进程重启：落盘 + 重新加载，用户不必每次更新都重登。

    用临时目录隔离 session 文件，绝不碰真实 geo.db 旁的会话。
    """

    def setUp(self):
        self._real_file = auth_service.session_file
        self._tmp = tempfile.TemporaryDirectory()
        self.file = Path(self._tmp.name) / "session.json"
        auth_service.session_file = lambda: self.file
        auth_service.clear_sessions()
        self.addCleanup(self._restore)

    def _restore(self):
        auth_service.clear_sessions()
        auth_service.session_file = self._real_file
        self._tmp.cleanup()

    def _simulate_restart(self):
        """模拟服务重启：内存会话清空，再从磁盘加载。"""
        auth_service._SESSIONS.clear()
        auth_service._load_sessions()

    def test_session_survives_restart(self):
        token, _ = auth_service.create_session({
            "id": "u1", "email": "a@b.c", "role": "admin", "tenant_id": "t1"
        })
        self.assertTrue(self.file.is_file(), "会话没落盘")
        self._simulate_restart()
        restored = auth_service.get_session(token)
        self.assertIsNotNone(restored, "重启后会话丢失，用户得重新登录")
        self.assertEqual(restored["email"], "a@b.c")
        self.assertEqual(restored["csrf_token"],
                         json.loads(self.file.read_text(encoding="utf-8"))[token]["csrf_token"])

    def test_destroyed_session_stays_gone_after_restart(self):
        token, _ = auth_service.create_session({
            "id": "u1", "email": "a@b.c", "role": "admin", "tenant_id": "t1"
        })
        auth_service.destroy_session(token)
        self._simulate_restart()
        self.assertIsNone(auth_service.get_session(token), "退出登录后重启又被认回来了")

    def test_corrupt_file_degrades_to_empty_not_crash(self):
        self.file.write_text("{not json", encoding="utf-8")
        auth_service._SESSIONS.clear()
        auth_service._load_sessions()  # 不该抛异常
        self.assertEqual(auth_service._SESSIONS, {})

    def test_expired_session_dropped_on_load(self):
        token, _ = auth_service.create_session({
            "id": "u1", "email": "a@b.c", "role": "admin", "tenant_id": "t1"
        })
        data = json.loads(self.file.read_text(encoding="utf-8"))
        data[token]["expires_at"] = time.time() - 1
        self.file.write_text(json.dumps(data), encoding="utf-8")
        self._simulate_restart()
        self.assertIsNone(auth_service.get_session(token))

    def test_session_file_ignored_by_git(self):
        """session.json 含登录 token，等同凭证，绝不能被提交进仓库。"""
        gitignore = (Path(PROJECT_ROOT) / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("session.json", gitignore, "会话文件没进 .gitignore")

    def test_session_file_follows_database_dir(self):
        """默认会话文件必须在数据库同目录，否则不同库的登录态会串。"""
        real_impl = self._real_file()
        expected = Path(settings.database_path).resolve().parent / "session.json"
        self.assertEqual(real_impl, expected)


class EnsureAdminOnMigratedEmptyDbTest(unittest.TestCase):
    """回归:「迁移过但没 seed」的库上建管理员曾直接 FK 崩。

    pytest 的临时库(tests/__init__.py 把 GEO_DB_PATH 指过去)就是这种状态:
    schema 由迁移链建出来、但没有租户行。ensure_admin_password 插 app_user
    时外键指向 tenant,曾经在这里 IntegrityError,连 create_app/import app
    都起不来,三个集成测试模块在收集阶段一起红。修法是插用户前把默认租户
    自愈出来;租户已存在时必须原样不动(不能重复插)。
    """

    def setUp(self):
        import sqlite3
        import tempfile

        from geo import migrate

        self._tmp = tempfile.TemporaryDirectory()
        conn = sqlite3.connect(Path(self._tmp.name) / "empty.db")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        migrate.apply(conn)
        self.conn = conn

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()

    def test_creates_tenant_and_admin_together(self):
        result = auth_service.ensure_admin_password(self.conn)

        self.assertEqual(result, "created")
        tenant = self.conn.execute(
            "SELECT id, slug FROM tenant WHERE id = ?", (settings.default_tenant_id,)
        ).fetchone()
        self.assertIsNotNone(tenant, "默认租户没有被自愈出来")
        user = self.conn.execute(
            "SELECT tenant_id FROM app_user WHERE email = ?", (settings.admin_email,)
        ).fetchone()
        self.assertIsNotNone(user)
        self.assertEqual(user["tenant_id"], settings.default_tenant_id)

    def test_rerun_neither_duplicates_tenant_nor_touches_password(self):
        first = auth_service.ensure_admin_password(self.conn)
        second = auth_service.ensure_admin_password(self.conn)

        self.assertEqual((first, second), ("created", "unchanged"))
        tenants = self.conn.execute("SELECT COUNT(*) AS n FROM tenant").fetchone()["n"]
        self.assertEqual(tenants, 1)
        users = self.conn.execute("SELECT COUNT(*) AS n FROM app_user").fetchone()["n"]
        self.assertEqual(users, 1)


class AdminPasswordCliContractTest(unittest.TestCase):
    """显式改密脚本：已有库的密码不会被 ensure_admin_password 覆盖，必须有 CLI 入口。

    2026-11-27 把演示密码换成简单值（admin123）：只改 settings 常量对已有库无效，
    当时靠这条脚本改 hash 才真正生效。契约守住「显式 --set + 写后回读校验」，
    防止有人退回「改常量就以为改了密码」的假闭环。
    """

    @classmethod
    def setUpClass(cls):
        cls.src = (
            Path(PROJECT_ROOT) / "backend" / "scripts" / "admin_password.py"
        ).read_text(encoding="utf-8")

    def test_explicit_set_and_readback(self):
        self.assertIn("--set", self.src, "缺显式改密入口")
        self.assertIn("auth_service.hash_password", self.src, "没走同一套 scrypt hash")
        self.assertIn("auth_service.verify_password", self.src, "写完没回读校验")
        self.assertIn("UPDATE app_user SET password_hash", self.src, "没改密码列")

    def test_rename_account_has_readback_and_collision_guard(self):
        """改账号名：显式入口 + 占用检查 + 回读，旧账号立即失效。"""
        self.assertIn("--rename-to", self.src, "缺显式改账号入口")
        self.assertIn("UPDATE app_user SET email", self.src, "没改账号列")
        self.assertIn("已被占用", self.src, "缺账号占用检查，会把两个账号改成同值")

    def test_does_not_print_secret(self):
        self.assertNotIn("print(args.set)", self.src, "不能回显新密码")


if __name__ == "__main__":
    unittest.main()
