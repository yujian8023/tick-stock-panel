"""具身智能产业链看板服务。

定位与边界（对应 docs/industry-chain-research-plan.md v4）：
- 环节与公司来自人工主数据 ``app/configs/industry_chains/embodied.json``，概念板块不参与归类；
- 行情只看本地 ``kline_daily``，只有 ``has_quote=true`` 的 A 股参与环节聚合；
- 海外/未上市实体仅作位置参考，不给行情、不进中位数；
- 证据等级（solid/pending/concept/reference）原样透出，不做二次推断。

主数据可在数据卷覆盖：``${DATA_DIR}/industry_chains/embodied.json`` 优先于镜像内配置，
便于季度更新不必重建镜像。
"""

from __future__ import annotations

import json
import logging
import re
import statistics
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl

from app.services import industry_sangao

logger = logging.getLogger(__name__)

CHAIN_ID = "embodied"
CONFIG_DIR_NAME = "industry_chains"
BUILTIN_CONFIG_DIR = Path(__file__).resolve().parents[1] / "configs" / "industry_chains"
CONFIG_NAME = f"{CONFIG_DIR_NAME}/{CHAIN_ID}.json"
BUILTIN_CONFIG = BUILTIN_CONFIG_DIR / f"{CHAIN_ID}.json"

CHAIN_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,31}$")

# 行情窗口：61 根日线支撑 1/5/20/60 日涨幅
_LOOKBACK_BARS = 61
_LOOKBACK_DAYS = 150
_BOARD_TTL_SECONDS = 60

_DATE_DIR = "date="

_cache_lock = threading.Lock()
_chain_cache: dict[str, tuple[float, dict]] = {}
_board_cache: dict[str, tuple[float, dict]] = {}


# ================================================================
# 主数据加载
# ================================================================

def chain_dir(data_dir: Path | str | None = None) -> Path:
    """数据卷目录优先（可整体覆盖多链），回退到镜像内配置目录。"""
    if data_dir:
        candidate = Path(data_dir) / CONFIG_DIR_NAME
        if candidate.is_dir():
            return candidate
    return BUILTIN_CONFIG_DIR


def chain_path(data_dir: Path | str | None = None, chain_id: str = CHAIN_ID) -> Path:
    """数据卷覆盖优先，回退到镜像内配置。"""
    path = chain_dir(data_dir) / f"{chain_id}.json"
    if path.exists():
        return path
    return BUILTIN_CONFIG_DIR / f"{chain_id}.json"


