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
from pathlib import Path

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


def _has_user_data(base: Path, name: str) -> bool:
    """判断用户私有目录下某个文件/目录是否有真实内容（空数组/空目录不算）。"""
    p = base / name
    if not p.exists():
        return False
    try:
        if p.is_file():
            return p.stat().st_size > 2
        return any(f.is_file() for f in p.rglob("*"))
    except OSError:
        return False


def _feature_flags(uid: int, data_dir: Path) -> dict[str, bool]:
    base = data_dir / "user_data" / "users" / str(uid)
    return {
        "paper": _has_user_data(base, "paper/accounts"),
        "backtest": _has_user_data(base, "backtest_runs"),
        "monitor": _has_user_data(base, "monitor_rules"),
        "ai": _has_user_data(base, "ai_reports.json") or _has_user_data(base, "ai_stock_reports.json"),
        "custom_signal": _has_user_data(base, "custom_signals"),
    }


@router.get("/ops/summary")
def ops_summary(request: Request, _: dict = Depends(require_admin)) -> dict:
    """管理员运营看板聚合数据。

    口径：
      - 活跃：`users.last_active_at`（中间件按 10 分钟节流刷新），长期保持登录的用户不会被漏算；
      - 每日曲线：注册数按 created_at，登录数按 sessions.created_at 去重（仅用于趋势，不代表活跃口径）；
      - 配额：分母只统计「有额度（limit>0）」的启用用户，无限额(-1)不计入；
      - 邀请码漏斗：仅统计邀请码库（旧共享母码无法追溯来源）。
    """
    import time
    from datetime import datetime

    from app.config import settings

    now = time.time()
    day = 86400
    users = [u for u in user_store.list_users() if u.get("is_active", True)]
    total_all = len(user_store.list_users())

    role_counts = {"admin": 0, "pro": 0, "free": 0}
    quota_ai_used = quota_ai_limit = 0
    quota_bt_used = quota_bt_limit = 0
    quota_users = 0
    new_today = new_week = new_month = 0
    active1 = active7 = active30 = 0
    expiring: list[dict] = []
    overdue: list[dict] = []
    silent: list[dict] = []
    feature = {"paper": 0, "backtest": 0, "monitor": 0, "ai": 0, "custom_signal": 0}

    for u in users:
        role_counts[user_store.effective_role(u)] = role_counts.get(user_store.effective_role(u), 0) + 1
        created = u.get("created_at") or 0
        last = u.get("last_active_at") or 0
        age = now - created if created else 0
        if created:
            if age <= day:
                new_today += 1
            if age <= 7 * day:
                new_week += 1
            if age <= 30 * day:
                new_month += 1
        if last >= now - day:
            active1 += 1
        if last >= now - 7 * day:
            active7 += 1
        if last >= now - 30 * day:
            active30 += 1

        ai_lim = u.get("ai_daily_limit") or 0
        bt_lim = u.get("backtest_monthly_limit") or 0
        if ai_lim > 0:
            quota_ai_used += u.get("ai_daily_used") or 0
            quota_ai_limit += ai_lim
        if bt_lim > 0:
            quota_bt_used += u.get("backtest_monthly_used") or 0
            quota_bt_limit += bt_lim
        if ai_lim > 0 or bt_lim > 0:
            quota_users += 1

        exp = u.get("subscription_expires_at")
        role = user_store.effective_role(u)
        if exp:
            if exp > now and exp <= now + 30 * day:
                expiring.append({"id": u["id"], "email": u["email"], "expires_at": exp})
            elif exp <= now and role == user_store.ROLE_PRO:
                overdue.append({"id": u["id"], "email": u["email"], "expires_at": exp})

        # 沉默：注册满 3 天、近 7 天无活跃
        if created and age >= 3 * day and last < now - 7 * day:
            silent.append({
                "id": u["id"], "email": u["email"], "created_at": created,
                "last_active_at": last,
                "days_since_active": int((now - last) / day) if last else None,
            })

        flags = _feature_flags(int(u["id"]), settings.data_dir)
        for k, v in flags.items():
            if v:
                feature[k] += 1

    expiring.sort(key=lambda x: x["expires_at"])
    overdue.sort(key=lambda x: x["expires_at"])
    silent.sort(key=lambda x: x["created_at"])

    # 邀请码漏斗（仅邀请码库）
    codes = user_store.list_invite_codes()
    stats = user_store.invite_code_stats()
    email_map = {u["email"]: u for u in users}
    used_emails = {x["email"] for c in codes for x in c.get("uses", [])}
    registered = [email_map[e] for e in used_emails if e in email_map]
    activated = [u for u in registered if (u.get("last_active_at") or 0) >= now - 7 * day]
    funnel = {
        "generated": stats["total"],
        "available": stats["available"],
        "used": stats["used"],
        "registered_users": len(registered),
        "activated_7d": len(activated),
    }

    pro = role_counts.get("pro", 0)
    free = role_counts.get("free", 0)
    paid_base = pro + free

    # 行情时效
    latest = None
    try:
        repo = request.app.state.repo
        # 缓存为空时回退 DuckDB（冷启动/盘后管道刚跑完时缓存未必已热）
        latest = repo.enriched_latest_date() or repo._latest_enriched_date_duckdb()
    except Exception:  # noqa: BLE001
        latest = None
    lag = (datetime.now().date() - latest).days if latest else None
    # 交易日滞后（跳过周末，节假日未单独扣除）— 周末的自然日滞后不算异常
    lag_trading = None
    if latest:
        from datetime import timedelta
        lag_trading = 0
        d = latest
        today = datetime.now().date()
        while d < today:
            d += timedelta(days=1)
            if d.weekday() < 5:
                lag_trading += 1

    return {
        "generated_at": now,
        "total_users": total_all,
        "new_users": {"today": new_today, "week": new_week, "month": new_month},
        "role_counts": role_counts,
        "pro_ratio": round(pro / paid_base, 4) if paid_base else 0.0,
        "active": {"d1": active1, "d7": active7, "d30": active30},
        "active_7d": active7,
        "quota_usage": {
            "ai_daily_used": quota_ai_used,
            "ai_daily_limit": quota_ai_limit,
            "backtest_monthly_used": quota_bt_used,
            "backtest_monthly_limit": quota_bt_limit,
            "users_with_quota": quota_users,
        },
        "expiring_30d": expiring,
        "overdue_pro": overdue,
        "silent_users": silent[:50],
        "feature_usage": feature,
        "invite_funnel": funnel,
        "daily": user_store.daily_activity(30),
        "freshness": {
            "latest_bar_date": latest.isoformat() if latest else None,
            "lag_days": lag,
            "lag_trading_days": lag_trading,
        },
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
