#!/usr/bin/env python3
"""产业链主数据校验（纯标准库，不依赖后端依赖）。

用法：
    python3 scripts/validate_industry_chain.py                       # 校验 embodied
    python3 scripts/validate_industry_chain.py --file configs/industry_chains/embodied.json
    python3 scripts/validate_industry_chain.py --instruments ../tsp-data/instruments/instruments.parquet
    python3 scripts/validate_industry_chain.py --json                # 机器可读输出

标的表校验为可选能力：未传 --instruments 时自动探测 data/instruments/instruments.parquet，
文件不存在或缺少 polars 时降级为“跳过并警告”，其余规则照常执行。
退出码：0 = 无 error（warning 不影响）；1 = 存在 error；2 = 文件缺失/JSON 不可解析。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILE = ROOT / "backend" / "app" / "configs" / "industry_chains" / "embodied.json"
DEFAULT_INSTRUMENTS = ROOT / "data" / "instruments" / "instruments.parquet"

TIERS = {"up", "mid", "down"}
RELATIONS = {"supply", "belong", "derive"}
LOCALIZATION = {"full", "partial", "overseas", "early"}
ROLES = {"leader", "member", "related", "reference"}
EVIDENCE = {"solid", "pending", "concept", "reference"}
MARKETS = {"A", "HK", "US", "JP", "EU", "KR", "TW", "UNLISTED"}
A_SYMBOL_RE = re.compile(r"^\d{6}\.(SH|SZ|BJ)$")
HK_SYMBOL_RE = re.compile(r"^\d{5}\.HK$")
STALE_DAYS = 180


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.stats: dict = {}

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def check_structure(data: dict, rep: Report) -> tuple[dict, set]:
    for key in ("chain_id", "name", "version", "nodes", "edges", "companies"):
        if key not in data:
            rep.error(f"缺少顶层字段 {key}")
    nodes = data.get("nodes") or []
    if not nodes:
        rep.error("nodes 为空")

    node_ids: set[str] = set()
    tier_counter: Counter = Counter()
    for idx, node in enumerate(nodes):
        nid = node.get("node_id")
        where = f"nodes[{idx}]"
        if not nid:
            rep.error(f"{where} 缺少 node_id")
            continue
        if nid in node_ids:
            rep.error(f"node_id 重复: {nid}")
        node_ids.add(nid)
        tier = node.get("tier")
        if tier not in TIERS:
            rep.error(f"{where}({nid}) tier 非法: {tier}")
        else:
            tier_counter[tier] += 1
        if not node.get("name"):
            rep.error(f"{where}({nid}) 缺少 name")
        if node.get("localization") not in LOCALIZATION:
            rep.error(f"{where}({nid}) localization 非法: {node.get('localization')}")
        moat = node.get("moat_score")
        if not isinstance(moat, int) or not 0 <= moat <= 100:
            rep.error(f"{where}({nid}) moat_score 需为 0-100 的整数")
        if not isinstance(node.get("order"), int):
            rep.error(f"{where}({nid}) order 需为整数")
        if not isinstance(node.get("level"), int):
            rep.error(f"{where}({nid}) level 需为整数")

    edge_keys: set[tuple[str, str]] = set()
    for idx, edge in enumerate(data.get("edges") or []):
        src, dst = edge.get("src"), edge.get("dst")
        if src not in node_ids:
            rep.error(f"edges[{idx}] src 不存在: {src}")
        if dst not in node_ids:
            rep.error(f"edges[{idx}] dst 不存在: {dst}")
        if edge.get("relation") not in RELATIONS:
            rep.error(f"edges[{idx}] relation 非法: {edge.get('relation')}")
        if (src, dst) in edge_keys:
            rep.error(f"edges[{idx}] 重复边: {src}->{dst}")
        edge_keys.add((src, dst))

    rep.stats["nodes"] = len(nodes)
    rep.stats["nodes_by_tier"] = dict(tier_counter)
    rep.stats["edges"] = len(data.get("edges") or [])
    return {n.get("node_id"): n for n in nodes if n.get("node_id")}, node_ids


def check_companies(data: dict, node_ids: set, rep: Report) -> list[dict]:
    companies = data.get("companies") or []
    if not companies:
        rep.error("companies 为空")

    seen_pair: set[tuple[str, str]] = set()
    primary: dict[str, list[str]] = defaultdict(list)
    per_node_a: dict[str, int] = defaultdict(int)
    evidence_counter: Counter = Counter()
    role_counter: Counter = Counter()
    market_counter: Counter = Counter()
    today = date.today()

    for idx, row in enumerate(companies):
        sym = row.get("symbol")
        where = f"companies[{idx}]({sym or '?'})"
        for key in ("symbol", "name", "node_id", "role", "evidence", "evidence_ref", "market"):
            if not row.get(key):
                rep.error(f"{where} 缺少 {key}")
        if row.get("role") not in ROLES:
            rep.error(f"{where} role 非法: {row.get('role')}")
        if row.get("evidence") not in EVIDENCE:
            rep.error(f"{where} evidence 非法: {row.get('evidence')}")
        if row.get("market") not in MARKETS:
            rep.error(f"{where} market 非法: {row.get('market')}")
        if row.get("node_id") not in node_ids:
            rep.error(f"{where} node_id 不存在: {row.get('node_id')}")
        if not isinstance(row.get("has_quote"), bool):
            rep.error(f"{where} has_quote 需为布尔值")

        market = row.get("market")
        if market == "A":
            if not A_SYMBOL_RE.match(sym or ""):
                rep.error(f"{where} A 股代码格式应为 6 位数字 + .SH/.SZ/.BJ")
            if row.get("has_quote") is not True:
                rep.error(f"{where} A 股必须 has_quote=true")
            per_node_a[row.get("node_id")] += 1
        elif market == "HK":
            if not HK_SYMBOL_RE.match(sym or ""):
                rep.error(f"{where} 港股代码格式应为 5 位数字 + .HK")
        elif row.get("has_quote") is True:
            rep.error(f"{where} 非 A/HK 标的不应 has_quote=true（本地无行情）")

        if market in {"A", "HK"} and row.get("evidence") == "reference":
            rep.warn(f"{where} 有上市主体却标 reference，请确认是否漏了证据")

        pair = (sym, row.get("node_id"))
        if pair in seen_pair:
            rep.error(f"{where} 同一标的在同一环节重复出现")
        seen_pair.add(pair)

        if row.get("role") != "related":
            primary.setdefault(sym, []).append(row.get("node_id"))

        evidence_counter[(market, row.get("evidence"))] += 1
        role_counter[row.get("role")] += 1
        market_counter[market] += 1

        report_date = row.get("report_date")
        if report_date:
            try:
                rd = datetime.strptime(report_date, "%Y-%m-%d").date()
            except ValueError:
                rep.error(f"{where} report_date 格式应为 YYYY-MM-DD")
            else:
                if (today - rd).days > STALE_DAYS:
                    rep.warn(f"{where} report_date {report_date} 已超过 {STALE_DAYS} 天")

    for sym, nodes in primary.items():
        if len(nodes) > 1:
            rep.error(f"{sym} 主环节不唯一: {nodes}（其余环节请用 role=related）")

    # 每个环节至少一家 A 股可交易标的，否则看板会出现空卡片
    for nid in node_ids:
        if per_node_a.get(nid, 0) == 0:
            rep.warn(f"{nid} 没有 A 股标的（仅参考实体），看板该环节将无行情")

    a_rows = [r for r in companies if r.get("market") == "A"]
    a_with_ref = [r for r in a_rows if str(r.get("evidence_ref") or "").strip()]
    coverage = len(a_with_ref) / len(a_rows) if a_rows else 0.0
    if a_rows and coverage < 0.8:
        rep.warn(f"A 股证据来源覆盖率 {coverage:.0%} 低于 80%")

    solid_a = [r for r in a_rows if r.get("evidence") == "solid"]
    rep.stats.update(
        {
            "records": len(companies),
            "unique_symbols": len({(r.get("symbol"), r.get("name")) for r in companies}),
            "a_records": len(a_rows),
            "a_evidence_ref_coverage": round(coverage, 4),
            "a_solid_records": len(solid_a),
            "a_solid_ratio": round(len(solid_a) / len(a_rows), 4) if a_rows else 0.0,
            "evidence_by_market": {f"{m}/{e}": c for (m, e), c in sorted(evidence_counter.items())},
            "roles": dict(role_counter),
            "markets": dict(market_counter),
        }
    )
    return companies


def check_instruments(companies: list[dict], path: Path | None, rep: Report) -> None:
    if path is None or not path.exists():
        rep.warn(f"标的表不存在（{path}），跳过代码存在性校验")
        return
    try:
        import polars as pl  # type: ignore
    except Exception:
        rep.warn("当前 python 缺少 polars，跳过标的表代码存在性校验（格式校验已执行）")
        return
    try:
        df = pl.read_parquet(path, columns=["symbol"])
        universe = set(df["symbol"].to_list())
    except Exception as exc:  # 列名/文件结构变化时不阻塞主流程
        rep.warn(f"读取标的表失败，跳过存在性校验: {exc}")
        return

    missing = [
        r["symbol"]
        for r in companies
        if r.get("market") == "A" and r.get("symbol") not in universe
    ]
    for sym in missing:
        rep.error(f"{sym} 不在标的表中（可能退市或代码写错）")
    rep.stats["instruments_checked"] = path.name
    rep.stats["instruments_missing"] = len(missing)


def main() -> int:
    parser = argparse.ArgumentParser(description="产业链主数据校验")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--instruments", type=Path, default=None)
    parser.add_argument("--json", action="store_true", help="输出 JSON 结果")
    args = parser.parse_args()

    if not args.file.exists():
        print(f"[FAIL] 文件不存在: {args.file}", file=sys.stderr)
        return 2
    try:
        data = load_json(args.file)
    except json.JSONDecodeError as exc:
        print(f"[FAIL] JSON 解析失败: {exc}", file=sys.stderr)
        return 2

    instruments = args.instruments
    if instruments is None and DEFAULT_INSTRUMENTS.exists():
        instruments = DEFAULT_INSTRUMENTS

    rep = Report()
    _, node_ids = check_structure(data, rep)
    companies = check_companies(data, node_ids, rep)
    check_instruments(companies, instruments, rep)

    result = {
        "file": str(args.file),
        "chain_id": data.get("chain_id"),
        "version": data.get("version"),
        "ok": not rep.errors,
        "errors": rep.errors,
        "warnings": rep.warnings,
        "stats": rep.stats,
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        s = rep.stats
        print(f"链: {data.get('name')} ({data.get('chain_id')}) v{data.get('version')}")
        print(
            f"环节 {s.get('nodes')} 个 {s.get('nodes_by_tier')}，边 {s.get('edges')} 条，"
            f"标的记录 {s.get('records')} 条（去重 {s.get('unique_symbols')} 个）"
        )
        print(
            f"A 股记录 {s.get('a_records')} 条，证据来源覆盖 {s.get('a_evidence_ref_coverage', 0):.0%}，"
            f"solid {s.get('a_solid_records')} 条（{s.get('a_solid_ratio', 0):.0%}）"
        )
        print(f"角色分布 {s.get('roles')}，市场分布 {s.get('markets')}")
        for w in rep.warnings:
            print(f"[WARN] {w}")
        for e in rep.errors:
            print(f"[ERROR] {e}")
        print("结果:", "PASS" if not rep.errors else f"FAIL（{len(rep.errors)} 个错误）")

    return 0 if not rep.errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
