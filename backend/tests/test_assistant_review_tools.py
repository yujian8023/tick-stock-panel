"""P1-D 复盘/市场环境工具契约测试。

不依赖真实归档与市场指标文件：归档用桩报告，指标用桩 overview，
验证日期匹配、摘录上限、分类/指标过滤、能力位与 schema 注册。
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.custom.assistant import roles
from app.custom.assistant import tools as assistant_tools
from app.services import market_metrics, market_recap_reports


def _reports() -> list[dict[str, Any]]:
    return [
        {
            "id": "mkr_2",
            "as_of": "2026-12-14",
            "summary": "指数分化，成交额回升",
            "content": "# 复盘\n" + "今天主线是算力和锂电。" * 80,
            "emotion_score": 62,
            "emotion_label": "偏暖",
            "focus": "明天看什么",
            "created_at": "2026-12-14T16:10:00",
        },
        {
            "id": "mkr_1",
            "as_of": "2026-12-11",
            "summary": "缩量整理",
            "content": "# 复盘\n缩量整理。",
            "emotion_score": 45,
            "emotion_label": "震荡",
            "focus": "",
            "created_at": "2026-12-11T16:05:00",
        },
    ]


def _overview() -> dict[str, Any]:
    return {
        "as_of": "2026-12-14",
        "updated_at": "2026-12-14T18:00:00",
        "coverage": {"rows": 3000, "start": "2013-01-04", "end": "2026-12-14"},
        "readout": {"heat": 72, "cold": 28, "level": "warm", "signal": "偏热", "dominant": "hot", "count": 3},
        "categories": [
            {
                "key": "flow",
                "name": "资金与流动性",
                "metrics": [
                    {
                        "key": "tc_top5_share", "name": "前5%成交占比", "value": 46.2,
                        "unit": "%", "digits": 1, "heat": 1, "pct_roll": 88.0,
                        "pct_all": 91.0, "heat_pct": 88.0, "signal": "过热",
                        "signal_level": "hot", "as_of": "2026-12-14",
                        "extras": [{"label": "前1%", "text": "30.1%"}],
                        "variant_values": {"tc_top1_share": 30.1},
                        "spark": [1, 2, 3],
                    },
                    {
                        "key": "amount_yi", "name": "全A成交额", "value": 18800,
                        "unit": "亿", "digits": 0, "heat": 1, "pct_roll": 76.0,
                        "pct_all": 80.0, "heat_pct": 76.0, "signal": "偏热",
                        "signal_level": "warm", "as_of": "2026-12-14",
                        "extras": [], "variant_values": {"amount_ratio250": 1.2},
                        "spark": [1, 2, 3],
                    },
                ],
            },
            {
                "key": "style",
                "name": "风格轮动",
                "metrics": [
                    {
                        "key": "large_small", "name": "大盘/小盘", "value": 0.82,
                        "unit": "", "digits": 3, "heat": 0, "pct_roll": 35.0,
                        "pct_all": 40.0, "heat_pct": None, "signal": "区间中部",
                        "signal_level": "neutral", "as_of": "2026-12-14",
                        "extras": [], "variant_values": {}, "spark": [4, 5, 6],
                    }
                ],
            },
        ],
    }


async def _run(name: str, args: dict[str, Any], ctx: assistant_tools.ToolContext) -> dict[str, Any]:
    return await assistant_tools.execute_assistant_tool(name, args, ctx)


def test_review_latest_and_date_mismatch(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(market_recap_reports, "list_reports", _reports)
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)

    latest = assistant_tools._get_daily_review({"max_chars": 300}, ctx)
    assert latest["found"] is True
    assert latest["as_of"] == "2026-12-14"
    assert latest["emotion_label"] == "偏暖"
    assert latest["truncated"] is True
    assert latest["available_dates"][:2] == ["2026-12-14", "2026-12-11"]

    missing = assistant_tools._get_daily_review({"as_of": "2026-12-10"}, ctx)
    assert missing["found"] is False
    assert missing["as_of"] == "2026-12-10"
    assert missing["available_dates"][0] == "2026-12-14"


def test_review_empty_archive(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(market_recap_reports, "list_reports", lambda: [])
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    result = assistant_tools._get_daily_review({}, ctx)
    assert result["found"] is False
    assert result["available_dates"] == []


def test_market_indicators_filter_and_no_spark(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(market_metrics, "build_overview", lambda _dir: _overview())
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)

    all_rows = assistant_tools._get_market_indicators({}, ctx)
    assert all_rows["readout"]["signal"] == "偏热"
    assert all_rows["count"] == 3
    assert all(a["key"] != "spark" for a in all_rows["rows"])
    assert "spark" not in all_rows["rows"][0]

    only_flow = assistant_tools._get_market_indicators({"category": "flow"}, ctx)
    assert {r["key"] for r in only_flow["rows"]} == {"tc_top5_share", "amount_yi"}

    one = assistant_tools._get_market_indicators({"metric": "前5%成交占比"}, ctx)
    assert one["count"] == 1
    assert one["rows"][0]["key"] == "tc_top5_share"
    json.dumps(one, ensure_ascii=False)


def test_market_indicators_empty(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(market_metrics, "build_overview", lambda _dir: {
        "as_of": None, "updated_at": None, "categories": [], "readout": None, "coverage": None,
    })
    ctx = assistant_tools.ToolContext.build(data_dir=tmp_path)
    result = assistant_tools._get_market_indicators({}, ctx)
    assert result["count"] == 0
    assert result["as_of"] is None


@pytest.mark.asyncio
async def test_capabilities_and_schemas(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(market_recap_reports, "list_reports", _reports)
    monkeypatch.setattr(market_metrics, "build_overview", lambda _dir: _overview())
    ctx = assistant_tools.ToolContext.build(
        data_dir=tmp_path, user={"id": 1, "role": "free"},
    )

    assert roles.TOOL_CAPABILITIES["get_daily_review"] == roles.CAP_MARKET_READ
    assert roles.TOOL_CAPABILITIES["get_market_indicators"] == roles.CAP_MARKET_READ

    review = await _run("get_daily_review", {}, ctx)
    metrics = await _run("get_market_indicators", {"limit": 2}, ctx)
    assert review["ok"] is True and metrics["ok"] is True

    names = {s["function"]["name"] for s in assistant_tools.build_tool_schemas()}
    assert {"get_daily_review", "get_market_indicators"} <= names
