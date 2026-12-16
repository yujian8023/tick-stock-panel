"""P3-1c 条款事件数据审计（下修 / 强赎 / 回售）。

在容器内运行：

    docker cp scripts/p3_1c_clause_event_audit.py tsp:/tmp/
    docker exec -e DATA_DIR=/app/data -e PYTHONPATH=/app/backend tsp \
        /app/.venv/bin/python /tmp/p3_1c_clause_event_audit.py \
        --start 2023-08-21 --end 2026-12-16 \
        --out /tmp/p3_1c_clause_event_audit.json

审计口径：

- 下修实际实施以 ``cb_conv_price_history.event_type='downward_revision'`` 为准，
  一条记录视为一个事件；公告标题里的“预计触发/预计满足条件”不当作实施。
- 下修提议、强赎、回售、到期从公告标题分类；同一券同一类只取最早公告，
  下修提议允许同一券在不同日期多次出现。
- 事件归属：优先 ``bond_code``；为空时按标题中的转债名称 + ``stock_code``
  匹配；再退到 ``stock_code`` 唯一映射；仍无法归属的计入 unmapped。
- 覆盖：事件日前后 [-5, +25] 个自然日内，转债日线、正股日线各至少 10 行，
  且事件日前存在历史转股价，记为 clean。
- 到期事件仅作对照，不进入核心候选：退市后正股/转债行情天然不完整。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import settings  # noqa: E402
from app.services import convertible_bond_backtest as bt  # noqa: E402

CORE_CATEGORIES = ("downward_actual", "downward_proposal", "redeem", "put")
MIN_EVENTS = 20
MIN_CLEAN_RATIO = 0.90
WINDOW_BEFORE = 5
WINDOW_AFTER = 25
MIN_ROWS = 10


def _db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


def _load_data(start: str, end: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    with sqlite3.connect(_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        instruments = [dict(r) for r in conn.execute(
            "SELECT code, name, stock_code, stock_name, list_date, delist_date, maturity_dt "
            "FROM cb_instruments"
        )]
        announcements = [dict(r) for r in conn.execute(
            "SELECT announcement_id, bond_code, stock_code, stock_name, title, publish_time, doc_type "
            "FROM cb_announcement_raw WHERE publish_time >= ? AND publish_time <= ?",
            (start, end + " 23:59:59"),
        )]
        downward = [dict(r) for r in conn.execute(
            "SELECT bond_code, effective_date, price_before, price_after, event_type, "
            "source_announcement_id FROM cb_conv_price_history "
            "WHERE event_type = 'downward_revision'"
        )]
    return instruments, announcements, downward


def _map_announcements(
    instruments: list[dict[str, Any]], announcements: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], Counter]:
    by_stock: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in instruments:
        by_stock[str(item["stock_code"])].append(item)
    names = sorted(
        [item for item in instruments if item["name"]],
        key=lambda item: len(item["name"]),
        reverse=True,
    )
    mapped: list[dict[str, Any]] = []
    reasons: Counter = Counter()
    for ann in announcements:
        code = ann["bond_code"]
        reason = None
        if code:
            reason = "bond_code"
        else:
            title = ann["title"] or ""
            candidates = [
                item for item in names
                if item["name"] in title and str(item["stock_code"]) == str(ann["stock_code"])
            ]
            if len({item["code"] for item in candidates}) == 1:
                code = candidates[0]["code"]
                reason = "name"
            else:
                candidates = [item for item in names if item["name"] in title]
                if len({item["code"] for item in candidates}) == 1:
                    code = candidates[0]["code"]
                    reason = "name_only"
                elif len(by_stock.get(str(ann["stock_code"]), [])) == 1:
                    code = by_stock[str(ann["stock_code"])][0]["code"]
                    reason = "unique_stock"
        if code:
            mapped.append({**ann, "code": code})
            reasons[reason] += 1
        else:
            reasons["unmapped"] += 1
    return mapped, reasons


def _category(title: str | None) -> str:
    text = title or ""
    if any(token in text for token in ("不向下修正", "暂不向下修正")):
        return "downward_no"
    if "向下修正" in text:
        if "提议" in text:
            return "downward_proposal"
        if any(token in text for token in (
            "预计触发", "预计满足", "可能触发", "触发可转债", "触发转股",
            "满足转股", "触发向下",
        )):
            return "downward_trigger"
        if "受托管理" in text:
            return "other"
        return "downward_actual_ann"
    if "提前赎回" in text:
        return "redeem_no" if "不提前赎回" in text else "redeem"
    if "回售" in text:
        return "put_no" if "不回售" in text else "put"
    if (
        any(token in text for token in ("转债到期", "可转债到期", "到期兑付", "到期摘牌", "停止交易及到期"))
        and not any(token in text for token in ("现金管理", "批复", "有效期"))
    ):
        return "maturity"
    return "other"


def _title_events(mapped: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for ann in mapped:
        category = _category(ann["title"])
        if category == "other":
            continue
        groups[(ann["code"], category, ann["publish_time"][:10])].append(ann)

    by_code_category: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for (code, category, event_date), items in groups.items():
        by_code_category[(code, category)].append({
            "code": code,
            "category": category,
            "date": event_date,
            "title": items[0]["title"],
            "announcement_id": items[0]["announcement_id"],
        })

    events: list[dict[str, Any]] = []
    for (code, category), items in by_code_category.items():
        if category == "downward_proposal":
            events.extend(items)
        else:
            events.append(min(items, key=lambda item: item["date"]))
    return events


def _downward_actual_events(downward: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    events: list[dict[str, Any]] = []
    for item in downward:
        key = (item["bond_code"], item["effective_date"][:10])
        if key in seen:
            continue
        seen.add(key)
        events.append({
            "code": item["bond_code"],
            "category": "downward_actual",
            "date": item["effective_date"][:10],
            "title": "",
            "announcement_id": item["source_announcement_id"],
        })
    return events


def _stock_dates(instruments: list[dict[str, Any]], start: str) -> tuple[dict[str, list[str]], dict[str, str]]:
    mapping = pl.DataFrame(
        [
            {"code": item["code"], "symbol": bt._stock_symbol(item["stock_code"])}
            for item in instruments if item["stock_code"]
        ],
        schema={"code": pl.Utf8, "symbol": pl.Utf8},
    )
    stock = bt._load_stock_daily(start, set(mapping["symbol"].to_list()))
    by_symbol: dict[str, list[str]] = defaultdict(list)
    if not stock.is_empty():
        for row in stock.select("symbol", "trade_date").to_dicts():
            by_symbol[row["symbol"]].append(row["trade_date"])
    for dates in by_symbol.values():
        dates.sort()
    return by_symbol, dict(zip(mapping["code"].to_list(), mapping["symbol"].to_list()))


def _window_count(dates: list[str], event_date: str) -> int:
    day = date.fromisoformat(event_date)
    lower = (day - timedelta(days=WINDOW_BEFORE)).isoformat()
    upper = (day + timedelta(days=WINDOW_AFTER)).isoformat()
    return bisect_right(dates, upper) - bisect_left(dates, lower)


def _coverage(
    events: list[dict[str, Any]],
    stock_by_symbol: dict[str, list[str]],
    code_symbol: dict[str, str],
    conv_dates: dict[str, list[str]],
    instruments: list[dict[str, Any]],
    end: str,
) -> dict[str, Any]:
    with sqlite3.connect(_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        bond_dates: dict[str, list[str]] = defaultdict(list)
        for row in conn.execute("SELECT code, trade_date FROM cb_kline_daily"):
            bond_dates[row["code"]].append(row["trade_date"])
    for dates in bond_dates.values():
        dates.sort()

    inst_by_code = {item["code"]: item for item in instruments}
    per_category: dict[str, dict[str, Any]] = {}
    for category in sorted({event["category"] for event in events}):
        rows = [event for event in events if event["category"] == category]
        bond_ok = stock_ok = conv_ok = pre_ok = post_ok = clean = 0
        evaluable = clean_evaluable = clean_effective = pending_window = 0
        bad_samples: list[dict[str, Any]] = []
        for event in rows:
            code, event_date = event["code"], event["date"]
            bond_rows = _window_count(bond_dates.get(code, []), event_date)
            stock_rows = _window_count(stock_by_symbol.get(code_symbol.get(code, ""), []), event_date)
            conv_before = bool(conv_dates.get(code)) and conv_dates[code][0] <= event_date
            day = date.fromisoformat(event_date)
            pre_lower = (day - timedelta(days=WINDOW_AFTER)).isoformat()
            pre_upper = (day - timedelta(days=1)).isoformat()
            pre_rows = (
                bisect_right(bond_dates.get(code, []), pre_upper)
                - bisect_left(bond_dates.get(code, []), pre_lower)
            )
            pre_ok += pre_rows >= MIN_ROWS
            # 强赎公告后转债通常停止交易，不能要求完整 25 日；改用“公告日至摘牌日至少 1 行”。
            delist = (inst_by_code.get(code) or {}).get("delist_date")
            if category == "redeem" and delist:
                delist_day = delist[:10]
                post_any = (
                    bisect_right(bond_dates.get(code, []), delist_day)
                    - bisect_left(bond_dates.get(code, []), event_date)
                ) > 0
                effective_clean = pre_rows >= MIN_ROWS and post_any and conv_before
            else:
                effective_clean = bond_rows >= MIN_ROWS and stock_rows >= MIN_ROWS and conv_before
            post_ok += bond_rows >= MIN_ROWS
            bond_ok += bond_rows >= MIN_ROWS
            stock_ok += stock_rows >= MIN_ROWS
            conv_ok += conv_before
            is_clean = bond_rows >= MIN_ROWS and stock_rows >= MIN_ROWS and conv_before
            clean += is_clean
            # 事件日之后不足 25 个自然日时，无法评估 20 日窗口；单独计数，不当作数据缺失。
            forward_ready = date.fromisoformat(event_date) <= date.fromisoformat(end) - timedelta(days=WINDOW_AFTER)
            if forward_ready:
                evaluable += 1
                clean_evaluable += is_clean
                clean_effective += effective_clean
            else:
                pending_window += 1
            if forward_ready and not effective_clean and len(bad_samples) < 5:
                bad_samples.append({
                    "code": code,
                    "date": event_date,
                    "bond_rows": bond_rows,
                    "stock_rows": stock_rows,
                    "conv_price_before": conv_before,
                    "title": event["title"][:80],
                })
        total = len(rows)
        per_category[category] = {
            "events": total,
            "bonds": len({event["code"] for event in rows}),
            "bond_ok": bond_ok,
            "stock_ok": stock_ok,
            "conv_price_ok": conv_ok,
            "pre_window_ok": pre_ok,
            "post_window_ok": post_ok,
            "clean": clean,
            "clean_ratio": round(clean / total, 4) if total else 0.0,
            "evaluable": evaluable,
            "clean_evaluable": clean_evaluable,
            "clean_ratio_evaluable": round(clean_evaluable / evaluable, 4) if evaluable else 0.0,
            "clean_effective": clean_effective,
            "clean_ratio_effective": round(clean_effective / evaluable, 4) if evaluable else 0.0,
            "pending_window": pending_window,
            "bad_samples": bad_samples,
        }
    return per_category


def _yearly(events: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    output: dict[str, dict[str, int]] = {}
    for category in sorted({event["category"] for event in events}):
        output[category] = dict(Counter(event["date"][:4] for event in events if event["category"] == category))
    return output


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2023-08-21")
    parser.add_argument("--end", default="2026-12-16")
    parser.add_argument("--out", default="/tmp/p3_1c_clause_event_audit.json")
    args = parser.parse_args()

    db_path = _db_path()
    if not db_path.exists():
        raise SystemExit(f"db not found: {db_path}")

    instruments, announcements, downward = _load_data(args.start, args.end)
    mapped, mapping_reasons = _map_announcements(instruments, announcements)
    title_events = _title_events(mapped)
    events = title_events + _downward_actual_events(downward)

    stock_by_symbol, code_symbol = _stock_dates(instruments, args.start)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conv_dates: dict[str, list[str]] = defaultdict(list)
        for row in conn.execute(
            "SELECT bond_code, effective_date FROM cb_conv_price_history "
            "WHERE effective_date IS NOT NULL AND effective_date != ''"
        ):
            conv_dates[row["bond_code"]].append(row["effective_date"][:10])
    for dates in conv_dates.values():
        dates.sort()

    coverage = _coverage(events, stock_by_symbol, code_symbol, conv_dates, instruments, args.end)
    unmapped_ids = {ann["announcement_id"] for ann in announcements} - {
        ann["announcement_id"] for ann in mapped
    }
    unmapped = [ann for ann in announcements if ann["announcement_id"] in unmapped_ids]

    checks: dict[str, Any] = {}
    for category in CORE_CATEGORIES:
        item = coverage.get(category, {})
        checks[category] = {
            "events_gate": item.get("evaluable", 0) >= MIN_EVENTS,
            "clean_ratio_gate": item.get("clean_ratio_effective", 0.0) >= MIN_CLEAN_RATIO,
            "pass": item.get("evaluable", 0) >= MIN_EVENTS and item.get("clean_ratio_effective", 0.0) >= MIN_CLEAN_RATIO,
        }

    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "db": str(db_path),
        "range": {"start": args.start, "end": args.end},
        "announcements": {
            "total": len(announcements),
            "mapped": len(mapped),
            "unmapped": len(unmapped),
            "mapping_reasons": dict(mapping_reasons),
            "unmapped_categories": dict(Counter(_category(ann["title"]) for ann in unmapped)),
        },
        "event_counts": dict(Counter(event["category"] for event in events)),
        "coverage": coverage,
        "yearly": _yearly(events),
        "checks": checks,
        "notes": [
            "downward_actual 来自 cb_conv_price_history，一条记录一个事件；",
            "downward_proposal 同一券可在不同日期多次出现；强赎/回售/到期同一券只取最早公告；",
            "maturity 仅作对照，退市后行情天然不完整，不进入核心候选。",
        ],
    }

    output = Path(args.out)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"db={db_path} range={args.start}~{args.end}")
    print(f"announcements total={len(announcements)} mapped={len(mapped)} unmapped={len(unmapped)}")
    print("category".ljust(24), "eval".rjust(6), "bonds".rjust(6), "clean".rjust(6), "ratio".rjust(6), "pass")
    for category in CORE_CATEGORIES:
        item = coverage.get(category, {})
        print(
            category.ljust(24),
            str(item.get("evaluable", 0)).rjust(6),
            str(item.get("bonds", 0)).rjust(6),
            str(item.get("clean_effective", 0)).rjust(6),
            f"{item.get('clean_ratio_effective', 0.0):.2%}".rjust(6),
            checks[category]["pass"],
        )
    print(f"json={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
