"""P1-A 可转债助手工具契约测试。

用桩替换数据服务，只验证工具层的裁剪/单位/过滤/图表与能力位，
不依赖本地 cb.db 的真实快照。
"""
from __future__ import annotations

from typing import Any

import pytest

from app.custom.assistant import roles
from app.custom.assistant import tools as assistant_tools
from app.custom.assistant.prompt import build_system_prompt
from app.services import convertible_bond_data


@pytest.fixture()
def ctx() -> assistant_tools.ToolContext:
    return assistant_tools.ToolContext.build()


async def _run(name: str, args: dict[str, Any], ctx: assistant_tools.ToolContext) -> dict[str, Any]:
    return await assistant_tools.execute_assistant_tool(name, args, ctx)


def _row(code: str, rank: int, amount: float | None = 1.2e8) -> dict[str, Any]:
    return {
        "rank": rank,
        "code": code,
        "name": f"测试{code}",
        "stock_code": "600000",
        "stock_name": "测试正股",
        "price": 110.0 + rank,
        "stock_price": 10.0,
        "convert_price": 9.5,
        "convert_value": 105.0,
        "premium_rt": 5.0 + rank,
        "dblow": 115.0 + rank,
        "amount_est": amount,
        "rating": "AA",
        "curr_iss_amt": 5.0,
        "convert_dt": "2024-01-01",
        "maturity_dt": "2029-01-01",
        "redeem_dt": None,
        "adjust_count_days": 10,
        "stale": False,
    }


@pytest.mark.asyncio
async def test_cb_dual_low_trims_and_normalizes(monkeypatch: pytest.MonkeyPatch, ctx) -> None:
    captured: dict[str, Any] = {}

    def fake_payload(**kwargs):
        captured.update(kwargs)
        return {
            "trade_date": "2026-12-14",
            "count": 3,
            "pool_count": 3,
            "market_temp": {"total": 300},
            "filters": kwargs,
            "excluded": {},
            "rows": [_row("128001", 1), _row("128002", 2), _row("128003", 3)],
            "note": "test",
        }

    monkeypatch.setattr(convertible_bond_data, "dual_low_payload", fake_payload)
    payload = await _run(
        "get_cb_dual_low",
        {"n": 2, "min_rating": "AA", "price_min": 90, "price_max": 120},
        ctx,
    )
    assert payload["ok"] is True
    result = payload["result"]
    assert result["trade_date"] == "2026-12-14"
    assert len(result["rows"]) == 2
    assert result["rows"][0]["amount_est_yi"] == 1.2
    assert captured["n"] == 2
    assert captured["min_rating"] == "AA"
    assert captured["price_min"] == 90


@pytest.mark.asyncio
async def test_cb_detail_does_not_leak_terms_to_free_tool(monkeypatch: pytest.MonkeyPatch, ctx) -> None:
    detail = {
        **_row("128142", 1),
        "trade_date": "2026-12-14",
        "market_trade_date": "2026-12-14",
        "dblow_rank": 2,
        "dblow_total": 311,
        "issue_scale": 7.18,
        "flags": {"redeem_announced": False, "in_convert_period": True},
        "days_to_maturity": 100,
        "days_to_convert": -1000,
        "redeem_tc": "强赎条款",
        "adjust_tc": "下修条款",
        "put_tc": "回售条款",
    }
    monkeypatch.setattr(convertible_bond_data, "bond_detail", lambda code: detail if code == "128142" else None)

    normal = await _run("get_cb_detail", {"code": "128142"}, ctx)
    assert normal["ok"] is True
    assert "redeem_tc" not in normal["result"]
    assert normal["result"]["terms_available"] is True
    assert normal["result"]["dblow_rank"] == 2

    terms = await _run("get_cb_terms", {"code": "128142"}, ctx)
    assert terms["ok"] is True
    assert terms["result"]["terms"]["redeem_tc"] == "强赎条款"
    assert terms["result"]["terms"]["adjust_tc"] == "下修条款"


@pytest.mark.asyncio
async def test_cb_detail_rejects_bad_code(monkeypatch: pytest.MonkeyPatch, ctx) -> None:
    monkeypatch.setattr(convertible_bond_data, "bond_detail", lambda code: None)
    payload = await _run("get_cb_detail", {"code": "abc"}, ctx)
    assert payload["ok"] is False
    assert "无效的转债代码" in payload["error"]


