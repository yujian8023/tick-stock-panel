"""P3-1a 免费公告回补：巨潮公告 → 历史转股价。

在容器内运行：

    DATA_DIR=/app/data /app/.venv/bin/python scripts/p3_1a_backfill_announcements.py \
        --start 2023-08-21 --end 2026-12-16

脚本按月拉取，避免巨潮单次日期跨度过大返回空；先种东财初始转股价，
再解析实际调整公告，最后输出券-日覆盖率。
"""
from __future__ import annotations

import argparse
import calendar
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.services import convertible_bond_announcements as ann  # noqa: E402


def month_windows(start: date, end: date) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    cur = start
    while cur <= end:
        last = date(cur.year, cur.month, calendar.monthrange(cur.year, cur.month)[1])
        out.append((cur.isoformat(), min(last, end).isoformat()))
        cur = date(cur.year + (cur.month == 12), 1 if cur.month == 12 else cur.month + 1, 1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-08-21")
    ap.add_argument("--end", default=date.today().isoformat())
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--skip-seed", action="store_true")
    args = ap.parse_args()

    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    seed = None if args.skip_seed else ann.seed_initial_prices()
    totals = {
        "pages": 0,
        "announcements": 0,
        "actual_adjustment": 0,
        "parsed": 0,
        "invalid_fields": 0,
        "parse_failed": 0,
        "classified_other": 0,
        "windows": 0,
    }
    for s, e in month_windows(start, end):
        print(f"[p3-1a] {s} ~ {e}", flush=True)
        r = ann.sync_range(s, e, download=not args.no_download, max_pages=80, sleep=0.15)
        for k in totals:
            totals[k] += int(r.get(k) or 0)
        totals["windows"] += 1
        print(json.dumps(r, ensure_ascii=False), flush=True)

    result = {
        "seed": seed,
        "totals": totals,
        "coverage": ann.coverage(start.isoformat(), end.isoformat()),
        "health": ann.health(),
        "start": start.isoformat(),
        "end": end.isoformat(),
    }
    out = Path("/tmp/p3_1a_backfill.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
