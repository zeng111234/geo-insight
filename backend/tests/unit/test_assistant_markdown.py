"""AI 草稿正文的 markdown 清洗测试（离线假 transport，不联网、不花钱）。

用户反馈：内容工作室的 AI 草稿正文偶尔带 #/**/- 等 markdown 符号，但正文区是
textarea（纯文本），符号会原样显示很难看。prompt 虽要求「不要 markdown」，模型
偶发不听话，所以存储端 strip_markdown 兜底清洗。这里守：
1. strip_markdown 把标记转纯文本、不误伤中文正文/URL；
2. 端到端：generate_draft 用带 markdown 的假 LLM 返回，落库 body 是清洗后的；
3. prompt 明确要求纯文本 body（防止只靠清洗、不引导模型）。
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


class StripMarkdownTest(unittest.TestCase):
    def test_heading_bold_code_list_all_cleaned(self):
        inp = "# 标题\n正文 **加粗** 和 `代码`\n- 列表一\n- 列表二"
        want = "标题\n正文 加粗 和 代码\n• 列表一\n• 列表二"
        self.assertEqual(assistant_service.strip_markdown(inp), want)

    def test_heading_levels_and_plus_star_lists(self):
        inp = "## 小标题\n__粗体__\n+ 项A\n* 项B"
        self.assertEqual(assistant_service.strip_markdown(inp), "小标题\n粗体\n• 项A\n• 项B")

    def test_plain_chinese_and_url_untouched(self):
        """干净的正文不能被误伤——清洗只去标记，不改内容。"""
        inp = "普通中文段落。\n\nhttps://example.com/a-b 正常保留。"
        self.assertEqual(assistant_service.strip_markdown(inp), inp)

    def test_code_fence_removed_without_extra_blank(self):
        self.assertEqual(assistant_service.strip_markdown("```\n代码块内容\n```\n结尾"),
                         "代码块内容\n结尾")

    def test_quote_and_ordered_list_kept_as_plain_text(self):
        """引用/有序列表不是本次目标，原样保留，不瞎解释。"""
        inp = "#### 四级标题\n> 引用不动\n1. 有序列表保留"
        self.assertEqual(assistant_service.strip_markdown(inp),
                         "四级标题\n> 引用不动\n1. 有序列表保留")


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
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_generated_body_is_cleaned_before_persist(self):
        """端到端：LLM 返回带 markdown 的 body，落库后是纯文本。"""
        draft = json.dumps({
            "title": "广州GEO服务怎么选",
            "body": "# 结论\n**可核验案例**是关键\n- 第一点\n- 第二点",
            "facts": [{"claim": "GEO 关注可见度", "source_ref": "人工参考"}],
        }, ensure_ascii=False)
        transport = FakeTransport(writer_body(draft))
        result = assistant_service.generate_draft(
            self.conn, TRACKER, TENANT, api_key="sk-test-placeholder", transport=transport,
        )
        # 新连接回读，以服务端落库为准（不靠函数返回值猜）。
        import sqlite3
        fresh = sqlite3.connect(str(self.db_path))
        try:
            row = fresh.execute("SELECT body FROM article WHERE id = ?", (result["id"],)).fetchone()
            body = row[0]
        finally:
            fresh.close()
        self.assertNotIn("#", body)
        self.assertNotIn("**", body)
        self.assertIn("结论", body)
        self.assertIn("可核验案例是关键", body)
        self.assertIn("• 第一点", body)

    def test_prompt_forbids_markdown_in_body(self):
        """prompt 明确要求纯文本 body——不只靠兜底清洗。"""
        draft = json.dumps({"title": "T", "body": "正文", "facts": []}, ensure_ascii=False)
        transport = FakeTransport(writer_body(draft))
        assistant_service.generate_draft(
            self.conn, TRACKER, TENANT, api_key="sk-test-placeholder", transport=transport,
        )
        prompt = transport.calls[0]["messages"][0]["content"]
        self.assertIn("body 必须是纯文本", prompt)
        self.assertIn("markdown", prompt)


if __name__ == "__main__":
    unittest.main()
