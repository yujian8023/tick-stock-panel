"""P1-B 候选在 12 年长窗口上的复检（2015-2026）。

背景：`docs/cycle-launch-signal-p1-plan.md` 用 560 日面板证伪了四个「低位启动」候选，
但样本量不足是当时的头号风险（A 类仅 150 个事件、大盘层只剩 10 个）。本脚本改用
`scripts/cycle_backtest_panel.py` 生成的 2015 年以来长面板（1117 万行、2899 个交易日），
按 P1-B 的 7 条验收门槛逐条自动判定 PASS/FAIL。

为什么要按年分块：1117 万行 × 20 列一次性算出滚动特征会 OOM（实测 exit 137）。
改为每年读「当年 + 次年」两个分区（约 200 万行），块内算完派生列后只保留
当年日期的候选事件行，事件表总量约 20 万行。

候选定义与 560 日版本完全一致，唯一差异是 `box_high_60` 由 close 序列在脚本内
重算（长面板为省体积未落该列）。

门槛（来自 P1 规划，缺一不可）：
  1 n >= 1500
  2 20 日超额 > +0.8pp
  3 20 日中位 > -0.5%
  4 胜率 >= 48%
  5 至少 2/3 的年份 20 日均值为正
  6 不允许单一市值层独撑（至少两个市值层超额为正，且最大层贡献占比 <= 70%）
  7 去重叠（同标的 20 日内只取首个）后超额差异 < 0.3pp

用法：
  docker cp scripts/cycle_launch_long_window_test.py tsp:/tmp/lw.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/lw.py
"""
from __future__ import annotations

import glob

import polars as pl

PANEL_ROOT = "/app/data/cycle_bt"
HORIZONS = (5, 10, 20, 40)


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


def year_events(year: int) -> pl.DataFrame | None:
    """算目标年份的候选事件行（含次年数据以提供 20/40 日未来收益）。"""
    fs = sorted(glob.glob(f"{PANEL_ROOT}/date={year}/*.parquet"))
    fs += sorted(glob.glob(f"{PANEL_ROOT}/date={year + 1}/*.parquet"))
    if not fs:
        return None
    df = pl.read_parquet(fs).sort(["symbol", "date"])
    df = df.with_columns([
        pl.col("close").shift(1).over("symbol").alias("pc"),
        pl.col("ma60").shift(1).over("symbol").alias("pm60"),
        pl.col("pos250").shift(1).over("symbol").alias("ppos"),
        pl.col("stage").shift(1).over("symbol").alias("pstage"),
        pl.col("close").rolling_max(60).shift(1).over("symbol").alias("box_high_60"),
    ])
    for h in HORIZONS:
        df = df.with_columns(
            ((pl.col("close").shift(-h).over("symbol") / pl.col("close") - 1) * 100).alias(f"r{h}")
        )
    base = df.group_by("date").agg([pl.col(f"r{h}").mean().alias(f"b{h}") for h in HORIZONS])
    df = df.join(base, on="date", how="left")
    # 同市值层内等权基准: A 股小盘长期跑赢大盘, 用全市场基准会结构性惩罚大盘股,
    # 判断"信号是否比同类更好"必须用组内基准
    wbase = df.filter(pl.col("cap_group").is_not_null()).group_by(["date", "cap_group"]).agg(
        [pl.col(f"r{h}").mean().alias(f"w{h}") for h in HORIZONS]
    )
    df = df.join(wbase, on=["date", "cap_group"], how="left")
    for h in HORIZONS:
        df = df.with_columns((pl.col(f"r{h}") - pl.col(f"b{h}")).alias(f"e{h}"))
        df = df.with_columns((pl.col(f"r{h}") - pl.col(f"w{h}")).alias(f"we{h}"))
    df = df.filter((pl.col("date").dt.year() == year) & pl.col("r20").is_not_null())

    out = []
    for tag, c in conds():
        s = df.filter(c)
        if s.height:
            out.append(_sel(s, tag, year))
    # 基线对照：P0 现行信号(breakout_signal)在同样的长窗口上的表现,
    # 用于检验 P1-A 分级依据(560 日窗口大盘 +2.01)是否只是窗口偏误
    z = df.filter(pl.col("breakout_signal") == True)  # noqa: E712
    if z.height:
        out.append(_sel(z, "Z P0突破信号", year))
    return pl.concat(out) if out else None


def _sel(s: pl.DataFrame, tag: str, year: int) -> pl.DataFrame:
    return s.select([
        "symbol", "date", "close", "stage", "stage_conf", "days_in_stage",
        "pos250", "vol_ratio20", "cap_group", "breakout", "signal_grade",
        "r5", "e5", "we5", "r10", "e10", "we10", "r20", "e20", "we20", "r40",
    ]).with_columns([
        pl.lit(tag).alias("cand"),
        pl.lit(year).alias("year"),
    ])


def dedup_mask(s: pl.DataFrame) -> list[bool]:
    """同标的 20 个交易日内只保留首个事件（用行序号差近似交易日间隔）。"""
    s = s.sort(["symbol", "date"]).with_columns(
        pl.int_range(pl.len()).over("symbol").alias("_i")
    )
    idx = s["_i"].to_list()
    keep = [False] * s.height
    last: dict[str, int] = {}
    for j, (sym, i) in enumerate(zip(s["symbol"].to_list(), idx)):
        if sym not in last or i - last[sym] >= 20:
            keep[j] = True
            last[sym] = i
    return keep


