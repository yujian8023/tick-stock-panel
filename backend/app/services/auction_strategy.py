"""竞价异动策略 — 用户可自定义的扫描条件 + 盘前风向标数据源选择。

背景:
- 原「全市场竞价扫描」把阈值写死在代码里 (高开≥5% 且竞价强度≥15%, 排除 ST),
  用户无法按自己的打法调整。
- 「盘前风向标」原本只有同花顺竞价筛选名单 (外部数据, 无法自定义)。

本模块把条件抽成可编辑的策略对象:
- 条件落库为 JSON(auction_strategies.rules), 按账号隔离, owner_id=0 为系统内置;
- 每个账号可各选一个策略用于「全市场竞价扫描」和「盘前风向标」
  (auction_strategy_prefs), 盘前风向标选系统默认时仍走同花顺原生名单。

规则字段(rules JSON):
    gap_pct_min         开盘涨幅下限 %           默认 5.0
    intensity_pct_min   竞价强度下限 %           默认 15.0
    intensity_pct_max   竞价强度上限 %           None=不限
    exclude_st          排除 ST/退市             默认 True
    min_listed_days     上市交易日数下限(近似)     None=不限
    boards              板块白名单 []=全部        main/star/gem/bj
    prev_day_limit_up   昨日涨停                 默认 False
    prev_day_first_board 昨日首板                默认 False
    top_n               命中后保留条数             默认 60
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from app.services import user_store

logger = logging.getLogger(__name__)

BUILTIN_OWNER = 0
BOARD_KEYS = ("main", "star", "gem", "bj")
BOARD_LABELS = {
    "main": "主板",
    "star": "科创板",
    "gem": "创业板",
    "bj": "北交所",
}

# 系统内置策略 (等价于旧版写死的口径, 保证默认行为不变)
BUILTIN_NAME = "默认 · 高开≥5% + 竞价爆量≥15%"
BUILTIN_DESC = "系统内置: 高开≥5%、竞价量占昨日全天量≥15%、排除 ST/退市。"
BUILTIN_RULES: dict[str, Any] = {
    "gap_pct_min": 5.0,
    "intensity_pct_min": 15.0,
    "intensity_pct_max": None,
    "exclude_st": True,
    "min_listed_days": None,
    "boards": [],
    "prev_day_limit_up": False,
    "prev_day_first_board": False,
    "top_n": 60,
}

# 「追涨猫」— 用户给定的竞价策略(预置到管理员账号)
CHASE_CAT_NAME = "追涨猫"
CHASE_CAT_DESC = (
    "竞价量/昨日成交量 8%~15%、简称不含 ST、上市交易日>5、昨日涨停且首板、"
    "开盘涨幅>5%、仅主板。"
)
CHASE_CAT_RULES: dict[str, Any] = {
    "gap_pct_min": 5.0,
    "intensity_pct_min": 8.0,
    "intensity_pct_max": 15.0,
    "exclude_st": True,
    "min_listed_days": 5,
    "boards": ["main"],
    "prev_day_limit_up": True,
    "prev_day_first_board": True,
    "top_n": 60,
}

_NUM_LIMITS = {
    "gap_pct_min": (-20.0, 50.0),
    "intensity_pct_min": (0.1, 5000.0),
    "intensity_pct_max": (0.1, 5000.0),
}


class StrategyError(ValueError):
    """规则/名称校验失败, 由 API 层转 400。"""


# ================================================================
# 建表 / 连接
# ================================================================

def _connect():
    """复用用户库连接(表由 user_store._init_schema 统一建)。"""
    return user_store._connect()


def ensure_tables() -> None:
    """独立调用时的兜底建表(幂等), 便于脚本/测试直接使用本模块。"""
    with _connect() as conn:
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


# ================================================================
# 规则校验
# ================================================================

def normalize_rules(raw: dict[str, Any] | None) -> dict[str, Any]:
    """合并默认值 + 类型/范围校验, 返回可直接落库的规则字典。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise StrategyError("rules 必须是对象")

    out = dict(BUILTIN_RULES)

    for key in ("gap_pct_min", "intensity_pct_min"):
        if key in raw and raw[key] is not None:
            try:
                val = float(raw[key])
            except (TypeError, ValueError):
                raise StrategyError(f"{key} 必须是数字")
            lo, hi = _NUM_LIMITS[key]
            if not (lo <= val <= hi):
                raise StrategyError(f"{key} 需在 {lo} ~ {hi} 之间")
            out[key] = round(val, 4)

    if "intensity_pct_max" in raw:
        val = raw["intensity_pct_max"]
        if val in (None, "", "null"):
            out["intensity_pct_max"] = None
        else:
            try:
                fval = float(val)
            except (TypeError, ValueError):
                raise StrategyError("intensity_pct_max 必须是数字或留空")
            lo, hi = _NUM_LIMITS["intensity_pct_max"]
            if not (lo <= fval <= hi):
                raise StrategyError(f"intensity_pct_max 需在 {lo} ~ {hi} 之间")
            out["intensity_pct_max"] = round(fval, 4)

    if out["intensity_pct_max"] is not None and out["intensity_pct_max"] <= out["intensity_pct_min"]:
        raise StrategyError("竞价强度上限必须大于下限")

    for key in ("exclude_st", "prev_day_limit_up", "prev_day_first_board"):
        if key in raw:
            out[key] = bool(raw[key])

    if "min_listed_days" in raw:
        val = raw["min_listed_days"]
        if val in (None, "", "null"):
            out["min_listed_days"] = None
        else:
            try:
                ival = int(val)
            except (TypeError, ValueError):
                raise StrategyError("min_listed_days 必须是整数或留空")
            if not (0 <= ival <= 250):
                raise StrategyError("min_listed_days 需在 0 ~ 250 之间")
            out["min_listed_days"] = ival

    if "boards" in raw:
        vals = raw["boards"] or []
        if not isinstance(vals, list):
            raise StrategyError("boards 必须是数组")
        cleaned = []
        for b in vals:
            bs = str(b).strip().lower()
            if bs not in BOARD_KEYS:
                raise StrategyError(f"未知板块: {b}")
            if bs not in cleaned:
                cleaned.append(bs)
        out["boards"] = cleaned

    if "top_n" in raw:
        try:
            tn = int(raw["top_n"])
        except (TypeError, ValueError):
            raise StrategyError("top_n 必须是整数")
        if not (1 <= tn <= 600):
            raise StrategyError("top_n 需在 1 ~ 600 之间")
        out["top_n"] = tn

    return out


