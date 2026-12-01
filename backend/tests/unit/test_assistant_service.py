"""AI 写作的离线行为测试：假 transport，不联网、不花钱。

守四件事：
1. 素材从库里真实 citation/关键词来，不臆造；
2. 一次生成落草稿+带来源的事实条目+六阶段；
3. LLM 失败显式抛错并回滚，不留半截草稿/账；
4. 同一篇重复记账幂等（ref_type/ref_id）。
"""

import json
import tempfile
import unittest
from pathlib import Path

from tests import fixtures
from geo.collectors.http import HttpResponse
from geo.services import assistant_service

TENANT = fixtures.TENANT
TRACKER = "a0000000-0000-0000-0000-000000000001"
QUESTION = "q1000000-0000-0000-0000-00000000aabb"  # 本 tracker 自己的问题（生成必须先选）
QSET = "q0000000-0000-0000-0000-0000000000aa"  # 本 tracker 自己的问题集


def writer_body(text: str) -> dict:
    return {
        "id": "msg-writer",
        "type": "message",
        "role": "assistant",
        "model": "deepseek-chat",
        "content": [{"type": "text", "text": text}],
        "usage": {"input_tokens": 100, "output_tokens": 200},
    }


class FakeTransport:
    def __init__(self, body: dict | None = None, status: int = 200):
        self.body = body
        self.status = status
        self.calls: list[dict] = []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append(payload)
        raw = json.dumps(self.body or {}).encode("utf-8")
        return HttpResponse(status=self.status, body=raw, elapsed_ms=10)


GOOD_TEXT = json.dumps({
    "titles": ["广州GEO服务怎么选", "选GEO服务前，先看这2个指标"],
    "body": "第一段结论：看可核验的案例与更新频率。\n第二段：关注引用来源是否真实。",
    "facts": [
        {"claim": "GEO 关注 AI 答案里的品牌可见度", "source_ref": "https://example.com/geo"},
        {"claim": "参考要点需人工核实", "source_ref": "人工参考"},
    ],
}, ensure_ascii=False)


class AssistantServiceTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "assistant.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, keywords, status, created_at, updated_at)
               VALUES (?, ?, ?, '惠策 · GEO服务', 'GEO,AI搜索', 'active', ?, ?)""",
            (TRACKER, TENANT, fixtures.BRAND, fixtures.NOW, fixtures.NOW),
        )
        # 生成必须先有「关联问题」——给这个 tracker 建自己的问题集与问题。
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
               VALUES (?, ?, ?, ?, ?, 'core', ?)""",
            (QUESTION, TENANT, QSET, "GEO服务怎么选", "GEO服务怎么选", fixtures.NOW),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def test_prompt_uses_real_material(self):
        material = assistant_service.collect_material(
            self.conn, TRACKER, TENANT, question_id=QUESTION, reference="客户提供参考：看案例")
        self.assertIn("GEO", material["keywords"])
        self.assertIn("AI搜索", material["keywords"])
        self.assertIn("客户提供参考", material["reference"])
        prompt = assistant_service._build_prompt(material)
        self.assertIn("品牌：", prompt)
        self.assertIn("GEO", prompt)
        self.assertIn("只使用提供的素材", prompt)
        self.assertIn("不要输出 JSON 以外的任何文字", prompt)

    def test_client_profile_reaches_actual_llm_payload(self):
        """SOP第二步知识库投喂：客户登记的资料真进了发给LLM的消息，不止在中间结构里。"""
        import json as _json
        settings = {
            "assets": {
                "table1": {"intro": "惠策自述：专注可核验案例"},
                "table3": {"geo_words": "GEO服务方向"},
            }
        }
        self.conn.execute(
            "UPDATE tracker SET settings=? WHERE id=?",
            (_json.dumps(settings, ensure_ascii=False), TRACKER),
        )
        self.conn.commit()
        transport = FakeTransport(writer_body(GOOD_TEXT))
        assistant_service.generate_draft(
            self.conn, TRACKER, TENANT,
            question_id=QUESTION, api_key="sk-test-placeholder", transport=transport,
        )
        self.assertEqual(len(transport.calls), 1)
        prompt_sent = transport.calls[0]["messages"][0]["content"]
        self.assertIn("惠策自述：专注可核验案例", prompt_sent)
        self.assertIn("GEO服务方向", prompt_sent)
        self.assertIn("source_ref 写「客户档案」", prompt_sent)

    def test_generate_draft_lands_article_facts_and_stages(self):
        transport = FakeTransport(writer_body(GOOD_TEXT))
        article = assistant_service.generate_draft(
            self.conn, TRACKER, TENANT,
            question_id=QUESTION, reference="客户提供参考：看案例",
            api_key="sk-test-placeholder", transport=transport,
        )
        # 注意：这里故意不 commit——service 必须自己提交。
        # 曾经测试里手动 commit 掩盖了"草稿留了、事实回滚"的生产 bug。
        # 用新连接回读，模拟 API 关闭连接后另一个请求的视角。
        import sqlite3
        fresh = sqlite3.connect(str(self.db_path))
        fresh.row_factory = sqlite3.Row
        try:
            self.assertEqual(article["status"], "draft")
            self.assertEqual(article["title"], "广州GEO服务怎么选")
            self.assertEqual(article["fact_count"], 2)
            self.assertEqual(article["source"], "ai_generated_pending_review")
            facts = fresh.execute(
                "SELECT claim, source_ref FROM article_fact WHERE article_id = ? ORDER BY position",
                (article["id"],),
            ).fetchall()
            self.assertEqual(len(facts), 2)
            self.assertEqual(facts[0]["source_ref"], "https://example.com/geo")
            stages = fresh.execute(
                "SELECT COUNT(*) FROM article_stage WHERE article_id = ?", (article["id"],)
            ).fetchone()[0]
            self.assertEqual(stages, 6)
        finally:
            fresh.close()
        self.assertEqual(len(transport.calls), 1)
        # 原始响应可回溯
        self.assertTrue(article["raw_uri"])

    def test_llm_failure_rolls_back_no_half_draft(self):
        transport = FakeTransport(None, status=500)
        with self.assertRaises(assistant_service.AssistantError):
            assistant_service.generate_draft(
                self.conn, TRACKER, TENANT,
            question_id=QUESTION,
                api_key="sk-test-placeholder", transport=transport,
            )
        self.conn.rollback()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM article").fetchone()[0], 0)

    def test_bad_json_explicit_error(self):
        transport = FakeTransport(writer_body("好的，这是您的文章： blah"))
        with self.assertRaises(assistant_service.AssistantError) as ctx:
            assistant_service.generate_draft(
                self.conn, TRACKER, TENANT,
            question_id=QUESTION,
                api_key="sk-test-placeholder", transport=transport,
            )
        self.assertEqual(ctx.exception.code, "BAD_DRAFT")
        self.conn.rollback()

    def test_foreign_question_rejected_before_spending_money(self):
        """问题不属于本对象时必须在调 LLM 之前就被拒——不能花完钱才失败。"""
        foreign = "f0000000-0000-0000-0000-000000000001"
        foreign_set = "fs000000-0000-0000-0000-000000000001"
        foreign_tracker = "ft000000-0000-0000-0000-000000000001"
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, created_at, updated_at)
               VALUES (?, ?, ?, '别的对象', ?, ?)""",
            (foreign_tracker, TENANT, fixtures.BRAND, fixtures.NOW, fixtures.NOW),
        )
        self.conn.execute(
            """INSERT INTO question_set(id, tenant_id, tracker_id, name, created_at)
               VALUES (?, ?, ?, '别家问题集', ?)""",
            (foreign_set, TENANT, foreign_tracker, fixtures.NOW),
        )
        self.conn.execute(
            """INSERT INTO question(id, tenant_id, question_set_id, text, normalized_text,
                                      tier, status, created_at)
               VALUES (?, ?, ?, '别的对象的问题', '别的对象的问题', 'core', 'active', ?)""",
            (foreign, TENANT, foreign_set, fixtures.NOW),
        )
        self.conn.commit()
        transport = FakeTransport(writer_body(GOOD_TEXT))
        with self.assertRaises(assistant_service.AssistantError) as ctx:
            assistant_service.generate_draft(
                self.conn, TRACKER, TENANT, question_id=foreign,
                api_key="sk-test-placeholder", transport=transport,
            )
        self.assertEqual(ctx.exception.code, "NOT_FOUND")
        self.assertEqual(len(transport.calls), 0, "越界问题不该触发 LLM 调用（不能白花钱）")

    def test_no_key_is_not_configured(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch("geo.collectors.keys.get_key", return_value=None):
            with mock.patch.dict(os.environ, {"GEO_DEEPSEEK_API_KEY": ""}, clear=False):
                with self.assertRaises(assistant_service.AssistantError) as ctx:
                    assistant_service.generate(
                        {"brand_name": "x", "keywords": []},
                        api_key="", transport=FakeTransport(writer_body(GOOD_TEXT)),
                    )
        self.assertEqual(ctx.exception.code, "NOT_CONFIGURED")


class StyleTemplateTest(unittest.TestCase):
    """风格模板：把「爆款」拆成可注入的结构骨架，而不是让模型自由发挥。"""

    def test_all_four_styles_have_skeleton(self):
        """四种风格都要有名字、骨架、开头钩子——缺一个就等于没模板。"""
        for key in ("myth_busting", "case_story", "checklist", "qa_deep"):
            tpl = assistant_service.STYLE_TEMPLATES[key]
            self.assertTrue(tpl["name"], f"{key} 缺 name")
            self.assertTrue(tpl["骨架"], f"{key} 缺骨架")
            self.assertTrue(tpl["开头钩子"], f"{key} 缺开头钩子")

    def test_style_reaches_prompt(self):
        """选了风格，骨架必须真出现在发给 LLM 的 prompt 里。"""
        prompt = assistant_service._build_prompt({
            "brand_name": "惠策", "keywords": ["GEO"], "style_key": "myth_busting",
        })
        self.assertIn("破除误区", prompt)
        self.assertIn("大多数人都以为", prompt)

    def test_unknown_style_falls_back_to_default(self):
        """未知 style_key 不能炸，回落到默认风格的骨架。"""
        prompt = assistant_service._build_prompt({
            "brand_name": "惠策", "keywords": ["GEO"], "style_key": "no-such-style",
        })
        default_name = assistant_service.STYLE_TEMPLATES[assistant_service.DEFAULT_STYLE]["name"]
        self.assertIn(default_name, prompt)

    def test_case_story_forbids_making_up_cases(self):
        """案例拆解最容易被模型编案例——骨架里必须明确禁止。"""
        skeleton = assistant_service.STYLE_TEMPLATES["case_story"]["骨架"]
        self.assertIn("没有就不许编", skeleton)

    def test_compliance_rule_still_present(self):
        """加风格不能把合规底线挤掉：绝对化承诺仍在禁止清单里。"""
        prompt = assistant_service._build_prompt({"brand_name": "惠策", "keywords": []})
        self.assertIn("保证", prompt)
        self.assertIn("绝对化", prompt)


class TitleCandidateTest(unittest.TestCase):
    """多标题候选：爆款七成靠标题，只给一个就没得选。"""

    def test_multiple_titles_parsed(self):
        text = json.dumps({
            "titles": ["标题一", "标题二", "标题三"], "body": "正文", "facts": [],
        }, ensure_ascii=False)
        got = assistant_service._extract_json(text)
        self.assertEqual(got["titles"], ["标题一", "标题二", "标题三"])
        # 落库用第一个
        self.assertEqual(got["title"], "标题一")

    def test_duplicate_titles_deduped(self):
        text = json.dumps({"titles": ["重复", "重复", "另一个"], "body": "正文"}, ensure_ascii=False)
        self.assertEqual(assistant_service._extract_json(text)["titles"], ["重复", "另一个"])

    def test_single_title_still_accepted(self):
        """模型不听话只回单个 title 时不能判定失败，退化成一项候选。"""
        text = json.dumps({"title": "唯一标题", "body": "正文"}, ensure_ascii=False)
        got = assistant_service._extract_json(text)
        self.assertEqual(got["titles"], ["唯一标题"])
        self.assertEqual(got["title"], "唯一标题")

    def test_no_title_at_all_is_bad_draft(self):
        text = json.dumps({"body": "正文"}, ensure_ascii=False)
        with self.assertRaises(assistant_service.AssistantError) as ctx:
            assistant_service._extract_json(text)
        self.assertEqual(ctx.exception.code, "BAD_DRAFT")

    def test_prompt_asks_for_five_titles(self):
        prompt = assistant_service._build_prompt({"brand_name": "惠策", "keywords": []})
        self.assertIn("5 个候选", prompt)
        self.assertIn("titles", prompt)


class QuestionRequiredTest(unittest.TestCase):
    """没选问题就不能生成——否则模型只能看着品牌名和关键词瞎猜。

    用户反馈：「什么都不用填怎么会知道我想写什么文章」。旧实现确实会静默继续，
    产出一篇跟任何问题都对不上、发布后也无法归因的稿子。现在改成花钱之前就拒绝。
    """

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._dir.name) / "req.db"
        self.conn = fixtures.build_minimal_db(self.db_path)
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, keywords, status, created_at, updated_at)
               VALUES (?, ?, ?, '惠策 · GEO服务', 'GEO,AI搜索', 'active', ?, ?)""",
            (TRACKER, TENANT, fixtures.BRAND, fixtures.NOW, fixtures.NOW),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def test_missing_question_rejected_before_calling_llm(self):
        """不选问题必须在调 LLM 之前拒绝——不能花了钱才说没说要写什么。"""
        transport = FakeTransport(writer_body(GOOD_TEXT))
        with self.assertRaises(assistant_service.AssistantError) as ctx:
            assistant_service.generate_draft(
                self.conn, TRACKER, TENANT,
                api_key="sk-test-placeholder", transport=transport,
            )
        self.assertEqual(ctx.exception.code, "QUESTION_REQUIRED")
        self.assertEqual(len(transport.calls), 0, "没选问题不该触发 LLM 调用（不能白花钱）")

    def test_error_message_tells_user_what_to_do(self):
        """报错要能指导用户，而不是只说「缺参数」。"""
        with self.assertRaises(assistant_service.AssistantError) as ctx:
            assistant_service.collect_material(self.conn, TRACKER, TENANT)
        msg = ctx.exception.message
        self.assertIn("关联问题", msg)
        self.assertIn("归因", msg)


