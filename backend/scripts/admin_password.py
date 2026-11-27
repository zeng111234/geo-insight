"""管理员密码 CLI：给已有库显式换密码。

背景：auth_service.ensure_admin_password 对已有密码**不覆盖**（改环境变量不该
悄悄换掉登录密码，否则「为什么登不上」很难查）。所以只改 settings 里的默认值
不会改变正在运行的库——演示时想换成简单密码，必须有这条显式改密的入口。

    python scripts/admin_password.py --show
    python scripts/admin_password.py --set admin123
    python scripts/admin_password.py --set "强密码" --email demo@example.com

安全边界：不打印密码明文和 hash；只改 app_user.password_hash，不改邮箱/角色/状态；
--set 走与登录同一套 scrypt hash，旧密码立即失效（现有会话不踢，到期自然失效）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))

from geo import db  # noqa: E402
from geo.services import auth_service  # noqa: E402
from geo.settings import settings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="管理员密码（显式改密，不自动覆盖）")
    action = p.add_mutually_exclusive_group(required=True)
    action.add_argument("--show", action="store_true", help="查看当前管理员账号与密码状态")
    action.add_argument("--set", metavar="新密码", help="设置新密码（旧密码立即失效）")
    p.add_argument("--email", default=None, help="管理员邮箱（默认取 settings.admin_email）")
    args = p.parse_args(argv)

    email = args.email or settings.admin_email
    conn = db.connect()
    try:
        user = auth_service.find_user(conn, email)
        if not user:
            print(f"[x] 没有活跃管理员账号 {email}；先启动一次服务或 seed 建号", file=sys.stderr)
            return 1
        if args.show:
            has = bool(user.get("password_hash"))
            print(f"账号：{user['email']}（{user.get('role')}）")
            print(f"密码：{'已设置' if has else '未设置'}" + ("（可用 --set 修改）" if has else ""))
            return 0

        new_hash = auth_service.hash_password(args.set)
        conn.execute(
            "UPDATE app_user SET password_hash = ? WHERE id = ?",
            (new_hash, user["id"]),
        )
        conn.commit()
        # 回读验一遍：写进去的 hash 必须能通过 verify，防止写错列/写坏格式。
        row = conn.execute("SELECT password_hash FROM app_user WHERE id = ?", (user["id"],)).fetchone()
        if not auth_service.verify_password(args.set, row["password_hash"]):
            print("[x] 改密后校验失败，请重新执行", file=sys.stderr)
            return 1
        print(f"[ok] {user['email']} 的密码已更新（新密码不回显）；旧密码立即失效。")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
