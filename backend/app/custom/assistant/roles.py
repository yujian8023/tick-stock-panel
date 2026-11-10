"""AI 助手工具角色过滤 — 普通用户只挂载股票场景工具。

原则（对齐商业规划 §4.1）：
  - 管理员（admin）：全部工具，AI 可操作系统设置与数据运维。
  - 专业版（pro）/ 免费（free）：只保留「复盘 / 个股分析 / 策略 / 行情」等
    股票场景工具；涉及「系统设置 / 股票原始数据变动」的工具一律不挂载，
    且执行层二次校验兜底（防止模型幻觉调用或前端绕过）。

工具分类（骨架名单，随二开演进补充）：
  - SYSTEM_ONLY_TOOLS：仅管理员可用的工具。当前为 sync_data（触发数据同步，
    属股票原始数据变动）；后续数据修正/清库/导入导出等工具加入此集合。
  - 其余工具默认视为股票场景工具，普通用户可用。
"""
from __future__ import annotations

import logging
from typing import Any

from app.services import user_store

logger = logging.getLogger(__name__)

# 仅管理员可用的 AI 工具（普通用户禁止挂载 + 执行层拒绝）
SYSTEM_ONLY_TOOLS: frozenset[str] = frozenset({
    "sync_data",  # 触发数据同步 = 股票原始数据变动
})

# 消耗配额的 AI 工具 → 配额类型
QUOTA_TOOLS: dict[str, str] = {
    "run_backtest": "backtest_monthly",
}


def allowed_tools(user: dict[str, Any] | None) -> frozenset[str] | None:
    """返回该用户可用工具集合；None 表示不限制（未登录时全放行，兼容面板密码）。"""
    if user is None:
        return None  # 旧面板密码会话 / 未注入用户：保持原行为
    role = user_store.effective_role(user)
    if role == user_store.ROLE_ADMIN:
        return None  # 管理员不限
    return frozenset()  # 普通用户由 filter_tool_schemas / check_tool_allowed 二次过滤


def filter_tool_schemas(
    schemas: list[dict[str, Any]], user: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """按角色过滤 OpenAI tools 格式的 schema 列表（chat_service 入口调用）。"""
    if user is None:
        return schemas
    role = user_store.effective_role(user)
    if role == user_store.ROLE_ADMIN:
        return schemas
    return [s for s in schemas if s.get("function", {}).get("name") not in SYSTEM_ONLY_TOOLS]


def check_tool_allowed(name: str, user: dict[str, Any] | None) -> tuple[bool, str]:
    """执行层二次校验：工具是否对当前用户可用。"""
    if user is None:
        return True, ""
    role = user_store.effective_role(user)
    if role == user_store.ROLE_ADMIN:
        return True, ""
    if name in SYSTEM_ONLY_TOOLS:
        return False, "该工具仅管理员可用（涉及系统设置或原始数据变动）"
    return True, ""


def consume_tool_quota(name: str, user: dict[str, Any] | None) -> tuple[bool, str]:
    """配额工具执行前消耗一次配额（免费/pro 各自限次，admin 不限）。

    Returns:
        (ok, reason) — 超出配额时 ok=False。
    """
    quota_kind = QUOTA_TOOLS.get(name)
    if quota_kind is None or user is None:
        return True, ""
    role = user_store.effective_role(user)
    if role == user_store.ROLE_ADMIN:
        return True, ""
    return user_store.consume_quota(user, quota_kind)
