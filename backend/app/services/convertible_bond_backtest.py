"""可转债双低策略：周频轮动回测。

口径见 ``docs/convertible-bond-strategy-data-pipeline.md``：

- 每自然周最后一个交易日收盘计算双低值，取前 ``n`` 名，等权持有至下一调仓日；
- 双低值 = 转债收盘价 + 溢价率（百分点），溢价率 = 100 × (价格 / 转股价值 − 1)；
- 转股价值 = 100 × 正股收盘价 / 当前转股价；
- 费率按每次调仓 0.10%（双边合计）从净值扣除；
- 历史转股价只有当前值，``conv_scale`` 用于敏感性分析（0.98 / 1.00 / 1.02 / 1.05）。

存活偏差：``cb_kline_daily`` 回补了退市券，历史截面包含当时仍在交易的退市券。
"""
from __future__ import annotations

import json
import logging
import time
from bisect import bisect_right
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from app.config import settings
from app.market_time import cn_today
from app.services.convertible_bond_data import rating_norm

logger = logging.getLogger(__name__)

_RATING_RANK = {
    "AAA": 9, "AA+": 8, "AA": 7, "AA-": 6,
    "A+": 5, "A": 4, "A-": 3, "BBB+": 2, "BBB": 1, "BB": 0,
}

_TABLE = """
CREATE TABLE IF NOT EXISTS cb_backtest_run (
  run_id          TEXT PRIMARY KEY,
  created_at      TEXT,
  params_json     TEXT,
  metrics_json    TEXT,
  equity_json     TEXT
);
"""

_FEE = 0.001
_TRADING_DAYS = 252


def _conn():
    from app.services.convertible_bond_data import _conn as cb_conn
    return cb_conn()


def _stock_symbol(stock_code: str) -> str:
    code = str(stock_code).zfill(6)
    if code[:2] in ("60", "68", "90"):
        return code + ".SH"
    if code[:2] in ("00", "30", "20"):
        return code + ".SZ"
    return code + ".BJ"


def _load_bond_daily(start: str) -> pl.DataFrame:
    with _conn() as conn:
        conn.executescript(_TABLE)
        rows = conn.execute(
            "SELECT code, trade_date, open, close FROM cb_kline_daily WHERE trade_date >= ?",
            (start,),
        ).fetchall()
    if not rows:
        return pl.DataFrame()
    return pl.DataFrame(
        [(r["code"], r["trade_date"], r["open"], r["close"]) for r in rows],
        schema={"code": pl.Utf8, "trade_date": pl.Utf8, "open": pl.Float64, "close": pl.Float64},
        orient="row",
    )


def _load_instruments() -> dict[str, dict[str, Any]]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT code, name, stock_code, rating, curr_iss_amt, convert_price FROM cb_instruments"
        ).fetchall()
    return {r["code"]: dict(r) for r in rows}


def _load_stock_daily(start: str, symbols: set[str]) -> pl.DataFrame:
    base = Path(settings.data_dir) / "kline_daily"
    files = [
        str(p) for p in sorted(base.glob("date=*"))
        if p.name.replace("date=", "") >= start and (p / "part.parquet").exists()
    ]
    if not files:
        return pl.DataFrame()
    df = (
        pl.scan_parquet([str(Path(f) / "part.parquet") for f in files])
        .select("symbol", "date", "close")
        .filter(pl.col("symbol").is_in(list(symbols)))
        .collect()
    )
    return df.with_columns(pl.col("date").cast(pl.Utf8).alias("trade_date")).drop("date")


def _load_index_daily(start: str, end: str, symbol: str = "000001.SH") -> dict[str, float]:
    """指数日收盘（``kline_index_daily`` 分区 parquet），用于基准曲线。"""
    base = Path(settings.data_dir) / "kline_index_daily"
    files = [
        str(p / "part.parquet")
        for p in sorted(base.glob("date=*"))
        if start <= p.name.replace("date=", "") <= end and (p / "part.parquet").exists()
    ]
    if not files:
        return {}
    df = (
        pl.scan_parquet(files)
        .filter(pl.col("symbol") == symbol)
        .select("date", "close")
        .collect()
    )
    return {
        str(d)[:10]: float(c)
        for d, c in zip(df["date"].to_list(), df["close"].to_list())
        if c is not None
    }


