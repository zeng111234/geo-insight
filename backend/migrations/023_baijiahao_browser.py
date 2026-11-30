"""百家号从失效 API 渠道降级为浏览器自动化(2026-11-30)。

旧路径 baijiahao_check.py 调用的开放平台接口 builder/ui/article/api/article
实测已 404；文档页要求登录、不是公开申请入口；百家号自家 AI 助手明确说
「没有面向普通创作者的公开 API 申请入口」。故改为浏览器登录态发布，
与其它 6 个渠道一致：首次扫码，status 初始 disconnected。

008 迁移曾把百家号设成 needs_config(待配密钥)——那条现在过时了。
本迁移把 needs_config 的百家号复位为 disconnected，并清掉可能残留的
密钥提示附注。幂等：已是 disconnected/connected 的行不动。
"""

from __future__ import annotations

import sqlite3


def apply(conn: sqlite3.Connection) -> None:
    conn.execute(
        """UPDATE channel_account
           SET status = 'disconnected', login_mode = NULL, last_check_note = NULL
           WHERE platform_key = 'baijiahao' AND status = 'needs_config'"""
    )
    conn.commit()
