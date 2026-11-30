"""AI 助手对话（roadmap E4 收口）：基于系统真实数据回答运营问题。

与 assistant_service（写作）的区别：
- 写作把素材拼成"写一篇短文"指令、强制 JSON 输出、落 article；
- 这里把真实指标快照拼成"回答问题"指令、返回纯文本、不落文章。
两者共用同一套 LLM 客户端（DeepSeek Anthropic 兼容端点）与原始响应存档。

诚实边界（贯穿全项目）：
- 回答只依据 snapshot 里的真实数据；数据不足就直说，不编造结论。
- 快照来自 metric_service / assistant_service.collect_material，不另写 SQL、不臆造。
- 自用系统不搞计费：提问不扣分、不记流水，失败显式报错即可。
"""

from __future__ import annotations

import json
import os

from geo.collectors import keys
from geo.collectors.base import CollectorError
from geo.collectors.failures import raise_for_network, raise_for_status
from geo.collectors.http import DEFAULT_TIMEOUT, HttpResponse, Transport, post_json
from geo.collectors.rawlog import save_raw
from geo.services import assistant_service, metric_service

ENDPOINT = "https://api.deepseek.com/anthropic/v1/messages"
DEFAULT_MODEL = "deepseek-chat"
MAX_TOKENS = 800
SNAPSHOT_DAYS = 30


class ChatError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def available() -> bool:
    return assistant_service.available()


def _period(days: int = SNAPSHOT_DAYS) -> tuple[str, str]:
    """用当前日期回看 N 天，格式与 metric_service 的 period 一致（YYYY-MM-DD）。"""
    from datetime import date, timedelta

    today = date.today()
    return (str(today - timedelta(days=days - 1)), str(today))


def snapshot(conn, tracker_id: str, tenant_id: str) -> dict:
    """收集真实数据快照。只调现有 service，不臆造、不重复写 SQL。"""
    # AI 助手是只读数据回答问题，不是写稿——不需要关联问题。
    tracker = assistant_service.collect_material(
        conn, tracker_id, tenant_id, require_question=False
    )
    start, end = _period()
    overview = metric_service.build_overview(conn, tracker_id, start, end, None, None, None)
    cards = overview.get("cards", {})
    # 只挑能回答问题的关键指标，避免把整包塞进 prompt 烧 token。
    return {
        "brand": tracker.get("brand_name") or tracker.get("tracker_name") or "该品牌",
        "period": {"from": start, "to": end},
        "sample_total": overview.get("sample_total"),
        "valid_total": overview.get("valid_total"),
        "mention_count": cards.get("mention_count"),
        "mention_rate": (cards.get("mention_rate") or {}).get("value"),
        "avg_rank": (cards.get("avg_rank") or {}).get("value"),
        "coverage_rate": (cards.get("coverage_rate") or {}).get("value"),
        "top3_rate": (cards.get("top3_rate") or {}).get("value"),
        "keywords": tracker.get("keywords") or [],
        "client_profile": tracker.get("client_profile") or {},
    }


def build_prompt(snap: dict, question: str) -> str:
    lines = [
        "你是 GEO 运营助手，基于下面给出的【系统真实数据快照】回答运营人员的问题。",
        "硬性要求：",
        "1. 只用快照里的数据说话；快照没有的数据就说「快照里没有这项数据」，不要编。",
        "2. 不要给承诺性结论（如「保证提升」）；可以指出数据本身说明的现象和局限。",
        "3. 数字照抄快照原值，不要换算成百分比以外的形式，也不要四舍五入改变含义。",
        "4. 回答用简洁中文，直接回应问题，不写无关的套话。",
        "\n系统真实数据快照（来自本系统库，非估算）：",
        json.dumps(snap, ensure_ascii=False, indent=2),
        f"\n运营人员的问题：{question.strip()[:1000]}",
    ]
    return "\n".join(lines)


