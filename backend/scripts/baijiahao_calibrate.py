# -*- coding: utf-8 -*-
"""百家号登录 + 实名 + 选择器实测校准（一次搞定）。

流程：
1. 弹可见窗口 → 用户扫码登录
2. 登录后可在同一窗口完成实名（如需）→ 用户关窗表示操作完毕
3. 脚本自动用保存的会话（headless）探测后台/编辑页选择器 + 实名状态 → 报告

为什么不用 login_flow 的判据：它依赖 works_list 选择器（待校准的候选），
"登录成功但选择器不准"会被误判成"没登录"。这里用宽松判据：离开登录页
+ builder 路径 + 页面有实质文字，不依赖任何待校准选择器。

只读探测：不写正文、不点发布、不写库。会话持久化在 profile 供后续复用。

用法：python backend/scripts/baijiahao_calibrate.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from playwright.sync_api import sync_playwright  # noqa: E402

from geo.publishers import _base  # noqa: E402
from geo.publishers import baijiahao as bjh  # noqa: E402

LOGIN_PAGE = "builder/theme/bjh/login"
HOME = "https://baijiahao.baidu.com/builder/author/works/list"
ENTRY_CANDIDATES = ["text=发布内容", "a:has-text('写文章')", "button:has-text('发布')"]
LOGIN_WAIT_S = 900   # 扫码最多等 15 分钟
DONE_WAIT_S = 900    # 登录后等用户实名/关窗，最多 15 分钟


def logged_in(page) -> bool:
    """宽松判据：离开登录页 + builder 路径 + 页面有实质文字。"""
    if LOGIN_PAGE in page.url or "builder" not in page.url:
        return False
    try:
        return len(page.locator("body").inner_text(timeout=3000).strip()) > 50
    except Exception:  # noqa: BLE001
        return False


def probe(page, selector: str) -> int:
    try:
        return page.locator(selector).count()
    except Exception:  # noqa: BLE001
        return -1


def report(page, stage: str) -> None:
    print(f"\n--- {stage} ---")
    print(f"URL: {page.url[:120]}")
    groups = {
        "作品列表": bjh.SELECTORS["works_list"],
        "发布入口": ENTRY_CANDIDATES,
        "标题框": bjh.SELECTORS["title_input"],
        "编辑器": bjh.SELECTORS["editor"],
        "发布按钮": bjh.SELECTORS["publish_button"],
        "成功提示": bjh.SELECTORS["success_hint"],
    }
    for label, sel in groups.items():
        sels = sel if isinstance(sel, list) else [sel]
        print(f"  {label}: " + " | ".join(f"{s[:36]}={probe(page, s)}" for s in sels))


def detect_real_name(page) -> None:
    """只读探测实名状态：点发布入口，看能否进文章编辑器。不写内容不发布。"""
    print("\n--- 实名状态探测（只读，不写内容不点发布）---")
    try:
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
    except Exception as e:  # noqa: BLE001
        print(f"[x] 打不开作品列表：{str(e)[:80]}")
        return
    for candidate in ENTRY_CANDIDATES:
        try:
            loc = page.locator(candidate)
            if loc.count() == 0:
                continue
            loc.first.click(timeout=7000)
            page.wait_for_timeout(5000)
            urls = [pg.url for pg in page.context.pages]
            editor_url = next((u for u in urls if "editor" in u or "publish" in u or "article" in u), "")
            print(f"  入口「{candidate}」点击后页面：{editor_url[:110] or urls[-1][:110]}")
            report(page, "编辑页")
            if editor_url:
                print("  [OK] 进了编辑页 → 有文章发布权限")
            else:
                print("  [?] 未进编辑页 → 可能未实名或入口选择器不匹配，请人工核对窗口")
            return
        except Exception as e:  # noqa: BLE001
            print(f"  [x] 入口「{candidate}」失败：{str(e)[:50]}")
    print("  [!] 所有发布入口都没命中 → 选择器需校准，或账号无发布入口")


def main() -> int:
    with sync_playwright() as pw:
        ctx = _base.launch(pw, "baijiahao", headless=False)
        page = ctx.new_page()
        try:
            page.goto("https://baijiahao.baidu.com/", wait_until="domcontentloaded", timeout=60000)
            print("=" * 64)
            print("请在弹出的浏览器窗口扫码登录百家号。")
            print("登录成功后，如需实名请在同一窗口完成；完成后关闭窗口。")
            print(f"扫码等待 {LOGIN_WAIT_S // 60} 分钟，登录后再等 {DONE_WAIT_S // 60} 分钟实名/关窗。")
            print("=" * 64)

            deadline = time.time() + LOGIN_WAIT_S
            ok = False
            while time.time() < deadline:
                page.wait_for_timeout(4000)
                if logged_in(page):
                    print(f"\n[OK] 检测到登录成功：{page.url[:100]}")
                    ok = True
                    break
            if not ok:
                print("[!] 扫码超时。若已登录，请重新运行本脚本。")
                return 1

            print("\n>>> 现在可以在窗口里完成实名（如需）。完成后请关闭浏览器窗口。")
            print(">>> 我会自动检测关窗并继续探测（不关窗则等 15 分钟后自动继续）。")
            wait_deadline = time.time() + DONE_WAIT_S
            while time.time() < wait_deadline:
                if page.is_closed():
                    print("[OK] 检测到窗口已关闭，继续探测。")
                    break
                page.wait_for_timeout(5000)
            else:
                print("[!] 等待超时，用当前会话继续探测。")
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass

            # 用保存的会话重新 headless 打开，探测选择器与实名状态
            ctx2 = _base.launch(pw, "baijiahao", headless=True)
            page2 = ctx2.new_page()
            try:
                page2.goto(HOME, wait_until="domcontentloaded", timeout=60000)
                page2.wait_for_timeout(5000)
                print(f"\n重开后台 URL: {page2.url[:110]}")
                print(f"登录态: {'有效' if logged_in(page2) else '失效（需重新登录）'}")
                report(page2, "作品列表页")
                detect_real_name(page2)
            finally:
                ctx2.close()
            print("\n提示：把命中数>0 的候选固化为 SELECTORS；实名未过则先去后台实名。")
            return 0
        except Exception as e:  # noqa: BLE001
            print(f"[x] 异常：{type(e).__name__}: {str(e)[:150]}")
            return 1
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    raise SystemExit(main())
