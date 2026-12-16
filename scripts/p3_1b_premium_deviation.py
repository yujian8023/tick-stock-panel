"""P3-1b 转股溢价偏离事件研究。

在容器内运行：

    docker cp scripts/p3_1b_premium_deviation.py tsp:/tmp/
    docker exec -e DATA_DIR=/app/data -e PYTHONPATH=/app/backend tsp \
        /app/.venv/bin/python /tmp/p3_1b_premium_deviation.py \
        --start 2023-08-21 --end 2026-12-16 --out /tmp/p3_1b_premium_deviation.json

口径：

- 转股价值 = 100 × 正股收盘价 / 当日生效转股价；历史转股价按生效日 as-of 取，
  不允许用当前转股价回填。
- 溢价率 = 转债收盘价 / 转股价值 - 1。
- 偏离度 = 当日同价格分桶内溢价率的稳健 z 分数：
  ``z = (premium - median) / (1.4826 × MAD)``；分桶按转债价格 70-90、90-110、
  110-130、130-150 划分，每桶至少 10 只。
- 事件 = z ≤ 阈值（默认 -1.5），同一券 20 个交易日内只取第一次，避免重叠。
- 收益 = T+1 收盘买入、持有 h 个交易日到 T+1+h 收盘；超额 = 事件收益 -
  当日可交易池等权收益。交易成本按双边 0.1% 扣除，同时保留毛收益。
- 样本内 2023-08-21 ~ 2025-12-31，样本外 2026-01-01 ~ 2026-12-16。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import settings  # noqa: E402
from app.services import convertible_bond_backtest as bt  # noqa: E402

HORIZONS = (5, 10, 20)
THRESHOLDS = (-1.0, -1.5, -2.0)
BUCKETS = ((70.0, 90.0), (90.0, 110.0), (110.0, 130.0), (130.0, 150.0))
MIN_BUCKET_N = 10
MIN_AMOUNT = 5_000_000.0
DEFAULT_COST = 0.001  # 双边 0.1%


def _db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


def _load_panel(start: str, end: str) -> pl.DataFrame:
    """拼接转债日线、正股日线、历史转股价，返回含溢价率的逐日面板。"""
    inst = bt._load_instruments()
    bond = bt._load_bond_daily(start)
    with sqlite3.connect(_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        volume = pl.DataFrame(
            [dict(r) for r in conn.execute(
                "SELECT code, trade_date, volume FROM cb_kline_daily WHERE trade_date >= ?",
                (start,),
            )]
        )
        hist = pl.DataFrame(
            [dict(r) for r in conn.execute(
                "SELECT bond_code, effective_date, price_after "
                "FROM cb_conv_price_history WHERE price_after > 0"
            )]
        )
    if bond.is_empty() or hist.is_empty():
        raise RuntimeError("转债日线或历史转股价为空")

    bond = bond.join(volume, on=["code", "trade_date"], how="left")

    mapping = pl.DataFrame(
        [
            {"code": code, "symbol": bt._stock_symbol(row["stock_code"])}
            for code, row in inst.items()
            if row.get("stock_code")
        ],
        schema={"code": pl.Utf8, "symbol": pl.Utf8},
        orient="row",
    )
    symbols = set(mapping["symbol"].to_list())
    stock = bt._load_stock_daily(start, symbols)
    if stock.is_empty():
        raise RuntimeError("正股日线为空")

    bond = (
        bond.join(mapping, on="code", how="left")
        .join(stock, on=["symbol", "trade_date"], how="left", suffix="_stock")
    )
    hist = (
        hist.with_columns(
            pl.col("bond_code").alias("code"),
            pl.col("effective_date").str.strptime(pl.Date, "%Y-%m-%d"),
            pl.col("price_after").cast(pl.Float64),
        )
        .select("code", "effective_date", "price_after")
        .sort(["code", "effective_date"])
    )
    bond = (
        bond.with_columns(pl.col("trade_date").str.strptime(pl.Date, "%Y-%m-%d").alias("td"))
        .sort(["code", "td"])
        .join_asof(
            hist,
            left_on="td",
            right_on="effective_date",
            by="code",
            strategy="backward",
        )
    )
    bond = bond.with_columns(
        (100.0 * pl.col("close_stock") / pl.col("price_after")).alias("conv_value"),
        (pl.col("volume") * pl.col("close")).alias("amount"),
    )
    bond = bond.with_columns((pl.col("close") / pl.col("conv_value") - 1.0).alias("premium"))
    # 交易日历序号，用于同一券按交易日做事件冷却
    calendar = (
        bond.select("td").unique().sort("td").with_columns(pl.int_range(pl.len()).alias("tidx"))
    )
    bond = bond.join(calendar, on="td", how="left")
    bond = bond.filter(
        pl.col("td").is_between(pl.lit(date.fromisoformat(start)), pl.lit(date.fromisoformat(end)))
    )
    return bond.sort(["code", "td"])


def _eligible(panel: pl.DataFrame) -> pl.DataFrame:
    """可交易池与偏离度。"""
    panel = panel.filter(
        pl.col("premium").is_not_null()
        & pl.col("close_stock").is_not_null()
        & pl.col("price_after").is_not_null()
        & pl.col("premium").is_between(-0.20, 1.20)
        & pl.col("close").is_between(70.0, 150.0)
        & (pl.col("amount") >= MIN_AMOUNT)
    )
    # 上市后至少 20 个交易日，避免新券首日异常
    panel = panel.with_columns(pl.int_range(pl.len()).over("code").alias("seq"))
    panel = panel.filter(pl.col("seq") >= 20)
    panel = panel.with_columns(
        pl.when(pl.col("close") < 90.0).then(0)
        .when(pl.col("close") < 110.0).then(1)
        .when(pl.col("close") < 130.0).then(2)
        .otherwise(3)
        .alias("bucket")
    )
    panel = panel.filter(pl.len().over(["td", "bucket"]) >= MIN_BUCKET_N)
    panel = panel.with_columns(
        (pl.col("premium") - pl.col("premium").median().over(["td", "bucket"])).abs().alias("absdev")
    )
    panel = panel.with_columns(
        pl.col("premium").median().over(["td", "bucket"]).alias("bucket_median"),
        pl.col("absdev").median().over(["td", "bucket"]).alias("bucket_mad"),
    )
    panel = panel.filter(pl.col("bucket_mad") > 0)
    panel = panel.with_columns(
        (
            (pl.col("premium") - pl.col("bucket_median"))
            / (1.4826 * pl.col("bucket_mad"))
        ).clip(-5.0, 5.0).alias("z")
    )
    panel = panel.filter(pl.col("z").is_not_null())

    # 前瞻收益：T+1 收盘买入，持有 h 个交易日；同时记录正股与溢价变化
    for h in HORIZONS:
        panel = panel.with_columns(
            (
                pl.col("close").shift(-(h + 1)).over("code")
                / pl.col("close").shift(-1).over("code")
                - 1.0
            ).alias(f"ret{h}"),
            (
                pl.col("close_stock").shift(-(h + 1)).over("code")
                / pl.col("close_stock").shift(-1).over("code")
                - 1.0
            ).alias(f"sret{h}"),
            (
                pl.col("premium").shift(-(h + 1)).over("code")
                - pl.col("premium").shift(-1).over("code")
            ).alias(f"dprem{h}"),
        )
    for h in HORIZONS:
        panel = panel.with_columns(
            pl.col(f"ret{h}").mean().over("td").alias(f"bench{h}"),
            pl.col(f"sret{h}").mean().over("td").alias(f"sbench{h}"),
        )
    panel = panel.with_columns(
        (pl.col("close_stock") / pl.col("close_stock").shift(20).over("code") - 1.0).alias("mom20")
    )
    # 动量分层，用于检查低溢价是否只是“股票已经涨多”的代理
    panel = panel.with_columns(
        (pl.col("mom20").rank("ordinal").over("td") / pl.len().over("td")).alias("mom_pct")
    )
    panel = panel.with_columns(
        (pl.col("mom_pct") * 5.0).floor().clip(0.0, 4.0).alias("mom_bucket")
    )
    panel = panel.filter(pl.col("mom_bucket").is_not_null())
    panel = panel.filter(pl.len().over(["td", "bucket", "mom_bucket"]) >= MIN_BUCKET_N)
    panel = panel.with_columns(
        (
            pl.col("premium")
            - pl.col("premium").median().over(["td", "bucket", "mom_bucket"])
        ).abs().alias("absdev_mom")
    )
    panel = panel.with_columns(
        pl.col("premium").median().over(["td", "bucket", "mom_bucket"]).alias("bucket_median_mom"),
        pl.col("absdev_mom").median().over(["td", "bucket", "mom_bucket"]).alias("bucket_mad_mom"),
    )
    panel = panel.filter(pl.col("bucket_mad_mom") > 0)
    panel = panel.with_columns(
        (
            (pl.col("premium") - pl.col("bucket_median_mom"))
            / (1.4826 * pl.col("bucket_mad_mom"))
        ).clip(-5.0, 5.0).alias("z_mom")
    )
    return panel


def _cooldown(events: list[dict[str, Any]], n_days: int = 20) -> list[dict[str, Any]]:
    """同一券按交易日序号冷却，避免同一轮下跌被重复计数。"""
    out: list[dict[str, Any]] = []
    last: dict[str, int] = {}
    for row in sorted(events, key=lambda r: (r["code"], r["tidx"])):
        code, tidx = row["code"], int(row["tidx"])
        if code in last and tidx - last[code] < n_days:
            continue
        last[code] = tidx
        out.append(row)
    return out


def _summary(rows: list[dict[str, Any]], h: int, cost: float) -> dict[str, Any]:
    def vals(key: str) -> np.ndarray:
        return np.array([r[key] for r in rows if r.get(key) is not None], dtype=float)

    ret = vals(f"ret{h}")
    bench = vals(f"bench{h}")
    excess = np.array(
        [r[f"ret{h}"] - r[f"bench{h}"] for r in rows
         if r.get(f"ret{h}") is not None and r.get(f"bench{h}") is not None],
        dtype=float,
    )
    if not len(excess):
        return {"n": 0, "n_dates": 0}
    daily: dict[date, list[float]] = defaultdict(list)
    for r in rows:
        if r.get(f"ret{h}") is not None and r.get(f"bench{h}") is not None:
            daily[r["td"]].append(r[f"ret{h}"] - r[f"bench{h}"])
    daily_mean = np.array([np.mean(v) for v in daily.values()], dtype=float)
    t_stat = (
        float(daily_mean.mean() / (daily_mean.std(ddof=1) / np.sqrt(len(daily_mean))))
        if len(daily_mean) > 1 else None
    )
    sret = vals(f"sret{h}")
    sbench = vals(f"sbench{h}")
    dprem = vals(f"dprem{h}")
    return {
        "n": int(len(excess)),
        "n_dates": int(len(daily_mean)),
        "n_bonds": int(len({r["code"] for r in rows})),
        "mean_excess_gross": float(excess.mean()),
        "mean_excess_net": float(excess.mean() - cost),
        "median_excess_gross": float(np.median(excess)),
        "hit_rate": float(np.mean(excess > 0)),
        "daily_mean_excess": float(daily_mean.mean()),
        "daily_hit_rate": float(np.mean(daily_mean > 0)),
        "t_stat_daily": t_stat,
        "mean_bond_ret": float(ret.mean()) if len(ret) else None,
        "mean_bench_ret": float(bench.mean()) if len(bench) else None,
        "mean_stock_ret": float(sret.mean()) if len(sret) else None,
        "mean_stock_bench": float(sbench.mean()) if len(sbench) else None,
        "mean_premium_change": float(dprem.mean()) if len(dprem) else None,
        "mean_event_premium": float(np.mean([r["premium"] for r in rows])),
        "mean_event_price": float(np.mean([r["close"] for r in rows])),
        "mean_event_amount": float(np.mean([r["amount"] for r in rows])),
        "mean_event_mom20": float(np.mean([r["mom20"] for r in rows if r.get("mom20") is not None])),
    }


def _winsorize(values: np.ndarray, lower: float = 0.01, upper: float = 0.99) -> np.ndarray:
    if len(values) < 20:
        return values
    lo, hi = np.quantile(values, [lower, upper])
    return np.clip(values, lo, hi)


def _fama_macbeth(panel: pl.DataFrame, h: int) -> dict[str, Any]:
    """逐日横截面回归：控制股票 20 日动量、成交额和价格后，z 的预测系数。"""
    rows = panel.filter(
        pl.col(f"ret{h}").is_not_null()
        & pl.col(f"bench{h}").is_not_null()
        & pl.col("mom20").is_not_null()
        & pl.col("amount").is_not_null()
    ).select("td", "z", "mom20", "amount", "close", f"ret{h}", f"bench{h}").to_dicts()
    by_date: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_date[r["td"]].append(r)
    betas: list[dict[str, float]] = []
    for d, items in sorted(by_date.items()):
        if len(items) < 30:
            continue
        y = _winsorize(np.array([r[f"ret{h}"] - r[f"bench{h}"] for r in items], dtype=float))
        z = np.array([r["z"] for r in items], dtype=float)
        mom = np.array([r["mom20"] for r in items], dtype=float)
        ln_amount = np.log(np.maximum(np.array([r["amount"] for r in items], dtype=float), 1.0))
        ln_price = np.log(np.array([r["close"] for r in items], dtype=float))
        x = np.column_stack([np.ones(len(items)), z, mom, ln_amount, ln_price])
        coef, *_ = np.linalg.lstsq(x, y, rcond=None)
        betas.append({"date": d, "beta_z": float(coef[1]), "beta_mom": float(coef[2]), "n": len(items)})
    if len(betas) < 2:
        return {"days": len(betas)}
    bz = np.array([b["beta_z"] for b in betas])
    bm = np.array([b["beta_mom"] for b in betas])
    return {
        "days": len(betas),
        "mean_beta_z": float(bz.mean()),
        "t_stat_beta_z": float(bz.mean() / (bz.std(ddof=1) / np.sqrt(len(bz)))),
        "share_days_beta_z_negative": float(np.mean(bz < 0)),
        "mean_beta_mom20": float(bm.mean()),
        "t_stat_beta_mom20": float(bm.mean() / (bm.std(ddof=1) / np.sqrt(len(bm)))),
        "mean_daily_n": float(np.mean([b["n"] for b in betas])),
    }


def _fama_univariate(panel: pl.DataFrame, h: int) -> dict[str, Any]:
    """单变量逐日回归，用于对比加入动量控制前后的 z 系数。"""
    rows = panel.filter(
        pl.col(f"ret{h}").is_not_null()
        & pl.col(f"bench{h}").is_not_null()
    ).select("td", "z", f"ret{h}", f"bench{h}").to_dicts()
    by_date: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_date[r["td"]].append(r)
    betas: list[float] = []
    for d, items in sorted(by_date.items()):
        if len(items) < 30:
            continue
        y = _winsorize(np.array([r[f"ret{h}"] - r[f"bench{h}"] for r in items], dtype=float))
        x = np.column_stack([np.ones(len(items)), np.array([r["z"] for r in items], dtype=float)])
        coef, *_ = np.linalg.lstsq(x, y, rcond=None)
        betas.append(float(coef[1]))
    if len(betas) < 2:
        return {"days": len(betas)}
    b = np.array(betas)
    return {
        "days": len(betas),
        "mean_beta_z": float(b.mean()),
        "t_stat_beta_z": float(b.mean() / (b.std(ddof=1) / np.sqrt(len(b)))),
        "share_days_beta_z_negative": float(np.mean(b < 0)),
    }


def _window_summary(rows: list[dict[str, Any]], h: int, cost: float, pred) -> dict[str, Any]:
    return _summary([r for r in rows if pred(r["td"])], h, cost)


def _events(
    panel: pl.DataFrame,
    direction: str,
    threshold: float,
    z_col: str = "z",
) -> list[dict[str, Any]]:
    expr = pl.col(z_col) <= threshold if direction == "low" else pl.col(z_col) >= threshold
    rows = panel.filter(expr).select(
        "code", "td", "tidx", "close", "premium", "z", "z_mom", "amount", "mom20", "mom_bucket",
        *[f"ret{h}" for h in HORIZONS],
        *[f"bench{h}" for h in HORIZONS],
        *[f"sret{h}" for h in HORIZONS],
        *[f"sbench{h}" for h in HORIZONS],
        *[f"dprem{h}" for h in HORIZONS],
    ).to_dicts()
    return _cooldown(rows)


def run(start: str, end: str, cost: float) -> dict[str, Any]:
    panel = _load_panel(start, end)
    eligible = _eligible(panel)
    stats: dict[str, Any] = {
        "meta": {
            "start": start,
            "end": end,
            "cost_round_trip": cost,
            "price_bucket": BUCKETS,
            "min_bucket_n": MIN_BUCKET_N,
            "min_amount": MIN_AMOUNT,
            "entry": "T+1 close",
            "exit": "T+1+h close",
            "horizons": list(HORIZONS),
            "thresholds": list(THRESHOLDS),
        },
        "data_quality": {
            "bond_rows": int(panel.height),
            "eligible_rows": int(eligible.height),
            "eligible_days": int(eligible["td"].n_unique()),
            "eligible_bonds": int(eligible["code"].n_unique()),
            "premium_null": int(panel["premium"].null_count()),
            "premium_q01": float(eligible["premium"].quantile(0.01)),
            "premium_median": float(eligible["premium"].median()),
            "premium_q99": float(eligible["premium"].quantile(0.99)),
            "z_q01": float(eligible["z"].quantile(0.01)),
            "z_q99": float(eligible["z"].quantile(0.99)),
        },
        "tails": {},
    }
    for direction in ("low", "high"):
        for threshold in THRESHOLDS:
            key = f"{direction}_{threshold:g}"
            rows = _events(
                eligible,
                direction,
                threshold if direction == "low" else abs(threshold),
            )
            stats["tails"][key] = {
                "direction": direction,
                "threshold": threshold if direction == "low" else abs(threshold),
                "n_events": len(rows),
                "n_event_dates": len({r["td"] for r in rows}),
                "n_event_bonds": len({r["code"] for r in rows}),
                "per_year": {
                    str(y): sum(1 for r in rows if r["td"].year == y)
                    for y in range(2023, 2027)
                },
                "horizons": {
                    str(h): {
                        "full": _summary(rows, h, cost),
                        "in_sample": _window_summary(rows, h, cost, lambda d: d.year < 2026),
                        "oos": _window_summary(rows, h, cost, lambda d: d.year == 2026),
                    }
                    for h in HORIZONS
                },
            }
    # 低偏离 vs 高偏离的粗略价差：只作为方向性检查，不是可执行多空组合
    for threshold in THRESHOLDS:
        low = stats["tails"][f"low_{threshold:g}"]["horizons"]
        high = stats["tails"][f"high_{threshold:g}"]["horizons"]
        stats[f"spread_{threshold:g}"] = {
            str(h): {
                "low_mean_excess": low[str(h)]["full"]["mean_excess_gross"],
                "high_mean_excess": high[str(h)]["full"]["mean_excess_gross"],
                "long_low_short_high": low[str(h)]["full"]["mean_excess_gross"]
                - high[str(h)]["full"]["mean_excess_gross"],
            }
            for h in HORIZONS
        }
    stats["momentum_controlled"] = {}
    for direction in ("low", "high"):
        for threshold in (1.5, 2.0):
            signed = -threshold if direction == "low" else threshold
            rows = _events(eligible, direction, signed, z_col="z_mom")
            stats["momentum_controlled"][f"{direction}_{threshold:g}"] = {
                "direction": direction,
                "threshold": threshold,
                "n_events": len(rows),
                "n_event_dates": len({r["td"] for r in rows}),
                "n_event_bonds": len({r["code"] for r in rows}),
                "horizons": {
                    str(h): _summary(rows, h, cost) for h in (10, 20)
                },
                "by_mom_bucket_h10": {
                    str(b): _summary([r for r in rows if r.get("mom_bucket") == b], 10, cost)
                    for b in range(5)
                },
            }
    stats["fama_macbeth"] = {
        str(h): {
            "full": _fama_macbeth(eligible, h),
            "in_sample": _fama_macbeth(eligible.filter(pl.col("td").dt.year() < 2026), h),
            "oos": _fama_macbeth(eligible.filter(pl.col("td").dt.year() == 2026), h),
        }
        for h in HORIZONS
    }
    stats["fama_univariate"] = {
        str(h): {
            "full": _fama_univariate(eligible, h),
            "in_sample": _fama_univariate(eligible.filter(pl.col("td").dt.year() < 2026), h),
            "oos": _fama_univariate(eligible.filter(pl.col("td").dt.year() == 2026), h),
        }
        for h in HORIZONS
    }
    return stats


def _fmt_pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:+.2f}%"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-08-21")
    ap.add_argument("--end", default="2026-12-16")
    ap.add_argument("--cost", type=float, default=DEFAULT_COST)
    ap.add_argument("--out", default="/tmp/p3_1b_premium_deviation.json")
    args = ap.parse_args()

    stats = run(args.start, args.end, args.cost)
    Path(args.out).write_text(json.dumps(stats, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(stats["data_quality"], ensure_ascii=False, indent=2))
    print("\n低偏离（z<=阈值）事件与超额收益")
    print("阈值 事件数 日期 债券 " + " ".join(f"h{h}" for h in HORIZONS))
    for threshold in THRESHOLDS:
        s = stats["tails"][f"low_{threshold:g}"]
        line = f"{threshold:>4.1f} {s['n_events']:>5} {s['n_event_dates']:>4} {s['n_event_bonds']:>4} "
        for h in HORIZONS:
            f = s["horizons"][str(h)]["full"]
            line += f"{_fmt_pct(f.get('mean_excess_gross'))}/{f.get('t_stat_daily', 0):+.2f} "
        print(line)
        print(f"  样本内/样本外 h10: {_fmt_pct(s['horizons']['10']['in_sample'].get('mean_excess_gross'))} / "
              f"{_fmt_pct(s['horizons']['10']['oos'].get('mean_excess_gross'))}")
    print(f"\n结果已写入 {args.out}")
    print("\nFama-MacBeth：z 的日度系数（单变量 vs 控制动量/成交额/价格）")
    for h in HORIZONS:
        f = stats["fama_macbeth"][str(h)]["full"]
        u = stats["fama_univariate"][str(h)]["full"]
        print(f"h{h}: 单变量 beta_z={u.get('mean_beta_z', 0):+.5f} t={u.get('t_stat_beta_z', 0):+.2f}; "
              f"控制后 beta_z={f.get('mean_beta_z', 0):+.5f} t={f.get('t_stat_beta_z', 0):+.2f} "
              f"负系数天数={f.get('share_days_beta_z_negative', 0):.1%} 天数={f.get('days', 0)}")
    print("\n动量分层内偏离事件（z_mom 阈值）")
    for key, s in stats["momentum_controlled"].items():
        h10 = s["horizons"]["10"]
        print(f"{key}: 事件{s['n_events']} h10={_fmt_pct(h10.get('mean_excess_gross'))} "
              f"t={h10.get('t_stat_daily', 0):+.2f} hit={h10.get('hit_rate', 0):.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