def ask(
    snap: dict,
    question: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float | None = None,
    transport: Transport | None = None,
) -> dict:
    """真调一次 LLM 回答问题。失败抛 ChatError，由调用方显式报错。"""
    key = api_key or keys.get_key("deepseek")
    if not key:
        raise ChatError("NOT_CONFIGURED", "没有 DeepSeek key，AI 助手不可用")
    payload = {
        "model": model or os.getenv("GEO_DEEPSEEK_WRITER_MODEL", DEFAULT_MODEL),
        "max_tokens": MAX_TOKENS,
        "stream": False,
        "messages": [{"role": "user", "content": build_prompt(snap, question)}],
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
            raise_for_network(exc, "AI 助手", 60)
        except CollectorError as net_exc:
            raise ChatError(net_exc.code, str(net_exc)) from exc
        raise
    try:
        raise_for_status(response, "AI 助手")
    except CollectorError as exc:
        raise ChatError(exc.code, str(exc)) from exc

    try:
        raw_body = json.loads(response.body.decode("utf-8", "replace"))
    except ValueError as exc:
        raise ChatError("BAD_RESPONSE", f"助手响应不是 JSON：{exc}") from exc
    answer = assistant_service._parse_message(raw_body)
    if not answer or not answer.strip():
        raise ChatError("EMPTY_RESPONSE", "助手返回了空回答")
    raw_uri, save_error = save_raw("deepseek-assistant", raw_body)
    usage = raw_body.get("usage") or {}
    return {
        "answer": answer.strip(),
        "model_version": raw_body.get("model") or payload["model"],
        "token_in": usage.get("input_tokens"),
        "token_out": usage.get("output_tokens"),
        "raw_uri": raw_uri,
        "raw_save_error": save_error,
        "latency_ms": response.elapsed_ms if isinstance(response, HttpResponse) else None,
    }


MAX_TOOL_ROUNDS = 4


def _call_llm(
    messages: list[dict],
    *,
    system: str = "",
    tools: list[dict] | None = None,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float | None = None,
    transport: Transport | None = None,
) -> tuple[dict, dict]:
    """裸调一次 Anthropic 兼容端点，返回 (原始响应体, 统计)。

    与 ask() 的区别：支持 system/tools 与任意 messages 结构（多轮工具循环）。
    不在内部存原始响应——由调用方在整轮结束后统一存档，避免每轮都落一条。
    """
    key = api_key or keys.get_key("deepseek")
    if not key:
        raise ChatError("NOT_CONFIGURED", "没有 DeepSeek key，AI 助手不可用")
    payload = {
        "model": model or os.getenv("GEO_DEEPSEEK_WRITER_MODEL", DEFAULT_MODEL),
        "max_tokens": MAX_TOKENS + 400,
        "stream": False,
        "messages": messages,
    }
    if system:
        payload["system"] = system
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = {"type": "auto"}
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
            raise_for_network(exc, "AI 助手", 60)
        except CollectorError as net_exc:
            raise ChatError(net_exc.code, str(net_exc)) from exc
        raise
    try:
        raise_for_status(response, "AI 助手")
    except CollectorError as exc:
        raise ChatError(exc.code, str(exc)) from exc
    try:
        raw = json.loads(response.body.decode("utf-8", "replace"))
    except ValueError as exc:
        raise ChatError("BAD_RESPONSE", f"助手响应不是 JSON：{exc}") from exc
    usage = raw.get("usage") or {}
    return raw, {
        "model_version": raw.get("model") or payload["model"],
        "token_in": usage.get("input_tokens"),
        "token_out": usage.get("output_tokens"),
        "latency_ms": response.elapsed_ms if isinstance(response, HttpResponse) else None,
    }


def _text_of(content) -> str:
    """从 Anthropic content 数组里抽纯文本，忽略 tool_use 块。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(
        str(b.get("text") or "") for b in content
        if isinstance(b, dict) and b.get("type") == "text"
    ).strip()


def ask_with_tools(
    conn,
    tenant_id: str,
    question: str,
    *,
    tracker_id: str | None = None,
    confirm_token: str | None = None,
    confirmed_tool: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float | None = None,
    transport: Transport | None = None,
) -> dict:
    """带系统工具调用的助手：只读/安全写直接执行，危险操作先给确认卡。

    confirm_token + confirmed_tool 是用户点了确认后的第二次调用：
    先执行危险操作，把结果作为工具结果交给 LLM 总结。
    """
    from geo.services import assistant_tools as tools

    # 显式传入 api_key 时以它为准：调用方已经准备好 key，不必再去翻环境变量和
    # keys.local.json。旧检查只认 available()，导致"传了 api_key 也报未配置"。
    if not (api_key or available()):
        raise ChatError("NOT_CONFIGURED", "没有配置 LLM key，AI 助手不可用")

    steps: list[dict] = []
    system = (
        "你是 GEO Insight 系统的运营助手。你可以调用工具查询真实数据、执行低风险操作。\n"
        "硬性要求：\n"
        "1. 数据必须来自工具返回，不许凭记忆或推测报数字；工具没给就说没查到。\n"
        "2. 涉及具体监控对象时先调 list_trackers 拿 ID，不要猜 ID。\n"
        "3. 标【危险】的操作会返回 need_confirmation：把确认卡交给用户、不要声称已完成，"
        "等用户确认后再说执行结果。\n"
        "4. 安全写操作执行后，明确告诉用户做了什么、结果是什么。\n"
        "5. 回答简洁中文，不写套话，不给「保证提升」这类承诺。"
    )

    pre_result = None
    if confirm_token and confirmed_tool:
        try:
            pre_result = tools.execute_confirmed(conn, confirm_token, tenant_id)
            steps.append({
                "tool": confirmed_tool, "status": "confirmed",
                "summary": f"已确认执行 {confirmed_tool}",
            })
        except tools.ToolError as exc:
            pre_result = {"error": exc.code, "message": exc.message}
            steps.append({"tool": confirmed_tool, "status": "error", "summary": exc.message})

    first_content: list = [{"type": "text", "text": question.strip()[:2000]}]
    if pre_result is not None:
        first_content.append({
            "type": "text",
            "text": f"用户已确认执行 {confirmed_tool}，工具结果：{json.dumps(pre_result, ensure_ascii=False)}",
        })
    if tracker_id:
        first_content.append({"type": "text", "text": f"当前页面关注的监控对象 ID：{tracker_id}"})

    messages = [{"role": "user", "content": first_content}]
    raw_final = None
    stats: dict = {}
    last_tokens = [0, 0]

    for _ in range(MAX_TOOL_ROUNDS):
        raw, round_stats = _call_llm(
            messages, system=system, tools=tools.tool_definitions(),
            api_key=api_key, model=model, timeout=timeout, transport=transport,
        )
        raw_final = raw
        stats = round_stats
        u = raw.get("usage") or {}
        last_tokens = [u.get("input_tokens") or 0, u.get("output_tokens") or 0]
        content = raw.get("content") or []
        tool_uses = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
        if not tool_uses:
            break

        results = []
        for block in tool_uses:
            name = block.get("name") or ""
            args = block.get("input") or {}
            try:
                out = tools.execute(conn, name, args, tenant_id)
                status = "need_confirmation" if out.get("need_confirmation") else "ok"
                steps.append({
                    "tool": name, "status": status,
                    "summary": out.get("summary") or name,
                    "confirm_token": out.get("confirm_token"),
                    "arguments": out.get("arguments"),
                })
            except tools.ToolError as exc:
                out = {"error": exc.code, "message": exc.message}
                steps.append({"tool": name, "status": "error", "summary": exc.message})
            results.append({
                "type": "tool_result",
                "tool_use_id": block.get("id"),
                "content": json.dumps(out, ensure_ascii=False),
            })

        # Anthropic 要求 tool_result 必须在同一条 user 消息里、且排在文本之前。
        messages.append({"role": "assistant", "content": content})
        messages.append({"role": "user", "content": results})
    else:
        raise ChatError("TOOL_LOOP_LIMIT", "工具调用轮数超过上限，请缩小问题范围重试")

    answer = _text_of(raw_final.get("content") if raw_final else None)
    if not answer:
        answer = "我调用了工具但没能生成文字结论，请换个问法重试。"
    raw_uri, save_error = save_raw("deepseek-assistant-tools", raw_final or {})
    return {
        "answer": answer,
        "steps": steps,
        "model_version": stats.get("model_version"),
        "token_in": last_tokens[0],
        "token_out": last_tokens[1],
        "raw_uri": raw_uri,
        "raw_save_error": save_error,
        "latency_ms": stats.get("latency_ms"),
        "tool_rounds": len(steps),
    }


def ask_for_tracker(
    conn,
    tenant_id: str,
    tracker_id: str,
    question: str,
    *,
    chat_fn=None,
) -> dict:
    """校验监控对象 → 收集真实快照 → 真调 LLM，返回回答与数据区间。

    自用系统不搞计费：这里不做扣分/冲正/余额，失败显式抛 ChatError。
    chat_fn 可注入，测试不用联网。
    """
    from geo.repositories import sqlite_repository as repo

    if not repo.get_tracker(conn, tracker_id, tenant_id):
        raise ChatError("NOT_FOUND", "监控对象不存在")

    call = chat_fn or ask
    # 只有真要调 LLM 时才要求 key。注入了 chat_fn 的调用方（测试、离线评估）
    # 根本不联网，卡在这里会让"能注入的缝"变成假的。
    if call is ask and not available():
        raise ChatError("NOT_CONFIGURED", "没有配置 LLM key，AI 助手不可用")

    snap = snapshot(conn, tracker_id, tenant_id)
    result = call(snap, question)
    return {**result, "snapshot_period": snap.get("period")}
