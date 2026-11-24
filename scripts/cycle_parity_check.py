"""周期阶段判定对账 — 页面侧(polars) vs 策略侧(numpy)。

同一个 cycle_core 阈值/权重, 公式结构两处各自实现; 本脚本抽样比两边最终 stage,
守护"页面显示的阶段"与"策略判定的阶段"不各说各话。并列同分的取舍规则
(cycle_core.TIE_BREAK: 取阶段号更大者)也在这里被验证。

用法(容器内):
    docker cp scripts/cycle_parity_check.py tsp:/tmp/parity.py
    docker exec -w /app tsp /app/.venv/bin/python /tmp/parity.py
    docker exec -w /app tsp /app/.venv/bin/python /tmp/parity.py --tail-files 270 --date 2026-11-24
    docker exec -w /app tsp /app/.venv/bin/python /tmp/parity.py --max-report 20

退出码: 0 全部一致; 1 存在不一致(可用于回归闸门)。
"""

from __future__ import annotations

import argparse
import sys

import numpy as np
import polars as pl

from app.services import cycle_core as cc
from app.services.cycle_stage import add_features, load_panel, score_stages

MIN_BARS = 260


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tail-files", type=int, default=270, help="读取最近 N 个日分区")
    ap.add_argument("--date", default=None, help="对账日期, 默认面板最新交易日")
    ap.add_argument("--max-report", type=int, default=10, help="打印差异样本上限")
    args = ap.parse_args()

    df = load_panel(tail_files=args.tail_files).with_columns(
        pl.col("symbol").cast(pl.Utf8)
    )
    df = score_stages(add_features(df))
    df = df.with_columns(pl.col("date").cast(pl.Utf8).str.slice(0, 10).alias("_day"))

    date = args.date or df["_day"].max()
    today = df.filter(pl.col("_day") == date)
    if today.height == 0:
        print(f"[FAIL] 日期 {date} 不在面板中")
        return 2

    page_stage = {
        str(s): int(v)
        for s, v in zip(today["symbol"].to_list(), today["stage"].to_list())
        if v is not None
    }

    same = diff = paired = 0
    samples: list[tuple[str, int, int]] = []
    for sym, g in df.sort("date").group_by("symbol", maintain_order=True):
        key = str(sym[0] if isinstance(sym, tuple) else sym)
        if key not in page_stage or g.height < MIN_BARS:
            continue
        feats = cc.compute_features(
            close=g["close"].cast(pl.Float64).to_numpy(),
            high=g["high"].cast(pl.Float64).to_numpy(),
            low=g["low"].cast(pl.Float64).to_numpy(),
            volume=g["volume"].cast(pl.Float64).to_numpy(),
            turnover_rate=g["turnover_rate"].cast(pl.Float64).to_numpy(),
            atr_pct=g["atr_pct"].cast(pl.Float64).to_numpy(),
            macd_hist=g["macd_hist"].cast(pl.Float64).to_numpy(),
        )
        ev = cc.evaluate(feats)
        numpy_stage = int(np.asarray(ev["stage"]).reshape(-1)[-1])
        paired += 1
        if numpy_stage == page_stage[key]:
            same += 1
        else:
            diff += 1
            if len(samples) < args.max_report:
                scores = {f"s{i}": round(float(np.asarray(ev[f"s{i}"]).reshape(-1)[-1]), 1) for i in range(1, 7)}
                samples.append((key, page_stage[key], numpy_stage, scores))

    rate = same / max(paired, 1) * 100
    print(f"date={date} tail_files={args.tail_files}")
    print(f"paired={paired} same={same} diff={diff} agree={rate:.2f}%")
    for sym, p, n, sc in samples:
        print(f"  {sym} page={p} strategy={n} scores={sc}")

    if diff:
        print(f"[FAIL] {diff} 只标的页面与策略阶段不一致, 见 cycle_core.TIE_BREAK 与公式实现")
        return 1
    print("[OK] 页面与策略阶段判定完全一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
