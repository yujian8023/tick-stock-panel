"""AI 助手工具层 — 核心工具目录透传 + 面向各页面能力的本地查询/动作工具。

设计原则(为项目服务、有界):
- 查询工具对应页面核心查询能力(行情/自选/看板/指数/板块轮动/市场
  环境/异动/持仓提醒/信号库/财务/个股分析/因子值/跑策略), 全部只读。
- 动作工具(create_signal_strategy/add_to_watchlist, 及核心目录的
  run_backtest)有写副作用或重计算, 由 chat_service 的确认闸门把守
  (actions.py), 未经用户确认不会执行。
- 返回体有界: rows 全部带 limit 钳制, 大表(enriched/财务)先 filter 再取
  少量行; 数值统一四舍五入 4 位, 日期转 ISO 字符串, 保证 JSON 可序列化。
- 未知的工具名回退到核心 services.tool_catalog(因子/策略/数据能力/回测)。

本模块还提供:
- QUICK_SUGGESTS: 空会话快捷指令。
- summarize_tool_result: 工具结果的足迹卡一行摘要(不回传原始大 JSON)。
"""
from __future__ import annotations

import asyncio
import math
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from app.market_time import cn_today
from app.services import tool_catalog
from app.custom.assistant.entity_registry import (
    INDEX_ALIASES as _INDEX_ALIASES,
    INDEX_CORR_SHORT as _INDEX_CORR_SHORT,
    INDEX_NAMES as _INDEX_NAMES,
    registry_for,
)

# ----------------------------------------------------------------
# 快捷指令: label 展示、prompt 为点击后直接发送的完整问题;
# group 为前端空会话页的分组标题(同组相邻展示)。
# ----------------------------------------------------------------
QUICK_SUGGESTS: list[dict[str, str]] = [
    # — 行情与大盘 —
    {
        "id": "market-overview",
        "group": "行情与大盘",
        "label": "今天市场怎么样？",  # noqa: RUF001 — 面向用户中文文案含全角问号
        "prompt": "帮我看看今天的市场总览: 涨跌家数、成交额、涨停与连板梯队、情绪雷达, 以及领涨领跌板块。",
    },
    {
        "id": "news-check",
        "group": "行情与大盘",
        "label": "今天有什么消息",
        "prompt": "拉取最近市场快讯, 按重要程度梳理今天的主线消息, 并标出消息里涉及的个股和板块。",
    },
    {
        "id": "sector-rotation",
        "group": "行情与大盘",
        "label": "板块在怎么轮动",
        "prompt": "看看今天概念/行业板块的轮动: 领涨领跌板块、盘中切换事件和资金排名, 简要总结主线。",
    },
    {
        "id": "abnormal-check",
        "group": "行情与大盘",
        "label": "今天有什么异动",
        "prompt": "今天市场上有哪些异动? 快速拉升、大笔买卖、涨跌停开板等都列一下, 按重要程度总结。",
    },
    {
        "id": "regime-check",
        "group": "行情与大盘",
        "label": "当前市场环境",
        "prompt": "最近一个月市场环境(regime)状态如何演变？今天是强势还是弱势, 情绪周期处于什么阶段？",  # noqa: RUF001
    },
    {
        "id": "review-check",
        "group": "行情与大盘",
        "label": "今天复盘怎么说",
        "prompt": "读一下最近一份已归档的大盘复盘，提炼核心结论、情绪温度和明天要盯的风险点；如果没有归档就直说。",
    },
    {
        "id": "metrics-check",
        "group": "行情与大盘",
        "label": "市场指标什么位置",
        "prompt": "看市场指标：成交额、前5%集中度、ETF 净申购、行业拥挤度和风格比值现在分别处于什么分位，哪些最极端。",
    },
    {
        "id": "indices-check",
        "group": "行情与大盘",
        "label": "主要指数表现",
        "prompt": "查一下主要指数今天的行情: 上证指数、深证成指、创业板指的涨跌幅与成交额, 对比一下谁强谁弱。",
    },
    # — 我的与个股 —
    {
        "id": "watchlist-check",
        "group": "我的与个股",
        "label": "我的自选表现如何",
        "prompt": "查一下我的自选股列表, 按今日涨跌幅排序, 标出表现最好和最差的, 并简要点评。",
    },
    {
        "id": "paper-overlap",
        "group": "我的与个股",
        "label": "持仓和策略重合多少",
        "prompt": "看看我的模拟盘持仓, 再挑一个当前策略执行, 告诉我两者重合哪些标的、重合占持仓和策略的比例, 以及各自漏掉了什么。",
    },
    {
        "id": "stock-analyze",
        "group": "我的与个股",
        "label": "分析一只个股",
        "prompt": "帮我分析 600519.SH: 结合分时与日K看最新走势, 给出关键价位(支撑/压力)、趋势状态和量价特征。",
    },
    {
        "id": "stock-compare",
        "group": "我的与个股",
        "label": "横向对比几只股票",
        "prompt": "横向对比 600519.SH、000858.SZ、603288.SH: 实时行情与换手率放一张表, 结合关键价位分析说说各自强弱和更适合关注哪只。",
    },
    {
        "id": "quote-batch",
        "group": "我的与个股",
        "label": "查几只股票的行情",
        "prompt": "查一下 600519.SH、000001.SZ、300750.SZ 的实时行情快照, 按涨跌幅排序并点评一句。",
    },
    {
        "id": "financials-check",
        "group": "我的与个股",
        "label": "个股财务速览",
        "prompt": "看看 600519.SH 的财务: 最新一期的营收、净利润与同比变化, ROE 和毛利率处于什么水平。",
    },
    {
        "id": "equity-links",
        "group": "我的与个股",
        "label": "它和谁是一家",
        "prompt": "看看 002179.SZ 中航光电的股权关联: 实控人是谁、同集团还有哪些上市标的、关联度和证据分别是什么, 并说明报告期。",
    },
    # — 策略与信号 —
    {
        "id": "list-strategies",
        "group": "策略与信号",
        "label": "我有哪些策略？",  # noqa: RUF001
        "prompt": "我目前有哪些策略？分别简述每个策略是做什么的、适用什么资产。",  # noqa: RUF001
    },
    {
        "id": "strategy-compare",
        "group": "策略与信号",
        "label": "对比两个策略",
        "prompt": "列出我的策略, 挑两个有代表性的各回测最近一年(每次执行前请在确认卡上点「确认」), 然后横向对比收益、回撤、夏普、胜率, 给出各自适合的市场场景。",
    },
    {
        "id": "run-strategy-today",
        "group": "策略与信号",
        "label": "跑一个选股策略",
        "prompt": "执行我的第一个选股策略, 看看按最新数据选出哪些标的, 并简要点评排在前面的几只。",
    },
    {
        "id": "backtest-pick",
        "group": "策略与信号",
        "label": "回测我的策略",
        "prompt": "先用工具看看我有哪些策略, 然后挑一个回测最近半年(执行前请在确认卡上点「确认」), 给出收益、回撤、夏普和胜率的解读。",
    },
    {
        "id": "create-signal",
        "group": "策略与信号",
        "label": "帮我生成一个信号",
        "prompt": "帮我在信号库里创建一个「放量站上20日线」的信号: 收盘价高于 ma20、1 日前收盘价不高于 1 日前的 ma20, 且成交量高于 5 日均量的 1.5 倍。先说明条件设计, 我确认后再执行。",
    },
    # — 数据与扩展 —
    {
        "id": "data-coverage",
        "group": "数据与扩展",
        "label": "数据是最新的吗",
        "prompt": "帮我检查本地数据完整性: 日线/指标/分钟K/财务是不是最新、有没有缺口, 有问题告诉我怎么补全, 需要执行时先给我确认。",
    },
    {
        "id": "ext-tables",
        "group": "数据与扩展",
        "label": "我的扩展数据表",
        "prompt": "列出我配置的扩展数据表: 每张表的模式、字段和数据日期; 挑数据最新的一张看看前 10 行内容。",
    },
    {
        "id": "sync-status",
        "group": "数据与扩展",
        "label": "有没有任务在跑",
        "prompt": "现在有数据同步任务在跑吗? 有的话看看是什么任务、进度到哪了, 顺便告诉我数据是否完整。",
    },
]


# ----------------------------------------------------------------
# 执行上下文 — 由路由从 app.state 注入, 测试可替换为桩对象。
# ----------------------------------------------------------------
@dataclass
class ToolContext:
    repo: Any = None
    quote_service: Any = None
    depth_service: Any = None
    engine: Any = None
    data_dir: Path | None = None
    capabilities: Any = None
    financial_scheduler: Any = None
    user: dict[str, Any] | None = None
    user_id: int = 0

    @classmethod
    def build(
        cls,
        *,
        repo: Any = None,
        quote_service: Any = None,
        depth_service: Any = None,
        engine: Any = None,
        data_dir: str | Path | None = None,
        capabilities: Any = None,
        financial_scheduler: Any = None,
        user: dict[str, Any] | None = None,
    ) -> ToolContext:
        return cls(
            repo=repo,
            quote_service=quote_service,
            depth_service=depth_service,
            engine=engine,
            data_dir=Path(data_dir) if data_dir else None,
            capabilities=capabilities,
            financial_scheduler=financial_scheduler,
            user=user,
            user_id=int((user or {}).get("id") or 0),
        )


_SYMBOL_RE = re.compile(r"^[0-9A-Za-z._-]{3,16}$")


