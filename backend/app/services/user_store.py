"""多用户账号存储（SQLite）— 邮箱注册 + 三级权限（admin / pro / free）骨架。

设计：
  - 独立于 TSP 现有单密码体系（services/auth.py，auth.json），多用户数据存
    data/user_data/users.db（SQLite，WAL 模式），互不干扰。
  - 密码用 PBKDF2-HMAC-SHA256 哈希（标准库 hashlib，参数与 auth.py 一致），
    加随机 salt，恒定时间比较防时序攻击。
  - 会话：随机 token（token_urlsafe），存 sessions 表（含过期时间），
    由 accounts API 下发 HttpOnly cookie；中间件按 token 查出当前用户。
  - 角色：admin（系统内置，全权限）/ pro（付费订阅，全功能按配额）/
    free（注册默认，基础功能按配额）。pro 到期后查询时自动按 free 处理。
  - 配额：ai_daily（AI 助手次数）、backtest_monthly（回测次数），
    按日/月自动重置；admin 配额为 -1（不限）。
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets as _secrets
import sqlite3
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ── 角色常量 ────────────────────────────────────────────────
ROLE_ADMIN = "admin"
ROLE_PRO = "pro"
ROLE_FREE = "free"
ROLES = (ROLE_ADMIN, ROLE_PRO, ROLE_FREE)

# ── PBKDF2 参数（与 services/auth.py 一致）──────────────────
_PBKDF2_ITER = 200_000
_SALT_LEN = 16
_TOKEN_BYTES = 32
SESSION_TTL = 30 * 24 * 3600  # 30 天

# ── 配额默认值（可按需调整）─────────────────────────────────
QUOTA_DEFAULTS: dict[str, dict[str, int]] = {
    ROLE_FREE: {"ai_daily": 10, "backtest_monthly": 10},
    ROLE_PRO: {"ai_daily": 100, "backtest_monthly": 200},
    ROLE_ADMIN: {"ai_daily": -1, "backtest_monthly": -1},  # -1 = 不限
}

_lock = threading.Lock()


def _db_path() -> Path:
    from app.config import settings
    p = settings.data_dir / "user_data" / "users.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _init_schema() -> None:
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'free',
                is_active INTEGER NOT NULL DEFAULT 1,
                subscription_expires_at REAL,
                created_at REAL NOT NULL,
                ai_daily_used INTEGER NOT NULL DEFAULT 0,
                ai_daily_limit INTEGER NOT NULL DEFAULT 10,
                ai_daily_reset TEXT,
                backtest_monthly_used INTEGER NOT NULL DEFAULT 0,
                backtest_monthly_limit INTEGER NOT NULL DEFAULT 10,
                backtest_monthly_reset TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at REAL NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                purpose TEXT NOT NULL,
                code TEXT NOT NULL,
                expires_at REAL NOT NULL,
                used INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vcodes_user ON verification_codes(user_id, purpose)"
        )
        # 角色级配额默认值: 管理员可在后台调整, 覆盖代码里的 QUOTA_DEFAULTS
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS quota_defaults (
                role TEXT PRIMARY KEY,
                ai_daily INTEGER NOT NULL,
                backtest_monthly INTEGER NOT NULL
            )
            """
        )
        # 竞价异动策略 (owner_id=0 为系统内置, 全员可见; 其余为各账号自建)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auction_strategies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL DEFAULT 0,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                rules TEXT NOT NULL,
                is_system INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(owner_id, name)
            )
            """
        )
        # 每个账号选用的策略: 全市场扫描 / 盘前风向标 (0/NULL = 系统默认/同花顺原生名单)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auction_strategy_prefs (
                user_id INTEGER PRIMARY KEY,
                scan_strategy_id INTEGER,
                windvane_strategy_id INTEGER,
                updated_at REAL NOT NULL
            )
            """
        )
        # 邀请码: 内测期注册凭码, 默认一码一人 (max_uses=1; 0 = 不限次)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invite_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                note TEXT NOT NULL DEFAULT '',
                max_uses INTEGER NOT NULL DEFAULT 1,
                used_count INTEGER NOT NULL DEFAULT 0,
                disabled INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                created_by TEXT NOT NULL DEFAULT ''
            )
            """
        )
        # 使用记录: 谁在什么时候用掉了哪个码 (用于后台核对)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invite_uses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code_id INTEGER NOT NULL REFERENCES invite_codes(id) ON DELETE CASCADE,
                email TEXT NOT NULL,
                used_at REAL NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_invite_uses_code ON invite_uses(code_id)")
    _migrate_schema()


def _migrate_schema() -> None:
    """列级迁移：为历史库补 email_verified / sessions.created_at 列。"""
    with _connect() as conn:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "email_verified" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0")
        if "last_active_at" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN last_active_at REAL NOT NULL DEFAULT 0")
            # 历史行用最后一次会话时间回填，避免活跃度全部为 0
            conn.execute(
                "UPDATE users SET last_active_at = COALESCE("
                "(SELECT MAX(s.created_at) FROM sessions s WHERE s.user_id = users.id), 0)"
            )
        scols = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        if "created_at" not in scols:
            conn.execute("ALTER TABLE sessions ADD COLUMN created_at REAL NOT NULL DEFAULT 0")
            # 历史行按 expires_at - TTL 回填近似创建时间
            conn.execute("UPDATE sessions SET created_at = expires_at - ? WHERE created_at = 0", (SESSION_TTL,))


# ================================================================
# 密码工具
# ================================================================
def hash_password(password: str) -> tuple[str, str]:
    salt = os.urandom(_SALT_LEN)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITER)
    return salt.hex(), dk.hex()


def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITER)
    return _secrets.compare_digest(actual, expected)


# ================================================================
# 用户 CRUD
# ================================================================
def has_users() -> bool:
    _init_schema()
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        return bool(row["n"])


def create_user(email: str, password: str, role: str = ROLE_FREE) -> dict[str, Any]:
    """创建用户。返回用户 dict；邮箱重复抛 ValueError。"""
    _init_schema()
    email = email.strip().lower()
    if len(password) < 6:
        raise ValueError("密码至少 6 位")
    salt_hex, hash_hex = hash_password(password)
    # 首个用户自动成为管理员（仅当系统中还没有任何用户时）
    if not has_users():
        role = ROLE_ADMIN
        logger.info("first user registered as admin: %s", email)
    role_quota = get_quota_defaults().get(role, QUOTA_DEFAULTS[ROLE_FREE])
    with _connect() as conn:
        try:
            cur = conn.execute(
                """
                INSERT INTO users
                    (email, password_hash, password_salt, role, created_at,
                     ai_daily_limit, backtest_monthly_limit)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (email, hash_hex, salt_hex, role, time.time(),
                 role_quota["ai_daily"], role_quota["backtest_monthly"]),
            )
            user_id = cur.lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("该邮箱已注册")
    return get_user(user_id)


