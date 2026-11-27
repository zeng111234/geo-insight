"""单用户鉴权：密码哈希 + 本地持久化 session。

刻意不做的三件事：

- **不引 PyJWT。** 无状态 token 的价值是横向扩展，而这里是单进程、单用户、双击启动。
- **不做 RBAC。** `app_user.role` 已经在表里，但首版只有一个角色用得上；先把"谁能进来"解决。
- **不把 session 存数据库表。** 维护 session 表要处理过期清理与并发，对本地工具不划算；
  改为落一个本地 JSON 文件（跟随数据库目录），重启后旧 cookie 仍有效——
  用户反馈「每次更新完都要重新输密码」太麻烦。仅本机演示场景，不对外服务。

密码用标准库 `hashlib.scrypt`，不引 bcrypt/argon2：scrypt 是内存硬的，对本场景足够，
且不增加任何依赖。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import time
import uuid
from pathlib import Path

from geo.settings import settings

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
KEY_LEN = 32

# token -> {user_id, email, role, tenant_id, csrf_token, expires_at}
_SESSIONS: dict[str, dict] = {}
_LOCK = threading.Lock()

def session_file() -> Path:
    """会话文件：跟数据库同目录，换端口/换库都不会串会话。

    每次调用都读 settings，避免模块在 GEO_DB_PATH 被测试改掉之前就固定路径——
    那会让测试写到真实 geo.db 旁边，污染用户正在用的登录态。
    """
    return Path(settings.database_path).resolve().parent / "session.json"


def _save_sessions() -> None:
    """原子写盘。失败只警告不中断登录——文件坏了大不了退回进程内会话。"""
    target = session_file()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".session-", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(_SESSIONS, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as e:
        print(f"[warn] 会话持久化失败（本次登录仍有效）：{e}", flush=True)


def _load_sessions() -> None:
    """启动时加载；坏文件/过期项都按空处理，不让登录页崩掉。"""
    target = session_file()
    if not target.is_file():
        return
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        now = time.time()
        for token, item in data.items():
            if (isinstance(token, str) and isinstance(item, dict)
                    and isinstance(item.get("expires_at"), (int, float))
                    and item["expires_at"] > now):
                _SESSIONS[token] = item
    except (OSError, ValueError, TypeError) as e:
        print(f"[warn] 会话文件损坏，已忽略：{e}", flush=True)


_load_sessions()

# 登录限流状态：标识 -> 最近失败时间戳列表（过期条目惰性清理）
_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_LOCK = threading.Lock()


# ---------------------------------------------------------------- 密码


def hash_password(password: str) -> str:
    """返回 `scrypt$n$r$p$salt$hash`。参数写进字符串，将来调强度不用迁移。"""
    if not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=KEY_LEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    """校验。格式不对、算法不认识、为空，一律返回 False，不抛异常。"""
    if not password or not stored:
        return False
    try:
        algorithm, n, r, p, salt_hex, expected = stored.split("$")
        if algorithm != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(bytes.fromhex(expected)),
        )
    except (ValueError, TypeError):
        return False
    # 定长比较，避免按字节提前返回泄露信息
    return hmac.compare_digest(digest.hex(), expected)


def change_password(
    conn: sqlite3.Connection, user_id: str, current: str, new: str
) -> None:
    """改当前用户的密码：先验旧密码，再写新哈希。失败抛 ValueError。

    刻意不在这里销毁会话——本机单用户工具，改完继续用当前窗口；
    想踢掉其它设备可以退出登录。新密码强度只做最低限制（8 位），
    与本地演示场景相称，别把用户挡在门外。
    """
    current = (current or "").strip()
    new = (new or "").strip()
    if not current:
        raise ValueError("请输入当前密码")
    if len(new) < 8:
        raise ValueError("新密码至少 8 位")
    row = conn.execute(
        "SELECT id, password_hash FROM app_user WHERE id = ? AND status = 'active'",
        (user_id,),
    ).fetchone()
    if not row:
        raise ValueError("用户不存在或已停用")
    if not verify_password(current, row["password_hash"]):
        raise ValueError("当前密码不正确")
    if verify_password(new, row["password_hash"]):
        raise ValueError("新密码不能与当前密码相同")
    conn.execute(
        "UPDATE app_user SET password_hash = ? WHERE id = ?",
        (hash_password(new), user_id),
    )
    conn.commit()


# ---------------------------------------------------------------- 用户


def find_user(conn: sqlite3.Connection, email: str) -> dict | None:
    if not email:
        return None
    row = conn.execute(
        "SELECT * FROM app_user WHERE lower(email) = lower(?) AND status = 'active'",
        (email.strip(),),
    ).fetchone()
    return dict(row) if row else None


def authenticate(conn: sqlite3.Connection, email: str, password: str) -> dict | None:
    user = find_user(conn, email)
    if not user or not verify_password(password, user.get("password_hash")):
        return None
    return user


def ensure_admin_password(
    conn: sqlite3.Connection, *, email: str | None = None, password: str | None = None
) -> str:
    """保证有一个能登录的管理员账号。

    返回 ``created`` / ``password_set`` / ``unchanged``，供启动日志说明做了什么。

    已有密码时**不覆盖**：改环境变量不该悄悄换掉现有密码，否则"为什么登不上"会很难查。
    要换密码就用 ``--reset`` 重建演示数据（seed 会按新密码重新生成账号）。
    """
    target_email = email or settings.admin_email
    target_password = password or settings.admin_password

    user = find_user(conn, target_email)
    if user is None:
        tenant_id = settings.default_tenant_id
        # 空库自愈:app_user.tenant_id 外键指向 tenant,「迁移过但没 seed」的库
        # (pytest 的临时库就是这种状态)里租户行不存在,直接插用户会 FK 崩,
        # 连 create_app 都起不来。租户已存在时这里什么都不做。
        if conn.execute("SELECT 1 FROM tenant WHERE id = ?", (tenant_id,)).fetchone() is None:
            conn.execute(
                """INSERT INTO tenant(id, name, slug, plan, status, created_at)
                   VALUES (?, '默认租户', 'default', 'internal', 'active', ?)""",
                (tenant_id, time.strftime("%Y-%m-%dT%H:%M:%S%z")),
            )
        conn.execute(
            """INSERT INTO app_user(id, tenant_id, email, display_name, role, status, created_at, password_hash)
               VALUES (?, ?, ?, '管理员', 'admin', 'active', ?, ?)""",
            (
                str(uuid.uuid4()),
                tenant_id,
                target_email,
                time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                hash_password(target_password),
            ),
        )
        conn.commit()
        return "created"

    if not user.get("password_hash"):
        conn.execute(
            "UPDATE app_user SET password_hash = ? WHERE id = ?",
            (hash_password(target_password), user["id"]),
        )
        conn.commit()
        return "password_set"

    return "unchanged"


# ---------------------------------------------------------------- session


def _purge(now: float) -> None:
    expired = [token for token, item in _SESSIONS.items() if item["expires_at"] <= now]
    for token in expired:
        _SESSIONS.pop(token, None)


def create_session(user: dict) -> tuple[str, int]:
    """返回 (token, 有效期秒数)。session 里带 csrf_token(写接口校验用)。"""
    token = secrets.token_urlsafe(32)
    ttl = max(60, settings.session_hours * 3600)
    now = time.time()
    with _LOCK:
        _purge(now)
        _SESSIONS[token] = {
            "user_id": user["id"],
            "email": user["email"],
            "role": user.get("role"),
            "tenant_id": user.get("tenant_id"),
            "csrf_token": secrets.token_urlsafe(32),
            "expires_at": now + ttl,
        }
        _save_sessions()
    return token, ttl


def get_session(token: str | None) -> dict | None:
    if not token:
        return None
    now = time.time()
    with _LOCK:
        item = _SESSIONS.get(token)
        if not item:
            return None
        if item["expires_at"] <= now:
            _SESSIONS.pop(token, None)
            _save_sessions()
            return None
        return dict(item)


def destroy_session(token: str | None) -> bool:
    if not token:
        return False
    with _LOCK:
        removed = _SESSIONS.pop(token, None) is not None
        if removed:
            _save_sessions()
        return removed


def clear_sessions() -> None:
    """测试用：清空内存会话，并同步清盘。"""
    with _LOCK:
        _SESSIONS.clear()
        _save_sessions()


# ---------------------------------------------------------------- 登录限流（FR-006）


def login_throttled(identifier: str) -> int:
    """返回该标识还需冷却的秒数（>0 = 已锁定），0 = 放行。

    标识是「账号 + 客户端 IP」的组合：单拦账号会被任意 IP 撞锁（DoS 别人），
    单拦 IP 又换账号就绕过。内存态、重启清零——防的是暴力尝试，不是持久封锁。
    """
    now = time.time()
    with _LOGIN_LOCK:
        fails = [t for t in _LOGIN_FAILURES.get(identifier, []) if now - t < settings.login_lockout_s]
        if len(fails) >= settings.login_max_failures:
            return int(settings.login_lockout_s - (now - fails[0])) + 1
    return 0


def record_login_failure(identifier: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_FAILURES.setdefault(identifier, []).append(time.time())


def clear_login_failures(identifier: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_FAILURES.pop(identifier, None)


def _reset_login_failures_for_tests() -> None:
    """测试专用：清空限流状态，避免用例间串扰。"""
    with _LOGIN_LOCK:
        _LOGIN_FAILURES.clear()
