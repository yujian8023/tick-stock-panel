#!/usr/bin/env python3
"""从东财数据中心批量拉取「股票→概念板块」关系，生成 AI 助手概念快照。

为什么换源:
- `api/qt/clist/get?fs=b:BKxxxx`（板块成分）在东财限流后持续空响应，
  网页端自己的概念列表也加载失败；不能作为稳定采集入口。
- `datacenter-web.eastmoney.com/api/data/v1/get` 的
  `RPT_F10_CORETHEME_BOARDTYPE` 报表可一次分页返回全市场股票-板块关系，
  `NEW_BOARD_CODE` 与概念板块清单的 BK 代码可直接对齐，不受 clist 限流影响。

输出:
- `ext_data/ext_gn_em/part.parquet`（全部概念板块都有成员才写正式文件）
- `ext_data/ext_gn_em/part.partial.parquet`（有缺口时写）
- `ext_data/ext_gn_em/meta.json`

用法:
    python scripts/pull_concept_em_datacenter.py --data-dir /app/data
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import requests

REPORT_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORT_NAME = "RPT_F10_CORETHEME_BOARDTYPE"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
_LOCK = threading.Lock()
_LAST = [0.0]
_RATE = 5.0


def _throttle() -> None:
    with _LOCK:
        interval = 1.0 / max(0.5, _RATE)
        wait = interval - (time.time() - _LAST[0])
        if wait > 0:
            time.sleep(wait)
        _LAST[0] = time.time()


def _fetch_page(page: int, page_size: int) -> dict:
    last: Exception | None = None
    for attempt in range(4):
        _throttle()
        try:
            resp = requests.get(
                REPORT_URL,
                params={
                    "reportName": REPORT_NAME,
                    "columns": "ALL",
                    "pageNumber": page,
                    "pageSize": page_size,
                    "sortColumns": "SECURITY_CODE",
                    "sortTypes": "1",
                },
                headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/"},
                timeout=30,
            )
            resp.raise_for_status()
            payload = resp.json()
            if not payload.get("success"):
                raise RuntimeError(f"report 返回失败: {payload.get('message')}")
            return payload["result"]
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(min(20, 2 ** attempt))
    raise RuntimeError(f"page={page} 请求失败: {last}")


def main() -> int:
    global _RATE
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="/app/data")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--rate", type=float, default=5.0)
    parser.add_argument("--page-size", type=int, default=1000)
    parser.add_argument("--max-pages", type=int, default=0, help="只抓前 N 页，用于验证")
    args = parser.parse_args()
    _RATE = max(0.5, args.rate)
    data_dir = Path(args.data_dir)
    out_dir = data_dir / "ext_data" / "ext_gn_em"
    boards_path = out_dir / "boards.parquet"
    if not boards_path.exists():
        print(f"缺少概念板块清单 {boards_path}", file=sys.stderr)
        return 2
    boards = pl.read_parquet(boards_path, columns=["code", "name"]).to_dicts()
    board_names = {str(row["code"]): str(row["name"]) for row in boards}
    print(f"boards={len(board_names)}")

    started = time.time()
    first = _fetch_page(1, args.page_size)
    pages = int(first["pages"])
    if args.max_pages:
        pages = min(pages, args.max_pages)
    print(f"pages={pages} page_size={args.page_size}")
    rows: list[dict] = list(first.get("data") or [])
    if pages > 1:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            future_map = {pool.submit(_fetch_page, page, args.page_size): page for page in range(2, pages + 1)}
            done = 1
            for future in as_completed(future_map):
                page = future_map[future]
                done += 1
                try:
                    rows.extend((future.result() or {}).get("data") or [])
                except Exception as exc:  # noqa: BLE001
                    print(f"page_failed={page}: {exc}", file=sys.stderr)
                if done % 10 == 0 or done == pages:
                    print(f"pages_fetched={done}/{pages} rows={len(rows)}")

    by_code: dict[str, dict[str, set[str]]] = {}
    board_members: dict[str, int] = {}
    for row in rows:
        board_code = str(row.get("NEW_BOARD_CODE") or "").strip()
        if board_code not in board_names:
            continue
        symbol = str(row.get("SECUCODE") or "").strip().upper()
        code = str(row.get("SECURITY_CODE") or "").strip()
        if not symbol or not code:
            continue
        item = by_code.setdefault(symbol, {"code": code, "names": set(), "concepts": set()})
        item["names"].add(str(row.get("SECURITY_NAME_ABBR") or ""))
        item["concepts"].add(board_names[board_code])
        board_members[board_code] = board_members.get(board_code, 0) + 1

    inst_path = data_dir / "instruments" / "instruments.parquet"
    inst_names: dict[str, str] = {}
    if inst_path.exists():
        for row in pl.read_parquet(inst_path, columns=["symbol", "name"]).to_dicts():
            inst_names[str(row["symbol"])] = str(row["name"])

    out_rows: list[dict] = []
    concept_counts: dict[str, int] = {}
    for symbol, item in sorted(by_code.items()):
        concepts = sorted(item["concepts"])
        for concept in concepts:
            concept_counts[concept] = concept_counts.get(concept, 0) + 1
        out_rows.append({
            "股票代码": symbol,
            "股票简称": inst_names.get(symbol) or (sorted(item["names"])[0] if item["names"] else symbol),
            "所属概念": ";".join(concepts),
            "symbol": symbol,
            "code": item["code"],
        })

    missing_boards = [f"{code}:{name}" for code, name in board_names.items() if board_members.get(code, 0) <= 0]
    complete = not missing_boards and pages >= int(first["pages"])
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = "part" if complete else "part.partial"
    pl.DataFrame(out_rows).write_parquet(out_dir / f"{stem}.parquet")
    meta = {
        "source": "eastmoney datacenter RPT_F10_CORETHEME_BOARDTYPE",
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - started, 1),
        "pages": pages,
        "page_size": args.page_size,
        "rows": len(rows),
        "matched_rows": sum(len(item["concepts"]) for item in by_code.values()),
        "boards": len(board_names),
        "boards_with_members": len(board_names) - len(missing_boards),
        "stocks": len(out_rows),
        "concepts": len(concept_counts),
        "relations": sum(len(item["concepts"]) for item in by_code.values()),
        "complete": complete,
        "missing_boards": missing_boards,
        "rate_per_sec": _RATE,
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False))
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())
