"""P3-B 退市样本审计意见回补 CLI。

用法：
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_audit.py
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_audit.py --limit 5
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_audit.py --no-write
"""
from __future__ import annotations

import argparse
import json

from app.config import settings
from app.services.delist_audit import build_audit_backfill


def main() -> None:
    parser = argparse.ArgumentParser(description="退市样本审计意见回补（F04）")
    parser.add_argument("--since-year", type=int, default=2024)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=0.15)
    parser.add_argument("--years-back", type=int, default=2)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()

    out = build_audit_backfill(
        settings.data_dir,
        since_year=args.since_year,
        limit=args.limit,
        sleep=args.sleep,
        write=not args.no_write,
        years_back=args.years_back,
    )
    meta = out["meta"]
    print("P3-B 审计意见回补（F04）")
    print(
        f"样本 {meta['cases']} 只 | 行 {meta['rows']} | 覆盖 {meta['symbols']} 只 | "
        f"年份 {meta['fiscal_years']}"
    )
    print(f"意见分布 {meta['opinion_counts']}")
    print(f"非标(保留/无法/否定) {len(meta['bad_symbols'])} 只")
    print(f"错误 {meta['error_count']}")
    if meta.get("path"):
        print(f"结果: {meta['path']}")
    else:
        print(json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
