"""市场指标库 API — 分类目录 / 卡片总览 / 单指标序列。

装配逻辑在 app.services.market_metrics（纯函数），API 层薄壳。
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, HTTPException

from app.services import market_metrics

router = APIRouter(prefix="/api/market-metrics", tags=["market-metrics"])


def _data_dir(request: Request):
    return request.app.state.repo.store.data_dir


@router.get("/catalog")
def catalog():
    """分类与指标元数据（不含数值）。"""
    return market_metrics.build_catalog()


@router.get("/overview")
def overview(request: Request):
    """卡片墙数据：每指标最新值、分位、信号、迷你走势 + 逃顶抄底共振读数。"""
    return market_metrics.build_overview(_data_dir(request))


@router.get("/topbot-history")
def topbot_history(
    request: Request,
    days: Annotated[int, Query(ge=30, le=1250, description="最近交易日数量")] = 250,
):
    """顶底命中的逐日原料：各指标滚动分位 + 分项原始值，供前端画历史击中标记。"""
    return market_metrics.build_topbot_history(_data_dir(request), days)


@router.get("/series")
def series(
    request: Request,
    metric: Annotated[str, Query(description="指标 key，见 /catalog")],
    start: Annotated[str | None, Query(description="起始日期 YYYY-MM-DD")] = None,
    end: Annotated[str | None, Query(description="结束日期 YYYY-MM-DD")] = None,
):
    """单指标历史序列与统计（展开详情用）。"""
    if metric not in market_metrics.METRIC_MAP:
        raise HTTPException(status_code=404, detail=f"未知指标: {metric}")
    return market_metrics.build_series(_data_dir(request), metric, start, end)
