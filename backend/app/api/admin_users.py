"""管理员用户管理 API — 仅 admin 角色可访问。

端点:
  GET  /api/admin/users                    — 用户列表
  PATCH /api/admin/users/{user_id}         — 修改角色 / 封禁解封
  POST /api/admin/users/{user_id}/grant-pro — 开通专业版（指定天数）

权限:
  所有端点要求当前用户角色为 admin，否则 403。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.services import user_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])


def require_admin(request: Request) -> dict:
    """依赖：校验当前用户为管理员。"""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    if user_store.effective_role(user) != user_store.ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="无管理员权限")
    return user


def require_login(request: Request) -> dict:
    """依赖：校验当前已登录（任意角色）。"""
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    return user


class UpdateUserRequest(BaseModel):
    role: str | None = Field(None, description="目标角色: admin / pro / free")
    is_active: bool | None = Field(None, description="封禁(false) / 解封(true)")


class GrantProRequest(BaseModel):
    days: int = Field(..., ge=1, le=3650, description="开通天数（到期日顺延）")


@router.get("/users")
def list_users(_: dict = Depends(require_admin)) -> dict:
    return {"users": [user_store.public_user(u) for u in user_store.list_users()]}


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UpdateUserRequest, _: dict = Depends(require_admin)) -> dict:
    if body.role is None and body.is_active is None:
        raise HTTPException(status_code=422, detail="至少提供一个变更字段 (role / is_active)")
    try:
        user = user_store.update_user(user_id, role=body.role, is_active=body.is_active)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"user": user_store.public_user(user)}


@router.post("/users/{user_id}/grant-pro")
def grant_pro(user_id: int, body: GrantProRequest, _: dict = Depends(require_admin)) -> dict:
    user = user_store.grant_pro(user_id, body.days)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"user": user_store.public_user(user)}


class QuotaDefaultsRequest(BaseModel):
    role: str = Field(..., description="角色: free / pro")
    ai_daily: int = Field(..., ge=-1, description="AI 每日额度, -1 表示不限")
    backtest_monthly: int = Field(..., ge=-1, description="回测每月额度, -1 表示不限")


@router.get("/quota-defaults")
def get_quota_defaults(_: dict = Depends(require_admin)) -> dict:
    """读取各角色的配额默认额度（管理员后台可调）。"""
    return {"defaults": user_store.get_quota_defaults()}


@router.put("/quota-defaults")
def set_quota_defaults(body: QuotaDefaultsRequest, _: dict = Depends(require_admin)) -> dict:
    """调整某角色的配额默认额度。

    同时改写该角色所有存量账号的行级上限（users.*_limit），改完立即生效。
    """
    try:
        defaults = user_store.set_quota_defaults(body.role, body.ai_daily, body.backtest_monthly)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"ok": True, "defaults": defaults}


@router.get("/ops/summary")
def ops_summary(_: dict = Depends(require_admin)) -> dict:
    """管理员运营看板聚合数据（P2-1）。

    指标均从 users / sessions 表派生, 无需新采集:
      总用户 / 新增(日周月) / 角色分布 / 专业版转化率(pro 占比)
      7 日活跃(近 7 天登录去重) / 配额消耗总量 / 30 天内到期预警
    """
    import time

    now = time.time()
    day = 86400
    users = user_store.list_users()

    total = len(users)
    role_counts = {"admin": 0, "pro": 0, "free": 0}
    quota_ai_used = quota_ai_limit = 0
    quota_bt_used = quota_bt_limit = 0
    expiring: list[dict] = []
    new_today = new_week = new_month = 0
    for u in users:
        r = user_store.effective_role(u)
        role_counts[r] = role_counts.get(r, 0) + 1
        created = u.get("created_at") or 0
        if created:
            age = now - created
            if age <= day:
                new_today += 1
            if age <= 7 * day:
                new_week += 1
            if age <= 30 * day:
                new_month += 1
        # 配额消耗 (admin -1 按 0 计)
        ai_used = u.get("ai_daily_used") or 0
        ai_lim = u.get("ai_daily_limit") or 0
        bt_used = u.get("backtest_monthly_used") or 0
        bt_lim = u.get("backtest_monthly_limit") or 0
        if ai_used > 0:
            quota_ai_used += ai_used
        if ai_lim > 0:
            quota_ai_limit += ai_lim
        if bt_used > 0:
            quota_bt_used += bt_used
        if bt_lim > 0:
            quota_bt_limit += bt_lim
        # 30 天内到期预警 (pro 且未过期)
        exp = u.get("subscription_expires_at")
        if exp and exp > now and exp <= now + 30 * day:
            expiring.append(
                {"id": u["id"], "email": u["email"], "expires_at": exp}
            )
    expiring.sort(key=lambda x: x["expires_at"])

    pro = role_counts.get("pro", 0)
    free = role_counts.get("free", 0)
    paid_base = pro + free
    return {
        "total_users": total,
        "new_users": {"today": new_today, "week": new_week, "month": new_month},
        "role_counts": role_counts,
        "pro_ratio": round(pro / paid_base, 4) if paid_base else 0.0,
        "active_7d": user_store.count_active_users(7),
        "quota_usage": {
            "ai_daily_used": quota_ai_used,
            "ai_daily_limit": quota_ai_limit,
            "backtest_monthly_used": quota_bt_used,
            "backtest_monthly_limit": quota_bt_limit,
        },
        "expiring_30d": expiring,
    }


# ── 邀请码（内测注册闸门，一码一人）────────────────────────────
class CreateInviteCodesRequest(BaseModel):
    count: int = Field(5, ge=1, le=200, description="生成数量")
    note: str = Field("", max_length=120, description="备注，例如发给谁")
    max_uses: int = Field(1, ge=0, le=100, description="每个码可用次数：1=一码一人，0=不限次")


class UpdateInviteCodeRequest(BaseModel):
    disabled: bool = Field(True, description="true=停用，false=恢复")


def _legacy_invite_code() -> str | None:
    """旧共享母码（环境变量或 data/register_invite_code.txt），多人可用。"""
    from app.api.accounts import _required_invite_code

    code = _required_invite_code()
    return code or None


@router.get("/invite-codes")
def list_invite_codes(_: dict = Depends(require_admin)) -> dict:
    return {
        "codes": user_store.list_invite_codes(),
        "stats": user_store.invite_code_stats(),
        "legacy_code": _legacy_invite_code(),
    }


@router.post("/invite-codes", status_code=201)
def create_invite_codes(body: CreateInviteCodesRequest, admin: dict = Depends(require_admin)) -> dict:
    created = user_store.create_invite_codes(
        count=body.count, note=body.note, max_uses=body.max_uses,
        created_by=str(admin.get("email") or ""),
    )
    return {"codes": created, "stats": user_store.invite_code_stats()}


@router.patch("/invite-codes/{code_id}")
def update_invite_code(code_id: int, body: UpdateInviteCodeRequest,
                       _: dict = Depends(require_admin)) -> dict:
    if not user_store.set_invite_code_disabled(code_id, body.disabled):
        raise HTTPException(status_code=404, detail="邀请码不存在")
    return {"ok": True, "stats": user_store.invite_code_stats()}


@router.delete("/invite-codes/legacy")
def disable_legacy_invite_code(_: dict = Depends(require_admin)) -> dict:
    """停用共享母码：删除 data/register_invite_code.txt。

    若母码来自环境变量 REGISTER_INVITE_CODE，需改部署环境后重启才能彻底失效。
    """
    import os

    from app.config import settings

    path = settings.data_dir / "register_invite_code.txt"
    removed = False
    if path.exists():
        try:
            path.unlink()
            removed = True
        except OSError as e:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"删除共享码文件失败: {e}")
    env_configured = bool((os.environ.get("REGISTER_INVITE_CODE") or "").strip())
    return {"ok": True, "removed_file": removed, "env_configured": env_configured}
