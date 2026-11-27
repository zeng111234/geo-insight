"""同平台多发布账号单测：创建、列举、删除保护、租户隔离。

背景：007 迁移已去掉 UNIQUE(tenant,platform)，库层允许同平台多账号；
缺的是 create/delete 仓库函数与 API。这里守仓库层的语义正确：
1. 同平台能存多个账号（原来的限制已解除）；
2. 有发布记录的账号不能删（保住归因链，publication 有 FK）；
3. 删除限定 tenant，不能跨租户删。
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from geo.repositories import sqlite_repository as repo
from tests import fixtures

TENANT = fixtures.TENANT
OTHER_TENANT = "99999999-9999-9999-9999-999999999999"


class MultiChannelAccountTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "t.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        self.addCleanup(self.conn.close)

    def _seed_channel(self, key="wechat", name="微信公众号", account=None):
        return repo.create_channel(self.conn, TENANT, key, name, account)

    def test_create_two_accounts_on_same_platform(self):
        a = self._seed_channel(account="企业号")
        b = self._seed_channel(account="个人号")
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(a["platform_key"], b["platform_key"])
        rows = [c for c in repo.list_channels(self.conn, TENANT) if c["platform_key"] == "wechat"]
        self.assertEqual(len(rows), 2, "同平台应能存两个账号")
        self.assertEqual({c["account_name"] for c in rows}, {"企业号", "个人号"})

    def test_new_account_starts_disconnected(self):
        a = self._seed_channel(account="新号")
        self.assertEqual(a["status"], "disconnected")
        self.assertIsNone(a["login_mode"])

    def test_delete_rejected_when_publications_exist(self):
        a = self._seed_channel(account="有发布记录")
        # 造一条最小文章 + publication 指向该账号
        art_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        now = "2026-11-27T00:00:00+08:00"
        self.conn.execute(
            """INSERT INTO article(id, tracker_id, tenant_id, title, body, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'draft', ?, ?)""",
            (art_id, fixtures.TRACKER, TENANT, "测试", "正文", now, now),
        )
        self.conn.execute(
            """INSERT INTO publication(id, article_id, channel_id, status, created_at)
               VALUES (?, ?, ?, 'queued', ?)""",
            ("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", art_id, a["id"], now),
        )
        self.conn.commit()
        self.assertTrue(repo.channel_has_publications(self.conn, a["id"]))
        # 仓库层自己拒绝删（数据完整性守在最底层，不只靠 API 层）
        self.assertFalse(repo.delete_channel(self.conn, TENANT, a["id"]))
        self.assertIsNotNone(repo.get_channel(self.conn, a["id"]), "有发布记录的账号必须保留")

    def test_delete_account_without_publications(self):
        a = self._seed_channel(account="可删")
        self.assertFalse(repo.channel_has_publications(self.conn, a["id"]))
        self.assertTrue(repo.delete_channel(self.conn, TENANT, a["id"]))
        self.assertIsNone(repo.get_channel(self.conn, a["id"]))

    def test_delete_is_tenant_scoped(self):
        a = self._seed_channel(account="别人的")
        # 用别的 tenant 删，应删不掉
        self.assertFalse(repo.delete_channel(self.conn, OTHER_TENANT, a["id"]))
        self.assertIsNotNone(repo.get_channel(self.conn, a["id"]))


if __name__ == "__main__":
    unittest.main()
