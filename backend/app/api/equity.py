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
    layers: str = Query("", description="逗号分隔的关系层，如 controller,soe_group；空=全部"),
    min_weight: float = Query(0.0, ge=0, le=1, description="最小关联度，0.6=只看强关联"),
    include_fin: bool = Query(False, description="强关联筛选下仍保留资管/创投低置信线索"),
):
    """个股股权关联：实控人、关联股票（含证据与权重）、十大股东明细。

    layers / min_weight 在 limit 之前生效，筛选后为空也不算「无数据」。
    """
    _require_financial(request.app.state.capabilities)
    if "." not in symbol:
        raise HTTPException(400, "symbol 需带交易所后缀, 如 600519.SH")
    layer_set = {s.strip() for s in layers.split(",") if s.strip()}
    unknown = layer_set - set(equity_graph.LAYER_KEYS)
    if unknown:
        raise HTTPException(400, f"未知关系层: {','.join(sorted(unknown))}")
    out = equity_graph.query_symbol(
        _data_dir(request),
        symbol,
        limit=limit,
        layers=layer_set or None,
        min_weight=min_weight,
        include_fin=include_fin,
    )
    if not out.get("ok"):
        raise HTTPException(503, out.get("reason") or "股权图谱不可用")
    if not out["controller"] and not out.get("peer_total_all"):
        # 图谱里没有这只：可能是指数/ETF，或该股无实控人且无共同产业股东
        raise HTTPException(404, f"{symbol} 无股权关联数据")
    return out


@router.get("/holder")
def get_holder(
    request: Request,
    key: str = Query("", description="holder_node.node_key，如 industrial:中国广核集团有限公司"),
    name: str = Query("", description="股东展示名；无 key 时按名称精确匹配"),
    limit: int = Query(200, ge=1, le=1000),
):
    """股东板块：身份画像 + 名下 A 股持仓（双榜按每只取最高比例）。"""
    _require_financial(request.app.state.capabilities)
    out = equity_graph.query_holder(
        _data_dir(request), key=key.strip() or None, name=name.strip() or None, limit=limit
    )
    if not out.get("ok"):
        reason = out.get("reason") or "查询失败"
        raise HTTPException(404 if reason == "未找到该股东" else 503, reason)
    return out


@router.get("/holder-path")
def get_holder_path(
    request: Request,
    symbol: str,
    key: str = Query("", description="holder_node.node_key"),
    name: str = Query("", description="股东展示名；无 key 时按名称精确匹配"),
    limit: int = Query(80, ge=2, le=500),
):
    """一条共同股东关系的路径：本股 ← 股东 → 名下其他股票（标同步进出、持期、是否已退出）。"""
    _require_financial(request.app.state.capabilities)
    if "." not in symbol:
        raise HTTPException(400, "symbol 需带交易所后缀, 如 600519.SH")
    out = equity_graph.query_holder_path(
        _data_dir(request), symbol, key=key.strip() or None, name=name.strip() or None, limit=limit
    )
    if not out.get("ok"):
        reason = out.get("reason") or "查询失败"
        raise HTTPException(404 if reason == "未找到该股东" else 503, reason)
    return out


@router.get("/holders")
def search_holders(
    request: Request,
    q: str = Query("", description="股东名关键词"),
    limit: int = Query(20, ge=1, le=100),
):
    """股东节点搜索（十大股东口径），按覆盖股票数倒序。"""
    _require_financial(request.app.state.capabilities)
    out = equity_graph.search_holders(_data_dir(request), q=q, limit=limit)
    if not out.get("ok"):
        raise HTTPException(503, out.get("reason") or "股权图谱不可用")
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


@router.get("/symbols")
def get_symbols(request: Request):
    """图谱可读标的清单：空态热门卡只展示这些股票，避免点进去 404。"""
    _require_financial(request.app.state.capabilities)
    out = equity_graph.list_symbols(_data_dir(request))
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
