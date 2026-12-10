"""一次性回补双低策略数据：标的池 + 转债日线 + 当日快照。

用法（容器内）::

    /app/.venv/bin/python -m app.scripts.cb_backfill --datalen 800 --sleep 0.6

先跑标的池与快照，再逐只回补日线；日线可重复执行（按主键 upsert）。
"""
from __future__ import annotations

import argparse
import json

from app.services import convertible_bond_data as cb_data


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--datalen", type=int, default=800, help="每只转债回补的日线根数")
    ap.add_argument("--sleep", type=float, default=0.6, help="逐只请求间隔（秒）")
    ap.add_argument("--skip-kline", action="store_true", help="只做标的池与快照")
    ap.add_argument("--codes", default="", help="逗号分隔，只回补指定券")
    args = ap.parse_args()

    out = {}
    out["instruments"] = cb_data.sync_instruments()
    out["snapshot"] = cb_data.sync_snapshot()
    if not args.skip_kline:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None
        out["kline"] = cb_data.sync_kline(codes=codes, datalen=args.datalen, sleep=args.sleep)
        out["amount"] = cb_data.fill_amount_est()
    out["health"] = cb_data.health()
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
