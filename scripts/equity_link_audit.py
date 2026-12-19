#!/usr/bin/env python3
"""P5 股权关联审计：结构复核 + 相关性复测。

    python scripts/equity_link_audit.py --data-dir /app/data --out /app/data/equity/audit.json
    python scripts/equity_link_audit.py --data-dir /app/data --skip-corr

A 段（结构复核）：用源表（`financials/holders`、`equity/controllers`、`ext_hy_em`）
独立重算全部 peer 边，与 `equity/graph.sqlite` 逐条比对，再按层抽样复核权重与证据串。

B 段（相关性复测）：取最近 N 个交易日的日收益，比较
「同集团（同/跨行业）」「共同股东（同/跨行业）」与「同行业无关」「跨行业无关」的
收益相关系数，并对同行业口径做 bootstrap 差值区间。

局限：名称规范化与股东分类复用 `app.services.equity_graph`（同一套规则），
本脚本能抓数据漂移、配对遗漏与权重不一致，抓不到分类规则本身的错判；
那部分靠 B 段的异常名单人工过一遍。
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
from collections import defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from itertools import combinations
from math import sqrt
from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.equity_graph import (  # noqa: E402
    _company_names,
    _finance_layer,
    _group_layer,
    _live_symbol_map,
    _norm,
    _shareholder_listed_layer,
    _soe_group_layer,
    _with_node_type,
    classify_holder,
    group_anchors,
)

SEED = 20261219
SAMPLE = {"controller": 100, "controller_gov": 100, "group": 100, "holder": 50,
          "shareholder_listed": 50, "soe_group": 40, "holder_fin": 100}
CORR_DAYS = 120
CORR_CAP = 250
BASE_SAME_IND = 2000
BASE_CROSS_IND = 800

CHANNEL_LIKE = {
    "香港中央结算有限公司", "香港中央结算代理人有限公司", "中央结算系统",
    "中国证券金融股份有限公司", "中央汇金资产管理有限责任公司", "中央汇金投资有限责任公司",
}


# ---------------------------------------------------------------- 源数据

def _industry_map(data_dir: Path) -> dict[str, str]:
    path = data_dir / "ext_data" / "ext_hy_em" / "part.parquet"
    if not path.exists():
        return {}
    df = pl.read_parquet(path).select(["symbol", "所属行业"]).unique(subset=["symbol"])
    return dict(zip(df["symbol"].to_list(), df["所属行业"].to_list(), strict=False))


def _name_map(data_dir: Path) -> dict[str, str]:
    path = data_dir / "instruments" / "instruments.parquet"
    if not path.exists():
        return {}
    df = pl.read_parquet(path).select(["symbol", "name"]).unique(subset=["symbol"])
    return dict(zip(df["symbol"].to_list(), df["name"].to_list(), strict=False))


def _latest_holders(data_dir: Path) -> tuple[pl.DataFrame, str]:
    df = pl.read_parquet(data_dir / "financials" / "holders" / "part.parquet")
    latest = df["period_end"].max()
    df = df.filter(pl.col("period_end") == latest)
    return df, str(latest)


def _stored_pairs(data_dir: Path) -> list[dict]:
    con = sqlite3.connect(f"file:{data_dir / 'equity' / 'graph.sqlite'}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT symbol_a, symbol_b, layer, evidence, weight FROM stock_peer"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _stored_node_types(data_dir: Path) -> dict[str, str]:
    con = sqlite3.connect(f"file:{data_dir / 'equity' / 'graph.sqlite'}?mode=ro", uri=True)
    try:
        return dict(con.execute("SELECT node_key, node_type FROM holder_node").fetchall())
    finally:
        con.close()


# ---------------------------------------------------------------- 独立重算

def _expected_controller(ctrl: pl.DataFrame, industry: dict[str, str]) -> dict[tuple, dict]:
    members: dict[str, list[tuple[str, str, float | None]]] = defaultdict(list)
    for row in ctrl.filter(pl.col("controller_name").is_not_null()).iter_rows(named=True):
        members[row["controller_name"]].append(
            (row["symbol"], row["controller_type"] or "industrial", row["controller_ratio"])
        )
    out: dict[tuple, dict] = {}
    for name, rows in members.items():
        syms = sorted({r[0] for r in rows})
        if len(syms) < 2:
            continue
        ctype = rows[0][1]
        layer = "controller_gov" if ctype == "gov" else "controller"
        n = len(syms)
        mega_gov = layer == "controller_gov" and n > 60
        tier = 1.0 if n <= 10 else (0.75 if n <= 30 else 0.4)
        base = tier * (0.5 if ctype == "gov" else 1.0)
        for a, b in combinations(syms, 2):
            same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
            if mega_gov and not same_ind:
                continue
            weight = round(min(1.0, base + (0.2 if same_ind else 0.0)), 3)
            if mega_gov:
                weight = min(weight, 0.3)
            out[(a, b, layer, name)] = {
                "layer": layer,
                "weight": weight,
                "mega_gov": mega_gov,
                "name": name,
                "group_size": n,
                "same_ind": same_ind,
                "controller_type": ctype,
                "max_ratio": max((r[2] or 0.0) for r in rows),
            }
    return out


def _expected_group(
    ctrl: pl.DataFrame,
    holders: pl.DataFrame,
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> dict[tuple, dict]:
    """集团层：与 equity_graph 用同一套锚点与建边函数重算，避免审计口径漂移。"""
    if "layer" not in ctrl.columns:
        ctrl = ctrl.with_columns(
            pl.when(pl.col("controller_type") == "gov")
            .then(pl.lit("controller_gov"))
            .otherwise(pl.lit("controller"))
            .alias("layer")
        )
    anchors = group_anchors(ctrl, _with_node_type(holders))
    size: dict[str, int] = defaultdict(int)
    for rec in anchors:
        size[rec["group"]] += 1
    rows, _ = _group_layer(anchors, industry, taken)
    out: dict[tuple, dict] = {}
    for a, b, layer, evidence, weight in rows:
        name = evidence.split("：", 1)[1].split("（", 1)[0]
        same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
        out[(a, b, layer, name)] = {
            "layer": "group",
            "weight": weight,
            "name": name,
            "group_size": size.get(name, 0),
            "same_ind": same_ind,
            "anchor_source": "top_holder" if "第一大股东" in evidence else "controller",
        }
    return out


@lru_cache(maxsize=4)
def _holder_counts(data_dir: str) -> dict[str, int]:
    """全量股东表按代码计数，用于消歧同全称的旧代码（口径与建图一致）。"""
    path = Path(data_dir) / "financials" / "holders" / "part.parquet"
    if not path.exists():
        return {}
    df = pl.read_parquet(path, columns=["symbol"])
    return dict(df.group_by("symbol").len().iter_rows())


def _expected_listed(
    holders: pl.DataFrame,
    data_dir: Path,
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> dict[tuple, dict]:
    """上市公司直接持股层：复用建图函数，避免口径漂移。"""
    rows = _shareholder_listed_layer(
        _with_node_type(holders),
        _company_names(data_dir, _holder_counts(str(data_dir))),
        industry,
        taken,
    )
    out: dict[tuple, dict] = {}
    for a, b, layer, evidence, weight in rows:
        name = evidence.split("：", 1)[1].split("（", 1)[0]
        try:
            held = float(evidence.split("持有 ", 1)[1].split("%", 1)[0])
        except Exception:  # noqa: BLE001
            held = None
        out[(a, b, layer, name)] = {
            "layer": layer,
            "weight": weight,
            "name": name,
            "group_size": 0,
            "same_ind": "·同行业" in evidence,
            "held_ratio": held,
        }
    return out


def _expected_soe(
    holders: pl.DataFrame,
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> dict[tuple, dict]:
    """同国企集团层：直接复用建图函数，避免口径漂移。"""
    rows = _soe_group_layer(_with_node_type(holders), industry, taken)
    out: dict[tuple, dict] = {}
    for a, b, layer, evidence, weight in rows:
        name = evidence.split("：", 1)[1].split("（", 1)[0]
        out[(a, b, layer, name)] = {
            "layer": layer,
            "weight": weight,
            "name": name,
            "group_size": 0,
            "same_ind": "·同行业" in evidence,
            "soe_umbrella": True,
        }
    return out


def _expected_fin(
    holders: pl.DataFrame,
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> dict[tuple, dict]:
    """资管/创投低置信层：直接复用建图函数，避免口径漂移。"""
    rows = _finance_layer(_with_node_type(holders), industry, taken)
    out: dict[tuple, dict] = {}
    for a, b, layer, evidence, weight in rows:
        name = evidence.split("：", 1)[1].split("（", 1)[0]
        out[(a, b, layer, name)] = {
            "layer": layer,
            "weight": weight,
            "name": name,
            "group_size": 0,
            "same_ind": f"·同行业" in evidence,
        }
    return out


def _expected_holder(holders: pl.DataFrame, industry: dict[str, str]) -> tuple[dict[tuple, dict], dict[str, dict]]:
    h = holders.with_columns(
        pl.struct(["holder_name", "holder_type"])
        .map_elements(
            lambda s: classify_holder(s["holder_name"], s["holder_type"]), return_dtype=pl.String
        )
        .alias("node_type")
    ).with_columns(
        (pl.col("node_type") + ":" + pl.col("holder_name").map_elements(_norm, return_dtype=pl.String))
        .alias("node_key")
    )
    per_stock = h.group_by(["node_key", "symbol", "board"]).agg(pl.col("ratio").sum().alias("ratio"))
    nodes: dict[str, dict] = {}
    for rec in per_stock.group_by("node_key").agg(
        pl.col("symbol").unique().alias("syms"),
        pl.col("ratio").sum().alias("total_ratio"),
    ).iter_rows(named=True):
        nodes[rec["node_key"]] = {
            "syms": sorted(set(rec["syms"])),
            "total_ratio": rec["total_ratio"],
            "node_type": rec["node_key"].split(":", 1)[0],
            "name": rec["node_key"].split(":", 1)[1],
        }

    out: dict[tuple, dict] = {}
    for key, node in nodes.items():
        if node["node_type"] != "industrial":
            continue
        syms = node["syms"]
        if len(syms) < 2:
            continue
        decay = 1.0 / max(1.0, sqrt(len(syms) - 1))
        for a, b in combinations(syms, 2):
            same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
            out[(a, b, "holder", node["name"])] = {
                "layer": "holder",
                "weight": round(min(1.0, 0.6 * decay + (0.2 if same_ind else 0.0)), 3),
                "name": node["name"],
                "group_size": len(syms),
                "same_ind": same_ind,
                "total_ratio": node["total_ratio"],
            }
    return out, nodes


# ---------------------------------------------------------------- A 段

def _flags(sample: dict, layer: str, expected: dict, names: dict[str, str], node_types: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
    """返回 (结构错误, 语义风险, 提示)。结构错误说明这条边与源表不一致；
    语义风险说明边本身没错，但这条关系的说服力弱；提示不影响判定。"""
    errors: list[str] = []
    risks: list[str] = []
    info: list[str] = []
    if sample["symbol_a"] == sample["symbol_b"]:
        errors.append("self_pair")
    if not expected:
        errors.append("edge_not_reproducible")
        return errors, risks, info
    if layer != expected.get("layer"):
        errors.append("layer_mismatch")
    if expected.get("weight") != sample["weight"]:
        errors.append("weight_mismatch")
    if expected.get("name") and _norm(expected["name"]) not in _norm(sample["evidence"]):
        errors.append("evidence_mismatch")

    if layer == "holder_fin":
        info.append("low_confidence_layer")
    elif layer == "shareholder_listed":
        # 直接持股层：持股 ≥1% 才出边，1~3% 只作信息提示，不算风险
        ratio = expected.get("held_ratio")
        if ratio is not None and ratio < 3:
            info.append("small_holding")
        if ratio is not None and ratio >= 50:
            info.append("controlling_stake")
    elif layer == "soe_group":
        info.append("soe_umbrella_layer")
    elif layer == "group":
        name = expected.get("name") or ""
        if expected.get("group_size", 0) > 30:
            risks.append("huge_group")
        if expected.get("anchor_source") == "top_holder":
            info.append("group_via_top_holder")
        if "," in name or "、" in name:
            risks.append("joint_controller")
    elif layer in {"controller", "controller_gov"}:
        ratio = expected.get("max_ratio")
        if ratio is None:
            info.append("controller_ratio_missing")
        elif ratio < 3 and layer == "controller":
            risks.append("weak_controller_ratio")
        elif ratio < 3:
            info.append("gov_ratio_indirect")
        name = expected.get("name") or ""
        if "," in name or "、" in name:
            risks.append("joint_controller")
        if expected.get("group_size", 0) > 60:
            risks.append("huge_group")
    else:
        node_key = "industrial:" + _norm(expected.get("name") or "")
        if node_types.get(node_key) and node_types[node_key] != "industrial":
            risks.append("excluded_node_type")
        if expected.get("group_size", 0) > 25:
            risks.append("dispersed_holder")
        if (expected.get("name") or "") in CHANNEL_LIKE:
            risks.append("channel_like_name")
        if len(expected.get("name") or "") <= 2:
            risks.append("short_name")
        if (expected.get("total_ratio") or 0) < 0.5:
            risks.append("tiny_total_ratio")
    if "ST" in (names.get(sample["symbol_a"]) or "") or "ST" in (
        names.get(sample["symbol_b"]) or ""
    ):
        info.append("st_stock")
    return errors, risks, info


def _entity_from_evidence(evidence: str) -> str:
    if "：" not in (evidence or ""):
        return ""
    return evidence.split("：", 1)[1].split("（", 1)[0]


def _match_expected(row: dict, expected_list: dict) -> dict:
    """按 (a,b,layer) 分组后，用证据里的实体名对齐重算结果；同名多实体时退回权重最近的一条。"""
    key = (row["symbol_a"], row["symbol_b"], row["layer"])
    candidates = expected_list.get(key) or []
    if not candidates:
        return {}
    entity = _norm(_entity_from_evidence(row["evidence"]))
    for exp in candidates:
        if _norm(exp["name"]) == entity:
            return exp
    return min(candidates, key=lambda e: abs(e["weight"] - row["weight"]))


def structural_audit(
    data_dir: Path,
    industry: dict[str, str],
    names: dict[str, str],
    holders: pl.DataFrame,
    ctrl: pl.DataFrame,
) -> dict:
    stored = _stored_pairs(data_dir)
    node_types = _stored_node_types(data_dir)
    expected_ctrl = _expected_controller(ctrl, industry)
    expected_holder, nodes = _expected_holder(holders, industry)
    taken = {
        (a, b) if a < b else (b, a)
        for a, b, _layer, _n in list(expected_ctrl) + list(expected_holder)
    }
    expected_listed = _expected_listed(holders, data_dir, industry, taken)
    taken |= {(a, b) if a < b else (b, a) for a, b, _layer, _n in expected_listed}
    expected_group = _expected_group(ctrl, holders, industry, taken)
    taken |= {(a, b) if a < b else (b, a) for a, b, _layer, _n in expected_group}
    expected_soe = _expected_soe(holders, industry, taken)
    taken |= {(a, b) if a < b else (b, a) for a, b, _layer, _n in expected_soe}
    expected_fin = _expected_fin(holders, industry, taken)

    expected_list: dict[tuple, list[dict]] = defaultdict(list)
    for (a, b, layer, _name), val in {
        **expected_ctrl, **expected_holder, **expected_listed, **expected_group,
        **expected_soe, **expected_fin
    }.items():
        expected_list[(a, b, layer)].append(val)
    stored_groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in stored:
        stored_groups[(row["symbol_a"], row["symbol_b"], row["layer"])].append(row)

    missing = 0
    for key, exps in expected_list.items():
        missing += max(0, len(exps) - len(stored_groups.get(key, [])))
    extra = 0
    weight_diff: list[dict] = []
    evidence_diff: list[dict] = []
    for key, rows in stored_groups.items():
        exps = expected_list.get(key, [])
        extra += max(0, len(rows) - len(exps))
        unmatched = list(exps)
        for row in rows:
            entity = _norm(_entity_from_evidence(row["evidence"]))
            hit = next((e for e in unmatched if _norm(e["name"]) == entity), None)
            if hit is None:
                evidence_diff.append({
                    "pair": [row["symbol_a"], row["symbol_b"], row["layer"]],
                    "evidence": row["evidence"],
                    "candidates": [e["name"] for e in exps][:3],
                })
                hit = min(exps, key=lambda e: abs(e["weight"] - row["weight"])) if exps else None
            if hit is None:
                continue
            if hit in unmatched:
                unmatched.remove(hit)
            if abs(hit["weight"] - row["weight"]) > 1e-6:
                weight_diff.append({
                    "pair": [row["symbol_a"], row["symbol_b"], row["layer"]],
                    "name": hit["name"], "stored": row["weight"], "expected": hit["weight"],
                })

    rng = random.Random(SEED)
    samples: dict[str, dict] = {}
    manual: list[dict] = []
    for layer, size in SAMPLE.items():
        pool = [r for r in stored if r["layer"] == layer]
        picked = rng.sample(pool, min(size, len(pool)))
        struct_ok = 0
        semantic_ok = 0
        reasons: dict[str, int] = defaultdict(int)
        for row in picked:
            exp = _match_expected(row, expected_list)
            errors, risks, info = _flags(row, layer, exp, names, node_types)
            if not errors:
                struct_ok += 1
            if not errors and not risks:
                semantic_ok += 1
            for f in errors + risks + info:
                reasons[f] += 1
            if errors or risks or len(manual) < 10:
                manual.append({
                    "layer": layer,
                    "pair": [row["symbol_a"], row["symbol_b"]],
                    "names": [names.get(row["symbol_a"]), names.get(row["symbol_b"])],
                    "industries": [industry.get(row["symbol_a"]), industry.get(row["symbol_b"])],
                    "weight": row["weight"],
                    "evidence": row["evidence"],
                    "errors": errors,
                    "risks": risks,
                    "info": info,
                })
        samples[layer] = {
            "population": len(pool),
            "sampled": len(picked),
            "structurally_clean": struct_ok,
            "semantically_clean": semantic_ok,
            "flag_reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
        }

    # 可疑度排序：拿掉「正常」样本，按分散度与权重排一遍，供人工复核
    def suspicion(row: dict) -> tuple:
        exp = _match_expected(row, expected_list)
        score = 0
        if row["layer"] == "holder_fin":
            score += 0
        elif row["layer"] == "group":
            score += 1 if (exp.get("group_size", 0) > 30) else 0
        elif row["layer"] == "holder":
            score += max(0, exp.get("group_size", 0) - 10)
            score += 1 if (exp.get("total_ratio") or 0) < 1 else 0
            score += 2 if (exp.get("name") or "") in CHANNEL_LIKE else 0
        else:
            score += 2 if (exp.get("max_ratio") is not None and exp["max_ratio"] < 5) else 0
            score += 1 if exp.get("group_size", 0) > 30 else 0
        score += 2 if (exp.get("name") or "") in CHANNEL_LIKE else 0
        return (score, row["weight"])

    ranked = sorted(stored, key=suspicion, reverse=True)[:40]
    review = []
    for row in ranked:
        exp = _match_expected(row, expected_list)
        review.append({
            "layer": row["layer"], "pair": [row["symbol_a"], row["symbol_b"]],
            "names": [names.get(row["symbol_a"]), names.get(row["symbol_b"])],
            "industries": [industry.get(row["symbol_a"]), industry.get(row["symbol_b"])],
            "weight": row["weight"], "evidence": row["evidence"],
            "group_size": exp.get("group_size"), "total_ratio": exp.get("total_ratio"),
        })

    return {
        "stored_pairs": len(stored),
        "expected_pairs": sum(len(v) for v in expected_list.values()),
        "distinct_pair_layers": len(expected_list),
        "multi_entity_pairs": sum(1 for v in expected_list.values() if len(v) > 1),
        "missing_edges": missing,
        "extra_edges": extra,
        "weight_mismatch": len(weight_diff),
        "evidence_mismatch": len(evidence_diff),
        "mismatch_examples": (weight_diff[:5] + evidence_diff[:5]),
        "nodes": len(nodes),
        "samples": samples,
        "manual_review_top": review,
        "sample_details": manual[:40],
    }


# ---------------------------------------------------------------- B 段

def _load_returns(data_dir: Path, days: int) -> tuple[dict[str, np.ndarray], list[str]]:
    files = sorted((data_dir / "kline_daily").glob("date=*"))
    files = files[-(days + 5):]
    by_date: dict[str, dict[str, float]] = {}
    for path in files:
        part = path / "part.parquet"
        if not part.exists():
            continue
        table = pl.read_parquet(part).select(["symbol", "close"])
        by_date[str(path.name).split("=", 1)[1]] = dict(
            zip(table["symbol"].to_list(), table["close"].to_list(), strict=False)
        )
    dates = sorted(by_date)
    if len(dates) < days:
        return {}, dates
    dates = dates[-days:]
    syms: set[str] = set()
    for d in dates:
        syms.update(by_date[d])
    series: dict[str, list[float]] = defaultdict(list)
    for d in dates:
        row = by_date[d]
        for s in syms:
            v = row.get(s)
            series[s].append(v if v is not None else float("nan"))
    out: dict[str, np.ndarray] = {}
    for s, vals in series.items():
        arr = np.asarray(vals, dtype=float)
        mask = np.isfinite(arr)
        if mask.sum() < days * 0.9:
            continue
        filled = np.where(mask, arr, np.nan)
        # 缺一天就整段丢掉首尾，避免用 ffill 造出不存在的收益
        if not np.isfinite(filled).all():
            continue
        ret = filled[1:] / filled[:-1] - 1.0
        if np.isfinite(ret).all():
            out[s] = ret
    return out, dates


def _market_returns(data_dir: Path, dates: list[str], index: str = "000300.SH") -> np.ndarray | None:
    vals: list[float] = []
    for d in dates:
        part = data_dir / "kline_index_daily" / f"date={d}" / "part.parquet"
        if not part.exists():
            return None
        table = pl.read_parquet(part).select(["symbol", "close"])
        hit = table.filter(pl.col("symbol") == index)
        if hit.is_empty():
            return None
        vals.append(float(hit["close"][0]))
    arr = np.asarray(vals)
    return arr[1:] / arr[:-1] - 1.0


def _residual(series: np.ndarray, market: np.ndarray) -> np.ndarray:
    beta, alpha = np.polyfit(market, series, 1)
    return series - (alpha + beta * market)


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.corrcoef(a, b)[0, 1])


def _stats(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0}
    arr = np.asarray(vals)
    return {
        "n": len(vals),
        "median": round(float(np.median(arr)), 4),
        "mean": round(float(arr.mean()), 4),
        "p25": round(float(np.percentile(arr, 25)), 4),
        "p75": round(float(np.percentile(arr, 75)), 4),
        "share_gt_0.5": round(float((arr >= 0.5).mean()), 3),
    }


def correlation_audit(
    data_dir: Path,
    industry: dict[str, str],
    names: dict[str, str],
    stored: list[dict],
) -> dict:
    returns, dates = _load_returns(data_dir, CORR_DAYS)
    if len(returns) < 200:
        return {"ok": False, "reason": f"日线不足：{len(returns)} 只"}
    market = _market_returns(data_dir, dates)
    universe = sorted(s for s in returns if "ST" not in (names.get(s) or ""))
    universe_set = set(universe)
    resid = {s: _residual(returns[s], market) for s in universe} if market is not None else {}

    related = {frozenset((r["symbol_a"], r["symbol_b"])) for r in stored}
    controller_of: dict[str, set[str]] = defaultdict(set)
    con = sqlite3.connect(f"file:{data_dir / 'equity' / 'graph.sqlite'}?mode=ro", uri=True)
    try:
        for sym, cname in con.execute("SELECT symbol, controller_name FROM stock_controller"):
            controller_of[sym].add(cname)
    finally:
        con.close()

    def usable(a: str, b: str) -> bool:
        return a in universe_set and b in universe_set and a != b

    buckets: dict[str, list[dict]] = defaultdict(list)
    for row in stored:
        a, b = row["symbol_a"], row["symbol_b"]
        if not usable(a, b):
            continue
        same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
        side = "same" if same_ind else "cross"
        if row["layer"] == "shareholder_listed":
            # 直接持股层按持股比例分档：>=20% / 5-20% / 1-5%（权重已含同行业 +0.05）
            tier = "high" if row["weight"] >= 0.65 else ("mid" if row["weight"] >= 0.45 else "low")
            key = f"shareholder_listed_{tier}_{side}_ind"
        else:
            key = f"{row['layer']}_{side}_ind"
        if key not in {"controller_same_ind", "controller_cross_ind", "controller_gov_same_ind",
                       "controller_gov_cross_ind", "group_same_ind", "group_cross_ind",
                       "holder_same_ind", "holder_cross_ind",
                       "holder_fin_same_ind", "holder_fin_cross_ind",
                       "shareholder_listed_high_same_ind", "shareholder_listed_high_cross_ind",
                       "shareholder_listed_mid_same_ind", "shareholder_listed_mid_cross_ind",
                       "shareholder_listed_low_same_ind", "shareholder_listed_low_cross_ind"}:
            continue
        buckets[key].append(row)

    rng = random.Random(SEED + 1)
    picked: dict[str, list[dict]] = {}
    for key, rows in buckets.items():
        picked[key] = rng.sample(rows, min(CORR_CAP, len(rows))) if rows else []

    by_ind: dict[str, list[str]] = defaultdict(list)
    for s in universe:
        ind = industry.get(s)
        if ind:
            by_ind[ind].append(s)

    def sample_same_ind(count: int) -> list[tuple[str, str]]:
        """按「同行业股票对数」加权抽取，保证基线覆盖所有行业而不是前几个行业。"""
        out: list[tuple[str, str]] = []
        inds = sorted(k for k, v in by_ind.items() if len(v) >= 5)
        weights = [len(by_ind[i]) * (len(by_ind[i]) - 1) / 2 for i in inds]
        tries = 0
        while len(out) < count and tries < count * 200:
            tries += 1
            ind = rng.choices(inds, weights=weights, k=1)[0]
            a, b = rng.sample(by_ind[ind], 2)
            if frozenset((a, b)) in related:
                continue
            if controller_of[a] & controller_of[b]:
                continue
            out.append((a, b))
        return out

    def sample_cross_ind(count: int) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        inds = sorted(k for k, v in by_ind.items() if v)
        while len(out) < count:
            i1, i2 = rng.sample(inds, 2)
            a, b = rng.choice(by_ind[i1]), rng.choice(by_ind[i2])
            if frozenset((a, b)) in related or (controller_of[a] & controller_of[b]):
                continue
            out.append((a, b))
        return out

    baseline_same = sample_same_ind(BASE_SAME_IND)
    baseline_cross = sample_cross_ind(BASE_CROSS_IND)

    def measure(pairs: list[tuple[str, str]], clusters: list[str] | None = None) -> dict:
        raw, res = [], []
        for a, b in pairs:
            if not usable(a, b):
                continue
            r = _corr(returns[a], returns[b])
            if np.isfinite(r):
                raw.append(float(r))
            if resid:
                rr = _corr(resid[a], resid[b])
                if np.isfinite(rr):
                    res.append(float(rr))
        out = {"raw": _stats(raw), "residual": _stats(res)}
        out["values"] = raw
        out["residual_values"] = res
        out["clusters"] = clusters or [f"{a}|{b}" for a, b in pairs]
        return out

    measured: dict[str, dict] = {}
    for key, rows in picked.items():
        pairs = [(r["symbol_a"], r["symbol_b"]) for r in rows]
        # 同集团按实控人聚类、共同股东按股东名聚类，避免把 C(n,2) 当独立样本
        clusters = [r["evidence"].split("：", 1)[-1].split("（", 1)[0] for r in rows]
        measured[key] = measure(pairs, clusters)
    measured["baseline_same_ind"] = measure(baseline_same, None)
    measured["baseline_cross_ind"] = measure(baseline_cross, None)

    # weight 分档：holder 层强/弱边
    weight_buckets: dict[str, dict] = {}
    for key in ("holder_same_ind", "holder_cross_ind"):
        for label, cond in (("strong_ge_0.6", lambda w: w >= 0.6), ("weak_lt_0.6", lambda w: w < 0.6)):
            rows = [r for r in picked.get(key, []) if cond(r["weight"])]
            weight_buckets[f"{key}_{label}"] = measure(
                [(r["symbol_a"], r["symbol_b"]) for r in rows]
            )

    def _boot(base_vals: list[float], other_vals: list[float], clusters: list[str], reps: int = 800) -> dict:
        rng2 = random.Random(SEED + 2)
        by_cluster: dict[str, list[float]] = defaultdict(list)
        for v, c in zip(other_vals, clusters, strict=False):
            by_cluster[c].append(v)
        keys = list(by_cluster)
        diffs = []
        for _ in range(reps):
            pick = [rng2.choice(keys) for _ in keys]
            o = [v for k in pick for v in by_cluster[k]]
            b = [rng2.choice(base_vals) for _ in base_vals]
            diffs.append(float(np.median(o)) - float(np.median(b)))
        arr = np.asarray(diffs)
        return {
            "diff_median": round(float(np.median(other_vals)) - float(np.median(base_vals)), 4),
            "ci95": [round(float(np.percentile(arr, 2.5)), 4), round(float(np.percentile(arr, 97.5)), 4)],
        }

    def boot_diff(base: dict, other: dict, reps: int = 800) -> dict:
        """other - base 的中位数差值区间；组内按 cluster 重采样。"""
        out = _boot(base["values"], other["values"], other["clusters"], reps)
        if base.get("residual_values") and other.get("residual_values"):
            out["residual"] = _boot(
                base["residual_values"], other["residual_values"], other["clusters"], reps
            )
        return out

    comparisons = {}
    for key in ("controller_same_ind", "controller_gov_same_ind", "group_same_ind", "holder_same_ind", "holder_fin_same_ind",
                "shareholder_listed_high_same_ind", "shareholder_listed_mid_same_ind", "shareholder_listed_low_same_ind"):
        if measured.get(key, {}).get("values") and measured["baseline_same_ind"]["values"]:
            comparisons[key] = boot_diff(measured["baseline_same_ind"], measured[key])
    for key in ("controller_cross_ind", "controller_gov_cross_ind", "group_cross_ind", "holder_cross_ind", "holder_fin_cross_ind",
                "shareholder_listed_high_cross_ind", "shareholder_listed_mid_cross_ind", "shareholder_listed_low_cross_ind"):
        if measured.get(key, {}).get("values") and measured["baseline_cross_ind"]["values"]:
            comparisons[key] = boot_diff(measured["baseline_cross_ind"], measured[key])

    def dump(key: str) -> dict:
        m = measured.get(key, {})
        out = {"raw": m.get("raw", {"n": 0}), "residual": m.get("residual", {"n": 0})}
        if m.get("clusters"):
            out["n_clusters"] = len(set(m["clusters"]))
        return out

    return {
        "ok": True,
        "days": len(next(iter(returns.values()))) if returns else 0,
        "start": dates[0] if dates else None,
        "end": dates[-1] if dates else None,
        "universe": len(universe),
        "market_index": "000300.SH" if market is not None else None,
        "categories": {k: dump(k) for k in measured},
        "weight_buckets": {
            k: {"raw": v["raw"], "residual": v["residual"]} for k, v in weight_buckets.items()
        },
        "vs_baseline": comparisons,
    }


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/app/data")
    ap.add_argument("--out", default=None)
    ap.add_argument("--skip-corr", action="store_true")
    args = ap.parse_args()
    data_dir = Path(args.data_dir)

    industry = _industry_map(data_dir)
    names = _name_map(data_dir)
    holders, period = _latest_holders(data_dir)
    ctrl = pl.read_parquet(data_dir / "equity" / "controllers" / "part.parquet")
    # 与建图一致：剔除更名留下的旧代码，否则审计会把冗余边当成缺失
    stale = _live_symbol_map(data_dir, _holder_counts(str(data_dir)))
    if stale:
        holders = holders.filter(~pl.col("symbol").is_in(list(stale)))
        ctrl = ctrl.filter(~pl.col("symbol").is_in(list(stale)))

    report: dict = {
        "generated_at": datetime.now(UTC).isoformat(),
        "period_end": period,
        "industry_symbols": len(industry),
        "structural": structural_audit(data_dir, industry, names, holders, ctrl),
    }
    if not args.skip_corr:
        report["correlation"] = correlation_audit(data_dir, industry, names, _stored_pairs(data_dir))

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    # 终端只打摘要，完整明细落盘
    s = report["structural"]
    brief = {
        "period_end": period,
        "consistency": {
            k: s[k] for k in ("stored_pairs", "expected_pairs", "distinct_pair_layers",
                              "multi_entity_pairs", "missing_edges", "extra_edges",
                              "weight_mismatch", "evidence_mismatch")
        },
        "samples": s["samples"],
        "correlation": {
            k: v for k, v in (report.get("correlation") or {}).items()
            if k in {"ok", "days", "start", "end", "universe", "categories", "weight_buckets", "vs_baseline", "reason"}
        },
    }
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
