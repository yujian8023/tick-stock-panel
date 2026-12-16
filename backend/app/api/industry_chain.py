"""产业链研究 API（P0：具身智能看板）。

路由前缀 ``/api/industry-chain``，受全局 auth_middleware 保护，无需额外依赖。

端点：
  GET /api/industry-chain/{chain_id}/board             看板：环节、证据分布、环节行情聚合
  GET /api/industry-chain/{chain_id}/companies         公司池：筛选/排序/分页
  GET /api/industry-chain/{chain_id}/company/{symbol}  单只标的：所属环节与行情
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request

from app.services import industry_chain as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/industry-chain", tags=["industry-chain"])

_SUPPORTED = {service.CHAIN_ID}


def _repo(request: Request):
    repo = getattr(request.app.state, "repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail="数据层未就绪")
    return repo


def _data_dir(request: Request):
    store = getattr(request.app.state, "datastore", None)
    return getattr(store, "data_dir", None)


def _check_chain(chain_id: str) -> str:
    if chain_id not in _SUPPORTED:
        raise HTTPException(status_code=404, detail=f"不支持的产业链: {chain_id}")
    return chain_id


@router.get("/{chain_id}/board")
def get_board(chain_id: str, request: Request):
    """看板数据；环节统计只含本地有行情的 A 股，海外/未上市仅作参考。"""
    _check_chain(chain_id)
    try:
        return service.build_board(_repo(request), _data_dir(request))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{chain_id}/companies")
def get_companies(
    chain_id: str,
    request: Request,
    node_id: str | None = Query(None, max_length=32, description="环节 id，如 up/reducer"),
    tier: str | None = Query(None, pattern="^(up|mid|down)$"),
    evidence: str | None = Query(None, pattern="^(solid|pending|concept|reference)$"),
    role: str | None = Query(None, pattern="^(leader|member|related|reference)$"),
    q: str = Query("", max_length=32, description="代码/名称模糊搜索"),
    sort: str = Query("pct_chg", max_length=16),
    order: str = Query("desc", pattern="^(desc|asc)$"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
):
    """公司池列表。无行情标的（海外/未上市）市值类字段为空，排序时固定靠后。"""
    _check_chain(chain_id)
    return service.list_companies(
        _repo(request),
        _data_dir(request),
        node_id=node_id,
        tier=tier,
        evidence=evidence,
        role=role,
        q=q,
        sort=sort,
        order=order,
        page=page,
        size=size,
    )


@router.get("/{chain_id}/company/{symbol}")
def get_company(chain_id: str, symbol: str, request: Request):
    """单只标的详情；一家公司可同时挂在多个环节（related 关系）。"""
    _check_chain(chain_id)
    payload = service.get_company(_repo(request), symbol, _data_dir(request))
    if payload is None:
        raise HTTPException(status_code=404, detail=f"该产业链中没有 {symbol}")
    return payload