def get_user(user_id: int) -> dict[str, Any] | None:
    _init_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _row_to_user(row)


def get_user_by_email(email: str) -> dict[str, Any] | None:
    _init_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
    return _row_to_user(row)


def list_users() -> list[dict[str, Any]]:
    _init_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM users ORDER BY id ASC"
        ).fetchall()
    return [_row_to_user(r) for r in rows]


def _row_to_user(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["is_active"] = bool(d.get("is_active"))
    return d


def update_user(
    user_id: int,
    *,
    role: str | None = None,
    is_active: bool | None = None,
    subscription_expires_at: float | None = None,
) -> dict[str, Any] | None:
    """管理员更新用户字段。role 变更时同步刷新配额上限。"""
    _init_schema()
    sets: list[str] = []
    params: list[Any] = []
    if role is not None:
        if role not in ROLES:
            raise ValueError(f"非法角色: {role}")
        sets.append("role = ?")
        params.append(role)
        q = get_quota_defaults().get(role, QUOTA_DEFAULTS[ROLE_FREE])
        sets.append("ai_daily_limit = ?")
        params.append(q["ai_daily"])
        sets.append("backtest_monthly_limit = ?")
        params.append(q["backtest_monthly"])
    if is_active is not None:
        sets.append("is_active = ?")
        params.append(1 if is_active else 0)
    if subscription_expires_at is not None:
        sets.append("subscription_expires_at = ?")
        params.append(subscription_expires_at)
    if not sets:
        return get_user(user_id)
    params.append(user_id)
    with _connect() as conn:
        conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", params)
    return get_user(user_id)


def set_user_password(user_id: int, new_password: str) -> None:
    _init_schema()
    if len(new_password) < 6:
        raise ValueError("密码至少 6 位")
    salt_hex, hash_hex = hash_password(new_password)
    with _connect() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, password_salt = ? WHERE id = ?",
            (hash_hex, salt_hex, user_id),
        )
    # 改密码后吊销该用户全部会话
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# ================================================================
# 角色 / 订阅判断
# ================================================================
def effective_role(user: dict[str, Any]) -> str:
    """实际生效角色：pro 订阅到期后按 free 处理；禁用用户按 free 收紧。"""
    if not user.get("is_active", True):
        return ROLE_FREE
    role = user.get("role")
    if role == ROLE_PRO:
        exp = user.get("subscription_expires_at")
        if exp is not None and time.time() > exp:
            return ROLE_FREE  # 已到期，自动降级
    return role or ROLE_FREE


