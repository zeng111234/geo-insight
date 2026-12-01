"""本地一键启动：种子数据 + 接口 + 看板，一个进程，不依赖 Docker。

用法：
    python run.py                # 默认 http://127.0.0.1:8123
    python run.py --port 8124    # 换端口
    python run.py --reset        # 重建演示数据
    python run.py --no-browser   # 不自动开浏览器

数据库是当前目录下的 geo.db（SQLite 单文件），删掉即可重置。
"""

from __future__ import annotations

import argparse
import os
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from contextlib import closing
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
SRC_DIR = BACKEND_DIR / "src"
sys.path.insert(0, str(SRC_DIR))
# 便携依赖目录：依赖包（starlette/uvicorn/multipart 等，全是纯 Python）已随仓库
# 一起 vendor 在这里。放在 sys.path 最前面，作用有两条：
#   1. 目标机器没装 pip / 装不上三方库时，直接用仓库自带的，无需联网；
#   2. 系统里已装了更高版本也不抢——本地这份先命中，版本行为可预期。
# 不覆盖标准库（vendor 里只有三方包），所以不会影响 sqlite3/json 等内置模块。
VENDOR_DIR = BACKEND_DIR / "vendor"
if VENDOR_DIR.is_dir():
    sys.path.insert(0, str(VENDOR_DIR))
# 让 geo.db 始终落在 backend/ 下，不受调用时工作目录影响
os.chdir(BACKEND_DIR)


def port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def counts() -> tuple[int, int] | None:
    """返回 (监控对象数, 答案数)；结构还没建出来时返回 None。

    只认 settings.database_path 一个来源：以前这里用硬编码的 "geo.db" 判断文件是否存在，
    而实际读的是 GEO_DB_PATH 指向的库，两者不一致时启动会抛 "no such table"。
    """
    from geo import db

    conn = db.connect()
    try:
        trackers = int(conn.execute("SELECT COUNT(*) FROM tracker").fetchone()[0])
        answers = int(conn.execute("SELECT COUNT(*) FROM answer").fetchone()[0])
        return trackers, answers
    except sqlite3.OperationalError:
        return None
    finally:
        conn.close()


def _summary() -> str:
    current = counts() or (0, 0)
    return f"{current[0]} 个监控对象，{current[1]} 条答案"


def ensure_data(reset: bool) -> str:
    from geo.seed import seed

    # seed() 自身会清空演示表再写入，所以 --reset 不需要删文件；
    # 删文件在 Windows 上会因另一个进程持有 geo.db 而失败。
    if reset:
        # 演示库不写假的发布记录（demo-article 假回链 + 模拟失败日志）——
        # 用户反馈这些假数据让任务发布页「起不到作用」；测试夹具仍由 seed() 默认保留。
        seed(include_demo_publications=False)
        return f"已重建演示数据：{_summary()}"

    current = counts()
    # 判据是"有没有配置过监控对象"，不是"有没有答案"：
    # 答案可能因为还没导入而暂时为空，那不该把整库重灌一遍。
    if current and current[0] > 0:
        hint = _upgrade_hint()
        return f"沿用已有数据：{_summary()}；要重建请加 --reset" + (f"\n      {hint}" if hint else "")
    seed(include_demo_publications=False)
    return f"首次启动，已写入演示数据：{_summary()}"


def _upgrade_hint() -> str:
    """老库升级上来时，新功能对应的表可能是空的——明确说出来，别让人对着空页面猜。

    典型场景：迁移 022 建了 task 表，但旧库里没有任务行，/tasks 看板三列全空。
    页面本身是对的（没数据就是没数据），但用户会以为功能坏了。
    这里只提示、不自动灌数据：往别人的库里写演示任务是破坏性操作。
    """
    from geo import db

    try:
        with closing(db.connect()) as conn:
            trackers = int(conn.execute("SELECT COUNT(*) FROM tracker").fetchone()[0])
            tasks = int(conn.execute("SELECT COUNT(*) FROM task").fetchone()[0])
    except sqlite3.OperationalError:
        # task 表还没有（迁移未跑）——启动流程会自己迁移，这里不必重复提示
        return ""
    if trackers > 0 and tasks == 0:
        return (
            "提示：/tasks 看板当前是空的（库里 0 个任务，但有 "
            f"{trackers} 个监控对象）。这是老库升级的正常状态，不是页面坏了；"
            "要补演示任务请运行 `python run.py --reset`（会重建演示数据，"
            "手写的真实数据请先备份）。"
        )
    return ""


def open_when_ready(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "/health", timeout=1):
                webbrowser.open(url)
                return
        except (urllib.error.URLError, OSError):
            time.sleep(0.25)


def service_healthy(url: str) -> bool:
    """判断端口上跑的是不是我们自己的服务（而不是别的程序）。"""
    try:
        with urllib.request.urlopen(url + "/health", timeout=1.5) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Run GEO Insight locally without Docker.")
    # 部署沙箱注入 PORT 环境变量并要求绑定 0.0.0.0；本地开发默认 127.0.0.1:8123。
    _sandbox_port = os.getenv("PORT")
    _default_host = "0.0.0.0" if _sandbox_port else "127.0.0.1"
    parser.add_argument("--host", default=os.getenv("GEO_HOST") or os.getenv("HOST", _default_host))
    parser.add_argument("--port", type=int, default=int(_sandbox_port or os.getenv("GEO_PORT", "8123")))
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--reset", action="store_true", help="重建演示数据")
    parser.add_argument(
        "--reload",
        action="store_true",
        help="开发热重载：改代码自动重启（团队实例别用，稳定版要的是确定性）",
    )
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"

    if port_in_use(args.host, args.port):
        # 已经在跑就直接开页面，不报错——双击两次不该看到红字。
        if service_healthy(url):
            print(f"服务已经在运行：{url}", flush=True)
            print("已为你打开页面，这个窗口稍后自动关闭。", flush=True)
            print("提示：如果你要自己掌控进程（例如面试演示），先关掉之前那个黑窗口，再双击 start.bat。", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
                time.sleep(2.5)  # 留时间读完上面两行
            return 0
        print(f"[x] 端口 {args.port} 被其他程序占用（不是本服务）。", flush=True)
        print(f"    换一个端口运行：python run.py --port 8124", flush=True)
        return 1

    print(f"[1/2] {ensure_data(args.reset)}", flush=True)
    print(f"[2/2] 看板与接口已就绪： {url}", flush=True)
    print("      按 Ctrl+C 停止；页面无需另起静态服务器。", flush=True)

    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()

    import uvicorn

    uvicorn.run(
        "geo.api.app:app",
        host=args.host,
        port=args.port,
        log_level="warning",
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
