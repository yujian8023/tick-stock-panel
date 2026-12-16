"""P3-1d-3：强赎公告后事件研究。

在容器内运行（需同时放入 P3-1d-1 / P3-1d-2 脚本）：

    docker cp scripts/p3_1d_1_downward_actual.py tsp:/tmp/
    docker cp scripts/p3_1d_2_downward_proposal.py tsp:/tmp/
    docker cp scripts/p3_1d_3_redeem.py tsp:/tmp/
    docker exec -e DATA_DIR=/app/data -e PYTHONPATH=/app/backend tsp \
        /app/.venv/bin/python /tmp/p3_1d_3_redeem.py \
        --start 2023-08-21 --end 2026-12-16 \
        --out /tmp/p3_1d_3_redeem.json

口径：

- 强赎事件从公告标题分类 ``redeem`` 取最早一条；同一券只取第一次。
- 公告日次一交易日收盘为信号，T+1 收盘买入。强赎公告后通常只保留很短的
  交易窗口，因此同时报告 5/10/20 日固定持有和“持有到最后交易日”两种口径。
- “持有到最后交易日”的收益 = 信号日收盘到该券最后一条日线收盘；最后日期
  只用于度量，不参与开仓选择。
- 基准 = 当日可交易转债池等权前瞻收益；固定持有期用同日基准；最后交易日
  用同区间可交易池等权日收益复合。
- 可交易池：价格 70-150、成交量 >0、上市后至少 20 个交易日；成本双边 0.1%。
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

from app.config import settings  # noqa: E402
from app.services import convertible_bond_backtest as bt  # noqa: E402
import p3_1d_1_downward_actual as base  # noqa: E402
from p3_1d_1_downward_actual import (  # noqa: E402
    COOLDOWN_DAYS,
    COST_ROUND_TRIP,
    HORIZONS,
    _eligible,
    _load_panel,
    _signal_row,
    _subset,
    _summary,
    _yearly,
)
from p3_1d_2_downward_proposal import (  # noqa: E402
    _bench_between,
    _daily_benchmark,
    _map_announcements,
)
from p3_1c_clause_event_audit import _category  # noqa: E402


def _db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


def _redeem_events(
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
        meta = {
            row["code"]: dict(row)
            for row in conn.execute(
                "SELECT code, delist_date, redeem_dt, redeem_tc FROM cb_instruments"
            )
        }

    proposals = [item for item in announcements if _category(item["title"]) == "redeem"]
    mapped, reasons = _map_announcements(instruments, proposals)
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
            "delist_date": (meta.get(code, {}).get("delist_date") or "")[:10] or None,
            "redeem_dt": (meta.get(code, {}).get("redeem_dt") or "")[:10] or None,
        })
    return events, reasons


def _attach_redeem(events: list[dict[str, Any]], eligible: pl.DataFrame) -> list[dict[str, Any]]:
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


def _attach_last_trade(
    rows: list[dict[str, Any]], panel: pl.DataFrame, daily: pl.DataFrame
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for row in rows:
        code_panel = panel.filter(pl.col("code") == row["code"]).sort("td")
        last = code_panel.tail(1).to_dicts()
        if not last:
            output.append({**row, "last_trade": None, "post_days": 0})
            continue
        last_row = last[0]
        signal_td = date.fromisoformat(row["signal"])
        last_td = last_row["td"]
        post_days = int(code_panel.filter(pl.col("td") > signal_td).height)
        last_return = None
        last_bench = None
        last_excess = None
        if last_td > signal_td:
            last_return = float(last_row["close"]) / float(row["price"]) - 1.0
            last_bench = _bench_between(daily, signal_td, last_td)
            if last_bench is not None:
                last_excess = last_return - last_bench
        output.append({
            **row,
            "last_trade": last_td.isoformat(),
            "post_days": post_days,
            "last_return": last_return,
            "last_bench": last_bench,
            "last_excess": last_excess,
        })
    return output


def _last_summary(rows: list[dict[str, Any]], cost: float) -> dict[str, Any]:
    values = [row["last_excess"] for row in rows if row.get("last_excess") is not None]
    raw = [row["last_return"] for row in rows if row.get("last_return") is not None]
    if not values:
        return {"n": 0}
    daily: dict[str, list[float]] = {}
    for row in rows:
        if row.get("last_excess") is not None:
            daily.setdefault(row["signal"], []).append(row["last_excess"])
    daily_mean = np.array([np.mean(v) for v in daily.values()], dtype=float)
    t_stat = (
        float(daily_mean.mean() / (daily_mean.std(ddof=1) / np.sqrt(len(daily_mean))))
        if len(daily_mean) > 1
        else None
    )
    return {
        "n": len(values),
        "n_dates": len(daily_mean),
        "n_bonds": len({row["code"] for row in rows if row.get("last_excess") is not None}),
        "mean_return": float(np.mean(raw)),
        "mean_bench": float(np.mean([row["last_bench"] for row in rows if row.get("last_bench") is not None])),
        "mean_excess_gross": float(np.mean(values)),
        "mean_excess_net": float(np.mean(values) - cost),
        "median_excess_gross": float(np.median(values)),
        "hit_rate": float(np.mean(np.array(values) > 0)),
        "t_stat_daily": t_stat,
        "mean_post_days": float(np.mean([row["post_days"] for row in rows])),
    }


def _post_days_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    values = [row["post_days"] for row in rows]
    return {
        "n": len(values),
        "zero": sum(1 for v in values if v == 0),
        "le5": sum(1 for v in values if 0 < v <= 5),
        "le10": sum(1 for v in values if 0 < v <= 10),
        "gt10": sum(1 for v in values if v > 10),
        "median": float(np.median(values)) if values else None,
        "max": int(max(values)) if values else None,
    }


def _signal_filter_reasons(
    events: list[dict[str, Any]], rows: list[dict[str, Any]], panel: pl.DataFrame
) -> Counter:
    tradable = {(row["code"], row["announcement"]) for row in rows}
    reasons: Counter = Counter()
    for event in events:
        if (event["code"], event["announcement"]) in tradable:
            continue
        rows_after = (
            panel.filter(pl.col("code") == event["code"])
            .filter(pl.col("td") > date.fromisoformat(event["announcement"]))
            .sort("td")
        )
        if rows_after.height == 0:
            reasons["no_post_trade"] += 1
            continue
        row = rows_after.head(1).to_dicts()[0]
        if float(row["close"]) > 150.0:
            reasons["price_above_150"] += 1
        elif float(row["close"]) < 70.0:
            reasons["price_below_70"] += 1
        elif row.get("volume") is None or float(row["volume"]) <= 0:
            reasons["no_volume"] += 1
        elif int(row["seq"]) < 20:
            reasons["too_new"] += 1
        else:
            reasons["eligible_but_missing"] += 1
    return reasons


def run(start: str, end: str, cost: float, max_price: float = 1000.0) -> dict[str, Any]:
    base.MIN_PRICE = 70.0
    base.MAX_PRICE = max_price
    instruments = bt._load_instruments()
    panel, _, _ = _load_panel(start, end)
    eligible = _eligible(panel)
    daily = _daily_benchmark(eligible)
    events, mapping_reasons = _redeem_events(
        [{"code": code, **row} for code, row in instruments.items()],
        start,
        end,
    )
    rows = _attach_last_trade(_attach_redeem(events, eligible), panel, daily)
    result = {
        "meta": {
            "start": start,
            "end": end,
            "cost_round_trip": cost,
            "horizons": list(HORIZONS),
            "entry": "T+1 close",
            "eligible": {"price": [70.0, max_price], "min_list_seq": 20, "volume_positive": True},
            "cooldown_days": COOLDOWN_DAYS,
        },
        "data_quality": {
            "announcements": len(events),
            "mapping_reasons": dict(mapping_reasons),
            "events": len(events),
            "tradable_events": len(rows),
            "no_signal": len(events) - len(rows),
            "signal_filter_reasons": dict(_signal_filter_reasons(events, rows, panel)),
            **{f"post_{k}": v for k, v in _post_days_stats(rows).items()},
        },
        "by_horizon": {
            str(h): {
                "full": _summary(rows, h, cost),
                "in_sample": _summary(_subset(rows, lambda r: r["signal"] < "2026-01-01"), h, cost),
                "oos": _summary(_subset(rows, lambda r: r["signal"] >= "2026-01-01"), h, cost),
            }
            for h in HORIZONS
        },
        "to_last_trade": _last_summary(rows, cost),
        "to_last_in_sample": _last_summary(_subset(rows, lambda r: r["signal"] < "2026-01-01"), cost),
        "to_last_oos": _last_summary(_subset(rows, lambda r: r["signal"] >= "2026-01-01"), cost),
        "yearly_10": _yearly(rows, 10, cost),
        "yearly_20": _yearly(rows, 20, cost),
        "notes": [
            "强赎公告后通常只留很短交易窗口，T+1 买入不一定能持有到固定 20 日；固定持有期缺失样本不补。",
            "最后交易日口径只用于度量公告后到摘牌的收敛，不是公告前提前埋伏策略。",
            "强赎公告本身是退出/风险信号，不能因为没有做空通道而包装成买入机会。",
        ],
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2023-08-21")
    parser.add_argument("--end", default="2026-12-16")
    parser.add_argument("--out", default="/tmp/p3_1d_3_redeem.json")
    parser.add_argument("--max-price", type=float, default=1000.0)
    args = parser.parse_args()

    result = run(args.start, args.end, COST_ROUND_TRIP, args.max_price)
    output = Path(args.out)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    q = result["data_quality"]
    print(f"db={_db_path()} range={args.start}~{args.end}")
    print(f"events={q['events']} tradable={q['tradable_events']} no_signal={q['no_signal']}")
    print(f"post_days={result['data_quality']}")
    for h in HORIZONS:
        item = result["by_horizon"][str(h)]["full"]
        print(
            f"  h={h}: n={item.get('n', 0)} gross={item.get('mean_excess_gross', 0):.2%} "
            f"net={item.get('mean_excess_net', 0):.2%} hit={item.get('hit_rate', 0):.1%} "
            f"t={item.get('t_stat_daily', 0):.2f}"
        )
    last = result["to_last_trade"]
    print(
        f"  to_last: n={last.get('n', 0)} raw={last.get('mean_return', 0):.2%} "
        f"excess={last.get('mean_excess_gross', 0):.2%} hit={last.get('hit_rate', 0):.1%} "
        f"t={last.get('t_stat_daily', 0):.2f} post_days={last.get('mean_post_days', 0):.1f}"
    )
    print(f"json={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
