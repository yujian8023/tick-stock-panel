"""AI 助手实体注册表与关系缓存。

目的：
- 把股票/指数/可转债/行业统一成稳定实体 ID 和别名，解决「茅台」「沪深300」
  「圣晖转债」这类名称在跨菜单查询里的解析问题。
- 把「个股所属行业」「个股所属概念」「转债对应正股」这类静态关系落成
  SQLite 关系表；动态行情/拥挤度/指数关联结果放进带 as_of 的关系缓存，
  减少重复计算。

设计边界：
- 行情、行业分类、可转债数据仍以现有 parquet / cb.db 为唯一事实源；注册表是
  派生索引，可随时整表重建，不反向写回业务数据。
- 注册表是平台共享的只读知识，不含用户持仓/信号；这些仍走 tenant 私有目录。
- 行业关系优先东财（ext_hy_em），缺失时回退同花顺（ext_hy_ths），关系里保留
  taxonomy 标记，避免与市场指标页的同花顺口径混用。
- 概念关系优先新鲜的东财概念快照（ext_gn_em），缺失时回退同花顺
  ext_gn_ths。概念只作为关系维度，不替代市场指标页的行业口径。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import polars as pl

INDEX_ALIASES: dict[str, str] = {
    "上证": "000001.SH",
    "上证指数": "000001.SH",
    "上证综指": "000001.SH",
    "沪深300": "000300.SH",
    "中证1000": "000852.SH",
    "创业板": "399006.SZ",
    "创业板指": "399006.SZ",
    "科创50": "000688.SH",
    "科创板指": "000688.SH",
    "科创综指": "000680.SH",
    "上证50": "000016.SH",
    "中证500": "000905.SH",
    "中证800": "000906.SH",
    "深证成指": "399001.SZ",
    "深证综指": "399106.SZ",
}
INDEX_NAMES: dict[str, str] = {
    "000001.SH": "上证综指",
    "000300.SH": "沪深300",
    "000852.SH": "中证1000",
    "399006.SZ": "创业板指",
    "000688.SH": "科创50",
    "000680.SH": "科创综指",
    "000016.SH": "上证50",
    "000905.SH": "中证500",
    "000906.SH": "中证800",
    "399001.SZ": "深证成指",
    "399106.SZ": "深证综指",
}
INDEX_CORR_SHORT: dict[str, str] = {
    "000001.SH": "上证",
    "000300.SH": "沪深300",
    "000852.SH": "中证1000",
    "399006.SZ": "创业板",
    "000680.SH": "科创综指",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    code TEXT,
    symbol TEXT,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]',
    source TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entities_type_code ON entities(type, code);
CREATE INDEX IF NOT EXISTS idx_entities_type_symbol ON entities(type, symbol);
CREATE INDEX IF NOT EXISTS idx_entities_type_name ON entities(type, name);

CREATE TABLE IF NOT EXISTS entity_aliases (
    entity_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    norm TEXT NOT NULL,
    alias_type TEXT NOT NULL,
    PRIMARY KEY(entity_id, norm)
);
CREATE INDEX IF NOT EXISTS idx_entity_aliases_norm ON entity_aliases(norm);

CREATE TABLE IF NOT EXISTS relations (
    from_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    to_id TEXT NOT NULL,
    source TEXT,
    confidence REAL NOT NULL DEFAULT 1.0,
    payload TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY(from_id, relation, to_id)
);
CREATE INDEX IF NOT EXISTS idx_relations_from ON relations(from_id, relation);
CREATE INDEX IF NOT EXISTS idx_relations_to ON relations(to_id, relation);

CREATE TABLE IF NOT EXISTS relation_cache (
    cache_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    as_of TEXT,
    expires_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS registry_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# 重建指纹带上版本号，规则或表结构变化时强制重建，避免旧别名表残留。
REGISTRY_VERSION = "p2c-v1"


def normalize_alias(value: Any) -> str:
    """统一别名：全角转半角、去空白、小写；中文名不做分词。"""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().lower()
    return re.sub(r"\s+", "", text)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _loads(value: Any, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception:
        return default


def _symbol_from_code(value: str) -> str:
    code = re.sub(r"\D", "", str(value or ""))[:6]
    if len(code) != 6:
        return ""
    if code.startswith(("60", "68", "90")):
        return f"{code}.SH"
    if code.startswith(("00", "30", "20")):
        return f"{code}.SZ"
    return f"{code}.BJ"


def _index_from_code(value: str) -> str:
    code = re.sub(r"\D", "", str(value or ""))[:6]
    if len(code) != 6:
        return ""
    return f"{code}.SZ" if code.startswith("399") else f"{code}.SH"


def _read_parquet(path: Path, columns: Iterable[str] | None = None) -> pl.DataFrame:
    if not path.exists():
        return pl.DataFrame()
    try:
        schema = pl.read_parquet_schema(path)
        cols = [c for c in (columns or schema.keys()) if c in schema]
        if columns is not None and not cols:
            return pl.DataFrame()
        return pl.read_parquet(path, columns=cols)
    except Exception:
        return pl.DataFrame()


def _latest_dir_date(path: Path) -> str | None:
    """从 date=YYYY-MM-DD 分区目录名取最新日期，不读 parquet。"""
    if not path.exists():
        return None
    dates = []
    for child in path.glob("date=*"):
        text = child.name.split("=", 1)[-1]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            dates.append(text)
    return max(dates) if dates else None


class EntityRegistry:
    """SQLite 实体注册表；同一 data_dir 下可安全重复实例化。"""

    def __init__(self, data_dir: str | Path, *, db_path: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.db_path = db_path or (self.data_dir / "ai_assistant" / "entity_registry.db")
        self._lock = threading.RLock()
        self._schema_ready = False
        self._ready = False
        self._last_rebuild = False

    # ── 连接与 schema ────────────────────────────────────────────
    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            if self._schema_ready:
                return
            with self._connect() as conn:
                conn.executescript(_SCHEMA)
            self._schema_ready = True

    # ── 指纹与重建 ─────────────────────────────────────────────────
    def _fingerprint(self) -> str:
        parts: list[str] = [REGISTRY_VERSION]
        files = [
            self.data_dir / "instruments" / "instruments.parquet",
            self.data_dir / "instruments_index" / "instruments_index.parquet",
            self.data_dir / "ext_data" / "ext_hy_em" / "part.parquet",
            self.data_dir / "ext_data" / "ext_hy_ths" / "part.parquet",
            self.data_dir / "ext_data" / "ext_gn_em" / "part.parquet",
            self.data_dir / "ext_data" / "ext_gn_ths" / "part.parquet",
            self.data_dir / "convertible_bond" / "cb.db",
        ]
        for path in files:
            if path.exists():
                stat = path.stat()
                parts.append(f"{path.name}:{stat.st_mtime_ns}:{stat.st_size}")
                wal = path.with_name(path.name + "-wal")
                if wal.exists():
                    parts.append(f"wal:{wal.stat().st_mtime_ns}:{wal.stat().st_size}")
        for rel in ("kline_daily_enriched", "kline_index_daily"):
            parts.append(f"{rel}:{_latest_dir_date(self.data_dir / rel) or ''}")
        return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]

    def _meta(self, conn: sqlite3.Connection) -> dict[str, str]:
        return {row["key"]: row["value"] for row in conn.execute("SELECT key,value FROM registry_meta")}

    def _read_cb_rows(self) -> list[sqlite3.Row]:
        path = self.data_dir / "convertible_bond" / "cb.db"
        if not path.exists():
            return []
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM cb_instruments").fetchall()
            conn.close()
            return rows
        except Exception:
            return []

    def _build_rows(self) -> tuple[list[tuple], list[tuple], list[tuple]]:
        now = _now_iso()
        as_of = (
            _latest_dir_date(self.data_dir / "kline_daily_enriched")
            or _latest_dir_date(self.data_dir / "kline_index_daily")
            or ""
        )

        entities: dict[str, dict[str, Any]] = {}
        aliases: dict[tuple[str, str], dict[str, Any]] = {}
        relations: dict[tuple[str, str, str], dict[str, Any]] = {}

        def add_entity(
            eid: str,
            etype: str,
            *,
            name: str,
            code: str = "",
            symbol: str = "",
            source: str = "",
            payload: dict[str, Any] | None = None,
        ) -> None:
            old = entities.get(eid)
            if old is None:
                entities[eid] = {
                    "id": eid,
                    "type": etype,
                    "code": code,
                    "symbol": symbol,
                    "name": name or code or eid,
                    "source": source,
                    "payload": dict(payload or {}),
                }
            else:
                if name and (old["name"] == old["code"] or old["name"] == eid):
                    old["name"] = name
                old["source"] = ",".join(x for x in (old["source"], source) if x and x not in old["source"].split(","))
                old["payload"].update(payload or {})

        def add_alias(eid: str, alias: str, alias_type: str) -> None:
            text = str(alias or "").strip()
            norm = normalize_alias(text)
            if not norm or len(norm) > 64:
                return
            key = (eid, norm)
            priority = {"name": 1, "code": 2, "symbol": 3, "alias": 4}
            old = aliases.get(key)
            if old is None or priority.get(alias_type, 0) > priority.get(old["alias_type"], 0):
                aliases[key] = {"alias": text, "norm": norm, "alias_type": alias_type}

        def add_relation(
            from_id: str,
            relation: str,
            to_id: str,
            *,
            source: str,
            payload: dict[str, Any] | None = None,
            confidence: float = 1.0,
        ) -> None:
            key = (from_id, relation, to_id)
            if key in relations:
                relations[key]["payload"].update(payload or {})
                return
            relations[key] = {
                "source": source,
                "confidence": confidence,
                "payload": dict(payload or {}),
            }

        # 1) 股票：instruments + 最新日线并集，名称优先 instruments
        stock_symbols: set[str] = set()
        stock_names: dict[str, str] = {}
        stock_codes: dict[str, str] = {}
        inst = _read_parquet(
            self.data_dir / "instruments" / "instruments.parquet",
            ["symbol", "name", "code", "exchange"],
        )
        if not inst.is_empty() and "symbol" in inst.columns:
            for row in inst.to_dicts():
                symbol = str(row.get("symbol") or "").strip()
                if not symbol:
                    continue
                stock_symbols.add(symbol)
                stock_names[symbol] = str(row.get("name") or "") or symbol
                stock_codes[symbol] = str(row.get("code") or "") or symbol.split(".")[0]
        for path in (self.data_dir / "kline_daily_enriched").glob("date=*/part.parquet"):
            try:
                df = pl.read_parquet(path, columns=["symbol"])
                stock_symbols.update(str(s) for s in df["symbol"].to_list() if s)
            except Exception:
                continue

        em = _read_parquet(
            self.data_dir / "ext_data" / "ext_hy_em" / "part.parquet",
            ["symbol", "code", "股票简称", "所属行业"],
        )
        ths = _read_parquet(
            self.data_dir / "ext_data" / "ext_hy_ths" / "part.parquet",
            ["symbol", "code", "股票简称", "所属同花顺行业"],
        )
        # 概念优先用新鲜的东财快照；老同花顺源已停更，只在东财缺失时回退。
        gn_em_path = self.data_dir / "ext_data" / "ext_gn_em" / "part.parquet"
        gn_ths_path = self.data_dir / "ext_data" / "ext_gn_ths" / "part.parquet"
        gn_path = gn_em_path if gn_em_path.exists() else gn_ths_path
        gn_source = "ext_gn_em" if gn_path == gn_em_path else "ext_gn_ths"
        gn = _read_parquet(gn_path, ["symbol", "code", "股票简称", "所属概念"])
        concept_map: dict[str, set[str]] = {}
        concept_counts: dict[str, int] = {}
        if not gn.is_empty() and "symbol" in gn.columns:
            for row in gn.to_dicts():
                symbol = str(row.get("symbol") or "").strip()
                if not symbol:
                    continue
                names = {
                    str(name).strip()
                    for name in str(row.get("所属概念") or "").split(";")
                    if str(name).strip() and str(name).strip() != "-"
                }
                if not names:
                    continue
                concept_map[symbol] = names
                stock_symbols.add(symbol)
                stock_names.setdefault(symbol, str(row.get("股票简称") or "") or symbol)
                stock_codes.setdefault(symbol, str(row.get("code") or "") or symbol.split(".")[0])
                for name in names:
                    concept_counts[name] = concept_counts.get(name, 0) + 1
        em_map: dict[str, str] = {}
        ths_map: dict[str, str] = {}
        if not em.is_empty() and "symbol" in em.columns:
            for row in em.to_dicts():
                symbol = str(row.get("symbol") or "").strip()
                industry = str(row.get("所属行业") or "").strip()
                if symbol and industry and industry != "-":
                    em_map[symbol] = industry
                    stock_symbols.add(symbol)
                    stock_names.setdefault(symbol, str(row.get("股票简称") or "") or symbol)
                    stock_codes.setdefault(symbol, str(row.get("code") or "") or symbol.split(".")[0])
        if not ths.is_empty() and "symbol" in ths.columns:
            for row in ths.to_dicts():
                symbol = str(row.get("symbol") or "").strip()
                industry = str(row.get("所属同花顺行业") or "").strip()
                if symbol and industry and industry != "-":
                    ths_map[symbol] = industry
                    stock_symbols.add(symbol)
                    stock_names.setdefault(symbol, str(row.get("股票简称") or "") or symbol)
                    stock_codes.setdefault(symbol, str(row.get("code") or "") or symbol.split(".")[0])

        for symbol in sorted(stock_symbols):
            name = stock_names.get(symbol) or symbol
            code = stock_codes.get(symbol) or symbol.split(".")[0]
            industries = {}
            if symbol in em_map:
                industries["em"] = em_map[symbol]
            if symbol in ths_map:
                industries["ths"] = ths_map[symbol]
            add_entity(
                f"stock:{symbol}",
                "stock",
                name=name,
                code=code,
                symbol=symbol,
                source="instruments + kline_daily_enriched",
                payload={"industries": industries} if industries else {},
            )
            add_alias(f"stock:{symbol}", symbol, "symbol")
            add_alias(f"stock:{symbol}", code, "code")
            add_alias(f"stock:{symbol}", name, "name")

        # 2) 概念实体 + 股票概念关系（优先东财新鲜快照）
        if concept_counts:
            concept_names = set(concept_counts)
            for concept in sorted(concept_counts):
                member_count = concept_counts[concept]
                add_entity(
                    f"concept:{concept}",
                    "concept",
                    name=concept,
                    code=concept,
                    source=gn_source,
                    payload={
                        "member_count": member_count,
                        "is_broad": member_count >= 1000,
                    },
                )
                add_alias(f"concept:{concept}", concept, "name")
                # 「机器人」同时可被叫「机器人概念/机器人板块」；若同名概念已存在则不造
                # 别名，避免把两个真实概念混成一个。
                for suffix in ("概念", "板块"):
                    alias = f"{concept}{suffix}"
                    if alias not in concept_names:
                        add_alias(f"concept:{concept}", alias, "alias")
            for symbol, concepts in concept_map.items():
                for concept in concepts:
                    add_relation(
                        f"stock:{symbol}",
                        "belongs_to_concept",
                        f"concept:{concept}",
                        source=gn_source,
                        payload={"member_count": concept_counts.get(concept, 0)},
                    )

        # 3) 行业实体 + 股票行业关系（东财优先，同花顺作为 alt）
        em_industry_counts: dict[str, int] = {}
        ths_industry_counts: dict[str, int] = {}
        for industry in em_map.values():
            em_industry_counts[industry] = em_industry_counts.get(industry, 0) + 1
        for industry in ths_map.values():
            ths_industry_counts[industry] = ths_industry_counts.get(industry, 0) + 1
        for industry in sorted(set(em_industry_counts) | set(ths_industry_counts)):
            add_entity(
                f"industry:{industry}",
                "industry",
                name=industry,
                code=industry,
                source=",".join(
                    x for x in (
                        "ext_hy_em" if industry in em_industry_counts else "",
                        "ext_hy_ths" if industry in ths_industry_counts else "",
                    ) if x
                ),
                payload={
                    "member_count_em": em_industry_counts.get(industry, 0),
                    "member_count_ths": ths_industry_counts.get(industry, 0),
                },
            )
            add_alias(f"industry:{industry}", industry, "name")

        for symbol, industry in em_map.items():
            add_relation(
                f"stock:{symbol}",
                "belongs_to_industry",
                f"industry:{industry}",
                source="ext_hy_em",
                payload={"taxonomy": "em"},
            )
            if symbol in ths_map and ths_map[symbol] != industry:
                add_relation(
                    f"stock:{symbol}",
                    "belongs_to_industry_alt",
                    f"industry:{ths_map[symbol]}",
                    source="ext_hy_ths",
                    payload={"taxonomy": "ths"},
                    confidence=0.8,
                )
        for symbol, industry in ths_map.items():
            if symbol not in em_map:
                add_relation(
                    f"stock:{symbol}",
                    "belongs_to_industry",
                    f"industry:{industry}",
                    source="ext_hy_ths",
                    payload={"taxonomy": "ths"},
                    confidence=0.8,
                )

        # 4) 指数：instrument 名称 + 内置别名 + 本地日线代码并集
        idx_names: dict[str, str] = {}
        idx_codes: dict[str, str] = {}
        idx = _read_parquet(
            self.data_dir / "instruments_index" / "instruments_index.parquet",
            ["symbol", "name", "code"],
        )
        if not idx.is_empty() and "symbol" in idx.columns:
            for row in idx.to_dicts():
                symbol = str(row.get("symbol") or "").strip()
                if symbol:
                    idx_names[symbol] = str(row.get("name") or "") or symbol
                    idx_codes[symbol] = str(row.get("code") or "") or symbol.split(".")[0]
        for path in (self.data_dir / "kline_index_daily").glob("date=*/part.parquet"):
            try:
                df = pl.read_parquet(path, columns=["symbol"])
                for symbol in df["symbol"].to_list():
                    if symbol:
                        idx_names.setdefault(str(symbol), "")
            except Exception:
                continue
        for symbol, alias_name in INDEX_ALIASES.items():
            idx_names.setdefault(alias_name, "")
            idx_codes.setdefault(alias_name, symbol)
        for symbol, name in INDEX_NAMES.items():
            idx_names.setdefault(symbol, name)
            idx_codes.setdefault(symbol, symbol.split(".")[0])
        for symbol in sorted(idx_names):
            name = idx_names.get(symbol) or INDEX_NAMES.get(symbol) or symbol
            add_entity(
                f"index:{symbol}",
                "index",
                name=name,
                code=idx_codes.get(symbol) or symbol.split(".")[0],
                symbol=symbol,
                source="instruments_index + builtin_aliases",
            )
            add_alias(f"index:{symbol}", symbol, "symbol")
            add_alias(f"index:{symbol}", idx_codes.get(symbol) or symbol.split(".")[0], "code")
            add_alias(f"index:{symbol}", name, "name")
            if symbol in INDEX_NAMES:
                add_alias(f"index:{symbol}", INDEX_NAMES[symbol], "name")
            for alias, target in INDEX_ALIASES.items():
                if target == symbol:
                    add_alias(f"index:{symbol}", alias, "alias")

        # 5) 可转债：cb.db 实体与正股关系；正股不在股票维表时补最小实体
        for row in self._read_cb_rows():
            data = dict(row)
            code = str(data.get("code") or "").strip()
            if not code:
                continue
            name = str(data.get("name") or "") or code
            stock_code = re.sub(r"\D", "", str(data.get("stock_code") or ""))[:6]
            stock_symbol = _symbol_from_code(stock_code) if stock_code else ""
            add_entity(
                f"cb:{code}",
                "cb",
                name=name,
                code=code,
                symbol=code,
                source="convertible_bond/cb.db",
                payload={
                    "stock_code": stock_code,
                    "rating": data.get("rating"),
                    "curr_iss_amt": data.get("curr_iss_amt"),
                    "list_date": data.get("list_date"),
                },
            )
            add_alias(f"cb:{code}", code, "code")
            add_alias(f"cb:{code}", name, "name")
            if stock_symbol:
                if f"stock:{stock_symbol}" not in entities:
                    stock_name = str(data.get("stock_name") or "") or stock_symbol
                    add_entity(
                        f"stock:{stock_symbol}",
                        "stock",
                        name=stock_name,
                        code=stock_code,
                        symbol=stock_symbol,
                        source="convertible_bond/cb.db",
                    )
                    add_alias(f"stock:{stock_symbol}", stock_symbol, "symbol")
                    add_alias(f"stock:{stock_symbol}", stock_code, "code")
                    add_alias(f"stock:{stock_symbol}", stock_name, "name")
                add_relation(
                    f"cb:{code}",
                    "has_underlying_stock",
                    f"stock:{stock_symbol}",
                    source="convertible_bond/cb.db",
                )

        entity_rows = []
        for eid, data in entities.items():
            alias_list = sorted(
                {a["alias"] for (e, _), a in aliases.items() if e == eid},
                key=lambda x: (len(x), x),
            )
            entity_rows.append((
                eid,
                data["type"],
                data["code"],
                data["symbol"],
                data["name"],
                _json(alias_list),
                data["source"],
                _json(data["payload"]),
                now,
            ))
        alias_rows = [
            (eid, data["alias"], data["norm"], data["alias_type"])
            for (eid, _), data in aliases.items()
        ]
        relation_rows = [
            (
                from_id,
                relation,
                to_id,
                data["source"],
                data["confidence"],
                _json(data["payload"]),
                now,
            )
            for (from_id, relation, to_id), data in relations.items()
        ]
        return entity_rows, alias_rows, relation_rows

    def ensure(self, *, force: bool = False) -> dict[str, Any]:
        """确保注册表与本地数据指纹一致；必要时整表重建。"""
        self._ensure_schema()
        with self._lock:
            fingerprint = self._fingerprint()
            with self._connect() as conn:
                meta = self._meta(conn)
                entity_count = conn.execute("SELECT COUNT(*) AS n FROM entities").fetchone()["n"]
                if (
                    not force
                    and self._ready
                    and meta.get("fingerprint") == fingerprint
                    and entity_count > 0
                ):
                    self._last_rebuild = False
                    return self._stats(conn, rebuild=False)
                if meta.get("fingerprint") == fingerprint and entity_count > 0:
                    self._ready = True
                    self._last_rebuild = False
                    return self._stats(conn, rebuild=False)

                rows = self._build_rows()
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute("DELETE FROM entity_aliases")
                    conn.execute("DELETE FROM relations")
                    conn.execute("DELETE FROM entities")
                    conn.executemany(
                        "INSERT INTO entities(id,type,code,symbol,name,aliases,source,payload,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        rows[0],
                    )
                    conn.executemany(
                        "INSERT OR REPLACE INTO entity_aliases(entity_id,alias,norm,alias_type) VALUES(?,?,?,?)",
                        rows[1],
                    )
                    conn.executemany(
                        "INSERT OR REPLACE INTO relations(from_id,relation,to_id,source,confidence,payload,updated_at) "
                        "VALUES(?,?,?,?,?,?,?)",
                        rows[2],
                    )
                    meta_updates = {
                        "fingerprint": fingerprint,
                        "built_at": _now_iso(),
                        "as_of": (
                            _latest_dir_date(self.data_dir / "kline_daily_enriched")
                            or _latest_dir_date(self.data_dir / "kline_index_daily")
                            or ""
                        ),
                        "entity_count": str(len(rows[0])),
                        "relation_count": str(len(rows[2])),
                    }
                    conn.executemany(
                        "INSERT OR REPLACE INTO registry_meta(key,value) VALUES(?,?)",
                        list(meta_updates.items()),
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                self._ready = True
                self._last_rebuild = True
                return self._stats(conn, rebuild=True)

    # ── 查询 ──────────────────────────────────────────────────────
    def _stats(self, conn: sqlite3.Connection, *, rebuild: bool) -> dict[str, Any]:
        meta = self._meta(conn)
        counts = {
            row["type"]: row["n"]
            for row in conn.execute("SELECT type,COUNT(*) AS n FROM entities GROUP BY type")
        }
        rel_counts = {
            row["relation"]: row["n"]
            for row in conn.execute("SELECT relation,COUNT(*) AS n FROM relations GROUP BY relation")
        }
        return {
            "db_path": str(self.db_path),
            "fingerprint": meta.get("fingerprint"),
            "built_at": meta.get("built_at"),
            "as_of": meta.get("as_of"),
            "entity_counts": counts,
            "relation_counts": rel_counts,
            "cache_entries": conn.execute("SELECT COUNT(*) AS n FROM relation_cache").fetchone()["n"],
            "rebuild": rebuild,
        }

    def stats(self) -> dict[str, Any]:
        self.ensure()
        with self._connect() as conn:
            return self._stats(conn, rebuild=False)

    def _row_entity(self, row: sqlite3.Row, *, matched_by: str, matched_alias: str | None = None) -> dict[str, Any]:
        aliases = _loads(row["aliases"], [])
        payload = _loads(row["payload"], {})
        return {
            "found": True,
            "id": row["id"],
            "type": row["type"],
            "code": row["code"],
            "symbol": row["symbol"],
            "name": row["name"],
            "aliases": aliases,
            "source": row["source"],
            "payload": payload,
            "as_of": None,
            "registry": {
                "matched_by": matched_by,
                "matched_alias": matched_alias,
                "alias_count": len(aliases),
            },
        }

    def resolve(self, entity_type: str, value: Any) -> dict[str, Any]:
        """按实体 ID / 代码 / 名称 / 别名解析；失败时返回 found=False 或 ambiguous。"""
        self.ensure()
        etype = str(entity_type or "").strip().lower()
        raw = str(value or "").strip()
        if not raw:
            return {"found": False, "reason": "实体值为空。", "candidates": []}
        prefix = f"{etype}:"
        eid = raw if raw.startswith(prefix) else ""
        with self._connect() as conn:
            if eid:
                row = conn.execute("SELECT * FROM entities WHERE id=?", (eid,)).fetchone()
                if row:
                    result = self._row_entity(row, matched_by="id")
                    result["as_of"] = self._meta(conn).get("as_of")
                    return result

            norm = normalize_alias(raw)
            if etype == "stock":
                symbol = _symbol_from_code(raw) if re.fullmatch(r"\d{6}", norm) else ""
                if symbol:
                    row = conn.execute(
                        "SELECT * FROM entities WHERE type='stock' AND symbol=?", (symbol,)
                    ).fetchone()
                    if row:
                        result = self._row_entity(row, matched_by="code")
                        result["as_of"] = self._meta(conn).get("as_of")
                        return result
            if etype == "index" and re.fullmatch(r"\d{6}", norm):
                symbol = _index_from_code(norm)
                row = conn.execute(
                    "SELECT * FROM entities WHERE type='index' AND symbol=?", (symbol,)
                ).fetchone()
                if row:
                    result = self._row_entity(row, matched_by="code")
                    result["as_of"] = self._meta(conn).get("as_of")
                    return result
            if etype == "cb" and re.fullmatch(r"\d{6}", norm):
                row = conn.execute(
                    "SELECT * FROM entities WHERE type='cb' AND code=?", (norm,)
                ).fetchone()
                if row:
                    result = self._row_entity(row, matched_by="code")
                    result["as_of"] = self._meta(conn).get("as_of")
                    return result

            exact = conn.execute(
                "SELECT e.*, a.alias_type, a.alias AS matched_alias "
                "FROM entities e JOIN entity_aliases a ON a.entity_id=e.id "
                "WHERE e.type=? AND a.norm=?",
                (etype, norm),
            ).fetchall()
            if len(exact) == 1:
                result = self._row_entity(
                    exact[0],
                    matched_by=exact[0]["alias_type"],
                    matched_alias=exact[0]["matched_alias"],
                )
                result["as_of"] = self._meta(conn).get("as_of")
                return result
            if len(exact) > 1:
                # 同一指数可能在沪深两所各有代码（如沪深300 的 000300.SH/399300.SZ），
                # 内置常用别名优先；其余同名实体仍按歧义返回。
                preferred = [row for row in exact if row["alias_type"] == "alias"]
                if len(preferred) == 1:
                    result = self._row_entity(
                        preferred[0],
                        matched_by="alias",
                        matched_alias=preferred[0]["matched_alias"],
                    )
                    result["as_of"] = self._meta(conn).get("as_of")
                    return result
                return self._ambiguous(conn, exact, raw)

        if len(norm) < 2:
            return {"found": False, "reason": f"未找到 {etype} {raw!r}。", "candidates": []}
        escaped = norm.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._connect() as conn:
            fuzzy = conn.execute(
                "SELECT e.*, a.alias_type, a.alias AS matched_alias, a.norm AS matched_norm "
                "FROM entities e JOIN entity_aliases a ON a.entity_id=e.id "
                "WHERE e.type=? AND a.norm LIKE ? ESCAPE '\\' LIMIT 200",
                (etype, f"%{escaped}%"),
            ).fetchall()
            if not fuzzy:
                return {"found": False, "reason": f"未找到 {etype} {raw!r}。", "candidates": []}
            ids: dict[str, list[sqlite3.Row]] = {}
            for row in fuzzy:
                ids.setdefault(row["id"], []).append(row)
            if len(ids) == 1:
                row = fuzzy[0]
                result = self._row_entity(
                    row,
                    matched_by="fuzzy_alias",
                    matched_alias=row["matched_alias"],
                )
                result["as_of"] = self._meta(conn).get("as_of")
                return result
            return self._ambiguous(conn, fuzzy, raw)

    def _ambiguous(self, conn: sqlite3.Connection, rows: list[sqlite3.Row], raw: str) -> dict[str, Any]:
        seen: dict[str, sqlite3.Row] = {}
        for row in rows:
            seen.setdefault(row["id"], row)
        candidates = [
            {
                "id": row["id"],
                "name": row["name"],
                "type": row["type"],
                "code": row["code"],
                "matched_alias": row["matched_alias"],
            }
            for row in sorted(seen.values(), key=lambda r: (len(r["name"]), r["name"]))[:8]
        ]
        return {
            "found": False,
            "ambiguous": True,
            "reason": f"{raw!r} 命中多个实体，需要更精确的名称或代码。",
            "candidates": candidates,
            "as_of": self._meta(conn).get("as_of"),
        }

    def get(self, entity_id: str) -> dict[str, Any] | None:
        self.ensure()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM entities WHERE id=?", (str(entity_id),)).fetchone()
            if not row:
                return None
            result = self._row_entity(row, matched_by="id")
            result["as_of"] = self._meta(conn).get("as_of")
            return result

    def relations(
        self,
        entity_id: str,
        *,
        kinds: Iterable[str] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self.ensure()
        with self._connect() as conn:
            params: list[Any] = [entity_id]
            sql = (
                "SELECT r.*, e.type AS to_type, e.code AS to_code, e.symbol AS to_symbol, e.name AS to_name "
                "FROM relations r JOIN entities e ON e.id=r.to_id WHERE r.from_id=?"
            )
            if kinds:
                keys = list(kinds)
                sql += f" AND r.relation IN ({','.join('?' for _ in keys)})"
                params.extend(keys)
            sql += " ORDER BY r.relation, e.name LIMIT ?"
            params.append(max(1, min(200, int(limit))))
            rows = conn.execute(sql, params).fetchall()
            return [
                {
                    "from_id": row["from_id"],
                    "relation": row["relation"],
                    "target": {
                        "type": row["to_type"],
                        "id": row["to_id"],
                        "code": row["to_code"],
                        "symbol": row["to_symbol"],
                        "name": row["to_name"],
                    },
                    "source": row["source"],
                    "confidence": row["confidence"],
                    "payload": _loads(row["payload"], {}),
                }
                for row in rows
            ]

    # ── 关系缓存 ──────────────────────────────────────────────────
    def cache_get(self, namespace: str, key: str, *, as_of: str | None = None) -> dict[str, Any] | None:
        self._ensure_schema()
        cache_key = f"{namespace}:{key}"
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload,as_of,expires_at FROM relation_cache WHERE cache_key=?",
                (cache_key,),
            ).fetchone()
            if not row:
                return None
            try:
                expires = datetime.fromisoformat(row["expires_at"])
            except Exception:
                expires = _now_utc() - timedelta(seconds=1)
            if expires <= _now_utc():
                conn.execute("DELETE FROM relation_cache WHERE cache_key=?", (cache_key,))
                conn.commit()
                return None
            if as_of is not None and row["as_of"] and row["as_of"] != str(as_of):
                return None
            value = _loads(row["payload"], None)
            if not isinstance(value, dict):
                return None
            return {**value, "_cache_hit": True}

    def cache_put(
        self,
        namespace: str,
        key: str,
        value: dict[str, Any],
        *,
        as_of: str | None = None,
        ttl_seconds: int = 1800,
    ) -> None:
        self._ensure_schema()
        cache_key = f"{namespace}:{key}"
        now = _now_utc()
        expires = now + timedelta(seconds=max(1, int(ttl_seconds)))
        with self._connect() as conn:
            conn.execute("DELETE FROM relation_cache WHERE expires_at < ?", (now.isoformat(timespec="seconds"),))
            conn.execute(
                "INSERT OR REPLACE INTO relation_cache(cache_key,payload,as_of,expires_at,updated_at) "
                "VALUES(?,?,?,?,?)",
                (
                    cache_key,
                    _json(value),
                    str(as_of) if as_of else None,
                    expires.isoformat(timespec="seconds"),
                    now.isoformat(timespec="seconds"),
                ),
            )
            conn.commit()


_REGISTRIES: dict[str, EntityRegistry] = {}
_REGISTRY_LOCK = threading.Lock()


def registry_for(data_dir: str | Path | None) -> EntityRegistry | None:
    """按 data_dir 复用注册表实例；data_dir 为空返回 None。"""
    if not data_dir:
        return None
    path = str(Path(data_dir).resolve())
    with _REGISTRY_LOCK:
        reg = _REGISTRIES.get(path)
        if reg is None:
            reg = EntityRegistry(path)
            _REGISTRIES[path] = reg
        return reg
