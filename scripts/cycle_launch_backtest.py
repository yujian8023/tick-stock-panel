import datetime as dt
import json
from collections import Counter

import numpy as np
import polars as pl

from app.config import settings
from app.backtest.matrix import load_market_data_matrix_from_parquet
from app.backtest.strategy import StrategyBacktestConfig
from app.backtest.worker import make_worker_task, run_worker_task

PARAMS = {
    "min_cap_yi": 50.0, "vol_ratio_min": 2.0, "close_strength": 0.667,
    "require_high250": True, "require_stage": False, "exit_below_ma20": True,
}


def main():
    cfg = StrategyBacktestConfig(
        strategy_id="cycle_launch", symbols=None,
        start=dt.date(2025, 1, 1), end=dt.date(2026, 11, 18),
        params=PARAMS, entry_fill="open_t+1", exit_fill="open_t+1",
        max_positions=10, holding_days=25, mode="position",
    )
    res = run_worker_task(make_worker_task("backtest", settings.data_dir, cfg, uid=None))
    trades = res["trades"]
    print("trades", len(trades))
    print("exit_reason:", Counter(t["exit_reason"] for t in trades).most_common())
    print("duration mean", np.mean([t["duration"] for t in trades]))

    m = load_market_data_matrix_from_parquet(
        settings.data_dir / "kline_daily_enriched", dt.date(2025, 1, 1), dt.date(2026, 11, 18),
        field_columns={"close"},
        instruments=pl.read_parquet(settings.data_dir / "instruments" / "instruments.parquet"),
    )
    idx = {lbl: i for i, lbl in enumerate(m.timestamp_labels)}
    sidx = {s: i for i, s in enumerate(m.symbols)}
    c = m.close.astype(np.float64)
    fwd20, fwd10, fwd5 = [], [], []
    for t in trades:
        d = t["entry_date"]; s = t["symbol"]
        if d not in idx or s not in sidx:
            continue
        i, j = idx[d], sidx[s]
        base = c[i, j]
        for arr, n in ((fwd5, 5), (fwd10, 10), (fwd20, 20)):
            if i + n < c.shape[0] and np.isfinite(c[i + n, j]) and np.isfinite(base) and base > 0:
                arr.append(c[i + n, j] / base - 1)
    for name, arr in (("持有5日", fwd5), ("持有10日", fwd10), ("持有20日", fwd20)):
        a = np.array(arr)
        print(f"{name}: n={a.size} 均值{a.mean()*100:+.2f}% 中位{np.median(a)*100:+.2f}% 胜率{(a>0).mean()*100:.1f}%")
    actual = np.array([t["pnl_pct"] for t in trades])
    print(f"实际成交: 均值{actual.mean()*100:+.2f}% 中位{np.median(actual)*100:+.2f}% 胜率{(actual>0).mean()*100:.1f}%")
    # 分组：被止损的 vs 其它，其20日表现
    for reason in ["stop_loss", "exit_signal", "max_hold", "take_profit"]:
        sub = [t for t in trades if t["exit_reason"] == reason]
        if not sub:
            continue
        a = np.array([t["pnl_pct"] for t in sub])
        print(f"  {reason}: n={len(sub)} 实际均值{a.mean()*100:+.2f}% 胜率{(a>0).mean()*100:.1f}%")


if __name__ == "__main__":
    main()
