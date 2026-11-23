"""六阶段组合层回测：市值分层、日频轮动、20 日调仓、开盘可成交性。

分工：
  1. split   —— 阶段 × 市值（大盘/中盘/小盘）的未来 20 日均值/胜率/超额
  2. daily   —— 日频轮动：t 日收盘按阶段选池，t+1 开盘买、收盘卖（含换手成本）
  3. period  —— 每 20 个交易日调仓一次、持有 20 日、双边 0.2%/期
  4. gap     —— 拆解隔夜跳空：开盘买（close→next open→next close）与收盘买的可成交性

统一口径：
  - 阶段判定用 `score_stages()`（与 /cycle 页面一致，未平滑）；stage 为 null（数据不足）剔除。
  - 无未来函数：t 日收盘后算阶段，t+1 开盘执行。
  - 收益 winsor：日频 ±35%，20 日 ±100%，避免新股/上市首日极端值污染均值。
  - 严格 T+1：要求下一行日期差 <= 4 个自然日（跨长假视为断点剔除）。

用法（容器内）：
  docker cp scripts/cycle_stage_portfolio.py tsp:/tmp/pf.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/pf.py [--detail] [--tail-files 560]
"""
from __future__ import annotations

import argparse
import sys

import polars as pl

sys.path.insert(0, "/app")

from app.services.cycle_stage import (  # noqa: E402
    add_features,
    attach_meta,
    load_panel,
    score_stages,
)

STAGES = {1: "酝酿", 2: "启动", 3: "主升", 4: "狂热", 5: "退潮", 6: "磨底"}
CAPS = ("大盘", "中盘", "小盘")


def build(tail_files: int) -> pl.DataFrame:
    df = load_panel(None, tail_files=tail_files)
    df = score_stages(attach_meta(add_features(df)))
    df = df.select(
        ["symbol", "date", "stage", "stage_conf", "cap_group", "open", "close"]
    ).sort(["symbol", "date"])

    df = df.with_columns(
        [
            pl.col("open").shift(-1).over("symbol").alias("no"),
            pl.col("close").shift(-1).over("symbol").alias("nc"),
            pl.col("date").shift(-1).over("symbol").alias("nd"),
        ]
    )
    df = df.with_columns(
        [
            ((pl.col("close").shift(-20).over("symbol") / pl.col("close") - 1) * 100).alias("r20"),
            ((pl.col("no") / pl.col("close") - 1) * 100).alias("gap"),
            ((pl.col("nc") / pl.col("no") - 1) * 100).alias("intra"),
            ((pl.col("nc") / pl.col("close") - 1) * 100).alias("c2c"),
        ]
    )
    strict = (pl.col("nd") - pl.col("date")).dt.total_days() <= 4
    df = df.filter(strict)
    return df.with_columns(
        [
            pl.col("r20").clip(-100, 100).alias("rw"),
            pl.col("intra").clip(-35, 35).alias("intra_w"),
        ]
    )


def split_table(d: pl.DataFrame) -> None:
    print("\n== 阶段 × 市值（未来 20 日）==")
    v = d.filter(pl.col("stage").is_not_null() & pl.col("r20").is_not_null())
    b = v.group_by("date").agg(pl.col("r20").mean().alias("b20"))
    v = v.join(b, on="date", how="left").with_columns((pl.col("r20") - pl.col("b20")).alias("ex20"))
    print("%-4s %-4s %8s %7s %6s %7s" % ("阶段", "市值", "样本", "20均", "胜率", "超额"))
    for sid, name in STAGES.items():
        for cg in CAPS:
            g = v.filter((pl.col("stage") == sid) & (pl.col("cap_group") == cg))
            r = g["r20"].drop_nulls()
            if r.len() < 50:
                continue
            print(
                "%-4s %-4s %8d %+7.2f %5.1f%% %+7.2f"
                % (name, cg, r.len(), r.mean(), (r > 0).mean() * 100, g["ex20"].mean())
            )