def validate_name(name: str) -> str:
    nm = (name or "").strip()
    if not nm:
        raise StrategyError("策略名称不能为空")
    if len(nm) > 30:
        raise StrategyError("策略名称最长 30 个字符")
    return nm


# ================================================================
# CRUD
# ================================================================

def _row_to_strategy(row) -> dict[str, Any]:
    try:
        rules = json.loads(row["rules"])
    except (TypeError, ValueError):
        rules = dict(BUILTIN_RULES)
    return {
        "id": row["id"],
        "owner_id": row["owner_id"],
        "name": row["name"],
        "description": row["description"] or "",
        "rules": rules,
        "is_system": bool(row["is_system"]),
        "enabled": bool(row["enabled"]),
        "updated_at": row["updated_at"],
    }


def list_strategies(user_id: int | None) -> list[dict[str, Any]]:
    """系统内置 + 当前账号自建, 按「内置在前、其余按更新时间倒序」。"""
    ensure_tables()
    uid = int(user_id or 0)
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM auction_strategies
            WHERE enabled = 1 AND (owner_id = ? OR owner_id = ?)
            ORDER BY is_system DESC, updated_at DESC
            """,
            (BUILTIN_OWNER, uid),
        ).fetchall()
    return [_row_to_strategy(r) for r in rows]


def get_strategy(strategy_id: int) -> dict[str, Any] | None:
    ensure_tables()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM auction_strategies WHERE id = ? AND enabled = 1",
            (int(strategy_id),),
        ).fetchone()
    return _row_to_strategy(row) if row else None


def _assert_owned(strategy_id: int, user_id: int) -> Any:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM auction_strategies WHERE id = ? AND enabled = 1",
            (int(strategy_id),),
        ).fetchone()
    if row is None:
        raise StrategyError("策略不存在")
    if row["owner_id"] != int(user_id):
        raise StrategyError("不能修改系统内置策略或其他账号的策略")
    return row


def create_strategy(user_id: int, name: str, description: str, rules: dict[str, Any]) -> dict[str, Any]:
    ensure_tables()
    nm = validate_name(name)
    norm = normalize_rules(rules)
    now = time.time()
    with _connect() as conn:
        dup = conn.execute(
            "SELECT id FROM auction_strategies WHERE owner_id = ? AND name = ?",
            (int(user_id), nm),
        ).fetchone()
        if dup:
            raise StrategyError(f"已有同名策略: {nm}")
        cur = conn.execute(
            """
            INSERT INTO auction_strategies
              (owner_id, name, description, rules, is_system, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, 0, 1, ?, ?)
            """,
            (int(user_id), nm, (description or "").strip()[:200],
             json.dumps(norm, ensure_ascii=False), now, now),
        )
        sid = cur.lastrowid
    return get_strategy(int(sid))  # type: ignore[return-value]


def update_strategy(
    user_id: int,
    strategy_id: int,
    *,
    name: str | None = None,
    description: str | None = None,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _assert_owned(strategy_id, user_id)
    sets: list[str] = []
    args: list[Any] = []
    if name is not None:
        nm = validate_name(name)
        with _connect() as conn:
            dup = conn.execute(
                "SELECT id FROM auction_strategies WHERE owner_id = ? AND name = ? AND id <> ?",
                (int(user_id), nm, int(strategy_id)),
            ).fetchone()
        if dup:
            raise StrategyError(f"已有同名策略: {nm}")
        sets.append("name = ?")
        args.append(nm)
    if description is not None:
        sets.append("description = ?")
        args.append(description.strip()[:200])
    if rules is not None:
        sets.append("rules = ?")
        args.append(json.dumps(normalize_rules(rules), ensure_ascii=False))
    if not sets:
        return get_strategy(strategy_id)  # type: ignore[return-value]
    sets.append("updated_at = ?")
    args.append(time.time())
    args.append(int(strategy_id))
    with _connect() as conn:
        conn.execute(f"UPDATE auction_strategies SET {', '.join(sets)} WHERE id = ?", args)
    return get_strategy(strategy_id)  # type: ignore[return-value]


def delete_strategy(user_id: int, strategy_id: int) -> None:
    """软删除: 置 enabled=0 并释放名称, 避免 UNIQUE(owner_id,name) 阻塞同名新建。"""
    _assert_owned(strategy_id, user_id)
    with _connect() as conn:
        conn.execute(
            "UPDATE auction_strategies SET enabled = 0, name = name || '#deleted#' || id WHERE id = ?",
            (int(strategy_id),),
        )
        # 选择该策略的偏好回落到系统默认, 避免悬空引用
        conn.execute(
            "UPDATE auction_strategy_prefs SET scan_strategy_id = 0 WHERE scan_strategy_id = ?",
            (int(strategy_id),),
        )
        conn.execute(
            "UPDATE auction_strategy_prefs SET windvane_strategy_id = NULL WHERE windvane_strategy_id = ?",
            (int(strategy_id),),
        )


# ================================================================
# 账号选用策略
# ================================================================

def get_prefs(user_id: int) -> dict[str, Any]:
    """当前账号的选用策略。scan=0/None 表示系统默认, windvane=None 表示同花顺原生名单。"""
    ensure_tables()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM auction_strategy_prefs WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
    if row is None:
        return {"scan_strategy_id": 0, "windvane_strategy_id": None}
    return {
        "scan_strategy_id": int(row["scan_strategy_id"] or 0),
        "windvane_strategy_id": (
            int(row["windvane_strategy_id"]) if row["windvane_strategy_id"] not in (None, 0) else None
        ),
    }


def set_prefs(user_id: int, scan_strategy_id: int | None, windvane_strategy_id: int | None) -> dict[str, Any]:
    """保存选用策略, 越权/不存在的 id 直接拒绝(不静默回退, 便于前端提示)。"""
    ensure_tables()
    uid = int(user_id)
    scan = int(scan_strategy_id or 0)
    wind = int(windvane_strategy_id) if windvane_strategy_id not in (None, 0) else None

    for sid, label in ((scan, "扫描策略"), (wind, "风向标策略")):
        if sid in (None, 0):
            continue
        with _connect() as conn:
            row = conn.execute(
                "SELECT owner_id FROM auction_strategies WHERE id = ? AND enabled = 1",
                (int(sid),),
            ).fetchone()
        if row is None:
            raise StrategyError(f"{label}不存在或已删除")
        if row["owner_id"] not in (BUILTIN_OWNER, uid):
            raise StrategyError(f"{label}不属于当前账号")

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO auction_strategy_prefs (user_id, scan_strategy_id, windvane_strategy_id, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
              scan_strategy_id = excluded.scan_strategy_id,
              windvane_strategy_id = excluded.windvane_strategy_id,
              updated_at = excluded.updated_at
            """,
            (uid, scan, wind, time.time()),
        )
    return get_prefs(uid)


