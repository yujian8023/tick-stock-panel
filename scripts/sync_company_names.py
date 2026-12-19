#!/usr/bin/env python
"""抓取 A 股上市公司全称（东财 F10 公司概况），供「上市公司持股上市公司」层做名称匹配。

输出：data/equity/company_names/part.parquet（symbol, full_name, short_name, as_of）
用法：
    python scripts/sync_company_names.py            # 增量（已有全称的标的跳过）
    python scripts/sync_company_names.py --refresh  # 全量重抓
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import polars as pl

URL = "https://emweb.securities.eastmoney.com/PC_HSF10/CompanySurvey/PageAjax"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
}
CONCURRENCY = 10
TIMEOUT = 12.0

_lock = threading.Lock()


def _code(symbol: str) -> str:
    code, ex = symbol.split(".")
    return f"{ex}{code}"


def fetch_one(client: httpx.Client, symbol: str) -> dict | None:
    for attempt in range(3):
        try:
            r = client.get(URL, params={"code": _code(symbol)})
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            jb = r.json().get("jbzl") or []
            if not jb:
                return None
            row = jb[0]
            full = (row.get("ORG_NAME") or "").strip()
            if not full:
                return None
            return {
                "symbol": symbol,
                "full_name": full,
                "short_name": row.get("SECURITY_NAME_ABBR"),
                "as_of": dt.date.today().isoformat(),
            }
        except Exception:  # noqa: BLE001
            if attempt == 2:
                return None
            time.sleep(0.8 * (attempt + 1))
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/app/data")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    data = Path(args.data)
    out = data / "equity" / "company_names" / "part.parquet"
    inst = pl.read_parquet(data / "instruments" / "instruments.parquet").select(["symbol", "name"])

    done = pl.DataFrame(schema={"symbol": pl.String, "full_name": pl.String,
                                "short_name": pl.String, "as_of": pl.String})
    if out.exists() and not args.refresh:
        done = pl.read_parquet(out)
        have = set(done["symbol"].to_list())
        todo = [s for s in inst["symbol"].to_list() if s not in have]
    else:
        todo = inst["symbol"].to_list()

    print(json.dumps({"todo": len(todo), "cached": done.height}, ensure_ascii=False), flush=True)
    if not todo:
        return 0

    rows: list[dict] = []
    failed = 0
    with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
        with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
            for i, rec in enumerate(pool.map(lambda s: fetch_one(client, s), todo), 1):
                if rec:
                    rows.append(rec)
                else:
                    failed += 1
                if i % 500 == 0:
                    print(json.dumps({"done": i, "ok": len(rows), "failed": failed}, ensure_ascii=False), flush=True)

    fresh = pl.DataFrame(rows, schema={"symbol": pl.String, "full_name": pl.String,
                                       "short_name": pl.String, "as_of": pl.String})
    merged = pl.concat([done, fresh]).unique(subset=["symbol"], keep="last").sort("symbol")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    merged.write_parquet(tmp)
    tmp.replace(out)
    print(json.dumps({"saved": merged.height, "fetched": fresh.height, "failed": failed,
                      "multi_share": merged.height - merged["full_name"].n_unique()},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
