"""扣除后营业收入解析 CLI。

用法：
  docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_deducted_revenue.py --years 2025
  docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_deducted_revenue.py --years 2022 2023 2024 --symbols 603133.SH
"""
from __future__ import annotations

import argparse

from app.config import settings
from app.services.delist_deducted_revenue import build_deducted_revenue


def main() -> None:
    parser = argparse.ArgumentParser(description="扣除后营业收入解析")
    parser.add_argument("--years", type=int, nargs="+", default=[2025])
    parser.add_argument("--symbols", nargs="+", default=None)
    parser.add_argument("--max-multiple", type=float, default=2.0)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--no-merge", action="store_true")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()

    out = build_deducted_revenue(
        settings.data_dir,
        years=args.years,
        symbols=args.symbols,
        max_multiple=args.max_multiple,
        workers=args.workers,
        merge=not args.no_merge,
        write=not args.no_write,
    )
    meta = out["meta"]
    print("P3-C 扣除后营业收入")
    print(
        f"请求 {meta['requested']} 份 | 本次成功 {meta['run_parsed']} | "
        f"累计覆盖 {meta['symbols']} 只 | 本次错误 {meta['run_error_count']} | "
        f"累计错误行 {meta['error_count']}"
    )
    print(f"方法 {meta['methods']}")
    if meta.get("errors"):
        print("失败样例", meta["errors"][:5])
    if meta.get("path"):
        print(f"结果: {meta['path']}")


if __name__ == "__main__":
    main()