def daily_table(d: pl.DataFrame, cost_bp: float = 10.0) -> None:
    pools = {
        "全市场": pl.col("stage").is_not_null(),
        "磨底": pl.col("stage") == 6,
        "磨底-小盘": (pl.col("stage") == 6) & (pl.col("cap_group") == "小盘"),
        "磨底-中盘": (pl.col("stage") == 6) & (pl.col("cap_group") == "中盘"),
        "磨底-大盘": (pl.col("stage") == 6) & (pl.col("cap_group") == "大盘"),
        "高置信退潮": (pl.col("stage") == 5) & (pl.col("stage_conf") == "高"),
        "磨底+高置信退潮": (pl.col("stage") == 6)
        | ((pl.col("stage") == 5) & (pl.col("stage_conf") == "高")),
        "主升": pl.col("stage") == 3,
        "启动": pl.col("stage") == 2,
        "小盘全部": pl.col("cap_group") == "小盘",
    }

    def line(label: str, daily: pl.DataFrame, fee_bp: float) -> None:
        # daily["r"] 已是百分比单位，fee_bp 为 bp/日（10bp = 0.10%）
        r = (daily["r"] - fee_bp / 100) / 100
        cum = (1 + r).cum_prod()
        dd = (cum / cum.cum_max() - 1).min()
        sh = r.mean() / r.std() * 252 ** 0.5 if r.std() > 0 else 0
        print(
            "%-16s %4d日 总%+8.1f%% 年化%+8.1f%% 回撤%7.1f%% 夏普%5.2f 日胜%5.1f%% 池%6.1f"
            % (
                label,
                len(r),
                (cum[-1] - 1) * 100,
                (cum[-1] ** (252 / len(r)) - 1) * 100,
                dd * 100,
                sh,
                (r > 0).mean() * 100,
                daily["n"].mean(),
            )
        )

    print("\n== 日频轮动（不计成本）==")
    for name, cond in pools.items():
        g = d.filter(cond & pl.col("intra_w").is_not_null())
        daily = g.group_by("date").agg(pl.col("intra_w").mean().alias("r"), pl.len().alias("n")).sort("date")
        line(name, daily, 0.0)

    print(
        "\n== 日频轮动（扣双边 %.0fbp/日，日度全换手）==" % cost_bp
    )
    for name in ("磨底", "磨底-小盘", "磨底+高置信退潮", "启动", "全市场"):
        g = d.filter(pools[name] & pl.col("intra_w").is_not_null())
        daily = g.group_by("date").agg(pl.col("intra_w").mean().alias("r"), pl.len().alias("n")).sort("date")
        line(name, daily, cost_bp)


