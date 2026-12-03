"""行情状态 / SSE 推送 API。

盘中选股相关端点已迁移至策略页面，此处仅保留全局行情基础设施。
SSE 推送四种事件 (使用标准 SSE event 字段):
  - quotes_updated: 行情数据刷新，前端 invalidate 对应 query
  - strategy_results_updated: 策略监控已写入最新结果，前端刷新策略个股列表
  - strategy_alert: 策略监控/告警触发，前端弹通知
  - depth_updated: 五档盘口修正完成，前端刷新连板梯队/看板封单数据
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from sse_starlette.sse import EventSourceResponse

from app.api.admin_users import require_admin

router = APIRouter(prefix="/api/intraday", tags=["quotes"])

_REPLAY_CACHE: dict[tuple, tuple[float, dict]] = {}
# 手动刷新全市场行情的全局最小间隔(秒) — 任何人可调该接口, 需防轮询把上游配额打光
_REFRESH_MIN_INTERVAL = 10.0
_LAST_REFRESH_TS = 0.0
_LAB_UNIVERSE = [
    "000798.SZ", "000858.SZ", "002121.SZ", "002594.SZ", "300750.SZ",
    "301141.SZ", "510310.SH", "600737.SH", "600745.SH", "601318.SH", "688400.SH",
]


def _fit_with_backfill(fit: dict, symbol: str, repo, capset, reason: str) -> dict:
    """画像样本不足时顺手排一次分钟补齐 (打开即补齐), 并带上状态给前端。

    compute_t_fit 返回的是缓存里的同一 dict 对象, 这里必须浅拷贝再写 backfill,
    否则补齐状态会污染 60s 缓存的返回值。
    """
    out = dict(fit)
    # no_minute_data: 完全没落库; not_enough_days: 只有 1-2 天, 补一次 5 日也可能补够
    if out.get("insufficient") and out.get("reason") in ("no_minute_data", "not_enough_days"):
        from app.services import minute_backfill

        out["backfill"] = minute_backfill.kick(symbol, repo, capset, reason=reason)
    return out


def _get_quote_service(request: Request):
    """获取全局 QuoteService。"""
    return getattr(request.app.state, "quote_service", None)


def _current_uid(request: Request) -> int | None:
    """当前请求绑定的用户 (邮箱账号会话); 面板密码会话/未登录 → None (全局)。"""
    from app.services import tenant
    return tenant.current_user_id()


def _fallback_index_quotes_from_daily(request: Request, symbols: list[str] | None = None) -> list[dict]:
    """实时指数缓存为空时，从本地指数日 K 取最近收盘价作为兜底。"""
    repo = getattr(request.app.state, "repo", None)
    if not repo:
        return []

    params: list[str] = []
    symbol_filter = ""
    if symbols:
        placeholders = ", ".join("?" for _ in symbols)
        symbol_filter = f"WHERE symbol IN ({placeholders})"
        params.extend(symbols)

    try:
        rows = repo.execute_all(
            f"""
            WITH ranked AS (
                SELECT symbol, date, close,
                       row_number() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn
                FROM kline_index_daily
                {symbol_filter}
            ), latest AS (
                SELECT symbol,
                       max(CASE WHEN rn = 1 THEN date END) AS date,
                       max(CASE WHEN rn = 1 THEN close END) AS last_price,
                       max(CASE WHEN rn = 2 THEN close END) AS prev_close
                FROM ranked
                WHERE rn <= 2
                GROUP BY symbol
            )
            SELECT latest.symbol, latest.date, latest.last_price, latest.prev_close
            FROM latest
            ORDER BY latest.symbol
            """,
            params,
        )
    except Exception:  # noqa: BLE001
        return []

    out: list[dict] = []
    for symbol, dt, last_price, prev_close in rows:
        change_amount = None
        change_pct = None
        if last_price is not None and prev_close not in (None, 0):
            change_amount = float(last_price) - float(prev_close)
            change_pct = change_amount / float(prev_close) * 100
        out.append({
            "symbol": symbol,
            "name": None,
            "date": str(dt) if dt else None,
            "last_price": float(last_price) if last_price is not None else None,
            "close": float(last_price) if last_price is not None else None,
            "prev_close": float(prev_close) if prev_close is not None else None,
            "change_amount": change_amount,
            "change_pct": change_pct,
            "source": "index_daily",
        })
    return out


@router.get("/status")
def status(request: Request):
    """行情状态 (来自全局 QuoteService)。"""
    qs = _get_quote_service(request)
    if qs:
        return qs.status()
    return {"enabled": False, "running": False, "symbol_count": 0, "index_symbol_count": 0,
            "quote_age_ms": None, "is_trading_hours": False, "last_fetch_ms": None}


@router.get("/indices")
def index_quotes(
    request: Request,
    symbols: str | None = Query(None, description="逗号分隔的指数 symbol 列表"),
):
    """返回实时指数行情缓存，不触发 TickFlow 请求。"""
    symbol_list = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else None
    qs = _get_quote_service(request)
    if not qs:
        rows = _fallback_index_quotes_from_daily(request, symbol_list)
        return {"rows": rows, "count": len(rows), "source": "index_daily"}
    df = qs.get_index_quotes(symbol_list)
    rows = df.to_dicts() if not df.is_empty() else []
    if not rows:
        rows = _fallback_index_quotes_from_daily(request, symbol_list)
        return {"rows": rows, "count": len(rows), "source": "index_daily"}
    return {"rows": rows, "count": len(rows), "source": "realtime"}


@router.get("/stream")
async def quote_stream(request: Request):
    """SSE 端点: 行情更新 + 告警推送 + 五档修正 + 复盘进度。

    使用 sse-starlette EventSourceResponse:
    - 标准 SSE event 字段，前端按 event name 监听
    - 内置断线检测，客户端断开立即终止 generator
    - 内置 ping 心跳，保持连接活跃

    每个连接注册一个独立订阅者 (QuoteSubscriber: 独立事件 + 独立队列),
    事件由 QuoteService 广播 — 多客户端 (多标签页/设备) 各自收到全量事件。
    此前四通道共用服务级 Event + pop 取走语义, 告警只会被先醒的连接消费。
    """
    qs = _get_quote_service(request)

    async def event_generator():
        if qs is None:
            # 无行情服务: 保持连接 (EventSourceResponse 自带 ping), 不推事件
            while True:
                await asyncio.sleep(30)

        sub = qs.subscribe(_current_uid(request))
        try:
            while True:
                # 等待任一通道有新信号 (5s 超时保持循环, 便于断线时尽快退出)
                await asyncio.to_thread(sub.wait, 5.0)
                data = sub.pop()

                # 告警 (分片推送, 避免单条 SSE 过大)
                alerts = data["alerts"]
                for chunk_start in range(0, len(alerts), 20):
                    chunk = alerts[chunk_start:chunk_start + 20]
                    yield {
                        "event": "strategy_alert",
                        "data": json.dumps({
                            "ts": int(time.time() * 1000),
                            "alerts": chunk,
                        }, ensure_ascii=False),
                    }

                # 复盘进度 (定时复盘流式生成时) — 前端 reviewStore 直接消费
                # 事件已是 recap_market_stream 产出的 JSON 字符串, 逐条转发
                for evt_json in data["reviews"]:
                    yield {
                        "event": "review_progress",
                        "data": evt_json,
                    }

                # 行情更新
                if data["quote_updated"]:
                    yield {
                        "event": "quotes_updated",
                        "data": json.dumps({
                            "ts": int(time.time() * 1000),
                            "symbol_count": qs._symbol_count,
                        }),
                    }

                # 策略监控完成后, 结果已写入内存缓存; 独立通知只刷新策略个股列表。
                if data["strategy_results_updated"]:
                    yield {
                        "event": "strategy_results_updated",
                        "data": json.dumps({"ts": int(time.time() * 1000)}),
                    }

                # 五档修正完成 — 前端刷新连板梯队封单数据
                if data["depth_updated"]:
                    yield {
                        "event": "depth_updated",
                        "data": json.dumps({
                            "ts": int(time.time() * 1000),
                        }),
                    }
        finally:
            qs.unsubscribe(sub)

    return EventSourceResponse(event_generator())


@router.post("/refresh")
def refresh_quotes(request: Request):
    """手动刷新一次行情数据 (全市场拉取, 全局限流 10s/次, 防止配额滥用)。"""
    global _LAST_REFRESH_TS
    now = time.time()
    if now - _LAST_REFRESH_TS < _REFRESH_MIN_INTERVAL:
        from fastapi import HTTPException

        raise HTTPException(
            429,
            f"刷新过于频繁, 请 {int(_REFRESH_MIN_INTERVAL - (now - _LAST_REFRESH_TS)) + 1}s 后重试",
        )
    _LAST_REFRESH_TS = now
    qs = _get_quote_service(request)
    if qs:
        return qs.refresh()
    return {"error": "QuoteService not available"}


@router.get("/t-signals")
def intraday_t_signals(
    request: Request,
    symbol: str = Query(..., min_length=1, max_length=32),
    trade_date: date | None = Query(None, description="交易日, 默认今天"),
):
    """做T分时信号 (A档): 动态阈值 + 右侧确认, 当日实时计算, 纯只读。

    返回: {symbol, date, signals: [...], coefficients, data_status}
    data_status 用于前端做「数据断供/延迟」提示: 分钟条数、最后一根K时间、
    是否盘中实时拉取, 以及 QuoteService 的行情年龄/交易时段/数据源模式。
    历史日期 / 无分钟数据 → signals 为空数组 (A档不做回测不回看)。
    """
    from app.services import intraday_t_signal

    repo = getattr(request.app.state, "repo", None)
    d = trade_date or date.today()
    if repo is None:
        return {
            "symbol": symbol, "date": str(d), "signals": [], "coefficients": {},
            "data_status": {"minute_bars": 0, "stale_reason": "repo_unavailable",
                            "quote_enabled": False, "is_trading_hours": False},
        }

    data_dir = repo.store.data_dir
    capset = getattr(request.app.state, "capabilities", None)
    meta: dict = {}
    signals, coeffs = intraday_t_signal.compute_t_signals(
        repo, data_dir, symbol, d, capset=capset, meta=meta,
    )

    qs = _get_quote_service(request)
    q = qs.status() if qs else {}
    data_status = {
        "minute_bars": meta.get("minute_bars", 0),
        "last_bar_at": meta.get("last_bar_at"),
        "last_bar_time": meta.get("last_bar_time"),
        "live_fetch": bool(meta.get("live_fetch")),
        "stale_reason": meta.get("stale_reason"),
        "quote_enabled": bool(q.get("enabled")),
        "quote_running": bool(q.get("running")),
        "quote_mode": q.get("mode"),
        "quote_age_ms": q.get("quote_age_ms"),
        "is_trading_hours": bool(q.get("is_trading_hours")),
        "market_phase": q.get("market_phase"),
    }
    return {
        "symbol": symbol,
        "date": str(d),
        "signals": signals,
        "coefficients": coeffs,
        "fit": _fit_with_backfill(
            intraday_t_signal.compute_t_fit(repo, data_dir, symbol, d),
            symbol, repo, capset, "t_signals",
        ),
        "data_status": data_status,
    }


@router.get("/t-replay")
def intraday_t_replay(
    request: Request,
    symbol: str = Query(..., min_length=1, max_length=32),
    trade_date: date | None = Query(None, description="交易日, 默认最近分钟分区"),
    mode: str = Query("a_grade", description="a_grade 做T信号 / strategy 策略族"),
    strategy_id: str | None = Query(None, description="mode=strategy 时的策略 id"),
    base_pct: float | None = Query(None, ge=0.05, le=10.0, description="A档阈值覆盖(仅回放)"),
    _: dict = Depends(require_admin),
):
    """分时回放剧场: 分钟 bar + 信号 + 逐笔成交流水, 纯只读, 不触发实时拉取。"""
    from app.services import t_replay

    repo = getattr(request.app.state, "repo", None)
    if repo is None:
        return {"available": False, "reason": "repo_unavailable", "bars": [],
                "signals": [], "trades": [], "summary": {}}

    data_dir = repo.store.data_dir
    dates = sorted(
        (x.name.split("=", 1)[1] for x in (data_dir / "kline_minute").glob("date=*")
         if x.is_dir()), reverse=True,
    )
    d = trade_date
    if d is None:
        # 默认取「该标的本身」最近有分钟数据的交易日：当天分区可能只含盘中实时拉过的自选，
        # 直接取最新全局分区会把大多数标的显示成"无数据"。
        d = repo.latest_minute_date(symbol) or (
            date.fromisoformat(dates[0]) if dates else date.today()
        )

    key = (symbol, str(d), mode, strategy_id or "", base_pct)
    now = time.time()
    hit = _REPLAY_CACHE.get(key)
    if hit and now - hit[0] < 300:
        payload = hit[1]
    else:
        payload = t_replay.build_replay(
            repo, data_dir, symbol, d,
            mode=("strategy" if mode == "strategy" else "a_grade"),
            strategy_id=strategy_id, base_pct=base_pct,
        )
        payload["coverage"] = {
            "dates": dates[:40],
            "universe": _LAB_UNIVERSE,
        }
        _REPLAY_CACHE[key] = (now, payload)
        if len(_REPLAY_CACHE) > 64:
            for k in sorted(_REPLAY_CACHE, key=lambda k: _REPLAY_CACHE[k][0])[:16]:
                _REPLAY_CACHE.pop(k, None)

    payload["coverage"] = {
        "dates": dates[:40],
        "universe": _LAB_UNIVERSE,
    }
    return payload


@router.get("/t-fit")
def intraday_t_fit(
    request: Request,
    symbol: str = Query(..., min_length=1, max_length=32),
    trade_date: date | None = Query(None, description="交易日, 默认今天"),
    auto_backfill: bool = Query(True, description="样本不足时后台补一次近 5 日分钟K"),
):
    """做T适配度画像: 近 5 日分钟特征 (ac1 / 趋势效率 / 分钟波动 / 日均振幅)。

    返回是否适合做T、属于哪一类标的、建议的策略方向与粗参数。
    纯只读, 不落盘, 不构成投资建议。
    auto_backfill=false 供前端已自带补齐流程的页面使用, 避免同一票重复拉取。
    """
    from app.services import intraday_t_signal

    repo = getattr(request.app.state, "repo", None)
    d = trade_date or date.today()
    if repo is None:
        return {"symbol": symbol, "date": str(d), "insufficient": True,
                "reason": "repo_unavailable"}
    fit = intraday_t_signal.compute_t_fit(repo, repo.store.data_dir, symbol, d)
    if not auto_backfill:
        return fit
    capset = getattr(request.app.state, "capabilities", None)
    return _fit_with_backfill(fit, symbol, repo, capset, "t_fit")


@router.get("/t-strategy-lab")
def intraday_t_strategy_lab(
    request: Request,
    symbol: str | None = Query(None, max_length=32, description="可选：单票视图"),
    asset_type: str = Query("stock", description="stock | etf"),
):
    """做T策略族离线评价矩阵（16 套策略 × 画像桶）+ 可选单票 Top2。

    口径：底仓名义 10 万、每轮 T 仓 2 万、单日最多 3 轮、A 股 T+1（先卖后买）；
    成本 = 佣金万2且每笔最低 5 元 + 印花 0.05%（卖出）+ 过户 0.001% + 滑点 5bp。

    覆盖度完全取决于本地分钟分区：内置免费源只有近 5 交易日，因此
    独立交易日 < 10 时 confidence=low，矩阵只作相对排序参考，不构成投资建议。
    """
    from app.services import t_strategy_lab

    repo = getattr(request.app.state, "repo", None)
    if repo is None:
        return {"ok": False, "reason": "repo_unavailable"}
    at = "etf" if (asset_type or "").lower() == "etf" else "stock"
    res = t_strategy_lab.compute_lab(repo.store.data_dir, at)

    matrix: dict[str, dict] = {}
    keep = ("name", "family", "dates", "rounds", "signals", "blocked_t1",
            "win_rate", "avg_pnl_bps", "avg_cost", "max_dd_pct", "confidence")
    for sid, row in res["matrix"].items():
        matrix[sid] = {b: {k: m[k] for k in keep if k in m} for b, m in row.items()}

    cov = res["availability"]
    out = {
        "ok": True,
        "asset_type": at,
        "coverage": {
            "symbols": cov["symbols"],
            "dates": cov["dates"],
            "dates_covered": cov.get("dates_covered", []),
            "days_per_symbol": cov["days_per_symbol"],
            "low_confidence": cov["dates"] < t_strategy_lab.MIN_BUCKET_DATES,
        },
        "constraints": res["meta"]["constraints"],
        "cost": res["meta"]["cost"],
        "buckets": res["buckets"],
        "matrix": matrix,
    }
    if symbol:
        out["symbol"] = t_strategy_lab.lab_for_symbol(res, symbol)
    return out
