"""AI 写作：把已有的 AI 推荐素材组织成一篇可人工审核的草稿。

决策 009 要「真调 LLM、产出落库、回链优化机会」，此前只有 A3 空壳。
本模块补上真调用那一段，边界如下（诚实优先）：

- **素材来自本系统已有的真实数据**：当前问题、AI 回答的引用信源(citation)、
  tracker 关键词、人工可选贴入的参考要点。不爬公众号、不模拟登录、不抄正文。
  「借鉴别人公众号」在这一版只能是人工贴进来、AI 按关键词重组、事后人工改——
  项目硬约束(roadmap「不做什么」)明确不做爬虫对抗，版权也不允许照搬。
- **一次调用落一篇 draft**，带 article_fact(每条带 source_ref)与六阶段状态；
  人登录后走完「正文编辑→质量审核」，AI 不直接发布。
- **调用失败显式抛错**，不静默返回假文章；原始响应落盘可回溯。
- 复用 DeepSeek 采集器同一个 key 与 HTTP transport，但不带联网搜索工具：
  素材是喂进去的组织内容，让模型再搜一遍既费钱又不可控。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from datetime import datetime

from geo.repositories import sqlite_repository as repo
from geo.collectors import keys
from geo.collectors.base import CollectorError
from geo.collectors.failures import raise_for_network, raise_for_status
from geo.collectors.http import DEFAULT_TIMEOUT, HttpResponse, Transport, post_json
from geo.collectors.rawlog import save_raw
from geo.services import article_stage_service, content_service

ENDPOINT = "https://api.deepseek.com/anthropic/v1/messages"
DEFAULT_MODEL = "deepseek-chat"  # 写作不用 flash 联网版；纯生成用 chat
MAX_TOKENS = 3000

# 风格模板：把「爆款」拆成可注入的结构骨架。
#
# 为什么需要：原来的 prompt 只有 5 条「不要做错」的硬性要求，没有任何「怎么写才
# 有人读」的指令，模型只能写出四平八稳的行业说明文。这里把网文的通用结构套路
# 显式写进 prompt——标题公式、开头钩子、段落节奏、收尾动作。
#
# 边界：只借鉴**结构与表达节奏**，不碰夸张承诺。「保证胜诉」「百分百」这类既是
# 平台违规也是律师执业红线，仍由 RISK_WORDS 与 prompt 第 4 条拦住。爆款真正
# 有效的从来不是吹牛，是「具体数字 + 具体处境 + 说中痛点」。
STYLE_TEMPLATES: dict[str, dict[str, str]] = {
    "myth_busting": {
        "name": "破除误区",
        "骨架": (
            "开头直接点出「大多数人都以为 X」这个普遍误解（X 要是真有人信的，"
            "不是编个稻草人）；\n"
            "接着用一句话推翻：「实际上 Y」；\n"
            "然后解释为什么 X 是错的——讲清背后的判断标准，这是全文最有价值的部分；\n"
            "再给正确做法（3-4 条，每条一句话说清做什么）；\n"
            "结尾提醒一个仍然要注意的边界，不要假装问题全解决了。"
        ),
        "开头钩子": "用一个反常识的判断开场，不要写「随着…的发展」这类背景铺垫。",
    },
    "case_story": {
        "name": "案例拆解",
        "骨架": (
            "开头写一个具体处境：什么人、遇到什么、卡在哪一步。\n"
            "**必须是素材里真实存在的案例或客户档案，没有就不许编——这种情况改用清单体。**\n"
            "然后拆开讲：这个处境下通常有几种选择，各自的代价是什么；\n"
            "接着讲实际怎么做（按顺序的步骤，标出哪一步最容易出错）；\n"
            "结尾说清这个方案的适用边界：什么情况下不适用。"
        ),
        "开头钩子": "用一句具体到细节的处境描写开场，让人对号入座。",
    },
    "checklist": {
        "name": "清单体",
        "骨架": (
            "开头 2-3 句直接给结论，不铺垫；\n"
            "然后列 4-6 条可执行动作，每条用「**动作名**：一句话解释」的形式；\n"
            "每条后面可以补一句最常见的坑；\n"
            "结尾用一句话收束，不要重复罗列。"
        ),
        "开头钩子": "第一句就是结论，让人三秒内知道这篇能解决什么。",
    },
    "qa_deep": {
        "name": "深答",
        "骨架": (
            "开头用一段话直接回答标题里的问题（先给答案，后给理由）；\n"
            "然后分 2-3 层展开：每层是一个独立的小标题，讲一个侧面；\n"
            "中间穿插一个反例或例外情况，说明结论不是绝对的；\n"
            "结尾一句话总结，可执行。"
        ),
        "开头钩子": "第一段就把答案说完，后面全是支撑。",
    },
    "price_guide": {
        "name": "费用透明",
        "骨架": (
            "开头先给一个可参考的区间或计价方式，让读者立刻有锚点（"
            "数字只能来自素材；素材里没有区间就写清「取决于哪几个因素」，不要编数字）；\n"
            "然后拆开讲费用由哪几部分构成：每一部分对应什么工作、为什么会有浮动；\n"
            "接着讲影响价格的三个关键因素，每个因素说清「什么情况下更贵」；\n"
            "再提醒两个常见的报价陷阱（低价引流后加项、把必做项拆成单独收费）；\n"
            "结尾给一句可执行的判断方法：问哪三个问题就能比出真实总价。"
        ),
        "开头钩子": "第一句就给锚点或直接点明「价格差在哪」，不要写「很多人关心价格」这种空话。",
    },
    "comparison": {
        "name": "选型对比",
        "骨架": (
            "开头直接说清「比什么才有意义」——先把评价维度定下来（3-4 个维度），"
            "不要一上来就列谁好谁坏；\n"
            "然后逐个维度展开：每个维度说明怎么看、什么情况下这个维度更重要；\n"
            "接着给取舍：不同需求下该优先看哪个维度，"
            "**明确说明没有普适的最优解，只有适配你处境的解**；\n"
            "再点出一个最常见的误判（比如把规模当能力、把名气当匹配度）；\n"
            "结尾给一句可操作的结论：带着哪几个问题去比较，能快速筛掉不合适的。"
        ),
        "开头钩子": "第一句就把「怎么比」摆出来，而不是急着给排名。",
    },
    "howto": {
        "name": "流程步骤",
        "骨架": (
            "开头一句话说清这件事总共分几步、大概要多久（时长只能来自素材，没有就不写具体天数）；\n"
            "然后按时间顺序展开每一步：这一步做什么、需要准备什么、卡住会怎样；\n"
            "每一步后面标出这一步最容易出错的地方（这是全文最值钱的部分）；\n"
            "中间说明哪些步骤可以并行、哪些必须等前一步完成；\n"
            "结尾提醒时间节点或时效风险，说清「拖久了会怎样」。"
        ),
        "开头钩子": "第一句给出全程概览（几步、多久），让人知道要花多少精力。",
    },
    "risk_judge": {
        "name": "风险判断",
        "骨架": (
            "开头先给结论倾向：在什么条件下可能性高、什么条件下低。"
            "**不要给百分比，也不要说「一定能」或「一定不能」**；\n"
            "然后列出决定结果的关键因素，每个因素说清它往哪个方向影响；\n"
            "接着讲清楚判断依据从哪来（法律条文、认定标准、过往处理惯例），"
            "素材里没有依据的部分要明说「这一点需要个案评估」；\n"
            "再给一个反例：看起来相似但结果不同的情形，说明差异出在哪；\n"
            "结尾给可执行的下一步：现在该做什么准备，以及什么信号出现时该找专业人士介入。"
        ),
        "开头钩子": "第一句给条件化的结论（分情况说），不要用「视情况而定」敷衍。",
    },
}

DEFAULT_STYLE = "qa_deep"

# 问题意图识别：按问题文本里的信号词判断该用哪个骨架。
#
# 为什么要自动匹配：12 个问题手选 12 次风格既慢又容易选错（选错就文不对题）。
# 规则表按「先具体后笼统」排列，命中即停——价格/对比/判断这类强信号优先，
# 流程词其次，都不命中才回落到深答。
#
# 只做规则匹配，不调 LLM：零成本、可预测、可测试。
INTENT_RULES: list[tuple[str, tuple[str, ...]]] = [
    # 价格类：问钱、问费用、问收费
    ("price_guide", (
        "多少钱", "费用", "收费", "价格", "花多少", "贵不贵", "贵吗", "报价", "计费",
        "性价比", "多贵", "贵不", "价目",
    )),
    # 对比类：问谁好、问排名、问怎么选、问推荐
    ("comparison", (
        "哪个好", "哪家好", "哪个更", "最专业", "排名", "前十", "哪家靠谱", "怎么选",
        "如何选择", "哪一家", "推荐哪", "对比", "区别",
        # 「推荐」类问题本质是让人在几个选项里挑，对比骨架最贴切：
        # 先定维度再给取舍，比深答更能承接「找谁做」的意图。
        "推荐", "找哪", "哪家",
    )),
    # 判断类：问可能性、问能不能、问后果
    ("risk_judge", (
        "可能性", "能不能", "会不会", "是否", "大吗", "严重吗", "有风险", "后果",
        "几率", "概率", "可以吗", "算不算",
    )),
    # 流程类：问怎么办、问步骤
    ("howto", (
        "怎么找", "如何找", "怎么办", "流程", "步骤", "需要什么", "要准备", "多久",
        "怎么申请", "如何申请", "怎么处理",
    )),
]


def detect_style(question_text: str) -> str:
    """按问题文本推断该用哪种写作骨架。

    返回 STYLE_TEMPLATES 里的 key。识别不出就回落到 DEFAULT_STYLE——
    宁可给一个通用骨架，也不要因为匹配不上就拒绝生成。

    优先级：价格 > 对比 > 判断 > 流程。理由是同一条问题里「多少钱」这类
    信号最具体，而「怎么选」有时是问价钱的委婉说法（如「XX 怎么选，贵吗」），
    所以价格规则排在对比之前。
    """
    text = (question_text or "").strip()
    if not text:
        return DEFAULT_STYLE
    for style_key, signals in INTENT_RULES:
        if any(sig in text for sig in signals):
            return style_key
    return DEFAULT_STYLE


def _style_block(style_key: str) -> str:
    """取风格模板的 prompt 片段。未知 key 回落到默认风格，不报错。"""
    tpl = STYLE_TEMPLATES.get(style_key) or STYLE_TEMPLATES[DEFAULT_STYLE]
    return (
        f"\n写作风格：{tpl['name']}\n"
        f"结构骨架（按这个顺序组织，但不要写出「第一段」「骨架」这类元描述）：\n{tpl['骨架']}\n"
        f"开头要求：{tpl['开头钩子']}"
    )


# 排版规范：正文允许 markdown（编辑器有预览栏），但要克制。
# 爆款的结构感来自「小标题 + 短段 + 清单」，不是堆标记。
FORMAT_RULES = (
    "\n排版要求（正文用 markdown，编辑器会渲染预览）：\n"
    "- 用 ## 做小标题，全文 2-4 个，不要更多；小标题直接是可被摘取的判断句，"
    "不要用「第一部分」「背景介绍」这类空泛标题；\n"
    "- 段落短，一段最多 3 句，手机上一屏能读完；\n"
    "- 清单用 - 开头；需要强调用 **加粗**，每段最多一处；\n"
    "- 不要用一级标题 #，不要用表格，不要用代码块。"
)

# 内容密度：文章要能被 AI 在回答时摘取引用，靠的是「具体」，不是「全面」。
# 每个观点尽量带一个来自素材的实体信息（数字/条件/案例/出处）；素材没有就
# 诚实说「这要看个案」，不要编一个听着像那么回事的空泛断言。
SUBSTANCE_RULES = (
    "\n内容与引用友好度：\n"
    "- 这篇稿子的目的是让 AI 在回答相关问题时愿意引用它。所以每个小标题下的"
    "第一句要能独立成立、像一句可直接摘走的结论；\n"
    "- 每个观点尽量配一个来自素材的具体信息：数字、适用条件、真实案例或信源出处；"
    "引用信源摘要里的事实时，把那条信源的 URL 作为 facts 的 source_ref；\n"
    "- 素材里没有具体信息支撑时，明说「这要看具体情况」并给出判断该问什么，"
    "不要用「很多人在意」「大家都很关心」这类空话凑字数；\n"
    "- 全文不重复同一个观点；5 个标题和正文的角度要一致，不要标题说 A、正文写 B。"
)

# 标题公式：爆款标题靠「具体」而不是「夸张」。
TITLE_RULES = (
    "\n标题要求：给出 5 个候选，按吸引力从高到低排列。\n"
    "每个标题必须满足：含具体数字或具体处境；不超过 24 个字；不用感叹号；\n"
    "不用「震惊」「必看」「干货」这类烂大街的词；不作任何结果承诺。\n"
    "5 个标题要覆盖不同角度，不要只是换词。"
)


class AssistantError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def available() -> bool:
    return bool(os.getenv("GEO_DEEPSEEK_API_KEY") or keys.get_key("deepseek"))


def _build_prompt(material: dict) -> str:
    """把结构化素材拼成写作指令。材料都来自库里或人工贴入，不臆造。"""
    brand = material.get("brand_name") or material.get("tracker_name") or "该品牌"
    keywords = [k.strip() for k in (material.get("keywords") or []) if str(k).strip()]
    question = (material.get("question_text") or "").strip()
    citations = material.get("citations") or []
    reference = (material.get("reference") or "").strip()
    style_key = str(material.get("style_key") or DEFAULT_STYLE)

    lines = [
        "你是 GEO 内容编辑。请基于下面给出的素材写一篇中文短文，供人工审核后使用。",
        "目标：写成有人愿意从头读到尾的文章，而不是产品说明或行业通稿。",
        "硬性要求：",
        "1. 只使用提供的素材；素材里没有的事实不要编，宁可少写。",
        "2. 自然包含给出的关键词，但不要堆砌。",
        "3. 引用到的每条素材要在 facts 里给出 source_ref（原文 URL 或「人工参考」）。",
        "4. 不要出现「保证」「全网最便宜」「100%」等绝对化或承诺性表述。",
        "5. 严格只返回 JSON，格式：",
        '   {"titles":["...","..."],"body":"...","facts":[{"claim":"...","source_ref":"..."}]}',
        "   titles 是 5 个候选标题的数组，body 用换行分段；",
        "   不要输出 JSON 以外的任何文字、不要用代码围栏。",
        _style_block(style_key),
        FORMAT_RULES,
        SUBSTANCE_RULES,
        TITLE_RULES,
        f"\n品牌：{brand}",
    ]
    if question:
        lines.append(f"围绕的问题：{question}")
    if keywords:
        lines.append("必须覆盖的关键词：" + "、".join(keywords[:12]))
    profile = material.get("client_profile") or {}
    profile_lines = []
    if profile.get("intro"):
        profile_lines.append(f"- 品牌简介：{profile['intro']}")
    if profile.get("expertise"):
        profile_lines.append(f"- 专业特长：{profile['expertise']}")
    if profile.get("honors"):
        profile_lines.append(f"- 荣誉资质：{profile['honors']}")
    if profile.get("cases"):
        profile_lines.append("- 成功案例：" + "；".join(str(c) for c in profile["cases"]))
    if profile.get("geo_words"):
        profile_lines.append(f"- 服务方向：{profile['geo_words']}")
    if profile_lines:
        lines.append("\n客户自行登记的资料（第一方自述；")
        lines.append("引用这些时 source_ref 写「客户档案」，不要当成外部信源）：")
        lines.extend(profile_lines)
        # 演示占位资料不能当真实客户事实写进文章——否则生成的稿子里会出现
        # 「【演示】王某故意伤害案」这种把演示数据当真事的硬伤（真踩过）。
        if any("演示" in x for x in profile_lines):
            lines.append("注意：上面带「【演示】」字样的条目是演示占位数据，不是真实客户事实，")
            lines.append("不要写进正文，也不要据此推断任何具体案例或荣誉。")
    ai_answers = material.get("ai_answers") or []
    if ai_answers:
        lines.append("\nAI 目前对这个问题的回答（真实采集到的现状，供你判断文章该补什么、纠什么；")
        lines.append("这些是现状描述，不是可引用的事实来源，不要照抄进正文）：")
        for i, ans in enumerate(ai_answers[:3], start=1):
            lines.append(f"- 回答{i}：{ans}")
    if citations:
        lines.append("\n可引用的信源（媒体名 / URL / 内容摘要）：")
        for c in citations[:12]:
            title = str(c.get("title") or c.get("media_name") or "").strip()
            url = str(c.get("url") or "").strip()
            snippet = " ".join(str(c.get("snippet") or "").split())
            if url:
                line = f"- {title} — {url}"
                if snippet:
                    line += f"\n  摘要：{snippet}"
                lines.append(line)
    if reference:
        lines.append("\n人工提供的参考要点（可改写，但不要照抄整段）：")
        lines.append(reference[:2000])
    # 已人工确认的事实：可以直接采用，source_ref 沿用原来源。
    # 这与「客户档案」不同——那些是客户自述待核实，这些已经人工核过。
    confirmed = material.get("confirmed_facts") or []
    if confirmed:
        lines.append("\n本品牌已人工确认的事实（可直接采用，source_ref 用括号里的来源）：")
        for f in confirmed[:20]:
            src = f.get("source_ref") or "人工核实"
            lines.append(f"- {f['claim']}（来源：{src}）")
    if not citations and not reference and not confirmed:
        lines.append("\n注意：没有可引用信源，请写一篇不依赖外部事实的通用说明，facts 可为空数组。")
    return "\n".join(lines)


def normalize_markdown(text: str) -> str:
    """规整正文里的 markdown：保留结构标记，只清掉会造成破坏的部分。

    历史背景：正文区曾经是纯 textarea，所以旧实现 strip_markdown 会把 #/**/- 全部
    剥成纯文本。现在编辑器改成「编辑 / 预览」双栏、预览走公共 renderMd，markdown
    变成结构感的来源，不能再剥——否则小标题、加粗、清单全没了。

    保留：## 小标题、**加粗**、- 清单、> 引用、有序列表、行内码。
    清理：代码围栏（正文不需要代码块，渲染出来是黑框很难看）、一级标题 #（
    在正文里语义过重，降级成二级）、以及围栏语言标记。

    保守处理，不改正文语义，也不误伤中文标点与 URL。
    """
    if not text:
        return text
    s = text.replace("\r\n", "\n")
    # 代码围栏：连同语言标记一起去掉，保留围栏内的文字（正文不该有代码块）。
    s = re.sub(r"^\s*```[^\n]*\n?", "", s, flags=re.MULTILINE)
    # 一级标题降级为二级：正文里 # 视觉过重，且页面已有 h1 文章标题。
    s = re.sub(r"^\s{0,3}#\s+", "## ", s, flags=re.MULTILINE)
    return s.strip()


def _extract_json(text: str) -> dict:
    """从模型文本里取 JSON 对象。容忍外层代码围栏，不许缺字段。

    标题返回 titles 数组（爆款七成靠标题，只给一个就没得选）；模型若仍返回单个
    title 也能接住，退化成只有一项的候选列表。
    """
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```", 2)[1]
        if cleaned.lstrip().startswith("json"):
            cleaned = cleaned.lstrip()[4:]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise AssistantError("BAD_DRAFT", "模型没有返回 JSON 对象，原始响应已落盘")
    try:
        data = json.loads(cleaned[start:end + 1])
    except ValueError as exc:
        raise AssistantError("BAD_DRAFT", f"模型返回的 JSON 解析失败：{exc}") from exc

    titles = []
    raw_titles = data.get("titles")
    if isinstance(raw_titles, list):
        for t in raw_titles:
            t = str(t or "").strip()
            if t and t not in titles:
                titles.append(t[:200])
    # 兼容只回单个 title 的情况：不因为少了数组就判定失败。
    if not titles:
        single = str(data.get("title") or "").strip()
        if single:
            titles = [single[:200]]
    if not titles:
        raise AssistantError("BAD_DRAFT", "模型返回的草稿缺标题")

    # 正文走 markdown 预览，只清围栏、降级一级标题，结构标记保留。
    body = normalize_markdown(str(data.get("body") or "").strip())
    if not body:
        raise AssistantError("BAD_DRAFT", "模型返回的草稿缺 body")

    facts = []
    for item in (data.get("facts") or []) if isinstance(data.get("facts"), list) else []:
        if not isinstance(item, dict):
            continue
        claim = str(item.get("claim") or "").strip()
        if not claim:
            continue
        facts.append({
            "claim": claim,
            "source_ref": str(item.get("source_ref") or "").strip() or None,
        })
    return {"title": titles[0], "titles": titles, "body": body, "facts": facts}


def _parse_message(body: dict) -> str:
    """Anthropic Messages 响应取文本块——复用采集器的解析口径，不带引用块。"""
    blocks = body.get("content")
    if not isinstance(blocks, list):
        raise AssistantError("BAD_RESPONSE", f"响应缺 content 数组：{sorted(body)[:8]}")
    texts = [b.get("text", "") for b in blocks
             if isinstance(b, dict) and b.get("type") == "text" and b.get("text")]
    if not texts:
        raise AssistantError("EMPTY_TEXT", "模型返回 200 但正文为空")
    return "".join(texts)


def generate(
    material: dict,
    *,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float | None = None,
    transport: Transport | None = None,
) -> dict:
    """真调一次 LLM，返回解析好的草稿 + 原始响应位置与 token。失败抛 AssistantError。"""
    key = api_key or keys.get_key("deepseek")
    if not key:
        raise AssistantError(
            "NOT_CONFIGURED",
            "没有 DeepSeek key。设 GEO_DEEPSEEK_API_KEY，或写进 backend/data/keys.local.json",
        )
    payload = {
        "model": model or os.getenv("GEO_DEEPSEEK_WRITER_MODEL", DEFAULT_MODEL),
        "max_tokens": MAX_TOKENS,
        "stream": False,
        "messages": [{"role": "user", "content": _build_prompt(material)}],
        # 故意不放 tools：素材已经喂进去，再联网会费钱且引入不可控来源。
    }
    headers = {
        "x-api-key": key,
        "anthropic-version": "2023-06-01",
        "Accept": "application/json",
    }
    use_transport = transport or post_json
    try:
        response = use_transport(
            ENDPOINT, payload, headers,
            timeout if timeout is not None else float(os.getenv("GEO_COLLECT_TIMEOUT", DEFAULT_TIMEOUT)),
        )
    except Exception as exc:
        try:
            raise_for_network(exc, "DeepSeek 写作", 60)
        except CollectorError as net_exc:
            raise AssistantError(net_exc.code, str(net_exc)) from exc
        raise
    try:
        raise_for_status(response, "DeepSeek 写作")
    except CollectorError as exc:
        raise AssistantError(exc.code, str(exc)) from exc

    try:
        raw_body = json.loads(response.body.decode("utf-8", "replace"))
    except ValueError as exc:
        raise AssistantError("BAD_RESPONSE", f"写作响应不是 JSON：{exc}") from exc
    text = _parse_message(raw_body)
    draft = _extract_json(text)

    raw_uri, save_error = save_raw("deepseek-writer", raw_body)
    usage = raw_body.get("usage") or {}
    return {
        **draft,
        "model_version": raw_body.get("model") or payload["model"],
        "token_in": usage.get("input_tokens"),
        "token_out": usage.get("output_tokens"),
        "raw_uri": raw_uri,
        "raw_save_error": save_error,
        "latency_ms": response.elapsed_ms if isinstance(response, HttpResponse) else None,
    }


def client_profile_from_settings(settings_raw: str | None) -> dict:
    """从 tracker.settings 提取客户在台账/表一/表三里登记的自述资料。

    SOP 第二步要「导入客户资料搭建企业知识库」——客户在系统里填的简介、专业特长、
    服务方向，就是写稿该用的第一方素材。这是客户自述，不是外部引用信源，
    在 prompt 里会与 citation 明确分开标注，source_ref 记为「客户档案」。
    坏 JSON / 缺字段一律当没登记，不臆造。
    """
    try:
        data = json.loads(settings_raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    service = data.get("service") if isinstance(data.get("service"), dict) else {}
    assets = data.get("assets") if isinstance(data.get("assets"), dict) else {}
    t1 = assets.get("table1") if isinstance(assets.get("table1"), dict) else {}
    t3 = assets.get("table3") if isinstance(assets.get("table3"), dict) else {}

    def txt(v) -> str:
        return v.strip() if isinstance(v, str) else ""

    cases = [c.strip() for c in (t1.get("cases") or []) if isinstance(c, str) and c.strip()]
    profile = {
        "intro": txt(t1.get("intro")),
        "expertise": txt(t1.get("expertise")),
        "honors": txt(t1.get("honors")),
        "cases": cases[:10],
        "geo_words": txt(t3.get("geo_words")),
        "package": txt(service.get("package")),
        "website": txt(service.get("website")) or txt(data.get("website")),
    }
    # 全是空就当没登记：返回空 dict，调用方一眼能判「没有客户档案」，不塞一堆空串。
    if not any(profile.values()):
        return {}
    return profile


def _parse_keywords(raw) -> list[str]:
    """把 tracker.keywords 解析成干净的词列表。

    库里这个字段有两种存法：逗号分隔的纯文本，和 JSON 数组字符串
    （`["律所","律师"]`）。旧实现只按逗号切，遇到 JSON 就切出
    `["律所"` 这种带方括号引号的碎片，喂给模型的是畸形字符串。

    两种都兼容：先试 JSON 数组，失败再按逗号切，最后清掉残留的引号/括号。
    """
    if not raw:
        return []
    text = str(raw).strip()
    if not text:
        return []
    items: list[str] = []
    if text.startswith("[") and text.endswith("]"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                items = [str(x) for x in parsed]
        except ValueError:
            items = []
    if not items:
        items = text.split(",")
    out: list[str] = []
    for it in items:
        # 兜底清掉 JSON 残留符号与引号，避免畸形碎片流进 prompt。
        k = str(it).strip().strip('[]"\'').strip()
        if k and k not in out:
            out.append(k)
    return out


def collect_material(
    conn: sqlite3.Connection,
    tracker_id: str,
    tenant_id: str,
    *,
    question_id: str | None = None,
    reference: str = "",
    style_key: str = DEFAULT_STYLE,
    citation_limit: int = 12,
    require_question: bool = True,
) -> dict:
    """从库里已有的真实数据收集写作素材，不臆造、不抓取外部正文。

    引用只取「答案里真实引用过的」citation（按 URL 去重），并带上标题与域名，
    供模型写进 facts.source_ref；人工参考是用户自己贴的，标注为「人工参考」。

    require_question=True（默认）：这是写稿路径，必须有明确的问题——
    没有问题的文章既写不准也无法归因。
    require_question=False：给 AI 助手这类「只读数据回答问题」的调用方用，
    它们只要品牌名和关键词，不需要写文章。
    """
    tracker = repo.get_tracker(conn, tracker_id, tenant_id)
    if not tracker:
        raise AssistantError("NOT_FOUND", "监控对象不存在")
    keywords: list[str] = _parse_keywords(tracker.get("keywords"))
    question_text = ""
    if question_id:
        # 必须在调 LLM 之前校验归属：否则问题不属于本对象时，钱花完了
        # 才在 create_article 里被 QuestionNotFoundError 拒掉。边界校验先行。
        row = conn.execute(
            """SELECT q.text FROM question q
               JOIN question_set qs ON qs.id = q.question_set_id
               JOIN tracker t ON t.active_question_set_id = qs.id
               WHERE q.id = ? AND t.id = ? AND t.tenant_id = ?""",
            (question_id, tracker_id, tenant_id),
        ).fetchone()
        if not row:
            raise AssistantError("NOT_FOUND", "问题不存在或不属于当前监控对象的生效问题集")
        question_text = row["text"]
    else:
        # 没指定问题就等于没说要写什么。旧实现会静默继续，模型只能看着品牌名
        # 和关键词瞎猜——写出来的文章跟任何问题都对不上，发布后也无法归因。
        # 与其产出一篇没法用的稿子，不如在花钱之前明确拒绝并告诉用户怎么做。
        # AI 助手只读数据、不写稿，用 require_question=False 跳过这项校验。
        if require_question:
            raise AssistantError(
                "QUESTION_REQUIRED",
                "请先选择「关联问题」：文章围绕该问题写作，也是发布后归因的依据。"
                "在新建面板的「关联问题」下拉里选一个（共 12 个可选）。",
            )

    # style_key 传 "auto" 或留空时，按问题文本自动匹配骨架。
    # 显式指定具体风格则以用户选择为准——自动匹配只是省事的默认值，不覆盖人的判断。
    style_source = "explicit"
    if not style_key or style_key == "auto":
        style_key = detect_style(question_text)
        style_source = "auto"

    seen, citations = set(), []
    # snippet 列是迁移 024 加的。老库/未迁移的临时库可能没这列——探测一次，
    # 缺就按「老库没有片段」处理，不让写稿路径整条崩掉。
    citation_cols = {row[1] for row in conn.execute("PRAGMA table_info(citation)")}
    has_snippet = "snippet" in citation_cols
    snippet_expr = "c.snippet" if has_snippet else "NULL AS snippet"
    rows = conn.execute(
        f"""SELECT c.url, c.media_name, c.domain, {snippet_expr}
           FROM citation c JOIN answer a ON a.id = c.answer_id
           WHERE a.tracker_id = ? AND c.url IS NOT NULL AND c.url != ''
           ORDER BY c.published_at DESC, c.id""",
        (tracker_id,),
    ).fetchall()
    for row in rows:
        url = row["url"]
        if url in seen:
            continue
        seen.add(url)
        snippet = (row["snippet"] or "").strip() if has_snippet else ""
        # 真实库 citation 没有 title 列——媒体名就是能拿到的最佳标题信号。
        citations.append({
            "url": url,
            "title": row["media_name"] or row["domain"] or "",
            "media_name": row["media_name"] or "",
            "snippet": snippet,
        })
        if len(citations) >= citation_limit:
            break

    # AI 对该问题的历史回答——写 GEO 稿最相关的素材：知道 AI 现在怎么答，
    # 才知道文章该补什么、纠什么。只取本问题的有效回答，去重后取最近几条，
    # 每条截断到 400 字。没有就返回空，prompt 里不会出现这一节。
    ai_answers = _recent_answers(conn, tracker_id, question_id)
    return {
        "tracker_name": tracker.get("name") or "",
        "brand_name": tracker.get("brand_name") or "",
        "keywords": keywords,
        "question_text": question_text,
        "citations": citations,
        # AI 对该问题的历史真实回答（GEO 写稿素材：现状先摆出来，文章才知道补什么）。
        "ai_answers": ai_answers,
        "reference": reference,
        "style_key": style_key,
        "style_source": style_source,  # auto = 按问题文本匹配，explicit = 用户手选
        # 客户在系统台账里登记的自述资料（SOP 第二步的知识库投喂）
        "client_profile": client_profile_from_settings(tracker.get("settings")),
        # 该客户下其他文章里「已人工确认」的事实：写稿时可直接采用。
        # 只取 confirmed——pending 没核实过、rejected 已知不实，都不能喂给模型。
        "confirmed_facts": _confirmed_facts(conn, tracker_id, tenant_id),
    }


def _recent_answers(
    conn: sqlite3.Connection, tracker_id: str, question_id: str | None, limit: int = 3
) -> list[str]:
    """取 AI 对该问题最近的有效回答，供写稿时对照「现在 AI 怎么说」。

    为什么只取本问题：GEO 文章是围绕一个问题写的，把别的问题的回答喂进来，
    模型会写出四不像。引用去重、正文截断到 400 字，避免 prompt 膨胀。
    """
    if not question_id:
        return []
    rows = conn.execute(
        """SELECT a.text FROM answer a
           WHERE a.tracker_id = ? AND a.question_id = ?
             AND a.is_valid = 1 AND a.text IS NOT NULL AND a.text != ''
           ORDER BY a.collected_at DESC, a.id DESC""",
        (tracker_id, question_id),
    ).fetchall()
    out: list[str] = []
    seen: set[str] = set()
    for row in rows:
        text = " ".join(str(row["text"]).split())  # 压掉换行/多余空格
        key = text[:120]
        if not text or key in seen:
            continue
        seen.add(key)
        out.append(text[:400] + ("…" if len(text) > 400 else ""))
        if len(out) >= limit:
            break
    return out


def _confirmed_facts(
    conn: sqlite3.Connection, tracker_id: str, tenant_id: str, limit: int = 20
) -> list[dict]:
    """取该客户下其他文章里已确认的事实，供写稿时复用。

    为什么需要：事实核实原来只影响「这篇稿子的核对清单」，对下一篇文章毫无帮助——
    每次都从零开始，AI 也不知道哪些内容已经被人工确认过。
    把 confirmed 的事实喂进 prompt，能让后续稿子少编、且沿用已有口径。

    只取 confirmed：pending 未核实、rejected 已知不实，都不能当作写作依据。
    按最近更新排序取前 limit 条，避免 prompt 无限膨胀。
    """
    rows = conn.execute(
        """SELECT f.claim, f.source_ref
           FROM article_fact f
           JOIN article a ON a.id = f.article_id
           WHERE a.tracker_id = ? AND a.tenant_id = ?
             AND f.verdict = 'confirmed'
             AND f.claim IS NOT NULL AND f.claim != ''
           ORDER BY a.updated_at DESC
           LIMIT ?""",
        (tracker_id, tenant_id, limit),
    ).fetchall()
    out, seen = [], set()
    for r in rows:
        claim = (r["claim"] or "").strip()
        if not claim or claim in seen:
            continue
        seen.add(claim)
        out.append({"claim": claim, "source_ref": r["source_ref"] or ""})
    return out


# 批量生成上限：一次真调 N 篇 = N 次 LLM 调用，不设上限等于让一次误点烧掉
# 几十次的钱。要更多就分批调用，前端会提示进度。
BATCH_LIMIT = 10


def generate_draft_batch(
    conn: sqlite3.Connection,
    tracker_id: str,
    tenant_id: str,
    question_ids: list[str],
    *,
    reference: str = "",
    style_key: str = "auto",
    api_key: str | None = None,
    transport: Transport | None = None,
) -> dict:
    """围绕多个问题批量生成草稿。每篇独立成败，一篇失败不影响其余。

    为什么不在一个 LLM 调用里生成多篇：单篇的素材（问题、引用、确认事实）
    各不相同，混在一次调用里模型会串味；而且一次返回多篇的 JSON 更容易
    解析失败，失败时整批都没了。逐篇调用虽然慢，但可预测、可部分成功。
    """
    if not question_ids:
        raise AssistantError("VALIDATION_ERROR", "请至少选择一个问题")
    if len(question_ids) > BATCH_LIMIT:
        raise AssistantError(
            "VALIDATION_ERROR", f"一次最多生成 {BATCH_LIMIT} 篇，请分批"
        )
    # 去重但保持顺序：同一问题选两次不该生成两篇一样的稿。
    seen: set[str] = set()
    unique = [q for q in question_ids if not (q in seen or seen.add(q))]

    created: list[dict] = []
    failed: list[dict] = []
    for qid in unique:
        try:
            article = generate_draft(
                conn, tracker_id, tenant_id,
                question_id=qid, reference=reference, style_key=style_key,
                api_key=api_key, transport=transport,
            )
            created.append({
                "id": article["id"],
                "title": article["title"],
                "question_id": qid,
                "style_key": article.get("style_key"),
                "style_name": article.get("style_name"),
                "title_candidates": article.get("title_candidates", []),
                "fact_count": article.get("fact_count", 0),
            })
        except AssistantError as exc:
            failed.append({"question_id": qid, "code": exc.code, "message": exc.message})
        except Exception as exc:
            # 单篇的意外异常（如某条数据畸形）也要隔离，不能让整批 500。
            failed.append({"question_id": qid, "code": "INTERNAL", "message": str(exc)[:200]})
    return {
        "created": created,
        "failed": failed,
        "requested": len(unique),
        "succeeded": len(created),
    }


def generate_draft(
    conn: sqlite3.Connection,
    tracker_id: str,
    tenant_id: str,
    *,
    question_id: str | None = None,
    reference: str = "",
    style_key: str = "auto",
    api_key: str | None = None,
    transport: Transport | None = None,
) -> dict:
    """收集素材 → 真调 LLM → 草稿/事实/阶段一次落库。

    调用失败抛 AssistantError，调用方回滚事务，不留「有稿无阶段」的中间态。
    style_key 默认 "auto"：按问题文本自动匹配骨架（价格/对比/判断/流程/深答…）；
    传具体 key 则以用户选择为准。
    """
    material = collect_material(
        conn, tracker_id, tenant_id,
        question_id=question_id, reference=reference, style_key=style_key,
    )
    generated = generate(material, api_key=api_key, transport=transport)
    # 自动匹配后真正生效的风格以 collect_material 的结果为准。
    style_key = material["style_key"]

    article = content_service.create_article(
        conn,
        tracker_id,
        tenant_id,
        {
            "title": generated["title"],
            "body": generated["body"],
            "question_id": question_id,
            "template_key": style_key if style_key in STYLE_TEMPLATES else DEFAULT_STYLE,
            "goal": "AI 生成待人工审核",
            # 来源标 ai：任务页据此区分「AI 生成」与「手写」，两者可信度不同
            "origin": "ai",
        },
    )
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    for pos, fact in enumerate(generated["facts"], start=1):
        conn.execute(
            """INSERT INTO article_fact(id, article_id, claim, verdict, source_ref, position)
               VALUES (?, ?, ?, 'pending', ?, ?)""",
            (str(uuid.uuid4()), article["id"], fact["claim"], fact["source_ref"], pos),
        )
    # 自用系统不搞计费：生成草稿不扣分、不记流水。
    # 必须提交：create_article 内部已 commit 过一次，fact 是新事务。
    # 这里不 commit，连接一关就回滚——草稿留了、事实全丢（真踩过）。
    conn.commit()
    return {
        **article,
        "model_version": generated["model_version"],
        "token_in": generated["token_in"],
        "token_out": generated["token_out"],
        "raw_uri": generated["raw_uri"],
        "fact_count": len(generated["facts"]),
        # 标题候选：落库用的是第一个，其余留给前端让人换。
        "title_candidates": generated.get("titles") or [article["title"]],
        # 风格信息：自动匹配时前端要能告诉用户「为什么用这个骨架」
        "style_key": style_key,
        "style_name": (STYLE_TEMPLATES.get(style_key) or {}).get("name", ""),
        "style_source": material.get("style_source", "explicit"),
        "source": "ai_generated_pending_review",
    }