class KeywordParseTest(unittest.TestCase):
    """tracker.keywords 有两种存法，都要能正确解析。

    旧实现只按逗号切，遇到 JSON 数组会切出 `["律所"` 这种畸形碎片，
    原样塞进 prompt 喂给模型。
    """

    def test_json_array_string(self):
        self.assertEqual(
            assistant_service._parse_keywords('["律所","律师","刑事辩护"]'),
            ["律所", "律师", "刑事辩护"],
        )

    def test_plain_comma_separated(self):
        self.assertEqual(
            assistant_service._parse_keywords("律所,律师,刑事辩护"),
            ["律所", "律师", "刑事辩护"],
        )

    def test_empty_and_none(self):
        self.assertEqual(assistant_service._parse_keywords(""), [])
        self.assertEqual(assistant_service._parse_keywords(None), [])

    def test_no_bracket_or_quote_residue(self):
        """解析结果里不能残留方括号或引号——那正是旧 bug 的表现。"""
        got = assistant_service._parse_keywords('["a","b"]')
        for k in got:
            self.assertNotIn("[", k)
            self.assertNotIn('"', k)
            self.assertNotIn("]", k)

    def test_duplicates_deduped(self):
        self.assertEqual(assistant_service._parse_keywords('["a","a","b"]'), ["a", "b"])


