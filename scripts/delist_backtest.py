"""P3 退市规则回测（T01/T02/F01/F04/F03）。

用法：
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_backtest.py
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_backtest.py --since-year 2024
  docker exec -w /app tsp /app/.venv/bin/python /app/scripts/delist_backtest.py --no-write

输出默认写到 ``/app/data/delist/backtest.json``。T01/T02 用日线+历史股本回放，
F01/F04/F03 用锚点前已公告年报回放；召回分母按退市原因拆分。
"""
from __future__ import annotations

import argparse
import json

from app.config import settings
from app.services.delist_backtest import build_backtest, summary_only


def main() -> None:
    parser = argparse.ArgumentParser(description="退市规则回测（T01/T02/F01/F04/F03）")
    parser.add_argument("--since-year", type=int, default=2024)
    parser.add_argument("--no-write", action="store_true", help="只打印，不写 backtest.json")
    args = parser.parse_args()

    result = build_backtest(
        settings.data_dir,
        since_year=args.since_year,
        write=not args.no_write,
    )
    if not result.get("ok"):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        raise SystemExit(1)

    s = result["summary"]
    print("P3 退市规则回测（T01/T02/F01/F04/F03）")
    print(f"样本 {s['cases_total']} 只，行情 {s['with_kline']} 只，锚点 {result['meta']['anchor']}")
    for h in ("60", "30", "20", "10", "5"):
        x = s["horizons"][h]
        print(
            f"T-{h:>2}: 可算 {x['n']:>3} | 低于1元 {x['below_line']:>3} "
            f"({x['below_line_rate']}%) | 临界 {x['critical']:>3} | 触发 {x['triggered']:>3}"
        )
    print(
        f"最后一段跌破1元: {s['final_below']['cases']} 只，"
        f"中位提前 {s['final_below']['median_lead_trading_days']} 个交易日"
    )
    print(
        f"最后一段满足连续面值: {s['final_trigger']['cases']} 只，"
        f"中位提前 {s['final_trigger']['median_lead_trading_days']} 个交易日，"
        f"最后一日才触发 {s['final_trigger']['lead_buckets'].get('0', 0)} 只"
    )
    for r in s["rules"]:
        print(
            f"{r['id']}: {r['status']} 覆盖 {r['coverage']} "
            f"分母 {r.get('denominator', 0)} — {r['note']}"
        )
    print("--- findings ---")
    for line in s["findings"]:
        print(f"- {line}")
    if result["meta"].get("path"):
        print(f"结果: {result['meta']['path']}")
    else:
        print(json.dumps(summary_only(result), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
