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

# 2026-12-01 登录态下实测校准:
# - 旧 URL /builder/author/works/list 已 404(返回 errno 10001503 页面找不到),
#   用它判登录会永远误报失效——改用根 URL + 后台内容判据。
# - 编辑器直连 /builder/rc/edit?type=news 实测可用(有标题框+正文+发布按钮),
#   不必再点已经藏起来的「发布作品」入口。
HOME_URL = "https://baijiahao.baidu.com/"
EDITOR_URL = "https://baijiahao.baidu.com/builder/rc/edit?type=news"
LOGIN_PATH = "builder/theme/bjh/login"
# 后台已登录的标志文字(2026-12-01 实测根 URL 渲染出这些),不依赖易变的选择器。
BACKEND_MARKERS = ("内容管理", "发布作品", "作品管理")

# 2026-12-01 登录态下实测的选择器(均验证过 count>0 且可写):
SELECTORS = {
    "login_hint": "[class*=login], [class*=qrcode], canvas",  # 未登录页特征(实测有二维码)
    # 登录判据:后台标志文字,不再用失效的 works_list(旧作品列表选择器)。
    "backend_marker": "text=内容管理",
    # 入口按钮保留但发布流程已改为直连 EDITOR_URL,这里仅作备用。
    "entry_button": ["text=发布作品"],
    # 标题框实测:不是 input,是 .client_pages_edit_components_titleInput 里的 contenteditable。
    "title_input": [".client_pages_edit_components_titleInput [contenteditable=true]",
                    ".client_pages_edit_components_titleInput"],
    # 正文实测:[class*=FeEditorApp][contenteditable=true],验证可写。
    "editor": "[class*=FeEditorApp][contenteditable=true]",
    "publish_button": ["button:has-text('发布')"],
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


def _backend_ready(page) -> bool:
    """已登录判据:离开登录页 + 页面出现后台标志文字。

    2026-12-01 修正:旧判据用 works_list 选择器 + "builder" in url,
    但作品列表 URL 已 404(返回 errno JSON),根 URL 也不含 "builder" 路径,
    导致登录成功却永远误报失效。改用实测可见的后台文字,不依赖易变 URL/选择器。
    """
    if _is_login_page(page):
        return False
    try:
        body = page.locator("body").inner_text(timeout=5000)
        return any(marker in body for marker in BACKEND_MARKERS)
    except Exception:  # noqa: BLE001
        return False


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
                # 离开登录页 + 后台标志文字出现(2026-12-01 修正,旧 works_list 判据已失效)。
                if _backend_ready(page):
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
            ok = _backend_ready(page)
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
            # 2026-12-01:直连编辑器 URL(实测可用),旧作品列表 URL 已 404。
            # 先确认登录态,再进编辑器——避免把 404 页面误当成"已登录"。
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)
            if not _backend_ready(page):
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

            # 2026-12-01:直连编辑器 URL(实测可用)。旧「发布作品」入口是隐藏节点,
            # locator.click 超时;直连更稳,省掉一次 SPA 跳转。
            editor = page
            editor.goto(EDITOR_URL, wait_until="domcontentloaded", timeout=60000)
            editor.wait_for_timeout(6000)
            if _is_login_page(editor):
                return {"status": "not_logged_in", "reason": "进编辑器时被弹回登录页,会话失效"}

            # 2026-12-01 实测坑:百家号编辑器会自动恢复上次的草稿。不清空就填,
            # 新内容会和旧草稿混在一起(甚至只留下旧内容),发布的不是本次文章。
            # 填之前显式清空标题与正文两个 contenteditable。
            def _clear_contenteditable(sel: str) -> None:
                try:
                    el = editor.locator(sel).first
                    if el.count() > 0:
                        el.click(timeout=4000)
                        editor.keyboard.press("Control+A")
                        editor.keyboard.press("Delete")
                        editor.wait_for_timeout(300)
                except Exception:  # noqa: BLE001  清空失败交给后面填写判据兜底
                    pass

            _clear_contenteditable(SELECTORS["title_input"][0])
            _clear_contenteditable(SELECTORS["editor"])

            # 拟人节奏:关键动作之间随机等待(video 项目实测 800~2500ms),
            # 避免机器速度的连击——固定间隔本身也是自动化特征。
            human_pause(editor)
            if not _fill_first(editor, SELECTORS["title_input"], title):
                return {"status": "rejected", "reason": "标题输入框未找到(选择器待校准,--show 核对)"}

            human_pause(editor)
            if not paste_html(editor, SELECTORS["editor"], draft.get("content_html", "")):
                return {"status": "rejected", "reason": "正文写入失败:编辑器选择器待校准,请 --show 核对"}

            # 填后校验:标题/正文必须真的出现在编辑器里,否则拒绝发布(不发布空稿)。
            typed_title = editor.locator(SELECTORS["title_input"][0]).first.inner_text(timeout=5000)
            if title[:8] not in typed_title:
                return {"status": "rejected", "reason": f"标题写入校验失败:期望含「{title[:8]}」,实际「{typed_title[:20]}」"}
            body_text = editor.locator(SELECTORS["editor"]).first.inner_text(timeout=5000)
            if len(body_text.strip()) < 10:
                return {"status": "rejected", "reason": f"正文写入校验失败:编辑器只有 {len(body_text.strip())} 字(草稿恢复/写入未生效)"}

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
            # 2026-12-01 实测坑:编辑器页面上本来就有「发布成功」等静态文案,
            # 用 get_by_text/[class*=success] 判定会误报 published(实际作品列表 0 篇)。
            # 收紧为:必须离开编辑器页(/edit 不在 URL)才算真发出去;否则一律 unknown。
            left_editor = "/edit" not in final_url
            succeeded = left_editor and (
                editor.locator(SELECTORS["success_hint"]).count() > 0
                or editor.get_by_text("发布成功", exact=True).count() > 0
                or "success" in final_url.lower()
                or "content" in final_url  # 跳到作品管理页
            )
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
