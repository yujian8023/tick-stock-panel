"""概念 / 行业生命周期 API（P0-2）— 薄层，计算在 services/sector_lifecycle。"""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from app.services import sector_lifecycle

router = APIRouter(prefix="/api/sector-lifecycle", tags=["sector-lifecycle"])

Stage = Literal["seed", "ignite", "accel", "climax", "ebb"]


@router.get("")
def get_sector_lifecycle(
    request: Request,
    kind: Literal["concept", "industry"] = Query("concept", description="板块维度: 概念/行业"),
    as_of: date | None = Query(None, description="截止交易日, 缺省最新"),
    lookback: int = Query(60, ge=30, le=250, description="回看交易日数 (MA20/量比/累计涨幅都在窗口内算)"),
    event_days: int = Query(20, ge=5, le=40, description="事件时间线保留天数"),
    stage: Stage | None = Query(None, description="按阶段过滤: seed/ignite/accel/climax/ebb"),
    source: Literal["ths", "em"] | None = Query(
        None, description="行业数据源: ths=同花顺预设(49) / em=东财(129); 概念忽略"
    ),
):
    """板块生命周期阶段列表：阶段、近 3/5 日累计涨幅、量比、涨停家数、事件时间线。

    板块日线由当日成分股等权合成（成分取静态快照，不回溯历史成分），
    纯统计，不构成投资建议。
    """
    repo = getattr(request.app.state, "repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail="数据仓库未就绪")

    try:
        data = sector_lifecycle.compute_lifecycle(
            repo.store.data_dir, kind, as_of, lookback, event_days, source,
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"计算生命周期失败: {e}") from e

    rows = data["rows"]
    if stage:
        rows = [r for r in rows if r["stage"] == stage]
    return {**data, "rows": rows, "total": len(rows)}
