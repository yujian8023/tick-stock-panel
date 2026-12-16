"""P3-1d-2：下修提议→实施两段事件研究。

在容器内运行（需同时放入 P3-1d-1 脚本，复用其数据面板与统计函数）：

    docker cp scripts/p3_1d_1_downward_actual.py tsp:/tmp/
    docker cp scripts/p3_1d_2_downward_proposal.py tsp:/tmp/
    docker exec -e DATA_DIR=/app/data -e PYTHONPATH=/app/backend tsp \
        /app/.venv/bin/python /tmp/p3_1d_2_downward_proposal.py \
        --start 2023-08-21 --end 2026-12-16 \
        --out /tmp/p3_1d_2_downward_proposal.json

口径：

- 提议事件来自公告标题分类 ``downward_proposal``（“董事会提议向下修正”等），
  同一券同一天只取一条；公告日次一交易日收盘为信号，T+1 收盘买入。
- 提议事件收益与 P3-1d-1 相同：持有 5/10/20 日，基准为当日可交易转债池等权，
  双边成本 0.1%。
- 配对：每个实际下修事件，在同一券、实际生效日前 180 个自然日内，取最近一次
  提议公告，形成“提议→实施”配对；没有配对的提议单独统计。
- 等待段：从提议信号日收盘到实际下修信号日收盘，计算转债原始收益，并减去
  同一区间的可交易转债池等权日收益复合基准；这一段不重复扣交易成本。
- 可交易池与 P3-1d-1 一致：价格 70-150、成交量 >0、上市后至少 20 个交易日；
  同一券同一事件 20 个交易日内只取第一次。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import settings  # noqa: E402
from app.services import convertible_bond_backtest as bt  # noqa: E402
from p3_1d_1_downward_actual import (  # noqa: E402
    COOLDOWN_DAYS,
    COST_ROUND_TRIP,
    HORIZONS,
    _cooldown,
    _eligible,
    _load_panel,
    _signal_row,
    _subset,
    _summary,
    _yearly,
)

PROPOSAL_WINDOW_DAYS = 180


def _db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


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
    return "other"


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


def _proposal_events(
    instruments: list[dict[str, Any]], start: str, end: str
) -> tuple[list[dict[str, Any]], Counter]:
    with sqlite3.connect(_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        announcements = [dict(r) for r in conn.execute(
            "SELECT announcement_id, bond_code, stock_code, stock_name, title, publish_time "
            "FROM cb_announcement_raw "
            "WHERE publish_time >= ? AND publish_time <= ?",
            (start, end + " 23:59:59"),
        )]
    proposals = [
        item for item in announcements
        if _category(item["title"]) == "downward_proposal"
    ]
    mapped, reasons = _map_announcements(instruments, proposals)
    seen: set[tuple[str, str]] = set()
    events: list[dict[str, Any]] = []
    for item in mapped:
        key = (item["code"], (item["publish_time"] or "")[:10])
        if key in seen:
            continue
        seen.add(key)
        events.append({
            "code": item["code"],
            "effective": None,
            "announcement": (item["publish_time"] or "")[:10],
            "title": item["title"] or "",
            "announcement_id": item["announcement_id"],
            "rev_abs": None,
        })
    return events, reasons


def _actual_events() -> list[dict[str, Any]]:
    with sqlite3.connect(_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT bond_code, effective_date, source_announcement_id "
            "FROM cb_conv_price_history WHERE event_type = 'downward_revision'"
        )]
    seen: set[tuple[str, str]] = set()
    events: list[dict[str, Any]] = []
    for item in rows:
        code = item["bond_code"]
        effective = (item["effective_date"] or "")[:10]
        if not code or not effective:
            continue
        key = (code, effective)
        if key in seen:
            continue
        seen.add(key)
        events.append({"code": code, "effective": effective})
    return sorted(events, key=lambda item: (item["code"], item["effective"]))


def _daily_benchmark(eligible: pl.DataFrame) -> pl.DataFrame:
    daily = (
        eligible
        .with_columns(
            (pl.col("close") / pl.col("close").shift(1).over("code") - 1.0).alias("dret")
        )
        .filter(pl.col("dret").is_not_nan() & pl.col("dret").is_not_null())
        .group_by("td")
        .agg(pl.col("dret").mean().alias("bench_dret"))
        .sort("td")
    )
    return daily


def _bench_between(daily: pl.DataFrame, start_td: date, end_td: date) -> float | None:
    values = daily.filter(
        (pl.col("td") > start_td) & (pl.col("td") <= end_td)
    )["bench_dret"].to_list()
    if not values:
        return None
    return float(np.prod(np.array(values, dtype=float) + 1.0) - 1.0)


def _pair_with_actual(
    proposals: list[dict[str, Any]],
    actuals: list[dict[str, Any]],
    eligible: pl.DataFrame,
    daily: pl.DataFrame,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    proposals_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in proposals:
        proposals_by_code[row["code"]].append(row)
    for rows in proposals_by_code.values():
        rows.sort(key=lambda item: item["announcement"])

    pairs: list[dict[str, Any]] = []
    matched_actuals: set[tuple[str, str]] = set()
    for actual in actuals:
        code = actual["code"]
        effective = actual["effective"]
        candidates = [
            row for row in proposals_by_code.get(code, [])
            if row["announcement"] <= effective
            and (date.fromisoformat(effective) - date.fromisoformat(row["announcement"])).days
            <= PROPOSAL_WINDOW_DAYS
        ]
        if not candidates:
            continue
        proposal = max(candidates, key=lambda item: item["announcement"])
        actual_signal = _signal_row(eligible, code, effective, False)
        if not actual_signal:
            continue
        prop_td = date.fromisoformat(proposal["signal"])
        impl_td = actual_signal["td"]
        if impl_td <= prop_td:
            continue
        raw = float(actual_signal["close"]) / float(proposal["price"]) - 1.0
        bench = _bench_between(daily, prop_td, impl_td)
        pairs.append({
            **proposal,
            "pair_type": "proposal_to_actual",
            "impl_signal": impl_td.isoformat(),
            "impl_price": float(actual_signal["close"]),
            "wait_tr_days": int(actual_signal["seq"]) - int(proposal["tidx"]),
            "wait_calendar_days": (date.fromisoformat(effective) - date.fromisoformat(proposal["announcement"])).days,
            "wait_return": raw,
            "wait_bench": bench,
            "wait_excess": raw - bench if bench is not None else None,
            "impl_effective": effective,
        })
        matched_actuals.add((code, effective))

    unmatched_proposals = [
        row for row in proposals
        if (row["code"], row["announcement"]) not in {(p["code"], p["announcement"]) for p in pairs}
    ]
    quality = {
        "pairs": len(pairs),
        "matched_actuals": len(matched_actuals),
        "unmatched_actuals": len(actuals) - len(matched_actuals),
        "unmatched_proposals": len(unmatched_proposals),
        "wait_days_median": float(np.median([p["wait_calendar_days"] for p in pairs])) if pairs else None,
        "wait_tr_days_median": float(np.median([p["wait_tr_days"] for p in pairs])) if pairs else None,
    }
    return pairs, quality


def _wait_summary(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    values = [row["wait_excess"] for row in pairs if row.get("wait_excess") is not None]
    raw = [row["wait_return"] for row in pairs if row.get("wait_return") is not None]
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "mean_wait_return": float(np.mean(raw)),
        "mean_wait_bench": float(np.mean([row["wait_bench"] for row in pairs if row.get("wait_bench") is not None])),
        "mean_wait_excess": float(np.mean(values)),
        "median_wait_excess": float(np.median(values)),
        "hit_rate": float(np.mean(np.array(values) > 0)),
    }


def run(start: str, end: str, cost: float) -> dict[str, Any]:
    instruments = bt._load_instruments()
    panel, _, announcements = _load_panel(start, end)
    eligible = _eligible(panel)
    daily = _daily_benchmark(eligible)

    proposals, mapping_reasons = _proposal_events(
        [{"code": code, **row} for code, row in instruments.items()],
        start,
        end,
    )
    proposal_rows = _cooldown(
        [row for row in _attach_proposal(proposals, eligible) if row]
    )
    actuals = _actual_events()
    pairs, pair_quality = _pair_with_actual(proposal_rows, actuals, eligible, daily)

    result = {
        "meta": {
            "start": start,
            "end": end,
            "cost_round_trip": cost,
            "horizons": list(HORIZONS),
            "entry": "T+1 close",
            "proposal_window_days": PROPOSAL_WINDOW_DAYS,
            "eligible": {
                "price": [70.0, 150.0],
                "min_list_seq": 20,
                "volume_positive": True,
            },
            "cooldown_days": COOLDOWN_DAYS,
        },
        "data_quality": {
            "announcements": int(announcements.height),
            "proposal_events_raw": len(proposals),
            "proposal_events_tradable": len(proposal_rows),
            "mapping_reasons": dict(mapping_reasons),
            "actual_events": len(actuals),
            **pair_quality,
        },
        "proposal_all": {
            str(h): {
                "full": _summary(proposal_rows, h, cost),
                "in_sample": _summary(_subset(proposal_rows, lambda r: r["signal"] < "2026-01-01"), h, cost),
                "oos": _summary(_subset(proposal_rows, lambda r: r["signal"] >= "2026-01-01"), h, cost),
            }
            for h in HORIZONS
        },
        "proposal_paired": {
            str(h): _summary(pairs, h, cost) for h in HORIZONS
        },
        "proposal_unpaired": {
            str(h): _summary(
                _subset(
                    proposal_rows,
                    lambda r: (r["code"], r["announcement"]) not in {(p["code"], p["announcement"]) for p in pairs},
                ),
                h,
                cost,
            )
            for h in HORIZONS
        },
        "wait_segment": _wait_summary(pairs),
        "proposal_ex_2024": {
            str(h): _summary(
                _subset(proposal_rows, lambda r: int(r["signal"][:4]) != 2024),
                h,
                cost,
            )
            for h in HORIZONS
        },
        "yearly_proposal_10": _yearly(proposal_rows, 10, cost),
        "yearly_proposal_20": _yearly(proposal_rows, 20, cost),
        "notes": [
            "提议事件用公告日次一交易日收盘为信号，T+1 收盘买入；与 P3-1d-1 的 announcement 锚点一致。",
            "配对取实际生效日前 180 天内最近一次提议；配对的提议样本用于检验提议后是否值得提前布局。",
            "等待段收益为提议信号日收盘到实际下修信号日收盘的转债原始收益，减去同区间等权转债池复合收益，不重复扣成本。",
            "同一券同一事件 20 个交易日内只取第一次。",
        ],
    }
    return result


def _attach_proposal(proposals: list[dict[str, Any]], eligible: pl.DataFrame) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event in proposals:
        if not event.get("announcement"):
            continue
        signal = _signal_row(eligible, event["code"], event["announcement"], True)
        if not signal:
            continue
        rows.append({
            **event,
            "anchor": "announcement",
            "signal": signal["td"].isoformat(),
            "tidx": int(signal["seq"]),
            "price": float(signal["close"]),
            "mom20": signal["mom20"],
            **{f"ret{h}": signal[f"ret{h}"] for h in HORIZONS},
            **{f"bench{h}": signal[f"bench{h}"] for h in HORIZONS},
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2023-08-21")
    parser.add_argument("--end", default="2026-12-16")
    parser.add_argument("--out", default="/tmp/p3_1d_2_downward_proposal.json")
    args = parser.parse_args()

    result = run(args.start, args.end, COST_ROUND_TRIP)
    output = Path(args.out)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"db={_db_path()} range={args.start}~{args.end}")
    q = result["data_quality"]
    print(f"proposals={q['proposal_events_raw']} tradable={q['proposal_events_tradable']} pairs={q['pairs']} matched_actuals={q['matched_actuals']}")
    for h in HORIZONS:
        item = result["proposal_all"][str(h)]["full"]
        print(
            f"  proposal h={h}: n={item.get('n', 0)} "
            f"gross={item.get('mean_excess_gross', 0):.2%} "
            f"net={item.get('mean_excess_net', 0):.2%} "
            f"hit={item.get('hit_rate', 0):.1%} "
            f"t={item.get('t_stat_daily', 0):.2f}"
        )
    for h in HORIZONS:
        item = result["proposal_paired"][str(h)]
        print(
            f"  paired h={h}: n={item.get('n', 0)} "
            f"gross={item.get('mean_excess_gross', 0):.2%} "
            f"net={item.get('mean_excess_net', 0):.2%} "
            f"t={item.get('t_stat_daily', 0):.2f}"
        )
    wait = result["wait_segment"]
    print(
        f"  wait: n={wait.get('n', 0)} raw={wait.get('mean_wait_return', 0):.2%} "
        f"excess={wait.get('mean_wait_excess', 0):.2%} hit={wait.get('hit_rate', 0):.1%}"
    )
    print(f"json={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
