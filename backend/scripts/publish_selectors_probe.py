# -*- coding: utf-8 -*-
"""只读探测各渠道发布页的选择器匹配情况——不填内容、不点发布、无副作用。

用途：登录态有效 ≠ 能自动发。选择器是「实测」还是「公开资料」推的，
决定了发布时会不会匹配不到而 rejected。这个脚本在真实 profile 下打开
发布页，逐个数选择器命中几个元素，提前把「会出岔子」的渠道揪出来。

用法：python backend/scripts/publish_selectors_probe.py [渠道...]
默认探测登录态有效的 sohu/douyin/xiaohongshu。只读，不写库、不发布。
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from playwright.sync_api import sync_playwright  # noqa: E402

from geo.publishers import _base  # noqa: E402

# 渠道 → (发布页 URL, 要探测的选择器)
TARGETS = {
    "sohu": (
        "https://mp.sohu.com/mpfe/v4/contentManagement/first/page",
        {"发布入口": "button.publish-btn", "标题框": "input[placeholder*='请输入标题']", "编辑器": ".ql-editor"},
    ),
    "douyin": (
        "https://creator.douyin.com/creator-micro/content/publish",
        {"图片上传": "input[type='file']", "标题框": "input[placeholder*='标题'], .editor-comp-title-input",
         "编辑器": "div[contenteditable='true'], textarea[placeholder*='正文']", "发布按钮": "button:has-text('发布')"},
    ),
    "xiaohongshu": (
        "https://creator.xiaohongshu.com/publish/publish",
        {"图片上传": "input[type='file']", "标题框": "input[placeholder*='标题'], #title-input",
         "编辑器": "div[contenteditable='true'], textarea[placeholder*='正文']", "发布按钮": "button:has-text('发布')"},
    ),
}


def probe(name: str, url: str, selectors: dict[str, str]) -> None:
    print(f"\n=== {name} ===")
    with sync_playwright() as pw:
        ctx = _base.launch(pw, name, headless=True)
        page = ctx.new_page()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(6000)
            print(f"HTTP: {resp.status if resp else '?'}")
            print(f"落地 URL: {page.url[:110]}")
            risk = _base.has_risk_marker(page.content()[:20000])
            if risk:
                print(f"[!] 命中风控文案: {risk}")
            for label, selector in selectors.items():
                try:
                    n = page.locator(selector).count()
                    flag = "OK" if n > 0 else "MISS"
                    print(f"  [{flag}] {label}: {selector[:60]} → {n} 个")
                except Exception as e:  # noqa: BLE001
                    print(f"  [ERR] {label}: {selector[:60]} → {str(e)[:60]}")
        except Exception as e:  # noqa: BLE001
            print(f"[x] 打开失败: {str(e)[:120]}")
        finally:
            ctx.close()


def main() -> int:
    names = sys.argv[1:] or list(TARGETS)
    for name in names:
        if name not in TARGETS:
            print(f"[跳过] 未配置探测目标: {name}")
            continue
        probe(name, *TARGETS[name])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
