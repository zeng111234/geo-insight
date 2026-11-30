"""AI 助手系统工具的离线验收。

守四件事：
1. 只读工具返回真实库数据，不臆造；
2. 安全写直接执行并回读一致；
3. 危险写只给确认令牌、不执行，确认后才真做；
4. tenant 由服务端注入，跨租户一律拒绝（模型不能自己传 tenant_id）。
"""

import json
import tempfile
import unittest
from pathlib import Path

from geo.collectors.http import HttpResponse
from geo.services import assistant_chat_service as chat
from geo.services import assistant_tools as tools
from tests import fixtures

TENANT = fixtures.TENANT
TRACKER = fixtures.TRACKER
OTHER_TENANT = "00000000-0000-0000-0000-000000000099"


class ToolRegistryTest(unittest.TestCase):
    def test_tool_levels_and_definitions(self):
        levels = {t["level"] for t in tools.TOOLS.values()}
        self.assertEqual(levels, {tools.READ, tools.WRITE, tools.DANGER})
        defs = tools.tool_definitions()
        self.assertGreaterEqual(len(defs), 15, "工具太少，撑不起「任何操作」")
        for d in defs:
            self.assertEqual(set(d), {"name", "description", "input_schema"},
                             "给 LLM 的定义不能带 level/fn")
            self.assertEqual(d["input_schema"]["type"], "object")

    def test_unknown_tool_rejected(self):
        with self.assertRaises(tools.ToolError) as ctx:
            tools.execute(None, "no_such_tool", {}, TENANT)
        self.assertEqual(ctx.exception.code, "UNKNOWN_TOOL")


class ToolExecutionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = fixtures.build_minimal_db(Path(self._tmp.name) / "t.db")
        self.addCleanup(self.conn.close)
        fixtures.add_plan(self.conn, long_tail_times=1)

    def test_read_tools_return_real_data(self):
        result = tools.execute(self.conn, "list_trackers", {}, TENANT)
        ids = [t["id"] for t in result["items"]]
        self.assertIn(TRACKER, ids, "只读工具没读到真实对象")
        qs = tools.execute(self.conn, "list_questions", {"tracker_id": TRACKER}, TENANT)
        self.assertGreater(qs["summary"]["total"], 0)

    def test_cross_tenant_read_rejected(self):
        with self.assertRaises(tools.ToolError) as ctx:
            tools.execute(self.conn, "list_questions", {"tracker_id": TRACKER}, OTHER_TENANT)
        self.assertEqual(ctx.exception.code, "NOT_FOUND")

    def test_cross_tenant_write_rejected(self):
        with self.assertRaises(tools.ToolError):
            tools.execute(
                self.conn, "set_sampling_times",
                {"tracker_id": TRACKER, "long_tail_times": 5}, OTHER_TENANT,
            )
        row = self.conn.execute(
            "SELECT long_tail_times FROM sampling_plan WHERE tracker_id = ?", (TRACKER,)
        ).fetchone()
        self.assertEqual(row["long_tail_times"], 1, "夹具基线应是 1，跨租户写不能生效")

    def test_safe_write_executes_and_readback(self):
        out = tools.execute(
            self.conn, "set_sampling_times",
            {"tracker_id": TRACKER, "long_tail_times": 3}, TENANT,
        )
        self.assertEqual(out["long_tail_times"], 3)
        row = self.conn.execute(
            "SELECT long_tail_times FROM sampling_plan WHERE tracker_id = ?", (TRACKER,)
        ).fetchone()
        self.assertEqual(row["long_tail_times"], 3, "安全写必须真落库")

    def test_safe_write_validates_input(self):
        with self.assertRaises(tools.ToolError) as ctx:
            tools.execute(
                self.conn, "set_sampling_times",
                {"tracker_id": TRACKER, "long_tail_times": 0}, TENANT,
            )
        self.assertEqual(ctx.exception.code, "VALIDATION_ERROR")

    def test_danger_write_returns_confirm_and_does_not_execute(self):
        before = self.conn.execute("SELECT COUNT(*) FROM question").fetchone()[0]
        out = tools.execute(self.conn, "delete_question", {"question_id": fixtures.QUESTION}, TENANT)
        self.assertTrue(out["need_confirmation"], "危险操作必须先确认")
        self.assertTrue(out["confirm_token"])
        after = self.conn.execute("SELECT COUNT(*) FROM question").fetchone()[0]
        self.assertEqual(after, before, "确认前不能真删")

    def test_confirmation_executes_and_single_use(self):
        out = tools.execute(self.conn, "delete_question", {"question_id": fixtures.QUESTION}, TENANT)
        token = out["confirm_token"]
        result = tools.execute_confirmed(self.conn, token, TENANT)
        self.assertEqual(result["id"], fixtures.QUESTION)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM question").fetchone()[0], 0)
        with self.assertRaises(tools.ToolError) as ctx:
            tools.execute_confirmed(self.conn, token, TENANT)
        self.assertEqual(ctx.exception.code, "CONFIRM_EXPIRED", "确认令牌必须一次性")

    def test_confirmation_is_tenant_bound(self):
        out = tools.execute(self.conn, "delete_question", {"question_id": fixtures.QUESTION}, TENANT)
        with self.assertRaises(tools.ToolError) as ctx:
            tools.execute_confirmed(self.conn, out["confirm_token"], OTHER_TENANT)
        self.assertIn(ctx.exception.code, ("CONFIRM_INVALID", "CONFIRM_EXPIRED"))


