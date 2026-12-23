"""P3-B 退市监控精确率抽样：复核红/橙样本的规则计算与临界状态。

用法：
    docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_precision.py

产物：``data/delist/precision.json`` + ``precision_sample.csv``。
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

PRECISION_VERSION = "v1"
DEFAULT_SEED = 20261224


def _num(v) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def _limit(board: str | None) -> int:
    return 60 if board == "bj" else 20


def _hits(row: dict[str, Any]) -> list[str]:
    """从快照字段独立重算命中的规则，不复用 risk 等级。"""
    hits: list[str] = []
    if (_num(row.get("price_days_below_1")) or 0) > 0:
        hits.append("T01")
    if (_num(row.get("mv_days_below_line")) or 0) > 0:
        hits.append("T02")
    if bool(row.get("combo_fy")):
        hits.append("F01")
    if bool(row.get("combo_ttm")):
        hits.append("F02")
    eq_fy = _num(row.get("equity_fy"))
    eq_latest = _num(row.get("equity_latest"))
    if (eq_fy is not None and eq_fy < 0) or (eq_latest is not None and eq_latest < 0):
        hits.append("F03")
    return hits


def _gap(row: dict[str, Any]) -> float | None:
    gaps = [
        x / 100
        for x in (_num(row.get("price_gap_pct")), _num(row.get("mv_gap_pct")))
        if x is not None
    ]
    return min(gaps) if gaps else None


def _touched(row: dict[str, Any]) -> bool:
    """严格口径：至少命中一条规则，或连续计数已进入最后 5 个交易日。"""
    remaining = min(
        int(_num(row.get("price_days_remaining")) or 20),
        int(_num(row.get("mv_days_remaining")) or 20),
    )
    return bool(_hits(row)) or remaining <= 5


def _sample(pool: pl.DataFrame, n: int, seed: int) -> pl.DataFrame:
    triggered = pool.filter(pl.col("risk_level") == "triggered").sort("symbol")
    high = pool.filter(pl.col("risk_level") == "high").sort("symbol")
    no_hits = high.filter(pl.col("rule_hits").list.len() == 0)
    with_hits = high.filter(pl.col("rule_hits").list.len() > 0)
    need = max(0, n - triggered.height - no_hits.height)
    rng = random.Random(seed)
    picked = with_hits.sample(n=min(need, with_hits.height), seed=seed, shuffle=True)
    # 固定种子下 polars 抽样可能受版本影响，再用 random 兜底补齐。
    if picked.height < need:
        have = set(picked["symbol"].to_list())
        rest = [s for s in with_hits["symbol"].to_list() if s not in have]
        rng.shuffle(rest)
        picked = pl.concat([picked, with_hits.filter(pl.col("symbol").is_in(rest[: need - picked.height]))])
    return pl.concat([triggered, no_hits, picked]).unique("symbol", maintain_order=True)


def evaluate(data_dir: Path | str, *, sample_size: int = 30, seed: int = DEFAULT_SEED, write: bool = True) -> dict[str, Any]:
    data_dir = Path(data_dir)
    path = data_dir / "delist" / "snapshot.parquet"
    df = pl.read_parquet(path)
    pool = df.filter(pl.col("risk_level").is_in(["triggered", "high"]))
    if pool.is_empty():
        return {"ok": False, "reason": "没有红色/橙色样本", "version": PRECISION_VERSION}
    sample = _sample(pool, sample_size, seed)
    items: list[dict[str, Any]] = []
    touched = near = calc_ok = 0
    for row in sample.iter_rows(named=True):
        actual = sorted(row.get("rule_hits") or [])
        recomputed = sorted(_hits(row))
        gap = _gap(row)
        is_near = gap is not None and gap < 0.05
        is_touched = _touched(row)
        ok = actual == recomputed
        calc_ok += int(ok)
        touched += int(is_touched)
        near += int(is_near or is_touched)
        items.append({
            "symbol": row["symbol"],
            "name": row.get("name"),
            "board": row.get("board"),
            "risk_level": row.get("risk_level"),
            "actual_hits": actual,
            "recomputed_hits": recomputed,
            "calc_ok": ok,
            "near_line": is_near,
            "touched": is_touched,
            "remaining": min(
                int(_num(row.get("price_days_remaining")) or 20),
                int(_num(row.get("mv_days_remaining")) or 20),
            ),
            "close": _num(row.get("close")),
            "total_mv": _num(row.get("total_mv")),
            "price_gap_pct": _num(row.get("price_gap_pct")),
            "mv_gap_pct": _num(row.get("mv_gap_pct")),
            "combo_fy": bool(row.get("combo_fy")),
            "combo_ttm": bool(row.get("combo_ttm")),
            "equity_fy": _num(row.get("equity_fy")),
            "equity_latest": _num(row.get("equity_latest")),
        })
    n = len(items)
    out = {
        "ok": True,
        "version": PRECISION_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": str(df["as_of"].max()) if "as_of" in df.columns and df.height else None,
        "pool": pool.height,
        "sample": n,
        "seed": seed,
        "calc_accuracy": round(calc_ok * 100 / n, 1) if n else None,
        "strict_precision": round(touched * 100 / n, 1) if n else None,
        "precision_including_near_line": round(near * 100 / n, 1) if n else None,
        "note": "严格口径要求至少命中一条规则或已进入最后 5 个交易日；含临界口径把贴近 1 元/市值红线也算作高危。",
        "items": items,
    }
    if write:
        out_path = data_dir / "delist" / "precision.json"
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        pl.DataFrame(items).with_columns(
            pl.col("actual_hits").list.join("|"),
            pl.col("recomputed_hits").list.join("|"),
        ).write_csv(data_dir / "delist" / "precision_sample.csv")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="退市监控红/橙样本精确率抽样")
    parser.add_argument("--data-dir", default="/app/data")
    parser.add_argument("--sample", type=int, default=30)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()
    out = evaluate(args.data_dir, sample_size=args.sample, seed=args.seed, write=not args.no_write)
    if not out.get("ok"):
        print(out)
        return
    print(
        f"P3-B 精确率抽样 | 池 {out['pool']} | 样本 {out['sample']} | "
        f"计算正确 {out['calc_accuracy']}% | 严格精确率 {out['strict_precision']}% | "
        f"含临界 {out['precision_including_near_line']}%"
    )


if __name__ == "__main__":
    main()
