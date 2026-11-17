"""消息/新闻 API — 只读, 内存缓存, 不落库。

路由前缀: /api/news

端点:
  GET /flash?limit=50&sources=em,cls    多源快讯合并(东财7x24/财联社/新浪/同花顺)
  GET /stock?symbol=600881&limit=20     个股新闻(东财搜索)
  GET /announcements?symbol=600881      个股公告(东财)

数据源全部为公开网页接口, 无 SLA; 单源失败只降级该源, 接口本身仍 200,
前端据 sources[].error 提示"某源暂不可用"。
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Query

from app.services import news_service

router = APIRouter(prefix="/api/news", tags=["news"])

_SYMBOL_RE = re.compile(r"(\d{6})")


@router.get("/flash")
def get_flash(
    limit: int = Query(50, ge=1, le=200, description="返回条数"),
    sources: str = Query("", description="逗号分隔的源: em,cls,sina,ths; 留空=全部"),
):
    """市场快讯(多源合并, 按时间倒序)。"""
    selected = [s.strip() for s in sources.split(",") if s.strip()] or None
    return news_service.flash_news(limit=limit, sources=selected)


@router.get("/stock")
def get_stock_news(
    symbol: str = Query(..., description="股票代码, 支持 600881 / 600881.SH"),
    limit: int = Query(20, ge=1, le=100),
):
    """个股新闻(按代码搜索最近财经媒体报道)。"""
    code = _SYMBOL_RE.search(symbol or "")
    if not code:
        return {"items": [], "sources": [], "fetched_at": "", "error": "代码格式不正确"}
    return news_service.stock_news(code.group(1), limit=limit)


@router.get("/announcements")
def get_announcements(
    symbol: str = Query(..., description="股票代码, 支持 600881 / 600881.SH"),
    limit: int = Query(20, ge=1, le=100),
):
    """个股公告(交易所披露口径, 含公告日期与原文链接)。"""
    code = _SYMBOL_RE.search(symbol or "")
    if not code:
        return {"items": [], "sources": [], "fetched_at": "", "error": "代码格式不正确"}
    return news_service.announcements(code.group(1), limit=limit)
