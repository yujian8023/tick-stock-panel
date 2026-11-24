"""P1「低位启动」候选定义可行性检验。

背景：`docs/cycle-breakout-optimization-plan.md` 的 P1 计划新建一个真正的「低位启动」事件，
与主升期的高位突破区分。本脚本在动手实现前先证伪候选定义，避免上线一个负期望信号。

四个候选：
  A 阶段转启动：stage=2 高置信 + days_in_stage<=3 + 前一日 stage∈{1,6}
  B 位置上穿：pos250 由 <0.75 上穿 0.75 + 量比>=1.5 + 收盘站上 MA20
  C 箱体突破低位：close > box_high_60 + pos250<0.85 + 量比>=1.5 + MA20 上翘
  D 磨底上穿 MA60：前日 close<=MA60、当日 close>MA60 + 前一日 stage∈{6,1} + 量比>=1.5

另含 `--pullback`：突破后 1~5 日内回踩（收盘 <= 突破价 99% 且仍在 MA20 上）再买入，
对比「突破日直接买入」。

口径：560 日面板；收益为百分比单位；超额 = 事件收益 - 同日全市场等权收益。

用法：
  docker cp scripts/cycle_launch_candidate_test.py tsp:/tmp/l.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/l.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/l.py --pullback
"""
from __future__ import annotations

import argparse

import numpy as np
import polars as pl

from app.services.cycle_stage import (
    add_features,
    attach_meta,
    detect_breakout,
    load_panel,
    score_stages,
)

HORIZONS = (5, 10, 20, 40)


def build() -> pl.DataFrame:
    df = load_panel(None, tail_files=560)
    df = detect_breakout(score_stages(attach_meta(add_features(df)))).sort(["symbol", "date"])
    df = df.with_columns([
        pl.col("close").shift(1).over("symbol").alias("pc"),
        pl.col("ma60").shift(1).over("symbol").alias("pm60"),
        pl.col("pos250").shift(1).over("symbol").alias("ppos"),
        pl.col("stage").shift(1).over("symbol").alias("pstage"),
    ])
    for h in HORIZONS:
        df = df.with_columns(
            ((pl.col("close").shift(-h).over("symbol") / pl.col("close") - 1) * 100).alias(f"r{h}")
        )
    base = df.group_by("date").agg([pl.col(f"r{h}").mean().alias(f"b{h}") for h in HORIZONS])
    df = df.join(base, on="date", how="left")
    for h in HORIZONS:
        df = df.with_columns((pl.col(f"r{h}") - pl.col(f"b{h}")).alias(f"e{h}"))
    return df


def conds() -> list[tuple[str, pl.Expr]]:
    A = ((pl.col("stage") == 2) & (pl.col("stage_conf") == "高")
         & (pl.col("days_in_stage") <= 3) & pl.col("pstage").is_in([1, 6]))
    B = ((pl.col("pos250") >= 0.75) & (pl.col("ppos") < 0.75)
         & (pl.col("vol_ratio20") >= 1.5) & (pl.col("close") > pl.col("ma20")))
    C = ((pl.col("close") > pl.col("box_high_60")) & (pl.col("pos250") < 0.85)
         & (pl.col("vol_ratio20") >= 1.5) & (pl.col("ma20_slope5") > 0))
    D = ((pl.col("pc") <= pl.col("pm60")) & (pl.col("close") > pl.col("ma60"))
         & pl.col("pstage").is_in([6, 1]) & (pl.col("vol_ratio20") >= 1.5))
    return [
        ("A 阶段转启动", A),
        ("B pos250上穿0.75", B),
        ("C 箱体突破+低位", C),
        ("D 磨底上穿MA60", D),
    ]


