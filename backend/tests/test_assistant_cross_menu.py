"""P2-A 跨菜单关系工具契约测试。

不依赖真实行情：行业分类、个股快照、指数日线与市场指标用临时 parquet/桩，
覆盖转债→正股→行业、指数→市场指标、持仓→信号→策略与能力位。
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import polars as pl
import pytest

from app.custom.assistant import roles
from app.custom.assistant import tools as assistant_tools
from app.services import convertible_bond_data as cb_data
from app.services import market_metrics
from app.strategy import custom_signals


def _write_industry_table(root, rows: list[tuple[str, str]]) -> None:
    path = root / "ext_data" / "ext_hy_ths" / "part.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        {
            "symbol": [r[0] for r in rows],
            "所属同花顺行业": [r[1] for r in rows],
        }
    ).write_parquet(path)


def _write_stock_day(root, day: str, rows: list[dict[str, Any]]) -> None:
    path = root / "kline_daily_enriched" / f"date={day}" / "part.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows).with_columns(pl.lit(date.fromisoformat(day)).alias("date")).write_parquet(path)


def _stock_fixture(root) -> None:
    _write_industry_table(root, [
        ("603163.SH", "半导体"),
        ("600519.SH", "白酒"),
        ("300750.SZ", "电池"),
        ("600036.SH", "银行"),
        ("601318.SH", "保险"),
    ])
    prev = [
        {"symbol": "603163.SH", "close": 55.0, "amount": 9.0e8},
        {"symbol": "600519.SH", "close": 1700.0, "amount": 3.0e9},
        {"symbol": "300750.SZ", "close": 250.0, "amount": 2.0e9},
        {"symbol": "600036.SH", "close": 34.0, "amount": 4.0e9},
        {"symbol": "601318.SH", "close": 50.0, "amount": 0.8e9},
    ]
    latest = [
        {"symbol": "603163.SH", "close": 56.6, "amount": 1.0e9},
        {"symbol": "600519.SH", "close": 1750.0, "amount": 3.0e9},
        {"symbol": "300750.SZ", "close": 255.0, "amount": 2.0e9},
        {"symbol": "600036.SH", "close": 35.0, "amount": 4.0e9},
        {"symbol": "601318.SH", "close": 51.0, "amount": 0.8e9},
    ]
    _write_stock_day(root, "2026-12-11", prev)
    _write_stock_day(root, "2026-12-14", latest)


def test_cb_entity_chain(monkeypatch, tmp_path) -> None:
    _stock_fixture(tmp_path)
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

    result = assistant_tools._get_entity_relations({"entity_type": "cb", "code": "113712"}, ctx)
    assert result["entity"]["id"] == "cb:113712"
    assert result["entity"]["as_of"] == "2026-12-14"
    rels = {r["relation"]: r for r in result["relations"]}
    assert rels["has_underlying_stock"]["target"]["symbol"] == "603163.SH"
    assert rels["has_underlying_stock"]["target"]["change_pct"] == pytest.approx(2.91, abs=0.01)
    assert rels["belongs_to_industry"]["target"]["name"] == "半导体"
    crowd = rels["industry_crowding"]["target"]
    assert crowd["share_pct"] == pytest.approx(9.26, abs=0.02)
    assert crowd["rank"] == 4
    assert crowd["top5"][0]["industry"] == "银行"
    assert result["data_gaps"] == []
    json.dumps(result, ensure_ascii=False)


def _write_index_days(root, symbol: str, start: date, closes: list[float]) -> None:
    for offset, close in enumerate(closes):
        day = start + timedelta(days=offset)
        path = root / "kline_index_daily" / f"date={day.isoformat()}" / "part.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pl.DataFrame([{
            "symbol": symbol,
            "close": close,
            "open": close,
            "high": close,
            "low": close,
            "volume": 1.0,
            "amount": 1.0e10,
            "date": day,
        }]).write_parquet(path)


def _overview() -> dict[str, Any]:
    metrics = [
        {"key": "tc_top5_share", "name": "前5%成交占比", "value": 46.2, "unit": "%",
         "heat_pct": 88.0, "pct_roll": 88.0, "signal": "过热", "as_of": "2026-12-14"},
        {"key": "amount_yi", "name": "全A成交额", "value": 18800, "unit": "亿",
         "heat_pct": 76.0, "pct_roll": 76.0, "signal": "偏热", "as_of": "2026-12-14"},
        {"key": "ind_conc5", "name": "前5行业成交占比", "value": 45.0, "unit": "%",
         "heat_pct": 70.0, "pct_roll": 70.0, "signal": "偏热", "as_of": "2026-12-14"},
        {"key": "etf_net_sub_yi", "name": "沪市核心ETF净申购", "value": 12, "unit": "亿",
         "heat_pct": None, "pct_roll": 40.0, "signal": "区间中部", "as_of": "2026-12-14"},
    ]
    return {
        "as_of": "2026-12-14",
        "readout": {"heat": 72, "cold": 28, "signal": "偏热"},
        "categories": [{"key": "flow", "name": "资金与流动性", "metrics": metrics}],
    }


def test_index_entity_links(monkeypatch, tmp_path) -> None:
    closes = [4000.0 + i * 10 for i in range(21)]
    _write_index_days(tmp_path, "000300.SH", date(2026, 11, 24), closes)
    monkeypatch.setattr(market_metrics, "build_overview", lambda _dir: _overview())
    monkeypatch.setattr(market_metrics, "build_series", lambda _dir, _key: {
        "metric": "tc_top5_share",
        "correlation": {
            "window": {"start": "2020-01-01", "end": "2026-12-14", "n": 1600},
            "items": [
                {"name": "沪深300", "short": "沪深300", "pre2020": -0.1, "window2020": 0.32, "recent500": 0.41},
            ],
        },
    })
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)

    result = assistant_tools._get_entity_relations({"entity_type": "index", "code": "沪深300"}, ctx)
    assert result["entity"]["symbol"] == "000300.SH"
    assert result["entity"]["facts"]["return_20d_pct"] == pytest.approx(5.0, abs=0.01)
    rels = {r["relation"]: r for r in result["relations"]}
    assert {m["key"] for m in rels["index_market_context"]["target"]["metrics"]} >= {
        "tc_top5_share", "amount_yi", "ind_conc5", "etf_net_sub_yi",
    }
    corr = rels["index_top5_concentration_correlation"]["target"]
    assert corr["recent500"] == 0.41
    assert result["data_gaps"] == []


def _portfolio_snapshot() -> dict[str, Any]:
    return {
        "initialized": True,
        "as_of": "2026-12-14",
        "account": {"id": "default", "name": "主账户", "total": 100000.0},
        "holdings": [
            {"symbol": "600519.SH", "name": "贵州茅台", "market_value": 30000.0, "holding_weight_pct": 30.0},
            {"symbol": "300750.SZ", "name": "宁德时代", "market_value": 20000.0, "holding_weight_pct": 20.0},
        ],
        "holdings_count": 2,
    }


def test_portfolio_overlap(monkeypatch, tmp_path) -> None:
    panel = pl.DataFrame({
        "symbol": ["600519.SH", "600519.SH", "300750.SZ", "300750.SZ", "000001.SZ", "000001.SZ"],
        "date": [date(2026, 12, 11), date(2026, 12, 14)] * 3,
        "close": [95.0, 100.0, 50.0, 50.0, 9.0, 10.0],
        "ma20": [90.0, 90.0, 50.0, 50.0, 9.0, 9.0],
    })
    monkeypatch.setattr(assistant_tools, "_load_stock_panel", lambda _ctx, _days: (panel, "2026-12-14"))
    monkeypatch.setattr(assistant_tools, "_paper_snapshot", lambda _ctx, _req=None: _portfolio_snapshot())
    monkeypatch.setattr(assistant_tools, "_compare_paper_strategy", lambda _args, _ctx: {
        "as_of": "2026-12-14",
        "selected_count": 3,
        "overlap_count": 1,
        "overlap_ratio_of_holdings_pct": 50.0,
        "overlap_ratio_of_selected_pct": 33.33,
        "overlap_weight_pct": 30.0,
        "overlap": [{"symbol": "600519.SH", "name": "贵州茅台", "weight_pct": 30.0}],
        "held_not_selected": [{"symbol": "300750.SZ", "name": "宁德时代"}],
        "selected_not_held": [{"symbol": "000001.SZ", "name": "平安银行"}],
    })
    monkeypatch.setattr(custom_signals, "load_all", lambda _dir: [
        {
            "id": "above_ma20", "name": "站上20日线", "kind": "entry", "enabled": True,
            "conditions": [{"left": "close", "op": ">", "right": "field:ma20"}],
        },
        {
            "id": "rsi_hot", "name": "RSI过热", "kind": "entry", "enabled": True,
            "conditions": [{"left": "rsi_14", "op": ">", "right": "80"}],
        },
    ])
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)

    result = assistant_tools._get_portfolio_overlap({"strategy_id": "s1"}, ctx)
    assert result["initialized"] is True
    signals = {s["id"]: s for s in result["signals"]}
    assert signals["above_ma20"]["evaluated"] is True
    assert signals["above_ma20"]["market_hit_count"] == 2
    assert [h["symbol"] for h in signals["above_ma20"]["holdings_hit"]] == ["600519.SH"]
    assert signals["rsi_hot"]["evaluated"] is False
    assert any("RSI过热" in g for g in result["data_gaps"])
    assert result["strategy"]["overlap_count"] == 1
    assert {link["relation"] for link in result["links"]} == {
        "holdings_hit_by_signals", "holdings_overlap_strategy",
    }
    json.dumps(result, ensure_ascii=False)


def test_portfolio_without_account(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(assistant_tools, "_paper_snapshot", lambda _ctx, _req=None: {
        "initialized": False, "note": "尚未创建模拟盘账户。",
    })
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    result = assistant_tools._get_portfolio_overlap({}, ctx)
    assert result["initialized"] is False
    assert result["signals"] == []
    assert result["links"] == []
    assert "尚未创建模拟盘账户" in result["data_gaps"][0]


def test_cross_menu_capability_and_schemas() -> None:
    assert roles.TOOL_CAPABILITIES["get_entity_relations"] == roles.CAP_CROSS_DOMAIN
    assert roles.TOOL_CAPABILITIES["get_portfolio_overlap"] == roles.CAP_CROSS_DOMAIN
    free = {"id": 47, "role": "free"}
    pro = {"id": 48, "role": "pro"}
    assert roles.check_tool_allowed("get_entity_relations", free)[0] is False
    assert roles.check_tool_allowed("get_entity_relations", pro)[0] is True
    names = {s["function"]["name"] for s in assistant_tools.build_tool_schemas()}
    assert {"get_entity_relations", "get_portfolio_overlap"} <= names