def grant_pro(user_id: int, days: int) -> dict[str, Any] | None:
    """开通专业版：设 role=pro 并从当前时刻起延长订阅到期日。"""
    _init_schema()
    user = get_user(user_id)
    if user is None:
        return None
    base = user.get("subscription_expires_at") or 0.0
    now = time.time()
    start = max(base, now)  # 未到期则续期
    new_exp = start + days * 86400
    return update_user(user_id, role=ROLE_PRO, subscription_expires_at=new_exp)


# ================================================================
# 会话
# ================================================================
def create_session(user_id: int) -> str:
    _init_schema()
    token = _secrets.token_urlsafe(_TOKEN_BYTES)
    expire = time.time() + SESSION_TTL
    with _connect() as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (token, user_id, expire, time.time()),
        )
    return token


_LAST_TOUCH: dict[int, float] = {}


def touch_last_active(user_id: int, interval: float = 600) -> None:
    """记录用户最近活跃时间；同一用户 interval 秒内直接跳过，避免每请求打库。"""
    uid = int(user_id)
    now = time.time()
    if now - _LAST_TOUCH.get(uid, 0.0) < interval:
        return
    _LAST_TOUCH[uid] = now
    try:
        with _connect() as conn:
            conn.execute("UPDATE users SET last_active_at = ? WHERE id = ?", (now, uid))
    except Exception:  # noqa: BLE001
        logger.debug("更新 last_active_at 失败 user_id=%s", uid, exc_info=True)


def count_active_users(days: int = 7, include_zero: bool = True) -> int:
    """近 N 天活跃的去重用户数。

    口径：users.last_active_at（中间件按 10 分钟节流刷新），比 sessions.created_at 准确——
    会话 cookie 有效期 30 天，长期不重新登录但持续使用的用户不会被漏算。
    """
    _init_schema()
    cutoff = time.time() - days * 86400
    with _connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM users WHERE last_active_at >= ?",
            (cutoff,),
        ).fetchone()
        return int(row["n"] if row else 0)


def get_user_by_token(token: str) -> dict[str, Any] | None:
    """按会话 token 返回用户（过期清理，禁用/删除返回 None）。"""
    if not token:
        return None
    _init_schema()
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "SELECT user_id, expires_at FROM sessions WHERE token = ?", (token,)
        ).fetchone()
        if row is None:
            return None
        if now > row["expires_at"]:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            return None
    user = get_user(row["user_id"])
    if user is None or not user.get("is_active", True):
        return None
    return user


def revoke_session(token: str) -> None:
    _init_schema()
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def revoke_all_sessions(user_id: int) -> None:
    _init_schema()
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# ================================================================
# 邮箱验证 / 验证码
# ================================================================
VERIFY_PURPOSE = "verify_email"
RESET_PURPOSE = "reset_password"
_VERIFY_CODE_TTL = 15 * 60  # 15 分钟
_VERIFY_CODE_LEN = 6


def create_verification_code(user_id: int, purpose: str, ttl: int = _VERIFY_CODE_TTL) -> str:
    """生成 6 位数字验证码并入库（同用户同用途旧码作废）。"""
    _init_schema()
    code = "".join(str(_secrets.randbelow(10)) for _ in range(_VERIFY_CODE_LEN))
    now = time.time()
    with _connect() as conn:
        conn.execute(
            "DELETE FROM verification_codes WHERE user_id = ? AND purpose = ?",
            (user_id, purpose),
        )
        conn.execute(
            "INSERT INTO verification_codes (user_id, purpose, code, expires_at, used, created_at)"
            " VALUES (?, ?, ?, ?, 0, ?)",
            (user_id, purpose, code, now + ttl, now),
        )
    return code


