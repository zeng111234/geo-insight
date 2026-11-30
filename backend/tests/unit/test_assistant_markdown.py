"""AI 草稿正文的 markdown 规整测试（离线假 transport，不联网、不花钱）。

历史：正文区曾经是纯 textarea，旧实现 strip_markdown 会把 #/**/- 全部剥成纯文本。
现在编辑器改成「编辑 / 预览」双栏、预览走公共 renderMd，markdown 变成结构感的
来源，不能再剥——否则小标题、加粗、清单全没了。这里守：

1. normalize_markdown 保留结构标记，只清代码围栏、降级一级标题；
2. 端到端：generate_draft 用带 markdown 的假 LLM 返回，落库 body 保留结构；
3. prompt 明确要求正文用 markdown（引导模型用对结构，而不只是靠后端清洗）。
"""

import json
import tempfile
import unittest
from pathlib import Path

from tests import fixtures
from geo.collectors.http import HttpResponse
from geo.services import assistant_service

TENANT = fixtures.TENANT
TRACKER = "a0000000-0000-0000-0000-000000000002"
QUESTION = "q1000000-0000-0000-0000-00000000ccdd"  # 生成必须先选问题
QSET = "q0000000-0000-0000-0000-0000000000bb"


def writer_body(text: str) -> dict:
    return {
        "id": "msg-writer", "type": "message", "role": "assistant",
        "model": "deepseek-chat",
        "content": [{"type": "text", "text": text}],
        "usage": {"input_tokens": 100, "output_tokens": 200},
    }


class FakeTransport:
    def __init__(self, body):
        self.body = body
        self.calls = []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append(payload)
        return HttpResponse(status=200, body=json.dumps(self.body).encode("utf-8"), elapsed_ms=10)


class NormalizeMarkdownTest(unittest.TestCase):
    def test_structure_marks_preserved(self):
        """小标题、加粗、清单是结构感的来源，必须原样保留。"""
        inp = "## 结论\n正文 **加粗** 和 `代码`\n- 列表一\n- 列表二"
        self.assertEqual(assistant_service.normalize_markdown(inp), inp)

    def test_h1_downgraded_to_h2(self):
        """一级标题降级：正文里 # 视觉过重，页面已有 h1 文章标题。"""
        self.assertEqual(
            assistant_service.normalize_markdown("# 大标题\n正文"),
            "## 大标题\n正文",
        )

    def test_code_fence_removed_but_content_kept(self):
        """代码块在正文里渲染成黑框很难看，去围栏保留文字。"""
        self.assertEqual(
            assistant_service.normalize_markdown("```\n代码块内容\n```\n结尾"),
            "代码块内容\n结尾",
        )

    def test_plain_chinese_and_url_untouched(self):
        """干净的正文不能被误伤——规整只清标记，不改内容。"""
        inp = "普通中文段落。\n\nhttps://example.com/a-b 正常保留。"
        self.assertEqual(assistant_service.normalize_markdown(inp), inp)

    def test_quote_and_ordered_list_kept(self):
        """引用/有序列表原样保留。"""
        inp = "#### 四级标题\n> 引用不动\n1. 有序列表保留"
        self.assertEqual(assistant_service.normalize_markdown(inp), inp)


class GenerateDraftMarkdownTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "md.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, keywords, status, created_at, updated_at)
               VALUES (?, ?, ?, '惠策 · GEO服务', 'GEO,AI搜索', 'active', ?, ?)""",
            (TRACKER, TENANT, fixtures.BRAND, fixtures.NOW, fixtures.NOW),
        )
        # 生成必须先选问题：给本 tracker 建自己的问题集与问题。
        self.conn.execute(
            """INSERT INTO question_set(id, tenant_id, tracker_id, name, created_at)
               VALUES (?, ?, ?, '核心问题', ?)""",
            (QSET, TENANT, TRACKER, fixtures.NOW),
        )
        self.conn.execute(
            "UPDATE tracker SET active_question_set_id = ? WHERE id = ?", (QSET, TRACKER)
        )
        self.conn.execute(
            """INSERT INTO question(id, tenant_id, question_set_id, text, normalized_text, tier, created_at)
               VALUES (?, ?, ?, 'GEO服务怎么选', 'GEO服务怎么选', 'core', ?)""",
            (QUESTION, TENANT, QSET, fixtures.NOW),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_generated_body_keeps_markdown_structure(self):
        """端到端：LLM 返回带 markdown 的 body，落库后结构保留。"""
        draft = json.dumps({
            "titles": ["广州GEO服务怎么选"],
            "body": "## 结论\n**可核验案例**是关键\n- 第一点\n- 第二点",
            "facts": [{"claim": "GEO 关注可见度", "source_ref": "人工参考"}],
        }, ensure_ascii=False)
        transport = FakeTransport(writer_body(draft))
        result = assistant_service.generate_draft(
            self.conn, TRACKER, TENANT, question_id=QUESTION, api_key="sk-test-placeholder", transport=transport,
        )
        # 新连接回读，以服务端落库为准（不靠函数返回值猜）。
        import sqlite3
        fresh = sqlite3.connect(str(self.db_path))
        try:
            row = fresh.execute("SELECT body FROM article WHERE id = ?", (result["id"],)).fetchone()
            body = row[0]
        finally:
            fresh.close()
        self.assertIn("## 结论", body)
        self.assertIn("**可核验案例**", body)
        self.assertIn("- 第一点", body)

    def test_prompt_asks_for_markdown_structure(self):
        """prompt 明确要求用 markdown 做结构——不只靠后端清洗。"""
        draft = json.dumps({"titles": ["T"], "body": "正文", "facts": []}, ensure_ascii=False)
        transport = FakeTransport(writer_body(draft))
        assistant_service.generate_draft(
            self.conn, TRACKER, TENANT, question_id=QUESTION, api_key="sk-test-placeholder", transport=transport,
        )
        prompt = transport.calls[0]["messages"][0]["content"]
        self.assertIn("markdown", prompt)
        self.assertIn("## 做小标题", prompt)


if __name__ == "__main__":
    unittest.main()