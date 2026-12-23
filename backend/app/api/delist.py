"""退市监控 API。

读接口沿用财务数据门控：退市判定依赖财报，和 ``/api/financials/*`` 同权限。
快照由 ``services.delist_monitor.build_snapshot`` 生成，管理员可手动重建。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.admin_users import require_admin
from app.api.financials import _require_financial
from app.services import delist_backtest, delist_monitor

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/delist", tags=["delist"])

_LEVELS = {"all", "flagged", "triggered", "high", "watch", "observe", "none"}
_STATUSES = {"normal", "delisting", "all"}
_NEAR = {"price", "mv"}
_BOARDS = {"main", "gem", "star", "bj"}
_SORTS = {"risk", "price_gap", "mv_gap", "price_days", "mv_days", "mv", "revenue", "name"}


def _data_dir(request: Request) -> Path:
    return request.app.state.repo.store.data_dir


@router.get("/summary")
def get_summary(request: Request):
    """顶部卡片：各等级数量、1 元/市值临界数量、数据截止。"""
    _require_financial(request.app.state.capabilities)
    out = delist_monitor.summary(_data_dir(request))
    if not out.get("ok"):
        raise HTTPException(503, out.get("reason") or "退市快照不可用")
    return out


@router.get("/monitor")
def get_monitor(
    request: Request,
    level: str = Query("flagged", description="all/flagged/triggered/high/watch/observe/none"),
    status: str = Query("normal", description="normal/delisting/all；默认只看正常交易"),
    near: str = Query("", description="price/mv；1 元/市值临界筛选"),
    board: str = Query("", description="main/gem/star/bj；空=全部"),
    rule: str = Query("", description="规则 ID，如 T01/F01"),
    st: bool | None = Query(None, description="只看 ST / 非 ST"),
    q: str = Query("", description="代码或名称关键词"),
    sort: str = Query("risk"),
    order: str = Query("", pattern="^(asc|desc)?$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    """退市风险列表。默认只返回正常交易、有等级的标的。"""
    _require_financial(request.app.state.capabilities)
    if level not in _LEVELS:
        raise HTTPException(400, f"未知 level: {level}")
    if status not in _STATUSES:
        raise HTTPException(400, f"未知 status: {status}")
    if near and near not in _NEAR:
        raise HTTPException(400, f"未知 near: {near}")
    if board and board not in _BOARDS:
        raise HTTPException(400, f"未知 board: {board}")
    if sort not in _SORTS:
        raise HTTPException(400, f"未知 sort: {sort}")
    out = delist_monitor.query(
        _data_dir(request),
        level=level,
        status=status,
        near=near,
        board=board,
        rule=rule.strip().upper(),
        st=st,
        q=q.strip(),
        sort=sort,
        order=order,
        page=page,
        page_size=page_size,
    )
    if not out.get("ok"):
        raise HTTPException(503, out.get("reason") or "退市快照不可用")
    return out


@router.get("/detail")
def get_detail(request: Request, symbol: str):
    """单只规则清单、120 日价格/市值序列、最近 8 期财务。"""
    _require_financial(request.app.state.capabilities)
    if "." not in symbol:
        raise HTTPException(400, "symbol 需带交易所后缀, 如 600519.SH")
    out = delist_monitor.detail(_data_dir(request), symbol.strip().upper())
    if not out.get("ok"):
        raise HTTPException(404, out.get("reason") or "未找到该标的")
    return out


@router.get("/history")
def get_history(
    request: Request,
    symbol: str,
    days: int = Query(120, ge=20, le=250),
):
    _require_financial(request.app.state.capabilities)
    if "." not in symbol:
        raise HTTPException(400, "symbol 需带交易所后缀, 如 600519.SH")
    out = delist_monitor.history(_data_dir(request), symbol.strip().upper(), days)
    if not out.get("ok"):
        raise HTTPException(404, out.get("reason") or "未找到该标的")
    return out


@router.get("/cases")
def get_cases(
    request: Request,
    year: int | None = Query(None, ge=1990, le=2100),
    board: str = Query("", description="main/gem/star/bj；空=全部"),
):
    """已退市案例库（universe_delisted.parquet）。"""
    _require_financial(request.app.state.capabilities)
    if board and board not in _BOARDS:
        raise HTTPException(400, f"未知 board: {board}")
    return delist_monitor.cases(_data_dir(request), year=year, board=board)


@router.get("/backtest")
def get_backtest(request: Request):
    """P3-1 回测结果（缓存 JSON；逐只样本不返回）。"""
    _require_financial(request.app.state.capabilities)
    out = delist_backtest.load_backtest(_data_dir(request))
    if not out.get("ok"):
        raise HTTPException(404, out.get("reason") or "回测结果不可用")
    return delist_backtest.summary_only(out)


@router.post("/backtest/rebuild")
def rebuild_backtest(
    request: Request,
    since_year: int = Query(2024, ge=2001, le=2100),
    _: dict = Depends(require_admin),
):
    """管理员重跑价格路径回测。只读结果请走 GET /backtest。"""
    out = delist_backtest.build_backtest(_data_dir(request), since_year=since_year)
    if not out.get("ok"):
        raise HTTPException(503, out.get("reason") or "回测失败")
    return delist_backtest.summary_only(out)


@router.post("/rebuild")
def rebuild(request: Request, _: dict = Depends(require_admin)):
    """管理员重建退市快照。"""
    result = delist_monitor.build_snapshot(_data_dir(request))
    if not result.get("ok"):
        raise HTTPException(503, result.get("reason") or "重建失败")
    return result