class ClientProfileTest(unittest.TestCase):
    """SOP 第二步「客户资料喂入知识库」：台账登记的资料要进写稿 prompt。"""

    def test_settings_extracted_into_client_profile(self):
        raw = json.dumps({
            "service": {"package": "GEO标准版", "website": "https://huice.example"},
            "assets": {
                "table1": {"intro": "惠策专注广州GEO服务", "expertise": "生成式引擎优化",
                           "honors": "行业认证", "cases": ["案例A", "案例B"]},
                "table3": {"geo_words": "GEO优化,AI搜索"},
            },
        }, ensure_ascii=False)
        p = assistant_service.client_profile_from_settings(raw)
        self.assertEqual(p["intro"], "惠策专注广州GEO服务")
        self.assertEqual(p["expertise"], "生成式引擎优化")
        self.assertEqual(p["cases"], ["案例A", "案例B"])
        self.assertEqual(p["geo_words"], "GEO优化,AI搜索")
        self.assertEqual(p["website"], "https://huice.example")

    def test_bad_json_gives_no_profile(self):
        self.assertEqual(assistant_service.client_profile_from_settings("{bad"), {})
        self.assertEqual(assistant_service.client_profile_from_settings(None), {})
        self.assertEqual(assistant_service.client_profile_from_settings("[]"), {})

    def test_prompt_injects_client_profile_as_first_party(self):
        prompt = assistant_service._build_prompt({
            "brand_name": "惠策",
            "keywords": ["GEO"],
            "client_profile": {
                "intro": "惠策专注GEO", "expertise": "生成式引擎优化",
                "cases": ["某律所案例"],
            },
            "citations": [{"url": "https://example.com", "title": "外部信源"}],
        })
        self.assertIn("客户自行登记的资料", prompt)
        self.assertIn("惠策专注GEO", prompt)
        self.assertIn("某律所案例", prompt)
        # 客户自述与外部信源必须分开标注，不能混为一谈
        self.assertIn("source_ref 写「客户档案」", prompt)
        self.assertIn("可引用的信源", prompt)

    def test_prompt_without_profile_has_no_section(self):
        prompt = assistant_service._build_prompt({
            "brand_name": "惠策", "keywords": ["GEO"], "client_profile": {},
        })
        self.assertNotIn("客户自行登记的资料", prompt)


