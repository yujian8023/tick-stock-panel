"""AI 助手能力包与工具权限 — 按账号角色裁剪挂载，并在执行层二次校验。

能力包（对齐 docs/ai-assistant-v2-plan.md 的矩阵）：
- free：行情/个股/财务/自选持仓只读/策略目录与选股/信号只读/回测限量/
  消息面摘要。
- pro：在 free 基础上开放自选写入、信号写入、完整研究、可转债、
  跨菜单图谱与套利雷达（后几项目前仅有能力位，工具随 P1/P2 接入）。
- admin：pro 全部 + 数据同步/系统运维，且不限制工具与配额。

实现原则：
1. 每个工具必须登记 capability；未登记的工具默认 ``admin_only``，
   新工具不会因为忘记登记而泄露给普通用户（fail-closed）。
2. ``filter_tool_schemas`` 只把用户有能力的 schema 发给模型；
   ``check_tool_allowed`` 在执行前再查一次，防模型幻觉或前端绕过。
3. 旧面板密码会话（user=None）保持全量兼容，不做账号级裁剪。
"""
from __future__ import annotations

import logging
from typing import Any

from app.services import user_store

logger = logging.getLogger(__name__)

# 所有能力位；角色集合是这些能力位的子集
CAP_MARKET_READ = "market_read"
CAP_STOCK_RESEARCH = "stock_research"
CAP_PORTFOLIO_READ = "portfolio_read"
CAP_SIGNALS_READ = "signals_read"
CAP_STRATEGY_READ = "strategy_read"
CAP_STRATEGY_RUN = "strategy_run"
CAP_BACKTEST = "backtest"
CAP_WATCHLIST_WRITE = "watchlist_write"
CAP_SIGNALS_WRITE = "signals_write"
CAP_CB_READ = "cb_read"
CAP_CB_TERMS = "cb_terms"
CAP_NEWS_READ = "news_read"
CAP_CROSS_DOMAIN = "cross_domain"
CAP_ARBITRAGE = "arbitrage"
CAP_DATA_ADMIN = "data_admin"

FREE_CAPABILITIES: frozenset[str] = frozenset({
    CAP_MARKET_READ,
    CAP_STOCK_RESEARCH,
    CAP_PORTFOLIO_READ,
    CAP_SIGNALS_READ,
    CAP_STRATEGY_READ,
    CAP_STRATEGY_RUN,
    CAP_BACKTEST,
    CAP_CB_READ,
    CAP_NEWS_READ,
})
PRO_CAPABILITIES: frozenset[str] = FREE_CAPABILITIES | frozenset({
    CAP_WATCHLIST_WRITE,
    CAP_SIGNALS_WRITE,
    CAP_CB_TERMS,
    CAP_CROSS_DOMAIN,
    CAP_ARBITRAGE,
})
ADMIN_CAPABILITIES: frozenset[str] = PRO_CAPABILITIES | frozenset({CAP_DATA_ADMIN})

_ROLE_CAPABILITIES: dict[str, frozenset[str]] = {
    user_store.ROLE_FREE: FREE_CAPABILITIES,
    user_store.ROLE_PRO: PRO_CAPABILITIES,
    user_store.ROLE_ADMIN: ADMIN_CAPABILITIES,
}

# 工具 → 能力位。未登记的工具默认 admin_only（fail-closed）。
TOOL_CAPABILITIES: dict[str, str] = {
    # 核心工具（tool_catalog）
    "list_factors": CAP_STOCK_RESEARCH,
    "list_strategies": CAP_STRATEGY_READ,
    "list_data_capabilities": CAP_MARKET_READ,
    "run_backtest": CAP_BACKTEST,
    # 本地行情 / 大盘 / 板块
    "get_stock_quote": CAP_MARKET_READ,
    "get_stock_daily": CAP_MARKET_READ,
    "get_stock_analysis": CAP_STOCK_RESEARCH,
    "get_financials": CAP_STOCK_RESEARCH,
    # 股权关联与 /equity-link 页面同权限（页面免费账号可看，工具也放 free）
    "get_equity_links": CAP_STOCK_RESEARCH,
    "get_market_overview": CAP_MARKET_READ,
    "get_indices": CAP_MARKET_READ,
    "get_sector_rotation": CAP_MARKET_READ,
    "get_regime": CAP_MARKET_READ,
    "get_daily_review": CAP_MARKET_READ,
    "get_market_indicators": CAP_MARKET_READ,
    # 跨菜单关系（P2-A）：实体关系与持仓重合都属于 Pro 跨域能力
    "get_entity_relations": CAP_CROSS_DOMAIN,
    "get_portfolio_overlap": CAP_CROSS_DOMAIN,
    "get_abnormal": CAP_MARKET_READ,
    "get_factor_values": CAP_STOCK_RESEARCH,
    # 可转债（P1-A）：基础查询 free，条款研究 pro
    "get_cb_dual_low": CAP_CB_READ,
    "get_cb_detail": CAP_CB_READ,
    "get_cb_ipo_calendar": CAP_CB_READ,
    "get_cb_kline": CAP_CB_READ,
    "get_cb_terms": CAP_CB_TERMS,
    # 消息面（P1-C）：快讯/个股新闻/公告基础查询 free，公告跨域影响 pro
    "get_news_flash": CAP_NEWS_READ,
    "get_stock_news": CAP_NEWS_READ,
    "get_announcements": CAP_NEWS_READ,
    "get_announcement_impact": CAP_CROSS_DOMAIN,
    # 用户私有数据
    "get_watchlist": CAP_PORTFOLIO_READ,
    "get_lots": CAP_PORTFOLIO_READ,
    "get_paper_portfolio": CAP_PORTFOLIO_READ,
    "compare_paper_strategy": CAP_CROSS_DOMAIN,
    "list_signals": CAP_SIGNALS_READ,
    "run_strategy": CAP_STRATEGY_RUN,
    # 写操作
    "create_signal_strategy": CAP_SIGNALS_WRITE,
    "add_to_watchlist": CAP_WATCHLIST_WRITE,
    # 数据运维
    "check_data_coverage": CAP_MARKET_READ,
    "list_ext_tables": CAP_MARKET_READ,
    "query_ext_table": CAP_MARKET_READ,
    "get_sync_status": CAP_MARKET_READ,
    "sync_data": CAP_DATA_ADMIN,
}

