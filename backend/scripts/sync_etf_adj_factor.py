#!/usr/bin/env python
"""同步 ETF 除权因子并重算 ETF enriched（可重复执行）。

ETF 因子来源是天天基金分红送配页 + 本地日K前收盘（见
`app/services/etf_adj_factor.py`）。新因子写入后，所有历史 ETF 复权价都会
变化，必须用完整本地历史重算 enriched，否则只有新分区是复权价。

用法（容器内 /app 目录）：
    .venv/bin/python -m scripts.sync_etf_adj_factor
    .venv/bin/python -m scripts.sync_etf_adj_factor --no-recompute
"""
from __future__ import annotations

import argparse
import logging

import polars as pl

from app.indicators.pipeline import compute_enriched
from app.services import etf_adj_factor, index_sync
from app.services.etf_flow import CORE_ETFS
from app.tickflow.repository import DataStore, KlineRepository

logger = logging.getLogger(__name__)


def core_etf_symbols() -> list[str]:
    return sorted(
        code + (".SH" if code.startswith(("51", "56", "58")) else ".SZ")
        for code, _ in CORE_ETFS
    )


def _recompute_etf_enriched(repo: KlineRepository, symbols: list[str]) -> int:
    daily_dir = repo.store.data_dir / "kline_etf_daily"
    if not daily_dir.exists():
        logger.warning("本地没有 kline_etf_daily, 跳过 enriched 重算")
        return 0
    from app.parquet import scan_daily_parquet

    hist = (
        scan_daily_parquet((daily_dir / "**" / "*.parquet").as_posix())
        .filter(pl.col("symbol").is_in(symbols))
        .collect()
    )
    if hist.is_empty():
        return 0
    factors = index_sync._load_etf_factors(repo)
    enriched = compute_enriched(hist, factors=factors, instruments=None, drop_halt=False)
    repo.append_etf_enriched(enriched)
    repo.refresh_index_views()
    logger.info("ETF enriched 重算完成: %d 只 / %d 行", len(symbols), enriched.height)
    return enriched.height


def main() -> int:
    parser = argparse.ArgumentParser(description="同步 ETF 除权因子并重算 enriched")
    parser.add_argument("--no-recompute", action="store_true", help="只写因子, 不重算 enriched")
    args = parser.parse_args()

    repo = KlineRepository(DataStore())
    symbols = core_etf_symbols()
    added, affected, ok = etf_adj_factor.sync_from_fund_pages(repo, symbols)
    logger.info("ETF 因子同步: 源可用=%s 新增=%d 行 受影响=%d 只", ok, added, len(affected))
    if not ok:
        logger.error("天天基金分红页不可用, 未写入因子")
        return 2
    if args.no_recompute:
        return 0
    if not (added or affected):
        logger.info("没有新事件, 跳过 enriched 重算")
        return 0
    rows = _recompute_etf_enriched(repo, symbols)
    return 0 if rows else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    raise SystemExit(main())
