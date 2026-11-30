"""一条命令跑完所有前端/接口检查（E2E 编排）。

为什么要这个脚本
----------------
`backend/scripts/*.mjs` 有两类前置条件，混在一起跑必然出假红：
  1. 需要**免鉴权**实例（GEO_AUTH_REQUIRED=0）：pagecheck / browsercheck / interactioncheck…
  2. 需要**开鉴权**实例（GEO_AUTH_REQUIRED=1）：authflowcheck / focuscheck / passwordcheck…
  3. 打自己声明的独立端口（8137~8157）：assetcheck / sitecheck / writer_api_eval…
另外它们对数据有要求（markdown 样本、发布记录、台账），缺数据时脚本会 SKIP
而不是 FAIL——这里把 SKIP 单独统计，不混进"通过"里假装全绿。

用法
----
    py -3.12 backend/scripts/check_all.py            # 全跑
    py -3.12 backend/scripts/check_all.py --only auth   # 只跑某一组
    py -3.12 backend/scripts/check_all.py --list        # 看分组

退出码：0=全部通过（SKIP 不算失败）；1=有 FAIL。
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
SCRIPTS = BACKEND / "scripts"
SRC = BACKEND / "src"
REAL_DB = REPO / "geo.db"

NOAUTH_PORT = 8301
AUTH_PORT = 8302
AUTH_PASSWORD = "check-all-pass-123"

# 需要免鉴权实例的脚本（打 NOAUTH_PORT）
NOAUTH_SCRIPTS = [
    "pagecheck.mjs", "browsercheck.mjs", "pagercheck.mjs", "interactioncheck.mjs",
    "mdrendercheck.mjs", "citecheck.mjs", "chatviewcheck.mjs", "assistantcheck.mjs",
    "globalassistantcheck.mjs", "uifixcheck.mjs", "opportunitycheck.mjs",
    "backcheck.mjs", "manualcollectcheck.mjs", "loopcheck.mjs",
    "articlefiltercheck.mjs", "studiolayoutcheck.mjs", "questiondetailcheck.mjs",
    "sourcebadgecheck.mjs", "provenancecheck.mjs", "publinkcheck.mjs",
    "pubtextcheck.mjs", "modelbadgecheck.mjs", "aigeneratecheck.mjs",
    "taskcheck.mjs", "pagelinkcheck.mjs", "seededprofilecheck.mjs",
    "imagecheck.mjs", "ledgercheck.mjs",
]
# 需要开鉴权实例的脚本（打 AUTH_PORT）
# 注意：authcheck 不在这里——它自己 spawn 一个 run.py 实例（8139），
# 塞 GEO_BASE 反而会覆盖它自己的地址。见 SELF_SPAWN_SCRIPTS。
AUTH_SCRIPTS = [
    "authflowcheck.mjs", "focuscheck.mjs", "passwordcheck.mjs",
    "aifactcheck.mjs", "aigenbuttoncheck.mjs",
]
# 自己起实例、不该被塞 GEO_BASE 的脚本（单列一组，串行跑）
SELF_SPAWN_SCRIPTS = [
    "authcheck.mjs",
]
# 跑之前要先灌演示资料的脚本（seed_demo_profile / seed_demo_assets）。
# 这几个验的是「台账/落地页/资料归档」有内容可核对——库是空的就无从验起。
NEEDS_DEMO_PROFILE = {
    "seededprofilecheck.mjs", "ledgersitecheck.mjs", "sitecheck.mjs",
    "factreviewcheck.mjs", "factreviewuicheck.mjs", "sopflowcheck.mjs",
}
# 自己声明端口的脚本，由 run_isolated 逐个起临时实例
ISOLATED_SCRIPTS = [
    "assetcheck.mjs", "filescheck.mjs", "factreviewcheck.mjs",
    "modelhintcheck.mjs", "multichannelcheck.mjs", "p2check.mjs",
    "sitecheck.mjs", "sopflowcheck.mjs", "writer_api_eval.mjs",
    "writer_errorcheck.mjs",
]

# 各脚本自报的默认端口（与文件里的 `|| "http://127.0.0.1:NNNN"` 对齐）
ISOLATED_PORTS = {
    "assetcheck.mjs": 8149, "filescheck.mjs": 8149,
    "factreviewcheck.mjs": 8145, "modelhintcheck.mjs": 8138,
    "multichannelcheck.mjs": 8157, "p2check.mjs": 8137,
    "sitecheck.mjs": 8148, "sopflowcheck.mjs": 8151,
    "writer_api_eval.mjs": 8139, "writer_errorcheck.mjs": 8139,
}


def _utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) != 0


def wait_ready(port: int, timeout: float = 45.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1):
                return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.4)
    return False


def start_instance(port: int, db: Path, auth: bool) -> subprocess.Popen:
    env = {
        "GEO_DB_PATH": str(db),
        "GEO_AUTH_REQUIRED": "1" if auth else "0",
        "GEO_ADMIN_PASSWORD": AUTH_PASSWORD,
        "GEO_PUBLISH_WORKER": "0",
        "PYTHONPATH": str(SRC),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        "TEMP": os.environ.get("TEMP", "."),
        "PATH": os.environ.get("PATH", ""),
    }
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "geo.api.app:app",
         "--port", str(port), "--log-level", "error"],
        cwd=str(BACKEND), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def run_script(script: str, base: str, password: str | None = None) -> tuple[int, str]:
    env = {
        "GEO_BASE": base,
        "GEO_PASSWORD": password or "admin123",
        "PYTHONPATH": str(SRC),
        "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        "TEMP": os.environ.get("TEMP", "."),
        "PATH": os.environ.get("PATH", ""),
    }
    try:
        r = subprocess.run(
            ["node", str(SCRIPTS / script)],
            cwd=str(BACKEND), env=env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=360,
        )
    except subprocess.TimeoutExpired:
        return 1, "TIMEOUT"
    lines = (r.stdout + r.stderr).splitlines()
    fails = [l.strip() for l in lines if l.startswith("FAIL")]
    skips = [l.strip() for l in lines if l.startswith("SKIP")]
    if r.returncode == 2:
        return 2, (skips[0] if skips else "SKIP")
    if r.returncode != 0:
        detail = " ;; ".join(fails[:2]) or " ;; ".join(lines[-2:])
        return 1, detail[:200]
    return 0, ""


def seed_demo_data(port: int) -> tuple[bool, str]:
    """给临时库灌演示资料（台账/落地页/资料归档），供 NEEDS_DEMO_PROFILE 组用。

    这两个 seed 脚本本身就是 E2E 的一部分（它们按真实接口写库），
    幂等、只写演示对象，不碰真实试点对象。跑失败不阻断——下游脚本会自己 SKIP。
    """
    base = f"http://127.0.0.1:{port}"
    msgs = []
    for script in ("seed_demo_profile.mjs", "seed_demo_assets.mjs"):
        env = {
            "GEO_BASE": base,
            "PYTHONPATH": str(SRC),
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "TEMP": os.environ.get("TEMP", "."),
            "PATH": os.environ.get("PATH", ""),
        }
        try:
            r = subprocess.run(
                ["node", str(SCRIPTS / script)],
                cwd=str(BACKEND), env=env, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=240,
            )
            tail = (r.stdout or r.stderr).strip().splitlines()
            msgs.append(f"{script}: rc={r.returncode} {tail[-1][:80] if tail else ''}")
        except subprocess.TimeoutExpired:
            msgs.append(f"{script}: TIMEOUT")
    return True, " | ".join(msgs)


def run_group(scripts: list[str], port: int, auth: bool,
              tmp_root: Path) -> list[tuple[str, int, str]]:
    if not port_free(port):
        return [(s, -1, f"端口 {port} 被占用，跳过该组") for s in scripts]
    tmpdir = Path(tempfile.mkdtemp(dir=tmp_root, prefix=f"grp{port}-"))
    db = tmpdir / "geo.db"
    if REAL_DB.is_file():
        shutil.copy2(REAL_DB, db)
    proc = start_instance(port, db, auth)
    out: list[tuple[str, int, str]] = []
    try:
        if not wait_ready(port):
            return [(s, -1, "实例未就绪") for s in scripts]
        base = f"http://127.0.0.1:{port}"
        # 需要资料组的先灌演示资料（幂等；失败不阻断，下游会 SKIP）
        if any(s in NEEDS_DEMO_PROFILE for s in scripts):
            ok, msg = seed_demo_data(port)
            print(f"  [seed] {msg}")
        for s in scripts:
            code, detail = run_script(s, base, AUTH_PASSWORD if auth else None)
            out.append((s, code, detail))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(tmpdir, ignore_errors=True)
    return out


def run_isolated(scripts: list[str], tmp_root: Path) -> list[tuple[str, int, str]]:
    by_port: dict[int, list[str]] = {}
    for s in scripts:
        by_port.setdefault(ISOLATED_PORTS[s], []).append(s)
    out: list[tuple[str, int, str]] = []
    for port, group in sorted(by_port.items()):
        if not port_free(port):
            out.extend((s, -1, f"端口 {port} 被占用") for s in group)
            continue
        tmpdir = Path(tempfile.mkdtemp(dir=tmp_root, prefix=f"iso{port}-"))
        db = tmpdir / "geo.db"
        if REAL_DB.is_file():
            shutil.copy2(REAL_DB, db)
        proc = start_instance(port, db, False)
        try:
            if not wait_ready(port):
                out.extend((s, -1, "实例未就绪") for s in group)
                continue
            for s in group:
                code, detail = run_script(s, f"http://127.0.0.1:{port}")
                out.append((s, code, detail))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            shutil.rmtree(tmpdir, ignore_errors=True)
    return out


def run_self_spawn(scripts: list[str]) -> list[tuple[str, int, str]]:
    """自己起实例的脚本：不传 GEO_BASE，让它用默认端口，串行跑。"""
    out: list[tuple[str, int, str]] = []
    for s in scripts:
        env = {
            "PYTHONPATH": str(SRC),
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "TEMP": os.environ.get("TEMP", "."),
            "PATH": os.environ.get("PATH", ""),
        }
        try:
            r = subprocess.run(
                ["node", str(SCRIPTS / s)],
                cwd=str(BACKEND), env=env, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=420,
            )
        except subprocess.TimeoutExpired:
            out.append((s, 1, "TIMEOUT"))
            continue
        lines = (r.stdout + r.stderr).splitlines()
        fails = [l.strip() for l in lines if l.startswith("FAIL")]
        skips = [l.strip() for l in lines if l.startswith("SKIP")]
        if r.returncode == 2:
            out.append((s, 2, skips[0] if skips else "SKIP"))
        elif r.returncode != 0:
            detail = " ;; ".join(fails[:2]) or " ;; ".join(lines[-2:])
            out.append((s, 1, detail[:200]))
        else:
            out.append((s, 0, ""))
    return out


def main(argv: list[str] | None = None) -> int:
    _utf8_console()
    parser = argparse.ArgumentParser(description="跑完所有前端/接口检查")
    parser.add_argument("--only", choices=["noauth", "auth", "isolated"],
                        help="只跑某一组")
    parser.add_argument("--list", action="store_true", help="列出分组与脚本")
    args = parser.parse_args(argv)

    if args.list:
        print("noauth  (免鉴权实例):", ", ".join(NOAUTH_SCRIPTS))
        print("auth    (开鉴权实例):", ", ".join(AUTH_SCRIPTS))
        print("isolated(独立端口)  :", ", ".join(ISOLATED_SCRIPTS))
        return 0

    if not REAL_DB.is_file():
        print(f"[x] 找不到 {REAL_DB}；先跑一次 `python run.py` 生成演示库。")
        return 1

    tmp_root = Path(tempfile.mkdtemp(prefix="geo-checkall-"))
    results: list[tuple[str, int, str]] = []
    try:
        if args.only in (None, "noauth"):
            print("== 免鉴权实例组 ==")
            results += run_group(NOAUTH_SCRIPTS, NOAUTH_PORT, False, tmp_root)
        if args.only in (None, "auth"):
            print("== 开鉴权实例组 ==")
            results += run_group(AUTH_SCRIPTS, AUTH_PORT, True, tmp_root)
        if args.only in (None, "isolated"):
            print("== 独立端口组 ==")
            results += run_isolated(ISOLATED_SCRIPTS, tmp_root)
        if args.only in (None, "isolated"):
            print("== 自起实例组 ==")
            results += run_self_spawn(SELF_SPAWN_SCRIPTS)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    print()
    for name, code, detail in results:
        tag = {0: "PASS", 1: "FAIL", 2: "SKIP"}.get(code, "ERR ")
        print(f"{tag:5} {name:26} {detail}")
    passed = sum(1 for _, c, _ in results if c == 0)
    failed = sum(1 for _, c, _ in results if c == 1)
    skipped = sum(1 for _, c, _ in results if c == 2)
    blocked = sum(1 for _, c, _ in results if c == -1)
    print(f"\n合计 {len(results)}：通过 {passed}，失败 {failed}，跳过 {skipped}，未跑 {blocked}")
    return 0 if failed == 0 and blocked == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())