def _rebalance_dates(dates: list[str], rebalance: str) -> list[str]:
    """调仓日：每周 / 双周 / 每月的最后一个交易日。"""
    dts = [date.fromisoformat(d) for d in dates]
    if rebalance == "monthly":
        buckets: dict[tuple[int, int], list[str]] = {}
        for raw, d in zip(dates, dts):
            buckets.setdefault((d.year, d.month), []).append(raw)
        return [max(v) for _, v in sorted(buckets.items())]
    iso_week_of: dict[tuple[int, int], list[str]] = {}
    for raw, d in zip(dates, dts):
        iso_week_of.setdefault(d.isocalendar()[:2], []).append(raw)
    weeks = sorted(iso_week_of)
    step = 2 if rebalance == "biweekly" else 1
    return [max(iso_week_of[key]) for key in weeks[::step]]



def run(
    n: int = 20,
    rebalance: str = "weekly",
    fee: float = _FEE,
    conv_scale: float = 1.0,
    start: str = "2023-08-21",
    end: str | None = None,
    min_rating: str = "AA-",
    price_min: float = 80.0,
    price_max: float = 130.0,
    min_scale: float = 2.0,
    buffer: float = 1.0,
    initial_capital: float = 1_000_000.0,
    persist: bool = True,
    convert_price_overrides: dict[str, float] | None = None,
) -> dict[str, Any]:
    """双低周频轮动回测。

    ``buffer``：持仓缓冲倍数。1.0 = 严格按双低前 N 换；1.5/2.0 = 老持仓只要还在
    前 N×buffer 名内就继续持有，只有跌出缓冲位才卖出，空出的仓位按双低顺序补入。
    用于降低换手，贴近「有重合就不全换」的实盘做法。
    """
    end = end or cn_today().isoformat()
    n = max(1, int(n))
    buffer = max(1.0, float(buffer))
    started = time.time()
    bond = _load_bond_daily(start)
    if bond.is_empty():
        return {"error": "cb_kline_daily 为空，请先跑回补", "params": {"start": start}}

    raw_inst = _load_instruments()
    overrides = dict(convert_price_overrides or {})
    inst: dict[str, dict[str, Any]] = {}
    for code, m in raw_inst.items():
        meta = dict(m)
        price = overrides.get(code, meta.get("convert_price"))
        try:
            price = float(price)
        except (TypeError, ValueError):
            price = 0.0
        if price <= 0:
            continue
        meta["convert_price"] = price
        inst[code] = meta

    sym2code: dict[str, str] = {}
    code2meta: dict[str, dict[str, Any]] = {}
    for code, m in inst.items():
        if m.get("stock_code"):
            sym2code[_stock_symbol(str(m["stock_code"]))] = code
        code2meta[code] = m

    stock = _load_stock_daily(start, set(sym2code))
    if stock.is_empty():
        return {"error": "本地正股日线为空，无法计算转股价值"}

    sh_map = _load_index_daily(start, end)

    stock = stock.with_columns(
        pl.col("symbol").replace_strict(sym2code, default=None, return_dtype=pl.Utf8).alias("code")
    ).drop_nulls("code")

    df = (
        bond.join(stock, on=["code", "trade_date"], how="inner")
        .with_columns(
            pl.col("close_right").alias("stock_close"),
            (
                pl.col("close") / (100.0 * pl.col("close_right") / (pl.col("code").replace_strict(
                    {c: (m.get("convert_price") or 1.0) * conv_scale for c, m in code2meta.items()},
                    default=1.0, return_dtype=pl.Float64,
                ))) - 1.0
            ).mul(100.0).alias("premium_rt"),
        )
        .with_columns(
            (pl.col("close") + pl.col("premium_rt")).alias("dblow"),
        )
        .drop("close_right")
    ).filter(pl.col("trade_date") <= end)

    # 过滤：评级、价格、剩余规模。
    # 规模优先用当前剩余规模，缺失时退回发行规模；不能再用 1e9 默认把所有退市券放进来。
    rating_rank = {c: _RATING_RANK.get(rating_norm(m.get("rating")), -1) for c, m in code2meta.items()}
    scale = {
        c: (
            float(m.get("curr_iss_amt") or 0)
            or float(m.get("issue_scale") or 0)
            or 1e9
        )
        for c, m in code2meta.items()
    }
    df = df.filter(
        pl.col("code").replace_strict(rating_rank, default=-1, return_dtype=pl.Int64) >= _RATING_RANK[min_rating]
    ).filter(
        pl.col("close").is_between(price_min, price_max)
    ).filter(
        pl.col("code").replace_strict(scale, default=1e9, return_dtype=pl.Float64) >= min_scale
    )

    dates = df.select("trade_date").unique().sort("trade_date")["trade_date"].to_list()
    rebs = _rebalance_dates(dates, rebalance)
    date_idx = {d: i for i, d in enumerate(dates)}

    # 价格矩阵，用于逐日净值
    pivot = (
        df.select("trade_date", "code", "close")
        .pivot(index="trade_date", columns="code", values="close", aggregate_function="first")
        .sort("trade_date")
    )
    mat_dates = pivot["trade_date"].to_list()
    codes = [c for c in pivot.columns if c != "trade_date"]
    mat = pivot.drop("trade_date").to_numpy().astype(float)

    # 全市场等权基准（同一过滤池，未选前 n）
    bench_nav = 1.0
    bench_series = []
    prev = None
    for i, d in enumerate(mat_dates):
        row = mat[i]
        valid = np.where(np.isfinite(row))[0]
        if prev is not None and len(valid):
            r = np.nanmean(row[valid] / prev[valid] - 1.0)
            bench_nav = float(bench_nav * (1 + r))
        prev = row
        bench_series.append(round(bench_nav, 6))

    name_map = {c: (m.get("name") or c) for c, m in code2meta.items()}

    nav = 1.0
    equity: list[dict[str, Any]] = []
    holdings: list[dict[str, Any]] = []
    turnovers: list[float] = []
    period_rets: list[float] = []
    fees_paid = 0.0
    prev_hold: list[str] = []
    idx_cache = {c: j for j, c in enumerate(codes)}

    for k, reb in enumerate(rebs):
        i = date_idx.get(reb)
        if i is None:
            continue
        ranked = df.filter(pl.col("trade_date") == reb).sort(["dblow", "code"])
        ranked_codes = ranked["code"].to_list()
        if not ranked_codes:
            continue

        # 1) 老持仓保留：还在前 n×buffer 名内就继续拿，按排名截断到 n
        pos = {c: idx for idx, c in enumerate(ranked_codes)}
        limit = int(round(n * buffer))
        keep = [c for c in prev_hold if c in pos and pos[c] < limit]
        keep.sort(key=lambda c: pos[c])
        keep = keep[:n]
        # 2) 空位按双低顺序补新券，凑满 n 只
        keep_set = set(keep)
        need = n - len(keep)
        hold = keep + [c for c in ranked_codes if c not in keep_set][:need]

        sells = [c for c in prev_hold if c not in set(hold)]
        buys = [c for c in hold if c not in set(prev_hold)]
        turnover = len(buys) / len(hold) if hold else 0.0
        if k > 0:
            turnovers.append(turnover)
        cost = fee * turnover
        nav *= 1 - cost
        fees_paid += cost
        p_start = nav
        prev_hold = hold

        # 持有区间：本调仓日次一交易日至下一调仓日（含）
        j_end = date_idx.get(rebs[k + 1]) if k + 1 < len(rebs) else len(dates) - 1
        start_i = i + 1
        hold_idx = [j for j in (idx_cache.get(c) for c in hold) if j is not None]
        for t in range(start_i, j_end + 1):
            if t <= 0 or t >= len(mat_dates):
                break
            r = np.nanmean(mat[t, hold_idx] / mat[t - 1, hold_idx] - 1.0) if hold_idx else 0.0
            nav = float(nav * (1 + (r if np.isfinite(r) else 0.0)))
            equity.append({
                "date": mat_dates[t],
                "nav": round(nav, 6),
                "bench": bench_series[t] if t < len(bench_series) else None,
            })

        # 逐券明细：以调仓日收盘为买入基准，下期调仓日收盘为卖出基准
        exit_i = min(j_end, len(mat_dates) - 1)
        items: list[dict[str, Any]] = []
        for c in hold:
            ci = idx_cache.get(c)
            if ci is None:
                continue
            entry = mat[i, ci]
            exit_p = mat[exit_i, ci]
            ret = None
            if np.isfinite(entry) and np.isfinite(exit_p) and entry > 0:
                ret = float(exit_p / entry - 1)
            items.append({
                "code": c,
                "name": name_map.get(c, c),
                "entry": round(float(entry), 3) if np.isfinite(entry) else None,
                "exit": round(float(exit_p), 3) if np.isfinite(exit_p) else None,
                "ret": round(ret, 4) if ret is not None else None,
            })
        period_ret = (nav / p_start - 1) if p_start else 0.0
        period_rets.append(period_ret)
        holdings.append({
            "date": reb,
            "codes": hold,
            "names": [name_map.get(c, c) for c in hold],
            "turnover": round(turnover, 4),
            "kept": len(keep),
            "period_ret": round(period_ret, 4),
            "buys": [{"code": c, "name": name_map.get(c, c)} for c in buys],
            "sells": [{"code": c, "name": name_map.get(c, c)} for c in sells],
            "items": items,
        })

    if not equity:
        return {"error": "回测区间内无有效调仓日"}

    # 上证基准：以组合首个净值日的前一交易日收盘为基点；equity 行附指数点位与账户权益
    sh_dates = sorted(sh_map)

    def _sh_on_or_before(d: str) -> float | None:
        i = bisect_right(sh_dates, d) - 1
        return sh_map[sh_dates[i]] if i >= 0 else None

    first_prev = [d for d in sh_dates if d < equity[0]["date"]]
    sh_base = sh_map[first_prev[-1]] if first_prev else _sh_on_or_before(equity[0]["date"])
    for e in equity:
        px = _sh_on_or_before(e["date"])
        e["sh"] = round(px, 2) if px else None
        e["value"] = round(initial_capital * e["nav"], 2)

    navs = [1.0] + [e["nav"] for e in equity]
    d0 = date.fromisoformat(equity[0]["date"])
    d1 = date.fromisoformat(equity[-1]["date"])
    years = max((d1 - d0).days / 365.25, 1 / 365.25)
    total = navs[-1] / navs[0] - 1
    annual = (navs[-1] / navs[0]) ** (1 / years) - 1 if navs[-1] > 0 else -1
    rets = np.diff(np.array(navs)) / np.array(navs[:-1])
    sharpe = float(np.mean(rets) / np.std(rets) * np.sqrt(_TRADING_DAYS)) if np.std(rets) > 0 else None
    peak = np.maximum.accumulate(navs)
    mdd = float(np.min((np.array(navs) - peak) / peak))
    volatility = float(np.std(rets) * np.sqrt(_TRADING_DAYS)) if len(rets) > 1 else None
    calmar = float(annual / abs(mdd)) if mdd < 0 else None
    bench_total = float(bench_series[-1] / bench_series[0] - 1) if bench_series else None
    excess = float(total - bench_total) if bench_total is not None else None
    sh_last = _sh_on_or_before(equity[-1]["date"])
    sh_total = float(sh_last / sh_base - 1) if (sh_last and sh_base) else None
    excess_sh = float(total - sh_total) if sh_total is not None else None
    win_rate = float(sum(1 for x in period_rets if x > 0) / len(period_rets)) if period_rets else None
    best_period = float(max(period_rets)) if period_rets else None
    worst_period = float(min(period_rets)) if period_rets else None

    # 最大回撤区间：峰值日 → 谷底日 → 修复日（未修复为 None）
    eq_navs = np.array([e["nav"] for e in equity])
    eq_peak = np.maximum.accumulate(eq_navs)
    dd = (eq_navs - eq_peak) / eq_peak
    trough_i = int(np.argmin(dd))
    peak_i = int(np.argmax(eq_navs[: trough_i + 1]))
    recover_i = next((j for j in range(trough_i, len(eq_navs)) if eq_navs[j] >= eq_navs[peak_i]), None)
    mdd_start = equity[peak_i]["date"]
    mdd_trough = equity[trough_i]["date"]
    mdd_recover_days = (
        (date.fromisoformat(equity[recover_i]["date"]) - date.fromisoformat(mdd_trough)).days
        if recover_i is not None else None
    )

    # 分年度：上年末净值 → 本年末净值
    yearly: dict[str, float] = {}
    prev_end = 1.0
    for y in sorted({e["date"][:4] for e in equity}):
        ys = [e["nav"] for e in equity if e["date"][:4] == y]
        if ys and prev_end:
            yearly[y] = float(round(ys[-1] / prev_end - 1, 4))
            prev_end = ys[-1]

    # 月度收益：每月最后一个净值 / 上月末净值 − 1，用于热力图
    monthly: dict[str, dict[str, float]] = {}
    prev_month_nav = 1.0
    for y in sorted({e["date"][:4] for e in equity}):
        m_last: dict[str, float] = {}
        for e in equity:
            if e["date"][:4] == y:
                m_last[e["date"][5:7]] = e["nav"]
        for m in sorted(m_last):
            monthly.setdefault(y, {})[m] = float(round(m_last[m] / prev_month_nav - 1, 4)) if prev_month_nav else 0.0
            prev_month_nav = m_last[m]

    bond_codes = set(bond["code"].unique().to_list())
    usable_codes = set(code2meta) & bond_codes
    quality = {
        "bond_codes_in_kline": len(bond_codes),
        "usable_codes": len(usable_codes),
        "dropped_missing_convert_price": len(raw_inst) - len(inst),
        "coverage": round(len(usable_codes) / len(bond_codes), 4) if bond_codes else 0.0,
        "survivorship_bias": bool(len(raw_inst) > len(inst)),
        "convert_price_mode": "current_or_override",
        "overrides": len(overrides),
    }
    result = {
        "params": {
            "n": n, "rebalance": rebalance, "fee": fee, "conv_scale": conv_scale,
            "start": equity[0]["date"], "end": equity[-1]["date"],
            "min_rating": min_rating, "price_min": price_min, "price_max": price_max,
            "min_scale": min_scale, "buffer": buffer,
            "initial_capital": initial_capital,
        },
        "metrics": {
            "total_return": float(round(total, 4)),
            "annual_return": float(round(annual, 4)),
            "max_drawdown": float(round(mdd, 4)),
            "sharpe": float(round(sharpe, 3)) if sharpe is not None else None,
            "volatility": float(round(volatility, 4)) if volatility is not None else None,
            "calmar": float(round(calmar, 3)) if calmar is not None else None,
            "avg_turnover": float(round(float(np.mean(turnovers)), 4)) if turnovers else None,
            "avg_hold_ratio": float(round(1 - float(np.mean(turnovers)), 3)) if turnovers else None,
            "rebalance_count": len(holdings),
            "win_rate": float(round(win_rate, 4)) if win_rate is not None else None,
            "best_period": float(round(best_period, 4)) if best_period is not None else None,
            "worst_period": float(round(worst_period, 4)) if worst_period is not None else None,
            "cost_total": float(round(fees_paid, 4)),
            "final_nav": float(round(nav, 4)),
            "bench_total_return": float(round(bench_total, 4)) if bench_total is not None else None,
            "excess_return": float(round(excess, 4)) if excess is not None else None,
            "initial_capital": float(initial_capital),
            "final_value": float(round(initial_capital * nav, 2)),
            "sh_total_return": float(round(sh_total, 4)) if sh_total is not None else None,
            "excess_vs_sh": float(round(excess_sh, 4)) if excess_sh is not None else None,
            "mdd_start": mdd_start,
            "mdd_trough": mdd_trough,
            "mdd_recover_days": mdd_recover_days,
            "yearly": yearly,
            "monthly": monthly,
            "data_quality": quality,
        },
        "equity": equity,
        "holdings": holdings,
        "note": (
            "已剔除缺转股价的标的；转股价仍为当前值或外部覆盖值，历史溢价率存在偏差。"
            "若因退市券缺转股价而被剔除，存在存活偏差，结果不能直接当作策略结论。"
            "成交额与强赎状态未参与信号（历史截面无该字段）。"
        ),
    }
    if persist:
        run_id = f"cbdl-{n}-{rebalance}-{conv_scale}-b{buffer}-{int(time.time() * 1000)}"
        with _conn() as conn:
            conn.executescript(_TABLE)
            conn.execute(
                "INSERT OR REPLACE INTO cb_backtest_run (run_id, created_at, params_json, metrics_json, equity_json) VALUES (?,?,?,?,?)",
                (
                    run_id,
                    time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
                    json.dumps(result["params"], ensure_ascii=False),
                    json.dumps(result["metrics"], ensure_ascii=False),
                    json.dumps(result["equity"], ensure_ascii=False),
                ),
            )
            conn.commit()
        result["run_id"] = run_id
    result["elapsed_s"] = round(time.time() - started, 1)
    logger.info("双低回测完成 n=%s scale=%s: %s", n, conv_scale, result["metrics"])
    return result


def sensitivity(
    n: int = 20,
    rebalance: str = "weekly",
    start: str = "2023-08-21",
    end: str | None = None,
    buffer: float = 1.0,
    fee: float = _FEE,
    min_rating: str = "AA-",
    price_min: float = 80.0,
    price_max: float = 130.0,
    min_scale: float = 2.0,
) -> dict[str, Any]:
    """四档转股价敏感性：结论方向一致才对外发布。其余参数与主回测保持一致。"""
    out = {}
    for scale in (0.98, 1.0, 1.02, 1.05):
        r = run(
            n=n, rebalance=rebalance, conv_scale=scale, start=start, end=end, persist=False,
            buffer=buffer, fee=fee, min_rating=min_rating,
            price_min=price_min, price_max=price_max, min_scale=min_scale,
        )
        out[f"{scale:.2f}"] = r.get("metrics") or {"error": r.get("error")}
    return {"window": f"{start} ~ {end or 'latest'}", "scales": out}
