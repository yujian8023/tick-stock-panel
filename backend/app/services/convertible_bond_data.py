"""可转债双低策略：数据管道（快照入库 + 历史日线回补 + 榜单计算）。

链路与口径见 ``docs/convertible-bond-strategy-data-pipeline.md``：

    集思录 adjust（现价 / 正股价 / 当前转股价 / 转股价值 / 溢价率 / 剩余规模）
    + 集思录 redeem（赎回登记日，用于排除已公告强赎）
    + 东财 RPT_BOND_CB_LIST（评级 / 发行规模 / 上市退市 / 正股映射）
    → cb_instruments / cb_snapshot（data_dir/convertible_bond/cb.db）

    新浪日线（转债，含退市券）→ cb_kline_daily（回测用）
    本地 kline_daily（正股，不复权）→ 回测时按需读取

口径：
    双低值 = 价格（元）+ 溢价率（百分点），不乘 100
    溢价率 = premium_rt（源字段），自算备用 = 100 × (price / convert_value − 1)
    转股价值 = 100 × 正股价 / 当前转股价
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import polars as pl

from app.config import settings
from app.market_time import cn_today

logger = logging.getLogger(__name__)

_ADJUST_URL = "https://www.jisilu.cn/webapi/cb/adjust/"
_REDEEM_URL = "https://www.jisilu.cn/webapi/cb/redeem/"
_EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_SINA_KLINE_URL = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}
_JSL_HEADERS = {**_HEADERS, "Referer": "https://www.jisilu.cn/data/cbnew/"}
_SINA_HEADERS = {**_HEADERS, "Referer": "https://finance.sina.com.cn/"}
_EM_HEADERS = {**_HEADERS, "Referer": "https://data.eastmoney.com/"}

_client = httpx.Client(timeout=25.0, headers=_HEADERS, follow_redirects=True)
_kline_client = httpx.Client(timeout=20.0, headers=_SINA_HEADERS, follow_redirects=True)
_lock = threading.Lock()

# 评级排序：过滤时用「不低于」比较，未知评级按最低处理
_RATING_RANK = {
    "AAA": 9, "AA+": 8, "AA": 7, "AA-": 6,
    "A+": 5, "A": 4, "A-": 3, "BBB+": 2, "BBB": 1, "BB": 0,
}
_RATING_LABEL = {v: k for k, v in _RATING_RANK.items()}


def rating_norm(r: Any) -> str:
    """东财评级带 sti/星号后缀（AA+sti），归一化后再查档位。"""
    return str(r or "").replace("sti", "").replace("*", "").strip()

_TABLES = """
CREATE TABLE IF NOT EXISTS cb_instruments (
  code            TEXT PRIMARY KEY,
  name            TEXT,
  stock_code      TEXT,
  stock_name      TEXT,
  convert_price   REAL,
  convert_dt      TEXT,
  list_date       TEXT,
  delist_date     TEXT,
  maturity_dt     TEXT,
  rating          TEXT,
  issue_scale     REAL,
  curr_iss_amt    REAL,
  redeem_dt       TEXT,
  redeem_tc       TEXT,
  adjust_tc       TEXT,
  put_tc          TEXT,
  updated_at      TEXT
);

CREATE TABLE IF NOT EXISTS cb_snapshot (
  trade_date      TEXT NOT NULL,
  code            TEXT NOT NULL,
  price           REAL,
  stock_price     REAL,
  convert_price   REAL,
  convert_value   REAL,
  premium_rt      REAL,
  dblow           REAL,
  amount_est      REAL,
  adjust_count_days INTEGER,
  src             TEXT DEFAULT 'jisilu:adjust',
  stale           INTEGER DEFAULT 0,
  created_at      TEXT,
  PRIMARY KEY (trade_date, code)
);

CREATE TABLE IF NOT EXISTS cb_kline_daily (
  code            TEXT NOT NULL,
  trade_date      TEXT NOT NULL,
  open            REAL,
  high            REAL,
  low             REAL,
  close           REAL,
  volume          REAL,
  PRIMARY KEY (code, trade_date)
);