class ToolLoopTest(unittest.TestCase):
    """工具调用循环：用假 transport 模拟 tool_use → tool_result → 文本答案。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = fixtures.build_minimal_db(Path(self._tmp.name) / "t.db")
        self.addCleanup(self.conn.close)

    def _response(self, content, stop="end_turn"):
        raw = {
            "id": "msg-tool", "type": "message", "role": "assistant",
            "model": "deepseek-chat", "content": content,
            "stop_reason": stop,
            "usage": {"input_tokens": 100, "output_tokens": 30},
        }
        return HttpResponse(status=200, body=json.dumps(raw).encode("utf-8"), elapsed_ms=5)

    def test_tool_use_loop_returns_answer_and_steps(self):
        calls = []

        def transport(url, payload, headers, timeout):
            calls.append(payload)
            if not calls[1:2]:
                return self._response([
                    {"type": "tool_use", "id": "tu1", "name": "list_trackers", "input": {}},
                ], stop="tool_use")
            return self._response([{"type": "text", "text": "你有 1 个监控对象。"}])

        result = chat.ask_with_tools(
            self.conn, TENANT, "我有几个监控对象？",
            transport=transport, api_key="fake-key",
        )
        self.assertEqual(result["answer"], "你有 1 个监控对象。")
        self.assertEqual(len(result["steps"]), 1)
        self.assertEqual(result["steps"][0]["tool"], "list_trackers")
        self.assertEqual(len(calls), 2)
        # 第二轮必须把 tool_result 带回去，且 tools 参数一直在
        second = calls[1]["messages"][-1]
        self.assertEqual(second["role"], "user")
        self.assertEqual(second["content"][0]["type"], "tool_result")
        self.assertEqual(second["content"][0]["tool_use_id"], "tu1")
        self.assertIn("tools", calls[1])

    def test_danger_tool_in_loop_yields_confirmation_card(self):
        def transport(url, payload, headers, timeout):
            if "tool_result" not in json.dumps(payload["messages"], ensure_ascii=False):
                return self._response([
                    {"type": "tool_use", "id": "tu2", "name": "delete_question",
                     "input": {"question_id": fixtures.QUESTION}},
                ], stop="tool_use")
            return self._response([{"type": "text", "text": "请确认是否删除这条问题。"}])

        result = chat.ask_with_tools(
            self.conn, TENANT, "删掉那条问题", transport=transport, api_key="fake-key",
        )
        card = next((s for s in result["steps"] if s["status"] == "need_confirmation"), None)
        self.assertIsNotNone(card, "危险操作必须产生确认卡")
        self.assertTrue(card["confirm_token"])
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM question").fetchone()[0], 1,
            "确认卡阶段不能真删",
        )


if __name__ == "__main__":
    unittest.main()
