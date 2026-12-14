"""P1-C 消息面/公告工具契约测试。

用桩公开资讯源 + 临时行业分类快照，验证关键词/代码过滤、免费摘要条数、
公告→个股→行业关联与能力位，不访问真实外部接口。
"""
from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from typing import Any

import polars as pl
import pytest

from app.custom.assistant import roles
from app.custom.assistant import tools as assistant_tools
from app.services import news_service, sector_lifecycle


def _flash_payload() -> dict[str, Any]:
    return {
        "items": [
            {
                "id": "1",
                "time": "2026-12-14 10:01:00",
                "title": "贵州茅台发布公告",
                "content": "公司披露最新经营数据",
                "source": "财联社",
                "kind": "flash",
                "url": "https://example.com/1",
                "level": "A",
                "symbols": [{"symbol": "600519", "name": "贵州茅台"}],
            },
            {
                "id": "2",
                "time": "2026-12-14 09:30:00",
                "title": "半导体设备招标提速",
                "content": "多家厂商扩产",
                "source": "东财7x24",
                "kind": "flash",
                "url": "",
                "level": "",
                "symbols": [],
            },
        ],
        "sources": [
            {"name": "财联社", "ok": True, "count": 1, "elapsed_ms": 10},
            {"name": "东财7x24", "ok": False, "count": 0, "elapsed_ms": 10, "error": "timeout"},
        ],
        "fetched_at": "2026-12-14 10:05:00",
    }


def _announcement_payload() -> dict[str, Any]:
    return {
        "items": [
            {
                "id": "a1",
                "time": "2026-12-13",
                "title": "关于签署重大合同的公告",
                "content": "贵州茅台",
                "source": "东财公告",
                "kind": "announcement",
                "url": "https://example.com/a1",
                "level": "",
                "symbols": [{"symbol": "600519", "name": "贵州茅台"}],
            }
        ],
        "sources": [{"name": "东财公告", "ok": True, "count": 1, "elapsed_ms": 12}],
        "fetched_at": "2026-12-14 10:06:00",
    }


class FakeRepo:
    def __init__(self, data_dir):
        self.store = SimpleNamespace(data_dir=data_dir)

    def get_name_map(self, symbols):
        return {symbol: "贵州茅台" for symbol in symbols}


@pytest.fixture()
def ctx(tmp_path) -> assistant_tools.ToolContext:
    industry_dir = tmp_path / "ext_data" / "ext_hy_ths"
    industry_dir.mkdir(parents=True)
    pl.DataFrame({
        "code": ["600519", "000858", "000568"],
        "股票简称": ["贵州茅台", "五粮液", "泸州老窖"],
        "所属同花顺行业": ["酿酒行业", "酿酒行业", "酿酒行业"],
        "symbol": ["600519.SH", "000858.SZ", "000568.SZ"],
    }).write_parquet(industry_dir / "part.parquet")
    context = assistant_tools.ToolContext.build(data_dir=tmp_path)
    context.repo = FakeRepo(tmp_path)
    return context


async def _run(name: str, args: dict[str, Any], ctx: assistant_tools.ToolContext) -> dict[str, Any]:
    return await assistant_tools.execute_assistant_tool(name, args, ctx)


@pytest.mark.asyncio
async def test_news_flash_filters_and_reports_sources(monkeypatch, ctx) -> None:
    captured: dict[str, Any] = {}

    def fake_flash(limit: int, sources=None):
        captured["limit"] = limit
        captured["sources"] = sources
        return _flash_payload()

    monkeypatch.setattr(news_service, "flash_news", fake_flash)
    payload = await _run("get_news_flash", {"limit": 10, "keyword": "茅台"}, ctx)
    assert payload["ok"] is True, payload
    result = payload["result"]
    assert captured["limit"] == 10
    assert result["returned"] == 1
    assert result["items"][0]["title"] == "贵州茅台发布公告"
    assert result["items"][0]["symbols"][0]["symbol"] == "600519"
    assert result["sources"][1]["ok"] is False
    assert "timeout" in result["sources"][1]["error"]


