"""六阶段未来收益统计 — 哪个周期里股票的上涨概率最高、平均涨多少？

阶段口径与页面一致：`cycle_stage.score_stages()`（polars 版，未平滑）。
样本：`kline_daily_enriched` 最近 N 个日线分区，剔除 stage 为 null（数据不足）的标的。

统计四种口径，用于排除「同一票连续多日同阶段」的样本重叠偏差：
  1. 全部样本（每票每日一条）
  2. 首次进入该阶段（days_in_stage == 1）
  3. 仅高置信（stage_conf == 高）
  4. 去重叠抽样（每 20 个交易日抽 1 日）

指标：未来 5/10/20/60 日收盘收益均值、20 日胜率/中位、相对当日全市场等权的 20 日超额、
次日开盘买入持有 20 日，以及分年表现与全市场基准。

用法（容器内）：
  docker cp scripts/cycle_stage_forward_return.py tsp:/tmp/x.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/x.py [--tail-files 560]
"""
from __future__ import annotations

import argparse
import sys
import time

import polars as pl

sys.path.insert(0, "/app")

from app.services.cycle_stage import (  # noqa: E402
    add_features,
    attach_meta,
    load_panel,
    score_stages,
)

STAGES = {1: "酝酿", 2: "启动", 3: "主升", 4: "狂热", 5: "退潮", 6: "磨底"}


def build(tail_files: int) -> pl.DataFrame:
    df = load_panel(None, tail_files=tail_files)
    df = score_stages(attach_meta(add_features(df))).sort(["symbol", "date"])
    df = df.with_columns(
        *[
            ((pl.col("close").shift(-h).over("symbol") / pl.col("close") - 1) * 100).alias(f"r{h}")
            for h in (5, 10, 20, 60)
        ],
        ((pl.col("close").shift(-20).over("symbol") / pl.col("open").shift(-1).over("symbol") - 1) * 100).alias(
            "r20_open"
        ),
    )
    # 基准用「当日 stage 非空样本」等权，避免上市初期的新股（pos250 缺失、涨幅极端）拉高基准
    valid = df.filter(pl.col("stage").is_not_null() & pl.col("r20").is_not_null())
    bench = valid.group_by("date").agg(pl.col("r20").mean().alias("b20"))
    return df.join(bench, on="date", how="left").with_columns((pl.col("r20") - pl.col("b20")).alias("ex20"))


def table(d: pl.DataFrame, label: str) -> None:
    print(f"\n== {label} n={d.height} ==")
    print(f"{'阶段':4s} {'样本':>8s} {'r5均':>7s} {'r10均':>7s} {'r20均':>7s} {'r60均':>7s} "
          f"{'20胜率':>7s} {'20中位':>7s} {'20超额':>7s} {'开买20':>7s}")
    for sid, name in STAGES.items():
        g = d.filter(pl.col("stage") == sid)
        r20 = g["r20"].drop_nulls()
        if r20.len() == 0:
            continue
        print(f"{name:4s} {g.height:8d} {g['r5'].mean():+7.2f} {g['r10'].mean():+7.2f} {g['r20'].mean():+7.2f} "
              f"{g['r60'].mean():+7.2f} {(r20 > 0).mean() * 100:6.1f}% {r20.median():+7.2f} "
              f"{g['ex20'].mean():+7.2f} {g['r20_open'].mean():+7.2f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tail-files", type=int, default=560)
    args = ap.parse_args()

    t0 = time.time()
    df = build(args.tail_files)
    print(f"面板: {df.height} 行 / {df['date'].n_unique()} 个交易日 / {df['symbol'].n_unique()} 只 / "
          f"{df['date'].min()} ~ {df['date'].max()} ({time.time() - t0:.1f}s)")

    base = df.filter(pl.col("stage").is_not_null())
    allr = base["r20"].drop_nulls()
    print(f"可比基准(20日, stage非空等权): 均{allr.mean():+.2f}% 中位{allr.median():+.2f}% 胜率{(allr > 0).mean() * 100:.1f}%")

    table(base, "全部样本(每票每日)")
    table(base.filter(pl.col("days_in_stage") == 1), "首次进入该阶段(days_in_stage=1)")
    table(base.filter(pl.col("stage_conf") == "高"), "仅高置信")
    table(df.filter(pl.col("date").rank("dense").mod(20) == 0).filter(pl.col("stage").is_not_null()),
          "去重叠抽样(每20交易日抽1日)")

    print("\n== 分年（20日）==")
    d = base.with_columns(pl.col("date").dt.year().alias("y"))
    print(f"{'阶段':4s} {'2025 n':>8s} {'均':>7s} {'胜':>6s} {'2026 n':>8s} {'均':>7s} {'胜':>6s}")
    for sid, name in STAGES.items():
        g = d.filter(pl.col("stage") == sid)
        a = g.filter(pl.col("y") == 2025)["r20"].drop_nulls()
        b = g.filter(pl.col("y") == 2026)["r20"].drop_nulls()
        if a.len() == 0 or b.len() == 0:
            continue
        print(f"{name:4s} {a.len():8d} {a.mean():+7.2f} {(a > 0).mean() * 100:5.1f}% "
              f"{b.len():8d} {b.mean():+7.2f} {(b > 0).mean() * 100:5.1f}%")
    for y in (2025, 2026):
        r = d.filter(pl.col("y") == y)["r20"].drop_nulls()
        print(f"基准{y}: n={r.len()} 均{r.mean():+.2f}% 胜率{(r > 0).mean() * 100:.1f}%")

    print("\n== 收益分布（20日）==")
    for sid, name in STAGES.items():
        g = base.filter(pl.col("stage") == sid)["r20"].drop_nulls()
        if g.len() == 0:
            continue
        print(f"{name:4s} n={g.len():6d} >+10%占{(g > 10).mean() * 100:5.1f}%  <-10%占{(g < -10).mean() * 100:5.1f}% "
              f"p25 {g.quantile(0.25):+7.2f} p75 {g.quantile(0.75):+7.2f}")


if __name__ == "__main__":
    main()
