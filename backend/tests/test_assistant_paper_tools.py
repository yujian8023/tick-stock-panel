"""P1-B 模拟盘组合与持仓/策略重合工具契约测试。

用临时模拟盘目录 + 桩策略引擎，验证账户选择、权重/集中度、重合口径与能力位，
不依赖真实行情或真实策略执行。
"""
from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from app.custom.assistant import roles
from app.custom.assistant import tools as assistant_tools
from app.strategy import paper


class FakeRepo:
    def get_name_map(self, symbols):
        return {symbol: f"名称{symbol[:6]}" for symbol in symbols}


@pytest.fixture()
def ctx(tmp_path, monkeypatch: pytest.MonkeyPatch) -> assistant_tools.ToolContext:
    monkeypatch.setattr(paper, "accounts_base", lambda _data_dir: tmp_path / "paper" / "accounts")
    monkeypatch.setattr(paper, "_MIGRATION_DONE", True)
    acc = paper.create_account(tmp_path, 100000, account_id="default", name="主账户")
    acc["cash"] = 80000
    paper.save_account(tmp_path, acc, "default")
    positions = {
        "positions": {
            "600519.SH": {
                "qty": 100, "avg_cost": 100.0, "asset_type": "stock",
                "lots": [{"date": "2026-01-01", "qty": 100}],
            },
            "000858.SZ": {
                "qty": 100, "avg_cost": 100.0, "asset_type": "stock",
                "lots": [{"date": "2026-01-01", "qty": 100}],
            },
        }
    }
    (tmp_path / "paper" / "accounts" / "default" / "positions.json").write_text(
        json.dumps(positions), encoding="utf-8"
    )
    return assistant_tools.ToolContext.build(data_dir=tmp_path)


async def _run(name: str, args: dict[str, Any], ctx: assistant_tools.ToolContext) -> dict[str, Any]:
    return await assistant_tools.execute_assistant_tool(name, args, ctx)


@pytest.mark.asyncio
async def test_paper_portfolio_returns_weights_and_stats(ctx) -> None:
    payload = await _run("get_paper_portfolio", {}, ctx)
    assert payload["ok"] is True, payload
    result = payload["result"]
    assert result["initialized"] is True
    assert result["account"]["id"] == "default"
    assert result["holdings_count"] == 2
    assert result["account"]["total"] == 100000.0
    assert result["holdings"][0]["weight_pct"] == 10.0
    assert result["holdings"][0]["holding_weight_pct"] == 50.0
    assert result["concentration"]["top3_weight_pct"] == 100.0
    assert result["concentration"]["hhi"] == 0.5
    assert result["valuation"]["price_source"] == "cost"
    assert result["stats"]["rounds"] == 0


@pytest.mark.asyncio
async def test_paper_portfolio_rejects_unknown_account(ctx) -> None:
    payload = await _run("get_paper_portfolio", {"account": "missing"}, ctx)
    assert payload["ok"] is False
    assert "不存在" in payload["error"]
    assert "default" in payload["error"]


@pytest.mark.asyncio
async def test_compare_paper_strategy_overlap(monkeypatch: pytest.MonkeyPatch, ctx) -> None:
    class FakeScreener:
        def __init__(self, repo):
            self.repo = repo

        def latest_date(self):
            return date(2026, 12, 14)

        def build_strategy_context(self, *args, **kwargs):
            return {}

    class FakeEngine:
        def has(self, strategy_id):
            return strategy_id == "demo"

        def list_strategies(self):
            return [{"id": "demo"}]

        def run(self, strategy_id, context, overrides=None):
            return SimpleNamespace(
                rows=[
                    {"symbol": "600519.SH", "name": "贵州茅台", "score": 91.0},
                    {"symbol": "300750.SZ", "name": "宁德时代", "score": 88.0},
                    {"symbol": "601318.SH", "name": "中国平安", "score": 80.0},
                ],
                total=3,
                as_of=date(2026, 12, 14),
                elapsed_ms=3.0,
            )

    import app.services.screener as screener_mod

    monkeypatch.setattr(screener_mod, "ScreenerService", FakeScreener)
    ctx.repo = FakeRepo()
    ctx.engine = FakeEngine()

    payload = await _run("compare_paper_strategy", {"strategy_id": "demo", "limit": 10}, ctx)
    assert payload["ok"] is True, payload
    result = payload["result"]
    assert result["overlap_count"] == 1
    assert result["overlap"][0]["symbol"] == "600519.SH"
    assert result["overlap"][0]["strategy_rank"] == 1
    assert result["overlap_ratio_of_holdings_pct"] == 50.0
    assert result["overlap_ratio_of_selected_pct"] == 33.33
    assert result["overlap_weight_pct"] == 10.0
    assert [h["symbol"] for h in result["held_not_selected"]] == ["000858.SZ"]
    assert [r["symbol"] for r in result["selected_not_held"]] == ["300750.SZ", "601318.SH"]


@pytest.mark.asyncio
async def test_compare_paper_strategy_requires_cross_domain_capability() -> None:
    user_free = {"id": 2, "role": "free"}
    user_pro = {"id": 3, "role": "pro"}
    allowed, reason = roles.check_tool_allowed("compare_paper_strategy", user_free)
    assert allowed is False
    assert "cross_domain" in reason
    allowed, _ = roles.check_tool_allowed("compare_paper_strategy", user_pro)
    assert allowed is True
    allowed, _ = roles.check_tool_allowed("get_paper_portfolio", user_free)
    assert allowed is True


@pytest.mark.asyncio
async def test_compare_paper_strategy_on_empty_account(monkeypatch: pytest.MonkeyPatch, ctx) -> None:
    class FakeScreener:
        def __init__(self, repo):
            self.repo = repo

        def latest_date(self):
            return date(2026, 12, 14)

        def build_strategy_context(self, *args, **kwargs):
            return {}

    class FakeEngine:
        def has(self, strategy_id):
            return True

        def run(self, strategy_id, context, overrides=None):
            return SimpleNamespace(
                rows=[{"symbol": "600519.SH", "name": "贵州茅台"}],
                total=1,
                as_of=date(2026, 12, 14),
                elapsed_ms=1.0,
            )

    import app.services.screener as screener_mod

    monkeypatch.setattr(screener_mod, "ScreenerService", FakeScreener)
    ctx.repo = FakeRepo()
    ctx.engine = FakeEngine()
    positions_path = ctx.data_dir / "paper" / "accounts" / "default" / "positions.json"
    positions_path.write_text(json.dumps({"positions": {}}), encoding="utf-8")

    payload = await _run("compare_paper_strategy", {"strategy_id": "demo"}, ctx)
    assert payload["ok"] is True, payload
    result = payload["result"]
    assert result["overlap_count"] == 0
    assert result["overlap_ratio_of_holdings_pct"] == 0.0
    assert result["selected_not_held"][0]["symbol"] == "600519.SH"


def test_paper_tools_registered() -> None:
    names = {
        s["function"]["name"]
        for s in assistant_tools.build_tool_schemas()
    }
    assert {"get_paper_portfolio", "compare_paper_strategy"}.issubset(names)