@pytest.mark.asyncio
async def test_news_flash_free_limit_is_capped(monkeypatch, ctx) -> None:
    captured: dict[str, Any] = {}

    def fake_flash(limit: int, sources=None):
        captured["limit"] = limit
        return _flash_payload()

    monkeypatch.setattr(news_service, "flash_news", fake_flash)
    ctx.user = {"id": 2, "role": "free"}
    payload = await _run("get_news_flash", {"limit": 120}, ctx)
    assert payload["ok"] is True
    assert captured["limit"] == 30


@pytest.mark.asyncio
async def test_stock_news_and_announcements(monkeypatch, ctx) -> None:
    monkeypatch.setattr(news_service, "stock_news", lambda symbol, limit: _flash_payload())
    monkeypatch.setattr(news_service, "announcements", lambda symbol, limit: _announcement_payload())

    stock = await _run("get_stock_news", {"symbol": "600519.SH", "limit": 5}, ctx)
    assert stock["ok"] is True, stock
    assert stock["result"]["symbol"] == "600519"
    assert stock["result"]["name"] == "贵州茅台"
    assert stock["result"]["returned"] == 2

    ann = await _run("get_announcements", {"symbol": "600519.SH", "limit": 5}, ctx)
    assert ann["ok"] is True, ann
    assert ann["result"]["returned"] == 1
    assert ann["result"]["items"][0]["kind"] == "announcement"


@pytest.mark.asyncio
async def test_announcement_impact_links_industry(monkeypatch, ctx) -> None:
    monkeypatch.setattr(news_service, "announcements", lambda symbol, limit: _announcement_payload())

    def fake_lifecycle(data_dir, kind, **kwargs):
        assert kwargs["source"] == "ths"
        return {
            "date": date(2026, 12, 14),
            "rows": [
                {
                    "sector": "酿酒行业",
                    "stage": "accel",
                    "stage_label": "加速",
                    "days_in_stage": 3,
                    "metrics": {"r5": 4.2, "vol_ratio": 1.3, "limit_ups": 2, "count": 3},
                    "events": [{"date": date(2026, 12, 11), "label": "放量突破"}],
                }
            ],
        }

    monkeypatch.setattr(sector_lifecycle, "compute_lifecycle", fake_lifecycle)
    payload = await _run("get_announcement_impact", {"symbol": "600519.SH", "limit": 5}, ctx)
    assert payload["ok"] is True, payload
    result = payload["result"]
    assert result["symbol"] == "600519.SH"
    assert result["name"] == "贵州茅台"
    assert result["industry"]["name"] == "酿酒行业"
    assert result["industry"]["member_count"] == 3
    assert "五粮液" in result["industry"]["peers"]
    assert result["sector"]["stage_label"] == "加速"
    assert result["industry_as_of"] == "2026-12-14"
    assert result["sector"]["events"][0]["date"] == "2026-12-11"
    # SSE 工具结果必须可 JSON 序列化；此前 polars 的 date 会在这里炸掉整轮回答。
    json.dumps(result, ensure_ascii=False)
    assert result["announcements"]["returned"] == 1


def test_news_capabilities() -> None:
    user_free = {"id": 2, "role": "free"}
    user_pro = {"id": 3, "role": "pro"}
    for tool in ("get_news_flash", "get_stock_news", "get_announcements"):
        allowed, _ = roles.check_tool_allowed(tool, user_free)
        assert allowed is True
    allowed, reason = roles.check_tool_allowed("get_announcement_impact", user_free)
    assert allowed is False
    assert "cross_domain" in reason
    allowed, _ = roles.check_tool_allowed("get_announcement_impact", user_pro)
    assert allowed is True


def test_news_tools_registered() -> None:
    names = {s["function"]["name"] for s in assistant_tools.build_tool_schemas()}
    assert {
        "get_news_flash",
        "get_stock_news",
        "get_announcements",
        "get_announcement_impact",
    }.issubset(names)