CREATE TABLE IF NOT EXISTS cb_health (
  source          TEXT PRIMARY KEY,
  last_ok         TEXT,
  last_error      TEXT,
  consecutive_fail INTEGER DEFAULT 0,
  rows            INTEGER
);
"""


# ── 基础工具 ─────────────────────────────────────────────────────────
def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _clean(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


def _conn() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    conn.executescript(_TABLES)
    return conn


def symbol_of(code: str) -> str:
    """转债代码 → 新浪/本地符号。11x/13x 在沪，12x 在深。"""
    code = str(code).zfill(6)
    return ("sh" if code[:2] in ("11", "13") else "sz") + code


def _health_write(conn: sqlite3.Connection, source: str, rows: int, error: str | None) -> None:
    now = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    cur = conn.execute(
        """
        INSERT INTO cb_health (source, last_ok, last_error, consecutive_fail, rows)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(source) DO UPDATE SET
          last_ok=COALESCE(excluded.last_ok, cb_health.last_ok),
          last_error=excluded.last_error,
          consecutive_fail=excluded.consecutive_fail,
          rows=excluded.rows
        """,
        (source, now if error is None else None, error, 0 if error is None else 1, rows),
    )
    if error is None:
        conn.execute(
            "UPDATE cb_health SET consecutive_fail=0 WHERE source=?", (source,)
        )
    conn.commit()


# ── 采集 ─────────────────────────────────────────────────────────────
def fetch_adjust() -> list[dict[str, Any]]:
    resp = _client.get(_ADJUST_URL, headers=_JSL_HEADERS)
    resp.raise_for_status()
    body = resp.json()
    rows = body.get("data") or []
    if not rows:
        raise RuntimeError(f"adjust 返回空数据：{str(body.get('msg'))[:60]}")
    return rows


def fetch_redeem() -> dict[str, dict[str, Any]]:
    """强赎事件（全量）。失败不阻断快照，只是无法排除强赎券。"""
    try:
        resp = _client.get(_REDEEM_URL, headers=_JSL_HEADERS)
        resp.raise_for_status()
        rows = resp.json().get("data") or []
        return {str(r.get("bond_id")): r for r in rows if r.get("bond_id")}
    except Exception as exc:  # noqa: BLE001
        logger.warning("redeem 抓取失败（强赎过滤降级为不过滤）: %s", exc)
        return {}


def fetch_em_all() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for page in (1, 2, 3):
        params = {
            "reportName": "RPT_BOND_CB_LIST",
            "columns": "ALL",
            "pageNumber": page,
            "pageSize": 400,
            "sortColumns": "LISTING_DATE",
            "sortTypes": -1,
            "source": "WEB",
            "client": "WEB",
        }
        resp = _client.get(_EM_URL, params=params, headers=_EM_HEADERS)
        resp.raise_for_status()
        data = (resp.json().get("result") or {}).get("data") or []
        if not data:
            break
        rows.extend(data)
    return rows


def fetch_sina_kline(code: str, datalen: int = 800, scale: int = 240) -> list[dict[str, Any]]:
    resp = _kline_client.get(
        _SINA_KLINE_URL,
        params={"symbol": symbol_of(code), "scale": scale, "ma": "no", "datalen": datalen},
    )
    resp.raise_for_status()
    arr = resp.json()
    return arr if isinstance(arr, list) else []


# ── 入库 ─────────────────────────────────────────────────────────────
def sync_instruments(em_rows: list[dict[str, Any]] | None = None) -> int:
    """东财标的池 → cb_instruments。只补静态字段，不覆盖 adjust 写入的当前转股价。"""
    em_rows = em_rows if em_rows is not None else fetch_em_all()
    now = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    with _lock, _conn() as conn:
        n = 0
        for r in em_rows:
            code = _clean(r.get("SECURITY_CODE"))
            if not code:
                continue
            conn.execute(
                """
                INSERT INTO cb_instruments
                  (code, name, stock_code, rating, issue_scale, list_date, delist_date, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                  name=COALESCE(excluded.name, cb_instruments.name),
                  stock_code=COALESCE(excluded.stock_code, cb_instruments.stock_code),
                  rating=COALESCE(excluded.rating, cb_instruments.rating),
                  issue_scale=COALESCE(excluded.issue_scale, cb_instruments.issue_scale),
                  list_date=COALESCE(excluded.list_date, cb_instruments.list_date),
                  delist_date=COALESCE(excluded.delist_date, cb_instruments.delist_date),
                  updated_at=excluded.updated_at
                """,
                (
                    code,
                    _clean(r.get("SECURITY_NAME_ABBR")),
                    _clean(r.get("CONVERT_STOCK_CODE")),
                    _clean(r.get("RATING")),
                    _num(r.get("ACTUAL_ISSUE_SCALE")),
                    _clean(r.get("LISTING_DATE")),
                    _clean(r.get("DELIST_DATE")),
                    now,
                ),
            )
            n += 1
        conn.commit()
        _health_write(conn, "em:list", n, None)
    logger.info("cb_instruments 同步 %s 条", n)
    return n


def sync_snapshot(trade_date: str | None = None) -> dict[str, Any]:
    """adjust + redeem → cb_snapshot / cb_instruments。

    快照按 trade_date 幂等 upsert；``stale`` 只由兜底链路（与新浪收盘比对失败）置 1。
    """
    trade_date = trade_date or cn_today().isoformat()
    adj = fetch_adjust()
    red = fetch_redeem()
    now = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    written = 0
    with _lock, _conn() as conn:
        for r in adj:
            code = _clean(r.get("bond_id"))
            if not code:
                continue
            price = _num(r.get("price"))
            cp = _num(r.get("convert_price"))
            cv = _num(r.get("convert_value"))
            pr = _num(r.get("premium_rt"))
            stock_price = _num(r.get("sprice"))
            # 溢价率缺失时自算，转股价值缺失时用正股价/转股价补
            if cv is None and stock_price and cp:
                cv = round(100 * stock_price / cp, 4)
            if pr is None and price and cv:
                pr = round((price / cv - 1) * 100, 4)
            dblow = round(price + pr, 4) if price is not None and pr is not None else None
            red_row = red.get(code) or {}
            conn.execute(
                """
                INSERT INTO cb_snapshot
                  (trade_date, code, price, stock_price, convert_price, convert_value,
                   premium_rt, dblow, amount_est, adjust_count_days, src, stale, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, 'jisilu:adjust', 0, ?)
                ON CONFLICT(trade_date, code) DO UPDATE SET
                  price=excluded.price, stock_price=excluded.stock_price,
                  convert_price=excluded.convert_price, convert_value=excluded.convert_value,
                  premium_rt=excluded.premium_rt, dblow=excluded.dblow,
                  adjust_count_days=excluded.adjust_count_days,
                  src=excluded.src, stale=excluded.stale, created_at=excluded.created_at
                """,
                (
                    trade_date, code, price, stock_price, cp, cv, pr, dblow,
                    int(_num(r.get("adjust_count_days")) or 0), now,
                ),
            )
            conn.execute(
                """
                INSERT INTO cb_instruments
                  (code, name, stock_code, stock_name, convert_price, convert_dt,
                   maturity_dt, curr_iss_amt, redeem_dt, redeem_tc, adjust_tc, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                  name=excluded.name,
                  stock_code=excluded.stock_code,
                  stock_name=excluded.stock_name,
                  convert_price=excluded.convert_price,
                  convert_dt=excluded.convert_dt,
                  maturity_dt=excluded.maturity_dt,
                  curr_iss_amt=excluded.curr_iss_amt,
                  redeem_dt=COALESCE(excluded.redeem_dt, cb_instruments.redeem_dt),
                  redeem_tc=COALESCE(excluded.redeem_tc, cb_instruments.redeem_tc),
                  adjust_tc=COALESCE(excluded.adjust_tc, cb_instruments.adjust_tc),
                  updated_at=excluded.updated_at
                """,
                (
                    code,
                    _clean(r.get("bond_nm")),
                    _clean(r.get("stock_id")),
                    _clean(r.get("stock_nm")),
                    cp,
                    _clean(r.get("convert_dt")),
                    _clean(r.get("maturity_dt")),
                    _num(r.get("curr_iss_amt")),
                    _clean(red_row.get("redeem_dt")),
                    _clean(red_row.get("redeem_tc")),
                    _clean(r.get("adjust_tc")),
                    now,
                ),
            )
            written += 1
        conn.commit()
        _health_write(conn, "jisilu:adjust", written, None)
    logger.info("cb_snapshot %s 写入 %s 条", trade_date, written)
    return {"trade_date": trade_date, "rows": written, "source": "jisilu:adjust"}


def sync_kline(codes: list[str] | None = None, datalen: int = 800, sleep: float = 0.6) -> dict[str, Any]:
    """转债日线回补/增量。``codes`` 为空时取 cb_instruments 全部（含退市）。"""
    with _lock, _conn() as conn:
        if codes is None:
            codes = [r["code"] for r in conn.execute("SELECT code FROM cb_instruments").fetchall()]
        codes = list(codes)
    ok = fail = rows = 0
    errors: list[str] = []
    for i, code in enumerate(codes):
        try:
            arr = fetch_sina_kline(code, datalen)
            if not arr:
                fail += 1
                errors.append(f"{code}: empty")
                continue
            recs = []
            for k in arr:
                d = _clean(k.get("day"))
                if not d:
                    continue
                recs.append((
                    code, d,
                    _num(k.get("open")), _num(k.get("high")), _num(k.get("low")),
                    _num(k.get("close")), _num(k.get("volume")),
                ))
            with _conn() as conn:
                conn.executemany(
                    """
                    INSERT INTO cb_kline_daily (code, trade_date, open, high, low, close, volume)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(code, trade_date) DO UPDATE SET
                      open=excluded.open, high=excluded.high, low=excluded.low,
                      close=excluded.close, volume=excluded.volume
                    """,
                    recs,
                )
                conn.commit()
            ok += 1
            rows += len(recs)
        except Exception as exc:  # noqa: BLE001
            fail += 1
            errors.append(f"{code}: {type(exc).__name__}")
            logger.warning("转债日线抓取失败 %s: %s", code, exc)
        if sleep and i + 1 < len(codes):
            time.sleep(sleep)
    with _lock, _conn() as conn:
        _health_write(conn, "sina:kline", rows, None if fail == 0 else f"{fail} 只失败: {errors[:5]}")
    logger.info("cb_kline_daily 回补完成 ok=%s fail=%s rows=%s", ok, fail, rows)
    return {"ok": ok, "fail": fail, "rows": rows, "errors": errors[:20]}


def fill_amount_est(trade_date: str | None = None) -> int:
    """用当日转债日线 volume × close 估算成交额（元），只做展示。"""
    trade_date = trade_date or cn_today().isoformat()
    with _lock, _conn() as conn:
        k = conn.execute(
            "SELECT code, volume, close FROM cb_kline_daily WHERE trade_date=?", (trade_date,)
        ).fetchall()
        n = 0
        for r in k:
            if r["volume"] is None or r["close"] is None:
                continue
            conn.execute(
                "UPDATE cb_snapshot SET amount_est=? WHERE trade_date=? AND code=?",
                (round(float(r["volume"]) * float(r["close"]), 0), trade_date, r["code"]),
            )
            n += 1
        conn.commit()
    return n


# ── 榜单 ─────────────────────────────────────────────────────────────
def _missing_reason(row: dict[str, Any], *, min_rating: str, price_min: float, price_max: float,
                    min_scale: float, min_amount: float, exclude_redeem: bool,
                    exclude_not_convertible: bool, today: str) -> str | None:
    price = row.get("price")
    if price is None:
        return "无价格"
    if price < price_min or price > price_max:
        return "价格越界"
    rating = row.get("rating")
    rank = _RATING_RANK.get(rating_norm(rating), -1)
    if rank < _RATING_RANK.get(min_rating, 6):
        return "评级不足"
    scale = row.get("curr_iss_amt")
    if scale is not None and scale < min_scale:
        return "剩余规模不足"
    if exclude_redeem and row.get("redeem_dt"):
        return "已公告强赎"
    if exclude_not_convertible and row.get("convert_dt") and str(row["convert_dt"]) > today:
        return "未进转股期"
    amount = row.get("amount_est")
    if amount is not None and amount < min_amount * 10_000:
        return "成交额不足"
    return None


def dual_low_payload(
    n: int = 20,
    min_rating: str = "AA-",
    price_min: float = 80.0,
    price_max: float = 130.0,
    min_scale: float = 2.0,
    min_amount: float = 1000.0,
    exclude_redeem: bool = True,
    exclude_not_convertible: bool = True,
    trade_date: str | None = None,
) -> dict[str, Any]:
    today = cn_today().isoformat()
    with _conn() as conn:
        if trade_date is None:
            r = conn.execute("SELECT MAX(trade_date) AS d FROM cb_snapshot").fetchone()
            trade_date = r["d"] if r else None
        if not trade_date:
            return {
                "trade_date": None, "count": 0, "rows": [], "market_temp": None,
                "filters": {}, "excluded": {}, "error": "尚无快照，请先跑数据管道",
            }
        snap = [dict(x) for x in conn.execute(
            "SELECT * FROM cb_snapshot WHERE trade_date=? ORDER BY dblow", (trade_date,)
        ).fetchall()]
        inst = {x["code"]: dict(x) for x in conn.execute("SELECT * FROM cb_instruments").fetchall()}

    rows: list[dict[str, Any]] = []
    excluded: dict[str, int] = {}
    for s in snap:
        i = inst.get(s["code"]) or {}
        merged = {
            "code": s["code"],
            "name": i.get("name"),
            "stock_code": i.get("stock_code"),
            "stock_name": i.get("stock_name"),
            "price": s.get("price"),
            "stock_price": s.get("stock_price"),
            "convert_price": s.get("convert_price"),
            "convert_value": s.get("convert_value"),
            "premium_rt": s.get("premium_rt"),
            "dblow": s.get("dblow"),
            "amount_est": s.get("amount_est"),
            "rating": i.get("rating"),
            "curr_iss_amt": i.get("curr_iss_amt"),
            "issue_scale": i.get("issue_scale"),
            "convert_dt": i.get("convert_dt"),
            "maturity_dt": i.get("maturity_dt"),
            "redeem_dt": i.get("redeem_dt"),
            "adjust_count_days": s.get("adjust_count_days"),
            "list_date": i.get("list_date"),
            "delist_date": i.get("delist_date"),
            "stale": bool(s.get("stale")),
        }
        reason = _missing_reason(
            merged, min_rating=min_rating, price_min=price_min, price_max=price_max,
            min_scale=min_scale, min_amount=min_amount, exclude_redeem=exclude_redeem,
            exclude_not_convertible=exclude_not_convertible, today=today,
        )
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        rows.append(merged)

    rows.sort(key=lambda r: (r["dblow"] is None, r["dblow"] or 0))
    for idx, r in enumerate(rows, 1):
        r["rank"] = idx

    temp = {
        "total": len(snap),
        "price_median": _median([s.get("price") for s in snap]),
        "premium_median": _median([s.get("premium_rt") for s in snap]),
        "discount_count": sum(1 for s in snap if (s.get("premium_rt") or 0) < 0),
        "low_premium_count": sum(1 for s in snap if (s.get("premium_rt") or 0) < 5),
    }
    return {
        "trade_date": trade_date,
        "count": len(rows),
        "pool_count": len(rows),
        "n": n,
        "rows": rows,
        "market_temp": temp,
        "excluded": excluded,
        "filters": {
            "n": n, "min_rating": min_rating, "price_min": price_min, "price_max": price_max,
            "min_scale": min_scale, "min_amount": min_amount,
            "exclude_redeem": exclude_redeem, "exclude_not_convertible": exclude_not_convertible,
        },
        "note": "双低值 = 价格 + 溢价率；成交额为 volume×close 估算，仅展示",
    }


def bond_detail(code: str, trade_date: str | None = None) -> dict[str, Any] | None:
    """单只转债快照 + 条款 + 双低排名（供 AI 助手单券问答）。

    ``trade_date`` 为空时取全市场最新快照日；若该券在最新日缺失（停牌/退市），
    回退到该券最近一个有快照的交易日，并在返回体标 ``stale=True``。
    """
    code = str(code).strip().zfill(6)
    with _conn() as conn:
        market_date = trade_date
        if not market_date:
            hit = conn.execute("SELECT MAX(trade_date) AS d FROM cb_snapshot").fetchone()
            market_date = hit["d"] if hit else None
        if not market_date:
            return None
        snap = conn.execute(
            "SELECT * FROM cb_snapshot WHERE trade_date=? AND code=?",
            (market_date, code),
        ).fetchone()
        used_date = market_date
        if snap is None:
            snap = conn.execute(
                "SELECT * FROM cb_snapshot WHERE code=? ORDER BY trade_date DESC LIMIT 1",
                (code,),
            ).fetchone()
            used_date = snap["trade_date"] if snap else None
        if snap is None:
            return None
        inst_row = conn.execute("SELECT * FROM cb_instruments WHERE code=?", (code,)).fetchone()
        inst = dict(inst_row) if inst_row else {}
        snap_row = dict(snap)
        # 双低排名只在当前快照日内计算；空值不参与排名
        rank_row = conn.execute(
            "SELECT COUNT(*) AS n FROM cb_snapshot WHERE trade_date=? AND dblow IS NOT NULL AND dblow<=?",
            (used_date, snap_row.get("dblow")),
        ).fetchone()
        total_row = conn.execute(
            "SELECT COUNT(*) AS n FROM cb_snapshot WHERE trade_date=? AND dblow IS NOT NULL",
            (used_date,),
        ).fetchone()
        kline_hit = conn.execute(
            "SELECT MAX(trade_date) AS d, COUNT(*) AS n FROM cb_kline_daily WHERE code=?",
            (code,),
        ).fetchone()

    merged = {
        "code": code,
        "name": inst.get("name"),
        "stock_code": inst.get("stock_code"),
        "stock_name": inst.get("stock_name"),
        "price": snap_row.get("price"),
        "stock_price": snap_row.get("stock_price"),
        "convert_price": snap_row.get("convert_price"),
        "convert_value": snap_row.get("convert_value"),
        "premium_rt": snap_row.get("premium_rt"),
        "dblow": snap_row.get("dblow"),
        "amount_est": snap_row.get("amount_est"),
        "rating": inst.get("rating"),
        "curr_iss_amt": inst.get("curr_iss_amt"),
        "issue_scale": inst.get("issue_scale"),
        "convert_dt": inst.get("convert_dt"),
        "maturity_dt": inst.get("maturity_dt"),
        "redeem_dt": inst.get("redeem_dt"),
        "list_date": inst.get("list_date"),
        "delist_date": inst.get("delist_date"),
        "redeem_tc": inst.get("redeem_tc"),
        "adjust_tc": inst.get("adjust_tc"),
        "put_tc": inst.get("put_tc"),
        "adjust_count_days": snap_row.get("adjust_count_days"),
        "stale": used_date != market_date,
        "trade_date": used_date,
        "market_trade_date": market_date,
        "dblow_rank": rank_row["n"] if rank_row and snap_row.get("dblow") is not None else None,
        "dblow_total": total_row["n"] if total_row else None,
        "kline_last_date": kline_hit["d"] if kline_hit else None,
        "kline_rows": kline_hit["n"] if kline_hit else 0,
    }
    today = cn_today()
    merged["days_to_maturity"] = _days_between(today, merged.get("maturity_dt"))
    merged["days_to_convert"] = _days_between(today, merged.get("convert_dt"))
    merged["flags"] = {
        "redeem_announced": bool(merged.get("redeem_dt")),
        "in_convert_period": bool(
            merged.get("convert_dt") and str(merged["convert_dt"])[:10] <= today.isoformat()
            and (not merged.get("delist_date") or str(merged["delist_date"])[:10] > today.isoformat())
        ),
        "discount": (merged.get("premium_rt") or 0) < 0,
        "below_par": (merged.get("price") or 0) < 100,
    }
    return merged


def _days_between(start: date, end: str | None) -> int | None:
    if not end:
        return None
    try:
        target = date.fromisoformat(str(end)[:10])
    except ValueError:
        return None
    return (target - start).days


def bond_kline(code: str, days: int = 400) -> list[dict[str, Any]]:
    """单只转债日线（本库 cb_kline_daily），最近 days 根、按日期升序。"""
    code = str(code).zfill(6)
    with _conn() as conn:
        rows = conn.execute(
            "SELECT trade_date, open, high, low, close, volume FROM cb_kline_daily "
            "WHERE code=? ORDER BY trade_date DESC LIMIT ?",
            (code, max(1, int(days))),
        ).fetchall()
    out = [
        {
            "date": r["trade_date"],
            "open": r["open"],
            "high": r["high"],
            "low": r["low"],
            "close": r["close"],
            "volume": r["volume"],
        }
        for r in rows
        if r["close"] is not None
    ]
    return list(reversed(out))


def bond_intraday(code: str, scale: int = 5) -> dict[str, Any]:
    """单只转债当日分时：新浪分钟线取最近交易日切片，附前收盘（用于涨跌与均价）。"""
    code = str(code).zfill(6)
    raw = fetch_sina_kline(code, datalen=240, scale=scale)
    if not raw:
        return {"code": code, "date": None, "prev_close": None, "rows": [], "note": "分钟线为空（可能已停牌或退市）"}

    last_day = str(raw[-1].get("day") or "")[:10]
    rows: list[dict[str, Any]] = []
    for r in raw:
        d = str(r.get("day") or "")
        if d[:10] != last_day:
            continue
        close = _num(r.get("close"))
        if close is None:
            continue
        open_ = _num(r.get("open"))
        rows.append(
            {
                "datetime": d,
                "open": open_ if open_ is not None else close,
                "high": _num(r.get("high")) or close,
                "low": _num(r.get("low")) or close,
                "close": close,
                "volume": _num(r.get("volume")) or 0.0,
                "amount": _num(r.get("amount")),
            }
        )

    prev_close = None
    with _conn() as conn:
        hit = conn.execute(
            "SELECT close FROM cb_kline_daily WHERE code=? AND trade_date<? ORDER BY trade_date DESC LIMIT 1",
            (code, last_day),
        ).fetchone()
        if hit:
            prev_close = hit["close"]
    return {
        "code": code,
        "date": last_day,
        "prev_close": prev_close,
        "rows": rows,
        "scale": scale,
        "note": "" if rows else "当日无分钟数据",
    }


def _median(vals: list[float | None]) -> float | None:
    xs = sorted(float(v) for v in vals if v is not None)
    if not xs:
        return None
    mid = len(xs) // 2
    return round(xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2, 3)


def health() -> dict[str, Any]:
    with _conn() as conn:
        sources = [dict(x) for x in conn.execute("SELECT * FROM cb_health").fetchall()]
        snap = conn.execute("SELECT MAX(trade_date) AS d, COUNT(*) AS n FROM cb_snapshot").fetchone()
        instruments = conn.execute("SELECT COUNT(*) AS n FROM cb_instruments").fetchone()
        kline = conn.execute("SELECT COUNT(*) AS n, COUNT(DISTINCT code) AS c FROM cb_kline_daily").fetchone()
    return {
        "sources": sources,
        "snapshot": {"trade_date": snap["d"], "rows": snap["n"]},
        "instruments": instruments["n"],
        "kline": {"rows": kline["n"], "codes": kline["c"]},
        "db": str(db_path()),
    }