def consume_verification_code(user_id: int, purpose: str, code: str) -> bool:
    """校验并单次消费验证码。成功返回 True（已标记 used）。"""
    _init_schema()
    code = (code or "").strip()
    if not code:
        return False
    with _connect() as conn:
        row = conn.execute(
            "SELECT id, expires_at, used FROM verification_codes"
            " WHERE user_id = ? AND purpose = ? AND code = ?",
            (user_id, purpose, code),
        ).fetchone()
        if row is None or row["used"] or time.time() > row["expires_at"]:
            return False
        conn.execute("UPDATE verification_codes SET used = 1 WHERE id = ?", (row["id"],))
    return True


def is_email_verified(user: dict[str, Any]) -> bool:
    return bool(user.get("email_verified"))


def set_email_verified(user_id: int) -> None:
    _init_schema()
    with _connect() as conn:
        conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (user_id,))


# ================================================================
# 配额
# ================================================================
def _today() -> str:
    return date.today().isoformat()


def _month() -> str:
    return date.today().strftime("%Y-%m")


def get_quota_defaults() -> dict[str, dict[str, int]]:
    """生效的角色配额默认值: DB 覆盖优先, 缺省回退 QUOTA_DEFAULTS。"""
    _init_schema()
    out = {role: dict(q) for role, q in QUOTA_DEFAULTS.items()}
    with _connect() as conn:
        rows = conn.execute(
            "SELECT role, ai_daily, backtest_monthly FROM quota_defaults"
        ).fetchall()
    for role, ai, bt in rows:
        if role in out:
            out[role] = {"ai_daily": int(ai), "backtest_monthly": int(bt)}
    return out


