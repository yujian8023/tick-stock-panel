"""P3-1d-1：下修实际实施事件研究。

在容器内运行：

    docker cp scripts/p3_1d_1_downward_actual.py tsp:/tmp/
    docker exec -e DATA_DIR=/app/data -e PYTHONPATH=/app/backend tsp \
        /app/.venv/bin/python /tmp/p3_1d_1_downward_actual.py \
        --start 2023-08-21 --end 2026-12-16 \
        --out /tmp/p3_1d_1_downward_actual.json

口径：

- 事件来自 ``cb_conv_price_history.event_type='downward_revision'``，一条记录一个事件；
  事件日优先用 ``effective_date``，另做一套 ``announcement`` 锚点对照。
- ``effective`` 锚点：以生效日收盘为信号，T+1 收盘买入；``announcement`` 锚点：
  公告日次一交易日收盘为信号，T+1 收盘买入，避免把盘后公告当成盘中已知。
- 收益 = T+1 收盘买入、持有 h 个交易日到 T+1+h 收盘；h = 5/10/20。
- 基准 = 当日可交易转债池等权前瞻收益；超额 = 事件收益 - 基准。
- 可交易池：价格 70-150、成交量 >0、上市后至少 20 个交易日。
- 同一券同一锚点 20 个交易日内只取第一次，避免同一轮下修重复计数。
- 成本：双边 0.1%，同时保留毛收益。
- 样本内 2023-08-21~2025-12-31；样本外 2026-01-01~2026-12-16。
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import settings  # noqa: E402
from app.services import convertible_bond_backtest as bt  # noqa: E402

HORIZONS = (5, 10, 20)
COST_ROUND_TRIP = 0.001
MIN_PRICE = 70.0
MAX_PRICE = 150.0
MIN_LIST_SEQ = 20
COOLDOWN_DAYS = 20


def _db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


def _load_panel(start: str, end: str) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    inst = bt._load_instruments()
    bond = bt._load_bond_daily(start)
    if bond.is_empty():
        raise RuntimeError("转债日线为空")
    with sqlite3.connect(_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        volume = pl.DataFrame([dict(r) for r in conn.execute(
            "SELECT code, trade_date, volume FROM cb_kline_daily WHERE trade_date >= ?",
            (start,),
        )])
        hist = pl.DataFrame([dict(r) for r in conn.execute(
            "SELECT bond_code, effective_date, price_before, price_after, "
            "source_announcement_id FROM cb_conv_price_history "
            "WHERE event_type = 'downward_revision'"
        )])
        announcements = pl.DataFrame([dict(r) for r in conn.execute(
            "SELECT announcement_id, publish_time, title FROM cb_announcement_raw"
        )])

    bond = bond.join(volume, on=["code", "trade_date"], how="left")
    mapping = pl.DataFrame(
        [
            {"code": code, "symbol": bt._stock_symbol(row["stock_code"])}
            for code, row in inst.items()
            if row.get("stock_code")
        ],
        schema={"code": pl.Utf8, "symbol": pl.Utf8},
    )
    stock = bt._load_stock_daily(start, set(mapping["symbol"].to_list()))
    if stock.is_empty():
        raise RuntimeError("正股日线为空")

    panel = (
        bond.join(mapping, on="code", how="left")
        .join(stock, on=["symbol", "trade_date"], how="left", suffix="_stock")
        .with_columns(pl.col("trade_date").str.strptime(pl.Date, "%Y-%m-%d").alias("td"))
        .sort(["code", "td"])
    )
    panel = panel.with_columns(pl.int_range(pl.len()).over("code").alias("seq"))
    for h in HORIZONS:
        panel = panel.with_columns(
            (
                pl.col("close").shift(-(h + 1)).over("code")
                / pl.col("close").shift(-1).over("code")
                - 1.0
            ).alias(f"ret{h}"),
            (
                pl.col("close").shift(-h).over("code") / pl.col("close") - 1.0
            ).alias(f"ret0_{h}"),
        )
    panel = panel.with_columns(
        (pl.col("close_stock") / pl.col("close_stock").shift(20).over("code") - 1.0).alias("mom20")
    )
    panel = panel.filter(
        pl.col("td").is_between(
            pl.lit(date.fromisoformat(start)), pl.lit(date.fromisoformat(end))
        )
    )
    return panel, hist, announcements


def _eligible(panel: pl.DataFrame) -> pl.DataFrame:
    eligible = panel.filter(
        pl.col("close").is_between(MIN_PRICE, MAX_PRICE)
        & (pl.col("volume") > 0)
        & (pl.col("seq") >= MIN_LIST_SEQ)
    )
    for h in HORIZONS:
        eligible = eligible.with_columns(
            pl.col(f"ret{h}").mean().over("td").alias(f"bench{h}"),
            pl.col(f"ret0_{h}").mean().over("td").alias(f"bench0_{h}"),
        )
    return eligible


def _event_table(hist: pl.DataFrame, announcements: pl.DataFrame) -> list[dict[str, Any]]:
    ann_by_id = {row["announcement_id"]: row for row in announcements.to_dicts()}
    events: list[dict[str, Any]] = []
    for row in hist.to_dicts():
        effective = (row["effective_date"] or "")[:10]
        ann = ann_by_id.get(row["source_announcement_id"])
        announcement = (ann["publish_time"] or "")[:10] if ann else None
        rev_pct = None
        if row["price_before"] and row["price_after"]:
            rev_pct = float(row["price_after"]) / float(row["price_before"]) - 1.0
        gap = None
        if announcement and effective:
            gap = (date.fromisoformat(effective) - date.fromisoformat(announcement)).days
        events.append({
            "code": row["bond_code"],
            "effective": effective,
            "announcement": announcement,
            "title": ann["title"] if ann else "",
            "price_before": row["price_before"],
            "price_after": row["price_after"],
            "rev_pct": rev_pct,
            "rev_abs": -rev_pct if rev_pct is not None else None,
            "gap": gap,
        })
    return events


def _signal_row(eligible: pl.DataFrame, code: str, event_date: str, strict: bool) -> dict[str, Any] | None:
    rows = eligible.filter(pl.col("code") == code)
    if strict:
        rows = rows.filter(pl.col("td") > date.fromisoformat(event_date))
    else:
        rows = rows.filter(pl.col("td") >= date.fromisoformat(event_date))
    rows = rows.sort("td")
    return rows.head(1).to_dicts()[0] if rows.height else None


def _attach_events(
    events: list[dict[str, Any]], eligible: pl.DataFrame, anchor: str
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event in events:
        if anchor == "effective":
            anchor_date, strict = event["effective"], False
        else:
            anchor_date, strict = event["announcement"], True
        if not anchor_date:
            continue
        signal = _signal_row(eligible, event["code"], anchor_date, strict)
        if not signal:
            continue
        rows.append({
            **event,
            "anchor": anchor,
            "signal": signal["td"].isoformat(),
            "tidx": int(signal["seq"]),
            "price": float(signal["close"]),
            "mom20": signal["mom20"],
            **{f"ret{h}": signal[f"ret{h}"] for h in HORIZONS},
            **{f"bench{h}": signal[f"bench{h}"] for h in HORIZONS},
            **{f"ret0_{h}": signal[f"ret0_{h}"] for h in HORIZONS},
            **{f"bench0_{h}": signal[f"bench0_{h}"] for h in HORIZONS},
        })
    return rows


def _cooldown(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    last: dict[tuple[str, str], int] = {}
    for row in sorted(rows, key=lambda item: (item["code"], item["signal"])):
        key = (row["code"], row["anchor"])
        tidx = row["tidx"]
        if key in last and tidx - last[key] < COOLDOWN_DAYS:
            continue
        last[key] = tidx
        output.append(row)
    return output


def _summary(rows: list[dict[str, Any]], h: int, cost: float, t0: bool = False) -> dict[str, Any]:
    prefix = "ret0_" if t0 else "ret"
    bench_prefix = "bench0_" if t0 else "bench"
    returns = [
        row[f"{prefix}{h}"] - row[f"{bench_prefix}{h}"]
        for row in rows
        if row.get(f"{prefix}{h}") is not None and row.get(f"{bench_prefix}{h}") is not None
    ]
    if not returns:
        return {"n": 0, "n_dates": 0}
    excess = np.array(returns, dtype=float)
    daily: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        if row.get(f"{prefix}{h}") is not None and row.get(f"{bench_prefix}{h}") is not None:
            daily[row["signal"]].append(row[f"{prefix}{h}"] - row[f"{bench_prefix}{h}"])
    daily_mean = np.array([np.mean(values) for values in daily.values()], dtype=float)
    t_stat = (
        float(daily_mean.mean() / (daily_mean.std(ddof=1) / np.sqrt(len(daily_mean))))
        if len(daily_mean) > 1
        else None
    )
    bond_ret = np.array(
        [row[f"{prefix}{h}"] for row in rows if row.get(f"{prefix}{h}") is not None],
        dtype=float,
    )
    bench_ret = np.array(
        [row[f"{bench_prefix}{h}"] for row in rows if row.get(f"{bench_prefix}{h}") is not None],
        dtype=float,
    )
    moms = [row["mom20"] for row in rows if row.get("mom20") is not None]
    revs = [row["rev_abs"] for row in rows if row.get("rev_abs") is not None]
    return {
        "n": int(len(excess)),
        "n_dates": int(len(daily_mean)),
        "n_bonds": int(len({row["code"] for row in rows})),
        "mean_excess_gross": float(excess.mean()),
        "mean_excess_net": float(excess.mean() - cost),
        "median_excess_gross": float(np.median(excess)),
        "hit_rate": float(np.mean(excess > 0)),
        "daily_mean_excess": float(daily_mean.mean()),
        "daily_hit_rate": float(np.mean(daily_mean > 0)),
        "t_stat_daily": t_stat,
        "mean_bond_ret": float(bond_ret.mean()) if len(bond_ret) else None,
        "mean_bench_ret": float(bench_ret.mean()) if len(bench_ret) else None,
        "mean_event_price": float(np.mean([row["price"] for row in rows])),
        "mean_event_mom20": float(np.mean(moms)) if moms else None,
        "mean_rev_abs": float(np.mean(revs)) if revs else None,
    }


def _subset(rows: list[dict[str, Any]], predicate) -> list[dict[str, Any]]:
    return [row for row in rows if predicate(row)]


def _by_anchor(rows: list[dict[str, Any]], cost: float) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for anchor in ("effective", "announcement"):
        anchor_rows = [row for row in rows if row["anchor"] == anchor]
        output[anchor] = {
            "events": len(anchor_rows),
            "bonds": len({row["code"] for row in anchor_rows}),
            "horizons": {
                str(h): {
                    "full": _summary(anchor_rows, h, cost),
                    "in_sample": _summary(_subset(anchor_rows, lambda r: r["signal"] < "2026-01-01"), h, cost),
                    "oos": _summary(_subset(anchor_rows, lambda r: r["signal"] >= "2026-01-01"), h, cost),
                }
                for h in HORIZONS
            },
            "t0_effective_only": {
                str(h): _summary(anchor_rows, h, cost, t0=True)
                for h in HORIZONS
            } if anchor == "effective" else None,
        }
    return output


def _subgroups(rows: list[dict[str, Any]], cost: float) -> dict[str, Any]:
    effective = [row for row in rows if row["anchor"] == "effective"]
    output: dict[str, Any] = {}
    for name, key in (("rev_abs", "rev_abs"), ("price", "price"), ("mom20", "mom20"), ("gap", "gap")):
        values = [row[key] for row in effective if row.get(key) is not None]
        if not values:
            continue
        median = float(np.median(values))
        output[name] = {
            "median": median,
            "low": {
                str(h): _summary(_subset(effective, lambda r, k=key, m=median: r.get(k) is not None and r[k] <= m), h, cost)
                for h in HORIZONS
            },
            "high": {
                str(h): _summary(_subset(effective, lambda r, k=key, m=median: r.get(k) is not None and r[k] > m), h, cost)
                for h in HORIZONS
            },
        }
    return output


def _yearly(rows: list[dict[str, Any]], h: int, cost: float) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for year in range(2023, 2027):
        subset = _subset(rows, lambda r, y=year: int(r["signal"][:4]) == y)
        output[str(year)] = _summary(subset, h, cost)
    return output


def run(start: str, end: str, cost: float) -> dict[str, Any]:
    panel, hist, announcements = _load_panel(start, end)
    eligible = _eligible(panel)
    events = _event_table(hist, announcements)
    effective_rows = _cooldown(_attach_events(events, eligible, "effective"))
    announcement_rows = _cooldown(_attach_events(events, eligible, "announcement"))

    result = {
        "meta": {
            "start": start,
            "end": end,
            "cost_round_trip": cost,
            "horizons": list(HORIZONS),
            "entry": "T+1 close",
            "eligible": {
                "price": [MIN_PRICE, MAX_PRICE],
                "min_list_seq": MIN_LIST_SEQ,
                "volume_positive": True,
            },
            "cooldown_days": COOLDOWN_DAYS,
        },
        "data_quality": {
            "bond_rows": int(panel.height),
            "eligible_rows": int(eligible.height),
            "eligible_days": int(eligible["td"].n_unique()),
            "eligible_bonds": int(eligible["code"].n_unique()),
            "downward_events": len(events),
            "effective_events": len(effective_rows),
            "announcement_events": len(announcement_rows),
            "missing_source_announcement": sum(1 for event in events if not event["announcement"]),
            "event_years": dict(Counter(event["effective"][:4] for event in events)),
        },
        "by_anchor": _by_anchor(effective_rows + announcement_rows, cost),
        "subgroups_effective": _subgroups(effective_rows, cost),
        "yearly_effective_10": _yearly(effective_rows, 10, cost),
        "yearly_effective_20": _yearly(effective_rows, 20, cost),
        "notes": [
            "effective 锚点用生效日收盘，T+1 收盘买入；announcement 锚点用公告日次一交易日收盘，T+1 收盘买入。",
            "T+0 结果只对 effective 锚点有效，用于判断生效日当天是否已经反应；不作为默认可交易口径。",
            "同一券同一锚点 20 个交易日内只取第一次。",
        ],
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2023-08-21")
    parser.add_argument("--end", default="2026-12-16")
    parser.add_argument("--out", default="/tmp/p3_1d_1_downward_actual.json")
    args = parser.parse_args()

    result = run(args.start, args.end, COST_ROUND_TRIP)
    output = Path(args.out)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"db={_db_path()} range={args.start}~{args.end}")
    print(f"events={result['data_quality']['downward_events']} effective={result['data_quality']['effective_events']} announcement={result['data_quality']['announcement_events']}")
    for anchor in ("effective", "announcement"):
        item = result["by_anchor"][anchor]
        print(f"\n{anchor} events={item['events']} bonds={item['bonds']}")
        for h in HORIZONS:
            summary = item["horizons"][str(h)]["full"]
            print(
                f"  h={h}: n={summary.get('n', 0)} "
                f"gross={summary.get('mean_excess_gross', 0):.2%} "
                f"net={summary.get('mean_excess_net', 0):.2%} "
                f"hit={summary.get('hit_rate', 0):.1%} "
                f"t={summary.get('t_stat_daily', 0):.2f}"
            )
    print(f"json={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
