"""P3-1B 退市样本数据回补 CLI。

用法：
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_backfill.py
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_backfill.py --since-year 2024
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_backfill.py --limit 5

输出：
  /app/data/delist/reasons.parquet
  /app/data/delist/financials_annual.parquet
  /app/data/delist/shares.parquet
  /app/data/delist/backfill.json
"""
from __future__ import annotations

import argparse
import json
import logging

from app.config import settings
from app.services.delist_backfill import build_backfill


def main() -> None:
    parser = argparse.ArgumentParser(description="退市样本原因/年报/股本回补")
    parser.add_argument("--since-year", type=int, default=2024)
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 只，用于抽样验证")
    parser.add_argument("--sleep", type=float, default=0.15, help="每只之间暂停秒数")
    parser.add_argument("--no-write", action="store_true")
    parser.add_argument("--only-reasons", action="store_true", help="复用已落盘年报/股本，只重跑原因")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = build_backfill(
        settings.data_dir,
        since_year=args.since_year,
        limit=args.limit,
        sleep=args.sleep,
        write=not args.no_write,
        only_reasons=args.only_reasons,
    )
    if not result.get("ok"):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        raise SystemExit(1)

    m = result["meta"]
    print("P3-1B 退市样本回补")
    print(
        f"样本 {m['cases']} | 原因 {m['reason_symbols']} | 年报标的 {m['financial_annual_symbols']} "
        f"| 股本标的 {m['share_symbols']} | 未识别 {m.get('reason_unavailable', 0)} | 错误 {m['error_count']}"
    )
    print("退市原因:", json.dumps(m["reason_breakdown"], ensure_ascii=False, sort_keys=True))
    if m.get("path"):
        print("输出:", m["path"])
    else:
        print(json.dumps(m, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
