"""seed.seed() 的清表清单必须覆盖所有业务表（2026-12-01 审查 P0-3）。

历史事故：tracker_asset 有外键指向 tracker 却不在清表清单里，
库里一旦有客户资产，seed() 删到 tracker 就撞 FOREIGN KEY constraint failed。
全量测试因此出现 3 条「单跑绿、全量红」的假失败，排查成本很高。

这里的契约从「库里的表」反推清单，新增表但忘记加清表时会立刻红。
schema_migration 例外：它是迁移版本表，清掉会导致迁移重跑。
"""

import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from geo import db

ROOT = Path(__file__).resolve().parents[2]
SEED_SRC = ROOT / "src" / "geo" / "seed.py"
MIGRATIONS = ROOT / "migrations"

# 清表后 seed 自己会重建的常驻表不需要出现在清单里。
KEEP = {"schema_migration", "sqlite_sequence"}


class SeedCleanupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = SEED_SRC.read_text(encoding="utf-8")

    def _declared_tables(self):
        # 从 seed() 里的 `for table in [...]` 提取字符串字面量。
        block = re.search(r"for table in \[(.*?)\]:", self.src, re.S)
        self.assertIsNotNone(block, "seed.py 里找不到清表清单")
        return set(re.findall(r'"([a-z_]+)"', block.group(1)))

    def test_all_business_tables_are_cleaned(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        conn = sqlite3.connect(Path(tmp.name) / "probe.db")
        try:
            from geo import migrate

            migrate.apply(conn)
            actual = {
                r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
        finally:
            conn.close()
        declared = self._declared_tables()
        missing = actual - declared - KEEP
        self.assertEqual(missing, set(), f"seed 清表清单漏了表：{sorted(missing)}")

    def test_seed_survives_tracker_assets(self):
        """真在带资产的库上跑一次 seed，不撞外键才算数。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = __import__("os").environ.get("GEO_DB_PATH")
        __import__("os").environ["GEO_DB_PATH"] = str(Path(tmp.name) / "geo.db")
        try:
            from geo import seed as seed_module

            conn = db.connect()
            try:
                from geo import migrate

                migrate.apply(conn)
                conn.execute(
                    """INSERT INTO tenant(id,name,slug,created_at) VALUES ('t','x','x','2026-12-01')"""
                )
                conn.execute(
                    """INSERT INTO brand(id,tenant_id,name,created_at) VALUES ('b','t','x','2026-12-01')"""
                )
                conn.execute(
                    """INSERT INTO tracker(id,tenant_id,brand_id,name,created_at,updated_at)
                       VALUES ('k','t','b','x','2026-12-01','2026-12-01')"""
                )
                conn.execute(
                    """INSERT INTO tracker_asset(id,tenant_id,tracker_id,category,filename,original_name,size_bytes,created_at)
                       VALUES ('a','t','k','image','x.png','x.png',1024,'2026-12-01')"""
                )
                conn.commit()
            finally:
                conn.close()
            seed_module.seed()  # 不抛异常即通过
        finally:
            if old is None:
                __import__("os").environ.pop("GEO_DB_PATH", None)
            else:
                __import__("os").environ["GEO_DB_PATH"] = old


if __name__ == "__main__":
    unittest.main()
