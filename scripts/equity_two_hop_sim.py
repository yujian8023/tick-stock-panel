#!/usr/bin/env python3
"""两跳（多层穿透）可行性模拟：只读 graph.sqlite，不写任何数据。

背景：当前股权图谱的 7 层关系都是一跳共现（同一实控人 / 同一集团锚点 / 同一股东），
没有沿股东链递归。本脚本估算「在不引入新的付费股权数据」的前提下，两跳能补多少边、
能救活多少只当前无关联的标的，用来判断值不值得单独上线一层。

两种可算的两跳口径（都只依赖现有表）：

A. 上市持股两跳：A ← B(上市公司，直接持有 A) ← B 的集团锚点 C → C 名下另一只 D，
   于是 A ~ D。数据来源 stock_peer(layer=shareholder_listed) + stock_group。

B. 实控人持股补齐：A 的产业实控人 X 同时出现在 B 的十大股东名单里（任意名次），
   于是 A ~ B。本质是「同实控人」层只连被控制的公司，这里把「实控人只是参股」也算进来。

用法：
  python3 scripts/equity_two_hop_sim.py [--db PATH] [--ratio-floor 3] [--max-rank 5]
"""
from __future__ import annotations

import argparse
import collections
import json
import sqlite3
from pathlib import Path

DEFAULT_DB = Path("/Users/yujian/aicoding/aistock/tsp-data/equity/graph.sqlite")


def load(con: sqlite3.Connection):
    con.row_factory = sqlite3.Row
    existing: set[tuple[str, str]] = set()
    peers = collections.Counter()
    for r in con.execute("SELECT symbol_a, symbol_b FROM stock_peer"):
        a, b = r["symbol_a"], r["symbol_b"]
        existing.add((a, b))
        existing.add((b, a))
        peers[a] += 1
        peers[b] += 1
    return existing, peers


def sim_listed_chain(con: sqlite3.Connection, existing: set[tuple[str, str]]) -> dict:
    """A ← 上市 B ← B 的集团锚点 → D。"""
    anchors = collections.defaultdict(set)
    members = collections.defaultdict(set)
    anchor_ratio = collections.defaultdict(dict)
    for r in con.execute("SELECT symbol, group_name, group_ratio FROM stock_group"):
        anchors[r["symbol"]].add(r["group_name"])
        members[r["group_name"]].add(r["symbol"])
        anchor_ratio[r["group_name"]][r["symbol"]] = r["group_ratio"] or 0.0

    listed = [
        (r["symbol_a"], r["symbol_b"], r["weight"])
        for r in con.execute(
            "SELECT symbol_a, symbol_b, weight FROM stock_peer WHERE layer='shareholder_listed'"
        )
    ]
    cand: dict[tuple[str, str], dict] = {}
    for holder, target, w in listed:
        for g in anchors.get(holder, ()):
            for d in members[g]:
                if d == target:
                    continue
                if (target, d) in existing:
                    continue
                key = (target, d) if target < d else (d, target)
                ratio = anchor_ratio[g].get(holder, 0.0)
                if key not in cand or ratio > cand[key]["ratio"]:
                    cand[key] = {"via": holder, "group": g, "ratio": ratio, "weight": w}
    return {"edges": len(cand), "symbols": len({s for k in cand for s in k}), "detail": cand}


def sim_controller_holdings(
    con: sqlite3.Connection,
    existing: set[tuple[str, str]],
    ratio_floor: float,
    max_rank: int,
) -> dict:
    """A 的产业实控人 X 同时是 B 的十大股东（比例/名次可设门槛）。"""
    ctrl = {
        r["symbol"]: r["controller_name"]
        for r in con.execute(
            "SELECT symbol, controller_name FROM stock_controller WHERE layer='controller'"
        )
    }
    holds: dict[str, list[tuple[str, float, int]]] = collections.defaultdict(list)
    for r in con.execute(
        "SELECT symbol, holder_name, ratio, rank FROM stock_holder "
        "WHERE board='total' AND node_type='industrial'"
    ):
        holds[r["holder_name"]].append((r["symbol"], r["ratio"] or 0.0, r["rank"] or 999))

    cand: dict[tuple[str, str], dict] = {}
    for a, x in ctrl.items():
        for b, ratio, rank in holds.get(x, ()):
            if b == a or (a, b) in existing:
                continue
            if ratio < ratio_floor or rank > max_rank:
                continue
            key = (a, b) if a < b else (b, a)
            if key not in cand or ratio > cand[key]["ratio"]:
                cand[key] = {"x": x, "ratio": ratio, "rank": rank}
    return {"edges": len(cand), "symbols": len({s for k in cand for s in k}), "detail": cand}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--ratio-floor", type=float, default=3.0, help="实控人参股比例下限(%%)")
    ap.add_argument("--max-rank", type=int, default=5, help="实控人在 B 的股东名次上限")
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    existing, peers = load(con)
    universe = con.execute(
        "SELECT COUNT(*) FROM (SELECT symbol FROM stock_controller UNION SELECT symbol FROM stock_holder)"
    ).fetchone()[0]
    total_symbols = con.execute("SELECT COUNT(DISTINCT symbol) FROM stock_controller").fetchone()[0]
    listed = sim_listed_chain(con, existing)
    ctrl = sim_controller_holdings(con, existing, args.ratio_floor, args.max_rank)

    def covered_stock(stats: dict) -> int:
        return sum(1 for s in {x for k in stats["detail"] for x in k} if peers.get(s, 0) == 0)

    print(
        json.dumps(
            {
                "db": args.db,
                "symbols_universe": universe,
                "symbols_with_peers": len(peers),
                "symbols_zero_peers": universe - len(peers),
                "A_listed_chain": {
                    "edges": listed["edges"],
                    "symbols": listed["symbols"],
                    "rescued_zero_peer_symbols": covered_stock(listed),
                },
                "B_controller_holding": {
                    "ratio_floor": args.ratio_floor,
                    "max_rank": args.max_rank,
                    "edges": ctrl["edges"],
                    "symbols": ctrl["symbols"],
                    "rescued_zero_peer_symbols": covered_stock(ctrl),
                },
                "note": "两路都是纯增量：已存在的股票对直接跳过，不会顶掉任何现有强关联",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