def period_table(d: pl.DataFrame, detail: bool = False) -> None:
    valid = d.filter(pl.col("stage").is_not_null() & pl.col("r20").is_not_null())
    dates = sorted(valid["date"].unique().to_list())
    pools = {
        "磨底": pl.col("stage") == 6,
        "磨底-小盘": (pl.col("stage") == 6) & (pl.col("cap_group") == "小盘"),
        "磨底-中盘": (pl.col("stage") == 6) & (pl.col("cap_group") == "中盘"),
        "磨底-大盘": (pl.col("stage") == 6) & (pl.col("cap_group") == "大盘"),
        "高置信退潮": (pl.col("stage") == 5) & (pl.col("stage_conf") == "高"),
        "磨底+高置信退潮": (pl.col("stage") == 6)
        | ((pl.col("stage") == 5) & (pl.col("stage_conf") == "高")),
        "全市场": pl.col("stage").is_not_null(),
        "启动": pl.col("stage") == 2,
    }

    def run(label: str, cond, cost_pct: float = 0.2) -> None:
        g = valid.filter(cond)
        pts = []
        base = []
        for i in range(0, len(dates) - 20, 20):
            s = g.filter(pl.col("date") == dates[i])
            if s.height < 5:
                continue
            pts.append((dates[i], dates[i + 20], s["rw"].mean() - cost_pct, s["rw"].median(), s.height))
            base.append(valid.filter(pl.col("date") == dates[i])["rw"].mean())
        if not pts:
            return
        r = [p[2] / 100 for p in pts]
        eq = (1 + pl.Series(r)).cum_prod()
        dd = (eq / eq.cum_max() - 1).min()
        sh = pl.Series(r).mean() / pl.Series(r).std() * 12 ** 0.5 if pl.Series(r).std() > 0 else 0
        bc = 1.0
        for x in base:
            bc *= 1 + x / 100
        print(
            "%-16s %2d期 总%+8.1f%% 年化%+8.1f%% 回撤%7.1f%% 夏普%5.2f 均池%6.1f | 同期基准%+8.1f%%"
            % (label, len(r), (eq[-1] - 1) * 100, (eq[-1] ** (12 / len(r)) - 1) * 100, dd * 100, sh,
               pl.Series([p[4] for p in pts]).mean(), (bc - 1) * 100)
        )
        if detail:
            for p in pts:
                print("   %s -> %s n=%5d 均%+7.2f%% 中位%+7.2f%%" % (p[0], p[1], p[4], p[3], p[3]))

    print("\n== 20 日调仓（扣双边 0.2%%/期），有效区间 %s ~ %s（%d 个交易日）=="
          % (dates[0], dates[-1], len(dates)))
    print("%-16s %4s %10s %10s %9s %7s %8s" % ("组合", "期数", "总收益", "年化", "回撤", "夏普", "基准"))
    for name, cond in pools.items():
        run(name, cond)


def gap_table(d: pl.DataFrame) -> None:
    pools = {
        "全市场": pl.col("stage").is_not_null(),
        "启动": pl.col("stage") == 2,
        "磨底": pl.col("stage") == 6,
        "磨底-小盘": (pl.col("stage") == 6) & (pl.col("cap_group") == "小盘"),
        "主升": pl.col("stage") == 3,
    }
    print("\n== 次日跳空与开盘可成交性 ==")
    print("%-12s %7s %8s %9s %9s %10s %9s" % ("池", "n", "gap均", "隔夜涨停", "日内均", "收盘买均", "开买胜率"))
    for name, cond in pools.items():
        g = d.filter(cond & pl.col("intra").is_not_null())
        lim = (g["gap"] >= 9.8).mean() * 100
        print(
            "%-12s %7d %+7.2f%% %8.1f%% %+8.3f%% %+9.3f%% %8.1f%%"
            % (name, g.height, g["gap"].mean(), lim, g["intra"].mean(), g["c2c"].mean(),
               (g["intra"] > 0).mean() * 100)
        )

    print("\n启动池：次日开盘涨幅分档 → 日内收益")
    g = d.filter((pl.col("stage") == 2) & pl.col("intra").is_not_null())
    for lo, hi in [(-100, 0), (0, 2), (2, 5), (5, 9.8), (9.8, 100)]:
        s = g.filter((pl.col("gap") >= lo) & (pl.col("gap") < hi))
        if s.height < 20:
            continue
        print(
            " gap %+5.1f%%~%+5.1f%%: n=%5d 日内%+7.3f%% 收盘买%+7.3f%%"
            % (lo, hi, s.height, s["intra"].mean(), s["c2c"].mean())
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tail-files", type=int, default=560,
                    help="日线分区数；必须 >= 统计天数 + 250，否则 pos250 预热不足")
    ap.add_argument("--detail", action="store_true", help="输出 20 日调仓逐期明细")
    args = ap.parse_args()

    d = build(args.tail_files)
    print("面板 %d 行 / %d 日 / %s ~ %s" % (d.height, d["date"].n_unique(), d["date"].min(), d["date"].max()))
    split_table(d)
    daily_table(d)
    period_table(d, args.detail)
    gap_table(d)


if __name__ == "__main__":
    main()