def _clamp(value: Any, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clean_value(value: Any) -> Any:
    """JSON 序列化清洗: 日期转 ISO, 浮点四舍五入并剔除 nan/inf。"""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(value, 4)
    return value


def _clean_obj(value: Any) -> Any:
    """递归清洗 dict/list 结构(run_strategy 行等动态载荷)。"""
    if isinstance(value, dict):
        return {str(k): _clean_obj(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_obj(v) for v in value]
    return _clean_value(value)


def _rows(
    df: pl.DataFrame | None,
    limit: int,
    columns: list[str] | None = None,
) -> list[dict[str, Any]]:
    """DataFrame → 有界的 JSON 行列表; 空/缺列安全。"""
    if df is None or df.is_empty():
        return []
    if columns:
        keep = [c for c in columns if c in df.columns]
        if keep:
            df = df.select(keep)
    if df.width > 60:
        df = df.select(df.columns[:60])
    rows: list[dict[str, Any]] = []
    for row in df.head(limit).to_dicts():
        rows.append({key: _clean_value(value) for key, value in row.items()})
    return rows


_QUOTE_COLUMNS = (
    "symbol", "close", "open", "high", "low", "volume", "amount",
    "prev_close", "change_pct", "change_amount", "amplitude", "turnover_rate",
)


def _asset_quote_frame(ctx: ToolContext, symbols: list[str]) -> pl.DataFrame:
    """symbols 的行情快照: 股票取 get_quotes_compat, ETF / 指数取各自的 enriched 缓存。

    get_quotes_compat 只含股票 enriched 缓存; ETF 与指数是独立缓存, 与自选页
    /api/watchlist/enriched 一样须按资产类型分流, 否则 ETF / 指数永远查不到价格。
    只对股票缓存里没有的代码判定资产类型, 全是股票时不加载 ETF / 指数缓存。
    """
    frames: list[pl.DataFrame] = []
    df = ctx.quote_service.get_quotes_compat()
    if df is not None and not df.is_empty() and "symbol" in df.columns:
        frames.append(df.filter(pl.col("symbol").is_in(symbols)))
    found = set(frames[0]["symbol"].to_list()) if frames else set()
    missing = [s for s in symbols if s not in found]
    if missing and ctx.repo is not None:
        by_asset: dict[str, list[str]] = {}
        for symbol in missing:
            asset_type = ctx.repo.resolve_asset_type(symbol)
            if asset_type != "stock":
                by_asset.setdefault(asset_type, []).append(symbol)
        for asset_type, members in by_asset.items():
            asset_df, _ = ctx.repo.get_enriched_latest_asset(asset_type)
            if asset_df is None or asset_df.is_empty() or "symbol" not in asset_df.columns:
                continue
            keep = [c for c in _QUOTE_COLUMNS if c in asset_df.columns]
            frames.append(asset_df.filter(pl.col("symbol").is_in(members)).select(keep))
    if not frames:
        return pl.DataFrame()
    return pl.concat(frames, how="diagonal_relaxed")


def _quotes_map(ctx: ToolContext, symbols: list[str]) -> dict[str, dict[str, Any]]:
    """symbol → {close, change_pct} 轻量行情映射(自选/持仓等合并展示用)。"""
    if ctx.quote_service is None or not symbols:
        return {}
    try:
        df = _asset_quote_frame(ctx, symbols)
    except Exception:  # 行情服务未就绪时静默降级为无价格列
        return {}
    if df is None or df.is_empty() or "symbol" not in df.columns:
        return {}
    keep = [c for c in ("symbol", "close", "change_pct") if c in df.columns]
    out: dict[str, dict[str, Any]] = {}
    for row in df.filter(pl.col("symbol").is_in(symbols)).select(keep).to_dicts():
        out[row["symbol"]] = {k: _clean_value(v) for k, v in row.items() if k != "symbol"}
    return out


def _require_repo(ctx: ToolContext) -> Any:
    if ctx.repo is None:
        raise ValueError("行情数据仓库未就绪, 请确认后端已完成启动。")
    return ctx.repo


def _validate_symbol(value: Any) -> str:
    symbol = str(value or "").strip()
    if not _SYMBOL_RE.fullmatch(symbol):
        raise ValueError(f"无效的证券代码: {symbol!r} (示例: 600519.SH / 300750.SZ)")
    return symbol


# ----------------------------------------------------------------
# 本地查询工具实现 (全部同步, 由 execute_assistant_tool 挪出事件循环)。
# ----------------------------------------------------------------
def _get_stock_quote(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    if ctx.quote_service is None:
        raise ValueError("实时行情服务未启用, 无法查询个股快照。")
    raw = args.get("symbols") or []
    if not isinstance(raw, list) or not raw:
        raise ValueError("symbols 不能为空, 请传入证券代码数组 (如 ['600519.SH'])。")
    symbols = list(dict.fromkeys(_validate_symbol(s) for s in raw[:50]))
    sub = _asset_quote_frame(ctx, symbols)
    names = ctx.repo.get_name_map(symbols) if ctx.repo is not None else {}
    rows = _rows(sub, 50)
    for row in rows:
        row.setdefault("name", names.get(row.get("symbol"), ""))
    if not rows:
        return {"count": 0, "rows": [], "note": "未匹配到行情, 请确认代码格式 (如 600519.SH)。"}
    result: dict[str, Any] = {"count": len(rows), "rows": rows}
    # 单只查询时附当日分时小图; 批量查询 N 只附 N 张图会淹没回答, 不附。
    if len(rows) == 1:
        row = rows[0]
        prev_close = row.get("prev_close")
        if prev_close is None and row.get("close") is not None and row.get("change_pct") is not None:
            # 行情快照无昨收列时按 close/(1+pct) 反推, 供分时图画昨收基准线
            prev_close = round(float(row["close"]) / (1.0 + float(row["change_pct"])), 3)
        chart = _intraday_chart_payload(ctx, symbols[0], str(row.get("name") or ""), prev_close)
        if chart is not None:
            result["charts"] = [chart]
    return result


def _finite_float(value: Any) -> float | None:
    """转 float; None / 非数字 / nan / inf 返回 None, 避免写入非法 JSON。"""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _num(v: Any) -> float | None:
    number = _finite_float(v)
    return None if number is None else round(number, 3)


def _intraday_chart_payload(
    ctx: ToolContext, symbol: str, name: str, prev_close: float | None = None,
) -> dict[str, Any] | None:
    """当日分时小图 payload — 本地分钟K收盘序列, 非模型生成(结果可核对)。

    点数封顶 240(一个交易日); 本地无分钟数据时返回 None, 不阻断行情回答。
    """
    if ctx.repo is None:
        return None
    try:
        asset_type = ctx.repo.resolve_asset_type(symbol)
        # 取行情快照所在交易日 (昨收基准线也来自快照行): 周末/节假日/开盘前快照停在
        # 最近交易日, 按服务器本地 date.today() 查分钟分区会永远为空; 无快照日期时按北京日期。
        _, trade_date = ctx.repo.get_enriched_latest_asset(asset_type, refresh=False)
        df = ctx.repo.get_minute(symbol, trade_date or cn_today(), asset_type)
    except Exception:
        return None
    if df is None or df.is_empty() or "close" not in df.columns or "datetime" not in df.columns:
        return None
    points: list[list[Any]] = []
    for row in df.sort("datetime").to_dicts():
        dt = row.get("datetime")
        close = _finite_float(row.get("close"))
        if dt is None or close is None:
            continue
        t = dt.strftime("%H:%M") if hasattr(dt, "strftime") else str(dt)[-8:-3]
        volume = _finite_float(row.get("volume"))
        points.append([t, round(close, 3), 0.0 if volume is None else round(volume, 2)])
    if len(points) < 2:
        return None
    payload: dict[str, Any] = {
        "kind": "intraday",
        "symbol": symbol,
        "name": name,
        "points": points[-240:],
    }
    if prev_close is not None:
        payload["prev_close"] = prev_close
    return payload


def _daily_kline_chart_payload(symbol: str, name: str, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """日K 小图 payload — [date, open, high, low, close, volume], 前端渲染蜡烛图。

    点数封顶 120, 避免长区间把 NDJSON 流式事件撑大; 不足 2 根不附图。
    """
    points = [
        [
            str(row["date"]), _num(row.get("open")), _num(row.get("high")),
            _num(row.get("low")), _num(row.get("close")), _num(row.get("volume")),
        ]
        for row in rows
        if row.get("date") is not None and row.get("close") is not None and row.get("open") is not None
    ]
    if len(points) < 2:
        return None
    return {"kind": "daily_kline", "symbol": symbol, "name": name, "points": points[-120:]}


def _get_stock_daily(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    repo = _require_repo(ctx)
    symbol = _validate_symbol(args.get("symbol"))
    days = _clamp(args.get("days"), 10, 500, 60)
    end = cn_today()
    start = end - timedelta(days=int(days * 1.9) + 20)
    df = repo.get_daily_asset(repo.resolve_asset_type(symbol), symbol, start, end)
    if df is None or df.is_empty():
        return {"symbol": symbol, "rows": [], "note": "本地没有该标的的日线数据。"}
    keep = [
        c for c in (
            "date", "open", "high", "low", "close", "volume", "amount",
            "change_pct", "turnover_rate", "amplitude", "ma5", "ma10", "ma20", "ma60",
        ) if c in df.columns
    ]
    rows = _rows(df.select(keep).tail(days), days)
    names = repo.get_name_map([symbol])
    name = names.get(symbol, "")
    result: dict[str, Any] = {
        "symbol": symbol,
        "name": name,
        "count": len(rows),
        "rows": rows,
    }
    kline = _daily_kline_chart_payload(symbol, name, rows)
    if kline is not None:
        result["charts"] = [kline]
    return result


def _get_stock_analysis(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.indicators.levels import compute_levels, summarize_levels

    repo = _require_repo(ctx)
    symbol = _validate_symbol(args.get("symbol"))
    end = cn_today()
    df = repo.get_daily_asset(repo.resolve_asset_type(symbol), symbol, end - timedelta(days=500), end)
    if df is None or df.is_empty():
        return {"symbol": symbol, "note": "本地没有该标的的日线数据, 无法分析。"}
    recent = df.tail(120)
    close = float(recent["close"][-1]) if recent.height else None
    levels = compute_levels(recent)
    keep = [
        c for c in (
            "date", "close", "change_pct", "amount", "turnover_rate", "amplitude",
            "ma5", "ma10", "ma20", "ma60", "high_60d", "low_60d",
        ) if c in recent.columns
    ]
    latest_rows = _rows(recent.select(keep).tail(1), 1)
    names = repo.get_name_map([symbol])
    return {
        "symbol": symbol,
        "name": names.get(symbol, ""),
        "close": _clean_value(close),
        "summary": summarize_levels(levels, close),
        "latest": latest_rows[0] if latest_rows else {},
        "levels": _clean_obj(levels),
    }


def _get_financials(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.financial_sync import FINANCIAL_TABLES, get_financial_df

    symbol = _validate_symbol(args.get("symbol"))
    table = str(args.get("table") or "metrics")
    if table not in FINANCIAL_TABLES:
        raise ValueError(f"table 必须是 {list(FINANCIAL_TABLES)} 之一。")
    periods = _clamp(args.get("periods"), 1, 8, 4)
    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    df = get_financial_df(ctx.data_dir, table)
    if df is None or df.is_empty():
        return {"symbol": symbol, "table": table, "rows": [], "note": "本地暂无财务数据, 可在数据页同步。"}
    sub = df.filter(pl.col("symbol") == symbol)
    if sub.is_empty():
        return {"symbol": symbol, "table": table, "rows": [], "note": "本地财务数据中没有该标的。"}
    # 本地财务表的报告期列是 period_end; 物理行序取决于同步路径, 须显式排序后再取最近 N 期
    sort_col = next((c for c in ("period_end", "report_date", "end_date", "ann_date", "date") if c in sub.columns), None)
    if sort_col:
        sub = sub.sort(sort_col)
    sub = sub.tail(periods)
    if sub.height:
        nulls = dict(zip(sub.columns, sub.null_count().row(0), strict=True))
        keep = [c for c in sub.columns if nulls.get(c, 0) < sub.height]
        if keep:
            sub = sub.select(keep)
    rows = _rows(sub, periods)
    return {"symbol": symbol, "table": table, "count": len(rows), "rows": rows}


def _get_equity_links(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """股权关联：股票 → 实控人/关联公司；实控人 → 集团成员。

    数据来自 F10 十大股东与实控人的季度快照（`data/equity/graph.sqlite`），
    与 `/api/equity/*` 同一份读模型，不另外抓取。
    """
    from app.services import equity_graph

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    raw_symbol = str(args.get("symbol") or "").strip()
    raw_group = str(args.get("group") or "").strip()
    if not raw_symbol and not raw_group:
        raise ValueError("请给出 symbol（股票代码/名称）或 group（实控人名称关键字）之一。")
    limit = _clamp(args.get("limit"), 3, 20, 10)
    result: dict[str, Any] = {
        "data_gaps": [],
        "period_end": None,
        "note": "关系强度只表示股权关系强弱，不代表涨跌相关性；数据为季度报告期快照，不是当日持仓。",
    }

    if raw_symbol:
        resolution = _registry_resolve(ctx, "stock", raw_symbol)
        if resolution and resolution.get("ambiguous"):
            result["candidates"] = resolution.get("candidates") or []
            result["data_gaps"].append(str(resolution.get("reason") or "股票名称命中多个候选"))
            return result
        if resolution and resolution.get("found"):
            symbol = str(resolution.get("symbol") or "")
        else:
            upper = raw_symbol.upper()
            if not re.fullmatch(r"\d{6}(\.(SH|SZ|BJ))?", upper):
                raise ValueError(f"无法识别股票 {raw_symbol!r}；请用 6 位代码、带后缀代码或股票名称。")
            symbol = upper if "." in upper else _stock_symbol_from_code(upper)
        data = equity_graph.query_symbol(ctx.data_dir, symbol, limit=limit)
        if not data.get("ok"):
            result["data_gaps"].append(str(data.get("reason") or "股权图谱不可用"))
            return result
        result["period_end"] = data.get("period_end")
        stock = {
            "symbol": symbol,
            "name": data.get("name"),
            "industry": data.get("industry"),
            "controller": [
                {
                    "name": c.get("controller_name"),
                    "ratio": c.get("controller_ratio"),
                    "relation": c.get("layer_label"),
                    "group_size": c.get("group_size"),
                }
                for c in (data.get("controller") or [])
            ],
            "peer_total": data.get("peer_total"),
            "strong_total": data.get("strong_total"),
            "peer_layers": data.get("peer_layers") or {},
            "peers": [
                {
                    "symbol": p.get("peer"),
                    "name": p.get("name"),
                    "industry": p.get("industry"),
                    "relation": p.get("layer_label"),
                    "weight": p.get("weight"),
                    "evidence": p.get("evidence"),
                }
                for p in (data.get("peers") or [])
            ],
            "holders_top": [
                {
                    "rank": h.get("rank"),
                    "name": h.get("holder_name"),
                    "type": h.get("node_type_label"),
                    "ratio": h.get("ratio"),
                }
                for h in (data.get("holders") or [])
                if h.get("board") == "total"
            ][:5],
        }
        if not stock["controller"] and not stock["peers"]:
            result["data_gaps"].append(f"{symbol} 既无实控人也没有共同产业股东，图谱里没有可展示的关系。")
        result["stock"] = stock

    if raw_group:
        groups = equity_graph.query_groups(ctx.data_dir, min_members=2, limit=limit, q=raw_group)
        if not groups.get("ok"):
            result["data_gaps"].append(str(groups.get("reason") or "股权图谱不可用"))
        else:
            result["group"] = {
                "query": raw_group,
                "total": groups.get("total"),
                "groups": [
                    {
                        "controller": g.get("controller_name"),
                        "relation": g.get("layer_label"),
                        "members": g.get("members"),
                        "stocks": [
                            {"symbol": s.get("symbol"), "name": s.get("name")}
                            for s in (g.get("stocks") or [])[:8]
                        ],
                    }
                    for g in (groups.get("groups") or [])
                ],
            }

    if result["period_end"] is None:
        stats = equity_graph.graph_stats(ctx.data_dir)
        if stats.get("ok"):
            result["period_end"] = stats.get("period_end")
    return result


def _get_watchlist(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import watchlist as watchlist_service

    items = watchlist_service.list_symbols()
    if not items:
        return {"count": 0, "rows": [], "note": "自选列表为空。"}
    symbols = [str(i.get("symbol") or "") for i in items if i.get("symbol")]
    quotes = _quotes_map(ctx, symbols)
    names = ctx.repo.get_name_map(symbols) if ctx.repo is not None else {}
    rows = []
    for item in items[:300]:
        symbol = str(item.get("symbol") or "")
        quote = quotes.get(symbol, {})
        rows.append({
            "symbol": symbol,
            "name": names.get(symbol, ""),
            "note": item.get("note") or "",
            "close": quote.get("close"),
            "change_pct": quote.get("change_pct"),
        })
    return {"count": len(rows), "rows": rows}


def _get_market_overview(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.market_overview_builder import build_market_overview

    repo = _require_repo(ctx)
    return build_market_overview(repo, quote_service=ctx.quote_service, depth_service=ctx.depth_service)


def _get_indices(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    if ctx.quote_service is None:
        raise ValueError("实时行情服务未启用, 无法查询指数。")
    df = ctx.quote_service.get_index_quotes()
    rows = _rows(df, 60)
    if not rows:
        return {"count": 0, "rows": [], "note": "指数实时缓存为空。"}
    return {"count": len(rows), "rows": rows}


def _get_sector_rotation(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.sector_rotation import build_sector_rotation

    repo = _require_repo(ctx)
    kind = str(args.get("kind") or "concept")
    if kind not in {"concept", "industry"}:
        raise ValueError("kind 必须是 concept 或 industry。")
    top = _clamp(args.get("top"), 10, 50, 20)
    data = build_sector_rotation(repo, kind=kind, top=top)
    status = data.get("status")
    if status in {"no_data", "empty"}:
        return {"status": status, "reason": data.get("reason", "")}
    sectors = data.get("sectors")
    cross = data.get("cross_events")
    return {
        "kind": kind,
        "status": status,
        "sectors": sectors[:top] if isinstance(sectors, list) else sectors,
        "cross_events": cross[:20] if isinstance(cross, list) else cross,
        "note": "已省略时间序列矩阵, 只保留板块榜与切换事件。",
    }


def _get_regime(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.regime_builder import STATE_LABELS, load_regime_history

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    days = _clamp(args.get("days"), 1, 120, 30)
    df = load_regime_history(ctx.data_dir)
    if df is None or df.is_empty():
        return {"count": 0, "rows": [], "note": "本地暂无市场环境(regime)数据。"}
    keep = [
        c for c in (
            "date", "state", "score", "phase", "max_consecutive",
            "first_board", "ge2_count", "promo_rate", "seal_rate",
        ) if c in df.columns
    ]
    sub = df.select(keep).sort("date", descending=True).head(days)
    rows = _rows(sub, days)
    for row in rows:
        state = row.get("state")
        if state:
            row["state_label"] = STATE_LABELS.get(str(state), str(state))
    return {"count": len(rows), "rows": rows}


def _get_daily_review(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """读取用户已归档的 AI 大盘复盘，不触发生成。"""
    from app.services import market_recap_reports

    as_of = str(args.get("as_of") or "").strip()
    max_chars = _clamp(args.get("max_chars"), 300, 4000, 1200)
    reports = market_recap_reports.list_reports()
    if not reports:
        return {
            "found": False,
            "as_of": as_of or None,
            "available_dates": [],
            "note": "本地还没有归档的 AI 复盘报告；可以先用 get_market_overview 看当日事实，再决定是否生成复盘。",
        }
    if as_of:
        matched = [r for r in reports if str(r.get("as_of") or "") == as_of]
        if not matched:
            return {
                "found": False,
                "as_of": as_of,
                "available_dates": [str(r.get("as_of") or "") for r in reports[:12] if r.get("as_of")],
                "note": "指定日期没有归档复盘，未回退到其他日期。",
            }
        report = matched[0]
    else:
        report = reports[0]

    content = str(report.get("content") or "")
    return {
        "found": True,
        "id": report.get("id"),
        "as_of": report.get("as_of"),
        "summary": report.get("summary") or "",
        "emotion_score": report.get("emotion_score"),
        "emotion_label": report.get("emotion_label") or "",
        "focus": report.get("focus") or "",
        "created_at": report.get("created_at"),
        "content_chars": len(content),
        "content_excerpt": content[:max_chars],
        "truncated": len(content) > max_chars,
        "available_dates": [str(r.get("as_of") or "") for r in reports[:12] if r.get("as_of")],
        "note": "这是已归档的 AI 复盘原文摘录；摘要和结论以原文为准，不要补写原文没有的事件。",
    }


def _get_market_indicators(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """市场指标页口径：冷热分位、读数与各分类指标。"""
    from app.services import market_metrics

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    data = market_metrics.build_overview(ctx.data_dir)
    categories = data.get("categories") or []
    if not categories:
        return {
            "as_of": None,
            "count": 0,
            "rows": [],
            "readout": None,
            "note": "本地暂无市场指标数据(market_metrics.parquet)。",
        }

    category = str(args.get("category") or "all")
    if category not in {"all", *[c["key"] for c in market_metrics.CATEGORIES]}:
        raise ValueError("category 必须是 all/trap/style/trend/flow/crowd。")
    metric = str(args.get("metric") or "").strip().lower()
    limit = _clamp(args.get("limit"), 1, 60, 30)

    rows: list[dict[str, Any]] = []
    for cat in categories:
        if category != "all" and cat.get("key") != category:
            continue
        for m in cat.get("metrics") or []:
            key = str(m.get("key") or "")
            name = str(m.get("name") or "")
            if metric and metric not in {key.lower(), name.lower()} and metric not in name.lower():
                continue
            rows.append({
                "key": key,
                "name": name,
                "category": cat.get("key"),
                "category_name": cat.get("name"),
                "value": m.get("value"),
                "unit": m.get("unit") or "",
                "digits": m.get("digits"),
                "heat": m.get("heat"),
                "pct_roll": m.get("pct_roll"),
                "pct_all": m.get("pct_all"),
                "heat_pct": m.get("heat_pct"),
                "signal": m.get("signal") or "",
                "signal_level": m.get("signal_level"),
                "as_of": m.get("as_of"),
                "extras": m.get("extras") or [],
                "variant_values": m.get("variant_values") or {},
            })

    # 默认先给最极端的分位，方便模型直接回答「现在热还是冷」；
    # 指定 metric 时保持匹配结果，不再重排。
    if not metric:
        rows.sort(key=lambda r: abs(float(r.get("heat_pct") or 50) - 50), reverse=True)
    rows = rows[:limit]
    return {
        "as_of": data.get("as_of"),
        "updated_at": data.get("updated_at"),
        "coverage": data.get("coverage"),
        "readout": data.get("readout"),
        "count": len(rows),
        "rows": rows,
        "note": (
            "分位为近 5 年滚动口径(无前视)，heat=1 越高越热、heat=-1 越高越冷、heat=0 只看分位；"
            "signal 是分档标签，不是买卖指令。"
        ),
    }


def _get_abnormal(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.abnormal_moves import build_intraday, build_overview

    repo = _require_repo(ctx)
    kind = str(args.get("kind") or "intraday")
    if kind not in {"intraday", "overview"}:
        raise ValueError("kind 必须是 intraday 或 overview。")
    limit = _clamp(args.get("limit"), 10, 200, 50)
    if kind == "intraday":
        data = build_intraday(repo, limit=limit)
        rows = data.get("rows") or []
        return {"kind": kind, "cache_date": data.get("cache_date"), "counts": data.get("counts"), "rows": rows[:limit]}
    data = build_overview(repo, ctx.quote_service, limit=limit)
    rows = data.get("rows") or []
    return {"kind": kind, "rows": rows[:limit]}


def _get_lots(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.strategy.lots import load_all

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    lots = load_all(ctx.data_dir)
    if not lots:
        return {"count": 0, "rows": [], "note": "暂无持仓提醒记录。"}
    symbols = [str(lot.get("symbol") or "") for lot in lots if lot.get("symbol")]
    quotes = _quotes_map(ctx, symbols)
    names = ctx.repo.get_name_map(symbols) if ctx.repo is not None else {}
    rows = []
    for lot in lots[:100]:
        symbol = str(lot.get("symbol") or "")
        quote = quotes.get(symbol, {})
        rows.append({
            "symbol": symbol,
            "name": names.get(symbol, ""),
            "qty": lot.get("qty"),
            "cost_price": lot.get("cost_price"),
            "buy_date": _clean_value(lot.get("buy_date")),
            "target_pct": lot.get("target_pct"),
            "stop_pct": lot.get("stop_pct"),
            "close": quote.get("close"),
            "change_pct": quote.get("change_pct"),
        })
    return {"count": len(rows), "rows": rows}


def _paper_account_ids(ctx: ToolContext) -> list[str]:
    from app.strategy import paper

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    return paper.list_account_ids(ctx.data_dir)


def _paper_selected_account(ctx: ToolContext, requested: Any) -> str:
    ids = _paper_account_ids(ctx)
    if not ids:
        raise ValueError("尚未创建模拟盘账户，请先在模拟盘页创建账户。")
    raw = str(requested or "").strip()
    if raw:
        if raw not in ids:
            raise ValueError(f"模拟盘账户 {raw} 不存在；可用账户: {', '.join(ids)}")
        return raw
    if "default" in ids:
        return "default"
    return ids[0]


def _paper_snapshot(ctx: ToolContext, requested: Any = None) -> dict[str, Any]:
    """模拟盘当前账户快照；价格优先用最新行情，缺失时回退持仓成本并明确标注。"""
    from app.strategy import paper

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    ids = _paper_account_ids(ctx)
    if not ids:
        return {"initialized": False, "accounts": [], "note": "尚未创建模拟盘账户。"}
    account = _paper_selected_account(ctx, requested)
    positions = paper.load_positions(ctx.data_dir, account)
    symbols = [str(s) for s, p in positions.items() if int(p.get("qty") or 0) > 0]
    quotes = _quotes_map(ctx, symbols)
    price_map = {
        symbol: float(quote["close"])
        for symbol, quote in quotes.items()
        if quote.get("close") is not None
    }
    ov = paper.overview(ctx.data_dir, price_map or None, account_id=account)
    if not ov.get("initialized"):
        return {"initialized": False, "accounts": [], "account": account, "note": "账户尚未初始化。"}

    names = ctx.repo.get_name_map(symbols) if ctx.repo is not None else {}
    total = float(ov.get("total") or 0)
    market_value = float(ov.get("market_value") or 0)
    holdings = []
    for h in ov.get("holdings") or []:
        symbol = str(h.get("symbol") or "")
        row = dict(h)
        row["name"] = names.get(symbol, "")
        row["weight_pct"] = round(float(row.get("market_value") or 0) / total * 100, 2) if total else 0.0
        row["holding_weight_pct"] = round(
            float(row.get("market_value") or 0) / market_value * 100, 2
        ) if market_value else 0.0
        holdings.append(row)
    weights = [float(h.get("holding_weight_pct") or 0) / 100 for h in holdings]
    sorted_weights = sorted(weights, reverse=True)
    nav = paper.load_nav(ctx.data_dir, account)
    open_orders = [
        o for o in paper.load_orders(ctx.data_dir, account)
        if str(o.get("status") or "") == "pending"
    ]
    quote_coverage = len(price_map) / len(symbols) if symbols else 1.0
    return {
        "initialized": True,
        "as_of": cn_today().isoformat(),
        "accounts": paper.list_accounts(ctx.data_dir),
        "account": {
            "id": ov.get("account_id"),
            "name": ov.get("account_name"),
            "status": ov.get("status"),
            "cash": ov.get("cash"),
            "market_value": ov.get("market_value"),
            "total": ov.get("total"),
            "initial_cash": ov.get("initial_cash"),
            "total_pnl": ov.get("total_pnl"),
            "total_pnl_pct": round(
                float(ov.get("total_pnl") or 0) / float(ov.get("initial_cash") or 1) * 100, 2
            ) if ov.get("initial_cash") else None,
            "estimating": ov.get("estimating"),
        },
        "holdings": holdings,
        "holdings_count": len(holdings),
        "unrealized_pnl": round(sum(float(h.get("pnl") or 0) for h in holdings), 2),
        "concentration": {
            "top1_weight_pct": round(sorted_weights[0] * 100, 2) if sorted_weights else 0.0,
            "top3_weight_pct": round(sum(sorted_weights[:3]) * 100, 2) if sorted_weights else 0.0,
            "hhi": round(sum(w * w for w in weights), 4),
        },
        "stats": paper.stats(ctx.data_dir, account),
        "nav": {
            "points": len(nav),
            "latest": _clean_obj(nav[-1]) if nav else None,
        },
        "open_orders": [_clean_obj(o) for o in open_orders[:10]],
        "open_orders_count": len(open_orders),
        "valuation": {
            "price_source": "latest_quote" if quote_coverage >= 1 else ("mixed_cost" if quote_coverage else "cost"),
            "quote_coverage_pct": round(quote_coverage * 100, 2),
        },
        "note": "持仓市值优先按最新行情快照估算；行情缺失的标的回退成本价。统计为 FIFO 回合口径。",
    }


def _get_paper_portfolio(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    return _paper_snapshot(ctx, args.get("account"))


def _strategy_row_code(row: dict[str, Any]) -> str:
    for key in ("symbol", "code", "stock_code", "证券代码", "代码"):
        value = row.get(key)
        if value is None:
            continue
        match = re.search(r"(\d{6})", str(value))
        if match:
            return match.group(1)
    return ""


def _compare_paper_strategy(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.screener import ScreenerService
    from app.strategy.config import load_override

    repo = _require_repo(ctx)
    if ctx.engine is None:
        raise ValueError("策略引擎未就绪。")
    strategy_id = str(args.get("strategy_id") or "").strip()
    if not strategy_id:
        raise ValueError("strategy_id 不能为空，可先用 list_strategies 查看。")
    if not ctx.engine.has(strategy_id):
        try:
            available = ", ".join(
                str(s.get("id")) for s in ctx.engine.list_strategies()[:12] if s.get("id")
            )
        except Exception:
            available = ""
        hint = f"; 可用策略: {available}" if available else "; 可先用 list_strategies 查询"
        raise ValueError(f"策略 {strategy_id} 不存在{hint}")

    limit = _clamp(args.get("limit"), 1, 100, 30)
    snapshot = _paper_snapshot(ctx, args.get("account"))
    if not snapshot.get("initialized"):
        return {**snapshot, "strategy_id": strategy_id, "overlap_count": 0}

    svc = ScreenerService(repo)
    as_of = svc.latest_date()
    if as_of is None:
        raise ValueError("本地暂无行情数据，无法执行策略。")
    overrides = load_override(ctx.data_dir, strategy_id) or {} if ctx.data_dir else {}
    context = svc.build_strategy_context(
        ctx.engine, as_of, [strategy_id], overrides_map={strategy_id: overrides},
    )
    result = ctx.engine.run(strategy_id, context, overrides=overrides or None)
    selected_rows = [_clean_obj(r) for r in (getattr(result, "rows", None) or [])]
    selected_total = int(getattr(result, "total", 0) or len(selected_rows))
    selected_by_code: dict[str, tuple[int, dict[str, Any]]] = {}
    for index, row in enumerate(selected_rows):
        code = _strategy_row_code(row)
        if code and code not in selected_by_code:
            selected_by_code[code] = (index + 1, row)

    holdings = snapshot.get("holdings") or []
    holdings_by_code: dict[str, dict[str, Any]] = {}
    for h in holdings:
        code = _strategy_row_code(h)
        if code:
            holdings_by_code[code] = h
    overlap_codes = sorted(set(holdings_by_code) & set(selected_by_code))
    overlap_mv = sum(float(holdings_by_code[c].get("market_value") or 0) for c in overlap_codes)
    total = float(snapshot.get("account", {}).get("total") or 0)
    held_not_selected = [h for code, h in holdings_by_code.items() if code not in selected_by_code]
    selected_not_held = [
        row for code, (_, row) in selected_by_code.items() if code not in holdings_by_code
    ]
    overlap = []
    for code in overlap_codes:
        h = holdings_by_code[code]
        rank, row = selected_by_code[code]
        overlap.append({
            **h,
            "strategy_rank": rank,
            "strategy_row": row,
        })
    return {
        "as_of": _clean_value(as_of),
        "account": snapshot.get("account"),
        "accounts": snapshot.get("accounts"),
        "holdings_count": len(holdings),
        "selected_count": selected_total,
        "selected_rows_returned": len(selected_rows),
        "overlap_count": len(overlap_codes),
        "overlap_ratio_of_holdings_pct": round(len(overlap_codes) / len(holdings) * 100, 2) if holdings else 0.0,
        "overlap_ratio_of_selected_pct": round(len(overlap_codes) / selected_total * 100, 2) if selected_total else 0.0,
        "overlap_market_value": round(overlap_mv, 2),
        "overlap_weight_pct": round(overlap_mv / total * 100, 2) if total else 0.0,
        "concentration": snapshot.get("concentration"),
        "strategy": {
            "id": strategy_id,
            "as_of": _clean_value(getattr(result, "as_of", as_of)),
            "total": selected_total,
        },
        "overlap": overlap[:limit],
        "held_not_selected": held_not_selected[:limit],
        "selected_not_held": selected_not_held[:limit],
        "note": "重合按证券代码匹配；持仓权重按账户总资产，策略行原样保留。只是观察结果，不构成买卖建议。",
    }


_RELATION_METRIC_KEYS = (
    "tc_top5_share",
    "amount_yi",
    "ind_conc5",
    "ind_dispersion",
    "etf_net_sub_yi",
    "large_small",
)


def _stock_symbol_from_code(code: str) -> str:
    code = str(code).strip().zfill(6)
    if code.startswith(("60", "68", "90")):
        return f"{code}.SH"
    if code.startswith(("00", "30", "20")):
        return f"{code}.SZ"
    return f"{code}.BJ"


def _index_symbol(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("index 需要指数代码或名称，如 000300.SH / 沪深300。")
    if text in _INDEX_ALIASES:
        return _INDEX_ALIASES[text]
    upper = text.upper()
    if re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", upper):
        return upper
    if re.fullmatch(r"\d{6}", upper):
        return f"{upper}.SZ" if upper.startswith("399") else f"{upper}.SH"
    raise ValueError(f"无法识别指数 {text!r}；可用名称: {', '.join(sorted(_INDEX_ALIASES))}，或 6 位代码+后缀。")


def _registry(ctx: ToolContext):
    try:
        return registry_for(ctx.data_dir)
    except Exception:
        return None


def _registry_resolve(ctx: ToolContext, entity_type: str, value: Any) -> dict[str, Any] | None:
    reg = _registry(ctx)
    if reg is None:
        return None
    try:
        return reg.resolve(entity_type, value)
    except Exception:
        return None


def _latest_panel_as_of(ctx: ToolContext, rel: str) -> str | None:
    if ctx.data_dir is None:
        return None
    root = ctx.data_dir / rel
    if not root.exists():
        return None
    dates = [p.parent.name.split("=", 1)[-1] for p in root.glob("date=*/part.parquet")]
    return max(dates) if dates else None


def _cache_get(ctx: ToolContext, namespace: str, key: str, *, as_of: str | None) -> dict[str, Any] | None:
    reg = _registry(ctx)
    if reg is None:
        return None
    try:
        return reg.cache_get(namespace, key, as_of=as_of)
    except Exception:
        return None


def _cache_put(
    ctx: ToolContext,
    namespace: str,
    key: str,
    value: dict[str, Any],
    *,
    as_of: str | None,
    ttl_seconds: int = 1800,
) -> None:
    reg = _registry(ctx)
    if reg is None:
        return
    try:
        reg.cache_put(namespace, key, value, as_of=as_of, ttl_seconds=ttl_seconds)
    except Exception:
        return


def _stock_panel_files(ctx: ToolContext, days: int) -> list[Path]:
    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    files = sorted(
        (ctx.data_dir / "kline_daily_enriched").glob("date=*/part.parquet"),
        key=lambda p: p.parent.name,
    )
    return files[-max(1, days):]


def _load_stock_panel(ctx: ToolContext, days: int = 30) -> tuple[pl.DataFrame, str]:
    """读取最近 N 个交易日的个股 enriched 快照，供跨菜单关系计算。"""
    files = _stock_panel_files(ctx, days)
    if not files:
        raise ValueError("本地暂无 kline_daily_enriched 数据。")
    frames = [pl.read_parquet(path) for path in files]
    df = pl.concat(frames, how="diagonal_relaxed")
    if "date" not in df.columns:
        df = df.with_columns(
            pl.lit(str(files[-1].parent.name.split("=", 1)[-1]).str.to_date()).alias("date")
        )
    as_of = str(files[-1].parent.name.split("=", 1)[-1])
    return df.sort(["symbol", "date"]), as_of


def _concept_map(ctx: ToolContext) -> tuple[dict[str, set[str]], dict[str, set[str]], dict[str, Any]]:
    """读取概念快照：优先东财 ext_gn_em，缺失时回退同花顺 ext_gn_ths。

    返回 (symbol → concepts, concept → symbols, meta)。老同花顺源已停更，
    只在东财快照缺失时兜底，并在 meta 里写清来源与新鲜度。
    """
    if ctx.data_dir is None:
        return {}, {}, {"found": False, "reason": "数据目录未就绪。"}
    em = ctx.data_dir / "ext_data" / "ext_gn_em" / "part.parquet"
    ths = ctx.data_dir / "ext_data" / "ext_gn_ths" / "part.parquet"
    path = em if em.exists() else ths
    if not path.exists():
        return {}, {}, {"found": False, "reason": "缺少概念分类表 ext_gn_em / ext_gn_ths。"}
    source = "东财概念 ext_gn_em" if path == em else "同花顺概念 ext_gn_ths（已停更）"
    schema = pl.read_parquet_schema(path)
    if "symbol" not in schema or "所属概念" not in schema:
        return {}, {}, {"found": False, "reason": f"{source} 缺少 symbol/所属概念 列。"}
    df = pl.read_parquet(path, columns=["symbol", "所属概念", "股票简称"])
    symbol_concepts: dict[str, set[str]] = {}
    concept_symbols: dict[str, set[str]] = {}
    for row in df.to_dicts():
        symbol = str(row.get("symbol") or "").strip()
        if not symbol:
            continue
        names = {
            str(name).strip()
            for name in str(row.get("所属概念") or "").split(";")
            if str(name).strip() and str(name).strip() != "-"
        }
        if not names:
            continue
        symbol_concepts[symbol] = names
        for name in names:
            concept_symbols.setdefault(name, set()).add(symbol)
    meta: dict[str, Any] = {
        "found": bool(concept_symbols),
        "source": source,
        "path": str(path.relative_to(ctx.data_dir)),
        "coverage_symbols": len(symbol_concepts),
        "concept_count": len(concept_symbols),
        # 没有抓取元数据时不冒充完整快照；只有 meta.json 明确无失败板块才置 true。
        "complete": False,
    }
    # 东财快照带 meta.json，直接暴露抓取时间与是否完整，避免把半份快照当完整。
    meta_path = path.parent / "meta.json"
    if source.startswith("东财") and meta_path.exists():
        try:
            payload = __import__("json").loads(meta_path.read_text(encoding="utf-8"))
            meta["fetched_at"] = payload.get("fetched_at")
            missing = payload.get("missing_boards") or payload.get("failed_boards") or []
            # 以快照自己写的 complete 为准；旧脚本只写 missing_boards，
            # 这里同时兼容两种字段，避免 failed_boards 缺失时误判为完整。
            meta["complete"] = bool(payload.get("complete", not missing))
            meta["missing_boards"] = len(missing)
            meta["known_missing_boards"] = list(missing)[:8]
        except Exception:
            pass
    return symbol_concepts, concept_symbols, meta


def _stock_names(ctx: ToolContext, symbols: list[str]) -> dict[str, str]:
    if not symbols:
        return {}
    if ctx.repo is not None:
        try:
            return dict(ctx.repo.get_name_map(symbols))
        except Exception:
            pass
    reg = _registry(ctx)
    if reg is None:
        return {}
    out: dict[str, str] = {}
    for symbol in symbols:
        try:
            entity = reg.get(f"stock:{symbol}")
            if entity:
                out[symbol] = str(entity.get("name") or symbol)
        except Exception:
            continue
    return out


def _concept_crowding(
    ctx: ToolContext,
    concept: str,
    *,
    include_members: bool = True,
) -> dict[str, Any]:
    """概念成交占比、涨跌中位数、龙头成员与行业重叠；与行业拥挤度分开计算。"""
    concept = str(concept or "").strip()
    as_of_hint = _latest_panel_as_of(ctx, "kline_daily_enriched")
    cache_key = f"{concept}|{int(include_members)}|{as_of_hint or 'unknown'}"
    cached = _cache_get(ctx, "concept_crowding", cache_key, as_of=as_of_hint)
    if cached is not None:
        cached.pop("_cache_hit", None)
        cached["cache_hit"] = True
        return cached

    symbol_concepts, concept_symbols, meta = _concept_map(ctx)
    if not concept_symbols:
        return {"found": False, "data_gap": meta.get("reason") or "缺少概念分类表。", "source": meta}
    member_symbols = concept_symbols.get(concept)
    if not member_symbols:
        return {
            "found": False,
            "data_gap": f"概念 {concept!r} 不在本地概念快照中。",
            "source": meta,
        }
    df, as_of = _load_stock_panel(ctx, 6)
    latest_date = df["date"].max()
    current = df.filter(pl.col("date") == latest_date).select(
        [c for c in ("symbol", "amount", "close") if c in df.columns]
    )
    if current.is_empty() or "amount" not in current.columns:
        return {"found": False, "data_gap": "最新交易日缺少 amount 列。", "source": meta}
    current = current.filter(pl.col("symbol").is_in(list(member_symbols)))
    if current.is_empty():
        return {"found": False, "data_gap": f"概念 {concept!r} 的成员不在最新行情快照中。", "source": meta}
    changes = _stock_change_map(ctx, df)

    # 近 5 日收益：成员内按 symbol 取 6 日窗口的首尾收盘，缺数据的跳过。
    hist = df.filter(pl.col("symbol").is_in(list(member_symbols))).sort(["symbol", "date"])
    ret5: dict[str, float] = {}
    for symbol, rows in hist.group_by("symbol", maintain_order=True):
        values = [row for row in rows.iter_rows(named=True) if _finite_float(row.get("close"))]
        if len(values) >= 2:
            base = _finite_float(values[0].get("close"))
            last = _finite_float(values[-1].get("close"))
            if base and last:
                ret5[str(symbol[0])] = round((last / base - 1) * 100, 2)

    total_amount = float(
        df.filter(pl.col("date") == latest_date)["amount"].cast(pl.Float64, strict=False).sum() or 0.0
    )
    member_rows = current.sort("amount", descending=True).to_dicts()
    member_amount = sum(float(row.get("amount") or 0.0) for row in member_rows)
    change_values = [
        changes.get(str(row.get("symbol")), {}).get("change_pct")
        for row in member_rows
        if changes.get(str(row.get("symbol")), {}).get("change_pct") is not None
    ]
    ret5_values = [ret5.get(str(row.get("symbol"))) for row in member_rows if ret5.get(str(row.get("symbol"))) is not None]

    names = _stock_names(ctx, [str(row.get("symbol")) for row in member_rows[:8]])
    top_members = []
    for row in member_rows[:8] if include_members else []:
        symbol = str(row.get("symbol") or "")
        quote = changes.get(symbol, {})
        top_members.append({
            "symbol": symbol,
            "name": names.get(symbol, symbol),
            "close": quote.get("close"),
            "change_pct": quote.get("change_pct"),
            "return_5d_pct": ret5.get(symbol),
            "amount_yi": round(float(row.get("amount") or 0.0) / 1e8, 2),
        })

    # 概念成员落在哪些东财行业：数量与成交额双重占比，解释「概念由谁承载」。
    industry_mapping, industry_meta = _industry_map(ctx)
    industry_rows: dict[str, dict[str, Any]] = {}
    for row in member_rows:
        industry = industry_mapping.get(str(row.get("symbol") or ""))
        if not industry:
            continue
        item = industry_rows.setdefault(industry, {"industry": industry, "stock_count": 0, "amount": 0.0})
        item["stock_count"] += 1
        item["amount"] += float(row.get("amount") or 0.0)
    industries = []
    for item in sorted(industry_rows.values(), key=lambda x: x["amount"], reverse=True)[:6]:
        industries.append({
            "industry": item["industry"],
            "stock_count": item["stock_count"],
            "share_of_concept_pct": round(item["amount"] / member_amount * 100, 2) if member_amount else 0.0,
            "amount_yi": round(item["amount"] / 1e8, 2),
        })

    result: dict[str, Any] = {
        "found": True,
        "concept": concept,
        "as_of": as_of,
        "source": meta,
        "member_count": len(member_symbols),
        "matched_stock_count": len(member_rows),
        "coverage_pct": round(len(member_rows) / len(member_symbols) * 100, 2) if member_symbols else 0.0,
        "total_amount_yi": round(total_amount / 1e8, 2),
        "amount_yi": round(member_amount / 1e8, 2),
        "share_pct": round(member_amount / total_amount * 100, 2) if total_amount > 0 else 0.0,
        "median_change_pct": round(float(pl.Series(change_values).median()), 2) if change_values else None,
        "mean_change_pct": round(sum(change_values) / len(change_values), 2) if change_values else None,
        "median_return_5d_pct": round(float(pl.Series(ret5_values).median()), 2) if ret5_values else None,
        "top_members": top_members,
        "related_industries": industries,
        "industry_meta": industry_meta,
        "cache_hit": False,
        "note": (
            "概念成分来自本地概念快照，成交额与涨跌来自最新交易日个股快照；"
            "share_pct 是概念成员成交额占全 A 的比例。概念分类与行业分类不是同一张表，"
            "概念内的行业重叠只用于解释成员构成，不能把概念占比当行业占比。"
        ),
    }
    payload = {k: v for k, v in result.items() if k != "cache_hit"}
    _cache_put(ctx, "concept_crowding", cache_key, payload, as_of=as_of_hint, ttl_seconds=1800)
    return result


def _industry_concepts(ctx: ToolContext, industry: str) -> dict[str, Any]:
    """行业内成员的概念分布：用于回答「这个行业关联哪些概念」。"""
    as_of_hint = _latest_panel_as_of(ctx, "kline_daily_enriched")
    cached = _cache_get(ctx, "industry_concepts", f"{industry}|{as_of_hint or 'unknown'}", as_of=as_of_hint)
    if cached is not None:
        cached.pop("_cache_hit", None)
        cached["cache_hit"] = True
        return cached
    industry_mapping, industry_meta = _industry_map(ctx)
    symbol_concepts, concept_symbols, concept_meta = _concept_map(ctx)
    members = [symbol for symbol, name in industry_mapping.items() if name == industry]
    if not members:
        return {"found": False, "data_gap": f"行业 {industry!r} 不在本地行业分类中。", "source": industry_meta}
    counts: dict[str, int] = {}
    for symbol in members:
        for concept in symbol_concepts.get(symbol, set()):
            counts[concept] = counts.get(concept, 0) + 1
    items = []
    for concept, count in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:8]:
        items.append({
            "id": f"concept:{concept}",
            "name": concept,
            "stock_count_in_industry": count,
            "concept_total_members": len(concept_symbols.get(concept, set())),
            "overlap_pct": round(count / len(members) * 100, 2) if members else 0.0,
            "is_broad": len(concept_symbols.get(concept, set())) >= 1000,
        })
    result = {
        "found": bool(items),
        "industry": industry,
        "industry_member_count": len(members),
        "items": items,
        "as_of": as_of_hint,
        "source": {"industry": industry_meta, "concept": concept_meta},
        "cache_hit": False,
        "note": "按行业内成员覆盖概念的数量排序；大宽泛概念（如融资融券）仍会出现在前列，引用时结合成员数判断。",
    }
    if result["found"]:
        payload = {k: v for k, v in result.items() if k != "cache_hit"}
        _cache_put(ctx, "industry_concepts", f"{industry}|{as_of_hint or 'unknown'}", payload, as_of=as_of_hint, ttl_seconds=1800)
    return result


def _open_cb_db(ctx: ToolContext):
    """优先打开调用方数据目录下的 cb.db，测试/多环境不被全局路径串库。"""
    import sqlite3

    from app.services import convertible_bond_data as cb_data

    path = (ctx.data_dir / "convertible_bond" / "cb.db") if ctx.data_dir is not None else None
    if path is not None and path.exists():
        conn = sqlite3.connect(path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn
    return cb_data._conn()


def _is_active_cb(row: dict[str, Any], as_of: str) -> bool:
    """判断转债在 as_of 是否仍存续。

    只做静态字段过滤：已摘牌、已到期、已过赎回日、剩余规模 <=0 都算不存续。
    强赎公告是否已发布不在这张表里，涉及交易判断仍需 get_cb_terms/get_cb_detail。
    """
    for field in ("delist_date", "maturity_dt", "redeem_dt"):
        value = str(row.get(field) or "").strip()[:10]
        if value and value < as_of:
            return False
    try:
        amount = float(row.get("curr_iss_amt"))
    except (TypeError, ValueError):
        return False
    return amount > 0


def _active_cb_items(
    rows: list[Any],
    *,
    as_of: str,
    limit: int,
) -> tuple[list[dict[str, Any]], int, int]:
    """把 cb_instruments 行过滤成存续转债，按剩余规模降序截断。"""
    dict_rows = [dict(row) for row in rows]
    active = [row for row in dict_rows if _is_active_cb(row, as_of)]
    active.sort(key=lambda row: (-float(row.get("curr_iss_amt") or 0.0), str(row.get("code") or "")))
    items = [
        {
            "id": f"cb:{row['code']}",
            "code": row["code"],
            "name": row["name"],
            "stock_code": row["stock_code"],
            "stock_name": row["stock_name"],
            "rating": row["rating"],
            "curr_iss_amt": row["curr_iss_amt"],
            "list_date": row["list_date"],
            "maturity_dt": row.get("maturity_dt"),
            "redeem_dt": row.get("redeem_dt"),
            "status": "active",
        }
        for row in active[: max(1, min(20, int(limit)))]
    ]
    return items, len(active), len(dict_rows) - len(active)


def _industry_related_cb(ctx: ToolContext, industry: str, *, limit: int = 8) -> dict[str, Any]:
    """行业成员对应的可转债；用于行业→转债的跨菜单关系。"""
    from app.services import convertible_bond_data as cb_data

    industry_mapping, industry_meta = _industry_map(ctx)
    members = [symbol for symbol, name in industry_mapping.items() if name == industry]
    if not members:
        return {"found": False, "data_gap": f"行业 {industry!r} 不在本地行业分类中。", "source": industry_meta}
    codes = [symbol.split(".")[0] for symbol in members]
    placeholders = ",".join("?" for _ in codes)
    as_of = _latest_panel_as_of(ctx, "kline_daily_enriched") or ""
    conn = None
    try:
        conn = _open_cb_db(ctx)
        rows = conn.execute(
            f"SELECT code,name,stock_code,stock_name,rating,curr_iss_amt,list_date,delist_date,maturity_dt,redeem_dt "
            f"FROM cb_instruments WHERE stock_code IN ({placeholders}) "
            f"ORDER BY curr_iss_amt DESC, code",
            tuple(codes),
        ).fetchall()
    except Exception as exc:
        return {"found": False, "data_gap": f"可转债库读取失败: {type(exc).__name__}: {exc}"[:120], "source": industry_meta}
    finally:
        if conn is not None:
            conn.close()
    items, active_count, excluded_count = _active_cb_items(rows, as_of=as_of, limit=limit)
    return {
        "found": bool(items),
        "industry": industry,
        "items": items,
        "matched_total": len(rows),
        "active_count": active_count,
        "excluded_count": excluded_count,
        "as_of": as_of,
        "source": {"industry": industry_meta, "cb": "convertible_bond/cb.db"},
        "note": (
            "只列存续转债（未摘牌、未到期、未过赎回日、剩余规模>0），"
            "已摘牌/已到期/规模为空的记录不回显；按正股所属东财行业匹配，不按转债自身行业。"
        ),
    }


def _concept_related_cb(ctx: ToolContext, concept: str, *, limit: int = 8) -> dict[str, Any]:
    """概念成分股对应的可转债；打通「概念→成分股→转债」。"""
    from app.services import convertible_bond_data as cb_data

    _, concept_symbols, meta = _concept_map(ctx)
    members = concept_symbols.get(concept)
    if not members:
        return {"found": False, "data_gap": f"概念 {concept!r} 不在本地概念快照中。", "source": meta}
    codes = sorted({symbol.split(".")[0] for symbol in members if symbol})
    if not codes:
        return {"found": False, "data_gap": f"概念 {concept!r} 没有可识别的股票代码。", "source": meta}
    placeholders = ",".join("?" for _ in codes)
    as_of = _latest_panel_as_of(ctx, "kline_daily_enriched") or ""
    conn = None
    try:
        conn = _open_cb_db(ctx)
        rows = conn.execute(
            f"SELECT code,name,stock_code,stock_name,rating,curr_iss_amt,list_date,delist_date,maturity_dt,redeem_dt "
            f"FROM cb_instruments WHERE stock_code IN ({placeholders}) "
            f"ORDER BY curr_iss_amt DESC, code",
            tuple(codes),
        ).fetchall()
    except Exception as exc:
        return {"found": False, "data_gap": f"可转债库读取失败: {type(exc).__name__}: {exc}"[:120], "source": meta}
    finally:
        if conn is not None:
            conn.close()
    items, active_count, excluded_count = _active_cb_items(rows, as_of=as_of, limit=limit)
    return {
        "found": bool(items),
        "concept": concept,
        "member_count": len(members),
        "items": items,
        "matched_total": len(rows),
        "active_count": active_count,
        "excluded_count": excluded_count,
        "as_of": as_of,
        "source": {"concept": meta, "cb": "convertible_bond/cb.db"},
        "note": (
            "按概念成分股的正股代码匹配存续转债；只列未摘牌、未到期、未过赎回日、剩余规模>0 的券，"
            "已摘牌/已到期记录不回显。同一正股多只转债会分别列出。"
        ),
    }


def _stock_concepts(ctx: ToolContext, symbol: str, *, limit: int = 8) -> dict[str, Any]:
    """个股所属概念，按概念成员数升序（更具体的主题优先，宽泛标签靠后）。"""
    symbol_concepts, concept_symbols, meta = _concept_map(ctx)
    concepts = symbol_concepts.get(symbol)
    if not concepts:
        return {"found": False, "data_gap": f"股票 {symbol} 不在本地概念快照中。", "source": meta}
    items = []
    for concept in sorted(concepts, key=lambda name: (len(concept_symbols.get(name, set())), name))[: max(1, limit)]:
        member_count = len(concept_symbols.get(concept, set()))
        items.append({
            "id": f"concept:{concept}",
            "name": concept,
            "member_count": member_count,
            "is_broad": member_count >= 1000,
        })
    return {
        "found": True,
        "symbol": symbol,
        "items": items,
        "as_of": _latest_panel_as_of(ctx, "kline_daily_enriched"),
        "source": meta,
        "note": "概念标签数量通常多于行业；这里按成员数升序取更具体的主题。",
    }


def _industry_map(ctx: ToolContext) -> tuple[dict[str, str], dict[str, Any]]:
    """symbol → 行业；优先东财行业（覆盖更全），缺失时回退同花顺行业。"""
    if ctx.data_dir is None:
        return {}, {"found": False, "reason": "数据目录未就绪。"}
    em = ctx.data_dir / "ext_data" / "ext_hy_em" / "part.parquet"
    ths = ctx.data_dir / "ext_data" / "ext_hy_ths" / "part.parquet"
    path = em if em.exists() else ths
    source = "东财行业 ext_hy_em" if path == em else "同花顺行业 ext_hy_ths"
    if not path.exists():
        return {}, {"found": False, "reason": "缺少行业分类表 ext_hy_em / ext_hy_ths。"}
    col = "所属行业" if path == em else "所属同花顺行业"
    schema = pl.read_parquet_schema(path)
    if "symbol" not in schema or col not in schema:
        return {}, {"found": False, "reason": f"{source} 缺少 symbol/{col} 列。"}
    df = pl.read_parquet(path, columns=["symbol", col])
    df = df.filter(
        pl.col(col).is_not_null()
        & (pl.col(col).cast(pl.Utf8).str.strip_chars() != "")
        & (pl.col(col).cast(pl.Utf8) != "-")
    )
    mapping = dict(zip(df["symbol"].cast(pl.Utf8).to_list(), df[col].cast(pl.Utf8).to_list()))
    return mapping, {
        "found": bool(mapping),
        "source": source,
        "path": str(path.relative_to(ctx.data_dir)),
        "coverage_symbols": len(mapping),
    }


def _stock_change_map(ctx: ToolContext, df: pl.DataFrame) -> dict[str, dict[str, Any]]:
    """最新交易日 symbol → close / change_pct（用面板里的前一交易日收盘计算）。"""
    if df.is_empty() or "symbol" not in df.columns or "close" not in df.columns:
        return {}
    cols = [c for c in ("symbol", "date", "close") if c in df.columns]
    rows = df.select(cols).sort(["symbol", "date"] if "date" in cols else ["symbol"]).to_dicts()
    last: dict[str, dict[str, Any]] = {}
    prev: dict[str, dict[str, Any]] = {}
    for row in rows:
        symbol = str(row.get("symbol") or "")
        if not symbol:
            continue
        prev[symbol] = last.get(symbol) or {}
        last[symbol] = row
    out: dict[str, dict[str, Any]] = {}
    for symbol, row in last.items():
        close = _finite_float(row.get("close"))
        prev_close = _finite_float(prev.get(symbol, {}).get("close"))
        pct = round((close / prev_close - 1) * 100, 2) if close and prev_close else None
        out[symbol] = {"close": close, "change_pct": pct}
    return out


def _industry_crowding(ctx: ToolContext, industry: str, *, include_members: bool = False) -> dict[str, Any]:
    """行业成交额占比/排名/前5集中度；与 market_metrics 的行业拥挤度同源。"""
    industry = str(industry or "").strip()
    as_of_hint = _latest_panel_as_of(ctx, "kline_daily_enriched")
    cache_key = f"{industry}|{int(include_members)}|{as_of_hint or 'unknown'}"
    cached = _cache_get(ctx, "industry_crowding", cache_key, as_of=as_of_hint)
    if cached is not None:
        cached.pop("_cache_hit", None)
        cached["cache_hit"] = True
        return cached

    mapping, meta = _industry_map(ctx)
    if not mapping:
        return {"found": False, "data_gap": meta.get("reason") or "缺少行业分类表。", "source": meta}
    df, as_of = _load_stock_panel(ctx, 2)
    latest_date = df["date"].max()
    current = df.filter(pl.col("date") == latest_date).select(
        [c for c in ("symbol", "amount", "close") if c in df.columns]
    )
    if current.is_empty() or "amount" not in current.columns:
        return {"found": False, "data_gap": "最新交易日缺少 amount 列。", "source": meta}
    changes = _stock_change_map(ctx, df)
    hy = pl.DataFrame(
        {"symbol": list(mapping.keys()), "industry": list(mapping.values())},
        schema={"symbol": pl.Utf8, "industry": pl.Utf8},
    )
    current = current.join(hy, on="symbol", how="left")
    current = current.filter(pl.col("industry").is_not_null())
    total_stocks = len(df.filter(pl.col("date") == latest_date))
    agg = (
        current.group_by("industry")
        .agg([
            pl.col("amount").cast(pl.Float64, strict=False).sum().alias("amount"),
            pl.len().alias("stock_count"),
        ])
        .sort("amount", descending=True)
    )
    total_amount = float(agg["amount"].sum() or 0.0)
    if total_amount <= 0:
        return {"found": False, "data_gap": "行业成交额合计为 0。", "source": meta}
    agg = agg.with_columns((pl.col("amount") / total_amount * 100).alias("share_pct"))
    top5 = agg.head(5)
    rows = agg.to_dicts()
    target = next((row for row in rows if row.get("industry") == industry), None)
    members: list[dict[str, Any]] = []
    if include_members:
        member_rows = (
            current.filter(pl.col("industry") == industry)
            .sort("amount", descending=True)
            .head(8)
            .to_dicts()
        )
        for row in member_rows:
            symbol = str(row.get("symbol") or "")
            quote = changes.get(symbol, {})
            members.append({
                "symbol": symbol,
                "close": quote.get("close"),
                "change_pct": quote.get("change_pct"),
                "amount_yi": round(float(row.get("amount") or 0) / 1e8, 2),
            })
    result: dict[str, Any] = {
        "found": target is not None,
        "as_of": as_of,
        "source": meta,
        "industry_count": len(rows),
        "matched_stock_count": len(current),
        "total_stock_count": total_stocks,
        "coverage_pct": round(len(current) / total_stocks * 100, 2) if total_stocks else 0.0,
        "total_amount_yi": round(total_amount / 1e8, 2),
        "concentration_top5_pct": round(float(top5["share_pct"].sum() or 0.0), 2),
        "top5": [
            {"industry": r.get("industry"), "share_pct": round(float(r.get("share_pct") or 0), 2)}
            for r in top5.to_dicts()
        ],
        "target": None,
        "members": members,
        "cache_hit": False,
        "note": (
            "关系里的行业分类优先用东财行业（覆盖更全、粒度更细）；"
            "市场指标页「前5行业成交占比」用同花顺行业。两者不是同一张分类表，"
            "page_metric 单独给出页面口径，不能把两边的占比直接相等。"
        ),
    }
    # 页面指标口径另列，避免把东财行业占比和同花顺行业曲线混为一谈。
    try:
        from app.services import market_metrics

        series = market_metrics.build_series(ctx.data_dir, "ind_conc5")
        srows = series.get("rows") or []
        anns = series.get("annotations") or []
        if srows:
            result["page_metric"] = {
                "key": "ind_conc5",
                "name": "前5行业成交占比",
                "value": srows[-1].get("value"),
                "as_of": srows[-1].get("date"),
                "top5_names": anns[-1].get("text") if anns else None,
            }
    except Exception:
        pass
    if target is not None:
        rank = next(i for i, row in enumerate(rows, start=1) if row.get("industry") == industry)
        result["target"] = {
            "industry": industry,
            "amount_yi": round(float(target.get("amount") or 0) / 1e8, 2),
            "share_pct": round(float(target.get("share_pct") or 0), 2),
            "rank": rank,
            "stock_count": int(target.get("stock_count") or 0),
        }
    else:
        result["data_gap"] = f"行业 {industry!r} 不在本地行业分类中，无法计算成交占比。"
    if result.get("found"):
        payload = {k: v for k, v in result.items() if k != "cache_hit"}
        _cache_put(ctx, "industry_crowding", cache_key, payload, as_of=as_of_hint, ttl_seconds=1800)
    return result


def _index_performance(ctx: ToolContext, symbol: str) -> dict[str, Any]:
    """指数近 1/5/20 日涨跌，以及当日成交额。"""
    if ctx.data_dir is None:
        return {"found": False, "data_gap": "数据目录未就绪。"}
    as_of_hint = _latest_panel_as_of(ctx, "kline_index_daily")
    cache_key = f"{symbol}|{as_of_hint or 'unknown'}"
    cached = _cache_get(ctx, "index_performance", cache_key, as_of=as_of_hint)
    if cached is not None:
        cached.pop("_cache_hit", None)
        cached["cache_hit"] = True
        return cached
    files = sorted(
        (ctx.data_dir / "kline_index_daily").glob("date=*/part.parquet"),
        key=lambda p: p.parent.name,
    )[-25:]
    if not files:
        return {"found": False, "data_gap": "本地暂无 kline_index_daily 数据。"}
    frames = []
    for path in files:
        cols = [c for c in ("symbol", "date", "close", "amount") if c in pl.read_parquet_schema(path)]
        frames.append(pl.read_parquet(path, columns=cols))
    df = pl.concat(frames, how="diagonal_relaxed").filter(pl.col("symbol") == symbol).sort("date")
    if df.is_empty():
        return {"found": False, "data_gap": f"指数 {symbol} 没有本地日线。"}

    def _ret(n: int) -> float | None:
        if df.height <= n:
            return None
        base = _finite_float(df["close"][-n - 1])
        last = _finite_float(df["close"][-1])
        return round((last / base - 1) * 100, 2) if base and last else None

    last_close = _finite_float(df["close"][-1])
    prev_close = _finite_float(df["close"][-2]) if df.height > 1 else None
    result = {
        "found": True,
        "symbol": symbol,
        "name": _INDEX_NAMES.get(symbol, symbol),
        "as_of": str(df["date"][-1]),
        "close": last_close,
        "change_pct": round((last_close / prev_close - 1) * 100, 2) if last_close and prev_close else None,
        "return_5d_pct": _ret(5),
        "return_20d_pct": _ret(20),
        "amount_yi": round(float(df["amount"][-1] or 0) / 1e8, 2) if "amount" in df.columns else None,
        "source": "kline_index_daily",
        "cache_hit": False,
    }
    _cache_put(ctx, "index_performance", cache_key, result, as_of=as_of_hint, ttl_seconds=1800)
    return result


def _metric_rows(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for cat in data.get("categories") or []:
        for row in cat.get("metrics") or []:
            key = str(row.get("key") or "")
            if key:
                out[key] = row
    return out


def _index_market_links(ctx: ToolContext, symbol: str) -> dict[str, Any]:
    """指数对应的市场指标读数，以及前5%集中度与指数的近期相关性。"""
    from app.services import market_metrics

    if ctx.data_dir is None:
        return {"found": False, "data_gap": "数据目录未就绪。"}
    as_of_hint = _latest_panel_as_of(ctx, "kline_index_daily")
    cache_key = f"{symbol}|{as_of_hint or 'unknown'}"
    cached = _cache_get(ctx, "index_market_links", cache_key, as_of=as_of_hint)
    if cached is not None:
        cached.pop("_cache_hit", None)
        cached["cache_hit"] = True
        return cached
    overview = market_metrics.build_overview(ctx.data_dir)
    rows = _metric_rows(overview)
    metrics = []
    for key in _RELATION_METRIC_KEYS:
        row = rows.get(key)
        if not row:
            continue
        metrics.append({
            "key": key,
            "name": row.get("name"),
            "value": row.get("value"),
            "unit": row.get("unit") or "",
            "heat_pct": row.get("heat_pct"),
            "pct_roll": row.get("pct_roll"),
            "signal": row.get("signal") or "",
            "as_of": row.get("as_of"),
        })
    corr = None
    short = _INDEX_CORR_SHORT.get(symbol)
    if short:
        try:
            series = market_metrics.build_series(ctx.data_dir, "tc_top5_share")
            panel = series.get("correlation") or {}
            item = next((i for i in panel.get("items") or [] if i.get("short") == short), None)
            if item:
                corr = {
                    "metric": "tc_top5_share",
                    "metric_name": "前5%成交占比",
                    "index": short,
                    **item,
                    "window": panel.get("window"),
                    "recent": panel.get("recent"),
                }
        except Exception as exc:  # 相关性只是补充，失败不阻断主关系
            corr = {"error": f"{type(exc).__name__}: {exc}"[:100]}
    result = {
        "found": bool(metrics),
        "as_of": overview.get("as_of"),
        "readout": overview.get("readout"),
        "metrics": metrics,
        "tc_top5_correlation": corr,
        "data_gap": None if metrics else "本地暂无市场指标数据。",
        "cache_hit": False,
    }
    if result["found"]:
        payload = {k: v for k, v in result.items() if k != "cache_hit"}
        _cache_put(ctx, "index_market_links", cache_key, payload, as_of=as_of_hint, ttl_seconds=900)
    return result


def _evaluate_custom_signals(
    ctx: ToolContext,
    holdings: list[dict[str, Any]],
) -> dict[str, Any]:
    """在最新交易日评估启用的自定义信号，返回命中的持仓。"""
    from app.strategy import custom_signals

    if ctx.data_dir is None:
        return {"signals": [], "data_gaps": ["数据目录未就绪。"]}
    signals = [s for s in custom_signals.load_all(ctx.data_dir) if s.get("enabled") is not False]
    if not signals:
        return {"signals": [], "data_gaps": ["信号库为空或没有启用中的自定义信号。"]}
    max_shift = 0
    for sig in signals:
        for cond in sig.get("conditions") or []:
            max_shift = max(max_shift, int(cond.get("leftDays", 0) or 0), int(cond.get("rightDays", 0) or 0))
    days = min(90, max(30, max_shift + 3))
    try:
        # 信号依赖 ma20 / vol_ratio 等预计算列；原始分区只有行情列，优先走仓库 enriched 历史。
        panel, as_of = _load_stock_panel(ctx, 1)
        history = None
        if ctx.repo is not None and as_of:
            try:
                history = ctx.repo.get_enriched_history(date.fromisoformat(as_of), days)
            except Exception:
                history = None
        if history is None or history.is_empty():
            panel, as_of = _load_stock_panel(ctx, days)
        else:
            panel = history
            as_of = str(panel["date"].max())
        from app.factors.ext_factors import attach_ext_columns

        panel = attach_ext_columns(panel, include_snapshot=True, data_dir=ctx.data_dir)
        exprs = custom_signals.build_expressions(signals)
        injected = custom_signals.inject(panel, exprs)
        latest = injected.filter(pl.col("date") == injected["date"].max())
    except Exception as exc:
        return {"signals": [], "as_of": None, "data_gaps": [f"信号评估失败: {type(exc).__name__}: {exc}"[:140]]}

    holding_codes = {str(h.get("symbol") or ""): h for h in holdings if h.get("symbol")}
    out: list[dict[str, Any]] = []
    gaps: list[str] = []
    for sig in signals:
        col = custom_signals.column_name(str(sig.get("id") or ""))
        if col not in latest.columns:
            gaps.append(f"信号「{sig.get('name') or sig.get('id')}」缺少依赖字段，未评估。")
            out.append({
                "id": sig.get("id"),
                "name": sig.get("name"),
                "kind": sig.get("kind"),
                "evaluated": False,
                "market_hit_count": None,
                "holdings_hit": [],
            })
            continue
        hit = latest.filter(pl.col(col).fill_null(False)).select("symbol")
        hit_codes = set(hit["symbol"].to_list())
        matched = []
        for symbol, holding in holding_codes.items():
            if symbol not in hit_codes:
                continue
            matched.append({
                "symbol": symbol,
                "name": holding.get("name") or "",
                "weight_pct": holding.get("holding_weight_pct"),
                "market_value": holding.get("market_value"),
            })
        out.append({
            "id": sig.get("id"),
            "name": sig.get("name"),
            "kind": sig.get("kind"),
            "evaluated": True,
            "market_hit_count": len(hit_codes),
            "holdings_hit": matched,
        })
    return {"signals": out, "as_of": as_of, "data_gaps": gaps}


def _get_entity_relations(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """按白名单实体类型查询跨菜单关系：转债→正股→行业、股票→行业/转债、行业拥挤度、指数→市场指标。"""
    from app.services import convertible_bond_data as cb_data

    entity_type = str(args.get("entity_type") or "").strip().lower()
    if entity_type in {"bond", "convertible", "可转债", "转债"}:
        entity_type = "cb"
    if entity_type in {"股指", "指数"}:
        entity_type = "index"
    if entity_type in {"概念", "题材", "板块"}:
        entity_type = "concept"
    if entity_type not in {"cb", "stock", "industry", "index", "concept"}:
        raise ValueError("entity_type 必须是 cb/stock/industry/index/concept。")
    limit = _clamp(args.get("limit"), 1, 20, 8)
    raw_value = str(args.get("code") or "").strip()
    resolution = _registry_resolve(ctx, entity_type, raw_value)
    if resolution and resolution.get("ambiguous"):
        return {
            "entity": {"type": entity_type, "id": None, "name": raw_value, "as_of": resolution.get("as_of")},
            "relations": [],
            "candidates": resolution.get("candidates") or [],
            "data_gaps": [resolution.get("reason") or "实体名称有歧义。"],
            "note": "实体名命中多个候选，未猜测；请改用更完整名称或代码。",
        }
    registry_info: dict[str, Any] | None = None
    aliases: list[str] = []
    if resolution and resolution.get("found"):
        registry_info = {
            "id": resolution.get("id"),
            "matched_by": (resolution.get("registry") or {}).get("matched_by"),
            "matched_alias": (resolution.get("registry") or {}).get("matched_alias"),
            "alias_count": (resolution.get("registry") or {}).get("alias_count"),
            "registry_as_of": resolution.get("as_of"),
        }
        aliases = list(resolution.get("aliases") or [])
    data_gaps: list[str] = []
    relations: list[dict[str, Any]] = []

    if entity_type == "cb":
        if resolution and resolution.get("found"):
            code = str(resolution.get("code") or raw_value)
        else:
            if raw_value and not re.fullmatch(r"\d{6}", raw_value):
                raise ValueError(f"无法识别可转债 {raw_value!r}；请用 6 位转债代码或转债名称。")
            code = _cb_code(raw_value)
        detail = cb_data.bond_detail(code)
        if not detail:
            return {
                "entity": {"type": "cb", "id": f"cb:{code}", "code": code, "name": None, "as_of": None},
                "relations": [],
                "data_gaps": [f"本地快照没有转债 {code}；可能代码有误或尚未入库。"],
                "note": "没有关系可返回，未使用外部数据补齐。",
            }
        stock_code = str(detail.get("stock_code") or "").strip()
        stock_symbol = _stock_symbol_from_code(stock_code) if stock_code else ""
        industry = ""
        mapping, industry_meta = _industry_map(ctx)
        if stock_symbol:
            industry = mapping.get(stock_symbol, "")
            if not industry and registry_info:
                reg = _registry(ctx)
                if reg is not None:
                    try:
                        rels = reg.relations(f"stock:{stock_symbol}", kinds=["belongs_to_industry"], limit=1)
                        if rels:
                            industry = str((rels[0].get("target") or {}).get("name") or "")
                            industry_meta = {"found": True, "source": rels[0].get("source")}
                    except Exception:
                        pass
        if not stock_symbol:
            data_gaps.append("转债快照缺少正股代码，无法建立正股关系。")
        if stock_symbol and not industry:
            data_gaps.append("正股不在本地行业分类中，行业拥挤度无法计算。")
        if stock_symbol:
            changes = {}
            try:
                panel, _ = _load_stock_panel(ctx, 2)
                changes = _stock_change_map(ctx, panel)
            except Exception as exc:
                data_gaps.append(f"正股行情读取失败: {type(exc).__name__}: {exc}"[:120])
            quote = changes.get(stock_symbol, {})
            relations.append({
                "relation": "has_underlying_stock",
                "target": {
                    "type": "stock",
                    "id": f"stock:{stock_symbol}",
                    "symbol": stock_symbol,
                    "name": detail.get("stock_name"),
                    "close": quote.get("close"),
                    "change_pct": quote.get("change_pct"),
                },
                "as_of": detail.get("trade_date"),
                "source": "convertible_bond/cb.db",
            })
        if industry:
            relations.append({
                "relation": "belongs_to_industry",
                "target": {"type": "industry", "id": f"industry:{industry}", "name": industry},
                "as_of": detail.get("trade_date"),
                "source": industry_meta.get("source"),
            })
            crowding = _industry_crowding(ctx, industry)
            if crowding.get("found"):
                relations.append({
                    "relation": "industry_crowding",
                    "target": {
                        "type": "industry",
                        "id": f"industry:{industry}",
                        "name": industry,
                        "share_pct": (crowding.get("target") or {}).get("share_pct"),
                        "rank": (crowding.get("target") or {}).get("rank"),
                        "industry_concentration_top5_pct": crowding.get("concentration_top5_pct"),
                        "top5": crowding.get("top5"),
                        "page_metric": crowding.get("page_metric"),
                        "cache_hit": crowding.get("cache_hit"),
                    },
                    "as_of": crowding.get("as_of"),
                    "source": f"kline_daily_enriched + {(crowding.get('source') or {}).get('source') or '东财行业'}",
                })
                data_gaps.extend([g for g in [crowding.get("data_gap")] if g])
            else:
                data_gaps.append(crowding.get("data_gap") or "行业拥挤度不可用。")
        if stock_symbol:
            concepts = _stock_concepts(ctx, stock_symbol, limit=limit)
            if concepts.get("found"):
                relations.append({
                    "relation": "underlying_belongs_to_concept",
                    "target": {"type": "stock_concepts", "id": f"stock:{stock_symbol}:concepts"},
                    "items": concepts.get("items") or [],
                    "as_of": concepts.get("as_of"),
                    "source": (concepts.get("source") or {}).get("source"),
                })
            elif (concepts.get("source") or {}).get("found"):
                data_gaps.append(concepts.get("data_gap") or "正股概念关系不可用。")
        entity = {
            "type": "cb",
            "id": f"cb:{code}",
            "code": code,
            "name": detail.get("name") or (resolution or {}).get("name"),
            "aliases": aliases[:8],
            "registry": registry_info,
            "as_of": detail.get("trade_date"),
            "source": "convertible_bond/cb.db",
            "facts": {
                "price": detail.get("price"),
                "stock_price": detail.get("stock_price"),
                "convert_value": detail.get("convert_value"),
                "premium_rt": detail.get("premium_rt"),
                "dblow": detail.get("dblow"),
                "dblow_rank": detail.get("dblow_rank"),
                "dblow_total": detail.get("dblow_total"),
                "rating": detail.get("rating"),
                "curr_iss_amt": detail.get("curr_iss_amt"),
                "redeem_dt": detail.get("redeem_dt"),
                "flags": detail.get("flags"),
            },
        }
    elif entity_type == "stock":
        if resolution and resolution.get("found"):
            symbol = str(resolution.get("symbol") or "")
        else:
            upper = raw_value.upper()
            if raw_value and not re.fullmatch(r"\d{6}(\.(SH|SZ|BJ))?", upper):
                raise ValueError(f"无法识别股票 {raw_value!r}；请用 6 位代码、带后缀代码或股票名称。")
            symbol = _stock_symbol_from_code(raw_value)
        panel, as_of = _load_stock_panel(ctx, 2)
        changes = _stock_change_map(ctx, panel)
        quote = changes.get(symbol, {})
        if not quote:
            data_gaps.append(f"最新快照没有股票 {symbol}。")
        name = str((resolution or {}).get("name") or "")
        if not name and ctx.repo is not None:
            try:
                name = ctx.repo.get_name_map([symbol]).get(symbol, "")
            except Exception:
                name = ""
        mapping, industry_meta = _industry_map(ctx)
        industry = mapping.get(symbol, "")
        if not industry and registry_info:
            reg = _registry(ctx)
            if reg is not None:
                try:
                    rels = reg.relations(f"stock:{symbol}", kinds=["belongs_to_industry"], limit=1)
                    if rels:
                        industry = str((rels[0].get("target") or {}).get("name") or "")
                        industry_meta = {"found": True, "source": rels[0].get("source")}
                except Exception:
                    pass
        if industry:
            relations.append({
                "relation": "belongs_to_industry",
                "target": {"type": "industry", "id": f"industry:{industry}", "name": industry},
                "as_of": as_of,
                "source": industry_meta.get("source"),
            })
            crowding = _industry_crowding(ctx, industry)
            if crowding.get("found"):
                relations.append({
                    "relation": "industry_crowding",
                    "target": {
                        "type": "industry",
                        "id": f"industry:{industry}",
                        "name": industry,
                        "share_pct": (crowding.get("target") or {}).get("share_pct"),
                        "rank": (crowding.get("target") or {}).get("rank"),
                        "industry_concentration_top5_pct": crowding.get("concentration_top5_pct"),
                        "page_metric": crowding.get("page_metric"),
                        "cache_hit": crowding.get("cache_hit"),
                    },
                    "as_of": crowding.get("as_of"),
                    "source": f"kline_daily_enriched + {(crowding.get('source') or {}).get('source') or '东财行业'}",
                })
            else:
                data_gaps.append(crowding.get("data_gap") or "行业拥挤度不可用。")
        else:
            data_gaps.append("股票不在本地行业分类中。")
        concepts = _stock_concepts(ctx, symbol, limit=limit)
        if concepts.get("found"):
            relations.append({
                "relation": "belongs_to_concept",
                "target": {"type": "stock_concepts", "id": f"stock:{symbol}:concepts"},
                "items": concepts.get("items") or [],
                "as_of": concepts.get("as_of"),
                "source": (concepts.get("source") or {}).get("source"),
            })
        elif (concepts.get("source") or {}).get("found"):
            data_gaps.append(concepts.get("data_gap") or "概念关系不可用。")
        # 同一正股的可转债
        try:
            code = symbol.split(".")[0]
            with cb_data._conn() as conn:
                bonds = conn.execute(
                    "SELECT code, name FROM cb_instruments WHERE stock_code=? ORDER BY code LIMIT ?",
                    (code, limit),
                ).fetchall()
            for bond in bonds:
                relations.append({
                    "relation": "has_convertible_bond",
                    "target": {
                        "type": "cb",
                        "id": f"cb:{bond['code']}",
                        "code": bond["code"],
                        "name": bond["name"],
                    },
                    "as_of": as_of,
                    "source": "convertible_bond/cb.db",
                })
        except Exception as exc:
            data_gaps.append(f"可转债关系读取失败: {type(exc).__name__}: {exc}"[:120])
        entity = {
            "type": "stock",
            "id": f"stock:{symbol}",
            "symbol": symbol,
            "name": name or symbol,
            "aliases": aliases[:8],
            "registry": registry_info,
            "as_of": as_of,
            "source": "kline_daily_enriched",
            "facts": {"close": quote.get("close"), "change_pct": quote.get("change_pct")},
        }
    elif entity_type == "industry":
        if resolution and resolution.get("found"):
            industry = str(resolution.get("name") or raw_value)
        else:
            industry = raw_value
        if not industry:
            raise ValueError("industry 需要行业名称，如 银行 / 半导体。")
        crowding = _industry_crowding(ctx, industry, include_members=True)
        if crowding.get("found"):
            relations.append({
                "relation": "industry_crowding",
                "target": {
                    "type": "industry",
                    "id": f"industry:{industry}",
                    "name": industry,
                    "share_pct": (crowding.get("target") or {}).get("share_pct"),
                    "rank": (crowding.get("target") or {}).get("rank"),
                    "industry_concentration_top5_pct": crowding.get("concentration_top5_pct"),
                    "top5": crowding.get("top5"),
                    "page_metric": crowding.get("page_metric"),
                    "cache_hit": crowding.get("cache_hit"),
                },
                "as_of": crowding.get("as_of"),
                "source": f"kline_daily_enriched + {(crowding.get('source') or {}).get('source') or '东财行业'}",
            })
            if crowding.get("members"):
                relations.append({
                    "relation": "top_members",
                    "target": {"type": "stock_group", "id": f"industry:{industry}:top_members"},
                    "items": crowding.get("members")[:limit],
                    "as_of": crowding.get("as_of"),
                    "source": "kline_daily_enriched",
                })
        else:
            data_gaps.append(crowding.get("data_gap") or "行业拥挤度不可用。")
        related_concepts = _industry_concepts(ctx, industry)
        if related_concepts.get("found"):
            relations.append({
                "relation": "related_concepts",
                "target": {"type": "concept_group", "id": f"industry:{industry}:concepts"},
                "items": related_concepts.get("items") or [],
                "as_of": related_concepts.get("as_of"),
                "source": (related_concepts.get("source") or {}).get("concept", {}).get("source"),
            })
        elif (related_concepts.get("source") or {}).get("concept", {}).get("found"):
            data_gaps.append(related_concepts.get("data_gap") or "行业概念关系不可用。")
        related_cb = _industry_related_cb(ctx, industry, limit=limit)
        if related_cb.get("found"):
            relations.append({
                "relation": "related_convertible_bonds",
                "target": {
                    "type": "cb_group",
                    "id": f"industry:{industry}:cb",
                    "matched_total": related_cb.get("matched_total"),
                    "active_count": related_cb.get("active_count"),
                    "excluded_count": related_cb.get("excluded_count"),
                    "filter": "active_only",
                },
                "items": related_cb.get("items") or [],
                "as_of": related_cb.get("as_of"),
                "source": "convertible_bond/cb.db",
            })
        entity = {
            "type": "industry",
            "id": f"industry:{industry}",
            "name": industry,
            "aliases": aliases[:8],
            "registry": registry_info,
            "as_of": crowding.get("as_of"),
            "source": f"{(crowding.get('source') or {}).get('source') or '东财行业'} + kline_daily_enriched",
        }
    elif entity_type == "concept":
        if resolution and resolution.get("found"):
            concept = str(resolution.get("name") or raw_value)
        else:
            concept = raw_value
        if not concept:
            raise ValueError("concept 需要概念名称，如 人形机器人 / 智算中心（AIDC）。")
        crowding = _concept_crowding(ctx, concept, include_members=True)
        if crowding.get("found"):
            relations.append({
                "relation": "concept_crowding",
                "target": {
                    "type": "concept",
                    "id": f"concept:{concept}",
                    "name": concept,
                    "member_count": crowding.get("member_count"),
                    "matched_stock_count": crowding.get("matched_stock_count"),
                    "amount_yi": crowding.get("amount_yi"),
                    "share_pct": crowding.get("share_pct"),
                    "median_change_pct": crowding.get("median_change_pct"),
                    "median_return_5d_pct": crowding.get("median_return_5d_pct"),
                    "cache_hit": crowding.get("cache_hit"),
                },
                "as_of": crowding.get("as_of"),
                "source": (crowding.get("source") or {}).get("source"),
            })
            if crowding.get("top_members"):
                relations.append({
                    "relation": "top_members",
                    "target": {"type": "stock_group", "id": f"concept:{concept}:top_members"},
                    "items": crowding.get("top_members")[:limit],
                    "as_of": crowding.get("as_of"),
                    "source": "kline_daily_enriched",
                })
            if crowding.get("related_industries"):
                relations.append({
                    "relation": "related_industries",
                    "target": {"type": "industry_group", "id": f"concept:{concept}:industries"},
                    "items": crowding.get("related_industries")[:limit],
                    "as_of": crowding.get("as_of"),
                    "source": "东财行业 + 概念成员",
                })
            related_cb = _concept_related_cb(ctx, concept, limit=limit)
            if related_cb.get("found"):
                relations.append({
                    "relation": "related_convertible_bonds",
                    "target": {
                        "type": "cb_group",
                        "id": f"concept:{concept}:cb",
                        "matched_total": related_cb.get("matched_total"),
                        "active_count": related_cb.get("active_count"),
                        "excluded_count": related_cb.get("excluded_count"),
                        "filter": "active_only",
                    },
                    "items": related_cb.get("items") or [],
                    "as_of": related_cb.get("as_of"),
                    "source": "概念成员正股 + convertible_bond/cb.db",
                })
            elif (related_cb.get("source") or {}).get("found"):
                data_gaps.append(related_cb.get("data_gap") or "概念成员中未匹配到存续转债。")
        else:
            data_gaps.append(crowding.get("data_gap") or "概念拥挤度不可用。")
        entity = {
            "type": "concept",
            "id": f"concept:{concept}",
            "name": concept,
            "aliases": aliases[:8],
            "registry": registry_info,
            "as_of": crowding.get("as_of"),
            "source": (crowding.get("source") or {}).get("source"),
            "facts": {
                "member_count": crowding.get("member_count"),
                "matched_stock_count": crowding.get("matched_stock_count"),
                "amount_yi": crowding.get("amount_yi"),
                "share_pct": crowding.get("share_pct"),
                "median_change_pct": crowding.get("median_change_pct"),
                "median_return_5d_pct": crowding.get("median_return_5d_pct"),
            },
        }
    else:
        if resolution and resolution.get("found"):
            symbol = str(resolution.get("symbol") or "")
        else:
            symbol = _index_symbol(raw_value)
        perf = _index_performance(ctx, symbol)
        links = _index_market_links(ctx, symbol)
        if not perf.get("found"):
            data_gaps.append(perf.get("data_gap") or "指数行情不可用。")
        if links.get("found"):
            relations.append({
                "relation": "index_market_context",
                "target": {
                    "type": "market_metrics",
                    "id": "market:metrics",
                    "metrics": links.get("metrics"),
                    "readout": links.get("readout"),
                    "cache_hit": links.get("cache_hit"),
                },
                "as_of": links.get("as_of"),
                "source": "market_metrics.parquet",
            })
        else:
            data_gaps.append(links.get("data_gap") or "市场指标不可用。")
        if links.get("tc_top5_correlation"):
            corr = links["tc_top5_correlation"]
            if corr.get("error"):
                data_gaps.append(f"前5%集中度相关性不可用: {corr['error']}")
            else:
                relations.append({
                    "relation": "index_top5_concentration_correlation",
                    "target": {
                        "type": "market_metric",
                        "id": "metric:tc_top5_share",
                        "name": corr.get("metric_name"),
                        "index": corr.get("index"),
                        "pre2020": corr.get("pre2020"),
                        "window2020": corr.get("window2020"),
                        "recent500": corr.get("recent500"),
                        "cache_hit": links.get("cache_hit"),
                    },
                    "as_of": links.get("as_of"),
                    "source": "market_metrics.parquet correlation",
                })
        entity = {
            "type": "index",
            "id": f"index:{symbol}",
            "symbol": symbol,
            "name": perf.get("name") or (resolution or {}).get("name") or _INDEX_NAMES.get(symbol, symbol),
            "aliases": aliases[:8],
            "registry": registry_info,
            "as_of": perf.get("as_of") or links.get("as_of"),
            "source": "kline_index_daily + market_metrics.parquet",
            "facts": {
                "close": perf.get("close"),
                "change_pct": perf.get("change_pct"),
                "return_5d_pct": perf.get("return_5d_pct"),
                "return_20d_pct": perf.get("return_20d_pct"),
                "amount_yi": perf.get("amount_yi"),
            },
        }

    if not relations:
        data_gaps.append("没有建立任何跨菜单关系。")
    return {
        "entity": entity,
        "as_of": entity.get("as_of"),
        "relations": relations[:limit],
        "data_gaps": list(dict.fromkeys(data_gaps)),
        "registry": registry_info,
        "note": (
            "关系来自本地快照和行业分类表；不同关系的 as_of 可能不同，引用数字时逐个标注。"
            "只给事实关联，不直接推断套利收益。"
        ),
    }


def _get_portfolio_overlap(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """持仓→信号→策略重合：组合视角的跨菜单关系。"""
    snapshot = _paper_snapshot(ctx, args.get("account"))
    data_gaps: list[str] = []
    if not snapshot.get("initialized"):
        return {
            "initialized": False,
            "account": snapshot.get("account"),
            "holdings_count": 0,
            "signals": [],
            "strategy": None,
            "links": [],
            "data_gaps": [snapshot.get("note") or "尚未创建模拟盘账户。"],
            "note": "没有持仓就无法计算重合；信号与策略仍可单查。",
        }
    holdings = snapshot.get("holdings") or []
    as_of = snapshot.get("as_of")
    signals = _evaluate_custom_signals(ctx, holdings)
    data_gaps.extend(signals.get("data_gaps") or [])
    strategy: dict[str, Any] | None = None
    strategy_id = str(args.get("strategy_id") or "").strip()
    if strategy_id:
        try:
            raw = _compare_paper_strategy(
                {"strategy_id": strategy_id, "account": args.get("account"), "limit": 20},
                ctx,
            )
            strategy = {
                "id": strategy_id,
                "as_of": raw.get("as_of"),
                "selected_count": raw.get("selected_count"),
                "overlap_count": raw.get("overlap_count"),
                "overlap_ratio_of_holdings_pct": raw.get("overlap_ratio_of_holdings_pct"),
                "overlap_ratio_of_selected_pct": raw.get("overlap_ratio_of_selected_pct"),
                "overlap_weight_pct": raw.get("overlap_weight_pct"),
                "overlap": raw.get("overlap") or [],
                "held_not_selected": raw.get("held_not_selected") or [],
                "selected_not_held": raw.get("selected_not_held") or [],
            }
        except Exception as exc:
            data_gaps.append(f"策略 {strategy_id} 执行失败: {type(exc).__name__}: {exc}"[:140])
    else:
        data_gaps.append("未指定 strategy_id，本次只做持仓→信号关系；策略重合需要传入策略 id。")

    links = []
    hit_signals = [s for s in signals.get("signals") or [] if s.get("holdings_hit")]
    if hit_signals:
        links.append({
            "relation": "holdings_hit_by_signals",
            "target": {"type": "signal_group", "id": "signals:enabled"},
            "items": [
                {"id": s.get("id"), "name": s.get("name"), "holdings_hit": s.get("holdings_hit")}
                for s in hit_signals
            ],
            "as_of": signals.get("as_of") or as_of,
            "source": "custom_signals + paper_positions",
        })
    if strategy:
        links.append({
            "relation": "holdings_overlap_strategy",
            "target": {
                "type": "strategy",
                "id": f"strategy:{strategy_id}",
                "overlap_count": strategy.get("overlap_count"),
                "overlap_weight_pct": strategy.get("overlap_weight_pct"),
            },
            "as_of": strategy.get("as_of") or as_of,
            "source": "paper_positions + strategy engine",
        })
    return {
        "initialized": True,
        "as_of": as_of,
        "account": snapshot.get("account"),
        "holdings_count": len(holdings),
        "holdings": [
            {
                "symbol": h.get("symbol"),
                "name": h.get("name"),
                "weight_pct": h.get("holding_weight_pct"),
                "market_value": h.get("market_value"),
            }
            for h in holdings[:20]
        ],
        "signal_eval_as_of": signals.get("as_of"),
        "signals": signals.get("signals") or [],
        "strategy": strategy,
        "links": links,
        "data_gaps": list(dict.fromkeys(data_gaps)),
        "note": (
            "重合按证券代码精确匹配；权重按持仓市值口径。信号只代表条件在最新交易日成立，"
            "策略只是当日选股，不是买卖指令。"
        ),
    }


def _news_symbol(raw: Any) -> str:
    """消息接口只认 6 位代码；从 600519.SH / 600519 中统一抽代码。"""
    match = re.search(r"(\d{6})", str(raw or ""))
    if not match:
        raise ValueError(f"无效的证券代码: {str(raw or '').strip()!r} (示例: 600519.SH / 600519)")
    return match.group(1)


def _news_full_symbol(raw: Any) -> str:
    """把 6 位代码补成带交易所后缀的 symbol，供本地行情合并使用。"""
    text = str(raw or "").strip().upper()
    if re.search(r"\.(SH|SZ|BJ)$", text):
        return text
    code = _news_symbol(text)
    if code.startswith(("60", "68", "90")):
        return f"{code}.SH"
    if code.startswith(("00", "30", "20")):
        return f"{code}.SZ"
    if code.startswith(("8", "4", "92")):
        return f"{code}.BJ"
    return code


def _news_limit(ctx: ToolContext, args: dict[str, Any], *, free_max: int, pro_max: int, default: int) -> int:
    """消息面基础查询 free 只给摘要条数；pro/admin 放开完整条数。"""
    limit = _clamp(args.get("limit"), 1, pro_max, default)
    if ctx.user:
        from app.services import user_store

        if user_store.effective_role(ctx.user) == user_store.ROLE_FREE:
            return min(limit, free_max)
    return limit


def _news_status(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for source in payload.get("sources") or []:
        if not isinstance(source, dict):
            continue
        row = {
            "name": source.get("name") or "",
            "ok": bool(source.get("ok")),
            "count": int(source.get("count") or 0),
        }
        if not row["ok"]:
            row["error"] = str(source.get("error") or "不可用")[:100]
        rows.append(row)
    return rows


def _news_rows(
    payload: dict[str, Any],
    limit: int,
    *,
    keyword: str = "",
    symbol: str = "",
) -> list[dict[str, Any]]:
    """把公开源条目压成模型可用的有界行；关键词/代码过滤在本地做，避免二次抓取。"""
    keyword_lc = keyword.strip().lower()
    code = ""
    if symbol:
        match = re.search(r"(\d{6})", str(symbol))
        code = match.group(1) if match else ""
    rows: list[dict[str, Any]] = []
    for item in payload.get("items") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        content = str(item.get("content") or "").strip()
        raw_symbols = item.get("symbols") or []
        symbols = []
        codes: set[str] = set()
        for ref in raw_symbols[:5]:
            if not isinstance(ref, dict):
                continue
            sym = str(ref.get("symbol") or "").strip()
            name = str(ref.get("name") or "").strip()
            if not sym:
                continue
            symbols.append({"symbol": sym, "name": name})
            hit = re.search(r"(\d{6})", sym)
            if hit:
                codes.add(hit.group(1))
        if code and (code not in codes and code not in f"{title} {content}"):
            continue
        if keyword_lc and keyword_lc not in f"{title} {content}".lower():
            continue
        rows.append({
            "id": str(item.get("id") or ""),
            "time": str(item.get("time") or ""),
            "title": title[:120],
            "content": content[:180],
            "source": str(item.get("source") or ""),
            "kind": str(item.get("kind") or ""),
            "level": str(item.get("level") or ""),
            "url": str(item.get("url") or ""),
            "symbols": symbols,
        })
        if len(rows) >= limit:
            break
    return rows


def _news_payload(
    payload: dict[str, Any],
    limit: int,
    *,
    kind: str,
    keyword: str = "",
    symbol: str = "",
) -> dict[str, Any]:
    rows = _news_rows(payload, limit, keyword=keyword, symbol=symbol)
    return {
        "kind": kind,
        "as_of": str(payload.get("fetched_at") or ""),
        "returned": len(rows),
        "total_before_filter": len(payload.get("items") or []),
        "items": rows,
        "sources": _news_status(payload),
        "filter": {"keyword": keyword or None, "symbol": symbol or None},
        "note": "公开资讯源聚合，可能存在延迟、重复或口径差异；按时间倒序，不构成投资建议。",
    }


def _get_news_flash(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import news_service

    limit = _news_limit(ctx, args, free_max=30, pro_max=120, default=30)
    raw_sources = str(args.get("sources") or "").strip()
    sources = [s.strip() for s in raw_sources.split(",") if s.strip()] or None
    payload = news_service.flash_news(limit=limit, sources=sources)
    return _news_payload(
        payload,
        limit,
        kind="flash",
        keyword=str(args.get("keyword") or "").strip(),
        symbol=str(args.get("symbol") or "").strip(),
    )


def _get_stock_news(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import news_service

    code = _news_symbol(args.get("symbol"))
    limit = _news_limit(ctx, args, free_max=10, pro_max=50, default=15)
    payload = news_service.stock_news(code, limit=limit)
    result = _news_payload(
        payload,
        limit,
        kind="stock_news",
        keyword=str(args.get("keyword") or "").strip(),
    )
    result["symbol"] = code
    result["name"] = (
        ctx.repo.get_name_map([_news_full_symbol(code)]).get(_news_full_symbol(code), "")
        if ctx.repo is not None
        else ""
    )
    return result


def _get_announcements(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import news_service

    code = _news_symbol(args.get("symbol"))
    limit = _news_limit(ctx, args, free_max=10, pro_max=50, default=15)
    payload = news_service.announcements(code, limit=limit)
    result = _news_payload(
        payload,
        limit,
        kind="announcements",
        keyword=str(args.get("keyword") or "").strip(),
    )
    result["symbol"] = code
    result["name"] = (
        ctx.repo.get_name_map([_news_full_symbol(code)]).get(_news_full_symbol(code), "")
        if ctx.repo is not None
        else ""
    )
    return result


def _industry_lookup(ctx: ToolContext, code: str) -> dict[str, Any] | None:
    """按本地行业快照找个股所属行业；优先同花顺（与行业生命周期页同源），东财兜底。"""
    data_dir = getattr(getattr(ctx.repo, "store", None), "data_dir", None)
    if data_dir is None:
        return None
    candidates = (
        ("ths", Path(data_dir) / "ext_data" / "ext_hy_ths" / "part.parquet", "所属同花顺行业"),
        ("em", Path(data_dir) / "ext_data" / "ext_hy_em" / "part.parquet", "所属行业"),
    )
    for source, path, column in candidates:
        if not path.exists():
            continue
        try:
            df = pl.read_parquet(path, columns=["code", "股票简称", column])
        except Exception:
            continue
        hit = df.filter(pl.col("code").cast(pl.Utf8) == code).head(1)
        if hit.height == 0:
            continue
        row = hit.to_dicts()[0]
        name = str(row.get(column) or "").strip()
        if not name or name == "-":
            continue
        peers_df = df.filter(pl.col(column).cast(pl.Utf8) == name)
        return {
            "name": name,
            "source": source,
            "stock_name": str(row.get("股票简称") or ""),
            "member_count": peers_df.height,
            "peers": [
                str(v) for v in peers_df.head(5).get_column("股票简称").to_list() if v
            ],
        }
    return None


def _get_announcement_impact(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """公告 → 个股 → 行业板块：公告清单 + 个股快照 + 行业阶段/成员，给模型做关联解释。"""
    from app.services import news_service, sector_lifecycle

    code = _news_symbol(args.get("symbol"))
    full_symbol = _news_full_symbol(code)
    limit = _news_limit(ctx, args, free_max=10, pro_max=30, default=15)
    ann_payload = news_service.announcements(code, limit=limit)
    announcements = _news_payload(ann_payload, limit, kind="announcements")
    quote = _quotes_map(ctx, [full_symbol]).get(full_symbol)
    name = (
        ctx.repo.get_name_map([full_symbol]).get(full_symbol, "")
        if ctx.repo is not None
        else ""
    )
    industry = _industry_lookup(ctx, code)
    sector = None
    industry_as_of = None
    if industry:
        data_dir = getattr(getattr(ctx.repo, "store", None), "data_dir", None)
        try:
            life = sector_lifecycle.compute_lifecycle(
                Path(data_dir),
                "industry",
                lookback=60,
                event_days=20,
                source=industry["source"],
            )
            industry_as_of = life.get("date")
            for row in life.get("rows") or []:
                if str(row.get("sector") or "") == industry["name"]:
                    sector = {
                        "sector": row.get("sector"),
                        "stage": row.get("stage"),
                        "stage_label": row.get("stage_label"),
                        "days_in_stage": row.get("days_in_stage"),
                        "metrics": row.get("metrics"),
                        "events": (row.get("events") or [])[:8],
                    }
                    break
        except Exception as exc:  # 板块计算失败不阻断公告查询
            industry["sector_error"] = f"{type(exc).__name__}: {exc}"[:100]
    # 行业生命周期日期来自 polars，可能是 date/Timestamp；统一清洗才能进入 SSE JSON。
    return _clean_obj({
        "symbol": full_symbol,
        "code": code,
        "name": name or (industry or {}).get("stock_name", ""),
        "as_of": announcements.get("as_of"),
        "quote": quote,
        "announcements": announcements,
        "industry": industry,
        "sector": sector,
        "industry_as_of": industry_as_of,
        "note": (
            "公告标题来自交易所披露口径；行业阶段由成分股等权合成，未回溯历史成分。"
            "这里只提供事实关联，不自动判断利好/利空，也不构成买卖建议。"
        ),
    })


def _list_signals(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.strategy.custom_signals import load_all

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    rows = [_clean_obj(r) for r in load_all(ctx.data_dir)[:100]]
    return {"count": len(rows), "rows": rows}


def _run_strategy(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.screener import ScreenerService
    from app.strategy.config import load_override

    repo = _require_repo(ctx)
    if ctx.engine is None:
        raise ValueError("策略引擎未就绪。")
    strategy_id = str(args.get("strategy_id") or "").strip()
    if not strategy_id:
        raise ValueError("strategy_id 不能为空, 可先用 list_strategies 查看。")
    if not ctx.engine.has(strategy_id):
        # 与 run_backtest 同口径: 附带可用 id, 模型一次即可自行修正
        try:
            available = ", ".join(
                str(s.get("id")) for s in ctx.engine.list_strategies()[:12] if s.get("id")
            )
        except Exception:  # 列举失败不影响错误本身
            available = ""
        hint = f"; 可用策略: {available}" if available else "; 可先用 list_strategies 查询"
        raise ValueError(f"策略 {strategy_id} 不存在{hint}")
    svc = ScreenerService(repo)
    as_of = svc.latest_date()
    if as_of is None:
        raise ValueError("本地暂无行情数据, 无法执行策略。")
    overrides = load_override(ctx.data_dir, strategy_id) or {} if ctx.data_dir else {}
    context = svc.build_strategy_context(
        ctx.engine, as_of, [strategy_id], overrides_map={strategy_id: overrides},
    )
    result = ctx.engine.run(strategy_id, context, overrides=overrides or None)
    rows = [_clean_obj(r) for r in (getattr(result, "rows", None) or [])][:30]
    return {
        "strategy_id": strategy_id,
        "as_of": _clean_value(getattr(result, "as_of", as_of)),
        "total": int(getattr(result, "total", 0) or 0),
        "elapsed_ms": round(float(getattr(result, "elapsed_ms", 0.0) or 0.0)),
        "rows": rows,
    }


def _get_factor_values(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    repo = _require_repo(ctx)
    factor = str(args.get("factor") or "").strip()
    if not factor:
        raise ValueError("factor 不能为空, 可先用 list_factors 查看可用因子 id。")
    top = _clamp(args.get("top"), 5, 50, 30)
    descending = str(args.get("direction") or "desc") != "asc"
    df, as_of = repo.get_enriched_latest()
    if df is None or df.is_empty():
        raise ValueError("本地暂无行情数据, 无法读取因子值。")
    if factor not in df.columns:
        raise ValueError(f"因子 {factor} 不在物化列中, 请先用 list_factors 确认因子 id。")
    keep = [c for c in ("symbol", factor, "change_pct") if c in df.columns]
    sub = (
        df.select(keep)
        .drop_nulls(subset=[factor])
        .sort(factor, descending=descending)
        .head(top)
    )
    names = repo.get_name_map(sub["symbol"].to_list()) if sub.height else {}
    rows = _rows(sub, top)
    for row in rows:
        row.setdefault("name", names.get(row.get("symbol"), ""))
    return {"factor": factor, "as_of": _clean_value(as_of), "count": len(rows), "rows": rows}


# ----------------------------------------------------------------
# 动作工具实现 (写操作; 由 chat_service 的确认闸门把守, 未经确认不会到达这里)。
# ----------------------------------------------------------------
def _invalidate_custom_signals(data_dir: Path, repo: Any) -> None:
    """与 api/signals.py 的 _invalidate 同一条失效链, 保证创建后立即可回测。"""
    from app.indicators.pipeline import invalidate_custom_signals
    from app.services import strategy_cache
    from app.strategy import custom_signals

    custom_signals.invalidate_intraday_cache()
    invalidate_custom_signals()
    strategy_cache.clear_cache(data_dir)
    if repo is not None and hasattr(repo, "clear_cache"):
        repo.clear_cache()


_SIGNAL_FIELD_HINT = (
    "常用字段: close/open/high/low/volume/amount/change_pct/turnover_rate/"
    "ma5/ma10/ma20/ma30/ma60/ema5-ema60/macd_dif/macd_dea/macd_hist/"
    "boll_upper/boll_lower/kdj_k/kdj_d/kdj_j/rsi_6/rsi_14/rsi_24/atr_14/"
    "vol_ma5/vol_ma10/vol_ratio_5d/high_60d/low_60d/momentum_5d-60d/"
    "annual_vol_20d/consecutive_limit_ups; 右值数字直接写, 字段引用写 'field:字段名'"
)


def _create_signal_strategy(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.strategy import custom_signals

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    name = str(args.get("name") or "").strip()
    kind = str(args.get("kind") or "entry")
    raw_conditions = args.get("conditions")
    if not isinstance(raw_conditions, list) or not raw_conditions:
        raise ValueError("conditions 不能为空, 每条形如 {left, op, right, leftDays?, rightDays?}。")
    conditions: list[dict[str, Any]] = []
    for i, cond in enumerate(raw_conditions[:8]):
        if not isinstance(cond, dict):
            raise ValueError(f"第 {i + 1} 个条件必须是 {{left, op, right}} 对象。")
        right = cond.get("right")
        if isinstance(right, bool) or right is None or str(right).strip() == "":
            raise ValueError(f"第 {i + 1} 个条件: right 不能为空 (数字或 'field:字段名')。")
        try:
            left_days = int(cond.get("leftDays") or 0)
            right_days = int(cond.get("rightDays") or 0)
        except (TypeError, ValueError):
            raise ValueError(f"第 {i + 1} 个条件: leftDays/rightDays 必须是整数。") from None
        conditions.append({
            "left": str(cond.get("left") or "").strip(),
            "op": str(cond.get("op") or ""),
            "right": str(right),
            "leftDays": left_days,
            "rightDays": right_days,
        })
    # id 由助手生成而非模型给定: 不会覆盖用户已有的同名/同 id 信号
    sig = {
        "id": f"csg_a{uuid.uuid4().hex[:10]}",
        "name": name,
        "kind": kind,
        "conditions": conditions,
        "enabled": True,
        "timeframe": "daily",
        "min_bars": 0,
    }
    try:
        custom_signals.validate(sig)
    except ValueError as exc:
        raise ValueError(f"{exc}。{_SIGNAL_FIELD_HINT}") from exc
    custom_signals.save_one(ctx.data_dir, sig)
    _invalidate_custom_signals(ctx.data_dir, ctx.repo)
    return {
        "created": True,
        "signal": {"id": sig["id"], "name": name, "kind": kind, "conditions": conditions},
        "note": "已写入信号库并默认启用, 可在「信号库」页面查看/编辑/删除; 创建成功后可让用户在策略里引用。",
    }


def _add_to_watchlist(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import watchlist as watchlist_service

    symbol = _validate_symbol(args.get("symbol"))
    note = str(args.get("note") or "").strip()[:80]
    current = watchlist_service.list_symbols()
    if symbol in {str(r.get("symbol")) for r in current}:
        return {
            "added": False,
            "symbol": symbol,
            "total": len(current),
            "note": f"{symbol} 已在自选列表中, 未重复添加。",
        }
    rows = watchlist_service.add(symbol, note=note)
    return {
        "added": True,
        "symbol": symbol,
        "total": len(rows),
        "note": f"已把 {symbol} 加入自选列表(当前共 {len(rows)} 只)。",
    }


# ----------------------------------------------------------------
# 数据完整性与补全 — 检查只读, 补全是动作工具(确认闸门把守)。
# 同步触发复用数据页同一条路径: 盘后管道 / 分钟K扩展 / 财务表调度器,
# 全部后台执行、单飞去重, 工具立即返回, 进度用 get_sync_status 轮询。
# ----------------------------------------------------------------
def _partition_dates(data_dir: Path, subdir: str) -> list[str]:
    """date=YYYY-MM-DD 分区目录扫描 — 与 /api/data/status 同款轻量口径, 不读 parquet。"""
    root = data_dir / subdir
    if not root.exists():
        return []
    dates = [d.name[5:] for d in root.iterdir() if d.is_dir() and d.name.startswith("date=")]
    return sorted(dates)


def _biz_days_behind(latest_iso: str | None, today: date) -> int:
    """数据最新日落后今天约多少个工作日 — 无交易日历, 按周一~周五近似, 节假日会高估。

    数的是最新日之后、截至今天 (含) 的工作日: 周五的数据在周六/周日不算落后。
    """
    if not latest_iso:
        return 0
    try:
        latest = date.fromisoformat(str(latest_iso)[:10])
    except ValueError:
        return 0
    count = 0
    cur = latest
    while cur < today:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            count += 1
    return count


def _coverage_section(dates: list[str]) -> dict[str, Any]:
    if not dates:
        return {"present": False}
    return {"present": True, "earliest_date": dates[0], "latest_date": dates[-1], "trading_days": len(dates)}


def _symbol_coverage(
    ctx: ToolContext, symbol: str, global_daily_latest: str | None, today: date,
) -> dict[str, Any]:
    """单标的覆盖: 近 30 日日K行数/最新日 + 财务报告期, 用于「为什么这只没数据」。"""
    out: dict[str, Any] = {"symbol": symbol}
    if ctx.repo is not None:
        try:
            asset_type = ctx.repo.resolve_asset_type(symbol)
            df = ctx.repo.get_daily_asset(asset_type, symbol, today - timedelta(days=30), today)
            if df is None or df.is_empty():
                out["daily_missing"] = True
                out["latest_daily"] = None
            else:
                last = df.sort("date").tail(1).to_dicts()[0] if "date" in df.columns else {}
                latest = _clean_value(last.get("date"))
                out["latest_daily"] = latest
                out["daily_rows_30d"] = df.height
                out["daily_missing"] = bool(global_daily_latest and latest and str(latest)[:10] < global_daily_latest)
        except Exception as exc:
            out["daily_error"] = str(exc)[:80]
    if ctx.data_dir is not None:
        try:
            from app.services.financial_sync import get_financial_df

            df = get_financial_df(ctx.data_dir, "metrics")
            if df is None or df.is_empty() or "symbol" not in df.columns:
                out["has_financials"] = False
            else:
                sub = df.filter(pl.col("symbol") == symbol)
                out["has_financials"] = not sub.is_empty()
                period = next((c for c in ("period_end", "report_date", "end_date") if c in sub.columns), None)
                if period and sub.height:
                    out["latest_financial_period"] = _clean_value(sub[period].max())
        except Exception:
            pass
    return out


def _check_data_coverage(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services.financial_sync import FINANCIAL_TABLES, get_financial_df
    from app.services.pipeline_jobs import job_store

    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")
    today = cn_today()
    daily = _partition_dates(ctx.data_dir, "kline_daily")
    enriched = _partition_dates(ctx.data_dir, "kline_daily_enriched")
    minute = _partition_dates(ctx.data_dir, "kline_minute")
    daily_latest = daily[-1] if daily else None
    enriched_latest = enriched[-1] if enriched else None

    issues: list[str] = []
    if not daily:
        issues.append("本地没有任何股票日线数据, 请先执行数据同步(盘后管道)。")
    elif _biz_days_behind(daily_latest, today) >= 1:
        behind = _biz_days_behind(daily_latest, today)
        issues.append(f"日线停留在 {daily_latest}, 落后最近工作日约 {behind} 天(节假日可能高估), 建议补全。")
    if daily and not enriched:
        issues.append("指标数据(enriched)尚未生成, 多数分析页与策略依赖它, 建议运行盘后管道。")
    elif daily and enriched and enriched_latest < daily_latest:
        issues.append(f"指标(enriched)停留在 {enriched_latest}, 落后日线 {daily_latest}, 建议重跑盘后管道。")
    if not minute:
        issues.append("本地无分钟K数据(分时图/盘中信号依赖; 未开启分钟同步可忽略)。")

    financials: dict[str, Any] = {}
    any_financial = False
    for table in FINANCIAL_TABLES:
        try:
            df = get_financial_df(ctx.data_dir, table)
        except Exception:
            df = None
        if df is None or df.is_empty():
            financials[table] = {"present": False}
            continue
        any_financial = True
        period = next((c for c in ("period_end", "report_date", "end_date") if c in df.columns), None)
        financials[table] = {
            "present": True,
            "rows": df.height,
            "latest_period": _clean_value(df[period].max()) if period else None,
        }
    if not any_financial:
        issues.append("本地没有任何财务数据, 财务问答需先同步财务表。")

    result: dict[str, Any] = {
        "today": today.isoformat(),
        "daily": _coverage_section(daily),
        "enriched": _coverage_section(enriched),
        "minute": _coverage_section(minute),
        "financials": financials,
        "issues": issues,
    }

    try:
        job_store.reap_stale()
        active_id = job_store.active_id()
    except Exception:
        active_id = None
    if active_id:
        job = job_store.get(active_id) or {}
        result["active_job"] = {
            "job_id": active_id,
            "stage": job.get("stage"),
            "progress": job.get("progress"),
            "status": job.get("status"),
        }

    symbol = str(args.get("symbol") or "").strip()
    if symbol:
        symbol = _validate_symbol(symbol)
        info = _symbol_coverage(ctx, symbol, daily_latest, today)
        result["symbol"] = info
        if info.get("daily_missing"):
            issues.append(
                f"{symbol} 本地日线缺失或停更(最新 {info.get('latest_daily') or '无数据'}), "
                "可先补全数据再分析。"
            )
    return result


# ── 扩展数据表只读问答: 复用数据页 ext_data 的同一条读取链 ──────────

def _ext_table_freshness(data_dir: Path, table_id: str, mode: str) -> dict[str, Any]:
    """扫描分区目录给出数据新鲜度(轻量, 不读 parquet 内容)。

    timeseries: 最新分区日期 + 分区数; snapshot: part.parquet 是否存在。
    """
    if mode == "snapshot":
        exists = (data_dir / "ext_data" / table_id / "part.parquet").exists()
        return {"has_data": exists}
    base = data_dir / "ext_data" / table_id / "timeseries"
    if not base.exists():
        return {"has_data": False}
    dates = sorted(
        d.name[5:] for d in base.iterdir()
        if d.is_dir() and d.name.startswith("date=") and (d / "part.parquet").exists()
    )
    if not dates:
        return {"has_data": False}
    return {"has_data": True, "latest_date": dates[-1], "earliest_date": dates[0], "days": len(dates)}


def _list_ext_tables(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """列出用户配置的扩展数据表: 模式、字段、说明与数据日期。"""
    if ctx.data_dir is None:
        raise ValueError("数据目录不可用")
    from app.services.ext_data import ExtConfigStore

    configs = ExtConfigStore(Path(ctx.data_dir)).load_all()
    tables: list[dict[str, Any]] = []
    for c in configs:
        item: dict[str, Any] = {
            "id": c.id,
            "label": c.label,
            "mode": c.mode,
            "market_level": c.market_level,
            "description": c.description,
            "fields": [{"name": f.name, "dtype": f.dtype, "label": f.label} for f in c.fields],
        }
        item.update(_ext_table_freshness(Path(ctx.data_dir), c.id, c.mode))
        tables.append(item)
    tables.sort(key=lambda t: (not t.get("has_data"), t["id"]))
    result: dict[str, Any] = {"tables": tables, "count": len(tables)}
    if not tables:
        result["note"] = "还没有配置任何扩展数据表; 可在数据页的扩展数据里创建或上传。"
    return result


def _query_ext_table(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """读取一张扩展数据表的行: 支持等值过滤、排序、日期范围, limit 封顶 100。"""
    if ctx.data_dir is None:
        raise ValueError("数据目录不可用")
    from fastapi import HTTPException

    from app.api.ext_data import _apply_row_filters, _apply_row_sort, _read_ext_dataframe
    from app.services.ext_data import ExtConfigStore

    table = str(args.get("table") or "").strip()
    if not table:
        raise ValueError("缺少参数 table (扩展表 id, 可先用 list_ext_tables 查询)")
    config = ExtConfigStore(Path(ctx.data_dir)).get(table)
    if config is None:
        raise ValueError(f"扩展表不存在: {table} (可先用 list_ext_tables 查看全部表)")

    try:
        df, active_date = _read_ext_dataframe(
            config,
            Path(ctx.data_dir),
            str(args["date"]) if args.get("date") else None,
            str(args["start_date"]) if args.get("start_date") else None,
            str(args["end_date"]) if args.get("end_date") else None,
        )
        if args.get("filter"):
            df = _apply_row_filters(df, [str(args["filter"])])
        if args.get("sort"):
            df = _apply_row_sort(df, str(args["sort"]))
    except HTTPException as exc:  # 复用的过滤/排序/日期校验按契约转错误文案
        raise ValueError(str(exc.detail)) from exc

    total = df.height
    limit = max(1, min(100, int(args.get("limit") or 20)))
    rows = [
        {k: _clean_value(v) for k, v in row.items()}
        for row in df.head(limit).to_dicts()
    ]
    result: dict[str, Any] = {
        "id": config.id,
        "label": config.label,
        "mode": config.mode,
        "date": active_date,
        "total": total,
        "returned": len(rows),
        "limit": limit,
        "columns": df.columns,
        "rows": rows,
    }
    if total > len(rows):
        result["note"] = (
            f"共 {total} 行, 只返回前 {len(rows)} 行; 可用 filter=字段:值1|值2 过滤、"
            "sort=字段:desc 排序后再查。"
        )
    return result


def _get_sync_status(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    import contextlib

    from app.services.pipeline_jobs import job_store

    keys = ("id", "status", "stage", "progress", "error", "started_at", "finished_at", "duration_s")
    with contextlib.suppress(Exception):
        job_store.reap_stale()
    out: dict[str, Any] = {"recent_jobs": []}
    active_id = None
    with contextlib.suppress(Exception):
        active_id = job_store.active_id()
    if active_id:
        job = job_store.get(active_id) or {}
        out["active_job"] = {k: _clean_value(job.get(k)) for k in keys if job.get(k) is not None}
    with contextlib.suppress(Exception):
        out["recent_jobs"] = [
            {k: _clean_value(j.get(k)) for k in keys if j.get(k) is not None}
            for j in job_store.list_recent(limit=5)
        ]
    fs = ctx.financial_scheduler
    if fs is not None:
        out["financial_syncing"] = bool(getattr(fs, "is_syncing", False))
        out["financial_last_sync"] = _clean_obj(getattr(fs, "last_sync", None) or {})
    if not active_id and not out.get("financial_syncing"):
        out["note"] = "当前没有正在运行的数据任务。"
    return out


async def _sync_data(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """数据补全(动作工具): 触发后台同步任务并立即返回, 不等待完成。

    kind=pipeline 复用 POST /api/pipeline/run 的触发路径(单飞),
    kind=minute_extend 复用 POST /api/kline/sync_minute 的向前扩展模式,
    kind=financials 复用 POST /api/financials/sync/{table} 的调度器。
    """
    from fastapi import HTTPException

    kind = str(args.get("kind") or "pipeline")
    if kind not in {"pipeline", "financials", "minute_extend"}:
        raise ValueError("kind 必须是 pipeline(盘后管道) / financials(财务表) / minute_extend(扩展分钟K历史) 之一。")
    if ctx.data_dir is None:
        raise ValueError("数据目录未就绪。")

    if kind == "pipeline":
        if ctx.repo is None or ctx.capabilities is None:
            raise ValueError("数据仓库或数据源能力未就绪, 无法启动同步。")
        from app.api.pipeline import trigger_pipeline_job

        trigger = await trigger_pipeline_job(ctx.repo, ctx.capabilities, ctx.quote_service)
        return {
            "started": True,
            "kind": kind,
            "reused": bool(trigger.get("reused")),
            "job_id": trigger.get("job_id"),
            "note": "盘后管道已在后台执行(日K/指标/复权因子/名单, 含已启用的分钟K), "
                    "可用 get_sync_status 查进度; 完成前部分数据会停留在旧交易日。",
        }

    if kind == "minute_extend":
        if ctx.repo is None or ctx.capabilities is None:
            raise ValueError("数据仓库或数据源能力未就绪, 无法启动同步。")
        from app.api.kline import trigger_minute_sync

        days = _clamp(args.get("days"), 30, 1095, 365)
        try:
            trigger = await trigger_minute_sync(
                ctx.repo, ctx.capabilities, override_days=days, extend_flag=True,
            )
        except HTTPException as exc:  # 权限不足等 4xx → 工具错误契约
            raise ValueError(str(getattr(exc, "detail", "") or exc)) from exc
        return {
            "started": True,
            "kind": kind,
            "days": days,
            "reused": trigger.get("status") == "reused",
            "job_id": trigger.get("job_id"),
            "note": f"分钟K向前扩展已启动(目标 {days} 天), 全市场拉取耗时较长, 可用 get_sync_status 轮询进度。",
        }

    fs = ctx.financial_scheduler
    if fs is None:
        raise ValueError("财务同步调度器未就绪(需要数据源的财务数据能力)。")
    from app.services.financial_sync import FINANCIAL_TABLES

    table = str(args.get("table") or "all")
    if table not in {*FINANCIAL_TABLES, "all"}:
        raise ValueError(f"table 必须是 {sorted(FINANCIAL_TABLES)} 之一或 all。")
    target = None if table == "all" else table
    detail = await asyncio.to_thread(fs.trigger, target)
    return {
        "started": True,
        "kind": kind,
        "table": table,
        "detail": _clean_obj(detail),
        "note": "财务表同步已在后台执行(全量需数分钟), 可用 get_sync_status 查看进度。",
    }


# ----------------------------------------------------------------
# 可转债（双低 / 单券 / 打新 / K线）— P1-A 菜单能力
# ----------------------------------------------------------------
_CB_RATINGS = {"AA-", "AA", "AA+", "AAA"}


def _cb_code(value: Any) -> str:
    code = str(value or "").strip()
    if not re.fullmatch(r"\d{5,6}", code):
        raise ValueError(f"无效的转债代码: {code!r}（示例: 128142 / 113052）")
    return code.zfill(6)


def _cb_dual_row(row: dict[str, Any]) -> dict[str, Any]:
    """双低行裁剪 + 单位归一；成交额估算值转亿元，避免模型把元当万元。"""
    out = {
        key: row.get(key)
        for key in (
            "rank", "code", "name", "stock_code", "stock_name", "price", "stock_price",
            "convert_price", "convert_value", "premium_rt", "dblow", "rating",
            "curr_iss_amt", "convert_dt", "maturity_dt", "redeem_dt",
            "adjust_count_days", "stale",
        )
    }
    amount = _finite_float(row.get("amount_est"))
    out["amount_est_yi"] = round(amount / 1e8, 3) if amount is not None else None
    return _clean_obj(out)


def _get_cb_dual_low(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import convertible_bond_data as cb_data

    n = _clamp(args.get("n"), 1, 100, 20)
    min_rating = str(args.get("min_rating") or "AA-").strip().upper()
    if min_rating not in _CB_RATINGS:
        raise ValueError(f"min_rating 必须是 {sorted(_CB_RATINGS)} 之一。")
    price_min = _finite_float(args.get("price_min"))
    price_max = _finite_float(args.get("price_max"))
    price_min = 80.0 if price_min is None else price_min
    price_max = 130.0 if price_max is None else price_max
    if price_min < 0 or price_max > 1000 or price_min >= price_max:
        raise ValueError("价格区间无效：需满足 0 ≤ price_min < price_max ≤ 1000。")
    min_scale = _finite_float(args.get("min_scale"))
    min_scale = 2.0 if min_scale is None else max(0.0, min_scale)
    min_amount = _finite_float(args.get("min_amount"))
    min_amount = 1000.0 if min_amount is None else max(0.0, min_amount)
    exclude_redeem = args.get("exclude_redeem", True)
    exclude_not_convertible = args.get("exclude_not_convertible", True)

    payload = cb_data.dual_low_payload(
        n=n, min_rating=min_rating, price_min=price_min, price_max=price_max,
        min_scale=min_scale, min_amount=min_amount,
        exclude_redeem=bool(exclude_redeem),
        exclude_not_convertible=bool(exclude_not_convertible),
    )
    rows = payload.get("rows") or []
    return {
        "trade_date": payload.get("trade_date"),
        "count": len(rows),
        "pool_count": payload.get("pool_count", len(rows)),
        "n": n,
        "rows": [_cb_dual_row(r) for r in rows[:n]],
        "market_temp": _clean_obj(payload.get("market_temp")),
        "filters": _clean_obj(payload.get("filters")),
        "excluded": _clean_obj(payload.get("excluded") or {}),
        "note": payload.get("note"),
        "error": payload.get("error"),
        "note_units": "价格/转股价值为元；溢价率与双低值为百分点；剩余规模为亿元；amount_est_yi 为亿元（volume×close 估算，仅展示）。",
    }


def _get_cb_detail(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import convertible_bond_data as cb_data

    code = _cb_code(args.get("code"))
    detail = cb_data.bond_detail(code)
    if not detail:
        return {"code": code, "note": "本地快照没有该转债；可能代码有误或尚未入库。", "rows": []}
    amount = _finite_float(detail.get("amount_est"))
    return {
        "code": detail.get("code"),
        "name": detail.get("name"),
        "stock_code": detail.get("stock_code"),
        "stock_name": detail.get("stock_name"),
        "trade_date": detail.get("trade_date"),
        "market_trade_date": detail.get("market_trade_date"),
        "stale": detail.get("stale"),
        "price": detail.get("price"),
        "stock_price": detail.get("stock_price"),
        "convert_price": detail.get("convert_price"),
        "convert_value": detail.get("convert_value"),
        "premium_rt": detail.get("premium_rt"),
        "dblow": detail.get("dblow"),
        "dblow_rank": detail.get("dblow_rank"),
        "dblow_total": detail.get("dblow_total"),
        "amount_est_yi": round(amount / 1e8, 3) if amount is not None else None,
        "rating": detail.get("rating"),
        "curr_iss_amt": detail.get("curr_iss_amt"),
        "issue_scale": detail.get("issue_scale"),
        "convert_dt": detail.get("convert_dt"),
        "maturity_dt": detail.get("maturity_dt"),
        "redeem_dt": detail.get("redeem_dt"),
        "list_date": detail.get("list_date"),
        "delist_date": detail.get("delist_date"),
        "days_to_maturity": detail.get("days_to_maturity"),
        "days_to_convert": detail.get("days_to_convert"),
        "terms_available": bool(detail.get("redeem_tc") or detail.get("adjust_tc") or detail.get("put_tc")),
        "flags": _clean_obj(detail.get("flags")),
        "kline_last_date": detail.get("kline_last_date"),
        "kline_rows": detail.get("kline_rows"),
        "note_units": "价格/转股价值为元；溢价率与双低值为百分点；剩余规模为亿元；amount_est_yi 为亿元（估算，仅展示）。",
    }


def _get_cb_terms(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import convertible_bond_data as cb_data

    code = _cb_code(args.get("code"))
    detail = cb_data.bond_detail(code)
    if not detail:
        return {"code": code, "note": "本地快照没有该转债，无法读取条款。", "terms": {}}
    terms = {
        "redeem_tc": detail.get("redeem_tc"),
        "adjust_tc": detail.get("adjust_tc"),
        "put_tc": detail.get("put_tc"),
    }
    return {
        "code": detail.get("code"),
        "name": detail.get("name"),
        "stock_name": detail.get("stock_name"),
        "trade_date": detail.get("trade_date"),
        "stale": detail.get("stale"),
        "terms": terms,
        "redeem_dt": detail.get("redeem_dt"),
        "maturity_dt": detail.get("maturity_dt"),
        "convert_dt": detail.get("convert_dt"),
        "days_to_maturity": detail.get("days_to_maturity"),
        "flags": _clean_obj(detail.get("flags")),
        "note": "条款原文来自东财可转债列表；只做条款摘录，不构成是否强赎/下修的判断。",
    }


def _get_cb_ipo_calendar(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import convertible_bond as cb_service

    stage = str(args.get("stage") or "all").strip().upper()
    if stage not in {"ALL", "10", "20", "50", "80", "90", "N", "L"}:
        raise ValueError("stage 必须是 all/10/20/50/80/90/N/L 之一。")
    query = str(args.get("q") or "").strip().upper()
    limit = _clamp(args.get("limit"), 1, 50, 20)

    payload = cb_service.ipo_view(
        cb_service.get_ipo_payload(force=False),
        include_listed=stage == "L",
    )
    rows = list(payload.get("rows") or [])
    if stage != "ALL":
        rows = [r for r in rows if str(r.get("stage") or "").upper() == stage]
    if query:
        rows = [
            r for r in rows
            if query in str(r.get("bond_id") or "").upper()
            or query in str(r.get("bond_nm") or "").upper()
            or query in str(r.get("stock_id") or "").upper()
            or query in str(r.get("stock_nm") or "").upper()
            or query in str(r.get("display_name") or "").upper()
        ]

    def _score(v: Any) -> float:
        number = _finite_float(v)
        return number if number is not None else -1.0

    rows.sort(
        key=lambda r: (
            int(r.get("stage_rank") or 0),
            _score(r.get("score") if r.get("score") is not None else r.get("score_base")),
        ),
        reverse=True,
    )
    matched = len(rows)
    out: list[dict[str, Any]] = []
    for r in rows[:limit]:
        lifecycle = r.get("lifecycle") or {}
        out.append(_clean_obj({
            "bond_id": r.get("bond_id"),
            "bond_nm": r.get("bond_nm"),
            "display_name": r.get("display_name"),
            "stock_id": r.get("stock_id"),
            "stock_nm": r.get("stock_nm"),
            "stage": r.get("stage"),
            "stage_label": r.get("stage_label"),
            "progress_text": r.get("progress_text"),
            "progress_dt": r.get("progress_dt"),
            "record_dt": r.get("record_dt"),
            "apply_date": r.get("apply_date"),
            "list_date": r.get("list_date"),
            "rating": r.get("rating"),
            "issue_scale_yi": r.get("amount"),
            "score": r.get("score"),
            "score_base": r.get("score_base"),
            "trend_score": r.get("trend_score"),
            "trend_flag": r.get("trend_flag"),
            "cb_amount": r.get("cb_amount"),
            "pma_rt": r.get("pma_rt"),
            "apply10": r.get("apply10"),
            "lucky_draw_rt": r.get("lucky_draw_rt"),
            "good_flags": r.get("good_flags"),
            "risk_flags": r.get("risk_flags"),
            "progress_full": r.get("progress_full"),
            "lifecycle": {
                key: lifecycle.get(key)
                for key in (
                    "status", "agree_dt", "record_dt", "apply_date", "list_date",
                    "agree_next_open", "record_open", "apply_open", "list_open_stock",
                    "list_open_cb", "trend_flag", "trend_score",
                )
            },
        }))
    body: dict[str, Any] = {
        "fetched_at": payload.get("fetched_at"),
        "stale": payload.get("stale"),
        "partial": payload.get("partial", False),
        "source": payload.get("source"),
        "stage": stage,
        "matched": matched,
        "count": len(out),
        "limit": limit,
        "summary": _clean_obj(payload.get("summary") or {}),
        "rows": out,
        "disclaimer": payload.get("disclaimer"),
        "note_units": "issue_scale_yi 为发行规模（亿元）；cb_amount 为百元含权（元/100 元正股市值）；pma_rt 为现价比转股价（%）；score 为综合评分。",
    }
    if payload.get("coverage_note"):
        body["coverage_note"] = payload.get("coverage_note")
    if payload.get("error"):
        body["error"] = payload.get("error")
    if not out:
        body["note"] = "当前筛选没有待发转债；可放宽 stage 或 q。"
    return body


def _get_cb_kline(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from app.services import convertible_bond_data as cb_data

    code = _cb_code(args.get("code"))
    days = _clamp(args.get("days"), 30, 400, 120)
    rows = cb_data.bond_kline(code, days=days)
    detail = cb_data.bond_detail(code) or {}
    name = str(detail.get("name") or "")
    if not rows:
        return {"code": code, "name": name, "count": 0, "rows": [], "note": "本地没有该转债日线，可能尚未回补或已退市。"}
    result: dict[str, Any] = {
        "code": code,
        "name": name,
        "count": len(rows),
        "rows": _clean_obj(rows),
        "kline_last_date": rows[-1].get("trade_date") or rows[-1].get("date"),
        "note_units": "OHLC 为元，volume 为源接口口径；日K图由前端自动渲染。",
    }
    chart = _daily_kline_chart_payload(code, name, rows)
    if chart is not None:
        result["charts"] = [chart]
    return result


_LOCAL_TOOLS: dict[str, Callable[[dict[str, Any], ToolContext], Any]] = {
    "get_stock_quote": _get_stock_quote,
    "get_stock_daily": _get_stock_daily,
    "get_stock_analysis": _get_stock_analysis,
    "get_cb_dual_low": _get_cb_dual_low,
    "get_cb_detail": _get_cb_detail,
    "get_cb_terms": _get_cb_terms,
    "get_cb_ipo_calendar": _get_cb_ipo_calendar,
    "get_cb_kline": _get_cb_kline,
    "get_financials": _get_financials,
    "get_equity_links": _get_equity_links,
    "get_watchlist": _get_watchlist,
    "get_market_overview": _get_market_overview,
    "get_indices": _get_indices,
    "get_sector_rotation": _get_sector_rotation,
    "get_regime": _get_regime,
    "get_daily_review": _get_daily_review,
    "get_market_indicators": _get_market_indicators,
    "get_entity_relations": _get_entity_relations,
    "get_portfolio_overlap": _get_portfolio_overlap,
    "get_abnormal": _get_abnormal,
    "get_lots": _get_lots,
    "get_paper_portfolio": _get_paper_portfolio,
    "compare_paper_strategy": _compare_paper_strategy,
    "get_news_flash": _get_news_flash,
    "get_stock_news": _get_stock_news,
    "get_announcements": _get_announcements,
    "get_announcement_impact": _get_announcement_impact,
    "list_signals": _list_signals,
    "run_strategy": _run_strategy,
    "get_factor_values": _get_factor_values,
    "create_signal_strategy": _create_signal_strategy,
    "add_to_watchlist": _add_to_watchlist,
    "check_data_coverage": _check_data_coverage,
    "list_ext_tables": _list_ext_tables,
    "query_ext_table": _query_ext_table,
    "get_sync_status": _get_sync_status,
    "sync_data": _sync_data,
}


def _schema(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def _local_tool_schemas() -> list[dict[str, Any]]:
    return [
        _schema(
            "get_stock_quote",
            "查询一只或多只股票(≤50)的实时行情快照: 最新价、涨跌幅、成交额、换手率、振幅等。",
            {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "证券代码数组, 如 ['600519.SH', '300750.SZ']",
                },
            },
            ["symbols"],
        ),
        _schema(
            "get_stock_daily",
            "查询个股日线行情(近 N 个交易日, ≤500): OHLCV、涨跌幅、换手率与常用均线。",
            {
                "symbol": {"type": "string", "description": "证券代码, 如 600519.SH"},
                "days": {"type": "integer", "description": "返回最近 N 个交易日 (10-500, 默认 60)"},
            },
            ["symbol"],
        ),
        _schema(
            "get_stock_analysis",
            "个股分析: 基于 120 日日线计算 11 类关键价位(支撑/压力/枢轴/布林等)与文字摘要, 附最新行情快照。",
            {"symbol": {"type": "string", "description": "证券代码"}},
            ["symbol"],
        ),
        _schema(
            "get_cb_dual_low",
            "可转债双低榜单（双低页口径）: 按双低值升序返回前 N 只，附价格中位数/溢价率中位数/折价券数量。"
            "双低值 = 价格(元)+溢价率(百分点)；默认只保留评级≥AA-、价格 80-130、剩余规模≥2亿、"
            "成交额≥1000万、排除强赎与未进转股期的券。",
            {
                "n": {"type": "integer", "description": "返回前 N 只 (1-100, 默认 20)"},
                "min_rating": {"type": "string", "enum": ["AA-", "AA", "AA+", "AAA"], "description": "最低评级, 默认 AA-"},
                "price_min": {"type": "number", "description": "价格下限（元），默认 80"},
                "price_max": {"type": "number", "description": "价格上限（元），默认 130"},
                "min_scale": {"type": "number", "description": "剩余规模下限（亿元），默认 2"},
                "min_amount": {"type": "number", "description": "成交额下限（万元，估算口径），默认 1000"},
                "exclude_redeem": {"type": "boolean", "description": "排除已公告强赎，默认 true"},
                "exclude_not_convertible": {"type": "boolean", "description": "排除未进转股期，默认 true"},
            },
            [],
        ),
        _schema(
            "get_cb_detail",
            "单只可转债基础快照: 价格、正股价、转股价、转股价值、溢价率、双低值及全市场排名、"
            "评级、剩余规模、转股/到期/强赎日期、距到期天数与状态标记。code 为 5-6 位转债代码。",
            {"code": {"type": "string", "description": "转债代码, 如 128142 / 113052"}},
            ["code"],
        ),
        _schema(
            "get_cb_terms",
            "单只可转债条款（Pro）: 强赎/下修/回售条款原文、强赎登记日、到期与转股日期、"
            "是否已公告强赎/是否在转股期/是否折价。只摘录条款，不替用户判断是否强赎或下修。",
            {"code": {"type": "string", "description": "转债代码, 如 128142"}},
            ["code"],
        ),
        _schema(
            "get_cb_ipo_calendar",
            "可转债打新助手（上市前）: 待发转债的阶段、评分、发行规模、百元含权、现价比转股价、"
            "股权登记日/申购日/上市日、抢权与风险标记。stage: 10=董事会预案 20=股东大会批准 "
            "50=交易所受理 80=上市委通过 90=同意注册 N=发行公告·申购。",
            {
                "stage": {"type": "string", "enum": ["all", "10", "20", "50", "80", "90", "N", "L"], "description": "阶段筛选, 默认 all; L=已上市(默认隐藏)"},
                "q": {"type": "string", "description": "按转债/正股代码或名称模糊搜索"},
                "limit": {"type": "integer", "description": "返回行数 (1-50, 默认 20)"},
            },
            [],
        ),
        _schema(
            "get_cb_kline",
            "单只可转债日线（本地 cb_kline_daily）: OHLCV, 附前端蜡烛图。用于回答某只转债最近走势。",
            {
                "code": {"type": "string", "description": "转债代码, 如 128142"},
                "days": {"type": "integer", "description": "最近 N 根日线 (30-400, 默认 120)"},
            },
            ["code"],
        ),
        _schema(
            "get_financials",
            "查询个股财务报表数据(本地已同步的最近几个报告期)。table: metrics(核心指标)/income(利润)/balance_sheet(资产负债)/cash_flow(现金流)/shares(股本)。",
            {
                "symbol": {"type": "string", "description": "证券代码"},
                "table": {"type": "string", "enum": ["metrics", "income", "balance_sheet", "cash_flow", "shares"], "description": "报表类型, 默认 metrics"},
                "periods": {"type": "integer", "description": "最近 N 个报告期 (1-8, 默认 4)"},
            },
            ["symbol"],
        ),
        _schema(
            "get_equity_links",
            "股权关联(实控人/十大股东口径): 传 symbol 查该股的实控人、集团规模、关联公司与十大股东; "
            "传 group 查实控人集团及其成员标的; 两个都给就一起返回。"
            "关系来自东方财富 F10 季度快照, 权重只表示关系强弱, 不代表涨跌相关性。",
            {
                "symbol": {"type": "string", "description": "股票代码(600519.SH / 600519)或股票名称, 如 中航光电"},
                "group": {"type": "string", "description": "实控人名称关键字, 如 航空工业 / 国资委 / 中国诚通"},
                "limit": {"type": "integer", "description": "关联公司/集团返回条数 (3-20, 默认 10)"},
            },
            [],
        ),
        _schema(
            "get_watchlist",
            "查询用户的自选股列表(含备注), 并合并最新价与今日涨跌幅, 用于回答「我的自选表现如何」。",
            {},
            [],
        ),
        _schema(
            "get_market_overview",
            "市场总览(看板首页口径): 指数、涨跌家数、成交额、涨停/连板梯队、涨跌幅分布、均线趋势占比、情绪雷达与领涨领跌/活跃榜。无参数。",
            {},
            [],
        ),
        _schema(
            "get_indices",
            "查询指数实时行情表(上证/深证/创业板/科创50 等), 返回点位与涨跌幅。",
            {},
            [],
        ),
        _schema(
            "get_sector_rotation",
            "盘中板块轮动(概念/行业分析页口径): 活跃板块榜、板块切换事件与资金流向排名。",
            {
                "kind": {"type": "string", "enum": ["concept", "industry"], "description": "板块维度, 默认 concept"},
                "top": {"type": "integer", "description": "榜单数量 (10-50, 默认 20)"},
            },
            [],
        ),
        _schema(
            "get_regime",
            "市场环境(regime)时序: 最近 N 日的强弱状态、情绪分、连板高度、晋级率/封板率与情绪周期阶段。",
            {"days": {"type": "integer", "description": "最近 N 个交易日 (1-120, 默认 30)"}},
            [],
        ),
        _schema(
            "get_daily_review",
            "读取已归档的 AI 大盘复盘报告(复盘页口径): 日期、摘要、情绪分/标签、内容摘录与可复盘日期列表。"
            "只读归档，不触发生成；无归档时明确返回 found=false。",
            {
                "as_of": {"type": "string", "description": "复盘日期 YYYY-MM-DD；为空取最新一条"},
                "max_chars": {"type": "integer", "description": "正文摘录上限 (300-4000, 默认 1200)"},
            },
            [],
        ),
        _schema(
            "get_market_indicators",
            "市场指标库(市场指标页口径): 逃顶抄底、风格轮动、波动率趋势、资金流动性、行业拥挤度的"
            "最新值、近5年滚动分位、冷热信号与分档；默认按极端分位排序。",
            {
                "category": {
                    "type": "string",
                    "enum": ["all", "trap", "style", "trend", "flow", "crowd"],
                    "description": "分类, 默认 all",
                },
                "metric": {"type": "string", "description": "指标 key 或名称关键词，如 tc_top5_share / 前5%成交占比"},
                "limit": {"type": "integer", "description": "返回指标数 (1-60, 默认 30)"},
            },
            [],
        ),
        _schema(
            "get_entity_relations",
            "跨菜单实体关系(Pro): 按白名单实体类型查询稳定 ID 与事实关系。"
            "cb=转债→正股→行业/概念/同正股转债；stock=股票→行业/概念/同正股转债；"
            "industry=行业成交占比/排名/前5集中度/龙头成员/关联概念/行业内转债；"
            "concept=概念成分数/成交额及全A占比/涨跌中位数/龙头成员/行业重叠；"
            "index=指数近1/5/20日表现、关联市场指标读数、前5%集中度与指数的近期相关性。"
            "只返回本地快照已有关系，缺什么写进 data_gaps，不推断套利收益。",
            {
                "entity_type": {
                    "type": "string",
                    "enum": ["cb", "stock", "industry", "index"],
                    "description": "实体类型：cb 转债 / stock 股票 / industry 行业 / index 指数",
                },
                "code": {
                    "type": "string",
                    "description": "实体标识：转债 6 位代码、股票代码、行业名称、概念名称(如 人形机器人)、指数代码或名称",
                },
                "limit": {"type": "integer", "description": "关系条数上限 (1-20, 默认 8)"},
            },
            ["entity_type", "code"],
        ),
        _schema(
            "get_portfolio_overlap",
            "跨菜单持仓重合(Pro): 模拟盘持仓→启用中的自定义信号命中→指定策略选股重合。"
            "返回命中持仓、重合名单、持仓/策略重合比例、重合仓位与各自漏掉的标的；"
            "未指定 strategy_id 时只做持仓→信号，策略部分写入 data_gaps。",
            {
                "account": {"type": "string", "description": "模拟盘账户 id，可选；默认 default 或第一个账户"},
                "strategy_id": {"type": "string", "description": "策略 id，可选；传入时执行策略并计算重合"},
            },
            [],
        ),
        _schema(
            "get_abnormal",
            "异动监控: intraday=盘中异动(涨停/炸板/跌停/新高新低/放量), overview=交易所异动规则偏离总览。",
            {
                "kind": {"type": "string", "enum": ["intraday", "overview"], "description": "默认 intraday"},
                "limit": {"type": "integer", "description": "返回行数上限 (10-200, 默认 50)"},
            },
            [],
        ),
        _schema(
            "get_lots",
            "查询用户的持仓提醒(lots): 持仓数量、成本、目标/止损幅度, 合并最新价与今日涨跌幅。",
            {},
            [],
        ),
        _schema(
            "get_paper_portfolio",
            "查询用户模拟盘账户（模拟盘页口径）: 账户列表、所选账户现金/总资产/累计盈亏、持仓及权重、"
            "集中度(前1/前3权重与HHI)、FIFO 回合统计(胜率/盈亏比/回撤)、净值摘要与未成交订单。"
            "account 为空时优先 default，否则取最早创建的账户。",
            {"account": {"type": "string", "description": "模拟盘账户 id，可先用本工具不带参数查看账户列表"}},
            [],
        ),
        _schema(
            "compare_paper_strategy",
            "跨菜单分析（Pro）: 执行一个选股策略，并与当前模拟盘持仓按证券代码比较，返回重合名单、"
            "重合占持仓/策略比例、重合市值权重，以及「持仓但策略未选」「策略选中但未持仓」两侧清单。"
            "用于回答「我的持仓和新策略重合多少」。",
            {
                "strategy_id": {"type": "string", "description": "策略 id，可先用 list_strategies 查询"},
                "account": {"type": "string", "description": "模拟盘账户 id，为空时优先 default"},
                "limit": {"type": "integer", "description": "每类清单返回行数 (1-100, 默认 30)"},
            },
            ["strategy_id"],
        ),
        _schema(
            "get_news_flash",
            "市场快讯（消息面页多源聚合）: 东财/财联社/新浪/同花顺，按时间倒序，"
            "可按关键词或证券代码过滤。返回条目、来源可用状态与抓取时间。",
            {
                "limit": {"type": "integer", "description": "返回条数 (免费最多 30，专业版最多 120)"},
                "sources": {"type": "string", "description": "逗号分隔: em,cls,sina,ths；留空=全部"},
                "keyword": {"type": "string", "description": "标题/正文关键词过滤，可选"},
                "symbol": {"type": "string", "description": "按证券代码过滤快讯，如 600519"},
            },
            [],
        ),
        _schema(
            "get_stock_news",
            "个股新闻（东财财经媒体报道口径）: 按 6 位证券代码查询最近新闻，"
            "返回标题、摘要、来源、时间与原文链接。",
            {
                "symbol": {"type": "string", "description": "证券代码, 如 600519.SH 或 600519"},
                "limit": {"type": "integer", "description": "返回条数 (免费最多 10，专业版最多 50)"},
                "keyword": {"type": "string", "description": "标题/摘要关键词过滤，可选"},
            },
            ["symbol"],
        ),
        _schema(
            "get_announcements",
            "个股公告（交易所披露口径）: 按 6 位证券代码查询公告标题、披露时间与原文链接；"
            "只返回标题级信息，正文需用户打开原文核对。",
            {
                "symbol": {"type": "string", "description": "证券代码, 如 600519.SH 或 600519"},
                "limit": {"type": "integer", "description": "返回条数 (免费最多 10，专业版最多 50)"},
                "keyword": {"type": "string", "description": "公告标题关键词过滤，可选"},
            },
            ["symbol"],
        ),
        _schema(
            "get_announcement_impact",
            "公告影响分析（Pro 跨菜单）: 拉取个股公告，关联个股快照、所属行业/板块成员"
            "与该行业当前生命周期阶段（seed/ignite/accel/climax/ebb）、近 3/5 日涨幅、"
            "量比与涨停家数。用于回答「这条公告影响哪些板块」。",
            {
                "symbol": {"type": "string", "description": "公告对应证券代码, 如 600519.SH 或 600519"},
                "limit": {"type": "integer", "description": "公告返回条数 (1-30, 默认 15)"},
            },
            ["symbol"],
        ),
        _schema(
            "list_signals",
            "检索用户自定义信号的目录(信号库页): 名称、表达式、分组与启用状态。",
            {},
            [],
        ),
        _schema(
            "run_strategy",
            "以最新交易日报酬面执行一个选股策略并返回命中标的列表(≤30 行)。strategy_id 可先用 list_strategies 查询。",
            {"strategy_id": {"type": "string", "description": "策略 id"}},
            ["strategy_id"],
        ),
        _schema(
            "get_factor_values",
            "查询某因子在最新交易日的全市场取值排名(Top N), 附股票名称与今日涨跌幅。factor 用因子 id, 可先用 list_factors 查询。",
            {
                "factor": {"type": "string", "description": "因子 id"},
                "top": {"type": "integer", "description": "返回前 N 名 (5-50, 默认 30)"},
                "direction": {"type": "string", "enum": ["desc", "asc"], "description": "排序方向, 默认 desc(从大到小)"},
            },
            ["factor"],
        ),
        _schema(
            "create_signal_strategy",
            "在信号库创建一个自定义信号(动作工具, 须用户在确认卡上确认后才执行)。"
            "把交易思路翻译成声明式条件: 白名单字段 + 比较运算符, 多条件之间为 AND。"
            "字段如 close/open/high/low/volume/change_pct/turnover_rate/ma5/ma10/ma20/ma60/"
            "macd_dif/macd_dea/macd_hist/boll_upper/boll_lower/kdj_k/kdj_d/kdj_j/rsi_6/rsi_14/"
            "vol_ratio_5d/high_60d/low_60d/momentum_5d 等; 上穿/下穿用天数偏移表达"
            "(如 close>field:ma20 且 1 日前 close<=field:ma20 即金叉)。",
            {
                "name": {"type": "string", "description": "信号名称, 简洁中文 (如 放量突破20日线)"},
                "kind": {"type": "string", "enum": ["entry", "exit", "both"], "description": "entry=入场信号, exit=出场信号, both=两者"},
                "conditions": {
                    "type": "array",
                    "maxItems": 8,
                    "description": "条件列表 (1-8 条, 之间 AND)",
                    "items": {
                        "type": "object",
                        "properties": {
                            "left": {"type": "string", "description": "左字段名 (白名单内)"},
                            "op": {"type": "string", "enum": [">", ">=", "<", "<=", "==", "!="], "description": "比较运算符"},
                            "right": {"type": "string", "description": "数字 (如 1.5) 或字段引用 'field:字段名'"},
                            "leftDays": {"type": "integer", "description": "左字段取 N 个交易日前 (0-60, 默认 0)"},
                            "rightDays": {"type": "integer", "description": "右字段取 N 个交易日前 (仅 right 为字段时有效, 默认 0)"},
                        },
                        "required": ["left", "op", "right"],
                    },
                },
            },
            ["name", "kind", "conditions"],
        ),
        _schema(
            "add_to_watchlist",
            "把一只标的加入用户自选列表(动作工具, 须用户在确认卡上确认后才执行)。",
            {
                "symbol": {"type": "string", "description": "证券代码, 如 600519.SH"},
                "note": {"type": "string", "description": "备注 (可选, ≤80 字)"},
            },
            ["symbol"],
        ),
        _schema(
            "check_data_coverage",
            "检查本地数据完整性: 日线/指标(enriched)/分钟K的覆盖区间与新旧、财务表覆盖、"
            "正在运行的同步任务, 返回问题清单 issues(为空即数据完整)。"
            "发现『数据停留在旧交易日』『指标落后日线』『无财务数据』等缺口时, 建议用户补全。",
            {"symbol": {"type": "string", "description": "可选: 顺带检查单只标的的日线/财务覆盖"}},
            [],
        ),
        _schema(
            "list_ext_tables",
            "列出用户配置的扩展数据表(二开扩展内容): 每张表的模式(快照/时序)、字段、说明"
            "与最新数据日期。用户问到扩展表/自定义数据/上传的数据时先调它。",
            {},
            [],
        ),
        _schema(
            "query_ext_table",
            "读取一张扩展数据表的行数据。table 为表 id(先用 list_ext_tables 查); "
            "filter=字段:值1|值2 等值过滤(值间 OR); sort=字段 或 字段:desc 排序; "
            "时序表支持 start_date/end_date(YYYY-MM-DD)或 date 单日。limit 默认 20, 上限 100。",
            {
                "table": {"type": "string", "description": "扩展表 id"},
                "filter": {"type": "string", "description": "等值过滤: 字段:值1|值2"},
                "sort": {"type": "string", "description": "排序字段, 降序加 :desc"},
                "date": {"type": "string", "description": "时序表单日 YYYY-MM-DD"},
                "start_date": {"type": "string", "description": "时序表起始日期(含)"},
                "end_date": {"type": "string", "description": "时序表结束日期(含)"},
                "limit": {"type": "integer", "description": "返回行数上限 (默认 20, 最大 100)"},
            },
            ["table"],
        ),
        _schema(
            "get_sync_status",
            "查询数据同步任务进度: 活跃任务的阶段/百分比/消息、最近 5 个任务、财务同步状态。"
            "sync_data 触发后用它轮询(建议间隔数秒, 不要高频轮询)。",
            {},
            [],
        ),
        _schema(
            "sync_data",
            "数据补全(动作工具, 须用户在确认卡上确认后才执行; 后台执行, 立即返回)。"
            "kind=pipeline 盘后管道(日K/指标/复权/名单, 含已启用的分钟K, 补最新交易日); "
            "kind=financials 财务表(table 可选 metrics/income/balance_sheet/cash_flow/shares/all); "
            "kind=minute_extend 扩展分钟K历史(days 30-1095, 默认 365, 用于回测深度)。",
            {
                "kind": {"type": "string", "enum": ["pipeline", "financials", "minute_extend"], "description": "补全类型"},
                "table": {"type": "string", "enum": ["metrics", "income", "balance_sheet", "cash_flow", "shares", "all"], "description": "仅 kind=financials: 同步哪张表, 默认 all"},
                "days": {"type": "integer", "description": "仅 kind=minute_extend: 目标天数 (30-1095, 默认 365)"},
            },
            ["kind"],
        ),
    ]


def build_tool_schemas() -> list[dict[str, Any]]:
    """核心工具目录(因子/策略/能力/回测) + 本模块的页面查询工具。"""
    return [*tool_catalog.build_tool_schemas(), *_local_tool_schemas()]


async def execute_assistant_tool(name: str, args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """统一执行入口: 本地工具(to_thread 防阻塞) → 核心工具目录回退。

    契约与核心 tool_catalog.execute_tool 一致: {"ok": bool, "result"|"error"}。
    """
    handler = _LOCAL_TOOLS.get(name)
    if handler is not None:
        try:
            if asyncio.iscoroutinefunction(handler):
                # async 工具(sync_data)需要在事件循环上调度后台任务, 不挪线程
                result = await handler(dict(args or {}), ctx)
            else:
                result = await asyncio.to_thread(handler, dict(args or {}), ctx)
            return {"ok": True, "result": result}
        except Exception as exc:  # 工具失败按契约回填给模型, 不打断对话流
            return {"ok": False, "error": str(exc) or exc.__class__.__name__}
    return await tool_catalog.execute_tool(
        name,
        args,
        engine=ctx.engine,
        data_dir=str(ctx.data_dir) if ctx.data_dir else None,
    )


def summarize_tool_result(name: str, payload: dict[str, Any]) -> str:
    """把工具返回压缩成一行人类可读摘要, 用于前端足迹卡。"""
    if not payload.get("ok"):
        error = str(payload.get("error") or "执行失败")
        return f"失败: {error[:80]}"

    result = payload.get("result")
    if not isinstance(result, dict):
        return "完成"

    def _count(key: str = "rows") -> int:
        rows = result.get(key)
        return len(rows) if isinstance(rows, list) else int(result.get("count") or 0)

    if name == tool_catalog.LIST_FACTORS:
        factors = result.get("factors")
        return f"返回 {len(factors) if isinstance(factors, list) else 0} 个因子"
    if name == tool_catalog.LIST_STRATEGIES:
        strategies = result.get("strategies")
        return f"返回 {len(strategies) if isinstance(strategies, list) else 0} 个策略"
    if name == tool_catalog.LIST_DATA_CAPABILITIES:
        caps = result.get("capabilities")
        return f"返回 {len(caps) if isinstance(caps, list) else 0} 项能力"
    if name == tool_catalog.RUN_BACKTEST:
        stats = result.get("stats")
        if not isinstance(stats, dict) or not stats:
            return "回测完成(无指标)"
        return " · ".join(str(p) for p in (
            f"总收益 {stats.get('total_return', '-')}",
            f"年化 {stats.get('annual_return', '-')}",
            f"回撤 {stats.get('max_drawdown', '-')}",
            f"夏普 {stats.get('sharpe', '-')}",
        ))
    if name == "get_stock_quote":
        return f"查询 {_count()} 只个股实时行情"
    if name == "get_stock_daily":
        return f"返回 {_count()} 个交易日日线"
    if name == "get_stock_analysis":
        return "完成个股关键价位分析"
    if name == "get_cb_dual_low":
        return f"双低榜 {_count()} 只 · 快照 {result.get('trade_date') or '-'}"
    if name == "get_cb_detail":
        return f"返回 {result.get('name') or result.get('code', '-')} 转债快照"
    if name == "get_cb_terms":
        return f"返回 {result.get('name') or result.get('code', '-')} 条款"
    if name == "get_cb_ipo_calendar":
        return f"待发 {result.get('matched', 0)} 只 · 返回 {result.get('count', 0)} 只"
    if name == "get_cb_kline":
        return f"返回 {_count()} 根转债日线"
    if name == "get_financials":
        return f"返回 {result.get('table', '财务')} 近 {_count()} 期"
    if name == "get_equity_links":
        stock = result.get("stock") or {}
        if stock:
            return (
                f"{stock.get('name') or stock.get('symbol', '-')} 关联 {stock.get('peer_total', 0)} 只"
                f" · 强关联 {stock.get('strong_total', 0)} 只 · 报告期 {result.get('period_end') or '-'}"
            )
        group = result.get("group") or {}
        return f"实控人集团 {len(group.get('groups') or [])} 组（共 {group.get('total', 0)} 组）"
    if name == "get_watchlist":
        return f"返回自选 {_count()} 只"
    if name == "get_market_overview":
        breadth = result.get("breadth") or {}
        limit = (result.get("limit") or {}).get("limit_up", "-")
        return f"总览: 涨 {breadth.get('up', '-')} / 跌 {breadth.get('down', '-')} · 涨停 {limit}"
    if name == "get_indices":
        return f"返回 {_count()} 条指数行情"
    if name == "get_sector_rotation":
        return "完成板块轮动查询"
    if name == "get_regime":
        rows = result.get("rows") or []
        latest = rows[0].get("state_label") if rows else "-"
        return f"返回 {_count()} 日 regime, 最新 {latest}"
    if name == "get_daily_review":
        if not result.get("found"):
            return "没有归档复盘"
        return f"复盘 {result.get('as_of', '-')} · {result.get('emotion_label') or '无情绪标签'}"
    if name == "get_market_indicators":
        readout = result.get("readout") or {}
        return f"市场指标 {result.get('as_of', '-')} · {readout.get('signal', '无读数')} · {_count()} 项"
    if name == "get_entity_relations":
        entity = result.get("entity") or {}
        return f"{entity.get('type', '-')} {entity.get('name') or entity.get('symbol') or entity.get('code', '-')} · {len(result.get('relations') or [])} 条关系"
    if name == "get_portfolio_overlap":
        if not result.get("initialized"):
            return "模拟盘未初始化，无法计算重合"
        return f"持仓 {result.get('holdings_count', 0)} 只 · 信号命中 {sum(1 for s in result.get('signals') or [] if s.get('holdings_hit'))} 个 · 策略重合 {(result.get('strategy') or {}).get('overlap_count', '-')}"
    if name == "get_abnormal":
        return f"返回异动 {_count()} 行"
    if name == "get_lots":
        return f"返回持仓提醒 {_count()} 条"
    if name == "get_paper_portfolio":
        if not result.get("initialized"):
            return "模拟盘未初始化"
        acc = result.get("account") or {}
        return f"模拟盘 {acc.get('name') or acc.get('id', '-')}: 持仓 {result.get('holdings_count', 0)} 只 · 总资产 {acc.get('total', '-')}"
    if name == "compare_paper_strategy":
        return f"持仓/策略重合 {result.get('overlap_count', 0)} 只 · 策略命中 {result.get('selected_count', 0)} 只"
    if name == "get_news_flash":
        return f"返回快讯 {result.get('returned', 0)} 条 · {len(result.get('sources') or [])} 个源"
    if name == "get_stock_news":
        return f"返回 {result.get('symbol', '-')} 个股新闻 {result.get('returned', 0)} 条"
    if name == "get_announcements":
        return f"返回 {result.get('symbol', '-')} 公告 {result.get('returned', 0)} 条"
    if name == "get_announcement_impact":
        industry = result.get("industry") or {}
        sector = result.get("sector") or {}
        stage = sector.get("stage_label") or "板块阶段未知"
        return f"公告 {result.get('announcements', {}).get('returned', 0)} 条 · {industry.get('name', '行业未知')} {stage}"
    if name == "list_signals":
        return f"返回 {_count()} 个信号定义"
    if name == "run_strategy":
        return f"命中 {result.get('total', 0)} 只 · 耗时 {result.get('elapsed_ms', '-')}ms"
    if name == "get_factor_values":
        return f"返回因子 {result.get('factor', '-')} Top{_count()}"
    if name == "create_signal_strategy":
        signal = result.get("signal") or {}
        return f"创建信号 {signal.get('name', '-')} ({signal.get('id', '-')})"
    if name == "add_to_watchlist":
        return result.get("note") or "已加入自选"
    if name == "check_data_coverage":
        issue_count = len(result.get("issues") or [])
        return f"发现 {issue_count} 项数据缺口" if issue_count else "数据完整, 无缺口"
    if name == "list_ext_tables":
        count = result.get("count", 0)
        return f"返回 {count} 张扩展表" if count else "暂无扩展数据表"
    if name == "query_ext_table":
        return f"读取扩展表 {result.get('label', '-')} {result.get('returned', 0)}/{result.get('total', 0)} 行"
    if name == "get_sync_status":
        active = result.get("active_job")
        if active:
            return f"进行中: {active.get('stage', '-')} {active.get('progress', 0)}%"
        if result.get("financial_syncing"):
            return "财务表同步中"
        return "当前无同步任务"
    if name == "sync_data":
        job_id = result.get("job_id")
        reused = result.get("reused")
        label = {"pipeline": "盘后管道", "financials": "财务表同步", "minute_extend": "分钟K扩展"}.get(
            result.get("kind"), "同步")
        if reused:
            return f"复用进行中的{label}任务 {job_id or '-'}"
        return f"已启动{label}任务 {job_id or '-'}"

    return f"返回 {_count()} 行" if _count() else "完成"
