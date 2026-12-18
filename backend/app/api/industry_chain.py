"""产业链研究 API（多链：链库 / 看板 / 公司池 / 口径审计）。

路由前缀 ``/api/industry-chain``，受全局 auth_middleware 保护，无需额外依赖。

端点：
  GET /api/industry-chain/chains                       链库：扫描主数据目录，返回每条链的卡片
  GET /api/industry-chain/{chain_id}/board             看板：环节、多视图、证据分布、环节行情聚合
  GET /api/industry-chain/{chain_id}/companies         公司池：筛选/排序/分页
  GET /api/industry-chain/{chain_id}/company/{symbol}  单只标的：所属环节与行情
  GET /api/industry-chain/{chain_id}/audit             口径审计：待补主营/无行情/概念级/披露过期
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request

from app.services import industry_chain as service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/industry-chain", tags=["industry-chain"])



def _repo(request: Request):
    repo = getattr(request.app.state, "repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail="数据层未就绪")
    return repo


def _data_dir(request: Request):
    store = getattr(request.app.state, "datastore", None)
    return getattr(store, "data_dir", None)


def _check_chain(chain_id: str, request: Request) -> str:
    """链是否存在以主数据文件为准：镜像内配置 + 数据卷覆盖。"""
    if not service.CHAIN_ID_PATTERN.match(chain_id or ""):
        raise HTTPException(status_code=404, detail=f"非法的产业链标识: {chain_id}")
    if not service.chain_path(_data_dir(request), chain_id).exists():
        raise HTTPException(status_code=404, detail=f"未接入的产业链: {chain_id}")
    return chain_id


@router.get("/chains")
def get_chains(request: Request):
    """链库：只读主数据文件，前端据此渲染链卡片与状态。"""
    return {"items": service.available_chains(_data_dir(request))}


@router.get("/{chain_id}/board")
def get_board(chain_id: str, request: Request):
    """看板数据；环节统计只含本地有行情的 A 股，海外/未上市仅作参考。"""
    _check_chain(chain_id, request)
    try:
        return service.build_board(_repo(request), _data_dir(request), chain_id=chain_id)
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
    group: str = Query("node", pattern="^(node|symbol)$", description="node=标的×环节一行；symbol=按标的合并多环节"),
    include_reference: bool = Query(True, description="是否包含海外/未上市的参考级标的"),
):
    """公司池列表。无行情标的（海外/未上市）市值类字段为空，排序时固定靠后。"""
    _check_chain(chain_id, request)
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
        group=group,
        chain_id=chain_id,
        include_reference=include_reference,
    )


@router.get("/{chain_id}/company/{symbol}")
def get_company(chain_id: str, symbol: str, request: Request):
    """单只标的详情；一家公司可同时挂在多个环节（related 关系）。"""
    _check_chain(chain_id, request)
    payload = service.get_company(_repo(request), symbol, _data_dir(request), chain_id=chain_id)
    if payload is None:
        raise HTTPException(status_code=404, detail=f"该产业链中没有 {symbol}")
    return payload


@router.get("/{chain_id}/audit")
def get_audit(chain_id: str, request: Request):
    """口径审计：把证据不足的条目按原因分桶，页面点数字即可下钻到公司池。"""
    _check_chain(chain_id, request)
    return service.build_audit(_data_dir(request), chain_id=chain_id)
