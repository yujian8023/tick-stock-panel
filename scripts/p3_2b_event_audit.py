"""P3-2b 事件中心使用观察：公告映射漏损、去重与事件时效。

只读审计，不改库。运行示例：

    DATA_DIR=/app/data PYTHONPATH=/app python scripts/p3_2b_event_audit.py --days 90
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.market_time import cn_today
from app.services import convertible_bond_events as ev
from app.services.convertible_bond_announcements import db_path, strip_html

_TZ = timezone(timedelta(hours=8))


def _load_instruments(conn: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    instruments = ev._load_instruments(conn)
    by_code = {str(x["code"]): x for x in instruments}
    by_stock: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in instruments:
        stock = str(x.get("stock_code") or "").strip()
        if stock:
            by_stock[stock].append(x)
    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_name["__all__"] = instruments
    return instruments, by_code, by_stock


def _unmapped_reason(ann: dict[str, Any], by_code: dict[str, dict[str, Any]], by_stock: dict[str, list[dict[str, Any]]]) -> str:
    code = str(ann.get("bond_code") or "").strip()
    if code and code not in by_code:
        return "bond_code 不在 cb_instruments"
    stock = str(ann.get("stock_code") or "").strip()
    day = str(ann.get("publish_time") or "")[:10]
    if not stock:
        return "缺少正股代码"
    candidates = [x for x in by_stock.get(stock, []) if ev._active_on(x, day)]
    if not candidates:
        return "正股在公告日无存续转债"
    if len(candidates) > 1:
        return "正股对应多只存续转债，标题未唯一命中"
    return "标题未命中转债简称"


def _timeliness(items: list[dict[str, Any]]) -> dict[str, Any]:
    by_type: dict[str, list[int]] = defaultdict(list)
    future = 0
    stale_notice = 0
    for x in items:
        ed = str(x.get("event_date") or "")[:10]
        nd = str(x.get("notice_date") or "")[:10]
        if not ed or not nd:
            continue
        delta = (date.fromisoformat(ed) - date.fromisoformat(nd)).days
        by_type[x["event_type"]].append(delta)
        if delta > 0:
            future += 1
        if delta < 0:
            stale_notice += 1
    out: dict[str, Any] = {}
    for k, vals in by_type.items():
        vals.sort()
        out[k] = {
            "n": len(vals),
            "min": vals[0],
            "median": vals[len(vals) // 2],
            "max": vals[-1],
            "future_effective": sum(1 for v in vals if v > 0),
            "notice_after_event": sum(1 for v in vals if v < 0),
        }
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    end = str(cn_today())
    start = (date.fromisoformat(end) - timedelta(days=args.days)).isoformat()
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        instruments, by_code, by_stock = _load_instruments(conn)
        rows = [dict(r) for r in conn.execute(
            """
            SELECT announcement_id, bond_code, bond_name, stock_code, stock_name,
                   title, publish_time, pdf_url
            FROM cb_announcement_raw
            WHERE publish_time >= ? AND publish_time <= ?
            ORDER BY publish_time DESC
            """,
            (start, f"{end} 23:59:59"),
        ).fetchall()]
        hist = [dict(r) for r in conn.execute(
            """
            SELECT bond_code, effective_date, price_before, price_after,
                   source_announcement_id, source_url
            FROM cb_conv_price_history
            WHERE event_type = 'downward_revision'
            ORDER BY effective_date
            """
        ).fetchall()]
    finally:
        conn.close()

    cats = Counter(ev._category(r.get("title")) for r in rows)
    relevant = [r for r in rows if ev._category(r.get("title")) in ("downward_actual_ann", "downward_proposal", "redeem", "put")]

    mapped: list[dict[str, Any]] = []
    unmapped: list[dict[str, Any]] = []
    for r in relevant:
        code = ev._resolve_code(r, by_code, by_stock, {"__all__": instruments})
        item = {
            "announcement_id": str(r.get("announcement_id") or ""),
            "publish_time": str(r.get("publish_time") or "")[:19],
            "title": strip_html(r.get("title")),
            "category": ev._category(r.get("title")),
            "bond_code": str(r.get("bond_code") or ""),
            "stock_code": str(r.get("stock_code") or ""),
            "code": code or "",
        }
        if code:
            mapped.append(item)
        else:
            item["reason"] = _unmapped_reason(r, by_code, by_stock)
            unmapped.append(item)

    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for x in mapped:
        groups[(x["code"], x["category"])].append(x)

    hist_by_ann = {str(h.get("source_announcement_id") or ""): h for h in hist}
    hist_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for h in hist:
        hist_by_code[str(h.get("bond_code") or "")].append(h)

    actual_anns = [x for x in mapped if x["category"] == "downward_actual_ann"]
    actual_with_hist = [x for x in actual_anns if x["announcement_id"] in hist_by_ann]
    actual_without_hist = [x for x in actual_anns if x["announcement_id"] not in hist_by_ann]

    events = ev.list_events(days=args.days, tier="all", event_type="all")["items"]
    by_type_events = Counter(x["event_type"] for x in events)
    by_type_groups = Counter(cat for _, cat in groups)

    # 去重后保留的是每组最新一条，核对每条事件是否确实指向组内最新公告。
    latest_ok = 0
    latest_bad: list[dict[str, Any]] = []
    for (code, cat), items in groups.items():
        items.sort(key=lambda x: x["publish_time"], reverse=True)
        latest = items[0]
        event = next((x for x in events if x["code"] == code and x["event_type"] == cat), None)
        if event and str(event.get("announcement_id") or "") == latest["announcement_id"]:
            latest_ok += 1
        elif event:
            latest_bad.append({"code": code, "category": cat, "event_ann": event.get("announcement_id"), "latest_ann": latest["announcement_id"]})

    # 标题写法异常：检查最终落库到事件流里的标题，而不是原始公告标题。
    odd_titles = [
        {"event_date": x["event_date"], "code": x["code"], "title": x["title"]}
        for x in events
        if "''" in x["title"] or "“ “" in x["title"] or "  " in x["title"]
    ]

    doc = {
        "generated_at": datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "window": {"start": start, "end": end, "days": args.days},
        "instruments": len(instruments),
        "announcements_total": len(rows),
        "categories": dict(cats),
        "relevant_total": len(relevant),
        "mapped": len(mapped),
        "unmapped": len(unmapped),
        "mapped_groups": len(groups),
        "mapped_by_category": dict(by_type_groups),
        "events_by_type": dict(by_type_events),
        "latest_event_matches": latest_ok,
        "latest_event_mismatches": latest_bad,
        "events_total": len(events),
        "actual_announcements": len(actual_anns),
        "actual_with_history": len(actual_with_hist),
        "actual_without_history": len(actual_without_hist),
        "actual_without_history_samples": actual_without_hist[:8],
        "unmapped_samples": unmapped[:10],
        "unmapped_reasons": dict(Counter(x["reason"] for x in unmapped)),
        "timeliness_days": _timeliness(events),
        "odd_title_count": len(odd_titles),
        "odd_title_samples": odd_titles[:5],
        "status_counts": dict(Counter(str(x.get("status") or "") for x in events)),
        "missing_source_url": sum(1 for x in events if not x.get("source_url")),
        "missing_notice_date": sum(1 for x in events if not x.get("notice_date")),
        "missing_metric": sum(1 for x in events if not x.get("metric_value")),
    }
    text = json.dumps(doc, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
