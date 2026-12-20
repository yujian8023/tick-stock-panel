#!/usr/bin/env python3
"""股东变动历史可行性探查：只读 holders parquet，可选抽样打东财单股接口。

回答三个问题：
1. 本地 `financials/holders` 现有多少期、全市场覆盖如何（决定「零回补版」能做什么）；
2. 最近两期十大股东名单的换手（新进/退出中位数），以及共同股东在近 4 期的持续性
   （决定「持续期数」能不能当权重维度）；
3. 单股接口一次能回补多少期、耗时多少（决定全市场回补成本）。

用法（容器内，数据挂载在 /app/data）：
  python3 scripts/equity_holder_history_probe.py
  python3 scripts/equity_holder_history_probe.py --probe-api 600519.SH,000881.SZ,301516.SZ
"""
from __future__ import annotations

import argparse
import itertools
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

import polars as pl

DEFAULT_DATA = Path("/app/data")
HOLDERS = Path("financials") / "holders" / "part.parquet"


def load(data_dir: Path) -> pl.DataFrame:
    path = data_dir / HOLDERS
    df = pl.read_parquet(path)
    return df.filter(pl.col("board") == "total")


def coverage(df: pl.DataFrame) -> dict:
    per = df.group_by("symbol").agg(pl.col("period_end").n_unique().alias("n"))
    counts = {int(r["n"]): int(r["len"]) for r in per.group_by("n").agg(pl.len()).iter_rows(named=True)}
    by_period = [
        {"period": str(r["period_end"]), "symbols": int(r["syms"])}
        for r in df.group_by("period_end")
        .agg(pl.col("symbol").n_unique().alias("syms"))
        .sort("period_end")
        .iter_rows(named=True)
    ]
    periods = sorted(df["period_end"].unique())
    return {
        "symbols": per.height,
        "periods": [str(p) for p in periods],
        "periods_per_symbol": dict(sorted(counts.items())),
        "symbols_by_period": by_period,
    }


def churn(df: pl.DataFrame, periods: list) -> dict:
    """最近两期名单对比：新进/退出家数的分布。"""
    lo, hi = periods[-2], periods[-1]
    piv = (
        df.filter(pl.col("period_end").is_in([lo, hi]))
        .group_by(["symbol", "period_end"])
        .agg(pl.col("holder_name").unique().alias("names"))
        .pivot(values="names", index="symbol", on="period_end")
    )
    rows = []
    for r in piv.iter_rows(named=True):
        prev = set(r.get(str(lo)) or [])
        cur = set(r.get(str(hi)) or [])
        if prev and cur:
            rows.append((len(cur - prev), len(prev - cur)))
    if not rows:
        return {"sample": 0}
    zero = sum(1 for a, b in rows if a == 0 and b == 0)
    return {
        "sample": len(rows),
        "new_median": statistics.median([a for a, _ in rows]),
        "exit_median": statistics.median([b for _, b in rows]),
        "no_change_ratio": round(zero / len(rows), 3),
    }


def persistence(df: pl.DataFrame, periods: list, max_holdings: int = 30) -> dict:
    """最近一期共同产业股东对，在近 4 期里同时持有的期数分布。"""
    rows = df.select(["period_end", "holder_name", "symbol"]).unique().rows()
    have = {(str(p), h, s) for p, h, s in rows}
    latest = str(periods[-1])
    h2s: dict[str, set] = defaultdict(set)
    for p, h, s in rows:
        if str(p) == latest:
            h2s[h].add(s)
    cand = []
    for h, syms in h2s.items():
        if not (h.endswith("有限公司") or "集团" in h):
            continue
        if 2 <= len(syms) <= max_holdings:
            cand += [(h, x, y) for x, y in itertools.combinations(sorted(syms), 2)]
    dist: dict[int, int] = defaultdict(int)
    for h, x, y in cand:
        n = sum(1 for p in periods if (str(p), h, x) in have and (str(p), h, y) in have)
        dist[n] += 1
    total = len(cand) or 1
    return {
        "candidate_pairs": len(cand),
        "quarters_held": dict(sorted(dist.items())),
        "ge3_ratio": round(sum(v for k, v in dist.items() if k >= 3) / total, 3),
        "only1_ratio": round(dist.get(1, 0) / total, 3),
    }


def probe_api(symbols: list[str]) -> list[dict]:
    from app.services.share_holders_em import _fetch_board

    out = []
    for s in symbols:
        t0 = time.time()
        df = _fetch_board(s, "total")
        dt = time.time() - t0
        n = df["period_end"].n_unique() if "period_end" in df.columns else 0
        out.append(
            {
                "symbol": s,
                "periods": int(n),
                "rows": df.height,
                "first": str(df["period_end"].min()) if n else None,
                "last": str(df["period_end"].max()) if n else None,
                "seconds": round(dt, 2),
            }
        )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--probe-api", default="", help="逗号分隔的代码，抽样打东财接口")
    args = ap.parse_args()

    df = load(args.data_dir)
    cov = coverage(df)
    periods = sorted(df["period_end"].unique().to_list())  # Date，供 is_in / pivot 使用
    recent = periods[-4:]
    out = {
        "coverage": cov,
        "churn_last_two": churn(df, periods),
        "persistence_last4": persistence(df, recent),
    }
    if args.probe_api:
        out["api_probe"] = probe_api([s.strip() for s in args.probe_api.split(",") if s.strip()])
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
