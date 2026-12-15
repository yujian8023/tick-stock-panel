"""P2-B 实体注册表与关系缓存契约测试。

使用临时 parquet / SQLite，不依赖真实行情：
- 股票名称/指数别名/转债名称/行业名解析；
- 股票→行业、转债→正股关系落表；
- 关系缓存 as_of 校验与 TTL；
- get_entity_relations 接受中文实体名并返回 registry 元数据。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from app.custom.assistant import tools as assistant_tools
from app.custom.assistant.entity_registry import EntityRegistry


def _write_parquet(root: Path, rel: str, rows: list[dict[str, Any]]) -> None:
    path = root / rel / "part.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows).write_parquet(path)


def _write_stock_day(root: Path, day: str, rows: list[dict[str, Any]]) -> None:
    path = root / "kline_daily_enriched" / f"date={day}" / "part.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows).with_columns(pl.lit(date.fromisoformat(day)).alias("date")).write_parquet(path)


def _write_cb_db(root: Path, bonds: list[dict[str, Any]]) -> None:
    path = root / "convertible_bond" / "cb.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE cb_instruments("
        "code TEXT PRIMARY KEY,name TEXT,stock_code TEXT,stock_name TEXT,"
        "rating TEXT,curr_iss_amt REAL,list_date TEXT,"
        "delist_date TEXT,maturity_dt TEXT,redeem_dt TEXT,updated_at TEXT)"
    )
    prepared = [
        {
            **bond,
            "delist_date": bond.get("delist_date"),
            "maturity_dt": bond.get("maturity_dt"),
            "redeem_dt": bond.get("redeem_dt"),
        }
        for bond in bonds
    ]
    conn.executemany(
        "INSERT INTO cb_instruments(code,name,stock_code,stock_name,rating,curr_iss_amt,list_date,"
        "delist_date,maturity_dt,redeem_dt,updated_at) "
        "VALUES(:code,:name,:stock_code,:stock_name,:rating,:curr_iss_amt,:list_date,"
        ":delist_date,:maturity_dt,:redeem_dt,'2026-12-14')",
        prepared,
    )
    conn.commit()
    conn.close()


def _fixture(root: Path) -> None:
    stocks = [
        {"symbol": "600519.SH", "name": "贵州茅台", "code": "600519"},
        {"symbol": "603163.SH", "name": "圣晖集成", "code": "603163"},
        {"symbol": "000001.SZ", "name": "平安银行", "code": "000001"},
        {"symbol": "600000.SH", "name": "测试银行甲", "code": "600000"},
        {"symbol": "600001.SH", "name": "测试银行乙", "code": "600001"},
    ]
    _write_parquet(root, "instruments/instruments", stocks)
    _write_parquet(
        root,
        "instruments_index/instruments_index",
        [
            {"symbol": "000300.SH", "name": "沪深300", "code": "000300", "asset_type": "index"},
            {"symbol": "399300.SZ", "name": "沪深300", "code": "399300", "asset_type": "index"},
        ],
    )
    _write_parquet(
        root,
        "ext_data/ext_hy_em",
        [
            {"symbol": "600519.SH", "code": "600519", "股票简称": "贵州茅台", "所属行业": "白酒"},
            {"symbol": "603163.SH", "code": "603163", "股票简称": "圣晖集成", "所属行业": "专业工程"},
            {"symbol": "000001.SZ", "code": "000001", "股票简称": "平安银行", "所属行业": "银行"},
            {"symbol": "600000.SH", "code": "600000", "股票简称": "测试银行甲", "所属行业": "银行"},
            {"symbol": "600001.SH", "code": "600001", "股票简称": "测试银行乙", "所属行业": "银行"},
        ],
    )
    _write_parquet(
        root,
        "ext_data/ext_hy_ths",
        [
            {"symbol": "600519.SH", "code": "600519", "股票简称": "贵州茅台", "所属同花顺行业": "白酒"},
            {"symbol": "603163.SH", "code": "603163", "股票简称": "圣晖集成", "所属同花顺行业": "建筑装饰"},
        ],
    )
    _write_cb_db(root, [{
        "code": "113712",
        "name": "圣晖转债",
        "stock_code": "603163",
        "stock_name": "圣晖集成",
        "rating": "AA-",
        "curr_iss_amt": 5.5,
        "list_date": "2026-12-14",
    }])
    prev = [
        {"symbol": "600519.SH", "close": 1700.0, "amount": 3.0e9},
        {"symbol": "603163.SH", "close": 55.0, "amount": 9.0e8},
    ]
    latest = [
        {"symbol": "600519.SH", "close": 1750.0, "amount": 3.0e9},
        {"symbol": "603163.SH", "close": 56.6, "amount": 1.0e9},
    ]
    _write_stock_day(root, "2026-12-11", prev)
    _write_stock_day(root, "2026-12-14", latest)


def test_registry_build_resolve_and_relations(tmp_path) -> None:
    _fixture(tmp_path)
    reg = EntityRegistry(tmp_path)
    stats = reg.ensure()
    assert stats["rebuild"] is True
    assert stats["entity_counts"]["stock"] == 5
    assert stats["entity_counts"]["index"] >= 1
    assert stats["entity_counts"]["cb"] == 1
    assert stats["entity_counts"]["industry"] == 4
    assert stats["relation_counts"]["belongs_to_industry"] == 5
    assert stats["relation_counts"]["has_underlying_stock"] == 1

    stock = reg.resolve("stock", "贵州茅台")
    assert stock["found"] is True
    assert stock["id"] == "stock:600519.SH"
    assert stock["registry"]["matched_by"] == "name"

    fuzzy = reg.resolve("stock", "茅台")
    assert fuzzy["found"] is True
    assert fuzzy["id"] == "stock:600519.SH"
    assert fuzzy["registry"]["matched_by"] == "fuzzy_alias"

    index = reg.resolve("index", "沪深300")
    assert index["found"] is True
    assert index["symbol"] == "000300.SH"
    assert index["registry"]["matched_by"] == "alias"

    naked_index = reg.resolve("index", "000300")
    assert naked_index["found"] is True
    assert naked_index["symbol"] == "000300.SH"

    bond = reg.resolve("cb", "圣晖转债")
    assert bond["found"] is True
    assert bond["code"] == "113712"

    industry = reg.resolve("industry", "白酒")
    assert industry["found"] is True
    assert industry["name"] == "白酒"

    rels = reg.relations("stock:600519.SH", kinds=["belongs_to_industry"])
    assert rels[0]["relation"] == "belongs_to_industry"
    assert rels[0]["target"]["name"] == "白酒"
    assert rels[0]["payload"]["taxonomy"] == "em"

    cb_rels = reg.relations("cb:113712", kinds=["has_underlying_stock"])
    assert cb_rels[0]["target"]["symbol"] == "603163.SH"

    ambiguous = reg.resolve("stock", "测试银行")
    assert ambiguous["found"] is False
    assert ambiguous["ambiguous"] is True
    assert len(ambiguous["candidates"]) == 2

    json.dumps(stats, ensure_ascii=False)


def test_registry_rebuild_is_idempotent(tmp_path) -> None:
    _fixture(tmp_path)
    reg = EntityRegistry(tmp_path)
    first = reg.ensure()
    second = reg.ensure()
    assert first["rebuild"] is True
    assert second["rebuild"] is False
    assert second["built_at"] == first["built_at"]


def test_registry_cache_as_of_and_expiry(tmp_path) -> None:
    _fixture(tmp_path)
    reg = EntityRegistry(tmp_path)
    reg.ensure()
    reg.cache_put(
        "industry_crowding",
        "白酒|0|2026-12-14",
        {"found": True, "as_of": "2026-12-14", "value": 1},
        as_of="2026-12-14",
        ttl_seconds=60,
    )
    hit = reg.cache_get("industry_crowding", "白酒|0|2026-12-14", as_of="2026-12-14")
    assert hit is not None
    assert hit["value"] == 1
    miss_date = reg.cache_get("industry_crowding", "白酒|0|2026-12-14", as_of="2026-12-15")
    assert miss_date is None
    reg.cache_put(
        "industry_crowding",
        "白酒|0|expired",
        {"found": True},
        as_of="2026-12-14",
        ttl_seconds=1,
    )
    import time

    time.sleep(1.1)
    assert reg.cache_get("industry_crowding", "白酒|0|expired", as_of="2026-12-14") is None


def test_industry_crowding_reuses_relation_cache(tmp_path) -> None:
    _fixture(tmp_path)
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    first = assistant_tools._industry_crowding(ctx, "白酒")
    second = assistant_tools._industry_crowding(ctx, "白酒")
    assert first["found"] is True
    assert first["cache_hit"] is False
    assert second["cache_hit"] is True
    assert second["target"]["share_pct"] == first["target"]["share_pct"]


def test_entity_relations_accepts_stock_name(tmp_path) -> None:
    _fixture(tmp_path)
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    result = assistant_tools._get_entity_relations(
        {"entity_type": "stock", "code": "贵州茅台"},
        ctx,
    )
    assert result["entity"]["id"] == "stock:600519.SH"
    assert result["entity"]["name"] == "贵州茅台"
    assert result["registry"]["matched_by"] == "name"
    assert result["entity"]["registry"]["id"] == "stock:600519.SH"
    assert result["entity"]["aliases"]
    crowd = next(r for r in result["relations"] if r["relation"] == "industry_crowding")
    assert crowd["target"]["cache_hit"] is False


def test_entity_relations_accepts_cb_name(monkeypatch, tmp_path) -> None:
    from app.services import convertible_bond_data as cb_data

    _fixture(tmp_path)
    monkeypatch.setattr(cb_data, "bond_detail", lambda code: {
        "code": "113712",
        "name": "圣晖转债",
        "stock_code": "603163",
        "stock_name": "圣晖集成",
        "trade_date": "2026-12-14",
        "price": 120.0,
        "stock_price": 56.6,
        "convert_value": 85.16,
        "premium_rt": 40.90,
        "dblow": 160.9,
        "dblow_rank": 20,
        "dblow_total": 100,
        "rating": "AA-",
        "curr_iss_amt": 5.5,
        "redeem_dt": None,
        "flags": {"discount": False, "below_par": False},
    })
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    result = assistant_tools._get_entity_relations({"entity_type": "cb", "code": "圣晖转债"}, ctx)
    assert result["entity"]["id"] == "cb:113712"
    assert result["registry"]["matched_by"] == "name"


def _write_concepts(root: Path) -> None:
    _write_parquet(
        root,
        "ext_data/ext_gn_em",
        [
            {"symbol": "600519.SH", "code": "600519", "股票简称": "贵州茅台", "所属概念": "白酒;融资融券;贵州本地"},
            {"symbol": "603163.SH", "code": "603163", "股票简称": "圣晖集成", "所属概念": "半导体;融资融券"},
            {"symbol": "000001.SZ", "code": "000001", "股票简称": "平安银行", "所属概念": "融资融券;银行"},
        ],
    )


def test_registry_builds_concepts_and_relation(tmp_path) -> None:
    _fixture(tmp_path)
    _write_concepts(tmp_path)
    reg = EntityRegistry(tmp_path)
    stats = reg.ensure()
    assert stats["rebuild"] is True
    assert stats["entity_counts"]["concept"] == 5
    assert stats["relation_counts"]["belongs_to_concept"] == 7

    concept = reg.resolve("concept", "白酒")
    assert concept["found"] is True
    assert concept["id"] == "concept:白酒"
    assert concept["name"] == "白酒"

    alias = reg.resolve("concept", "白酒概念")
    assert alias["found"] is True
    assert alias["registry"]["matched_by"] == "alias"

    rels = reg.relations("stock:600519.SH", kinds=["belongs_to_concept"])
    assert {r["target"]["name"] for r in rels} == {"白酒", "融资融券", "贵州本地"}


def test_concept_crowding_and_cache(tmp_path) -> None:
    _fixture(tmp_path)
    _write_concepts(tmp_path)
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    first = assistant_tools._concept_crowding(ctx, "白酒")
    assert first["found"] is True
    assert first["member_count"] == 1
    assert first["matched_stock_count"] == 1
    assert first["share_pct"] == 75.0
    assert first["top_members"][0]["name"] == "贵州茅台"
    assert first["related_industries"][0]["industry"] == "白酒"
    assert first["source"]["complete"] is False  # 没有 meta.json 时不冒充完整快照
    second = assistant_tools._concept_crowding(ctx, "白酒")
    assert second["cache_hit"] is True
    assert second["share_pct"] == first["share_pct"]


def test_entity_relations_supports_concept_and_stock_concepts(tmp_path) -> None:
    _fixture(tmp_path)
    _write_concepts(tmp_path)
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)

    concept = assistant_tools._get_entity_relations({"entity_type": "概念", "code": "白酒"}, ctx)
    assert concept["entity"]["type"] == "concept"
    assert concept["entity"]["id"] == "concept:白酒"
    crowd = next(r for r in concept["relations"] if r["relation"] == "concept_crowding")
    assert crowd["target"]["share_pct"] == 75.0
    top = next(r for r in concept["relations"] if r["relation"] == "top_members")
    assert top["items"][0]["symbol"] == "600519.SH"
    industries = next(r for r in concept["relations"] if r["relation"] == "related_industries")
    assert industries["items"][0]["industry"] == "白酒"

    semi = assistant_tools._get_entity_relations({"entity_type": "concept", "code": "半导体"}, ctx)
    bonds = next(r for r in semi["relations"] if r["relation"] == "related_convertible_bonds")
    assert bonds["items"][0]["code"] == "113712"

    stock = assistant_tools._get_entity_relations({"entity_type": "stock", "code": "贵州茅台"}, ctx)
    belongs = next(r for r in stock["relations"] if r["relation"] == "belongs_to_concept")
    assert {item["name"] for item in belongs["items"]} == {"白酒", "融资融券", "贵州本地"}


def test_concept_cb_excludes_delisted(tmp_path) -> None:
    _fixture(tmp_path)
    _write_concepts(tmp_path)
    conn = sqlite3.connect(tmp_path / "convertible_bond" / "cb.db")
    conn.execute(
        "INSERT INTO cb_instruments(code,name,stock_code,stock_name,rating,curr_iss_amt,list_date,"
        "delist_date,maturity_dt,redeem_dt,updated_at) "
        "VALUES('113999','圣晖旧债','603163','圣晖集成','AA-',20.0,'2020-01-01',"
        "'2025-01-01',NULL,NULL,'2026-12-14')"
    )
    conn.commit()
    conn.close()

    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    semi = assistant_tools._get_entity_relations({"entity_type": "concept", "code": "半导体"}, ctx)
    bonds = next(r for r in semi["relations"] if r["relation"] == "related_convertible_bonds")
    assert [item["code"] for item in bonds["items"]] == ["113712"]
    assert bonds["target"]["matched_total"] == 2
    assert bonds["target"]["active_count"] == 1
    assert bonds["target"]["excluded_count"] == 1
    assert bonds["target"]["filter"] == "active_only"


def test_industry_profile_links_concepts_and_cb(tmp_path) -> None:
    _fixture(tmp_path)
    _write_concepts(tmp_path)
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    result = assistant_tools._get_entity_relations({"entity_type": "industry", "code": "专业工程"}, ctx)
    concepts = next(r for r in result["relations"] if r["relation"] == "related_concepts")
    assert {item["name"] for item in concepts["items"]} == {"半导体", "融资融券"}
    bonds = next(r for r in result["relations"] if r["relation"] == "related_convertible_bonds")
    assert bonds["items"][0]["code"] == "113712"
