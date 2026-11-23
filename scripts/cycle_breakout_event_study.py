"""周期「启动信号」事件研究 — 信号出现后还能涨多少？

口径与 `cycle_stage.detect_breakout()` 一致：
  ① pos250 >= 0.95（250 日位置前 5%）
  ② 前一日 pos250 < 0.95（首次站上）
  ③ vol_ratio20 >= 2（当日量 ≥ 前 20 日均量 2 倍）
  ④ 收盘落在当日振幅上 1/3
  ⑤ cap_yi >= 50（只在中大盘推送）

统计：信号后 5/10/20/60 日绝对收益、20 日内最大浮盈/回撤、相对全市场等权的 20 日超额、
次日开盘买入 20 日收益、分市值/分年、以及阈值敏感性（量比 1.5/2.5、pos250 0.90、不要求收强）。

用法（容器内）：
  docker cp scripts/cycle_breakout_event_study.py tsp:/tmp/x.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/x.py [--tail-files 560]

注意：
- 250 日位置需要 250 个交易日预热，事件窗 = 面板天数 - 250。
- 面板只含当前存续标的，存在幸存者偏差；不含滑点、涨跌停不可成交。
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
    detect_breakout,
    load_panel,
    score_stages,
)


def build_panel(tail_files: int) -> pl.DataFrame:
    df = load_panel(None, tail_files=tail_files)
    df = detect_breakout(score_stages(attach_meta(add_features(df))))
    df = df.sort(["symbol", "date"])
    df = df.with_columns(pl.col("pos250").shift(1).over("symbol").alias("pos_prev"))
    df = df.with_columns(
        *[
            ((pl.col("close").shift(-h).over("symbol") / pl.col("close") - 1) * 100).alias(f"r{h}")
            for h in (5, 10, 20, 60)
        ],
        # 事件次日开盘买入、持有 20 个交易日
        ((pl.col("close").shift(-20).over("symbol") / pl.col("open").shift(-1).over("symbol") - 1) * 100).alias(
            "r20_open"
        ),
        # 事件后 20 日内最高/最低（相对事件日收盘）
        ((pl.col("high").shift(-20).rolling_max(20).over("symbol") / pl.col("close") - 1) * 100).alias("mx20"),
        ((pl.col("low").shift(-20).rolling_min(20).over("symbol") / pl.col("close") - 1) * 100).alias("mn20"),
    )
    bench = df.group_by("date").agg(pl.col("r20").mean().alias("b20"))
    return df.join(bench, on="date", how="left").with_columns((pl.col("r20") - pl.col("b20")).alias("ex20"))


def pick(df: pl.DataFrame, pos: float, vol: float, require_close_strength: bool, min_cap: float) -> pl.DataFrame:
    m = (pl.col("pos250") >= pos) & (pl.col("pos_prev") < pos) & (pl.col("vol_ratio20") >= vol)
    if require_close_strength:
        m = m & ((pl.col("close") - pl.col("low")) / (pl.col("high") - pl.col("low") + 1e-9) >= 0.66)
    return df.filter(m & (pl.col("cap_yi") >= min_cap))


def report(label: str, d: pl.DataFrame) -> None:
    d = d.drop_nulls("r20")
    if d.height == 0:
        print(f"{label:26s} n=0")
        return
    win = (d["r20"] > 0).mean() * 100
    print(
        f"{label:26s} n={d.height:5d}  r20均{d['r20'].mean():+6.2f}%  中位{d['r20'].median():+6.2f}%  "
        f"胜率{win:5.1f}%  超额均{d['ex20'].mean():+6.2f}%  "
        f"次日开盘买{d['r20_open'].mean():+6.2f}%  20日最大浮盈均{d['mx20'].mean():+6.2f}%"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tail-files", type=int, default=560, help="读取最近 N 个日线分区（含 250 日预热）")
    ap.add_argument("--min-cap", type=float, default=50.0)
    args = ap.parse_args()

    t0 = time.time()
    df = build_panel(args.tail_files)
    days = df["date"].n_unique()
    print(f"面板: {df.height} 行 / {days} 个交易日 / {df['symbol'].n_unique()} 只 / "
          f"{df['date'].min()} ~ {df['date'].max()} ({time.time() - t0:.1f}s)")

    base = pick(df, 0.95, 2.0, True, args.min_cap)
    print(f"\n现行信号: n={base.height} 事件日 {base['date'].min()} ~ {base['date'].max()}")
    print("\n== 持有期收益（事件日收盘为基准）==")
    for h in (5, 10, 20, 60):
        s = base[f"r{h}"].drop_nulls()
        if s.len() == 0:
            continue
        print(f"持有{h:2d}日: n={s.len():4d} 均{s.mean():+6.2f}% 中位{s.median():+6.2f}% 胜率{(s > 0).mean() * 100:5.1f}%")
    print(f"20日内最大浮盈 均{base['mx20'].mean():+.2f}% 中位{base['mx20'].median():+.2f}%")
    print(f"20日内最大回撤 均{base['mn20'].mean():+.2f}% 中位{base['mn20'].median():+.2f}%")

    print("\n== 分市值 ==")
    for g in ("大盘", "中盘"):
        report(g, base.filter(pl.col("cap_group") == g))
    report("小盘事件(不推,对照)", df.filter((pl.col("breakout")) & (pl.col("cap_yi") < args.min_cap)))

    print("\n== 阈值敏感性（信号, cap>=50亿）==")
    report("A 现行 0.95/2.0/收强", base)
    report("B 量比>=1.5", pick(df, 0.95, 1.5, True, args.min_cap))
    report("C 量比>=2.5", pick(df, 0.95, 2.5, True, args.min_cap))
    report("D pos250>=0.90", pick(df, 0.90, 2.0, True, args.min_cap))
    report("E 不要求收上1/3", pick(df, 0.95, 2.0, False, args.min_cap))

    print("\n== 分年 / 分季度 ==")
    for col, name in (
        (pl.col("date").dt.year().alias("年"), "年"),
        (pl.col("date").dt.strftime("%YQ%q").alias("季度"), "季度"),
    ):
        out = (
            base.group_by(col)
            .agg([
                pl.len().alias("n"),
                pl.col("r20").mean().round(2).alias("r20均%"),
                (pl.col("r20") > 0).mean().round(3).alias("胜率"),
                pl.col("r20").median().round(2).alias("中位%"),
            ])
            .sort(name)
        )
        print(out)

    print("\n== 去重（同票 25 自然日内只取首个）==")
    s = base.sort(["symbol", "date"]).with_columns(pl.col("date").diff().over("symbol").dt.total_days().alias("gap"))
    s = s.with_columns(
        (((pl.col("gap").is_null()) | (pl.col("gap") > 25)).cast(pl.Int32).cum_sum().over("symbol")).alias("grp")
    )
    report("去重后", s.group_by(["symbol", "grp"]).first())


if __name__ == "__main__":
    main()
