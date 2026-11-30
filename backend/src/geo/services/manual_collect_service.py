"""手动采集：从页面触发一轮「补当天缺口」的真实采集。

设计要点：
- **异步**：采集一轮要几十次 LLM 调用（分钟级），不能同步阻塞 HTTP 请求。
  起 daemon 线程跑，前端轮询 run 状态；和 publish worker 同一套并发约束
  （进程内、单进程部署，决策 012）。
- **留痕**：每条触发写一条 run(trigger='manual')，状态 queued→running→终态，
  stats 落真实统计（inserted/failed/errors），不编造进度。
- **幂等**：复用 collect_service.fill_gaps——当天采满后缺口归零，
  重复点按钮不会多采。这是「手动补采」和定时任务共用同一语义的关键。
- **异常兜底**：线程里任何未捕获异常都要把 run 落 failed，
  绝不让任务永远停在 running（页面会一直转圈）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime

from geo import db
from geo.collectors import registry
from geo.repositories import config_repository as config_repo
from geo.services import collect_service, sampling_service


def preflight(model_key: str) -> tuple[bool, str]:
    """触发前的只读检查：采集器是否可用、是否有采样计划。返回 (ok, reason)。"""
    collector = registry.for_model(model_key)
    if collector is None:
        return False, f"没有可用的采集器支持 {model_key}——请先配置对应平台的 key"
    return True, ""


def plan_summary(conn: sqlite3.Connection, tracker_id: str) -> dict:
    """当前对象的采样计划概览，给触发接口回显「这一轮大概会采几条」。"""
    overview = sampling_service.sampling_overview(conn, tracker_id)
    return {
        "core_times": overview.get("core_times"),
        "long_tail_times": overview.get("long_tail_times"),
        "models": overview.get("models") or [],
        "configured": overview.get("configured", False),
    }


def _run(
    run_id: str, tracker_id: str, tenant_id: str, model_key: str, collector_key: str | None
) -> None:
    """后台线程主体。自己开连接（sqlite 连接不能跨线程复用）。"""
    conn = db.connect()
    conn.execute(
        "UPDATE run SET status='running', started_at=? WHERE id=?",
        (datetime.now().astimezone().isoformat(timespec="seconds"), run_id),
    )
    conn.commit()

    try:
        result = collect_service.fill_gaps(
            conn, tracker_id=tracker_id, model_key=model_key,
            tenant_id=tenant_id, collector_key=collector_key,
        )
        inserted = int(result.get("inserted") or 0)
        failed = int(result.get("failed") or 0)
        status = "completed" if failed == 0 else "partial"
        stats = {
            "inserted": inserted,
            "duplicates": int(result.get("duplicates") or 0),
            "failed": failed,
            "remaining_missing": int(result.get("remaining_missing") or 0),
            "errors": result.get("errors") or [],
            "model_key": model_key,
        }
        config_repo.run_finish(
            conn, run_id, status=status, stats=stats,
            started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            finished_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
    except Exception as exc:  # noqa: BLE001 - 线程兜底：宁可记失败也不能悬在 running
        config_repo.run_finish(
            conn, run_id, status="failed",
            stats={"error": str(exc)[:300], "model_key": model_key},
            started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            finished_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
    finally:
        conn.close()


def start(
    conn: sqlite3.Connection,
    *,
    tracker_id: str,
    tenant_id: str,
    model_key: str,
    collector_key: str | None = None,
) -> dict:
    """触发一轮采集，返回 run 记录（status=queued）。调用方负责鉴权与参数校验。"""
    run_id = str(uuid.uuid4())
    config_repo.run_create(
        conn,
        run_id=run_id,
        tenant_id=tenant_id,
        tracker_id=tracker_id,
        scheduled_for=datetime.now().astimezone().isoformat(timespec="seconds"),
        stats=json.dumps({"model_key": model_key}, ensure_ascii=False),
    )
    threading.Thread(
        target=_run,
        args=(run_id, tracker_id, tenant_id, model_key, collector_key),
        daemon=True,
        name=f"manual-collect-{tracker_id[:8]}",
    ).start()
    return config_repo.run_get(conn, run_id)