def resolve(user_id: int | None, strategy_id: int | None, *, fallback_to_builtin: bool = True) -> dict[str, Any] | None:
    """id → 可用策略。不属于该账号/不存在时: fallback_to_builtin=True 返回内置, 否则 None。"""
    ensure_tables()
    uid = int(user_id or 0)
    if strategy_id not in (None, 0):
        st = get_strategy(int(strategy_id))
        if st and st["owner_id"] in (BUILTIN_OWNER, uid):
            return st
    if not fallback_to_builtin:
        return None
    for st in list_strategies(uid):
        if st["is_system"]:
            return st
    return None


def builtin_strategy() -> dict[str, Any]:
    """系统内置策略(可能尚未落库时按默认规则构造, 不依赖 DB)。"""
    ensure_tables()
    for st in list_strategies(BUILTIN_OWNER):
        if st["is_system"]:
            return st
    return {
        "id": 0,
        "owner_id": BUILTIN_OWNER,
        "name": BUILTIN_NAME,
        "description": BUILTIN_DESC,
        "rules": dict(BUILTIN_RULES),
        "is_system": True,
        "enabled": True,
        "updated_at": 0.0,
    }


# ================================================================
# 预置
# ================================================================

def _upsert_system() -> None:
    """系统内置策略落库(幂等; 已存在则不覆盖管理员的手工改动)。"""
    ensure_tables()
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "SELECT id FROM auction_strategies WHERE owner_id = ? AND is_system = 1 LIMIT 1",
            (BUILTIN_OWNER,),
        ).fetchone()
        if row:
            return
        conn.execute(
            """
            INSERT INTO auction_strategies
              (owner_id, name, description, rules, is_system, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, 1, ?, ?)
            """,
            (BUILTIN_OWNER, BUILTIN_NAME, BUILTIN_DESC,
             json.dumps(BUILTIN_RULES, ensure_ascii=False), now, now),
        )


def ensure_admin_seed() -> dict[str, Any]:
    """给所有管理员账号预置「追涨猫」策略(幂等)。返回统计, 供启动日志使用。"""
    _upsert_system()
    created = 0
    try:
        users = user_store.list_users()
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_strategy: 读取账号列表失败, 跳过预置: %s", e)
        return {"created": 0, "skipped": 0}
    for u in users:
        if user_store.effective_role(u) != user_store.ROLE_ADMIN:
            continue
        uid = int(u["id"])
        with _connect() as conn:
            row = conn.execute(
                "SELECT id FROM auction_strategies WHERE owner_id = ? AND name = ?",
                (uid, CHASE_CAT_NAME),
            ).fetchone()
        if row:
            continue
        try:
            create_strategy(uid, CHASE_CAT_NAME, CHASE_CAT_DESC, dict(CHASE_CAT_RULES))
            created += 1
            logger.info("auction_strategy: 已为管理员 id=%s 预置策略「%s」", uid, CHASE_CAT_NAME)
        except StrategyError as e:
            logger.warning("auction_strategy: 预置「%s」失败(账号 %s): %s", CHASE_CAT_NAME, uid, e)
    return {"created": created, "skipped": 0}
