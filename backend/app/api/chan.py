"""缠论 API（阶段 3）—— 个股 K 线叠加用的逐日结构序列。

GET /api/chan/series?symbol=600261.SH&days=150&end_date=2026-11-04
→ { symbol, end_date, dates[], fx[{dt,type,price}],
    bi[{a_dt,a_price,b_dt,b_price,direction}], zs[{start,end,zg,zd}],   // 兼容：两段并集
    confirmed{bi,zs}, pending{bi,zs}, confirmed_available, anchor_dt, gap,
    snapshot{...} }

confirmed 来自只增不改的确认库（画实线），pending 是确认锚点之后的进行中结构（画虚线）。
days 为交易日口径。
"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request

from app.indicators import chan as chan_mod

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chan", tags=["chan"])


@router.get("/series")
def chan_series(
    request: Request,
    symbol: str = Query(..., description="标的代码，如 600261.SH"),
    days: int = Query(150, ge=30, le=500, description="识别窗口(交易日)"),
    end_date: str | None = Query(None, description="截止日期 YYYY-MM-DD，默认今天"),
):
    if not chan_mod.available():
        raise HTTPException(status_code=503, detail="缠论模块(czsc)未安装，无法识别")
    end = date.fromisoformat(end_date) if end_date else date.today()
    try:
        data_dir = request.app.state.repo.store.data_dir
    except Exception:  # noqa: BLE001
        data_dir = "/app/data"
    result = chan_mod.series_for_symbol(data_dir, symbol, end, days)
    if result is None:
        raise HTTPException(status_code=404, detail=f"标的 {symbol} 缠论结构数据不足(或代码无效)")
    return result
