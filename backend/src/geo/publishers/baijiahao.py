# -*- coding: utf-8 -*-
"""百家号浏览器发布器(Playwright 驱动系统 Chrome,持久化登录态)。

背景(2026-11-30 实测):百家号旧开放平台 API 已下线——
- 脚本里写的官方接口 builder/ui/article/api/article 返回 404;
- 文档页 builder/author/openapi 返回「账号已退出,请重新登录」,不是公开文档;
- 百家号自家 AI 助手明确说:没有面向普通创作者的公开 API 申请入口,
  站内规则库也没有接入文档,官方口径只能走人工客服。
故从 API 渠道降级为浏览器自动化,与搜狐/知乎同一套模式:真实页面交互、
登录态持久化在 backend/.browser-profiles/baijiahao/(已 gitignore)。

实测依据(2026-11-30,未登录态下用 Playwright 验证):
- 根路径 baijiahao.baidu.com 未登录跳 builder/theme/bjh/login,有二维码+登录元素;
- /builder/author/works/list 未登录时 URL 停住但页面空白(title 空、无内容)——
  **URL 不变不等于登录有效**,check_login 必须看页面是否真渲染出后台内容。

待实测校准(本机无百家号登录态,无法真跑发布全流程,不伪造已验证):
- SELECTORS 里的编辑器/发布按钮选择器;运行时匹配不到会返回明确 rejected,
  用 --show 打开有头浏览器核对即可,不会静默失败。

用法:
    python scripts/baijiahao_publish.py login              # 首次扫码登录
    python scripts/baijiahao_publish.py check              # 检查登录态
    python scripts/baijiahao_publish.py publish draft.json # 发布(--show 有头核对)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

from geo.console import use_utf8_console
from geo.publishers._base import (
    credentials,
    find_chrome,
    has_risk_marker,
    human_pause,
    launch,
    paste_html,
    switch_to_password_login,
    try_password_login,
)

use_utf8_console()

HOME_URL = "https://baijiahao.baidu.com/builder/author/works/list"
LOGIN_PATH = "builder/theme/bjh/login"

# 待实测校准:未登录态拿不到编辑器,以下按百家号创作后台常见结构给候选,
# 匹配不到会明确报错引导 --show 核对,不会静默吞掉。
SELECTORS = {
    "login_hint": "[class*=login], [class*=qrcode], canvas",  # 未登录页特征(实测有二维码)
    "works_list": "[class*=article-list], [class*=works], table tbody tr",  # 作品列表行(待校准)
    # 候选选择器逐个尝试(Playwright 的 click 不接受逗号分隔的多 locator)。
    "entry_button": ["text=发布内容", "a:has-text('写文章')", "button:has-text('发布')"],
    "title_input": ["input[placeholder*='标题']", "textarea[placeholder*='标题']"],
    "editor": "[contenteditable=true], .ql-editor",  # paste_html 内部用 CSS 选择器,逗号合法
    "publish_button": ["button:has-text('发布')", "text=发布文章"],
    "success_hint": "[class*=success]",  # 纯 CSS;text 判定在下方单独做
}


def _click_first(page, selectors: list[str], timeout: int = 10000) -> bool:
    """逐个尝试候选选择器,第一个能点的就点。都失败返回 False。"""
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                loc.first.click(timeout=timeout)
                return True
        except Exception:  # noqa: BLE001  # 换下一个候选
            continue
    return False


def _fill_first(page, selectors: list[str], value: str, timeout: int = 15000) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                loc.first.fill(value, timeout=timeout)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _launch(pw, headless: bool):
    return launch(pw, "baijiahao", headless=headless)


def _is_login_page(page) -> bool:
    return LOGIN_PATH in page.url or page.locator(SELECTORS["login_hint"]).count() > 0


def login_flow() -> bool:
    """打开百家号登录页,等扫码完成,会话持久化在 profile。"""
    with sync_playwright() as pw:
        ctx = _launch(pw, headless=False)
        page = ctx.new_page()
        try:
            page.goto("https://baijiahao.baidu.com/", wait_until="domcontentloaded", timeout=60000)
            print("请在打开的浏览器窗口完成登录(扫码或账密),最长等 5 分钟。")
            creds = credentials("baijiahao")
            if creds.get("username") and creds.get("password"):
                try:
                    switch_to_password_login(page)
                    result = try_password_login(page, creds["username"], creds["password"])
                    print(f"已尝试自动登录(表单结果: {result});扫码/验证码请在窗口完成。")
                except Exception:  # noqa: BLE001
                    print("自动登录未走通,请在窗口里人工登录。")
            else:
                print('提示:可在 data/channels.local.json 写 {"baijiahao": {"username":..., "password":...}} 自动填表。')
            deadline = time.time() + 300
            while time.time() < deadline:
                page.wait_for_timeout(5000)
                # 必须同时:离开登录页 + 后台 URL + 页面真有内容(空壳不算)。
                if (LOGIN_PATH not in page.url and "builder" in page.url
                        and page.locator(SELECTORS["works_list"]).count() > 0):
                    print(f"检测到登录(后台内容已渲染): {page.url}")
                    page.wait_for_timeout(3000)
                    break
            else:
                print("等待超时(5 分钟),按当前会话状态收尾。")
        except Exception as e:  # noqa: BLE001  # 用户关窗 → 不崩,后面 check 兜底
            print(f">> 浏览器窗口已关闭({str(e)[:60]});若登录完成,会话已存。")
        finally:
            ctx.close()
    return check_login()


def check_login() -> bool:
    """真后台内容渲染才算有效——URL 停住但空白是未登录(2026-11-30 实测)。"""
    with sync_playwright() as pw:
        ctx = _launch(pw, headless=True)
        page = ctx.new_page()
        try:
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(6000)
            url = page.url
            ok = (LOGIN_PATH not in url and "builder" in url
                  and page.locator(SELECTORS["works_list"]).count() > 0
                  and page.locator(SELECTORS["login_hint"]).count() == 0)
            print(f"URL: {url}")
            print(f"登录态: {'有效 ✓(后台内容已渲染)' if ok else '已失效(空白壳或登录页),请重新运行 login'}")
            return ok
        finally:
            ctx.close()


def publish_draft(draft_path: str, headless: bool = True) -> dict[str, Any]:
    """发布一篇图文。draft.json: {"title": "8-40字", "content_html": "<p>...</p>"}

    返回 status: published / rejected / not_logged_in / unknown。
    成功判据拿不准一律 unknown,不伪造成功(沿用全项目诚实边界)。
    """
    draft = json.loads(Path(draft_path).read_text(encoding="utf-8"))
    title = draft.get("title", "")
    if not 8 <= len(title) <= 40:
        return {"status": "rejected", "reason": f"标题长度 {len(title)} 不在 8-40 字区间"}

    with sync_playwright() as pw:
        ctx = _launch(pw, headless=headless)
        page = ctx.new_page()
        try:
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(6000)
            if _is_login_page(page) or page.locator(SELECTORS["works_list"]).count() == 0:
                return {"status": "not_logged_in", "reason": "登录态失效,先运行 login"}

            # 风控闸门(2026-11-30 迁移自 video 项目):只检测文案、只暂停,
            # 绝不点击验证码或与滑块交互——命中就交还用户在可见窗口处理。
            body_text = page.locator("body").inner_text(timeout=8000)
            marker = has_risk_marker(body_text)
            if marker:
                return {
                    "status": "blocked",
                    "reason": f"平台提示「{marker}」:已停止发布,请在浏览器里人工处理后再试(本工具不破解验证码)",
                }

            # 从作品页点「发布内容」进编辑器(SPA 路由,直连编辑器 URL 易被弹回)。
            if not _click_first(page, SELECTORS["entry_button"]):
                return {"status": "rejected", "reason": "发布入口未找到(选择器待校准,--show 核对 SELECTORS)"}
            page.wait_for_timeout(5000)
            editor = ctx.pages[-1] if len(ctx.pages) > 1 else page
            editor.wait_for_timeout(2000)

            # 拟人节奏:关键动作之间随机等待(video 项目实测 800~2500ms),
            # 避免机器速度的连击——固定间隔本身也是自动化特征。
            human_pause(editor)
            if not _fill_first(editor, SELECTORS["title_input"], title):
                return {"status": "rejected", "reason": "标题输入框未找到(选择器待校准,--show 核对)"}

            human_pause(editor)
            if not paste_html(editor, SELECTORS["editor"], draft.get("content_html", "")):
                return {"status": "rejected", "reason": "正文写入失败:编辑器选择器待校准,请 --show 核对"}

            # 点最终发布前再查一次风控:填表耗时期间可能弹出验证。
            human_pause(editor)
            marker = has_risk_marker(editor.locator("body").inner_text(timeout=8000))
            if marker:
                return {
                    "status": "blocked",
                    "reason": f"填表期间平台提示「{marker}」:未点击最终发布,请人工处理",
                }

            if not _click_first(editor, SELECTORS["publish_button"]):
                return {"status": "rejected", "reason": "发布按钮未找到(选择器待校准,--show 核对)"}
            editor.wait_for_timeout(int(draft.get("wait_seconds", 30)) * 1000)

            final_url = editor.url
            succeeded = (editor.locator(SELECTORS["success_hint"]).count() > 0
                         or editor.get_by_text("发布成功").count() > 0
                         or "success" in final_url.lower())
            return {
                "status": "published" if succeeded else "unknown",
                "final_url": final_url,
                "note": "unknown 时请人工到后台确认;宁可不报成功,不伪造成功",
            }
        finally:
            ctx.close()


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "login":
        return 0 if login_flow() else 1
    if cmd == "check":
        return 0 if check_login() else 1
    if cmd == "publish":
        if len(sys.argv) < 3:
            print("用法: python scripts/baijiahao_publish.py publish draft.json [--show]")
            return 1
        result = publish_draft(sys.argv[2], headless="--show" not in sys.argv)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "published" else 1
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