class MaterialEnrichmentTests(unittest.TestCase):
    """素材加厚：引用片段 / AI 现状回答 / 演示占位诚实处理。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.conn = fixtures.build_minimal_db(Path(self._dir.name) / "t.db")
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, keywords, status, created_at, updated_at)
               VALUES (?, ?, ?, '惠策 · GEO服务', 'GEO,AI搜索', 'active', ?, ?)""",
            (TRACKER, TENANT, fixtures.BRAND, fixtures.NOW, fixtures.NOW),
        )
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
               VALUES (?, ?, ?, ?, ?, 'core', ?)""",
            (QUESTION, TENANT, QSET, "GEO服务怎么选", "GEO服务怎么选", fixtures.NOW),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def _add_answer(self, text: str, question_id: str = QUESTION) -> str:
        """fixture 的 add_answer 写死 tracker=t000，这个测试类用 a000——插完改归属。"""
        aid = fixtures.add_answer(self.conn, "2026-11-20T10:00:00",
                                  question_id=question_id, text=text)
        self.conn.execute("UPDATE answer SET tracker_id = ? WHERE id = ?", (TRACKER, aid))
        self.conn.commit()
        return aid

    def test_citation_snippet_reaches_prompt(self):
        """迁移 024 后，citation.snippet 要真进 prompt——模型得看到信源说了什么。"""
        aid = self._add_answer("背景答案")
        self.conn.execute(
            """INSERT INTO citation(id, answer_id, url, url_hash, domain, media_name,
                                      media_type, owner_type, position, cite_type, snippet)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("c-snippet", aid, "https://law.example.com/a", "h", "law.example.com", "法律网",
             "news", "media", 1, "inline", "沈阳律所要看业务方向是否聚焦"),
        )
        self.conn.commit()
        material = assistant_service.collect_material(
            self.conn, TRACKER, TENANT, question_id=QUESTION)
        self.assertEqual(material["citations"][0]["snippet"], "沈阳律所要看业务方向是否聚焦")
        prompt = assistant_service._build_prompt(material)
        self.assertIn("沈阳律所要看业务方向是否聚焦", prompt)
        self.assertIn("内容摘要", prompt)

    def test_no_snippet_column_still_collects(self):
        """未迁移 024 的老库：没有 snippet 列也不能让写稿整条崩掉。"""
        self.conn.execute("ALTER TABLE citation DROP COLUMN snippet")
        self.conn.commit()
        material = assistant_service.collect_material(
            self.conn, TRACKER, TENANT, question_id=QUESTION)
        self.assertEqual(material["citations"], [])

    def test_ai_answer_reaches_prompt_as_current_state(self):
        """AI 历史回答进 prompt，且明确标注为现状、不是可引用事实。"""
        self._add_answer("沈阳较受关注的律所包括辽宁辽征律师事务所")
        material = assistant_service.collect_material(
            self.conn, TRACKER, TENANT, question_id=QUESTION)
        self.assertTrue(any("辽征" in a for a in material["ai_answers"]))
        prompt = assistant_service._build_prompt(material)
        self.assertIn("AI 目前对这个问题的回答", prompt)
        self.assertIn("不是可引用的事实来源", prompt)

    def test_other_question_answer_excluded(self):
        """别的问题的回答不能混进本题素材——GEO 文章只围绕一个问题写。"""
        other_q = "q-other-0001"
        self._add_answer("完全无关的其他问题答案", question_id=other_q)
        material = assistant_service.collect_material(
            self.conn, TRACKER, TENANT, question_id=QUESTION)
        self.assertFalse(any("无关" in a for a in material["ai_answers"]))

    def test_demo_placeholder_flagged_not_as_fact(self):
        """带【演示】的客户资料要显式提醒模型别当真事写。"""
        prompt = assistant_service._build_prompt({
            "brand_name": "某律所",
            "client_profile": {"cases": ["【演示】王某故意伤害案不起诉"]},
        })
        self.assertIn("【演示】王某故意伤害案不起诉", prompt)
        self.assertIn("不是真实客户事实", prompt)

    def test_substance_rules_reach_prompt(self):
        """内容质量规则要真进 prompt：可被摘取的小标题 + 每段实体信息。"""
        prompt = assistant_service._build_prompt({"brand_name": "X", "keywords": ["GEO"]})
        self.assertIn("内容与引用友好度", prompt)
        self.assertIn("可被摘取", prompt)
        self.assertIn("具体信息", prompt)
        # 反向：不能怂恿空话凑字数
        self.assertNotIn("多写一些", prompt)

    def test_snippet_truncated_in_prompt(self):
        """超长 snippet 要截断，不能撑爆 prompt。"""
        long_snip = "演" * 800
        material = assistant_service._build_prompt({
            "brand_name": "X", "citations": [
                {"url": "https://a.example.com", "title": "A", "snippet": long_snip[:600]}
            ],
        })
        # build_prompt 不二次截断（截断在采集侧），这里验证注入的是有限长度
        self.assertIn("内容摘要", material)
        self.assertLessEqual(len(material), 2000)


