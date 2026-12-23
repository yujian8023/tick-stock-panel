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

from app.services.delist_monitor import board_of, is_a_share, price_limit_days
from app.services.financial_sync import get_financial_df

logger = logging.getLogger(__name__)

BACKTEST_VERSION = "v1"
BACKTEST_FILE = "backtest.json"
DEFAULT_SINCE_YEAR = 2024
HORIZONS = (60, 30, 20, 10, 5)
PRICE_LINE = 1.0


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


def _streak_at(closes: list[float], idx: int) -> int:
    n = 0
    for x in reversed(closes[: idx + 1]):
        if x < PRICE_LINE:
            n += 1
        else:
            break
    return n


def _horizon_snapshot(
    closes: list[float],
    dates: list[str],
    horizon: int,
    threshold: int,
) -> dict[str, Any]:
    """锚点前第 ``horizon`` 个交易日的 T01 状态。"""
    idx = len(closes) - 1 - horizon
    if idx < 0:
        return {"horizon": horizon, "available": False}
    close = closes[idx]
    streak = _streak_at(closes, idx)
    if streak >= threshold:
        status = "triggered"
    elif streak > 0:
        status = "critical"
    else:
        status = "none"
    return {
        "horizon": horizon,
        "available": True,
        "date": dates[idx],
        "close": _round(close),
        "below_line": close < PRICE_LINE,
        "streak": streak,
        "remaining": max(0, threshold - streak),
        "status": status,
        "triggered": streak >= threshold,
        "critical": 0 < streak < threshold,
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
) -> dict[str, Any]:
    threshold = price_limit_days(board)
    last_idx = len(closes) - 1
    last_date = dates[last_idx]
    last_streak = _streak_at(closes, last_idx)
    # 只认最后一段连续跌破 1 元：早期跌破后收回的噪声不算“进入高危”。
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

    return {
        "symbol": symbol,
        "name": name,
        "board": board,
        "delist_date": delist_date,
        "last_trade_date": last_date,
        "delist_gap_days": delist_gap_days,
        "rows": len(closes),
        "price_limit_days": threshold,
        "horizons": {
            str(h): _horizon_snapshot(closes, dates, h, threshold) for h in HORIZONS
        },
        "last": _horizon_snapshot(closes, dates, 0, threshold),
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


def _financial_coverage(data_dir: Path, symbols: set[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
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
    return out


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
        f"财务覆盖：利润表 {fin['income']['annual_symbols']}/{n} 只有年报，"
        f"资产负债表 {fin['balance_sheet']['annual_symbols']}/{n} 只有年报，"
        f"历史股本 {fin['shares']['symbols']}/{n}；F01/F03/T02 不具备回放条件。",
        "退市清单没有退市原因。上面的比例是价格路径描述，不是 T01 召回率；"
        "把财务类、重组类退市也算进分母会系统性压低 T01 命中。",
    ]

    rules = [
        {
            "id": "T01",
            "name": "面值退市（连续 20/60 日低于 1 元）",
            "status": "ok",
            "coverage": f"{horizons['60']['n']}/{n}",
            "note": "仅回放价格路径；因缺少退市原因，不能据此计算召回率。",
        },
        {
            "id": "T02",
            "name": "市值退市（连续 20/60 日低于市值红线）",
            "status": "unsupported",
            "coverage": f"{fin['shares']['symbols']}/{n}",
            "note": "退市样本没有历史总股本，无法还原 point-in-time 总市值。",
        },
        {
            "id": "F01",
            "name": "财务组合（亏损 + 营收不达标）",
            "status": "insufficient_data",
            "coverage": f"{fin['income']['annual_symbols']}/{n}",
            "note": "利润表只覆盖当前挂牌标的；退市样本年报不足，无法按公告日回放。",
        },
        {
            "id": "F03",
            "name": "净资产为负",
            "status": "insufficient_data",
            "coverage": f"{fin['balance_sheet']['annual_symbols']}/{n}",
            "note": "资产负债表只覆盖当前挂牌标的；退市样本年报不足，无法按公告日回放。",
        },
    ]

    return {
        "cases_total": n,
        "with_kline": load["symbols"],
        "horizons": horizons,
        "final_below": final_below,
        "final_trigger": final_trigger,
        "delist_gap": gaps,
        "rules": rules,
        "precision": {
            "status": "not_measured",
            "note": "需要全市场触发样本 + 退市原因标注；本轮只做价格路径诊断。",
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
            c["symbol"], c["name"], c["delist_date"], dates, closes, board=c["board"]
        ))

    fin = _financial_coverage(data_dir, symbols)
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
            "退市原因未标注，无法区分面值/财务/重组/主动退市",
            "退市样本历史财务（利润表/资产负债表）覆盖不足",
            "退市样本历史总股本缺失，T02 无法回放",
            "退市整理期起始日未标注，T-N 只能以最后交易日为锚",
        ],
        "gaps": [
            "本结果只做量化预筛复盘，不构成退市结论或投资建议",
            "T01 的 triggered 是交易所规则正式触发，critical 是跌破 1 元但未满连续天数",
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
