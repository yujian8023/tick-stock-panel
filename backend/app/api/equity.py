"""股权关联 API — 个股关联、集团列表、覆盖统计、管理员重建。

数据来自 `data/equity/graph.sqlite`（P1 构建），读接口沿用财务数据的门控口径：
股权关系由 F10 十大股东/实控人派生，与 `/api/financials/*` 同权限。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.admin_users import require_admin
from app.api.financials import _require_financial
from app.services import equity_graph

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/equity", tags=["equity"])


def _data_dir(request: Request) -> Path:
    return request.app.state.repo.store.data_dir


@router.get("/linkage")
def get_linkage(
    request: Request,
    symbol: str,
    limit: int = Query(30, ge=5, le=200),
):
    """个股股权关联：实控人、关联股票（含证据与权重）、十大股东明细。"""
    _require_financial(request.app.state.capabilities)
    if "." not in symbol:
        raise HTTPException(400, "symbol 需带交易所后缀, 如 600519.SH")
    out = equity_graph.query_symbol(_data_dir(request), symbol, limit=limit)
    if not out.get("ok"):
        raise HTTPException(503, out.get("reason") or "股权图谱不可用")
    if not out["controller"] and not out["peers"]:
        # 图谱里没有这只：可能是指数/ETF，或该股无实控人且无共同产业股东
        raise HTTPException(404, f"{symbol} 无股权关联数据")
    return out


@router.get("/groups")
def get_groups(
    request: Request,
    q: str = "",
    min_members: int = Query(2, ge=2, le=500),
    limit: int = Query(50, ge=1, le=200),
):
    """实控人集团列表（按成员数倒序），支持按实控人名称搜索。"""
    _require_financial(request.app.state.capabilities)
    out = equity_graph.query_groups(
        _data_dir(request), min_members=min_members, limit=limit, q=q.strip()
    )
    if not out.get("ok"):
        raise HTTPException(503, out.get("reason") or "股权图谱不可用")
    return out


@router.get("/stats")
def get_stats(request: Request):
    """覆盖统计：报告期、边数、分层、有实控人/有关联的标的数。"""
    _require_financial(request.app.state.capabilities)
    out = equity_graph.graph_stats(_data_dir(request))
    if not out.get("ok"):
        raise HTTPException(503, out.get("reason") or "股权图谱不可用")
    return out


@router.post("/rebuild")
def rebuild(request: Request, period: str | None = None, _: dict = Depends(require_admin)):
    """管理员重建图谱（实控人快照缺失时先跑 CLI --sync-controllers）。"""
    data_dir = _data_dir(request)
    if period and period not in ("", None):
        try:
            from datetime import date

            date.fromisoformat(period)
        except ValueError:
            raise HTTPException(400, "period 需为 YYYY-MM-DD")
    result = equity_graph.build_graph(data_dir, period=period or None)
    if not result.get("ok"):
        raise HTTPException(503, result.get("reason") or "重建失败")
    return result
