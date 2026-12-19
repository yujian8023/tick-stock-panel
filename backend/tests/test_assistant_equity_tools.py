"""P4 助手股权关联工具：schema、能力位与返回结构。

真实图谱由 `tests/test_equity_graph.py` 覆盖；这里用桩替换查询层，
确认工具把 read model 压成模型可用的形状，并且错误分支是「data_gaps」而不是异常。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.custom.assistant import roles as assistant_roles
from app.custom.assistant import tools as assistant_tools
from app.services import equity_graph


def _free_user() -> dict:
    return {"id": 7, "role": "free", "is_active": True, "subscription_expires_at": None}


def _symbol_payload() -> dict:
    return {
        "ok": True,
        "symbol": "002179.SZ",
        "name": "中航光电",
        "industry": "军工电子Ⅱ",
        "period_end": "2026-09-30",
        "controller": [
            {
                "controller_name": "中国航空工业集团有限公司",
                "controller_ratio": None,
                "layer": "controller",
                "layer_label": "同实控人",
                "group_size": 21,
            }
        ],
        "peers": [
            {
                "peer": "002190.SZ",
                "layer": "controller",
                "layer_label": "同实控人",
                "weight": 0.75,
                "evidence": "同一实控人：中国航空工业集团有限公司（集团 21 只）",
                "name": "成飞集成",
                "industry": "汽车零部件",
            },
            {
                "peer": "600562.SH",
                "layer": "holder",
                "layer_label": "共同股东",
                "weight": 0.33,
                "evidence": "共同股东：中国诚通控股集团有限公司（共持 24 只）",
                "name": "国睿科技",
                "industry": "军工电子Ⅱ",
            },
        ],
        "peer_total": 48,
        "strong_total": 20,
        "peer_layers": {"controller": 20, "holder": 28},
        "holders": [
            {"rank": 1, "holder_name": "中国航空科技工业股份有限公司", "node_type": "industrial",
             "node_type_label": "产业", "ratio": 0.3707, "shares": 779000000, "board": "total"},
            {"rank": 1, "holder_name": "中国航空科技工业股份有限公司", "node_type": "industrial",
             "node_type_label": "产业", "ratio": 0.3714, "shares": 779000000, "board": "float"},
        ],
    }


def test_tool_registered_and_open_to_free() -> None:
    names = {s["function"]["name"] for s in assistant_tools.build_tool_schemas()}
    assert "get_equity_links" in names
    assert assistant_roles.tool_capability("get_equity_links") == assistant_roles.CAP_STOCK_RESEARCH
    assert assistant_roles.has_capability(_free_user(), assistant_roles.CAP_STOCK_RESEARCH)


def test_requires_symbol_or_group(tmp_path: Path) -> None:
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    with pytest.raises(ValueError, match="symbol"):
        assistant_tools._get_equity_links({}, ctx)


def test_stock_mode_shapes_view(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(equity_graph, "query_symbol", lambda *a, **k: _symbol_payload())
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)

    out = assistant_tools._get_equity_links({"symbol": "002179.SZ", "limit": 5}, ctx)
    stock = out["stock"]
    assert out["period_end"] == "2026-09-30"
    assert stock["symbol"] == "002179.SZ"
    assert stock["controller"][0] == {
        "name": "中国航空工业集团有限公司",
        "ratio": None,
        "relation": "同实控人",
        "group_size": 21,
    }
    assert stock["peer_total"] == 48 and stock["strong_total"] == 20
    assert stock["peer_layers"] == {"controller": 20, "holder": 28}
    assert stock["peers"][0]["symbol"] == "002190.SZ"
    assert stock["peers"][0]["relation"] == "同实控人"
    # 十大股东只取 total 口径的前 5 行，不混入十大流通股东
    assert len(stock["holders_top"]) == 1
    assert out["data_gaps"] == []


def test_stock_without_relations_reports_gap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _symbol_payload()
    payload.update({"controller": [], "peers": [], "peer_total": 0, "strong_total": 0, "peer_layers": {}})
    monkeypatch.setattr(equity_graph, "query_symbol", lambda *a, **k: payload)
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)

    out = assistant_tools._get_equity_links({"symbol": "000001.SZ"}, ctx)
    assert out["stock"]["peer_total"] == 0
    assert out["data_gaps"] and "没有可展示的关系" in out["data_gaps"][0]


def test_graph_missing_becomes_data_gap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        equity_graph, "query_symbol",
        lambda *a, **k: {"ok": False, "reason": "graph.sqlite 不存在，请先构建图谱"},
    )
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    out = assistant_tools._get_equity_links({"symbol": "600519.SH"}, ctx)
    assert "stock" not in out
    assert out["data_gaps"] == ["graph.sqlite 不存在，请先构建图谱"]


def test_group_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        equity_graph, "query_groups",
        lambda *a, **k: {
            "ok": True,
            "total": 1,
            "groups": [
                {"controller_name": "中国航空工业集团有限公司", "layer": "controller",
                 "layer_label": "同实控人", "members": 21,
                 "stocks": [{"symbol": "002179.SZ", "name": "中航光电", "industry": "军工电子Ⅱ"}]},
            ],
        },
    )
    monkeypatch.setattr(
        equity_graph, "graph_stats",
        lambda *a, **k: {"ok": True, "period_end": "2026-09-30"},
    )
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)

    out = assistant_tools._get_equity_links({"group": "航空工业", "limit": 5}, ctx)
    assert out["period_end"] == "2026-09-30"
    group = out["group"]
    assert group["total"] == 1
    assert group["groups"][0]["controller"] == "中国航空工业集团有限公司"
    assert group["groups"][0]["stocks"] == [{"symbol": "002179.SZ", "name": "中航光电"}]


def test_summary_lines() -> None:
    summary = assistant_tools.summarize_tool_result(
        "get_equity_links",
        {"ok": True, "result": {"period_end": "2026-09-30", "stock": {
            "symbol": "002179.SZ", "name": "中航光电", "peer_total": 48, "strong_total": 20}}},
    )
    assert "中航光电" in summary and "48" in summary and "20" in summary

    group_summary = assistant_tools.summarize_tool_result(
        "get_equity_links",
        {"ok": True, "result": {"group": {"total": 321, "groups": [{}, {}]}}},
    )
    assert "2 组（共 321 组）" in group_summary