def report(df: pl.DataFrame) -> None:
    valid = df.filter(pl.col("r20").is_not_null())
    for tag, c in conds():
        s = valid.filter(c)
        if s.height < 20:
            print("%-20s n=%5d 样本不足" % (tag, s.height))
            continue
        print(
            "%-20s n=%5d 股%4d | 5日%+6.2f(超%+5.2f) 10日%+6.2f(超%+5.2f) "
            "20日%+6.2f(超%+5.2f) 中位%+6.2f 胜率%4.1f%% | 40日%+6.2f 中位%+6.2f"
            % (
                tag, s.height, s["symbol"].n_unique(),
                s["r5"].mean(), s["e5"].mean(), s["r10"].mean(), s["e10"].mean(),
                s["r20"].mean(), s["e20"].mean(), s["r20"].median(),
                (s["r20"] > 0).mean() * 100, s["r40"].mean(), s["r40"].median(),
            )
        )
    print("\n分市值（20 日）")
    for tag, c in conds():
        s = valid.filter(c)
        if s.height < 20:
            continue
        print(" %s: %s" % (tag, s.group_by("cap_group").agg(
            pl.len().alias("n"),
            pl.col("r20").mean().round(2).alias("r20"),
            pl.col("e20").mean().round(2).alias("e20"),
            (pl.col("r20") > 0).mean().round(3).alias("win"),
        ).sort("n", descending=True).to_dicts()))


def pullback(df: pl.DataFrame) -> None:
    """突破后回踩买入 vs 突破日直接买入。"""
    df = df.with_columns([pl.int_range(pl.len()).alias("gi"),
                          pl.int_range(pl.len()).over("symbol").alias("i")])
    close = df["close"].to_numpy().astype(float)
    ma20 = df["ma20"].to_numpy().astype(float)
    ds = df["date"].dt.strftime("%Y-%m-%d").to_list()
    ev = df.filter(pl.col("breakout"))
    g0 = (ev["gi"] - ev["i"]).to_numpy()
    ii = ev["i"].to_numpy()
    ec = ev["close"].to_numpy().astype(float)
    glen = dict(df.group_by("symbol").agg(pl.len()).rows())
    L = np.array([glen[s] for s in ev["symbol"].to_list()])
    n, N = len(ev), len(close)

    off = np.full(n, -1)
    for o in range(1, 6):
        j = g0 + ii + o
        ok = (off < 0) & (j < N) & (ii + o < L)
        c = np.where(ok, close[np.clip(j, 0, N - 1)], np.nan)
        m = np.where(ok, ma20[np.clip(j, 0, N - 1)], np.nan)
        hit = ok & (c <= ec * 0.99) & (c > m)
        off[hit] = o
    print("原始突破 n=%d，1~5 日内回踩 %.1f%%" % (n, (off > 0).mean() * 100))

    bh = {}
    for h in (5, 10, 20):
        t = df.with_columns(
            ((pl.col("close").shift(-h).over("symbol") / pl.col("close") - 1) * 100).alias("r")
        ).group_by("date").agg(pl.col("r").mean())
        bh[h] = {str(k)[:10]: v for k, v in zip(t["date"].to_list(), t["r"].to_list())}
    cap = ev["cap_group"].to_list()

    for mode in ("回踩买", "突破日买"):
        for h in (5, 10, 20):
            rs, es = [], []
            for k in range(n):
                o = off[k] if mode == "回踩买" else 0
                if o < 0 or ii[k] + o + h >= L[k]:
                    continue
                b = g0[k] + ii[k] + o
                v = (close[b + h] / close[b] - 1) * 100
                rs.append(v)
                es.append(v - (bh[h].get(ds[b]) or 0))
            if rs:
                print("  %s 持%2d日: n=%4d 均值%+6.2f%% 中位%+6.2f%% 胜率%4.1f%% 超额%+5.2f%%"
                      % (mode, h, len(rs), np.mean(rs), np.median(rs),
                         np.mean([x > 0 for x in rs]) * 100, np.mean(es)))

    print("\n回踩买入分市值（持 20 日）")
    for g in ("大盘", "中盘", "小盘"):
        rs = []
        for k in range(n):
            if off[k] < 0 or cap[k] != g or ii[k] + off[k] + 20 >= L[k]:
                continue
            b = g0[k] + ii[k] + off[k]
            rs.append((close[b + 20] / close[b] - 1) * 100)
        if len(rs) >= 20:
            print("  %s n=%4d 均值%+6.2f%% 中位%+6.2f%% 胜率%4.1f%%"
                  % (g, len(rs), np.mean(rs), np.median(rs), np.mean([x > 0 for x in rs]) * 100))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pullback", action="store_true")
    args = ap.parse_args()
    df = build()
    if args.pullback:
        pullback(df)
    else:
        report(df)


if __name__ == "__main__":
    main()
