"""P3-1d-4：回售公告事件研究。

在容器内运行（需同时放入 P3-1d-1 / P3-1d-2 / P3-1c 脚本）：

    docker cp scripts/p3_1d_1_downward_actual.py tsp:/tmp/
    docker cp scripts/p3_1d_2_downward_proposal.py tsp:/tmp/
    docker cp scripts/p3_1c_clause_event_audit.py tsp:/tmp/
    docker cp scripts/p3_1d_4_put.py tsp:/tmp/
    docker exec -e DATA_DIR=/app/data -e PYTHONPATH=/app/backend tsp \
        /app/.venv/bin/python /tmp/p3_1d_4_put.py \
        --start 2023-08-21 --end 2026-12-16 \
        --out /tmp/p3_1d_4_put.json

口径：

- 回售事件从公告标题分类 ``put`` 取最早一条；排除“不回售”；同一券只取第一次。
- 公告日次一交易日收盘为信号，T+1 收盘买入；持有 5/10/20 个交易日。
- 基准为当日可交易转债池等权前瞻收益；超额 = 事件收益 - 基准；成本双边 0.1%。
- 价格池 0-1000，避免把低价格回售券排除；上市后至少 20 个交易日、成交量 >0。
- 样本内 2023-08-21~2025-12-31；样本外 2026-01-01~2026-12-16。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import p3_1d_1_downward_actual as base  # noqa: E402
from app.config import settings  # noqa: E402
from app.services import convertible_bond_backtest as bt  # noqa: E402
from p3_1c_clause_event_audit import _category  # noqa: E402
from p3_1d_1_downward_actual import (  # noqa: E402
    COST_ROUND_TRIP,
    HORIZONS,
    _eligible,
    _load_panel,
    _signal_row,
    _subset,
    _summary,
    _yearly,
)


def _db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


def _active_on(item: dict[str, Any], day: str) -> bool:
    list_date = (item.get("list_date") or "")[:10]
    delist_date = (item.get("delist_date") or "")[:10]
    return (not list_date or list_date <= day) and (not delist_date or day <= delist_date)


def _map_put_announcements(
    instruments: list[dict[str, Any]], announcements: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], Counter]:
    """回售公告归属；同名多券按公告日存续期消歧。"""
    by_stock: dict[str, list[dict[str, Any]]] = {}
    for item in instruments:
        by_stock.setdefault(str(item["stock_code"]), []).append(item)
    names = sorted(
        [item for item in instruments if item["name"]],
        key=lambda item: len(item["name"]),
        reverse=True,
    )
    mapped: list[dict[str, Any]] = []
    reasons: Counter = Counter()
    for ann in announcements:
        code = ann["bond_code"]
        day = (ann["publish_time"] or "")[:10]
        reason = None
        if code:
            reason = "bond_code"
        else:
            title = ann["title"] or ""
            matched = [
                item for item in names
                if item["name"] in title and str(item["stock_code"]) == str(ann["stock_code"])
            ]
            candidates = [item for item in matched if _active_on(item, day)] or matched
            if len({item["code"] for item in candidates}) == 1:
                code = candidates[0]["code"]
                reason = "name_active"
            else:
                matched = [item for item in names if item["name"] in title]
                candidates = [item for item in matched if _active_on(item, day)] or matched
                if len({item["code"] for item in candidates}) == 1:
                    code = candidates[0]["code"]
                    reason = "name_only_active"
                else:
                    stock_items = by_stock.get(str(ann["stock_code"]), [])
                    stock_items = [item for item in stock_items if _active_on(item, day)] or stock_items
                    if len({item["code"] for item in stock_items}) == 1:
                        code = stock_items[0]["code"]
                        reason = "unique_stock_active"
        if code:
            mapped.append({**ann, "code": code})
            reasons[reason] += 1
        else:
            reasons["unmapped"] += 1
    return mapped, reasons


def _put_events(
    instruments: list[dict[str, Any]], start: str, end: str
) -> tuple[list[dict[str, Any]], Counter, int]:
    with sqlite3.connect(_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        announcements = [dict(r) for r in conn.execute(
            "SELECT announcement_id, bond_code, stock_code, stock_name, title, publish_time "
            "FROM cb_announcement_raw "
            "WHERE publish_time >= ? AND publish_time <= ?",
            (start, end + " 23:59:59"),
        )]
        meta = {
            row["code"]: dict(row)
            for row in conn.execute(
                "SELECT code, list_date, delist_date FROM cb_instruments"
            )
        }
    instruments = [
        {**item, "list_date": meta.get(item["code"], {}).get("list_date"),
         "delist_date": meta.get(item["code"], {}).get("delist_date")}
        for item in instruments
    ]
    puts = [item for item in announcements if _category(item["title"]) == "put"]
    mapped, reasons = _map_put_announcements(instruments, puts)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in mapped:
        grouped.setdefault(item["code"], []).append(item)
    events: list[dict[str, Any]] = []
    for code, items in grouped.items():
        item = min(items, key=lambda row: (row["publish_time"] or "", row["announcement_id"]))
        events.append({
            "code": code,
            "announcement": (item["publish_time"] or "")[:10],
            "title": item["title"] or "",
            "announcement_id": item["announcement_id"],
        })
    return events, reasons, len(puts)


def _attach_put(events: list[dict[str, Any]], eligible: pl.DataFrame) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event in events:
        if not event.get("announcement"):
            continue
        signal = _signal_row(eligible, event["code"], event["announcement"], True)
        if not signal:
            continue
        rows.append({
            **event,
            "signal": signal["td"].isoformat(),
            "tidx": int(signal["seq"]),
            "price": float(signal["close"]),
            "mom20": signal["mom20"],
            **{f"ret{h}": signal[f"ret{h}"] for h in HORIZONS},
            **{f"bench{h}": signal[f"bench{h}"] for h in HORIZONS},
        })
    return rows


def run(start: str, end: str, cost: float) -> dict[str, Any]:
    base.MIN_PRICE = 0.0
    base.MAX_PRICE = 1000.0
    instruments = bt._load_instruments()
    panel, _, _ = _load_panel(start, end)
    eligible = _eligible(panel)
    events, mapping_reasons, put_announcements = _put_events(
        [{"code": code, **row} for code, row in instruments.items()],
        start,
        end,
    )
    rows = _attach_put(events, eligible)

    # 无信号原因只用于数据审计，不参与收益计算。
    reasons: Counter = Counter()
    for event in events:
        if any(row["code"] == event["code"] and row["announcement"] == event["announcement"] for row in rows):
            continue
        after = (
            panel.filter(pl.col("code") == event["code"])
            .filter(pl.col("td") > date.fromisoformat(event["announcement"]))
            .sort("td")
        )
        if after.height == 0:
            reasons["no_post_trade"] += 1
        else:
            row = after.head(1).to_dicts()[0]
            if float(row["close"]) <= 0:
                reasons["bad_price"] += 1
            elif row.get("volume") is None or float(row["volume"]) <= 0:
                reasons["no_volume"] += 1
            elif int(row["seq"]) < 20:
                reasons["too_new"] += 1
            else:
                reasons["eligible_but_missing"] += 1

    result = {
        "meta": {
            "start": start,
            "end": end,
            "cost_round_trip": cost,
            "horizons": list(HORIZONS),
            "entry": "T+1 close",
            "eligible": {"price": [0.0, 1000.0], "min_list_seq": 20, "volume_positive": True},
        },
        "data_quality": {
            "put_announcements": put_announcements,
            "mapping_reasons": dict(mapping_reasons),
            "events": len(events),
            "tradable_events": len(rows),
            "no_signal": len(events) - len(rows),
            "signal_filter_reasons": dict(reasons),
        },
        "by_horizon": {
            str(h): {
                "full": _summary(rows, h, cost),
                "in_sample": _summary(_subset(rows, lambda r: r["signal"] < "2026-01-01"), h, cost),
                "oos": _summary(_subset(rows, lambda r: r["signal"] >= "2026-01-01"), h, cost),
            }
            for h in HORIZONS
        },
        "yearly_10": _yearly(rows, 10, cost),
        "yearly_20": _yearly(rows, 20, cost),
        "notes": [
            "回售不是退市事件；固定 5/10/20 日不按最后交易日截断。",
            "回售价格未从公告正文解析，本报告先检验公告后的价格漂移，不把回售价与二级价格的差当作已知收益。",
            "同一券只取最早一条回售公告，避免提示性公告重复计数。",
        ],
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2023-08-21")
    parser.add_argument("--end", default="2026-12-16")
    parser.add_argument("--out", default="/tmp/p3_1d_4_put.json")
    args = parser.parse_args()

    result = run(args.start, args.end, COST_ROUND_TRIP)
    output = Path(args.out)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    q = result["data_quality"]
    print(f"db={_db_path()} range={args.start}~{args.end}")
    print(f"put_announcements={q['put_announcements']} events={q['events']} tradable={q['tradable_events']} no_signal={q['no_signal']}")
    print(f"filters={q['signal_filter_reasons']} mapping={q['mapping_reasons']}")
    for h in HORIZONS:
        item = result["by_horizon"][str(h)]["full"]
        print(
            f"  h={h}: n={item.get('n', 0)} gross={item.get('mean_excess_gross', 0):.2%} "
            f"net={item.get('mean_excess_net', 0):.2%} hit={item.get('hit_rate', 0):.1%} "
            f"t={item.get('t_stat_daily', 0):.2f}"
        )
    print(f"json={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
