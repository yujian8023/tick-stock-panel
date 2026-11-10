"""配额守卫（P1-4 免费版 AI 配额全链路核对）。

吃算力的入口（AI 助手对话 / 大盘复盘 / 个股分析 / 回测 / 因子回测 / 因子挖掘）
统一在此检查并消耗配额；未登录（面板密码会话兜底）或管理员不限制。
超出配额抛 429，前端按错误提示引导升级。
"""
from __future__ import annotations

from fastapi import HTTPException, Request

from app.services import user_store


def require_quota(request: Request, kind: str) -> None:
    """检查并消耗一次配额。kind: ai_daily | backtest_monthly。

    - 未注入用户（旧面板密码会话 / 未登录兜底）→ 放行，保持原有单机行为
    - 管理员 → 放行（配额 -1）
    - free / pro → 消耗一次；超出抛 429
    """
    user = getattr(request.state, "user", None)
    if user is None:
        return
    ok, reason = user_store.consume_quota(user, kind)
    if not ok:
        raise HTTPException(status_code=429, detail=reason)
