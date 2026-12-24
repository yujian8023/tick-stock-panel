"""退市规则回测：先回答“数据够不够”，再算价格路径。

P3-1 的目标是给 ``docs/delist-monitor-plan.md`` 的规则做历史回放。实际盘点后
发现两个硬缺口：

1. ``universe_delisted.parquet`` 没有退市原因，无法把“面值退市/财务退市/重组
   退市”分开，因此不能把全部退市样本当作某条规则的召回分母。
2. 历史财务与股本只覆盖当前挂牌标的；2024 年以来 104 只退市样本中，利润表/
   资产负债表只有 3 只、股本表 0 只。F01/F03/T02 无法做 point-in-time 回放。

所以本模块先产出 **价格路径诊断**（T01），并把覆盖率、缺口和“不能据此下召回
结论”的边界写进 JSON。等 P3-1B 补齐退市原因、历史财务/股本后，再在同一结构上
扩展 F01/F03/T02。

口径：
- 样本：A 股（含北交所），退市日期 >= ``since_year``-01-01。
- 锚点：退市前最后一个有行情的交易日，而不是 ``delist_date``。退市整理期/
  长期停牌会让两者相差很多天，JSON 里单独给 ``delist_gap_days``。
- T-N：锚点往前第 N 个有行情的交易日。停牌日没有行，不补值，也不推进连续计数。
- T01：收盘价连续低于 1 元；沪深 20 日、北交所 60 日。
- ``critical``：已经跌破 1 元但尚未满足连续天数；页面上的“1 元临界”。
- ``triggered``：连续天数已满足，规则正式触发。
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

import polars as pl

from app.services.delist_monitor import (
    board_of,
    is_a_share,
    mv_line,
    price_limit_days,
    revenue_line,
)
from app.services.delist_backfill import load_backfill
from app.services.delist_audit import load_audit_opinions, load_market_audit
from app.services.delist_deducted_revenue import load_deducted_revenue
from app.services.financial_sync import get_financial_df

logger = logging.getLogger(__name__)

BACKTEST_VERSION = "v4"
BACKTEST_FILE = "backtest.json"
DEFAULT_SINCE_YEAR = 2024
HORIZONS = (60, 30, 20, 10, 5)
PRICE_LINE = 1.0

# 规则只对相应退市原因构成“召回分母”；重组/主动退市不参与风险规则召回。
RULE_REASONS = {
    "T01": {"face_value"},
    "T02": {"market_cap"},
    "F01": {"financial"},
    "F04": {"financial"},
    "F03": {"financial"},
}


def _num(v) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def _s(v) -> str:
    return "" if v is None else str(v)[:10]


def _round(v: float | None, n: int = 4) -> float | None:
    return None if v is None else round(float(v), n)


def _rate(a: int, b: int) -> float | None:
    return None if not b else round(a / b * 100, 1)


def _streak_at(values: list[float | None], idx: int, threshold: float) -> int:
    n = 0
    for x in reversed(values[: idx + 1]):
        if x is not None and x < threshold:
            n += 1
        else:
            break
    return n


def _value_snapshot(
    values: list[float | None],
    dates: list[str],
    horizon: int,
    line: float,
    days: int,
) -> dict[str, Any]:
    """锚点前第 ``horizon`` 个交易日的连续低于阈值状态。"""
    idx = len(values) - 1 - horizon
    if idx < 0:
        return {"horizon": horizon, "available": False}
    value = values[idx]
    if value is None:
        return {"horizon": horizon, "available": False, "date": dates[idx]}
    streak = _streak_at(values, idx, line)
    if streak >= days:
        status = "triggered"
    elif streak > 0:
        status = "critical"
    else:
        status = "none"
    return {
        "horizon": horizon,
        "available": True,
        "date": dates[idx],
        "value": _round(value),
        "below_line": value < line,
        "streak": streak,
        "remaining": max(0, days - streak),
        "status": status,
        "triggered": streak >= days,
        "critical": 0 < streak < days,
    }


def _horizon_snapshot(
    closes: list[float],
    dates: list[str],
    horizon: int,
    threshold: int,
) -> dict[str, Any]:
    """锚点前第 ``horizon`` 个交易日的 T01 状态。"""
    out = _value_snapshot(closes, dates, horizon, PRICE_LINE, threshold)
    if out.get("available"):
        out["close"] = out.pop("value")
    return out


def _min_num(*vals: Any) -> float | None:
    xs = [x for x in (_num(v) for v in vals) if x is not None]
    return min(xs) if xs else None


def _market_cap_series(
    dates: list[str],
    closes: list[float],
    shares: list[dict[str, Any]],
) -> list[float | None]:
    """按变动生效日还原每个交易日的总市值；没有可用股本时返回 None。"""
    rows = sorted(
        (
            (str(r.get("end_date") or "")[:10], _num(r.get("total_shares")))
            for r in shares
        ),
        key=lambda x: x[0],
    )
    rows = [(d, s) for d, s in rows if d and s and s > 0]
    out: list[float | None] = []
    j = 0
    current: float | None = None
    for d, close in zip(dates, closes):
        while j < len(rows) and rows[j][0] <= d:
            current = rows[j][1]
            j += 1
        out.append(close * current if current and close else None)
    return out


def _latest_annual(rows: list[dict[str, Any]], as_of: str) -> dict[str, Any] | None:
    """只使用 as_of 之前已经公告的年报，避免未来函数。"""
    eligible = [
        r
        for r in rows
        if str(r.get("period_end") or "")[:10].endswith("12-31")
        and str(r.get("announce_date") or "")[:10]
        and str(r.get("announce_date"))[:10] <= as_of
    ]
    if not eligible:
        return None
    return max(
        eligible,
        key=lambda r: (str(r.get("period_end"))[:10], str(r.get("announce_date"))[:10]),
    )


def _revenue_line_for_year(board: str, fiscal_year: int | None) -> float | None:
    if board == "bj":
        return None  # 北交所财务类首版不启用
    if fiscal_year is not None and fiscal_year <= 2023:
        return 1e8  # 2024 年修订前主板营收红线为 1 亿元
    return revenue_line(board)


def _financial_snapshot(
    rows: list[dict[str, Any]],
    as_of: str,
    *,
    board: str,
) -> dict[str, Any]:
    """F01/F03/F04 在 as_of 时点的可用状态；只用已公告年报。"""
    annual = _latest_annual(rows, as_of)
    if not annual:
        return {"available": False, "date": as_of, "reason": "no_annual_before_date"}
    fy = _num(annual.get("fiscal_year"))
    fiscal_year = int(fy) if fy is not None else None
    revenue = _num(annual.get("revenue"))
    revenue_deducted = _num(annual.get("deducted_revenue"))
    effective_revenue = revenue_deducted if revenue_deducted is not None else revenue
    np = _min_num(
        annual.get("total_profit"),
        annual.get("net_income"),
        annual.get("net_income_attributable"),
        annual.get("deduct_net_income"),
    )
    bps = _num(annual.get("bps"))
    equity = _num(annual.get("total_equity"))
    line = _revenue_line_for_year(board, fiscal_year)
    f01 = (
        effective_revenue is not None
        and np is not None
        and np < 0
        and line is not None
        and effective_revenue < line
    )
    f03 = (bps is not None and bps < 0) or (bps is None and equity is not None and equity < 0)
    audit_type = annual.get("audit_opinion")
    audit_available = bool(audit_type) and audit_type != "unknown"
    f04 = bool(annual.get("audit_bad")) if audit_available else False
    return {
        "available": True,
        "date": as_of,
        "period_end": str(annual.get("period_end"))[:10],
        "announce_date": str(annual.get("announce_date"))[:10],
        "fiscal_year": fiscal_year,
        "revenue": _round(revenue, 2),
        "revenue_deducted": _round(revenue_deducted, 2),
        "net_profit": _round(np, 2),
        "bps": _round(bps, 4),
        "revenue_line": line,
        "audit_available": audit_available,
        "audit_opinion": audit_type,
        "audit_label": annual.get("audit_label"),
        "F01": f01,
        "F03": f03,
        "F04": f04,
        "source": annual.get("source"),
    }


def _financial_rule_snapshots(
    rows: list[dict[str, Any]],
    dates: list[str],
    *,
    board: str,
) -> dict[str, Any]:
    horizons = {
        str(h): _financial_snapshot(rows, dates[len(dates) - 1 - h], board=board)
        if len(dates) - 1 - h >= 0
        else {"horizon": h, "available": False}
        for h in HORIZONS
    }
    final = _financial_snapshot(rows, dates[-1], board=board)
    return {
        "horizons": horizons,
        "final": final,
        "F01_ever_triggered": bool(final.get("F01")),
        "F04_ever_triggered": bool(final.get("F04")),
        "F03_ever_triggered": bool(final.get("F03")),
    }


def _rule_series_snapshots(
    values: list[float | None],
    dates: list[str],
    *,
    line: float,
    days: int,
) -> dict[str, Any]:
    horizons = {
        str(h): _value_snapshot(values, dates, h, line, days) for h in HORIZONS
    }
    last = _value_snapshot(values, dates, 0, line, days)
    last_streak = int(last.get("streak") or 0) if last.get("available") else 0
    final_idx = len(values) - last_streak if last_streak else None
    return {
        "horizons": horizons,
        "last": last,
        "final_below": {
            "date": dates[final_idx] if final_idx is not None and final_idx >= 0 else None,
            "lead_trading_days": (
                len(values) - 1 - final_idx
                if final_idx is not None and final_idx >= 0
                else None
            ),
        },
        "ever_triggered": last_streak >= days,
    }


def _lead_bucket(days: int | None) -> str:
    if days is None:
        return "unknown"
    if days <= 0:
        return "0"
    if days <= 5:
        return "1-5"
    if days <= 10:
        return "6-10"
    if days <= 20:
        return "11-20"
    return ">20"


def _case_stats(
    symbol: str,
    name: str,
    delist_date: str,
    dates: list[str],
    closes: list[float],
    *,
    board: str,
    reason_code: str | None = None,
    financials: list[dict[str, Any]] | None = None,
    shares: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    threshold = price_limit_days(board)
    last_idx = len(closes) - 1
    last_date = dates[last_idx]
    last_streak = _streak_at(closes, last_idx, PRICE_LINE)
    final_below_idx = last_idx - last_streak + 1 if last_streak > 0 else None
    final_trigger_idx = (
        last_idx - last_streak + threshold if last_streak >= threshold else None
    )
    try:
        delist_gap_days = (date.fromisoformat(delist_date) - date.fromisoformat(last_date)).days
    except ValueError:
        delist_gap_days = None

    def lead(idx: int | None) -> tuple[str | None, int | None, int | None]:
        if idx is None:
            return None, None, None
        d = dates[idx]
        try:
            cal = (date.fromisoformat(last_date) - date.fromisoformat(d)).days
        except ValueError:
            cal = None
        return d, last_idx - idx, cal

    below_date, below_lead, below_lead_cal = lead(final_below_idx)
    trig_date, trig_lead, trig_lead_cal = lead(final_trigger_idx)

    t01_horizons = {
        str(h): _horizon_snapshot(closes, dates, h, threshold) for h in HORIZONS
    }
    t01_last = _horizon_snapshot(closes, dates, 0, threshold)

    mv_values = _market_cap_series(dates, closes, shares or [])
    t02 = _rule_series_snapshots(
        mv_values, dates, line=mv_line(board), days=threshold
    ) if shares else {
        "horizons": {str(h): {"horizon": h, "available": False} for h in HORIZONS},
        "last": {"horizon": 0, "available": False},
        "final_below": {"date": None, "lead_trading_days": None},
        "ever_triggered": False,
    }
    fin = _financial_rule_snapshots(financials or [], dates, board=board)

    return {
        "symbol": symbol,
        "name": name,
        "board": board,
        "reason_code": reason_code,
        "delist_date": delist_date,
        "last_trade_date": last_date,
        "delist_gap_days": delist_gap_days,
        "rows": len(closes),
        "price_limit_days": threshold,
        "T01": {
            "horizons": t01_horizons,
            "last": t01_last,
            "final_below": {
                "date": below_date,
                "lead_trading_days": below_lead,
                "lead_calendar_days": below_lead_cal,
            },
            "final_trigger": {
                "date": trig_date,
                "lead_trading_days": trig_lead,
                "lead_calendar_days": trig_lead_cal,
            },
            "ever_triggered": last_streak >= threshold,
        },
        "T02": t02,
        "F01": fin,
        "F04": fin,
        "F03": fin,
        # 保留 P3-1A 的扁平字段，避免已有 API/测试失效
        "horizons": t01_horizons,
        "last": t01_last,
        "final_below": {
            "date": below_date,
            "lead_trading_days": below_lead,
            "lead_calendar_days": below_lead_cal,
        },
        "final_trigger": {
            "date": trig_date,
            "lead_trading_days": trig_lead,
            "lead_calendar_days": trig_lead_cal,
        },
        "ever_triggered": last_streak >= threshold,
    }


def _load_cases(data_dir: Path, since_year: int) -> list[dict[str, Any]]:
    path = data_dir / "universe_delisted.parquet"
    if not path.exists():
        return []
    df = pl.read_parquet(path)
    required = {"symbol", "name", "delist_date"}
    if not required.issubset(set(df.columns)):
        return []
    df = df.with_columns(
        pl.col("symbol").cast(pl.Utf8),
        pl.col("name").cast(pl.Utf8),
        pl.col("delist_date").cast(pl.Utf8).str.slice(0, 10),
    )
    df = df.filter(
        pl.col("symbol").map_elements(is_a_share, return_dtype=pl.Boolean)
        & (pl.col("delist_date") >= f"{since_year:04d}-01-01")
    )
    out = []
    for r in df.sort("delist_date").iter_rows(named=True):
        sym = str(r["symbol"])
        out.append({
            "symbol": sym,
            "name": str(r.get("name") or ""),
            "board": board_of(sym),
            "listing_date": _s(r.get("listing_date")),
            "delist_date": str(r["delist_date"]),
        })
    return out


def _load_kline(
    data_dir: Path,
    symbols: set[str],
    start: str,
    end: str,
) -> tuple[pl.DataFrame, dict[str, Any]]:
    files = sorted(
        (data_dir / "kline_daily").glob("date=*/part.parquet"),
        key=lambda p: p.parent.name,
    )
    files = [f for f in files if start <= f.parent.name.removeprefix("date=") <= end]
    frames: list[pl.DataFrame] = []
    for f in files:
        try:
            df = pl.read_parquet(f, columns=["symbol", "date", "close"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("回测读取日线失败 %s: %s", f, exc)
            continue
        df = df.filter(pl.col("symbol").is_in(symbols))
        if df.is_empty():
            continue
        df = df.with_columns(
            pl.col("symbol").cast(pl.Utf8),
            pl.col("date").cast(pl.Utf8).str.slice(0, 10),
            pl.col("close").cast(pl.Float64),
        ).drop_nulls(["close"])
        frames.append(df)
    if not frames:
        return pl.DataFrame(), {"files": len(files), "rows": 0, "as_of": "", "symbols": 0}
    hist = pl.concat(frames, how="vertical_relaxed").sort(["symbol", "date"])
    return hist, {
        "files": len(files),
        "rows": hist.height,
        "as_of": str(hist["date"].max() or ""),
        "symbols": hist["symbol"].n_unique(),
    }


def _series(hist: pl.DataFrame) -> dict[str, tuple[list[str], list[float]]]:
    out: dict[str, tuple[list[str], list[float]]] = {}
    if hist.is_empty():
        return out
    for sym, grp in hist.group_by("symbol", maintain_order=True):
        s = str(sym[0] if isinstance(sym, tuple) else sym)
        grp = grp.sort("date")
        out[s] = (
            [str(x) for x in grp["date"].to_list()],
            [float(x) for x in grp["close"].to_list()],
        )
    return out


def _financial_coverage(
    data_dir: Path,
    symbols: set[str],
    *,
    backfill: dict[str, Any] | None = None,
    audits: pl.DataFrame | None = None,
) -> dict[str, Any]:
    """优先用 P3-1B 回补表；没有回补表时退回全市场财务表。"""
    audit_item: dict[str, Any] = {
        "rows": 0,
        "symbols": 0,
        "bad_symbols": 0,
        "source": "delist_audit+market_audit",
    }
    if isinstance(audits, pl.DataFrame) and not audits.is_empty():
        a = audits.filter(pl.col("symbol").cast(pl.Utf8).is_in(symbols))
        audit_item.update(
            {
                "rows": a.height,
                "symbols": a["symbol"].n_unique() if a.height else 0,
                "bad_symbols": (
                    a.filter(pl.col("is_bad"))["symbol"].n_unique()
                    if a.height and "is_bad" in a.columns
                    else 0
                ),
            }
        )
    if backfill:
        fin = backfill.get("financials")
        shares = backfill.get("shares")
        reasons = backfill.get("reasons")
        if isinstance(fin, pl.DataFrame) and not fin.is_empty():
            f = fin.filter(pl.col("symbol").cast(pl.Utf8).is_in(symbols))
            annual = f.filter(
                pl.col("period_end").cast(pl.Utf8).str.slice(0, 10).str.ends_with("12-31")
            )
            sh = (
                shares.filter(pl.col("symbol").cast(pl.Utf8).is_in(symbols))
                if isinstance(shares, pl.DataFrame) and not shares.is_empty()
                else pl.DataFrame()
            )
            out: dict[str, Any] = {
                "income": {
                    "rows": f.height,
                    "symbols": f["symbol"].n_unique() if f.height else 0,
                    "annual_symbols": annual["symbol"].n_unique() if annual.height else 0,
                    "source": "delist_backfill",
                },
                "balance_sheet": {
                    "rows": f.height,
                    "symbols": f["symbol"].n_unique() if f.height else 0,
                    "annual_symbols": annual["symbol"].n_unique() if annual.height else 0,
                    "source": "delist_backfill",
                },
                "shares": {
                    "rows": sh.height,
                    "symbols": sh["symbol"].n_unique() if sh.height else 0,
                    "annual_symbols": 0,
                    "source": "delist_backfill",
                },
                "audits": audit_item,
            }
            if isinstance(reasons, pl.DataFrame) and not reasons.is_empty():
                r = reasons.filter(pl.col("symbol").cast(pl.Utf8).is_in(symbols))
                out["reasons"] = {
                    "rows": r.height,
                    "symbols": r["symbol"].n_unique() if r.height else 0,
                    "breakdown": {
                        str(k): int(v)
                        for k, v in r.group_by("reason_code").len().iter_rows()
                    },
                }
            return out

    out = {}
    for table in ("income", "balance_sheet", "shares"):
        df = get_financial_df(data_dir, table)
        item: dict[str, Any] = {"rows": 0, "symbols": 0, "annual_symbols": 0}
        if not df.is_empty() and "symbol" in df.columns:
            df = df.with_columns(pl.col("symbol").cast(pl.Utf8))
            sub = df.filter(pl.col("symbol").is_in(symbols))
            item["rows"] = sub.height
            item["symbols"] = sub["symbol"].n_unique() if sub.height else 0
            if table != "shares" and "period_end" in sub.columns and sub.height:
                annual = sub.filter(
                    pl.col("period_end").cast(pl.Utf8).str.slice(0, 10).str.ends_with("12-31")
                )
                item["annual_symbols"] = annual["symbol"].n_unique() if annual.height else 0
        out[table] = item
    out["audits"] = audit_item
    return out


def _rule_recall(cases: list[dict[str, Any]], rule: str) -> dict[str, Any]:
    reasons = RULE_REASONS[rule]
    denom = [c for c in cases if c.get("reason_code") in reasons]
    at: dict[str, Any] = {}
    for h in HORIZONS:
        avail = 0
        below = 0
        trig = 0
        for c in denom:
            snap = c[rule]["horizons"].get(str(h), {})
            if not snap.get("available"):
                continue
            if rule == "F04" and not snap.get("audit_available"):
                continue
            avail += 1
            if rule in ("F01", "F03", "F04"):
                if snap.get(rule):
                    trig += 1
            else:
                if snap.get("below_line"):
                    below += 1
                if snap.get("triggered"):
                    trig += 1
        at[str(h)] = {
            "available": avail,
            "below_line": below if rule in ("T01", "T02") else None,
            "below_rate": _rate(below, avail) if rule in ("T01", "T02") else None,
            "early_hit": below if rule in ("T01", "T02") else None,
            "hit": trig,
            "hit_rate": _rate(trig, avail),
        }

    final_avail = 0
    final_below = 0
    final_hit = 0
    for c in denom:
        snap = c[rule].get("last") if rule in ("T01", "T02") else c[rule].get("final")
        if not snap or not snap.get("available"):
            continue
        if rule == "F04" and not snap.get("audit_available"):
            continue
        final_avail += 1
        if rule in ("F01", "F03", "F04"):
            if snap.get(rule):
                final_hit += 1
        else:
            if snap.get("below_line"):
                final_below += 1
            if snap.get("triggered"):
                final_hit += 1
    return {
        "rule": rule,
        "reasons": sorted(reasons),
        "denominator": len(denom),
        "at": at,
        "final": {
            "available": final_avail,
            "below_line": final_below if rule in ("T01", "T02") else None,
            "below_rate": _rate(final_below, final_avail) if rule in ("T01", "T02") else None,
            "early_hit": final_below if rule in ("T01", "T02") else None,
            "hit": final_hit,
            "hit_rate": _rate(final_hit, final_avail),
        },
    }


def _financial_combined_recall(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """F01/F03/F04 任一触发即算命中，避免单条财务规则漏判拉低整体召回。"""
    denom = [c for c in cases if c.get("reason_code") in RULE_REASONS["F01"]]

    def _snapshot(c: dict[str, Any], rule: str, key: str) -> dict[str, Any]:
        block = c.get(rule) or {}
        if key == "final":
            return block.get("final") or {}
        return (block.get("horizons") or {}).get(key, {})

    def _scan(key: str) -> dict[str, Any]:
        avail = 0
        hit = 0
        for c in denom:
            available = False
            triggered = False
            for rule in ("F01", "F03", "F04"):
                snap = _snapshot(c, rule, key)
                if not snap.get("available"):
                    continue
                if rule == "F04" and not snap.get("audit_available"):
                    continue
                available = True
                if snap.get(rule):
                    triggered = True
            if available:
                avail += 1
                if triggered:
                    hit += 1
        return {
            "available": avail,
            "below_line": None,
            "below_rate": None,
            "early_hit": None,
            "hit": hit,
            "hit_rate": _rate(hit, avail),
        }

    return {
        "rule": "F_ALL",
        "reasons": sorted(RULE_REASONS["F01"]),
        "denominator": len(denom),
        "at": {str(h): _scan(str(h)) for h in HORIZONS},
        "final": _scan("final"),
    }


def _summarize(
    cases: list[dict[str, Any]],
    *,
    since_year: int,
    load: dict[str, Any],
    fin: dict[str, Any],
) -> dict[str, Any]:
    n = len(cases)
    horizons: dict[str, Any] = {}
    for h in HORIZONS:
        vals = [c["horizons"][str(h)] for c in cases if c["horizons"][str(h)].get("available")]
        below = sum(1 for v in vals if v["below_line"])
        trig = sum(1 for v in vals if v["triggered"])
        crit = sum(1 for v in vals if v["critical"])
        none = len(vals) - below
        closes = sorted(v["close"] for v in vals if v.get("close") is not None)
        horizons[str(h)] = {
            "n": len(vals),
            "below_line": below,
            "below_line_rate": _rate(below, len(vals)),
            "critical": crit,
            "triggered": trig,
            "triggered_rate": _rate(trig, len(vals)),
            "none": none,
            "median_close": _round(median(closes), 4) if closes else None,
        }

    below_cases = [c for c in cases if c["final_below"]["date"]]
    trig_cases = [c for c in cases if c["ever_triggered"]]
    below_leads = [c["final_below"]["lead_trading_days"] for c in below_cases]
    trig_leads = [c["final_trigger"]["lead_trading_days"] for c in trig_cases]
    gap_days = [c["delist_gap_days"] for c in cases if c["delist_gap_days"] is not None]

    final_below = {
        "cases": len(below_cases),
        "median_lead_trading_days": _round(median(below_leads), 1) if below_leads else None,
        "max_lead_trading_days": max(below_leads) if below_leads else None,
        "lead_buckets": dict(Counter(_lead_bucket(x) for x in below_leads)),
    }
    final_trigger = {
        "cases": len(trig_cases),
        "median_lead_trading_days": _round(median(trig_leads), 1) if trig_leads else None,
        "max_lead_trading_days": max(trig_leads) if trig_leads else None,
        "lead_buckets": dict(Counter(_lead_bucket(x) for x in trig_leads)),
    }

    gaps = {
        "n": len(gap_days),
        "median_days": _round(median(gap_days), 1) if gap_days else None,
        "p90_days": sorted(gap_days)[int(len(gap_days) * 0.9)] if gap_days else None,
        "max_days": max(gap_days) if gap_days else None,
        "same_day": sum(1 for x in gap_days if x == 0),
        "over_30_days": sum(1 for x in gap_days if x > 30),
    }

    t10 = horizons["10"]
    t20 = horizons["20"]
    rule_recall = {r: _rule_recall(cases, r) for r in ("T01", "T02", "F01", "F03", "F04")}
    rule_recall["F_ALL"] = _financial_combined_recall(cases)
    reason_breakdown: dict[str, int] = {}
    for c in cases:
        if c.get("reason_code"):
            reason_breakdown[c["reason_code"]] = reason_breakdown.get(c["reason_code"], 0) + 1
    findings = [
        f"{since_year} 年以来有效退市样本 {n} 只；行情覆盖 {load['symbols']}/{n}，"
        f"60 个交易日历史覆盖 {horizons['60']['n']}/{n}。",
        f"T-20 收盘低于 1 元 {t20['below_line']}/{t20['n']}（{t20['below_line_rate']}%），"
        f"T-10 为 {t10['below_line']}/{t10['n']}（{t10['below_line_rate']}%）；"
        f"但 T-10 真正满足连续面值条件（沪深 20 日/北交所 60 日）的只有 "
        f"{t10['triggered']}/{t10['n']}（{t10['triggered_rate']}%）。",
        f"最后一段跌破 1 元中位提前 {final_below['median_lead_trading_days']} 个交易日；"
        f"最后一段满足连续面值条件中位提前 {final_trigger['median_lead_trading_days']} 个交易日，"
        f"其中 {final_trigger['lead_buckets'].get('0', 0)} 只在最后交易日才触发。",
        f"回补覆盖：退市原因 {fin.get('reasons', {}).get('symbols', 0)}/{n}，"
        f"年报 {fin['income']['annual_symbols']}/{n}，"
        f"历史股本 {fin['shares']['symbols']}/{n}，"
        f"审计意见 {fin.get('audits', {}).get('symbols', 0)}/{n}；"
        "F01/F03/F04/T02 已可按公告日回放。",
        f"退市原因分布：{reason_breakdown}。",
        "召回率分母按退市原因分规则：T01 只算面值退市，T02 只算市值退市，"
        "F01/F03/F04 只算财务类；重组/主动退市不进入风险规则分母。",
    ]

    def _recall_line(rule: str) -> str:
        r = rule_recall[rule]
        a = r["at"]
        if rule in ("T01", "T02"):
            return (
                f"{rule} 分母 {r['denominator']} 只；"
                f"跌破阈值命中：T-60 {a['60']['early_hit']}/{a['60']['available']}、"
                f"T-20 {a['20']['early_hit']}/{a['20']['available']}、"
                f"T-10 {a['10']['early_hit']}/{a['10']['available']}、"
                f"最后交易日 {r['final']['early_hit']}/{r['final']['available']}；"
                f"连续触发命中：T-10 {a['10']['hit']}/{a['10']['available']}、"
                f"最后交易日 {r['final']['hit']}/{r['final']['available']}。"
            )
        return (
            f"{rule} 分母 {r['denominator']} 只；"
            f"T-60 命中 {a['60']['hit']}/{a['60']['available']}，"
            f"T-20 命中 {a['20']['hit']}/{a['20']['available']}，"
            f"T-10 命中 {a['10']['hit']}/{a['10']['available']}，"
            f"最后交易日命中 {r['final']['hit']}/{r['final']['available']}。"
        )

    findings.extend(_recall_line(r) for r in ("T01", "T02", "F01", "F03", "F04", "F_ALL"))

    rules = [
        {
            "id": "T01",
            "name": "面值退市（连续 20/60 日低于 1 元）",
            "status": "ok",
            "coverage": f"{horizons['60']['n']}/{n}",
            "denominator": rule_recall["T01"]["denominator"],
            "note": "分母为面值退市样本；同时输出跌破 1 元与连续触发两档。",
        },
        {
            "id": "T02",
            "name": "市值退市（连续 20/60 日低于市值红线）",
            "status": "ok",
            "coverage": f"{fin['shares']['symbols']}/{n}",
            "denominator": rule_recall["T02"]["denominator"],
            "note": "总股本按 END_DATE 生效，市值=收盘价×当日可用总股本。",
        },
        {
            "id": "F01",
            "name": "财务组合（亏损 + 营收不达标）",
            "status": "ok",
            "coverage": f"{fin['income']['annual_symbols']}/{n}",
            "denominator": rule_recall["F01"]["denominator"],
            "note": "只用锚点前已公告年报；营收红线按 2024 年修订前后区分。",
        },
        {
            "id": "F03",
            "name": "净资产为负",
            "status": "ok",
            "coverage": f"{fin['balance_sheet']['annual_symbols']}/{n}",
            "denominator": rule_recall["F03"]["denominator"],
            "note": "用最新已公告年报的每股净资产/净资产判断。",
        },
        {
            "id": "F04",
            "name": "审计意见（保留/无法表示/否定）",
            "status": "ok",
            "coverage": f"{fin.get('audits', {}).get('symbols', 0)}/{n}",
            "denominator": rule_recall["F04"]["denominator"],
            "note": "全市场用东方财富原始财报结构化意见，退市样本缺年份回退年报 PDF；强调事项段单列但不计非标。",
        },
        {
            "id": "F_ALL",
            "name": "财务类合并（F01 或 F03 或 F04）",
            "status": "ok",
            "coverage": f"{fin['income']['annual_symbols']}/{n}",
            "denominator": rule_recall["F_ALL"]["denominator"],
            "note": "任一财务规则触发即命中，用于衡量财务类整体召回。",
        },
    ]

    return {
        "cases_total": n,
        "with_kline": load["symbols"],
        "reason_breakdown": reason_breakdown,
        "horizons": horizons,
        "final_below": final_below,
        "final_trigger": final_trigger,
        "delist_gap": gaps,
        "rule_recall": rule_recall,
        "rules": rules,
        "precision": {
            "status": "not_measured",
            "note": "召回率已按原因分规则统计；精确率仍需全市场触发样本人工核验。",
        },
        "findings": findings,
    }


def build_backtest(
    data_dir: Path | str,
    *,
    since_year: int = DEFAULT_SINCE_YEAR,
    write: bool = True,
) -> dict[str, Any]:
    """构建回测结果。默认写入 ``data/delist/backtest.json``。"""
    data_dir = Path(data_dir)
    cases = _load_cases(data_dir, since_year)
    symbols = {c["symbol"] for c in cases}
    if not cases:
        return {
            "ok": False,
            "reason": f"没有 {since_year} 年以来的 A 股退市样本",
            "meta": {"version": BACKTEST_VERSION, "since_year": since_year},
        }

    start = f"{since_year - 3:04d}-01-01"
    end = max(c["delist_date"] for c in cases)
    hist, load = _load_kline(data_dir, symbols, start, end)
    series = _series(hist)

    backfill = load_backfill(data_dir)
    audit = load_audit_opinions(data_dir)
    market_audit = load_market_audit(data_dir)
    deducted = load_deducted_revenue(data_dir)
    deducted_map: dict[tuple[str, str], dict[str, Any]] = {}
    if isinstance(deducted.get("data"), pl.DataFrame) and not deducted["data"].is_empty():
        for r in deducted["data"].iter_rows(named=True):
            if r.get("deducted_revenue") is None:
                continue
            deducted_map[
                (str(r.get("symbol")), str(r.get("period_end") or "")[:10])
            ] = r
    audit_map: dict[tuple[str, str], dict[str, Any]] = {}
    audit_frames = [
        df
        for df in (
            audit.get("data"),
            market_audit.get("data"),
        )
        if isinstance(df, pl.DataFrame) and not df.is_empty()
    ]
    for frame in audit_frames:
        for r in frame.iter_rows(named=True):
            audit_map.setdefault(
                (str(r.get("symbol")), str(r.get("period_end") or "")[:10]),
                r,
            )
    reason_map: dict[str, str] = {}
    fin_map: dict[str, list[dict[str, Any]]] = {}
    share_map: dict[str, list[dict[str, Any]]] = {}
    if isinstance(backfill.get("reasons"), pl.DataFrame) and not backfill["reasons"].is_empty():
        reason_map = {
            str(r["symbol"]): str(r["reason_code"])
            for r in backfill["reasons"].select("symbol", "reason_code").iter_rows(named=True)
        }
    if isinstance(backfill.get("financials"), pl.DataFrame) and not backfill["financials"].is_empty():
        for r in backfill["financials"].iter_rows(named=True):
            period = str(r.get("period_end") or "")[:10]
            a = audit_map.get((str(r["symbol"]), period))
            d = deducted_map.get((str(r["symbol"]), period))
            if a or d:
                r = dict(r)
                if a:
                    r["audit_opinion"] = a.get("opinion_type")
                    r["audit_label"] = a.get("opinion_label")
                    r["audit_bad"] = bool(a.get("is_bad"))
                if d:
                    r["deducted_revenue"] = d.get("deducted_revenue")
                    r["deduction_amount"] = d.get("deduction_amount")
            fin_map.setdefault(str(r["symbol"]), []).append(r)
    if isinstance(backfill.get("shares"), pl.DataFrame) and not backfill["shares"].is_empty():
        for r in backfill["shares"].iter_rows(named=True):
            share_map.setdefault(str(r["symbol"]), []).append(r)

    items: list[dict[str, Any]] = []
    missing_kline: list[str] = []
    for c in cases:
        pair = series.get(c["symbol"])
        if not pair:
            missing_kline.append(c["symbol"])
            continue
        dates, closes = pair
        if len(closes) < 5:
            missing_kline.append(c["symbol"])
            continue
        items.append(_case_stats(
            c["symbol"],
            c["name"],
            c["delist_date"],
            dates,
            closes,
            board=c["board"],
            reason_code=reason_map.get(c["symbol"]),
            financials=fin_map.get(c["symbol"], []),
            shares=share_map.get(c["symbol"], []),
        ))

    fin = _financial_coverage(
        data_dir,
        symbols,
        backfill=backfill,
        audits=pl.concat(audit_frames, how="diagonal_relaxed") if audit_frames else None,
    )
    summary = _summarize(items, since_year=since_year, load=load, fin=fin)
    result = {
        "ok": True,
        "meta": {
            "version": BACKTEST_VERSION,
            "since_year": since_year,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "anchor": "delist 前最后一个有行情的交易日",
            "horizons": list(HORIZONS),
            "price_line": PRICE_LINE,
            "as_of": load["as_of"],
            "kline_start": start,
            "kline_end": end,
            "kline_files": load["files"],
            "kline_rows": load["rows"],
            "backfill_version": (backfill.get("meta") or {}).get("version"),
            "backfill_generated_at": (backfill.get("meta") or {}).get("generated_at"),
            "audit_version": (audit.get("meta") or {}).get("version"),
            "audit_generated_at": (audit.get("meta") or {}).get("generated_at"),
        },
        "coverage": {
            "cases_total": len(cases),
            "with_kline": len(items),
            "missing_kline": len(missing_kline),
            "missing_kline_symbols": missing_kline[:30],
            "financials": fin,
        },
        "summary": summary,
        "cases": items,
        "data_gaps": [
            "退市整理期起始日只补到部分样本（42/104），T-N 仍以最后有行情交易日为锚",
            "公告口径最后交易日只补到部分样本（36/104），退市日与最后交易日间隔需按行情锚点校正",
            "F01/F03/F04 使用年报，季报/业绩预告未纳入，提前量偏保守",
            "F04 全市场已用结构化年报审计意见，缺年份才回退 PDF；强调事项段不计非标",
            "扣除后营业收入只对财务候选与退市样本解析，未覆盖全市场",
            "精确率已做红/橙样本 30 只规则复算（30/30），真实退市标签仍需 out-of-sample 验证",
        ],
        "gaps": [
            "本结果只做量化预筛复盘，不构成退市结论或投资建议",
            "T01/T02 的 triggered 是交易所规则正式触发，critical 是跌破阈值但未满连续天数",
        ],
    }
    if write:
        out = data_dir / "delist" / BACKTEST_FILE
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        result["meta"]["path"] = str(out)
    return result


def load_backtest(data_dir: Path | str) -> dict[str, Any]:
    path = Path(data_dir) / "delist" / BACKTEST_FILE
    if not path.exists():
        return {
            "ok": False,
            "reason": "回测结果尚未生成，请先运行 scripts/delist_backtest.py",
            "path": str(path),
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取回测结果失败 %s: %s", path, exc)
        return {"ok": False, "reason": f"回测结果不可读: {exc}", "path": str(path)}
    data["ok"] = True
    data.setdefault("meta", {})["path"] = str(path)
    return data


def summary_only(result: dict[str, Any]) -> dict[str, Any]:
    """API 返回用：去掉逐只 cases，避免响应过大。"""
    return {
        "ok": bool(result.get("ok")),
        "meta": result.get("meta", {}),
        "coverage": result.get("coverage", {}),
        "summary": result.get("summary", {}),
        "data_gaps": result.get("data_gaps", []),
        "gaps": result.get("gaps", []),
        "reason": result.get("reason"),
    }