# 仅管理员可用的工具（保留旧常量名，供其他模块/文档引用）
SYSTEM_ONLY_TOOLS: frozenset[str] = frozenset({
    name for name, cap in TOOL_CAPABILITIES.items() if cap == CAP_DATA_ADMIN
})

# 消耗配额的 AI 工具 → 配额类型
QUOTA_TOOLS: dict[str, str] = {
    "run_backtest": "backtest_monthly",
}

_UNKNOWN_CAPABILITY = "admin_only"


def _role(user: dict[str, Any] | None) -> str:
    if user is None:
        return ""
    return user_store.effective_role(user)


def _capabilities(user: dict[str, Any] | None) -> frozenset[str] | None:
    """None 表示不限制（旧面板密码会话）。"""
    if user is None:
        return None
    role = _role(user)
    return _ROLE_CAPABILITIES.get(role, frozenset())


def tool_capability(name: str) -> str:
    return TOOL_CAPABILITIES.get(name, _UNKNOWN_CAPABILITY)


def has_capability(user: dict[str, Any] | None, capability: str) -> bool:
    caps = _capabilities(user)
    if caps is None:
        return True
    # 管理员不受能力位限制（含未来新工具），但仍走工具白名单执行。
    if _role(user) == user_store.ROLE_ADMIN:
        return True
    return capability in caps


def capability_snapshot(user: dict[str, Any] | None) -> dict[str, Any]:
    """给前端/测试/后续提示词用的能力快照。"""
    if user is None:
        return {"role": "legacy", "capabilities": sorted(ADMIN_CAPABILITIES), "unrestricted": True}
    caps = _capabilities(user) or frozenset()
    return {
        "role": _role(user),
        "capabilities": sorted(caps),
        "unrestricted": _role(user) == user_store.ROLE_ADMIN,
    }


def allowed_tools(user: dict[str, Any] | None) -> frozenset[str] | None:
    """返回该用户可用工具集合；None 表示不限制（未登录时全放行，兼容面板密码）。"""
    caps = _capabilities(user)
    if caps is None:
        return None
    return frozenset(name for name in TOOL_CAPABILITIES if tool_capability(name) in caps)


def filter_tool_schemas(
    schemas: list[dict[str, Any]], user: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """按能力包过滤 OpenAI tools 格式的 schema 列表（chat_service 入口调用）。"""
    if user is None:
        return schemas
    return [
        s for s in schemas
        if has_capability(user, tool_capability(str(s.get("function", {}).get("name") or "")))
    ]


def check_tool_allowed(name: str, user: dict[str, Any] | None) -> tuple[bool, str]:
    """执行层二次校验：工具是否对当前用户可用。"""
    if user is None:
        return True, ""
    cap = tool_capability(name)
    if has_capability(user, cap):
        return True, ""
    role = _role(user) or "free"
    return False, f"当前账号（{role}）不具备该能力：{cap}，已拒绝执行"


def consume_tool_quota(name: str, user: dict[str, Any] | None) -> tuple[bool, str]:
    """配额工具执行前消耗一次配额（免费/pro 各自限次，admin 不限）。"""
    quota_kind = QUOTA_TOOLS.get(name)
    if quota_kind is None or user is None:
        return True, ""
    role = user_store.effective_role(user)
    if role == user_store.ROLE_ADMIN:
        return True, ""
    return user_store.consume_quota(user, quota_kind)