def set_quota_defaults(
    role: str,
    ai_daily: int,
    backtest_monthly: int,
) -> dict[str, dict[str, int]]:
    """管理员调整某角色的配额默认值。

    users 表每行都有 *_limit（注册时按当时默认值写入），consume 优先取行级值，
    所以这里同步改写该角色所有用户的行级上限，改完立刻对所有存量账号生效。
    """
    if role not in ROLES:
        raise ValueError(f"非法角色: {role}")
    _init_schema()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO quota_defaults(role, ai_daily, backtest_monthly)
            VALUES (?, ?, ?)
            ON CONFLICT(role) DO UPDATE SET
                ai_daily = excluded.ai_daily,
                backtest_monthly = excluded.backtest_monthly
            """,
            (role, ai_daily, backtest_monthly),
        )
        conn.execute(
            "UPDATE users SET ai_daily_limit = ?, backtest_monthly_limit = ? WHERE role = ?",
            (ai_daily, backtest_monthly, role),
        )
    return get_quota_defaults()


def _reset_if_needed(conn: sqlite3.Connection, user: dict[str, Any]) -> None:
    """跨日/跨月自动重置配额计数。"""
    updates: list[tuple[Any, int]] = []
    if user.get("ai_daily_reset") != _today():
        updates.append((_today(), user["id"]))
        conn.execute("UPDATE users SET ai_daily_used = 0 WHERE id = ?", (user["id"],))
    if user.get("backtest_monthly_reset") != _month():
        conn.execute("UPDATE users SET backtest_monthly_used = 0 WHERE id = ?", (user["id"],))
    for col, val in (("ai_daily_reset", _today()), ("backtest_monthly_reset", _month())):
        conn.execute(f"UPDATE users SET {col} = ? WHERE id = ?", (val, user["id"]))


def get_quotas(user: dict[str, Any]) -> dict[str, dict[str, int]]:
    """返回生效配额（含自动重置与到期降级后的限值）。"""
    _init_schema()
    with _connect() as conn:
        _reset_if_needed(conn, user)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
    u = _row_to_user(row) or user
    role = effective_role(u)
    base = get_quota_defaults().get(role, QUOTA_DEFAULTS[ROLE_FREE])
    return {
        "ai_daily": {
            "limit": u.get("ai_daily_limit") if role != ROLE_FREE or u.get("ai_daily_limit") else base["ai_daily"],
            "used": u.get("ai_daily_used", 0),
            "unlimited": (u.get("ai_daily_limit") or 0) < 0,
        },
        "backtest_monthly": {
            "limit": u.get("backtest_monthly_limit") if u.get("backtest_monthly_limit") is not None else base["backtest_monthly"],
            "used": u.get("backtest_monthly_used", 0),
            "unlimited": (u.get("backtest_monthly_limit") or 0) < 0,
        },
    }


def consume_quota(user: dict[str, Any], kind: str) -> tuple[bool, str]:
    """消耗一次配额。kind: ai_daily | backtest_monthly。

    Returns:
        (ok, reason) — ok=False 时 reason 说明原因（超出配额/非法类型）。
    """
    _init_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        u = _row_to_user(row)
        if u is None:
            return False, "用户不存在"
        _reset_if_needed(conn, u)
        role = effective_role(u)
        base = get_quota_defaults().get(role, QUOTA_DEFAULTS[ROLE_FREE])
        if kind == "ai_daily":
            limit = u.get("ai_daily_limit") if u.get("ai_daily_limit") is not None else base["ai_daily"]
            used = u.get("ai_daily_used", 0)
        elif kind == "backtest_monthly":
            limit = u.get("backtest_monthly_limit") if u.get("backtest_monthly_limit") is not None else base["backtest_monthly"]
            used = u.get("backtest_monthly_used", 0)
        else:
            return False, f"未知配额类型: {kind}"
        if limit is not None and limit < 0:
            return True, ""  # 不限
        if used >= limit:
            return False, f"超出配额（{kind} {used}/{limit}），请联系管理员升级"
        col = "ai_daily_used" if kind == "ai_daily" else "backtest_monthly_used"
        conn.execute(f"UPDATE users SET {col} = {col} + 1 WHERE id = ?", (u["id"],))
    return True, ""


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    """对外暴露的用户信息（绝不包含密码字段）。"""
    return {
        "id": user["id"],
        "email": user["email"],
        "role": effective_role(user),
        "is_active": bool(user.get("is_active", True)),
        "email_verified": bool(user.get("email_verified")),
        "subscription_expires_at": user.get("subscription_expires_at"),
        "created_at": user.get("created_at"),
        "last_active_at": user.get("last_active_at") or 0,
        "is_admin": effective_role(user) == ROLE_ADMIN,
        "quotas": get_quotas(user),
    }


def run_schema_migrations() -> None:
    """应用启动时调用：建表 + 未来字段迁移入口。"""
    _init_schema()
    _migrate_schema()


# ================================================================
# 邀请码（内测注册闸门）— 默认一码一人，用完即失效
# ================================================================
_INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 去掉易混的 O/0/I/1


def _new_invite_code() -> str:
    raw = "".join(_secrets.choice(_INVITE_ALPHABET) for _ in range(8))
    return f"LZZ-{raw[:4]}-{raw[4:]}"


def create_invite_codes(count: int = 1, note: str = "", max_uses: int = 1,
                        created_by: str = "") -> list[dict[str, Any]]:
    """批量生成邀请码。max_uses=1 即一码一人；0 = 不限次（慎用）。"""
    _init_schema()
    count = max(1, min(int(count), 200))
    max_uses = max(0, int(max_uses))
    note = (note or "").strip()[:120]
    now = time.time()
    created: list[dict[str, Any]] = []
    with _connect() as conn:
        for _ in range(count):
            for _attempt in range(8):
                code = _new_invite_code()
                try:
                    cur = conn.execute(
                        "INSERT INTO invite_codes(code, note, max_uses, used_count, disabled, created_at, created_by)"
                        " VALUES(?,?,?,0,0,?,?)",
                        (code, note, max_uses, now, (created_by or "")[:120]),
                    )
                except sqlite3.IntegrityError:
                    continue  # 撞码重试
                created.append({
                    "id": int(cur.lastrowid), "code": code, "note": note,
                    "max_uses": max_uses, "used_count": 0, "disabled": False, "created_at": now,
                })
                break
    return created


def list_invite_codes() -> list[dict[str, Any]]:
    """全部邀请码 + 使用记录（可用在前，已用/停用在后）。"""
    _init_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM invite_codes ORDER BY disabled ASC, created_at DESC"
        ).fetchall()
        uses = conn.execute(
            "SELECT code_id, email, used_at FROM invite_uses ORDER BY used_at DESC"
        ).fetchall()
    use_map: dict[int, list[dict[str, Any]]] = {}
    for u in uses:
        use_map.setdefault(int(u["code_id"]), []).append({"email": u["email"], "used_at": u["used_at"]})
    out: list[dict[str, Any]] = []
    for r in rows:
        max_uses = int(r["max_uses"])
        used = int(r["used_count"])
        exhausted = max_uses != 0 and used >= max_uses
        out.append({
            "id": int(r["id"]),
            "code": r["code"],
            "note": r["note"],
            "max_uses": max_uses,
            "used_count": used,
            "disabled": bool(r["disabled"]),
            "created_at": r["created_at"],
            "created_by": r["created_by"],
            "status": "disabled" if r["disabled"] else ("used" if exhausted else "available"),
            "uses": use_map.get(int(r["id"]), []),
        })
    # 可用码排最前，其次已用，最后已停用
    order = {"available": 0, "used": 1, "disabled": 2}
    out.sort(key=lambda x: (order.get(x["status"], 3), x["created_at"]))
    return out


def invite_code_stats() -> dict[str, int]:
    _init_schema()
    with _connect() as conn:
        total = conn.execute("SELECT COUNT(*) FROM invite_codes").fetchone()[0]
        available = conn.execute(
            "SELECT COUNT(*) FROM invite_codes WHERE disabled=0 AND (max_uses=0 OR used_count < max_uses)"
        ).fetchone()[0]
        used = conn.execute(
            "SELECT COUNT(*) FROM invite_codes WHERE max_uses != 0 AND used_count >= max_uses"
        ).fetchone()[0]
        disabled = conn.execute("SELECT COUNT(*) FROM invite_codes WHERE disabled=1").fetchone()[0]
    return {"total": int(total), "available": int(available), "used": int(used), "disabled": int(disabled)}


def redeem_invite_code(code: str, email: str) -> dict[str, Any] | None:
    """原子消费一个邀请码：可选才 +1，否则 None。并发下不会一码两用。"""
    code = (code or "").strip()
    if not code:
        return None
    _init_schema()
    with _connect() as conn:
        row = conn.execute("SELECT id FROM invite_codes WHERE code=?", (code,)).fetchone()
        if row is None:
            return None
        cur = conn.execute(
            "UPDATE invite_codes SET used_count = used_count + 1"
            " WHERE id=? AND disabled=0 AND (max_uses=0 OR used_count < max_uses)",
            (int(row["id"]),),
        )
        if cur.rowcount != 1:
            return None
        conn.execute(
            "INSERT INTO invite_uses(code_id, email, used_at) VALUES(?,?,?)",
            (int(row["id"]), email, time.time()),
        )
        return {"id": int(row["id"]), "code": code}


def release_invite_code(code_id: int, email: str) -> None:
    """注册中途失败时回滚占用（尽力而为，失败只记日志）。"""
    try:
        with _connect() as conn:
            conn.execute("UPDATE invite_codes SET used_count = MAX(used_count - 1, 0) WHERE id=?", (code_id,))
            row = conn.execute(
                "SELECT id FROM invite_uses WHERE code_id=? AND email=? ORDER BY used_at DESC LIMIT 1",
                (int(code_id), email),
            ).fetchone()
            if row is not None:
                conn.execute("DELETE FROM invite_uses WHERE id=?", (int(row["id"]),))
    except Exception:  # noqa: BLE001
        logger.warning("回滚邀请码占用失败 code_id=%s", code_id, exc_info=True)


def set_invite_code_disabled(code_id: int, disabled: bool = True) -> bool:
    _init_schema()
    with _connect() as conn:
        cur = conn.execute("UPDATE invite_codes SET disabled=? WHERE id=?", (1 if disabled else 0, int(code_id)))
        return cur.rowcount == 1


def daily_activity(days: int = 30) -> list[dict[str, Any]]:
    """近 N 天每日注册数 / 登录去重用户数（本地时区分桶）。"""
    _init_schema()
    days = max(7, min(int(days), 90))
    t = time.localtime(time.time())
    today0 = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    start = today0 - (days - 1) * 86400
    keys = [time.strftime("%Y-%m-%d", time.localtime(start + i * 86400)) for i in range(days)]
    created = dict.fromkeys(keys, 0)
    login: dict[str, set[int]] = {k: set() for k in keys}
    with _connect() as conn:
        for r in conn.execute("SELECT created_at FROM users WHERE created_at >= ?", (start,)).fetchall():
            k = time.strftime("%Y-%m-%d", time.localtime(r["created_at"]))
            if k in created:
                created[k] += 1
        for r in conn.execute("SELECT user_id, created_at FROM sessions WHERE created_at >= ?", (start,)).fetchall():
            k = time.strftime("%Y-%m-%d", time.localtime(r["created_at"]))
            if k in login:
                login[k].add(int(r["user_id"]))
    return [{"date": k, "new_users": created[k], "logins": len(login[k])} for k in keys]


def count_users() -> int:
    _init_schema()
    with _connect() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
