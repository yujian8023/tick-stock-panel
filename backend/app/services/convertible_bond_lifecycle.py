"""可转债打新生命周期：阶段时间线、开盘价采样、评分冻结、收益回顾。

口径见 docs/convertible-bond-lifecycle-and-score.md，实现必须与文档一致：

- 评分只在「同意注册」之后计算；早期阶段 score=None。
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
    agree_dt TEXT,
    agree_dt_source TEXT,
    record_dt TEXT,
    apply_date TEXT,
    list_date TEXT,
    status TEXT,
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

_TEXT_FIELDS = (
    "bond_id", "bond_nm", "stock_nm", "stage", "stage_label", "agree_dt",
    "agree_dt_source", "record_dt", "apply_date", "list_date", "status",
    "trend_flag", "trend_asof", "trend_frozen_at", "returns",
)
_NUM_FIELDS = (
    "agree_next_open", "record_open", "apply_open", "list_open_stock",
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
    return conn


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


def _returns(rec: dict[str, Any]) -> dict[str, Any]:
    """生命周期四项收益；缺价即 None，不填默认值。

    1. 正股：同意注册次日开盘买 → 配售日开盘卖
    2. 正股：股权登记日开盘买 → 配售日开盘卖
    3. 可转债：配售（面值 100）→ 上市日开盘卖
    4. 每 100 元正股配债收益 = 百元含权 × 第 3 项
    """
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
                rec = dict(existing.get(sid) or {})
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
                if rec.get("agree_dt") or rec.get("record_dt") or rec.get("apply_date") or rec.get("list_date")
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
                "stock_ret_agree_to_apply",
                "stock_ret_record_to_apply",
                "cb_ret",
                "alloc_ret",
            )
        },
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
