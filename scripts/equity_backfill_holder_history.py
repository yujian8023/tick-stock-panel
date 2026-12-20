#!/usr/bin/env python3
"""全市场回补十大股东历史（东财 F10 单股接口一次返回 12–18 期）。

现有 `financials/holders` 只有 4 期全市场整表；本脚本按标的逐只补齐历史，
用于股东时间线（连续持有期数 / 首次进入 / 清仓退出）。

- 并发 3，单只约 0.2 秒；5,600 只约 6–8 分钟；
- 每 400 只落盘一次（增量合并），失败不阻塞其它标的；
- 已够期数（默认 ≥8 期）的标的默认跳过，`--force` 可重抓；
- 写 `_em_meta.json` 的交集字段与「按需补齐」共用，互不破坏。

用法（容器内）：
  python3 scripts/equity_backfill_holder_history.py [--workers 3] [--chunk 400] [--min-periods 8]
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path

import polars as pl

DEFAULT_DATA = Path("/app/data")


def load_holders(data_dir: Path) -> pl.DataFrame:
    path = data_dir / "financials" / "holders" / "part.parquet"
    if not path.exists():
        return pl.DataFrame()
    return pl.read_parquet(path)


def write_holders(data_dir: Path, df: pl.DataFrame) -> None:
    path = data_dir / "financials" / "holders" / "part.parquet"
    tmp = path.with_suffix(".tmp")
    df.sort(["symbol", "board", "period_end", "rank"], descending=[False, False, True, False]).write_parquet(tmp)
    tmp.replace(path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--chunk", type=int, default=400)
    ap.add_argument("--min-periods", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只（调试）")
    ap.add_argument("--force", action="store_true", help="已够期数也重抓")
    args = ap.parse_args()

    from app.services.share_capital_em import is_etf_symbol
    from app.services.share_holders_em import BOARDS, _fetch_board, _load_meta, _save_meta

    started = time.time()
    existing = load_holders(args.data_dir)
    per = existing.group_by("symbol").agg(pl.col("period_end").n_unique().alias("n"))
    have = {r["symbol"]: r["n"] for r in per.iter_rows(named=True)}

    # 只回补主板/创业板/科创板普通股；B 股、ETF 跳过
    universe = sorted(
        s for s in existing["symbol"].unique().to_list()
        if not s.endswith(".BJ") and not is_etf_symbol(s)
    )
    todo = [
        s for s in universe
        if args.force or have.get(s, 0) < args.min_periods
    ]
    if args.limit:
        todo = todo[: args.limit]
    print(f"标的 {len(universe)} 只，需回补 {len(todo)} 只，并发 {args.workers}", flush=True)

    meta = _load_meta(args.data_dir)
    done = ok = failed = 0
    buffer: list[pl.DataFrame] = []

    def fetch(symbol: str):
        frames = [_fetch_board(symbol, b) for b in BOARDS]
        frames = [f for f in frames if not f.is_empty()]
        return symbol, (pl.concat(frames, how="diagonal_relaxed") if frames else None)

    def flush() -> None:
        nonlocal buffer, existing
        if not buffer:
            return
        incoming = pl.concat(buffer, how="diagonal_relaxed")
        syms = incoming["symbol"].unique().to_list()
        base = existing.filter(~pl.col("symbol").is_in(syms)) if not existing.is_empty() else existing
        merged = pl.concat([base, incoming], how="diagonal_relaxed") if not base.is_empty() else incoming
        write_holders(args.data_dir, merged)
        existing = merged
        buffer = []
        _save_meta(args.data_dir, meta)
        print(f"  落盘：累计 {merged.height} 行 / {merged['symbol'].n_unique()} 只", flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(fetch, s): s for s in todo}
        for fut in as_completed(futures):
            symbol = futures[fut]
            done += 1
            try:
                symbol, incoming = fut.result()
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"  ✗ {symbol}: {type(e).__name__}", flush=True)
                continue
            if incoming is None or incoming.is_empty():
                failed += 1
                continue
            ok += 1
            buffer.append(incoming)
            meta[symbol] = {
                "fetched_at": datetime.now(UTC).isoformat(),
                "rows": incoming.height,
                "periods": incoming["period_end"].n_unique(),
            }
            if len(buffer) >= args.chunk:
                flush()

    flush()
    elapsed = time.time() - started
    summary = {
        "ok": ok,
        "failed": failed,
        "elapsed_seconds": round(elapsed, 1),
        "rows": existing.height,
        "symbols": existing["symbol"].n_unique(),
        "periods": sorted(map(str, existing["period_end"].unique())),
    }
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