def grade_row(tag: str, s: pl.DataFrame) -> dict:
    n = s.height
    e20 = s["e20"].mean() or 0.0
    med = s["r20"].median() or 0.0
    win = (s["r20"] > 0).mean() * 100
    yrs = s.group_by("year").agg(pl.col("r20").mean()).sort("year")
    pos_years = int((yrs["r20"] > 0).sum())
    caps = s.group_by("cap_group").agg(
        pl.len().alias("n"), pl.col("e20").mean().alias("e20")
    ).sort("n", descending=True)
    cap_rows = {r["cap_group"]: (r["n"], r["e20"]) for r in caps.to_dicts() if r["cap_group"]}
    pos_caps = {k: v for k, v in cap_rows.items() if (v[1] or 0) > 0}
    top_share = (max(v[0] * v[1] for v in pos_caps.values()) / sum(v[0] * v[1] for v in pos_caps.values())
                 if pos_caps else 1.0)
    s_dd = s.filter(pl.Series("keep", dedup_mask(s)))
    e20_dd = s_dd["e20"].mean() or 0.0

    checks = {
        "1 n>=1500": n >= 1500,
        "2 e20>+0.8": e20 > 0.8,
        "3 中位>-0.5": med > -0.5,
        "4 胜率>=48": win >= 48,
        "5 2/3年份为正": pos_years >= max(1, int(yrs.height * 2 / 3)),
        "6 非单层独撑": len(pos_caps) >= 2 and top_share <= 0.70,
        "7 去重叠差异<0.3": abs(e20 - e20_dd) < 0.3,
    }
    return {
        "tag": tag, "n": n, "sym": s["symbol"].n_unique(),
        "r5": s["r5"].mean(), "e5": s["e5"].mean(),
        "r10": s["r10"].mean(), "e10": s["e10"].mean(),
        "r20": s["r20"].mean(), "e20": e20, "we20": s["we20"].mean() or 0.0,
        "we5": s["we5"].mean() or 0.0, "med": med, "win": win,
        "r40": s["r40"].mean(), "med40": s["r40"].median(),
        "pos_years": pos_years, "nyears": yrs.height,
        "cap": cap_rows, "top_share": top_share,
        "n_dd": s_dd.height, "e20_dd": e20_dd,
        "pass": sum(checks.values()), "checks": checks,
        "years": list(zip(yrs["year"].to_list(), yrs["r20"].to_list())),
    }


def main() -> None:
    chunks = [year_events(y) for y in range(2015, 2027)]
    ev = pl.concat([c for c in chunks if c is not None])
    print("event rows=%d candidates=%d years=%d\n" % (
        ev.height, ev["cand"].n_unique(), ev["year"].n_unique()))

    results = []
    for tag, _ in conds():
        s = ev.filter(pl.col("cand") == tag)
        if s.height < 20:
            print("%-18s n=%5d 样本不足" % (tag, s.height))
            continue
        r = grade_row(tag, s)
        results.append(r)
        print("%-18s n=%5d 股%4d | 5日%+6.2f(超%+5.2f/层%+5.2f) 20日%+6.2f(超%+5.2f/层%+5.2f) "
              "中位%+6.2f 胜率%4.1f%% | 40日%+6.2f"
              % (r["tag"], r["n"], r["sym"], r["r5"], r["e5"], r["we5"],
                 r["r20"], r["e20"], r["we20"], r["med"], r["win"], r["r40"]))
        print("   分市值: " + ", ".join(
            "%s n=%d e20=%+.2f" % (k, v[0], v[1] or 0) for k, v in r["cap"].items()))
        print("   分年份: " + ", ".join("%d %+.2f" % (y, v) for y, v in r["years"]))
        print("   去重叠 n=%d e20=%+.2f (差 %.2f, 最大层占比 %.0f%%)" % (
            r["n_dd"], r["e20_dd"], abs(r["e20"] - r["e20_dd"]), r["top_share"] * 100))
        print("   门槛 %d/7: %s\n" % (r["pass"],
                                    ", ".join(("OK " if v else "NG ") + k
                                              for k, v in r["checks"].items())))

    # 基线：P0 现行信号 + P1-A 分级
    z = ev.filter(pl.col("cand") == "Z P0突破信号")
    if z.height:
        print("-" * 78)
        print("基线对照（P0 现行信号 / P1-A 分级，2015-2026）")
        for name, sub in [
            ("全部", z),
            ("强（大盘≥300亿）", z.filter(pl.col("signal_grade") == "强")),
            ("一般（中盘50-300亿）", z.filter(pl.col("signal_grade") == "一般")),
        ]:
            if sub.height < 20:
                print(" %-22s n=%5d 样本不足" % (name, sub.height))
                continue
            r = grade_row(name, sub)
            print(" %-22s n=%5d | 5日%+6.2f(超%+5.2f/层%+5.2f) 20日%+6.2f(超%+5.2f/层%+5.2f) "
                  "中位%+6.2f 胜率%4.1f%% 正年份 %d/%d"
                  % (name, r["n"], r["r5"], r["e5"], r["we5"], r["r20"], r["e20"], r["we20"],
                     r["med"], r["win"], r["pos_years"], r["nyears"]))
            print("    分年份: " + ", ".join("%d %+.2f" % (y, v) for y, v in r["years"]))

    print("=" * 78)
    for r in results:
        print("%-18s %s  %d/7  n=%d e20=%+.2f 中位=%+.2f 胜率=%.1f%%"
              % (r["tag"], "PASS" if r["pass"] == 7 else "FAIL", r["pass"],
                 r["n"], r["e20"], r["med"], r["win"]))


if __name__ == "__main__":
    main()