def available_chains(data_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """扫描配置目录，返回链库卡片（只列出主数据文件 ``<chain_id>.json``）。"""
    seen: dict[str, Path] = {}
    for root in (BUILTIN_CONFIG_DIR, chain_dir(data_dir)):
        if not root.is_dir():
            continue
        for f in sorted(root.glob("*.json")):
            if not CHAIN_ID_PATTERN.match(f.stem):
                continue
            seen[f.stem] = f

    cards: list[dict[str, Any]] = []
    for cid, path in seen.items():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("产业链主数据读取失败 %s: %s", path, exc)
            continue
        nodes = payload.get("nodes", [])
        companies = payload.get("companies", [])
        counts = _evidence_counts(companies)
        cards.append(
            {
                "chain_id": payload.get("chain_id") or cid,
                "name": payload.get("name") or cid,
                "version": payload.get("version"),
                "status": payload.get("status"),
                "chain_tier": payload.get("chain_tier", "main"),
                "views": payload.get("views", ["tier"]),
                "updated_at": payload.get("updated_at"),
                "node_count": len(nodes),
                "company_count": len({(c.get("symbol"), c.get("name")) for c in companies}),
                "record_count": len(companies),
                "quoted_count": sum(1 for c in companies if c.get("has_quote")),
                "evidence_counts": counts,
                # 分母排除「参考」（海外/未上市，不参与取证），与看板口径一致
                "solid_ratio": round(
                    counts.get("solid", 0)
                    / max(len(companies) - counts.get("reference", 0), 1),
                    4,
                ),
            }
        )
    return cards


def load_chain(data_dir: Path | str | None = None, chain_id: str = CHAIN_ID) -> dict[str, Any]:
    path = chain_path(data_dir, chain_id)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        raise FileNotFoundError(f"产业链主数据不存在: {path}") from None

    key = str(path)
    with _cache_lock:
        cached = _chain_cache.get(key)
        if cached and cached[0] == mtime:
            return cached[1]

    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("chain_id") != chain_id:
        raise ValueError(f"主数据 chain_id 非法: {payload.get('chain_id')}（期望 {chain_id}）")
    with _cache_lock:
        _chain_cache[key] = (mtime, payload)
    return payload


def _index_chain(chain: dict) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    nodes = {n["node_id"]: n for n in chain.get("nodes", [])}
    by_node: dict[str, list[dict]] = {nid: [] for nid in nodes}
    for row in chain.get("companies", []):
        by_node.setdefault(row["node_id"], []).append(row)
    return nodes, by_node


# ================================================================
# 行情
# ================================================================

def _data_dir_of(repo: Any) -> Path | None:
    store = getattr(repo, "store", None)
    data_dir = getattr(store, "data_dir", None)
    return Path(data_dir) if data_dir else None


def _recent_daily_files(root: Path, bars: int = _LOOKBACK_BARS) -> list[str]:
    """最近 N 个交易日的 part.parquet；只读需要的分区，避免扫全量 5000+ 文件。"""
    days = sorted(p.name[len(_DATE_DIR):] for p in root.iterdir() if p.is_dir() and p.name.startswith(_DATE_DIR))
    files = [root / f"{_DATE_DIR}{d}" / "part.parquet" for d in days[-bars:]]
    return [str(f) for f in files if f.exists()]


def _fetch_bars_local(data_dir: Path, symbols: list[str]) -> dict[str, list[tuple]]:
    root = data_dir / "kline_daily"
    if not root.exists():
        return {}
    files = _recent_daily_files(root)
    if not files:
        return {}
    df = (
        pl.scan_parquet(files)
        .filter(pl.col("symbol").is_in(symbols))
        .select(["symbol", "date", "close", "amount"])
        .collect()
    )
    if df.is_empty():
        return {}
    df = df.sort(["symbol", "date"], descending=[False, True])
    out: dict[str, list[tuple]] = {}
    for symbol, date, close, amount in df.iter_rows():
        out.setdefault(symbol, []).append((date, close, amount))
    return out


def _fetch_bars_sql(repo: Any, symbols: list[str]) -> dict[str, list[tuple]]:
    """DuckDB 回退：分区目录不可用（或 polars 读失败）时走 kline_daily 视图。"""
    placeholders = ",".join("?" for _ in symbols)
    sql = f"""
        WITH w AS (
            SELECT symbol, date, close, amount,
                   row_number() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn
            FROM kline_daily
            WHERE symbol IN ({placeholders})
              AND date >= (SELECT max(date) - INTERVAL {_LOOKBACK_DAYS} DAY FROM kline_daily)
        )
        SELECT symbol, date, close, amount, rn FROM w WHERE rn <= {_LOOKBACK_BARS}
        ORDER BY symbol, rn
    """
    rows = repo.execute_all(sql, symbols)
    out: dict[str, list[tuple]] = {}
    for symbol, date, close, amount, _rn in rows:
        out.setdefault(symbol, []).append((date, close, amount))
    return out


def _fetch_bars(repo: Any, symbols: list[str]) -> dict[str, list[tuple]]:
    """取每只标的最近 N 根日线，返回 {symbol: [(date, close, amount), ...]} 按日期倒序。"""
    if not symbols:
        return {}
    data_dir = _data_dir_of(repo)
    if data_dir is not None:
        try:
            bars = _fetch_bars_local(data_dir, symbols)
            if bars:
                return bars
        except Exception as exc:  # noqa: BLE001 - 分区格式变动时回退 SQL，不阻塞看板
            logger.warning("industry_chain local kline read failed, fallback to duckdb: %s", exc)
    return _fetch_bars_sql(repo, symbols)


def _pct(new: float | None, old: float | None) -> float | None:
    if new is None or old in (None, 0):
        return None
    return round((new / old - 1) * 100, 2)


def _quote_stats(bars: list[tuple]) -> dict[str, Any]:
    """单只标的的行情摘要；数据不足返回 None 字段而不是 0，避免看板误读。"""
    if not bars:
        return {
            "trade_date": None,
            "close": None,
            "pct_chg": None,
            "pct_5d": None,
            "pct_20d": None,
            "pct_60d": None,
            "amount": None,
            "amount_avg20": None,
        }

    def close_at(idx: int) -> float | None:
        return bars[idx][1] if len(bars) > idx else None

    latest_close = close_at(0)
    amounts20 = [b[2] for b in bars[:20] if b[2] is not None]
    return {
        "trade_date": bars[0][0].isoformat() if bars[0][0] else None,
        "close": round(latest_close, 2) if latest_close is not None else None,
        "pct_chg": _pct(latest_close, close_at(1)),
        "pct_5d": _pct(latest_close, close_at(5)),
        "pct_20d": _pct(latest_close, close_at(20)),
        "pct_60d": _pct(latest_close, close_at(60)),
        "amount": round(bars[0][2], 0) if bars[0][2] is not None else None,
        "amount_avg20": round(statistics.fmean(amounts20), 0) if amounts20 else None,
    }


def _aggregate_node(rows: list[dict], quotes: dict[str, dict]) -> dict[str, Any]:
    """环节聚合：只统计有行情的成分，中位数抗单只异常。"""
    symbols = {r["symbol"] for r in rows}
    pct = [q["pct_chg"] for sym, q in quotes.items() if sym in symbols and q.get("pct_chg") is not None]
    pct20 = [q["pct_20d"] for sym, q in quotes.items() if sym in symbols and q.get("pct_20d") is not None]
    amounts = [q["amount"] for sym, q in quotes.items() if sym in symbols and q.get("amount") is not None]
    return {
        "pct_chg_median": round(statistics.median(pct), 2) if pct else None,
        "pct_20d_median": round(statistics.median(pct20), 2) if pct20 else None,
        "amount_sum": round(sum(amounts), 0) if amounts else None,
        "up_count": sum(1 for v in pct if v > 0),
        "down_count": sum(1 for v in pct if v < 0),
        "quoted_count": len(pct),
    }


# ================================================================
# 看板
# ================================================================

def _evidence_counts(rows: list[dict]) -> dict[str, int]:
    counts = {"solid": 0, "pending": 0, "concept": 0, "reference": 0}
    for r in rows:
        level = r.get("evidence")
        if level in counts:
            counts[level] += 1
    return counts


_BRIEF_ROLE_ORDER = {"leader": 0, "member": 1, "related": 2, "reference": 3}


def _company_brief(row: dict) -> dict[str, Any]:
    """节点卡片用的轻量公司摘要；未上市/海外也保留 has_quote，前端据此禁用详情。"""
    sangao = row.get("sangao") or {}
    return {
        "symbol": row.get("symbol"),
        "name": row.get("name"),
        "role": row.get("role"),
        "evidence": row.get("evidence"),
        "has_quote": bool(row.get("has_quote")),
        "market": row.get("market"),
        "model_group": row.get("model_group"),
        "model_name": row.get("model_name"),
        "region": row.get("region"),
        "sangao": sangao.get("tier"),
        "sangao_label": sangao.get("label"),
    }


def _top_groups(rows: list[dict], specs: list[dict]) -> list[dict[str, Any]]:
    """按主数据声明的 model_groups 分组，每组最多 5 个，避免模型节点把卡片撑爆。"""
    buckets: dict[str, list[dict]] = {}
    for row in rows:
        key = row.get("model_group")
        if key:
            buckets.setdefault(key, []).append(row)
    groups: list[dict[str, Any]] = []
    for spec in specs:
        key = spec.get("key")
        if not key:
            continue
        items = sorted(
            buckets.get(key, []),
            key=lambda r: (
                r.get("rank") if isinstance(r.get("rank"), int) else 99,
                _BRIEF_ROLE_ORDER.get(r.get("role"), 9),
                str(r.get("symbol") or ""),
            ),
        )
        groups.append(
            {
                "key": key,
                "label": spec.get("label") or key,
                "count": len(items),
                "items": [_company_brief(r) for r in items[:5]],
            }
        )
    return groups


def build_board(
    repo: Any,
    data_dir: Path | str | None = None,
    *,
    chain_id: str = CHAIN_ID,
    use_cache: bool = True,
) -> dict[str, Any]:
    chain = load_chain(data_dir, chain_id)
    path = str(chain_path(data_dir, chain_id))
    metrics_file = Path(data_dir) / "financials" / "metrics" / "part.parquet" if data_dir else None
    metrics_stamp = metrics_file.stat().st_mtime_ns if metrics_file is not None and metrics_file.exists() else 0
    cache_key = f"{path}:{chain.get('version')}:{metrics_stamp}"

    if use_cache:
        with _cache_lock:
            cached = _board_cache.get(cache_key)
            if cached and time.time() - cached[0] < _BOARD_TTL_SECONDS:
                return cached[1]

    nodes, by_node = _index_chain(chain)
    metrics = industry_sangao.load_latest_metrics(data_dir)
    companies_all = chain.get("companies", [])
    industry_sangao.attach(companies_all, metrics)
    bom_map: dict[str, dict[str, Any]] = {}
    for layer in chain.get("bom_layers", []):
        for nid in layer.get("node_ids", []):
            bom_map[nid] = {"no": layer.get("no"), "name": layer.get("name")}
    quoted_symbols = sorted({r["symbol"] for r in chain.get("companies", []) if r.get("has_quote")})
    quotes = {sym: _quote_stats(bars) for sym, bars in _fetch_bars(repo, quoted_symbols).items()}

    as_of = max((q["trade_date"] for q in quotes.values() if q.get("trade_date")), default=None)
    node_rows = []
    for node in sorted(nodes.values(), key=lambda n: (n.get("level", 9), n.get("order", 99))):
        rows = by_node.get(node["node_id"], [])
        counts = _evidence_counts(rows)
        leaders = [r["name"] for r in rows if r.get("role") == "leader"]
        node_rows.append(
            {
                "node_id": node["node_id"],
                "name": node.get("name"),
                "tier": node.get("tier"),
                "level": node.get("level"),
                "order": node.get("order"),
                "positioning": node.get("positioning"),
                "localization": node.get("localization"),
                "moat_score": node.get("moat_score"),
                "sangao_scope": node.get("sangao_scope") or "full",
                "sangao_note": node.get("sangao_note"),
                "moat": node.get("moat"),
                "substitution": node.get("substitution"),
                "verify": node.get("verify"),
                "bom_layer": bom_map.get(node["node_id"]),
                "company_count": len(rows),
                "evidence_counts": counts,
                "leaders": leaders,
                "top_companies": [
                    _company_brief(r)
                    for r in sorted(rows, key=lambda x: ({"leader": 0, "member": 1, "related": 2, "reference": 3}.get(x.get("role"), 9), x["symbol"]))[:5]
                ],
                "top_groups": _top_groups(rows, node.get("model_groups") or []),
                "stats": _aggregate_node(rows, quotes),
                "sangao": industry_sangao.summarize(rows),
            }
        )

    companies = chain.get("companies", [])
    solid = sum(1 for c in companies if c.get("evidence") == "solid")
    listed = sum(1 for c in companies if c.get("market") in {"A", "HK"})
    warnings = []
    if not as_of:
        warnings.append("本地 kline_daily 无可用行情，环节聚合为空")
    if solid == 0:
        warnings.append("主数据中没有 solid 证据，看板只反映题材")

    board = {
        "chain": {
            "chain_id": chain.get("chain_id"),
            "name": chain.get("name"),
            "version": chain.get("version"),
            "status": chain.get("status"),
            "updated_at": chain.get("updated_at"),
            "chain_tier": chain.get("chain_tier", "main"),
            "views": chain.get("views", ["tier"]),
            "draft_fields": chain.get("draft_fields", []),
            # 三层标题/说明由链数据自带，前端缺省时回退通用文案
            "tiers": chain.get("tiers", []),
            # 权重迁移带（仅部分链提供）
            "bands": chain.get("bands"),
        },
        "as_of": as_of,
        "summary": {
            "node_count": len(nodes),
            "record_count": len(companies),
            "company_count": len({(c["symbol"], c["name"]) for c in companies}),
            "listed_count": listed,
            "solid_count": solid,
            "solid_ratio": round(solid / listed, 4) if listed else 0.0,
            "evidence_counts": _evidence_counts(companies),
            "sangao": industry_sangao.summarize(companies),
        },
        "sangao_thresholds": industry_sangao.SANGAO_THRESHOLDS,
        "nodes": node_rows,
        "edges": chain.get("edges", []),
        "bom_layers": chain.get("bom_layers", []),
        "body_parts": chain.get("body_parts", []),
        "warning": warnings,
        "disclaimer": "环节划分为人工维护的研究框架，证据等级来自公开披露的主营构成；不构成投资建议。",
    }

    if use_cache:
        with _cache_lock:
            _board_cache[cache_key] = (time.time(), board)
    return board


# ================================================================
# 公司池
# ================================================================

_SORTABLE = {
    "pct_chg",
    "pct_5d",
    "pct_20d",
    "pct_60d",
    "amount",
    "moat_score",
    "symbol",
    "sangao",
    "gross_margin",
    "net_margin",
    "revenue_yoy",
}
_ROLE_ORDER = {"leader": 0, "member": 1, "related": 2, "reference": 3}
_EVIDENCE_ORDER = {"solid": 0, "pending": 1, "concept": 2, "reference": 3}


def _group_by_symbol(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把「标的 × 环节」折成「标的」一行，保留全部归属供前端展示。

    口径：
    - 角色取最强的一条（leader > member > related > reference）作为主归属，顶层 node_* 跟主归属走；
    - 证据取最弱的一条（solid > pending > concept > reference 中排最后者），聚合行不因某环节是真料就整体升级；
    - 证据档位不一致时打 ``evidence_mixed``，前端提示「多档」，避免把一行读成单一结论。
    """
    merged: dict[str, dict[str, Any]] = {}
    for r in rows:
        sym = r["symbol"]
        membership = {
            "node_id": r["node_id"],
            "node_name": r.get("node_name"),
            "tier": r.get("tier"),
            "role": r.get("role"),
            "evidence": r.get("evidence"),
            "evidence_ref": r.get("evidence_ref"),
        }
        cur = merged.get(sym)
        if cur is None:
            merged[sym] = {**r, "nodes": [membership], "node_count": 1}
            continue
        cur["nodes"].append(membership)
        cur["node_count"] = len(cur["nodes"])
        if _ROLE_ORDER.get(membership.get("role"), 9) < _ROLE_ORDER.get(cur.get("role"), 9):
            for key in ("node_id", "node_name", "tier", "role", "evidence_ref"):
                cur[key] = membership.get(key) if key != "node_id" else membership["node_id"]
    for row in merged.values():
        levels = {m.get("evidence") for m in row["nodes"]}
        worst = max(levels, key=lambda lv: _EVIDENCE_ORDER.get(lv, 9))
        row["evidence"] = worst
        row["evidence_mixed"] = len(levels) > 1
    # 保持首次出现顺序；后续排序会再覆盖
    return list(merged.values())


def _sort_value(row: dict[str, Any], key: str) -> Any:
    """三高相关排序键从 sangao 结构里取，其余直接取行字段。"""
    if key == "sangao":
        return (row.get("sangao") or {}).get("pass_count")
    if key in industry_sangao.SANGAO_THRESHOLDS:
        return ((row.get("sangao") or {}).get("metrics") or {}).get(key)
    return row.get(key)


def list_companies(
    repo: Any,
    data_dir: Path | str | None = None,
    *,
    node_id: str | None = None,
    tier: str | None = None,
    evidence: str | None = None,
    role: str | None = None,
    q: str = "",
    sort: str = "pct_chg",
    order: str = "desc",
    page: int = 1,
    size: int = 50,
    group: str = "node",
    chain_id: str = CHAIN_ID,
    include_reference: bool = True,
) -> dict[str, Any]:
    chain = load_chain(data_dir, chain_id)
    nodes, _ = _index_chain(chain)
    keyword = (q or "").strip().lower()

    rows = []
    for c in chain.get("companies", []):
        node = nodes.get(c["node_id"], {})
        # 海外/未上市的参考级只做位置参考，默认不进 A 股口径的公司池
        if not include_reference and c.get("evidence") == "reference":
            continue
        if node_id and c["node_id"] != node_id:
            continue
        if tier and node.get("tier") != tier:
            continue
        if evidence and c.get("evidence") != evidence:
            continue
        if role and c.get("role") != role:
            continue
        if keyword and keyword not in c["symbol"].lower() and keyword not in c["name"].lower():
            continue
        rows.append({**c, "node_name": node.get("name"), "tier": node.get("tier"), "moat_score": node.get("moat_score")})

    quoted = sorted({r["symbol"] for r in rows if r.get("has_quote")})
    quotes = {sym: _quote_stats(bars) for sym, bars in _fetch_bars(repo, quoted).items()}
    for r in rows:
        r.update(quotes.get(r["symbol"], _quote_stats([])))
    industry_sangao.attach(rows, industry_sangao.load_latest_metrics(data_dir))

    group_mode = "symbol" if group == "symbol" else "node"
    if group_mode == "symbol":
        rows = _group_by_symbol(rows)

    sort_key = sort if sort in _SORTABLE else "pct_chg"
    reverse = (order or "desc").lower() != "asc"
    # 无行情的记录始终排最后：先分段再反转，否则 reverse 会把 None 段翻到最前
    valued = [r for r in rows if _sort_value(r, sort_key) is not None]
    blank = [r for r in rows if _sort_value(r, sort_key) is None]
    if sort_key == "symbol":
        valued.sort(key=lambda r: r["symbol"], reverse=reverse)
    else:
        # 稳定排序：先按角色，再按主键，保证主键相同时 leader 在前
        valued.sort(key=lambda r: _ROLE_ORDER.get(r.get("role"), 9))
        valued.sort(key=lambda r: _sort_value(r, sort_key), reverse=reverse)
    rows = valued + blank

    total = len(rows)
    page = max(1, int(page or 1))
    size = min(200, max(1, int(size or 50)))
    start = (page - 1) * size
    return {
        "total": total,
        "page": page,
        "size": size,
        "sort": sort_key,
        "order": "desc" if reverse else "asc",
        "group": group_mode,
        "items": rows[start : start + size],
    }


def get_company(
    repo: Any,
    symbol: str,
    data_dir: Path | str | None = None,
    *,
    chain_id: str = CHAIN_ID,
) -> dict[str, Any] | None:
    chain = load_chain(data_dir, chain_id)
    nodes, _ = _index_chain(chain)
    rows = [c for c in chain.get("companies", []) if c["symbol"].upper() == symbol.upper()]
    if not rows:
        return None
    quotes = {symbol.upper(): _quote_stats(bars) for sym, bars in _fetch_bars(repo, [rows[0]["symbol"]]).items()}
    memberships = []
    for r in rows:
        node = nodes.get(r["node_id"], {})
        memberships.append(
            {
                "node_id": r["node_id"],
                "node_name": node.get("name"),
                "tier": node.get("tier"),
                "role": r.get("role"),
                "evidence": r.get("evidence"),
                "evidence_ref": r.get("evidence_ref"),
                "report_date": r.get("report_date"),
                "model_group": r.get("model_group"),
                "model_name": r.get("model_name"),
                "region": r.get("region"),
            }
        )
    return {
        "symbol": rows[0]["symbol"],
        "name": rows[0]["name"],
        "market": rows[0].get("market"),
        "has_quote": rows[0].get("has_quote"),
        "memberships": memberships,
        **quotes.get(rows[0]["symbol"].upper(), _quote_stats([])),
        "sangao": industry_sangao.grade(
            (industry_sangao.load_latest_metrics(data_dir) or {}).get(rows[0]["symbol"].upper())
        ),
        "disclaimer": "证据等级为人工复核结果，引用前请回看 evidence_ref 原始披露。",
    }


# ================================================================
# 口径审计
# ================================================================

_AUDIT_ITEM_LIMIT = 8


def _audit_item(row: dict, nodes: dict[str, dict]) -> dict[str, Any]:
    node = nodes.get(row["node_id"], {})
    return {
        "symbol": row["symbol"],
        "name": row["name"],
        "node_id": row["node_id"],
        "node_name": node.get("name"),
        "evidence": row.get("evidence"),
        "evidence_ref": row.get("evidence_ref"),
        "report_date": row.get("report_date"),
        "market": row.get("market"),
    }


def build_audit(data_dir: Path | str | None = None, *, chain_id: str = CHAIN_ID) -> dict[str, Any]:
    """口径审计：把「这条数据还不足以支撑结论」的条目分桶列出来，供页面直接下钻。

    只做事实分类，不做质量打分。四个桶：
    - pending_no_business：待验且证据里看不到主营占比
    - no_quote：没有行情（海外/未上市/退市），只能作为位置参考
    - concept_only：概念级，主营里还没有对应业务
    - stale_report：披露日期超过 180 天
    """
    chain = load_chain(data_dir, chain_id)
    nodes, _ = _index_chain(chain)
    today = date.today()
    spec = [
        ("pending_no_business", "待验占比", "有这块业务但主营构成里没单列占比，需要等公告或调研补齐"),
        ("no_quote", "无行情", "海外/未上市，只做产业链位置参考，不参与涨幅统计"),
        ("concept_only", "概念级", "主题相关但主营里看不见，任何结论都要打折扣"),
        ("stale_report", "披露过期", "证据引用日期超过 180 天，需要回看最新报告"),
    ]
    picked: dict[str, list[dict]] = {k: [] for k, _, _ in spec}

    for row in chain.get("companies", []):
        ref = str(row.get("evidence_ref") or "")
        if row.get("evidence") == "pending" and "%" not in ref:
            picked["pending_no_business"].append(_audit_item(row, nodes))
        if not row.get("has_quote"):
            picked["no_quote"].append(_audit_item(row, nodes))
        if row.get("evidence") == "concept":
            picked["concept_only"].append(_audit_item(row, nodes))
        rd = row.get("report_date")
        if rd:
            try:
                if (today - date.fromisoformat(rd)).days > 180:
                    picked["stale_report"].append(_audit_item(row, nodes))
            except ValueError:
                pass

    buckets = []
    for key, label, hint in spec:
        items = picked[key]
        buckets.append(
            {
                "key": key,
                "label": label,
                "hint": hint,
                "count": len(items),
                "items": items[:_AUDIT_ITEM_LIMIT],
            }
        )
    return {
        "chain_id": chain.get("chain_id"),
        "as_of": today.isoformat(),
        "record_count": len(chain.get("companies", [])),
        "buckets": buckets,
    }
