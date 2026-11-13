"""竞价异动策略 API — 策略 CRUD + 账号选用(扫描 / 风向标)。

权限:
- 策略自身的增删改需登录(策略归账号私有, 系统内置只读);
- 读取扫描/风向标结果保持原有开放度: 未登录时按系统内置策略返回。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.services import auction_strategy

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auction", tags=["auction-strategy"])


def _current_user(request: Request) -> dict | None:
    return getattr(request.state, "user", None)


def _require_user(request: Request) -> dict:
    user = _current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    return user


class StrategyPayload(BaseModel):
    name: str = Field(..., description="策略名称")
    description: str = Field("", description="一句话说明")
    rules: dict[str, Any] = Field(default_factory=dict, description="条件字典")


class StrategyPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    rules: dict[str, Any] | None = None


class PrefsPayload(BaseModel):
    scan_strategy_id: int | None = Field(None, description="全市场竞价扫描使用的策略 id, 0=系统默认")
    windvane_strategy_id: int | None = Field(None, description="盘前风向标数据源, null=同花顺原生名单")


@router.get("/strategies")
def list_strategies(request: Request):
    """当前账号可见的策略(系统内置 + 自建)。"""
    user = _current_user(request)
    uid = int(user["id"]) if user else 0
    items = auction_strategy.list_strategies(uid)
    return {
        "items": items,
        "defaults": auction_strategy.BUILTIN_RULES,
        "boards": auction_strategy.BOARD_LABELS,
    }


@router.post("/strategies", status_code=201)
def create_strategy(request: Request, payload: StrategyPayload):
    user = _require_user(request)
    try:
        item = auction_strategy.create_strategy(
            int(user["id"]), payload.name, payload.description, payload.rules
        )
    except auction_strategy.StrategyError as e:
        raise HTTPException(400, str(e))
    return item


@router.put("/strategies/{strategy_id}")
def update_strategy(request: Request, strategy_id: int, payload: StrategyPatch):
    user = _require_user(request)
    try:
        item = auction_strategy.update_strategy(
            int(user["id"]), strategy_id,
            name=payload.name, description=payload.description, rules=payload.rules,
        )
    except auction_strategy.StrategyError as e:
        raise HTTPException(400, str(e))
    return item


@router.delete("/strategies/{strategy_id}")
def delete_strategy(request: Request, strategy_id: int):
    user = _require_user(request)
    try:
        auction_strategy.delete_strategy(int(user["id"]), strategy_id)
    except auction_strategy.StrategyError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.get("/prefs")
def get_prefs(request: Request):
    """当前账号选用的扫描策略 / 风向标数据源。"""
    user = _current_user(request)
    if user is None:
        return {"scan_strategy_id": 0, "windvane_strategy_id": None}
    return auction_strategy.get_prefs(int(user["id"]))


@router.put("/prefs")
def set_prefs(request: Request, payload: PrefsPayload):
    user = _require_user(request)
    try:
        return auction_strategy.set_prefs(
            int(user["id"]), payload.scan_strategy_id, payload.windvane_strategy_id
        )
    except auction_strategy.StrategyError as e:
        raise HTTPException(400, str(e))
