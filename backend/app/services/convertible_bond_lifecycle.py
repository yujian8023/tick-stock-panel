"""可转债打新生命周期：阶段时间线、开盘价采样、评分冻结、收益回顾。

口径见 docs/convertible-bond-lifecycle-and-score.md，实现必须与文档一致：

- 评分只在「同意注册」之后计算；早期阶段 score=None。
- 价格生命周期从「上市委通过」起算：过会次一交易日采正股开盘价（``pass_next_open``），
  作为最早的正股买入基准；之后仍是同意注册次日、股权登记日、配售日三个采样点。
- 股权登记日采样正股开盘价；申购日（配售日）采样正股开盘价并冻结评分；
  上市日采样转债上市开盘价，生命周期结束。
- 任一采样点缺失即记 None，不填默认值；收益算不出来就是 null。

存储：``{data_dir}/convertible_bond/lifecycle.db`` 单表 ``cb_lifecycle``，
主键 ``stock_id``（待发期转债代码可能为空，一只正股对应一只转债）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.config import settings
from app.market_time import cn_today

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_TABLE = """
CREATE TABLE IF NOT EXISTS cb_lifecycle (
    stock_id TEXT PRIMARY KEY,
    bond_id TEXT,
    bond_nm TEXT,
    stock_nm TEXT,
    stage TEXT,
    stage_label TEXT,
    pass_dt TEXT,
    pass_dt_source TEXT,
    agree_dt TEXT,
    agree_dt_source TEXT,
    record_dt TEXT,
    apply_date TEXT,
    list_date TEXT,
    status TEXT,
    pass_next_open REAL,
    agree_next_open REAL,
    record_open REAL,
    apply_open REAL,
    list_open_stock REAL,
    list_open_cb REAL,
    cb_amount REAL,
    trend_score REAL,
    trend_flag TEXT,
    trend_asof TEXT,
    trend_frozen_at TEXT,
    score REAL,
    score_base REAL,
    returns TEXT,
    adjusted INTEGER,
    created_at TEXT,
    updated_at TEXT
)
"""

# 阶段跃迁事件：每只券每次观测到的 stage 变化写一条，用于审计与间隔统计。
# 首次观测某券不写（没有 from），所以 2026-12 之前的历史没有事件，属预期。
_EVENT_TABLE = """
CREATE TABLE IF NOT EXISTS cb_lifecycle_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_id TEXT NOT NULL,
    at TEXT NOT NULL,
    from_stage TEXT,
    to_stage TEXT NOT NULL,
    from_label TEXT,
    to_label TEXT,
    source TEXT,
    UNIQUE(stock_id, at, to_stage)
)
"""
_EVENT_INDEX = "CREATE INDEX IF NOT EXISTS idx_cb_event_stock ON cb_lifecycle_event(stock_id, at)"

_TEXT_FIELDS = (
    "bond_id", "bond_nm", "stock_nm", "stage", "stage_label", "pass_dt",
    "pass_dt_source", "agree_dt",
    "agree_dt_source", "record_dt", "apply_date", "list_date", "status",
    "trend_flag", "trend_asof", "trend_frozen_at", "returns",
)
_NUM_FIELDS = (
    "pass_next_open", "agree_next_open", "record_open", "apply_open", "list_open_stock",
    "list_open_cb", "cb_amount", "trend_score", "score", "score_base",
)


def db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "lifecycle.db"


def backup_db(keep: int = 7) -> str | None:
    """用 SQLite backup API 生成带日期的副本（``backups/lifecycle-YYYYMMDD.db``）。

    保留最近 ``keep`` 份；同一天重复调用会覆盖当天文件。失败只告警，不影响日更。
    """
    src = db_path()
    if not src.exists():
        return None
    out_dir = src.parent / "backups"
    out = out_dir / f"{src.stem}-{cn_today().strftime('%Y%m%d')}.db"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(src, timeout=10) as s, sqlite3.connect(out) as d:
            s.backup(d)
            d.commit()
        _prune_backups(out_dir, keep)
        return str(out)
    except Exception as exc:  # noqa: BLE001
        logger.warning("生命周期库备份失败: %s", exc)
        return None


def _prune_backups(out_dir: Path, keep: int) -> None:
    try:
        files = sorted(out_dir.glob("lifecycle-*.db"), reverse=True)
        for p in files[max(1, keep):]:
            p.unlink()
    except Exception as exc:  # noqa: BLE001
        logger.warning("生命周期备份清理失败: %s", exc)


def _conn() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    conn.execute(_TABLE)
    conn.execute(_EVENT_TABLE)
    conn.execute(_EVENT_INDEX)
    _migrate(conn)
    return conn


# 老库补列：价格采样起点从「同意注册」前移到「上市委通过」时新增的三列
_MIGRATION_COLUMNS = {
    "pass_dt": "TEXT",
    "pass_dt_source": "TEXT",
    "pass_next_open": "REAL",
}


def _migrate(conn: sqlite3.Connection) -> None:
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(cb_lifecycle)").fetchall()}
    except sqlite3.DatabaseError:
        return
    for name, typ in _MIGRATION_COLUMNS.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE cb_lifecycle ADD COLUMN {name} {typ}")


def _symbol(stock_id: str) -> str:
    c = str(stock_id or "").strip()
    if not c:
        return ""
    if c.startswith(("60", "68", "90", "11", "51", "58")):
        return f"{c}.SH"
    if c.startswith(("00", "30", "20", "12", "15")):
        return f"{c}.SZ"
    if c.startswith(("8", "4", "92")):
        return f"{c}.BJ"
    return f"{c}.SH"


def _d(v: Any) -> str | None:
    s = str(v or "").strip()
    return s[:10] if len(s) >= 10 and s[4] == "-" else (s or None)


def _norm_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _agree_dt(row: dict[str, Any]) -> tuple[str | None, str]:
    """从 progress_full 取「同意注册」日期；取不到交给调用方用观测日兜底。"""
    for item in row.get("progress_full") or []:
        label = str((item or {}).get("label") or "")
        if "同意注册" in label:
            d = _d((item or {}).get("date"))
            if d:
                return d, "jisilu"
    return None, "observed"


def _pass_dt(row: dict[str, Any]) -> tuple[str | None, str]:
    """取「上市委通过」日期：progress_full 精确到日，源站只给当前阶段时用 progress_dt。

    这一日是价格生命周期的起点（次日开盘买入基准），取不到就留空，不猜。
    """
    for item in row.get("progress_full") or []:
        label = str((item or {}).get("label") or "")
        if "上市委" in label and "通过" in label:
            d = _d((item or {}).get("date"))
            if d:
                return d, "jisilu"
    if str(row.get("stage") or "") == "80":
        d = _d(row.get("progress_dt"))
        if d:
            return d, "jisilu"
    return None, "observed"


def _returns(rec: dict[str, Any]) -> dict[str, Any]:
    """生命周期四项收益；缺价即 None，不填默认值。

    1. 正股：同意注册次日开盘买 → 配售日开盘卖
    2. 正股：股权登记日开盘买 → 配售日开盘卖
    3. 可转债：配售（面值 100）→ 上市日开盘卖
    4. 每 100 元正股配债收益 = 百元含权 × 第 3 项
    """
    pass_next = rec.get("pass_next_open")
    agree_next = rec.get("agree_next_open")
    record = rec.get("record_open")
    apply_ = rec.get("apply_open")
    list_cb = rec.get("list_open_cb")
    cb_amount = rec.get("cb_amount")

    def _r(sell: float | None, buy: float | None) -> float | None:
        if not sell or not buy or buy <= 0:
            return None
        return round(sell / buy - 1, 6)

    cb_ret = round(list_cb / 100.0 - 1, 6) if list_cb else None
    alloc = round(cb_amount * cb_ret, 2) if (cb_amount and cb_ret is not None) else None
    return {
        "stock_ret_pass_to_apply": _r(apply_, pass_next),
        "stock_ret_agree_to_apply": _r(apply_, agree_next),
        "stock_ret_record_to_apply": _r(apply_, record),
        "cb_ret": cb_ret,
        "alloc_ret": alloc,
        # 日线库 open 为前复权价（close=复权、raw_close=原始），除权日不会假跌。
        # 代价是历史价随最新除权重算，回看同一区间收益可能微调。
        "adjusted": True,
    }


def _status(rec: dict[str, Any]) -> str:
    if rec.get("list_open_cb") or rec.get("status") == "listed":
        return "listed"
    if rec.get("apply_open") or rec.get("status") == "applied":
        return "applied"
    if rec.get("record_open"):
        return "record_captured"
    if rec.get("status") == "aborted":
        return "aborted"
    if rec.get("agree_dt") or rec.get("stage") in ("90", "N"):
        return "tracking"
    # 价格生命周期从上市委通过起算：已过会但还没同意注册的券也在跟踪中
    if rec.get("pass_dt") or rec.get("stage") == "80":
        return "passed"
    return "pending"


def _sina_open(code: str) -> float | None:
    """转债上市首日开盘价兜底：新浪当日快照（仅上市日当天有效）。"""
    c = str(code or "").strip()
    if not c:
        return None
    prefix = "sh" if c.startswith(("11",)) else "sz"
    try:
        import httpx

        r = httpx.get(
            f"https://hq.sinajs.cn/list={prefix}{c}",
            headers={"Referer": "https://finance.sina.com.cn/"},
            timeout=8.0,
        )
        text = r.content.decode("gbk", errors="ignore")
        body = text.split('="', 1)[1].split('"', 1)[0] if '="' in text else ""
        parts = body.split(",")
        if len(parts) > 2:
            op = float(parts[1])
            return op if op > 0 else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("sina 转债开盘价获取失败 %s: %s", c, exc)
    return None


def _sina_kline_open(code: str, day: str) -> float | None:
    """按上市日取转债历史开盘价（当日快照漏抓后的补采路径）。"""
    c = str(code or "").strip()
    if not c:
        return None
    sym_full = _symbol(c)
    if "." not in sym_full:
        return None
    prefix, num = sym_full.split(".", 1)
    sym = prefix.lower() + num
    try:
        import httpx

        r = httpx.get(
            "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
            params={"symbol": sym, "scale": 240, "ma": "no", "datalen": 40},
            headers={"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"},
            timeout=8.0,
        )
        items = r.json() or []
        for it in items:
            if str(it.get("day") or "")[:10] == day:
                op = float(it.get("open") or 0)
                return op if op > 0 else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("sina 转债日线获取失败 %s %s: %s", c, day, exc)
    return None


def _em_listing_date(code: str) -> str | None:
    """东财单券补上市日：上市后集思录 pre 会移除该券，只能靠它补最后一环。"""
    c = str(code or "").strip()
    if not c:
        return None
    try:
        import httpx

        r = httpx.get(
            "https://datacenter-web.eastmoney.com/api/data/v1/get",
            params={
                "reportName": "RPT_BOND_CB_LIST",
                "columns": "SECURITY_CODE,LISTING_DATE",
                "pageNumber": 1,
                "pageSize": 5,
                "filter": f'(SECURITY_CODE="{c}")',
            },
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"},
            timeout=8.0,
        )
        data = ((r.json() or {}).get("result") or {}).get("data") or []
        for it in data:
            d = str(it.get("LISTING_DATE") or "").strip()[:10]
            if d:
                return d
    except Exception as exc:  # noqa: BLE001
        logger.debug("东财补上市日失败 %s: %s", c, exc)
    return None


def _load_all(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    rows = conn.execute("SELECT * FROM cb_lifecycle").fetchall()
    return {r["stock_id"]: dict(r) for r in rows}


def listed_records() -> list[dict[str, Any]]:
    """已上市的转债记录（status=listed），按上市日倒序。

    打新助手上市后会把它从待发池移出，页面要「筛出已上市」只能从这里还原。
    """
    with _LOCK:
        conn = _conn()
        try:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM cb_lifecycle WHERE status='listed' "
                    "ORDER BY COALESCE(list_date,'') DESC, stock_id"
                ).fetchall()
            ]
        finally:
            conn.close()
    return rows


def _upsert(conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
    cols = ["stock_id", *_TEXT_FIELDS, *_NUM_FIELDS, "adjusted", "created_at", "updated_at"]
    vals = []
    for c in cols:
        v = rec.get(c)
        if c in _NUM_FIELDS and v is not None:
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = None
        if c == "adjusted" and v is not None:
            v = 1 if v else 0
        vals.append(v)
    placeholders = ",".join("?" for _ in cols)
    updates = ",".join(f"{c}=excluded.{c}" for c in cols if c != "stock_id")
    conn.execute(
        f"INSERT INTO cb_lifecycle ({','.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(stock_id) DO UPDATE SET {updates}",
        vals,
    )


def _insert_event(
    conn: sqlite3.Connection,
    stock_id: str,
    at: str,
    from_stage: str | None,
    to_stage: str,
    from_label: str | None = None,
    to_label: str | None = None,
    source: str = "observe",
) -> bool:
    """写一条阶段跃迁事件；同一股票同一秒同一目标阶段只留一条。"""
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO cb_lifecycle_event"
            "(stock_id, at, from_stage, to_stage, from_label, to_label, source) "
            "VALUES (?,?,?,?,?,?,?)",
            (stock_id, at, from_stage, to_stage, from_label, to_label, source),
        )
        return cur.rowcount > 0
    except sqlite3.Error as exc:  # noqa: BLE001
        logger.warning("生命周期事件写入失败: %s", exc)
        return False


def events(stock_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """阶段跃迁事件（最新在前）。``stock_id`` 为空时返回全库最近事件。"""
    limit = max(1, min(int(limit), 2000))
    with _LOCK:
        conn = _conn()
        try:
            if stock_id:
                rows = conn.execute(
                    "SELECT * FROM cb_lifecycle_event WHERE stock_id=? ORDER BY at DESC, id DESC LIMIT ?",
                    (str(stock_id), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM cb_lifecycle_event ORDER BY at DESC, id DESC LIMIT ?", (limit,)
                ).fetchall()
        finally:
            conn.close()
    return [dict(r) for r in rows]


def _intervals_from(recs: list[dict[str, Any]]) -> dict[str, Any]:
    """按日期字段算阶段间隔（自然日）：同意注册→申购、申购→转债上市。

    上市间隔只在采到转债上市开盘价（``list_open_cb``）后计入：``list_date`` 可能是
    上游给的预计上市日，未上市就计入会让统计值随预计日漂移。
    """
    import statistics

    def _gap(a: Any, b: Any) -> float | None:
        da, db = _norm_date(str(a) if a else None), _norm_date(str(b) if b else None)
        if not da or not db or db < da:
            return None
        return float((db - da).days)

    agree_apply = [g for g in (_gap(r.get("agree_dt"), r.get("apply_date")) for r in recs) if g is not None]
    apply_list = [
        g
        for g in (
            _gap(r.get("apply_date"), r.get("list_date"))
            for r in recs
            if r.get("list_open_cb") is not None
        )
        if g is not None
    ]

    def _stat(vals: list[float]) -> dict[str, Any] | None:
        if not vals:
            return None
        return {
            "n": len(vals),
            "avg": round(sum(vals) / len(vals), 1),
            "median": round(statistics.median(vals), 1),
            "min": round(min(vals), 1),
            "max": round(max(vals), 1),
        }

    return {
        "agree_to_apply": _stat(agree_apply),
        "apply_to_list": _stat(apply_list),
    }


def intervals() -> dict[str, Any]:
    with _LOCK:
        conn = _conn()
        try:
            recs = list(_load_all(conn).values())
        finally:
            conn.close()
    return _intervals_from(recs)


def coverage() -> dict[str, Any]:
    """数据覆盖概况：给 /ipo/health 用，判断采样与收益完整度。"""
    with _LOCK:
        conn = _conn()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM cb_lifecycle").fetchall()]
            ev = conn.execute("SELECT COUNT(*) FROM cb_lifecycle_event").fetchone()[0]
        finally:
            conn.close()
    parsed: list[dict[str, Any]] = []
    for r in rows:
        if r.get("returns"):
            try:
                parsed.append(json.loads(r["returns"]))
            except ValueError:
                continue
    pending_list = [
        r for r in rows
        if not r.get("list_open_cb") and str(r.get("status") or "") in ("applied", "record_captured")
    ]
    return {
        "total": len(rows),
        "listed": sum(1 for r in rows if r.get("status") == "listed"),
        "cb_ret_ready": sum(1 for p in parsed if p.get("cb_ret") is not None),
        "pending_list_sample": len(pending_list),
        "events": int(ev),
    }


def observe(
    rows: list[dict[str, Any]],
    *,
    today: date | None = None,
    score_fn: Any | None = None,
) -> dict[str, dict[str, Any]]:
    """把当日观测写入生命周期表，补采样价、算收益、冻结到期评分。

    幂等：已冻结的 ``trend_*`` 与已采价格不会被后续观测覆盖。
    ``score_fn(closes) -> (trend_score, trend_flag, detail)`` 由调用方注入，
    避免生命周期模块依赖评分公式。

    返回 ``{stock_id: 记录}``，供 API 直接挂到行上。
    """
    today = today or cn_today()
    rows = [r for r in rows if str(r.get("stock_id") or "").strip()]
    if not rows:
        return {}

    with _LOCK:
        conn = _conn()
        try:
            existing = _load_all(conn)
            now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
            recs: dict[str, dict[str, Any]] = {}
            row_map: dict[str, dict[str, Any]] = {}

            for row in rows:
                sid = str(row["stock_id"]).strip()
                old = existing.get(sid) or {}
                rec = dict(old)
                rec["stock_id"] = sid
                rec.setdefault("created_at", now_iso)
                rec["updated_at"] = now_iso

                for k_src, k_dst in (
                    ("bond_id", "bond_id"), ("bond_nm", "bond_nm"),
                    ("stock_nm", "stock_nm"), ("stage", "stage"),
                    ("stage_label", "stage_label"), ("cb_amount", "cb_amount"),
                ):
                    v = row.get(k_src)
                    if v not in (None, "", []):
                        rec[k_dst] = v

                # 阶段跃迁留痕：首次观测（old 里没有 stage）只建基线，不写事件
                prev_stage = str(old.get("stage") or "").strip()
                next_stage = str(rec.get("stage") or "").strip()
                if prev_stage and next_stage and prev_stage != next_stage:
                    _insert_event(
                        conn, sid, now_iso, prev_stage, next_stage,
                        old.get("stage_label"), rec.get("stage_label"), "observe",
                    )

                if not rec.get("pass_dt"):
                    pd, src = _pass_dt(row)
                    if pd:
                        rec["pass_dt"] = pd
                        rec["pass_dt_source"] = src
                    elif row.get("stage") == "80":
                        # 首次观测到刚过会、源站没给日期：用观测日兜底（宁晚不早）
                        rec["pass_dt"] = today.isoformat()
                        rec["pass_dt_source"] = "observed"

                if not rec.get("agree_dt"):
                    ad, src = _agree_dt(row)
                    if ad:
                        rec["agree_dt"] = ad
                        rec["agree_dt_source"] = src
                    elif row.get("stage") in ("90", "N"):
                        # 首次观测到已进入同意注册，用观测日兜底（宁晚不早）
                        rec["agree_dt"] = today.isoformat()
                        rec["agree_dt_source"] = "observed"
                for k in ("record_dt", "apply_date", "list_date"):
                    v = _d(row.get(k))
                    if v:
                        rec[k] = v
                recs[sid] = rec
                row_map[sid] = row

            # 批量取正股日线（45 天足够覆盖同意注册→上市；早期券不需要）
            need = [
                rec for rec in recs.values()
                if rec.get("pass_dt") or rec.get("agree_dt") or rec.get("record_dt")
                or rec.get("apply_date") or rec.get("list_date")
            ]
            opens: dict[str, dict[str, float]] = {}
            closes: dict[str, dict[str, float]] = {}
            if need:
                try:
                    from app.tickflow.repository import DataStore, KlineRepository

                    repo = KlineRepository(DataStore())
                    start = today - timedelta(days=200)
                    df = repo.get_daily_batch(
                        [_symbol(r["stock_id"]) for r in need],
                        start, today, columns=["symbol", "date", "open", "close"],
                    )
                    for sym, g in df.group_by("symbol"):
                        s = sym[0] if isinstance(sym, tuple) else sym
                        ss = str(s)
                        opens[ss] = {
                            str(d)[:10]: float(o)
                            for d, o in zip(g["date"].to_list(), g["open"].to_list())
                            if o is not None
                        }
                        closes[ss] = {
                            str(d)[:10]: float(c)
                            for d, c in zip(g["date"].to_list(), g["close"].to_list())
                            if c is not None
                        }
                except Exception as exc:  # noqa: BLE001
                    logger.warning("生命周期取日线失败：%s", exc)

            for sid, rec in recs.items():
                row = row_map.get(sid) or {}
                series = opens.get(_symbol(sid)) or {}
                passed = _norm_date(rec.get("pass_dt"))
                if passed and not rec.get("pass_next_open"):
                    later = [d for d in series if _norm_date(d) and _norm_date(d) > passed]
                    if later:
                        rec["pass_next_open"] = series[min(later)]
                agree = _norm_date(rec.get("agree_dt"))
                if agree and not rec.get("agree_next_open"):
                    later = [d for d in series if _norm_date(d) and _norm_date(d) > agree]
                    if later:
                        rec["agree_next_open"] = series[min(later)]
                # 正股只采到配售日为止：上市日只采转债开盘（股票端不再跟踪到上市）
                for dt_key, val_key in (
                    ("record_dt", "record_open"),
                    ("apply_date", "apply_open"),
                ):
                    dt = _norm_date(rec.get(dt_key))
                    if dt and dt <= today and not rec.get(val_key):
                        if dt.isoformat() in series:
                            rec[val_key] = series[dt.isoformat()]

                # 转债上市日：上市后集思录 pre 会移除该券，这里用东财补上市日；
                # 开盘价优先本地日线，其次新浪转债日线（补采历史），当日快照兜底。
                bid = str(rec.get("bond_id") or "").strip()
                if bid and not rec.get("list_date") and rec.get("apply_date"):
                    ld_str = _em_listing_date(bid)
                    if ld_str:
                        rec["list_date"] = ld_str
                if bid and rec.get("list_date") and not rec.get("list_open_cb"):
                    ld = _norm_date(rec["list_date"])
                    if ld and ld <= today:
                        op = (opens.get(_symbol(bid)) or {}).get(ld.isoformat())
                        if op:
                            rec["list_open_cb"] = op
                        else:
                            op = _sina_kline_open(bid, ld.isoformat())
                            if not op and ld == today:
                                op = _sina_open(bid)
                            if op:
                                rec["list_open_cb"] = op

                # 评分：只对已进入同意注册的券算走势分；冻结后不再覆盖
                status = _status(rec)
                started = bool(rec.get("agree_dt")) or str(rec.get("stage")) in ("90", "N")
                if rec.get("trend_frozen_at"):
                    # 冻结分是权威值，回填到本次响应
                    for k in ("score", "score_base", "trend_score", "trend_flag", "trend_asof"):
                        if rec.get(k) is not None:
                            row[k] = rec[k]
                elif score_fn and started:
                    cls = closes.get(_symbol(sid)) or {}
                    # 到配售日（申购日）就该冻结：按当日收盘序列还原当时形态，
                    # 避免日更漏跑一天把均线滚到最新，冻结分与"配售日视角"不符。
                    freeze_day = rec.get("apply_date")
                    dates = sorted(cls)
                    if freeze_day and _norm_date(freeze_day) and _norm_date(freeze_day) <= today:
                        dates = [d for d in dates if d <= freeze_day]
                    seq = [cls[d] for d in dates]
                    tr, flag, detail = score_fn(seq)
                    if tr is not None:
                        rec["trend_score"] = tr
                        rec["trend_flag"] = flag
                        rec["trend_asof"] = dates[-1] if dates else None
                        base = row.get("score_base")
                        if base is not None:
                            total = float(base) + float(tr)
                            if flag == "bearish" and total > 60:
                                total = 60.0
                            rec["score"] = round(total, 1)
                            rec["score_base"] = float(base)
                            row["score"] = rec["score"]
                        row["trend_score"] = tr
                        row["trend_flag"] = flag
                        row["trend_asof"] = rec["trend_asof"]
                        row["trend_detail"] = detail
                if not rec.get("trend_frozen_at") and status in ("applied", "listed") and rec.get("trend_score") is not None:
                    rec["trend_frozen_at"] = rec.get("apply_date") or today.isoformat()
                rec["status"] = status
                rets = _returns(rec)
                rec["returns"] = json.dumps(rets, ensure_ascii=False)
                # 列级 adjusted 与 returns 内保持一致，避免读列读到旧值
                rec["adjusted"] = bool(rets.get("adjusted"))
                _upsert(conn, rec)

            conn.commit()
            return {sid: dict(rec) for sid, rec in recs.items()}
        finally:
            conn.close()


def recalc_returns() -> int:
    """按当前口径重算所有行的收益（只读采样价，不联网、不改价格）。

    收益口径调整后用它一次性补齐历史行，避免“新行用新公式、旧行留旧值”。
    """
    with _LOCK:
        conn = _conn()
        try:
            recs = _load_all(conn)
            n = 0
            for rec in recs.values():
                rets = _returns(rec)
                rec["returns"] = json.dumps(rets, ensure_ascii=False)
                rec["adjusted"] = bool(rets.get("adjusted"))
                _upsert(conn, rec)
                n += 1
            conn.commit()
            return n
        finally:
            conn.close()


def retry_listing_samples(max_age_days: int = 45) -> dict[str, Any]:
    """补采「已申购、但转债上市开盘价仍缺失」的券（每天一次）。

    上市后集思录 pre 会移除该券，``observe`` 不再遍历到它，``list_open_cb`` 会永久为空。
    这里独立扫库：先补上市日（东财），再从本地日线/新浪补开盘价，采到就重算 status 与收益。
    网络阶段不持锁，写回时重读最新行，避免覆盖并发观测。
    """
    today = cn_today()
    cutoff = today - timedelta(days=max_age_days)
    with _LOCK:
        conn = _conn()
        try:
            recs = _load_all(conn)
        finally:
            conn.close()

    targets = []
    for r in recs.values():
        if r.get("list_open_cb"):
            continue
        ad = _norm_date(str(r.get("apply_date") or ""))
        if not ad or ad < cutoff or ad > today:
            continue
        bid = str(r.get("bond_id") or "").strip()
        if not bid:
            continue
        targets.append({"stock_id": str(r["stock_id"]), "bond_id": bid, "list_date": r.get("list_date")})

    result = {"checked": len(targets), "listing_found": 0, "captured": 0, "pending": len(targets)}
    if not targets:
        return result

    # 1) 补上市日（不持锁）
    found: dict[str, str] = {}
    for t in targets:
        if not _norm_date(str(t.get("list_date") or "")):
            s = _em_listing_date(t["bond_id"])
            if s:
                found[t["stock_id"]] = s[:10] if len(s) >= 10 else s
    if found:
        result["listing_found"] = len(found)

    # 2) 采开盘价：本地日线 → 新浪历史 → 当日快照
    opens: dict[str, dict[str, float]] = {}
    try:
        from app.tickflow.repository import DataStore, KlineRepository

        repo = KlineRepository(DataStore())
        df = repo.get_daily_batch(
            [_symbol(t["bond_id"]) for t in targets],
            today - timedelta(days=120),
            today,
            columns=["symbol", "date", "open"],
        )
        for sym, g in df.group_by("symbol"):
            s = sym[0] if isinstance(sym, tuple) else sym
            opens[str(s)] = {
                str(d)[:10]: float(o)
                for d, o in zip(g["date"].to_list(), g["open"].to_list())
                if o is not None
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("补采上市价取日线失败：%s", exc)

    captured: dict[str, float] = {}
    for t in targets:
        ld_str = found.get(t["stock_id"]) or str(t.get("list_date") or "")
        ld = _norm_date(ld_str)
        if not ld or ld > today:
            continue
        op = (opens.get(_symbol(t["bond_id"])) or {}).get(ld.isoformat())
        if not op:
            op = _sina_kline_open(t["bond_id"], ld.isoformat())
        if not op and ld == today:
            op = _sina_open(t["bond_id"])
        if op:
            captured[t["stock_id"]] = float(op)

    # 3) 写回（重读最新行）
    if captured or found:
        with _LOCK:
            conn = _conn()
            try:
                fresh = _load_all(conn)
                for sid, ld in found.items():
                    if fresh.get(sid) and not fresh[sid].get("list_date"):
                        fresh[sid]["list_date"] = ld
                for sid, op in captured.items():
                    if fresh.get(sid) and not fresh[sid].get("list_open_cb"):
                        fresh[sid]["list_open_cb"] = op
                now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
                for sid in set(found) | set(captured):
                    rec = fresh.get(sid)
                    if not rec:
                        continue
                    if rec.get("list_open_cb"):
                        rec["status"] = _status(rec)
                        rets = _returns(rec)
                        rec["returns"] = json.dumps(rets, ensure_ascii=False)
                        rec["adjusted"] = bool(rets.get("adjusted"))
                    rec["updated_at"] = now_iso
                    _upsert(conn, rec)
                conn.commit()
            finally:
                conn.close()

    result["captured"] = len(captured)
    result["pending"] = result["checked"] - len(captured)
    if captured:
        logger.info("生命周期补采上市价: %s 只", len(captured))
    return result


def attach(rows: list[dict[str, Any]]) -> None:
    """把库里的生命周期摘要贴到行情行上（不写库）。"""
    if not rows:
        return
    with _LOCK:
        conn = _conn()
        try:
            recs = _load_all(conn)
        finally:
            conn.close()
    for row in rows:
        rec = recs.get(str(row.get("stock_id") or "").strip())
        if not rec:
            continue
        row["lifecycle"] = {
            "status": rec.get("status"),
            "pass_dt": rec.get("pass_dt"),
            "pass_next_open": rec.get("pass_next_open"),
            "agree_dt": rec.get("agree_dt"),
            "record_dt": rec.get("record_dt"),
            "apply_date": rec.get("apply_date"),
            "list_date": rec.get("list_date"),
            "agree_next_open": rec.get("agree_next_open"),
            "record_open": rec.get("record_open"),
            "apply_open": rec.get("apply_open"),
            "list_open_stock": rec.get("list_open_stock"),
            "list_open_cb": rec.get("list_open_cb"),
            "trend_score": rec.get("trend_score"),
            "trend_flag": rec.get("trend_flag"),
            "trend_asof": rec.get("trend_asof"),
            "trend_frozen_at": rec.get("trend_frozen_at"),
            "score": rec.get("score"),
            "returns": json.loads(rec["returns"]) if rec.get("returns") else None,
        }
        if rec.get("status") in ("applied", "listed") and rec.get("score") is not None:
            # 冻结分是权威值，避免日线更新后分数漂移
            row["score"] = rec["score"]
        elif rec.get("status") == "tracking":
            # 「同意注册 · 跟踪中」的券库里已有实时分，之前只在 applied/listed 回填，
            # 导致阶段已经是「同意注册」但列表仍显示「待同意注册」。这里一并贴回，
            # 抢权分与走势分必须成套贴，避免总分与拆分对不上。
            if rec.get("score") is not None:
                row["score"] = rec["score"]
            if rec.get("score_base") is not None:
                row["score_base"] = rec["score_base"]
            if rec.get("trend_score") is not None:
                row["trend_score"] = rec["trend_score"]
                row["trend_flag"] = rec.get("trend_flag") or "unknown"
                row["trend_asof"] = rec.get("trend_asof")


def summary() -> dict[str, Any]:
    """生命周期样本统计（只统计已上市、收益可算的券）。"""
    import statistics

    with _LOCK:
        conn = _conn()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM cb_lifecycle").fetchall()]
        finally:
            conn.close()

    by_status: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "unknown")
        by_status[st] = by_status.get(st, 0) + 1

    listed = [r for r in rows if r.get("status") == "listed" and r.get("returns")]
    parsed = [json.loads(r["returns"]) for r in listed]

    def _stat(key: str) -> dict[str, Any] | None:
        vals = [p.get(key) for p in parsed if p.get(key) is not None]
        if not vals:
            return None
        return {
            "n": len(vals),
            "avg": round(sum(vals) / len(vals), 4),
            "median": round(statistics.median(vals), 4),
            "win_rate": round(sum(1 for v in vals if v > 0) / len(vals), 3),
        }

    return {
        "total": len(rows),
        "by_status": by_status,
        "listed": len(listed),
        "returns": {
            k: _stat(k)
            for k in (
                "stock_ret_pass_to_apply",
                "stock_ret_agree_to_apply",
                "stock_ret_record_to_apply",
                "cb_ret",
                "alloc_ret",
            )
        },
        "intervals": _intervals_from(rows),
    }


def detail(stock_id: str) -> dict[str, Any] | None:
    with _LOCK:
        conn = _conn()
        try:
            r = conn.execute("SELECT * FROM cb_lifecycle WHERE stock_id=?", (str(stock_id),)).fetchone()
        finally:
            conn.close()
    if not r:
        return None
    rec = dict(r)
    rec["returns"] = json.loads(rec["returns"]) if rec.get("returns") else None
    rec["adjusted"] = bool(rec.get("adjusted"))
    return rec
