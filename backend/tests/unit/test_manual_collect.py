"""手动采集按钮的契约与仓储验收。

守四件事：
1. run 表有 manual trigger 的写入/读取/收尾函数，状态流转正确；
2. 触发接口是异步（202 + run_id），不是同步阻塞；
3. 前端按钮真轮询 run 状态、完成后刷新看板；
4. preflight 在无可用采集器时明确拒绝，不静默失败。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from geo.repositories import config_repository as config_repo
from geo.services import manual_collect_service as svc
from tests import fixtures

TENANT = fixtures.TENANT
TRACKER = fixtures.TRACKER


class ManualCollectContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[3]
        cls.app = (root / "backend" / "src" / "geo" / "api" / "app.py").read_text(encoding="utf-8")
        cls.html = (root / "frontend" / "static" / "monitor.html").read_text(encoding="utf-8")

    def test_collect_endpoint_is_async_and_registered(self):
        self.assertIn("async def collect_now(", self.app, "缺手动采集触发接口")
        self.assertIn("status_code=202", self.app, "触发接口不是异步 202")
        self.assertIn("async def collect_status(", self.app, "缺状态查询接口")
        self.assertIn(
            '/trackers/{{tracker_id}}/collect", collect_now', self.app, "触发路由没注册"
        )
        self.assertIn("methods=[\"POST\"]", self.app, "触发接口不是 POST")
        self.assertIn(
            '/trackers/{{tracker_id}}/collect/{{run_id}}", collect_status', self.app,
            "状态路由没注册",
        )

    def test_preflight_checks_collector(self):
        self.assertIn("def preflight(", Path(svc.__file__).read_text(encoding="utf-8"))
        with patch.object(svc.registry, "for_model", return_value=None):
            ok, reason = svc.preflight("no_model")
        self.assertFalse(ok)
        self.assertIn("key", reason)

    def test_button_triggers_and_polls(self):
        self.assertIn("立即采集", self.html, "没有采集按钮")
        self.assertIn("/collect\"", self.html, "按钮没调触发接口")
        self.assertIn("/collect/\"", self.html, "没轮询状态接口")
        self.assertIn("collectBtn", self.html, "按钮没有 id，E2E 找不到")
        self.assertIn("s.status === \"completed\"", self.html, "轮询没判断完成态")
        self.assertIn("completed", self.html, "没处理完成态")
        self.assertIn("partial", self.html, "没处理部分失败态")


class RunRepositoryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = fixtures.build_minimal_db(Path(self._tmp.name) / "t.db")
        self.addCleanup(self.conn.close)

    def test_run_create_and_get(self):
        run = config_repo.run_create(
            self.conn, run_id="run-manual-1", tenant_id=TENANT,
            tracker_id=TRACKER, scheduled_for="2026-11-30T10:00:00+08:00",
        )
        self.assertEqual(run["trigger"], "manual")
        self.assertEqual(run["status"], "queued")
        self.assertIsNotNone(config_repo.run_get(self.conn, "run-manual-1"))

    def test_run_finish_writes_real_stats(self):
        config_repo.run_create(
            self.conn, run_id="run-manual-2", tenant_id=TENANT,
            tracker_id=TRACKER, scheduled_for="2026-11-30T10:00:00+08:00",
        )
        stats = {"inserted": 3, "failed": 0, "errors": []}
        done = config_repo.run_finish(
            self.conn, "run-manual-2", status="completed", stats=stats,
            started_at="2026-11-30T10:00:01+08:00",
            finished_at="2026-11-30T10:00:30+08:00",
        )
        self.assertEqual(done["status"], "completed")
        self.assertEqual(json.loads(done["stats"])["inserted"], 3)
        self.assertTrue(done["finished_at"])

    def test_run_finish_rejects_bad_status(self):
        with self.assertRaises(ValueError):
            config_repo.run_finish(
                self.conn, "whatever", status="running", stats={},
                started_at="", finished_at="",
            )
