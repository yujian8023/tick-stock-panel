"""长窗口周期特征面板：按年分块生成 2015→今年 的 stage/breakout 宽表。

为什么分块：`load_panel` 全量读 2015 以来 2900 个分区约 1600 万行，
加 40+ 个滚动列后内存会顶到宿主机上限（历史记录 exit 137）。分块后单块
约 500 个分区、120 万行，峰值 1.4GB，单块 3 秒即可算完。

关键点：每块都多读前 270 个分区做预热，保证 ma120 / pos250 / box_high_60
在块首不缺失；计算完只保留目标年份的行，预热数据丢弃。

产出：`/app/data/cycle_bt/date=YYYY/part.parquet`，为后续 P1-B 候选回测
提供跨 12 年的统一口径面板（与线上 `cycle_scan` 快照同算法）。

用法：
  docker cp scripts/cycle_backtest_panel.py tsp:/tmp/p.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/p.py --start 2015 --end 2026
  docker exec -w /app tsp /app/.venv/bin/python /tmp/p.py --verify   # 只校验已生成的分区
"""
from __future__ import annotations

import argparse
import glob
import os
import time
from pathlib import Path

import polars as pl

from app.services.cycle_stage import add_features, attach_meta, detect_breakout, score_stages

DATA_DIR = Path("/app/data/kline_daily_enriched")
OUT_ROOT = Path("/app/data/cycle_bt")
# 预热分区数：ma120 需 120、pos250/_max250 需 250、box_high_60 需 61，取 270 留余量
WARMUP = 270

PANEL_COLS = [
    "symbol", "name", "date", "close",
    "stage", "stage_name", "stage_conf", "stage_score", "days_in_stage",
    "pos250", "vol_ratio20", "turnover_rank60", "atr_pct",
    "ret5", "ret20", "ma20", "ma60", "ma120", "ma20_slope5", "ma60_slope5",
    "cap_yi", "cap_group", "breakout", "breakout_signal", "signal_grade",
]


def _files() -> list[str]:
    return sorted(glob.glob(str(DATA_DIR / "date=*" / "*.parquet")))


def _year_bounds(files: list[str], year: int) -> tuple[int, int]:
    """返回该年份在 files 中的 [start, end) 下标。"""
    start = next(i for i, f in enumerate(files) if f"date={year}-" in f)
    end = next((i for i, f in enumerate(files) if f"date={year + 1}-" in f), len(files))
    return start, end


def build_year(files: list[str], year: int) -> pl.DataFrame:
    start, end = _year_bounds(files, year)
    lo = max(0, start - WARMUP)
    chunk = files[lo:end]
    df = pl.read_parquet(chunk)
    df = detect_breakout(score_stages(attach_meta(add_features(df))))
    df = df.filter(pl.col("date").dt.year() == year).select(PANEL_COLS)
    return df.sort(["symbol", "date"])


def run(start: int, end: int, force: bool) -> None:
    files = _files()
    t_all = time.time()
    for year in range(start, end + 1):
        out = OUT_ROOT / f"date={year}" / "part.parquet"
        if out.exists() and not force:
            print(f"{year} 已存在, 跳过 (--force 可重算)")
            continue
        t0 = time.time()
        df = build_year(files, year)
        out.parent.mkdir(parents=True, exist_ok=True)
        df.write_parquet(out)
        sig = df.filter(pl.col("breakout_signal") == True).height  # noqa: E712
        strong = df.filter(pl.col("signal_grade") == "强").height
        print(
            f"{year} rows={df.height} dates={df['date'].n_unique()} "
            f"breakout={df.filter(pl.col('breakout') == True).height} signal={sig} strong={strong} "
            f"cost={time.time() - t0:.1f}s size={os.path.getsize(out) / 1048576:.0f}MB"
        )
    print(f"total {time.time() - t_all:.1f}s -> {OUT_ROOT}")


def verify() -> None:
    parts = sorted(glob.glob(str(OUT_ROOT / "date=*" / "part.parquet")))
    total = 0
    for p in parts:
        df = pl.read_parquet(p)
        total += df.height
        nul = df.filter(pl.col("breakout_signal") == True).filter(  # noqa: E712
            pl.col("signal_grade").is_null()
        ).height
        print(
            f"{p.split('date=')[1][:4]} rows={df.height} dates={df['date'].n_unique()} "
            f"pos250_null={df['pos250'].is_null().sum()} grade_null_on_signal={nul}"
        )
    print(f"parts={len(parts)} rows={total}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=2015)
    ap.add_argument("--end", type=int, default=2026)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    if args.verify:
        verify()
    else:
        run(args.start, args.end, args.force)


if __name__ == "__main__":
    main()
