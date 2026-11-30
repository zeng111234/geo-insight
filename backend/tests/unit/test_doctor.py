"""换机器自检脚本的回归保护：数据库分叉判定（决策 013 的守门逻辑）。

doctor.py 在 scripts/ 目录、不是包，用 importlib 从文件路径加载。
只测纯函数 stray_verdict —— 它决定「backend/geo.db 到底要不要警告」，
一旦判错，换机器时要么漏报（数据看起来丢了却没人提醒），
要么误报（空壳文件也喊分叉），两种都会误导人。
"""

import importlib.util
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

DOCTOR = Path(__file__).resolve().parents[2] / "scripts" / "doctor.py"
_spec = importlib.util.spec_from_file_location("geo_doctor_under_test", DOCTOR)
doctor = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(doctor)

# 固定"现在"，避免用真实时间导致断言随时钟漂移
_NOW = 1_800_000_000.0


def _set_mtime(path: Path, ts: float) -> None:
    os.utime(path, (ts, ts))


class StrayVerdictTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_no_stray_file_is_ok(self):
        db = self.root / "geo.db"
        stray = self.root / "backend" / "geo.db"
        level, item, detail = doctor.stray_verdict(db, stray)
        self.assertEqual(level, doctor.OK)
        self.assertEqual(item, "数据库位置")
        self.assertEqual(detail, str(db))

    def test_same_file_different_path_is_ok(self):
        """当前库就指到 backend/geo.db 时不能自己警告自己。"""
        db = self.root / "geo.db"
        db.write_bytes(b"data")
        level, item, _detail = doctor.stray_verdict(db, db)
        self.assertEqual(level, doctor.OK)
        self.assertEqual(item, "数据库位置")

    def test_empty_stray_file_is_warn_with_clear_advice(self):
        db = self.root / "geo.db"
        db.write_bytes(b"data")
        stray = self.root / "backend" / "geo.db"
        stray.parent.mkdir()
        stray.write_bytes(b"")
        level, item, detail = doctor.stray_verdict(db, stray)
        self.assertEqual(level, doctor.WARN)
        self.assertEqual(item, "数据库")
        self.assertIn("0 字节", detail)
        self.assertIn("可以", detail)  # 说清能删，不是含糊地让人自己猜

    def test_nonempty_stray_file_warns_about_fork(self):
        """有内容就必须警告分叉——具体指向哪份由时间戳分支决定，见下面两条。"""
        db = self.root / "geo.db"
        db.write_bytes(b"main data")
        stray = self.root / "backend" / "geo.db"
        stray.parent.mkdir()
        stray.write_bytes(b"old data")
        _set_mtime(stray, _NOW - 86400)
        _set_mtime(db, _NOW)
        level, item, detail = doctor.stray_verdict(db, stray)
        self.assertEqual(level, doctor.WARN)
        self.assertEqual(item, "数据库分叉")
        self.assertIn("backend/geo.db", detail)
        self.assertIn("geo.db", detail)

    def test_older_stray_file_is_named_as_the_stale_one(self):
        """分叉库更旧时要说清"它才是遗留物"，而不是把判断推回给人。"""
        db = self.root / "geo.db"
        db.write_bytes(b"main data")
        stray = self.root / "backend" / "geo.db"
        stray.parent.mkdir()
        stray.write_bytes(b"old data")
        _set_mtime(stray, _NOW - 5 * 86400)  # 分叉库旧 5 天
        _set_mtime(db, _NOW)

        level, item, detail = doctor.stray_verdict(db, stray)
        self.assertEqual(level, doctor.WARN)
        self.assertEqual(item, "数据库分叉")
        self.assertIn("旧库", detail)
        self.assertIn("5.0 天", detail)
        self.assertIn("删掉", detail)

    def test_newer_stray_file_warns_about_ongoing_fork(self):
        """分叉库反而更新 = 还有进程在按 cwd 建库，这时绝不能叫人删。"""
        db = self.root / "geo.db"
        db.write_bytes(b"main data")
        stray = self.root / "backend" / "geo.db"
        stray.parent.mkdir()
        stray.write_bytes(b"newer data")
        _set_mtime(db, _NOW - 3 * 3600)  # 主库旧 3 小时
        _set_mtime(stray, _NOW)

        level, item, detail = doctor.stray_verdict(db, stray)
        self.assertEqual(level, doctor.WARN)
        self.assertEqual(item, "数据库分叉")
        self.assertIn("还新", detail)
        self.assertIn("别直接删", detail)

    def test_fmt_age_speaks_human_units(self):
        """提示里不能出现 1234567.89 这种看不懂的秒数。"""
        self.assertEqual(doctor._fmt_age(90), "1 分钟")
        self.assertEqual(doctor._fmt_age(5400), "1.5 小时")
        self.assertEqual(doctor._fmt_age(2 * 86400), "2.0 天")
        self.assertEqual(doctor._fmt_age(-3600), "1.0 小时")  # 负数也不出负号

    def test_stray_verdict_does_not_modify_files(self):
        """自检脚本只读——测完文件必须原样。"""
        db = self.root / "geo.db"
        db.write_bytes(b"main")
        stray = self.root / "backend" / "geo.db"
        stray.parent.mkdir()
        stray.write_bytes(b"old")
        before = (db.read_bytes(), stray.read_bytes())
        doctor.stray_verdict(db, stray)
        self.assertEqual((db.read_bytes(), stray.read_bytes()), before)


if __name__ == "__main__":
    unittest.main()
