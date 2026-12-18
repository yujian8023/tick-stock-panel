#!/usr/bin/env python3
"""股权关联数据层 CLI。

    python scripts/equity_graph.py --sync-controllers   # 全市场实控人快照
    python scripts/equity_graph.py --build              # 生成 graph.sqlite
    python scripts/equity_graph.py --explain 600519.SH  # 抽查一只的关联
    python scripts/equity_graph.py --coverage           # 覆盖统计
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import polars as pl  # noqa: E402

from app.services.equity_graph import build_graph, explain, sync_controllers  # noqa: E402

DATA_DIR = Path("/app/data")


def _default_data_dir() -> Path:
    if Path("/app/data").exists():
        return Path("/app/data")
    return ROOT / "data"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--sync-controllers", action="store_true")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--period", default=None, help="指定报告期 YYYY-MM-DD，默认最新")
    ap.add_argument("--explain", default=None, help="打印一只股票的关联")
    ap.add_argument("--coverage", action="store_true")
    args = ap.parse_args()
    data_dir = Path(args.data_dir) if args.data_dir else _default_data_dir()

    if args.sync_controllers:
        print(json.dumps(sync_controllers(data_dir), ensure_ascii=False))
    if args.build:
        print(json.dumps(build_graph(data_dir, period=args.period), ensure_ascii=False))
    if args.explain:
        print(json.dumps(explain(data_dir, args.explain), ensure_ascii=False, indent=2))
    if args.coverage:
        print(json.dumps(_coverage(data_dir), ensure_ascii=False, indent=2))
    return 0


def _coverage(data_dir: Path) -> dict:
    ctrl = data_dir / "equity" / "controllers" / "part.parquet"
    graph = data_dir / "equity" / "graph.sqlite"
    out: dict = {}
    if ctrl.exists():
        df = pl.read_parquet(ctrl)
        out["controllers"] = {
            "symbols": df.height,
            "named": df.filter(pl.col("controller_name").is_not_null()).height,
            "types": df.filter(pl.col("controller_name").is_not_null())
            .group_by("controller_type").len().sort("len", descending=True).to_dicts(),
        }
    if graph.exists():
        import sqlite3

        con = sqlite3.connect(graph)
        try:
            out["graph"] = {
                "pairs": con.execute("SELECT COUNT(*) FROM stock_peer").fetchone()[0],
                "by_layer": con.execute(
                    "SELECT layer, COUNT(*) FROM stock_peer GROUP BY layer ORDER BY 2 DESC"
                ).fetchall(),
                "node_types": con.execute(
                    "SELECT node_type, COUNT(*), SUM(stocks) FROM holder_node "
                    "GROUP BY node_type ORDER BY 2 DESC"
                ).fetchall(),
            }
        finally:
            con.close()
    return out


if __name__ == "__main__":
    raise SystemExit(main())
