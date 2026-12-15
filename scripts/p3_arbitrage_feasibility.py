#!/usr/bin/env python3
"""P3-0 套利雷达可行性审计：双低轮动 + 转股溢价偏离。

输出可复现的 JSON：数据覆盖、转股价失真、双低修正回测（当前价口径 /
退市券初始价补齐口径）、溢价偏离能否回测的硬门槛。

用法:
    python scripts/p3_arbitrage_feasibility.py --data-dir /app/data
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _candidate in (_ROOT / "backend", _ROOT):
    if (_candidate / "app" / "services" / "convertible_bond_backtest.py").exists():
        sys.path.insert(0, str(_candidate))
        break

from app.config import settings  # noqa: E402
from app.services import convertible_bond_backtest as bt  # noqa: E402
from app.services import convertible_bond_data as cb_data  # noqa: E402


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    idx = min(len(values) - 1, max(0, int(len(values) * q)))
    return round(values[idx], 4)


def _audit(data_dir: Path, em_rows: dict[str, dict]) -> dict:
    with cb_data._conn() as conn:
        instruments = [dict(r) for r in conn.execute(
            "SELECT code,name,convert_price,delist_date,issue_scale,curr_iss_amt,rating "
            "FROM cb_instruments"
        )]
        kline_codes = {
            r[0] for r in conn.execute(
                "SELECT DISTINCT code FROM cb_kline_daily WHERE trade_date >= '2023-08-21'"
            )
        }
        snap_days = conn.execute("SELECT COUNT(DISTINCT trade_date) FROM cb_snapshot").fetchone()[0]
        snap_rows = conn.execute("SELECT COUNT(*) FROM cb_snapshot").fetchone()[0]
        kline_range = conn.execute(
            "SELECT MIN(trade_date), MAX(trade_date) FROM cb_kline_daily"
        ).fetchone()

    active = [r for r in instruments if not r.get("delist_date")]
    delisted = [r for r in instruments if r.get("delist_date")]
    current_conv = [r for r in active if (r.get("convert_price") or 0) > 0]
    current_codes = {r["code"] for r in current_conv}
    initial_codes = {
        code for code, row in em_rows.items()
        if row.get("INITIAL_TRANSFER_PRICE")
    }
    kline_current = len(kline_codes & current_codes)
    kline_initial = len(kline_codes & (current_codes | initial_codes))

    return {
        "data_dir": str(data_dir),
        "instruments": len(instruments),
        "active": len(active),
        "delisted": len(delisted),
        "active_with_current_convert_price": len(current_conv),
        "active_current_convert_coverage": round(len(current_conv) / len(active), 4) if active else 0,
        "kline_codes_since_2023_08": len(kline_codes),
        "kline_codes_with_current_convert": kline_current,
        "kline_current_coverage": round(kline_current / len(kline_codes), 4) if kline_codes else 0,
        "kline_codes_with_current_or_initial": kline_initial,
        "kline_current_or_initial_coverage": round(kline_initial / len(kline_codes), 4) if kline_codes else 0,
        "kline_range": {"min": kline_range[0], "max": kline_range[1]},
        "snapshot_trading_days": snap_days,
        "snapshot_rows": snap_rows,
        "active_issue_scale_coverage": sum(1 for r in active if (r.get("issue_scale") or 0) > 0),
        "active_curr_iss_amt_coverage": sum(1 for r in active if (r.get("curr_iss_amt") or 0) > 0),
        "active_rating_coverage": sum(1 for r in active if r.get("rating")),
    }


def _conversion_price_gap(instruments: list[dict], em_rows: dict[str, dict]) -> dict:
    gaps: list[float] = []
    lower = equal = higher = 0
    for row in instruments:
        if row.get("delist_date"):
            continue
        current = row.get("convert_price")
        initial = em_rows.get(row["code"], {}).get("INITIAL_TRANSFER_PRICE")
        try:
            current = float(current)
            initial = float(initial)
        except (TypeError, ValueError):
            continue
        if initial <= 0:
            continue
        ratio = current / initial - 1
        gaps.append(abs(ratio))
        if ratio < -0.005:
            lower += 1
        elif ratio > 0.005:
            higher += 1
        else:
            equal += 1
    return {
        "active_samples": len(gaps),
        "median_abs_gap": _quantile(gaps, 0.50),
        "p75_abs_gap": _quantile(gaps, 0.75),
        "p90_abs_gap": _quantile(gaps, 0.90),
        "gap_gt_5pct": sum(1 for g in gaps if g > 0.05),
        "gap_gt_10pct": sum(1 for g in gaps if g > 0.10),
        "current_lower_than_initial": lower,
        "current_equal_initial": equal,
        "current_higher_than_initial": higher,
    }


def _near_initial(row: dict, em_rows: dict[str, dict]) -> bool:
    try:
        current = float(row.get("convert_price") or 0)
        initial = float(em_rows.get(row["code"], {}).get("INITIAL_TRANSFER_PRICE") or 0)
    except (TypeError, ValueError):
        return False
    return initial > 0 and abs(current / initial - 1) < 0.01


def _initial_overrides(instruments: list[dict], em_rows: dict[str, dict]) -> dict[str, float]:
    overrides: dict[str, float] = {}
    for row in instruments:
        if (row.get("convert_price") or 0) > 0:
            continue
        try:
            initial = float(em_rows.get(row["code"], {}).get("INITIAL_TRANSFER_PRICE") or 0)
        except (TypeError, ValueError):
            initial = 0
        if initial > 0:
            overrides[row["code"]] = initial
    return overrides


def _summarize(run: dict) -> dict:
    if run.get("error"):
        return {"error": run["error"]}
    m = run["metrics"]
    return {
        "total_return": m.get("total_return"),
        "annual_return": m.get("annual_return"),
        "max_drawdown": m.get("max_drawdown"),
        "sharpe": m.get("sharpe"),
        "avg_turnover": m.get("avg_turnover"),
        "win_rate": m.get("win_rate"),
        "yearly": m.get("yearly"),
        "bench_total_return": m.get("bench_total_return"),
        "excess_return": m.get("excess_return"),
        "excess_vs_sh": m.get("excess_vs_sh"),
        "data_quality": m.get("data_quality"),
        "first_holdings": (run.get("holdings") or [{}])[0].get("names", [])[:10],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="/app/data")
    parser.add_argument("--start", default="2023-08-21")
    parser.add_argument("--end", default="2026-12-15")
    parser.add_argument("--out", default="")
    parser.add_argument("--skip-backtest", action="store_true")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    settings.data_dir = data_dir

    em_rows = {r["SECURITY_CODE"]: r for r in cb_data.fetch_em_all()}
    audit = _audit(data_dir, em_rows)
    instruments = [dict(r) for r in _iter_instruments()]
    audit["conversion_price_gap"] = _conversion_price_gap(instruments, em_rows)
    audit["clean_unadjusted_active"] = sum(
        1 for r in instruments
        if not r.get("delist_date")
        and (r.get("convert_price") or 0) > 0
        and _near_initial(r, em_rows)
    )

    result: dict = {"window": f"{args.start} ~ {args.end}", "audit": audit}
    if not args.skip_backtest:
        overrides = _initial_overrides(instruments, em_rows)
        current_only = {}
        fallback = {}
        for n in (10, 20, 30):
            current_only[f"n{n}"] = _summarize(
                bt.run(n=n, start=args.start, end=args.end, persist=False)
            )
            fallback[f"n{n}"] = _summarize(
                bt.run(
                    n=n,
                    start=args.start,
                    end=args.end,
                    persist=False,
                    convert_price_overrides=overrides,
                )
            )
        result["dual_low"] = {
            "current_only": current_only,
            "initial_fallback": fallback,
            "note": (
                "current_only 只保留有当前转股价的存续券，存在存活偏差；"
                "initial_fallback 给退市券补初始转股价，但初始价不等于历史价，仍有偏差。"
                "两种口径都只是边界测试，不是生产回测。"
            ),
        }

    snap_days = audit["snapshot_trading_days"]
    result["premium_deviation"] = {
        "status": "blocked",
        "reasons": [
            f"cb_snapshot 只有 {snap_days} 个交易日，无法构造 20 个历史事件样本。",
            "历史转股价只能拿到当前值/初始值；当前值相对初始值中位偏差 "
            f"{audit['conversion_price_gap']['median_abs_gap']:.2%}，"
            "会把下修/分红后的价格倒灌到历史，产生前视偏差。",
            "公开免费源只提供下修记录，不含分红送转调整；要做点历史溢价必须补全转股价调整序列。",
        ],
        "minimum_data_needed": [
            "每只转债 2023-08 至今日的转股价生效序列（生效日、调整前后价格、事件类型）",
            "点历史评级与剩余规模，避免用当前值回填历史",
            "至少 20 个可交易事件样本，并剔除强赎/未进转股期/停牌",
        ],
    }

    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


def _iter_instruments():
    with cb_data._conn() as conn:
        for row in conn.execute(
            "SELECT code,name,convert_price,delist_date,issue_scale,curr_iss_amt,rating "
            "FROM cb_instruments"
        ):
            yield dict(row)


if __name__ == "__main__":
    raise SystemExit(main())
