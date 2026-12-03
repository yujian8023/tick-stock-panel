#!/usr/bin/env python
"""一次性回补指数日K — 指定代码 + 指定窗口。

适用场景:
  1. 新入指数维表的代码, 历史窗口没拉过(如 2026-11-14 新增的 932000/988xxx);
  2. 债券指数零成交日曾被停牌过滤丢弃, 修复过滤后需要把历史空洞补回来
     (如 399289.SZ 碳中和债 / 399299.SZ 深信中低)。

走 sync_and_persist_index_daily -> merge-upsert(symbol+date 去重), 可重复执行。
窗口长度建议 >= 400 天, 否则 MA250 等指标在窗口前端是空值。

用法(容器内, /app 目录):
    .venv/bin/python -m scripts.backfill_index_daily \\
        --symbols 399289.SZ,399299.SZ --start 2023-01-01
    .venv/bin/python -m scripts.backfill_index_daily \\
        --symbols 932000.SH,988006.SZ --start 2025-11-01 --end 2026-11-14
"""
from __future__ import annotations

import argparse
import logging
from datetime import datetime, time, timedelta

from app.market_time import CN_TZ
from app.services import index_sync
from app.tickflow.capabilities import Cap
from app.tickflow.policy import detect_capabilities
from app.tickflow.repository import DataStore, KlineRepository

logger = logging.getLogger(__name__)


def _parse_day(raw: str, *, end_of_day: bool = False) -> datetime:
    day = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=CN_TZ)
    return datetime.combine(day.date(), time(15, 30) if end_of_day else time(0, 0), tzinfo=CN_TZ)


def main() -> int:
    parser = argparse.ArgumentParser(description="回补指定指数的日K")
    parser.add_argument("--symbols", required=True, help="逗号分隔, 例: 399289.SZ,399299.SZ")
    parser.add_argument("--start", required=True, help="起始日 YYYY-MM-DD(建议 >=400 天前)")
    parser.add_argument("--end", default=None, help="结束日 YYYY-MM-DD, 默认今天 15:30")
    args = parser.parse_args()

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        parser.error("--symbols 不能为空")

    start_time = _parse_day(args.start)
    end_time = _parse_day(args.end, end_of_day=True) if args.end else datetime.now(tz=CN_TZ)
    if start_time >= end_time:
        parser.error("--start 必须早于 --end")

    if (end_time - start_time).days < 260:
        logger.warning("回补窗口仅 %d 天, MA250 在前段会是空值", (end_time - start_time).days)

    capset = detect_capabilities(force=False)
    if capset is None or not capset.has(Cap.KLINE_DAILY_BATCH):
        logger.error("当前档位无日K批量权限, 退出")
        return 2

    repo = KlineRepository(DataStore())
    logger.info("回补 %d 只指数: %s ~ %s", len(symbols), start_time.date(), end_time.date())
    rows = index_sync.sync_and_persist_index_daily(
        repo,
        capset,
        start_date=start_time,
        end_date=end_time,
        symbols_override=symbols,
    )
    logger.info("回补完成: %d 行", rows)
    return 0 if rows else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    raise SystemExit(main())