@pytest.mark.asyncio
async def test_cb_ipo_calendar_filters_and_limits(monkeypatch: pytest.MonkeyPatch, ctx) -> None:
    from app.services import convertible_bond as cb_service

    rows = [
        {
            "bond_id": "111001", "bond_nm": "甲转债", "display_name": "甲·待发行",
            "stock_id": "600001", "stock_nm": "甲股份", "stage": "90", "stage_rank": 5,
            "stage_label": "同意注册", "score": 70.0, "score_base": 45.0, "amount": 10.0,
            "lifecycle": {"status": "pending", "apply_date": None},
        },
        {
            "bond_id": "111002", "bond_nm": "乙转债", "display_name": "乙·待发行",
            "stock_id": "600002", "stock_nm": "乙股份", "stage": "90", "stage_rank": 5,
            "stage_label": "同意注册", "score": 60.0, "score_base": 40.0, "amount": 12.0,
            "lifecycle": {"status": "pending"},
        },
        {
            "bond_id": "111003", "bond_nm": "丙转债", "display_name": "丙·待发行",
            "stock_id": "600003", "stock_nm": "丙股份", "stage": "20", "stage_rank": 2,
            "stage_label": "股东大会批准", "score": None, "score_base": 30.0, "amount": 8.0,
            "lifecycle": {},
        },
    ]
    monkeypatch.setattr(
        cb_service,
        "get_ipo_payload",
        lambda force=False: {
            "fetched_at": "2026-12-14T00:00:00+08:00", "stale": False, "partial": False,
            "source": "stub", "summary": {"total": 3}, "rows": rows,
        },
    )
    payload = await _run("get_cb_ipo_calendar", {"stage": "90", "limit": 1}, ctx)
    assert payload["ok"] is True
    result = payload["result"]
    assert result["matched"] == 2
    assert result["count"] == 1
    assert result["rows"][0]["bond_id"] == "111001"
    assert result["rows"][0]["issue_scale_yi"] == 10.0


@pytest.mark.asyncio
async def test_cb_kline_attaches_chart(monkeypatch: pytest.MonkeyPatch, ctx) -> None:
    rows = [
        {"date": "2026-12-10", "open": 110, "high": 112, "low": 109, "close": 111, "volume": 1000},
        {"date": "2026-12-11", "open": 111, "high": 113, "low": 110, "close": 112, "volume": 1200},
        {"date": "2026-12-14", "open": 112, "high": 114, "low": 111, "close": 113, "volume": 900},
    ]
    monkeypatch.setattr(convertible_bond_data, "bond_kline", lambda code, days: rows)
    monkeypatch.setattr(
        convertible_bond_data,
        "bond_detail",
        lambda code: {"name": "测试转债"},
    )
    payload = await _run("get_cb_kline", {"code": "128142", "days": 30}, ctx)
    assert payload["ok"] is True
    result = payload["result"]
    assert result["count"] == 3
    assert result["charts"][0]["kind"] == "daily_kline"
    assert result["charts"][0]["points"][-1][0] == "2026-12-14"


def test_cb_tool_capabilities_free_pro() -> None:
    free = {"id": 10, "role": "free"}
    pro = {"id": 11, "role": "pro"}
    assert roles.has_capability(free, roles.CAP_CB_READ)
    assert not roles.has_capability(free, roles.CAP_CB_TERMS)
    assert roles.has_capability(pro, roles.CAP_CB_TERMS)
    assert roles.check_tool_allowed("get_cb_terms", free) == (
        False, "当前账号（free）不具备该能力：cb_terms，已拒绝执行",
    )
    assert roles.check_tool_allowed("get_cb_terms", pro)[0] is True
    free_names = {
        s["function"]["name"]
        for s in roles.filter_tool_schemas(assistant_tools.build_tool_schemas(), free)
    }
    pro_names = {
        s["function"]["name"]
        for s in roles.filter_tool_schemas(assistant_tools.build_tool_schemas(), pro)
    }
    for name in ("get_cb_dual_low", "get_cb_detail", "get_cb_ipo_calendar", "get_cb_kline"):
        assert name in free_names
    assert "get_cb_terms" not in free_names
    assert "get_cb_terms" in pro_names


def test_prompt_injects_page_data_and_role() -> None:
    text = build_system_prompt(
        {
            "page": "可转债双低榜单",
            "route": "/convertible-bond/dual-low",
            "page_data": {"n": 20, "min_rating": "AA-", "selected_bond": "甲转债(128142)"},
        },
        {"id": 10, "role": "free"},
    )
    assert "可转债双低榜单" in text
    assert "n=20" in text
    assert "selected_bond=甲转债(128142)" in text
    assert "当前账号角色: free" in text
