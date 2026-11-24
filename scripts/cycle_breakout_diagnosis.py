"""启动信号（breakout_signal）诊断与优化组合验证。

目的：回答「启动信号该怎么优化」。诊断发现三层错位：

1. 语义错位：`detect_breakout` 要求 pos250>=0.95（250 日新高），而「启动期」(stage=2)
   要求 pos250 在 0.15~0.75 —— 两套定义互斥。实测 60% 的启动信号落在主升期。
2. 阶段错位：stage=2 高置信时触发的突破，20 日超额 -2.08%，是最差子集。
3. 持有错位：全样本 20 日均值 +0.59% 但中位 -3.19%，均值靠尾部拉动；等权组合拿的是中位。

输出：阶段分布、市值/量能/突破幅度分档、持有期扫描、首次与重复对比，
以及若干过滤组合的质量（含唯一让 20 日中位转正的窄口）。

用法：
  docker cp scripts/cycle_breakout_diagnosis.py tsp:/tmp/d.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/d.py
"""
from __future__ import annotations

import polars as pl

from app.services.cycle_stage import (
    add_features,
    attach_meta,
    detect_breakout,
    load_panel,
    score_stages,
)

HORIZONS = (1, 3, 5, 10, 20)


def build() -> pl.DataFrame:
    df = load_panel(None, tail_files=560)
    df = detect_breakout(score_stages(attach_meta(add_features(df)))).sort(["symbol", "date"])
    for h in HORIZONS:
        df = df.with_columns(
            ((pl.col("close").shift(-h).over("symbol") / pl.col("close") - 1) * 100).alias(f"r{h}")
        )
    df = df.with_columns(
        ((pl.col("open").shift(-1).over("symbol") / pl.col("close") - 1) * 100).alias("r_open1")
    )
    base = df.group_by("date").agg([pl.col(f"r{h}").mean().alias(f"b{h}") for h in HORIZONS])
    df = df.join(base, on="date", how="left")
    for h in HORIZONS:
        df = df.with_columns((pl.col(f"r{h}") - pl.col(f"b{h}")).alias(f"e{h}"))
    return df


def stats(tag: str, s: pl.DataFrame) -> None:
    if s.height < 20:
        print("%-30s n=%4d 样本不足" % (tag, s.height))
        return
    print(
        "%-30s n=%4d | 1日%+6.2f(超%+5.2f) 3日%+6.2f(超%+5.2f) 5日%+6.2f | "
        "20日%+6.2f(超%+5.2f) 20日中位%+6.2f 胜率%4.1f%%"
        % (
            tag, s.height,
            s["r1"].mean(), s["e1"].mean(), s["r3"].mean(), s["e3"].mean(), s["r5"].mean(),
            s["r20"].mean(), s["e20"].mean(), s["r20"].median(), (s["r20"] > 0).mean() * 100,
        )
    )


def main() -> None:
    df = build()
    ev = df.filter(pl.col("breakout_signal"))
    print("breakout_signal 事件 n=%d，覆盖 %d 只股票 / %d 个交易日"
          % (ev.height, ev["symbol"].n_unique(), ev["date"].n_unique()))

    print("\n【1】触发时的阶段分布")
    print(ev.group_by(["stage", "stage_name"]).agg(
        pl.len().alias("n"),
        pl.col("r20").mean().round(2).alias("r20"),
        pl.col("e20").mean().round(2).alias("e20"),
    ).sort("n", descending=True))

    print("\n【2】分档")
    print(ev.group_by("cap_group").agg(
        pl.len().alias("n"),
        pl.col("r20").mean().round(2).alias("r20"),
        (pl.col("r20") > 0).mean().round(3).alias("win"),
        pl.col("e20").mean().round(2).alias("e20"),
    ).sort("n", descending=True))
    print(ev.with_columns(
        pl.when(pl.col("vol_ratio20") < 3).then(pl.lit("2-3"))
        .when(pl.col("vol_ratio20") < 5).then(pl.lit("3-5"))
        .otherwise(pl.lit(">5")).alias("vb")
    ).group_by("vb").agg(
        pl.len().alias("n"), pl.col("r20").mean().round(2).alias("r20"),
        (pl.col("r20") > 0).mean().round(3).alias("win"),
        pl.col("e20").mean().round(2).alias("e20"),
    ).sort("vb"))

    print("\n【3】持有期扫描")
    for h in HORIZONS:
        v = ev[f"r{h}"].drop_nulls()
        print("  %2d日: 均值%+6.2f%% 中位%+6.2f%% 胜率%5.1f%% 超额%+6.2f%%"
              % (h, v.mean(), v.median(), (v > 0).mean() * 100, ev[f"e{h}"].drop_nulls().mean()))
    print("  次日开盘买、持1日: %+.2f%%" % ev["r_open1"].drop_nulls().mean())

    print("\n【4】首次 vs 60 日内重复")
    ev2 = ev.with_columns((pl.col("date").diff().over("symbol").dt.total_days()).alias("gapd"))
    print(ev2.with_columns(
        pl.when(pl.col("gapd").is_null() | (pl.col("gapd") > 60))
        .then(pl.lit("首次/间隔>60d")).otherwise(pl.lit("60日内重复")).alias("k")
    ).group_by("k").agg(
        pl.len().alias("n"), pl.col("r20").mean().round(2).alias("r20"),
        pl.col("e20").mean().round(2).alias("e20"),
    ).sort("k"))

    print("\n【5】过滤组合")
    stats("全样本", ev)
    stats("剔除 stage2", ev.filter(pl.col("stage") != 2))
    stats("仅 stage3/4", ev.filter(pl.col("stage").is_in([3, 4])))
    stats("仅大盘", ev.filter(pl.col("cap_group") == "大盘"))
    stats("仅中盘", ev.filter(pl.col("cap_group") == "中盘"))
    stats("stage3/4 + 量比2-3", ev.filter(
        pl.col("stage").is_in([3, 4]) & (pl.col("vol_ratio20") >= 2) & (pl.col("vol_ratio20") < 3)))
    stats("stage3/4 + 量比2-3 + 大盘", ev.filter(
        pl.col("stage").is_in([3, 4]) & (pl.col("vol_ratio20") >= 2)
        & (pl.col("vol_ratio20") < 3) & (pl.col("cap_group") == "大盘")))
    stats("stage2 启动期(反例)", ev.filter(
        (pl.col("stage") == 2) & (pl.col("stage_conf") == "高")))


if __name__ == "__main__":
    main()
