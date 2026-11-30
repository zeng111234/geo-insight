"""启动脚本的「老库升级」提示：新功能表为空时要明说，别让人对着空页面猜。

为什么值得一条测试
------------------
迁移 022 建了 task 表，但旧库里没有任务行 —— /tasks 看板三列全空。
页面本身是对的（没数据就是没数据），用户却会以为功能坏了，去翻代码。
run.py 的 `_upgrade_hint()` 就是为了把这件事说清楚。

三个状态必须分清，判错任一个都会误导人：
  1. task 表还不存在（迁移未跑）→ 不提示（启动流程会自己迁移，重复提示是噪音）
  2. task 表存在但没有行（老库升级）→ 提示，并给出补数据的准确办法
  3. 有任务（正常）→ 不提示
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

PROBE = (
    "import sys; sys.path.insert(0, " + repr(str(BACKEND)) + "); "
    "import run; print('HINT_START'); print(run._upgrade_hint()); print('HINT_END')"
)


def _make_db(path: Path, state: str) -> None:
    """state: 'no_task_table' | 'empty_tasks' | 'has_tasks'"""
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE tracker (id TEXT PRIMARY KEY, tenant_id TEXT, name TEXT);
            CREATE TABLE answer (id TEXT PRIMARY KEY, tracker_id TEXT);
            """
        )
        conn.execute("INSERT INTO tracker VALUES ('t1','default','对象A')")
        if state != "no_task_table":
            conn.execute("CREATE TABLE task (id TEXT PRIMARY KEY)")
            if state == "has_tasks":
                conn.execute("INSERT INTO task VALUES ('k1')")
        conn.commit()
    finally:
        conn.close()


def _hint_for(state: str) -> str:
    """在子进程里跑，保证 settings 读到的是本用例的库。"""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "geo.db"
        _make_db(db, state)
        env = dict(os.environ)
        env["GEO_DB_PATH"] = str(db)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, "-c", PROBE],
            cwd=str(BACKEND),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if proc.returncode != 0:
            raise AssertionError(f"子进程失败: {proc.stderr[:400]}")
        out = proc.stdout
        if "HINT_START" not in out or "HINT_END" not in out:
            raise AssertionError(f"输出格式不对: {out[:400]}")
        return out.split("HINT_START", 1)[1].split("HINT_END", 1)[0].strip()


class UpgradeHintTest(unittest.TestCase):
    def test_no_hint_when_task_table_missing(self):
        """迁移还没跑：启动流程会自己迁移，此时提示是噪音。"""
        self.assertEqual(_hint_for("no_task_table"), "")

    def test_hint_when_task_table_empty_but_trackers_exist(self):
        """老库升级：有监控对象但 0 个任务——必须说清楚，并给出补数据的办法。"""
        hint = _hint_for("empty_tasks")
        self.assertTrue(hint, "老库升级后 /tasks 会全空，必须提示")
        self.assertIn("--reset", hint, "要告诉用户怎么补数据")
        self.assertIn("不是页面坏了", hint, "要说清这是数据状态，不是功能故障")

    def test_no_hint_when_tasks_exist(self):
        self.assertEqual(_hint_for("has_tasks"), "")


if __name__ == "__main__":
    unittest.main()