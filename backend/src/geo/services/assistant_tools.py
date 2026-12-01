"""AI 助手可调用的系统工具：定义、权限分级、执行与危险操作确认。

设计边界（2026-11-27 用户拍板）：
- 只读查询：全开放，助手直接给答案。
- 安全写：改采样次数、导入问题、生成报告/草稿等可回滚/可重跑的，直接做并回报。
- 危险写：删除、发布、系统更新等不可逆或对外动作，先返回确认令牌，
  用户点了「确认」才真执行（令牌短时有效、绑定会话租户）。

硬规则：
- tenant_id 由服务端注入，模型永远不能自己传——堵住跨租户读写。
- 工具只调现有 service/repository，不自己写 SQL 造口径。
- 没有 tenant 参数的函数（问题/文章/渠道 id 类）先查归属再执行。
- 工具结果统一截断，避免把整库塞进 LLM 上下文。
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from datetime import date, timedelta
from typing import Any, Callable

from geo.repositories import config_repository as config_repo
from geo.repositories import sqlite_repository as repo
from geo.services import (
    assistant_service,
    audit_service,
    config_service,
    content_service,
    metric_service,
    report_service,
    tracker_service,
)

READ = "read"
WRITE = "write"
DANGER = "danger"

MAX_RESULT_CHARS = 4000
CONFIRM_TTL = 300  # 确认令牌 5 分钟有效

_CONFIRMS: dict[str, dict] = {}
_CONFIRM_LOCK = threading.Lock()


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- 参数工具


def _period(days: int = 30) -> tuple[str, str]:
    today = date.today()
    return str(today - timedelta(days=days - 1)), str(today)


def _check_tracker(conn, tracker_id: str, tenant_id: str) -> dict:
    t = repo.get_tracker(conn, tracker_id, tenant_id)
    if not t:
        raise ToolError("NOT_FOUND", "监控对象不存在（或不属于当前账号）")
    return t


def _question_owner(conn, question_id: str, tenant_id: str) -> dict:
    # 归属校验统一走 repository，与 HTTP 路由同一份实现，避免两边口径分叉。
    row = config_repo.question_owner(conn, question_id, tenant_id)
    if not row:
        raise ToolError("NOT_FOUND", "问题不存在（或不属于当前账号）")
    return row


def _article_owner(conn, article_id: str, tenant_id: str) -> dict:
    row = conn.execute(
        "SELECT id, tenant_id, tracker_id FROM article WHERE id = ? AND tenant_id = ?",
        (article_id, tenant_id),
    ).fetchone()
    if not row:
        raise ToolError("NOT_FOUND", "文章不存在（或不属于当前账号）")
    return dict(row)


def _channel_owner(conn, channel_id: str, tenant_id: str) -> dict:
    # 表名是 channel_account，不是 channel；且 repo.get_channel 本身不校验租户，
    # 必须自己比对 tenant_id（与 app.py publish_article 同款）。
    ch = repo.get_channel(conn, channel_id)
    if not ch or ch["tenant_id"] != tenant_id:
        raise ToolError("NOT_FOUND", "渠道账号不存在（或不属于当前账号）")
    return ch


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_RESULT_CHARS:
        return value[:MAX_RESULT_CHARS] + "…（结果过长已截断）"
    if isinstance(value, dict):
        return {k: _clip(v) for k, v in value.items()}
    if isinstance(value, list):
        if len(value) > 50:
            return [_clip(v) for v in value[:50]] + [f"…（共 {len(value)} 条，只列前 50）"]
        return [_clip(v) for v in value]
    return value


def _iso_now() -> str:
    from geo.business_time import business_today

    return business_today() + "T09:00:00+08:00"


# ---------------------------------------------------------------- 只读工具


def _list_trackers(conn, tenant_id, args):
    items = repo.list_trackers(conn, tenant_id)
    return {"items": items, "total": len(items)}


def _get_tracker(conn, tenant_id, args):
    t = config_service.tracker_detail(conn, args["tracker_id"], tenant_id)
    if not t:
        raise ToolError("NOT_FOUND", "监控对象不存在")
    return t


def _list_questions(conn, tenant_id, args):
    _check_tracker(conn, args["tracker_id"], tenant_id)
    return config_repo.list_questions(conn, args["tracker_id"])


def _metrics(conn, tenant_id, args):
    tid = args["tracker_id"]
    _check_tracker(conn, tid, tenant_id)
    start = args.get("from") or _period()[0]
    end = args.get("to") or _period()[1]
    return metric_service.build_overview(
        conn, tid, start, end, args.get("model"), args.get("channel"), args.get("client")
    )


def _by_question(conn, tenant_id, args):
    tid = args["tracker_id"]
    _check_tracker(conn, tid, tenant_id)
    start = args.get("from") or _period()[0]
    end = args.get("to") or _period()[1]
    return metric_service.build_question_performance(conn, tid, start, end, args.get("client"))


def _list_answers(conn, tenant_id, args):
    tid = args["tracker_id"]
    _check_tracker(conn, tid, tenant_id)
    start = args.get("from") or _period()[0]
    end = args.get("to") or _period()[1]
    items, total = repo.list_answers(
        conn, tid, start, end, args.get("model"), args.get("question_id"),
        args.get("citation_scope", "all"), int(args.get("page", 1)),
        min(50, int(args.get("limit", 10))), client=args.get("client"),
    )
    return {"total": total, "items": items}


def _get_sampling(conn, tenant_id, args):
    _check_tracker(conn, args["tracker_id"], tenant_id)
    return config_service.sampling_overview(conn, args["tracker_id"])


def _list_reports(conn, tenant_id, args):
    _check_tracker(conn, args["tracker_id"], tenant_id)
    return {"items": report_repo_list(conn, args["tracker_id"], tenant_id)}


def report_repo_list(conn, tracker_id, tenant_id):
    from geo.repositories import report_repository

    return report_repository.list_reports(conn, tracker_id, tenant_id)


def _list_articles(conn, tenant_id, args):
    _check_tracker(conn, args["tracker_id"], tenant_id)
    return {"items": repo.list_articles(conn, args["tracker_id"], tenant_id)}


def _list_channels(conn, tenant_id, args):
    return {"items": repo.list_channels(conn, tenant_id)}


def _audit(conn, tenant_id, args):
    return {
        "items": audit_service.recent(
            conn, tenant_id, min(200, int(args.get("limit", 20))),
            args.get("action"), args.get("object_type"),
        )
    }


def _opportunities(conn, tenant_id, args):
    tid = args["tracker_id"]
    _check_tracker(conn, tid, tenant_id)
    start = args.get("from") or _period()[0]
    end = args.get("to") or _period()[1]
    return opportunity_build(conn, tid, start, end, args.get("limit"))


def opportunity_build(conn, tid, start, end, limit):
    from geo.services import opportunity_service

    return opportunity_service.build_opportunities(conn, tid, start, end, limit=limit)


# ---------------------------------------------------------------- 安全写工具


def _set_sampling(conn, tenant_id, args):
    _check_tracker(conn, args["tracker_id"], tenant_id)
    result = config_repo.update_sampling_times(
        conn, args["tracker_id"],
        core_times=args.get("core_times"), long_tail_times=args.get("long_tail_times"),
    )
    return result or {}


def _import_questions(conn, tenant_id, args):
    tid = args["tracker_id"]
    _check_tracker(conn, tid, tenant_id)
    items = args["items"]
    if not isinstance(items, list) or not items or len(items) > 500:
        raise ToolError("VALIDATION_ERROR", "items 必须是 1–500 条的问题数组")
    clean = []
    for item in items:
        text = str((item or {}).get("text") or "").strip()
        tier = (item or {}).get("tier") or "long_tail"
        if not text or tier not in ("core", "long_tail"):
            raise ToolError("VALIDATION_ERROR", "每条问题需 text 非空、tier 为 core|long_tail")
        clean.append({"text": text[:500], "tier": tier})
    return config_repo.import_questions(conn, tid, tenant_id, clean, _iso_now())


def _set_question_tier(conn, tenant_id, args):
    _question_owner(conn, args["question_id"], tenant_id)
    tier = args["tier"]
    if tier not in ("core", "long_tail"):
        raise ToolError("VALIDATION_ERROR", "tier 必须是 core|long_tail")
    return config_repo.update_question_tier(conn, args["question_id"], tier, _iso_now())


def _generate_report(conn, tenant_id, args):
    tid = args["tracker_id"]
    _check_tracker(conn, tid, tenant_id)
    start, end = args.get("from"), args.get("to")
    if not start or not end:
        raise ToolError("VALIDATION_ERROR", "生成报告需要 from 和 to（YYYY-MM-DD）")
    try:
        d_from = date.fromisoformat(start)
        d_to = date.fromisoformat(end)
    except ValueError:
        raise ToolError("VALIDATION_ERROR", "日期格式必须是 YYYY-MM-DD")
    if (d_to - d_from).days < 1 or (d_to - d_from).days > 92:
        raise ToolError("VALIDATION_ERROR", "报告周期需在 2–92 天之间")
    result = report_service.generate(conn, tid, tenant_id, start, end, _iso_now())
    return {"id": result.get("id"), "period": result.get("period"), "reused": result.get("reused", False)}


def _generate_draft(conn, tenant_id, args):
    tid = args["tracker_id"]
    _check_tracker(conn, tid, tenant_id)
    result = assistant_service.generate_draft(
        conn, tid, tenant_id,
        question_id=args.get("question_id"),
        reference=str(args.get("reference") or "")[:2000],
    )
    return {"id": result["id"], "title": result["title"], "fact_count": result["fact_count"]}


def _create_article(conn, tenant_id, args):
    tid = args["tracker_id"]
    _check_tracker(conn, tid, tenant_id)
    title = str(args.get("title") or "").strip()
    body = str(args.get("body") or "").strip()
    if not title or not body:
        raise ToolError("VALIDATION_ERROR", "新建文章需要 title 和 body")
    result = content_service.create_article(
        conn, tid, tenant_id,
        {"title": title[:200], "body": body,
         "question_id": args.get("question_id"), "template_key": args.get("template_key")},
    )
    return {"id": result["id"], "title": result["title"]}


def _add_channel(conn, tenant_id, args):
    platform_key = str(args.get("platform_key") or "").strip()
    account_name = str(args.get("account_name") or "").strip()
    if not platform_key or not account_name:
        raise ToolError("VALIDATION_ERROR", "需要 platform_key 和 account_name")
    result = repo.create_channel(conn, tenant_id, platform_key, platform_key, account_name[:80])
    return {"id": result["id"], "platform_key": platform_key, "account_name": account_name}


# ---------------------------------------------------------------- 危险写工具


def _delete_question(conn, tenant_id, args):
    owner = _question_owner(conn, args["question_id"], tenant_id)
    return config_repo.delete_question(conn, args["question_id"]) or owner


def _delete_channel(conn, tenant_id, args):
    ch = _channel_owner(conn, args["channel_id"], tenant_id)
    ok = repo.delete_channel(conn, tenant_id, args["channel_id"])
    if not ok:
        raise ToolError("CONFLICT", "该账号已有发布记录，不能删除（保归因链）")
    return {"id": ch["id"], "deleted": True}


def _delete_tracker(conn, tenant_id, args):
    tid = args["tracker_id"]
    t = _check_tracker(conn, tid, tenant_id)
    return config_repo.delete_tracker(conn, tid, tenant_id) or {"id": tid, "name": t.get("name")}


def _publish_article(conn, tenant_id, args):
    """发任务入队并派 worker，语义与 app.py publish_article 完全一致。

    2026-12-01 修：旧实现查了不存在的 channel 表、把渠道 id 数组直接传给
    要 dict 列表的 create_publications、把返回的 tuple 当 dict 用——确认执行
    必然 500。这里对齐 API 路径的参数形态、锁责任分界与 worker 派发。
    """
    from geo.services import publish_service
    from geo.settings import settings

    _article_owner(conn, args["article_id"], tenant_id)  # 先校验归属
    article = repo.get_article(conn, args["article_id"])  # 发布需要完整字段（title/images）
    channel_ids = args.get("channel_ids") or []
    if not isinstance(channel_ids, list) or not channel_ids:
        raise ToolError("VALIDATION_ERROR", "需要 channel_ids 非空数组")

    # 逐个校验渠道归属/状态/标题，全部通过才入队——不留半套记录。
    targets, blocked = [], []
    for cid in channel_ids:
        try:
            ch = _channel_owner(conn, str(cid), tenant_id)
        except ToolError:
            blocked.append(f"{cid}: 渠道不存在或不属于当前账号")
            continue
        if ch["status"] != "connected":
            blocked.append(f"{ch['platform_name']}: 状态 {ch['status']}")
            continue
        title_err = publish_service.title_error(ch["platform_key"], article["title"])
        if title_err:
            blocked.append(f"{ch['platform_name']}: {title_err}")
            continue
        targets.append(ch)
    if blocked:
        raise ToolError("CHANNEL_NOT_CONNECTED", "存在不可发布渠道，未发起任何发布：" + "；".join(blocked))

    # 锁按 platform_key 粒度，同平台多账号去重，避免自己锁自己。
    locked_keys: list[str] = []
    if settings.publish_worker_enabled:
        for ch in targets:
            key = ch["platform_key"]
            if key in locked_keys:
                continue
            if not publish_service.try_channel_lock(key):
                for k in locked_keys:
                    publish_service.release_channel_lock(k)
                raise ToolError("CHANNEL_BUSY", f"{ch['platform_name']} 正在登录或发布中")
            locked_keys.append(key)

    try:
        # create_publications 要 channel dict 列表、返回 (created, requeued, existing) 三元组。
        created, requeued, existing = repo.create_publications(
            conn, article["id"], targets, _iso_now()
        )
        to_dispatch = [*created, *requeued]
        pub_channels = repo.get_publication_channels(conn, to_dispatch) if to_dispatch else []
    except Exception:
        for k in locked_keys:
            publish_service.release_channel_lock(k)
        raise

    # 锁由 worker 收尾释放；本轮全是 existing 没有 worker 时要自己归还。
    key_of = {ch["id"]: ch["platform_key"] for ch in targets}
    dispatched_keys: set[str] = set()
    if settings.publish_worker_enabled and pub_channels:
        for row in pub_channels:
            key = key_of[row["channel_id"]]
            dispatched_keys.add(key)
            publish_service.spawn_publication_worker(row["id"], key, article)
    for key in locked_keys:
        if key not in dispatched_keys:
            publish_service.release_channel_lock(key)

    return {
        "article_id": article["id"],
        "status": "queued",
        "created": created,
        "requeued": requeued,
        "existing": existing,
        "integration": "real",
        "worker": settings.publish_worker_enabled,
    }


# ---------------------------------------------------------------- 工具表

TOOLS: dict[str, dict] = {}


def _register(name, description, schema, level, fn):
    TOOLS[name] = {
        "name": name,
        "description": description,
        "input_schema": schema,
        "level": level,
        "fn": fn,
    }


def _obj(properties, required=None):
    return {"type": "object", "properties": properties, "required": required or []}


def _s(desc):
    return {"type": "string", "description": desc}


_TRACKER = {"tracker_id": _s("监控对象 ID；不确定时先调 list_trackers")}
_PERIOD = {"from": _s("起始日期 YYYY-MM-DD，可省略取近30天"), "to": _s("结束日期 YYYY-MM-DD，可省略取今天")}

_register("list_trackers", "列出当前账号下所有监控对象（名称、品牌、状态、问题数）。任何涉及具体对象的问题都可先调它拿 ID。", _obj({}), READ, _list_trackers)
_register("get_tracker_detail", "看某个监控对象的详情：品牌、别名、竞品、关键词、采样计划、数据范围。", _obj(_TRACKER, ["tracker_id"]), READ, _get_tracker)
_register("list_questions", "列出某对象当前生效问题集里的问题，含层级(core/long_tail)、样本数、每日采样。", _obj(_TRACKER, ["tracker_id"]), READ, _list_questions)
_register("get_metrics", "查某对象的指标概览：提及率、提及数、覆盖率、平均排名、Top1/Top3 等。传 from/to 指定周期。", _obj({**_TRACKER, **_PERIOD, "model": _s("模型 key，可省略"), "channel": _s("渠道，可省略"), "client": _s("web 或 mobile，可省略")}, ["tracker_id"]), READ, _metrics)
_register("get_question_performance", "分问题表现：每题样本数、提及率、平均位次；样本不足会标待积累。", _obj({**_TRACKER, **_PERIOD}, ["tracker_id"]), READ, _by_question)
_register("list_answers", "查原始回答明细，可按模型/问题过滤、分页。", _obj({**_TRACKER, **_PERIOD, "model": _s("模型 key"), "question_id": _s("问题 ID"), "page": {"type": "integer"}, "limit": {"type": "integer"}}, ["tracker_id"]), READ, _list_answers)
_register("get_sampling_plan", "查采样计划：核心/长尾每周期次数、模型、每日计划量、失败率。", _obj(_TRACKER, ["tracker_id"]), READ, _get_sampling)
_register("list_reports", "列出某对象已生成的报告及周期、提及率、是否可对比。", _obj(_TRACKER, ["tracker_id"]), READ, _list_reports)
_register("list_articles", "列出某对象的文章：标题、状态、事实待核数、发布数。", _obj(_TRACKER, ["tracker_id"]), READ, _list_articles)
_register("list_channels", "列出所有发布渠道账号及连接状态。", _obj({}), READ, _list_channels)
_register("list_audit_logs", "查操作审计日志：谁在什么时候做了什么删除/纠正/重算。", _obj({"limit": {"type": "integer"}, "action": _s("动作名，可省略"), "object_type": _s("对象类型，可省略")}), READ, _audit)
_register("get_opportunities", "查优化机会清单（按证据排序的内容建议，不是效果预测）。", _obj({**_TRACKER, **_PERIOD, "limit": {"type": "integer"}}, ["tracker_id"]), READ, _opportunities)

_register("set_sampling_times", "改某对象的核心/长尾每周期采样次数（≥1 的整数，立即生效）。", _obj({**_TRACKER, "core_times": {"type": "integer"}, "long_tail_times": {"type": "integer"}}, ["tracker_id"]), WRITE, _set_sampling)
_register("import_questions", "批量导入问题到某对象当前问题集。* 开头可设核心，但本工具用 tier 字段更明确；最多 500 条，自动去重。", _obj({**_TRACKER, "items": {"type": "array", "items": _obj({"text": _s("问题文本"), "tier": _s("core 或 long_tail")}, ["text"])}, "tier_default": _s("未给 tier 时默认 long_tail")}, ["tracker_id", "items"]), WRITE, _import_questions)
_register("set_question_tier", "把一条问题改成核心或长尾（次日生效，不改历史采样）。", _obj({"question_id": _s("问题 ID"), "tier": _s("core 或 long_tail")}, ["question_id", "tier"]), WRITE, _set_question_tier)
_register("generate_report", "生成某对象指定周期的冻结报告（2–92 天）；同周期重复生成会复用已有报告。", _obj({**_TRACKER, "from": _s("YYYY-MM-DD"), "to": _s("YYYY-MM-DD")}, ["tracker_id", "from", "to"]), WRITE, _generate_report)
_register("generate_article_draft", "真调 LLM 生成草稿（落 article_fact + 六阶段，仍需人工核对）。", _obj({**_TRACKER, "question_id": _s("关联问题 ID，可省略"), "reference": _s("补充素材，可省略")}, ["tracker_id"]), WRITE, _generate_draft)
_register("create_article", "人工新建文章草稿（标题+正文，不调 LLM）。", _obj({**_TRACKER, "title": _s("标题"), "body": _s("正文")}, ["tracker_id", "title", "body"]), WRITE, _create_article)
_register("add_channel_account", "添加发布渠道账号（添加后需单独连接/检测）。", _obj({"platform_key": _s("平台 key"), "account_name": _s("账号名")}, ["platform_key", "account_name"]), WRITE, _add_channel)

_register("delete_question", "【危险】删除一条问题及其全部答案/引用/报告关联，不可恢复。", _obj({"question_id": _s("问题 ID")}, ["question_id"]), DANGER, _delete_question)
_register("delete_channel", "【危险】删除一个发布渠道账号；已有发布记录的不能删。", _obj({"channel_id": _s("渠道账号 ID")}, ["channel_id"]), DANGER, _delete_channel)
_register("delete_tracker", "【危险】删除整个监控对象（连带问题/答案/报告/文章），不可恢复。", _obj(_TRACKER, ["tracker_id"]), DANGER, _delete_tracker)
_register("publish_article", "【危险】把文章发布到已连接渠道（对外动作，需先确认渠道已连接）。", _obj({"article_id": _s("文章 ID"), "channel_ids": {"type": "array", "items": {"type": "string"}}}, ["article_id", "channel_ids"]), DANGER, _publish_article)


def tool_definitions() -> list[dict]:
    """给 LLM 的 tools 参数——只给 name/description/input_schema，不给 level/fn。"""
    return [
        {"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]}
        for t in TOOLS.values()
    ]


# ---------------------------------------------------------------- 确认令牌


def create_confirmation(tool_name: str, arguments: dict, tenant_id: str) -> str:
    token = secrets.token_urlsafe(24)
    with _CONFIRM_LOCK:
        _CONFIRMS[token] = {
            "tool": tool_name, "arguments": arguments,
            "tenant_id": tenant_id, "expires_at": time.time() + CONFIRM_TTL,
        }
    return token


def consume_confirmation(token: str, tool_name: str, tenant_id: str) -> dict:
    with _CONFIRM_LOCK:
        item = _CONFIRMS.pop(token, None)
    if not item or item["expires_at"] <= time.time():
        raise ToolError("CONFIRM_EXPIRED", "确认已过期，请重新提问")
    if item["tenant_id"] != tenant_id or item["tool"] != tool_name:
        raise ToolError("CONFIRM_INVALID", "确认与操作不匹配")
    return item["arguments"]


# ---------------------------------------------------------------- 执行入口


def execute(conn, name: str, arguments: dict, tenant_id: str) -> dict:
    """执行一个工具；危险级不直接做，返回确认令牌与操作摘要。"""
    tool = TOOLS.get(name)
    if not tool:
        raise ToolError("UNKNOWN_TOOL", f"未知工具 {name}")
    args = arguments or {}
    if not isinstance(args, dict):
        raise ToolError("VALIDATION_ERROR", "工具参数必须是对象")

    if tool["level"] == DANGER:
        token = create_confirmation(name, args, tenant_id)
        return {
            "need_confirmation": True,
            "confirm_token": token,
            "tool": name,
            "arguments": _clip(args),
            "summary": tool["description"].replace("【危险】", ""),
            "expires_in": CONFIRM_TTL,
        }

    try:
        result = tool["fn"](conn, tenant_id, args)
    except ToolError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise ToolError("VALIDATION_ERROR", str(exc)) from exc
    return _clip(result if result is not None else {"ok": True})


def execute_confirmed(conn, token: str, tenant_id: str) -> dict:
    with _CONFIRM_LOCK:
        item = dict(_CONFIRMS.get(token) or {})
    if not item:
        raise ToolError("CONFIRM_EXPIRED", "确认已过期，请重新提问")
    args = consume_confirmation(token, item["tool"], tenant_id)
    try:
        result = TOOLS[item["tool"]]["fn"](conn, tenant_id, args)
    except ToolError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise ToolError("VALIDATION_ERROR", str(exc)) from exc
    return _clip(result if result is not None else {"ok": True})