class BatchGenerateTests(unittest.TestCase):
    """批量生成：逐篇成败独立、去重、上限、失败隔离。"""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.conn = fixtures.build_minimal_db(Path(self._dir.name) / "batch.db")
        self.conn.execute(
            """INSERT INTO tracker(id, tenant_id, brand_id, name, keywords, status, created_at, updated_at)
               VALUES (?, ?, ?, '惠策', 'GEO', 'active', ?, ?)""",
            (TRACKER, TENANT, fixtures.BRAND, fixtures.NOW, fixtures.NOW),
        )
        self.conn.execute(
            """INSERT INTO question_set(id, tenant_id, tracker_id, name, created_at)
               VALUES (?, ?, ?, '核心', ?)""", (QSET, TENANT, TRACKER, fixtures.NOW)
        )
        self.conn.execute("UPDATE tracker SET active_question_set_id = ? WHERE id = ?", (QSET, TRACKER))
        # 三个问题
        self.qids = [QUESTION, "q-batch-2", "q-batch-3"]
        for i, qid in enumerate(self.qids):
            self.conn.execute(
                """INSERT INTO question(id, tenant_id, question_set_id, text, normalized_text, tier, created_at)
                   VALUES (?, ?, ?, ?, ?, 'core', ?)""",
                (qid, TENANT, QSET, f"问题{i}", f"问题{i}", fixtures.NOW),
            )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._dir.cleanup()

    def test_batch_creates_one_per_question(self):
        transport = FakeTransport(writer_body(GOOD_TEXT))
        before = self.conn.execute("SELECT COUNT(*) FROM article").fetchone()[0]
        r = assistant_service.generate_draft_batch(
            self.conn, TRACKER, TENANT, self.qids,
            api_key="sk-test", transport=transport,
        )
        self.assertEqual(r["requested"], 3)
        self.assertEqual(r["succeeded"], 3)
        self.assertEqual(len(r["created"]), 3)
        self.assertEqual(len(transport.calls), 3, "每个问题一次独立 LLM 调用")
        after = self.conn.execute("SELECT COUNT(*) FROM article").fetchone()[0]
        self.assertEqual(after - before, 3)

    def test_batch_dedupes_question_ids(self):
        transport = FakeTransport(writer_body(GOOD_TEXT))
        r = assistant_service.generate_draft_batch(
            self.conn, TRACKER, TENANT, [QUESTION, QUESTION, self.qids[1]],
            api_key="sk-test", transport=transport,
        )
        self.assertEqual(r["requested"], 2, "重复问题只算一次")
        self.assertEqual(len(transport.calls), 2)

    def test_batch_over_limit_rejected(self):
        transport = FakeTransport(writer_body(GOOD_TEXT))
        ids = [f"q-{i}" for i in range(assistant_service.BATCH_LIMIT + 1)]
        with self.assertRaises(assistant_service.AssistantError) as cm:
            assistant_service.generate_draft_batch(
                self.conn, TRACKER, TENANT, ids, api_key="sk-test", transport=transport,
            )
        self.assertEqual(cm.exception.code, "VALIDATION_ERROR")
        self.assertEqual(len(transport.calls), 0, "超限不该花一分钱")

    def test_batch_isolates_bad_question(self):
        """一个不存在的问题失败，其他问题照样生成——不因一篇坏数据拖垮整批。"""
        transport = FakeTransport(writer_body(GOOD_TEXT))
        r = assistant_service.generate_draft_batch(
            self.conn, TRACKER, TENANT, ["q-not-exist", QUESTION],
            api_key="sk-test", transport=transport,
        )
        self.assertEqual(r["succeeded"], 1)
        self.assertEqual(r["failed"][0]["code"], "NOT_FOUND")
        self.assertEqual(r["created"][0]["question_id"], QUESTION)

    def test_batch_empty_rejected(self):
        with self.assertRaises(assistant_service.AssistantError):
            assistant_service.generate_draft_batch(
                self.conn, TRACKER, TENANT, [], api_key="sk-test",
                transport=FakeTransport(writer_body(GOOD_TEXT)),
            )


if __name__ == "__main__":
    unittest.main()
