"""全市场年报审计意见采集 CLI（F04）。

用法：
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_market_audit.py
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_market_audit.py --years 2024 2025
"""
from __future__ import annotations

import argparse

from app.config import settings
from app.services.delist_audit import build_market_audit


def main() -> None:
    parser = argparse.ArgumentParser(description="全市场年报审计意见采集（F04）")
    parser.add_argument("--years", type=int, nargs="+", default=[2023, 2024, 2025])
    parser.add_argument("--page-size", type=int, default=500)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()

    out = build_market_audit(
        settings.data_dir,
        years=args.years,
        page_size=args.page_size,
        write=not args.no_write,
    )
    meta = out["meta"]
    print("P3-C 全市场年报审计意见（F04）")
    print(
        f"年份 {meta['years']} | 行 {meta['rows']} | 覆盖 {meta['symbols']} 只 | "
        f"非标行 {meta['bad_rows']}"
    )
    print(f"意见分布 {meta['opinion_counts']}")
    print(f"错误 {meta['error_count']}")
    if meta.get("path"):
        print(f"结果: {meta['path']}")


if __name__ == "__main__":
    main()
