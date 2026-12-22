"""可转债打新助手 API（P0：上市前）。

路由前缀 ``/api/convertible-bond``，受全局 auth_middleware 保护，无需额外依赖。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.admin_users import require_admin
from app.services import convertible_bond as cb_service

router = APIRouter(prefix="/api/convertible-bond", tags=["convertible-bond"])


class CbCookieIn(BaseModel):
    """集思录登录态 cookie（整条 Cookie 头，name=value; name=value 形式）。"""

    cookie: str = Field("", max_length=4096)


class CbAlertSettingsIn(BaseModel):
    """转债条款风险提醒开关（P4-1a）。"""

    enabled: bool


# 允许的排序字段：数值字段按大小排，日期字段按字典序（ISO 日期可直接比较）
_SORT_FIELDS = {
    "score",
    "cb_amount",
    "pma_rt",
    "amount",
    "ration_rt",
    "lucky_draw_rt",
    "single_draw",
    "underwriter_rt",
    "record_dt",
    "apply_date",
    "progress_dt",
    "stage_rank",
}


@router.get("/ipo")
def ipo_list(
    stage: str = Query("all", max_length=8, description="阶段码 10/20/50/80/90/N/L，all 为全部（不含已上市）"),
    q: str = Query("", max_length=32, description="按转债代码/名称、正股代码/名称模糊搜索"),
    sort: str = Query("stage_rank", max_length=16),
    order: str = Query("desc", max_length=4),
    refresh: bool = Query(False, description="强制刷新（30 秒冷却）"),
    include_listed: bool = Query(False, description="是否包含已上市（默认隐藏，仅筛选时返回）"),
):
    # 列表为待发全流程；仅已上市默认隐藏，指定 stage=L 时自动放开
    if stage == "L":
        include_listed = True
    payload = cb_service.ipo_view(
        cb_service.get_ipo_payload(force=refresh),
        include_listed=include_listed,
    )
    rows = list(payload.get("rows") or [])

    if stage and stage != "all":
        rows = [r for r in rows if str(r.get("stage")) == stage]

    query = q.strip().upper()
    if query:
        rows = [
            r
            for r in rows
            if query in str(r.get("bond_id") or "").upper()
            or query in str(r.get("bond_nm") or "").upper()
            or query in str(r.get("stock_id") or "").upper()
            or query in str(r.get("stock_nm") or "").upper()
        ]

    # 兼容外部传 sort=stage：统一落到派生字段 stage_rank（越大越接近发行）
    field = "stage_rank" if sort == "stage" else (sort if sort in _SORT_FIELDS else "stage_rank")
    desc = order != "asc"
    present = [r for r in rows if r.get(field) is not None]
    missing = [r for r in rows if r.get(field) is None]
    if field == "stage_rank":
        # 阶段为主键、评分为次键，保证同阶段内与前端一致（评分高的在前）
        present.sort(key=lambda r: (r.get("stage_rank") or 0, r.get("score") or 0), reverse=desc)
    else:
        present.sort(key=lambda r: r[field], reverse=desc)

    body = {k: v for k, v in payload.items() if k != "rows"}
    body.update({"count": len(present) + len(missing), "sort": field, "order": "desc" if desc else "asc", "rows": present + missing})
    return body


@router.get("/ipo/summary")
def ipo_summary():
    payload = cb_service.ipo_view(cb_service.get_ipo_payload())
    return {
        "fetched_at": payload.get("fetched_at"),
        "stale": payload.get("stale"),
        "summary": payload.get("summary") or {},
        "disclaimer": payload.get("disclaimer"),
    }


@router.get("/ipo/lifecycle/summary")
def ipo_lifecycle_summary():
    """生命周期样本统计：各买入时点的平均/中位收益与胜率（只统计已上市）。"""
    from app.services import convertible_bond_lifecycle as lifecycle

    return lifecycle.summary()


@router.get("/ipo/lifecycle/events")
def ipo_lifecycle_events(
    stock_id: str | None = Query(None, max_length=12, description="不传则返回全库最近事件"),
    limit: int = Query(200, ge=1, le=2000),
):
    """阶段跃迁事件：某券何时从哪个阶段进入哪个阶段（首次观测只建基线，不写事件）。"""
    from app.services import convertible_bond_lifecycle as lifecycle

    return {"events": lifecycle.events(stock_id, limit)}


@router.get("/ipo/lifecycle/intervals")
def ipo_lifecycle_intervals():
    """阶段间隔统计（自然日）：同意注册→申购、申购→转债上市。"""
    from app.services import convertible_bond_lifecycle as lifecycle

    return lifecycle.intervals()


@router.get("/ipo/lifecycle/{stock_id}")
def ipo_lifecycle_detail(stock_id: str):
    """单券生命周期：阶段时间线、采样开盘价、收益拆解。"""
    from app.services import convertible_bond_lifecycle as lifecycle

    rec = lifecycle.detail(stock_id)
    if not rec:
        raise HTTPException(status_code=404, detail="该券尚未进入生命周期记录")
    return rec


@router.get("/ipo/calc")
def ipo_calc(
    apply10: int = Query(..., ge=1, le=5000, description="配售 10 张所需股数"),
    shares: int = Query(..., ge=1, le=10_000_000, description="计划买入股数"),
    stock_price: float = Query(..., gt=0, le=10_000, description="正股买入价"),
    cb_gain_pct: float = Query(20.0, ge=-50.0, le=300.0, description="预期转债上市涨幅%"),
    stock_move_pct: float = Query(-3.0, ge=-50.0, le=50.0, description="正股持有期间涨跌幅%"),
):
    try:
        return cb_service.calc_parcel(
            apply10=apply10,
            shares=shares,
            stock_price=stock_price,
            cb_gain_pct=cb_gain_pct,
            stock_move_pct=stock_move_pct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ipo/refresh")
def ipo_refresh():
    payload = cb_service.get_ipo_payload(force=True)
    return {
        "ok": not payload.get("stale"),
        "fetched_at": payload.get("fetched_at"),
        "stale": payload.get("stale"),
        "source": payload.get("source"),
        "partial": bool(payload.get("partial")),
        "total": (payload.get("summary") or {}).get("total"),
        "error": payload.get("error"),
    }


@router.get("/ipo/datasource")
def ipo_datasource():
    """数据源状态：当前用的哪一级源、登录态是否配置、是否处于备用源降级。"""
    return cb_service.health()


@router.put("/ipo/cookie")
@router.post("/ipo/cookie")
def ipo_set_cookie(body: CbCookieIn):
    """写入集思录登录态 cookie；传空串等于清除。仅管理员可写（网关已拦）。"""
    try:
        return cb_service.save_cookie(body.cookie)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/ipo/cookie")
def ipo_clear_cookie():
    return cb_service.save_cookie(None)


@router.get("/health")
def convertible_bond_health():
    return cb_service.health()


# ── 双低策略（数据管道 + 榜单 + 回测）──────────────────────────────
@router.get("/dual-low")
def dual_low(
    n: int = Query(20, ge=1, le=100, description="取前 N 只"),
    min_rating: str = Query("AA-", max_length=8, description="最低评级（AA- / AA / AA+ / AAA）"),
    price_min: float = Query(80.0, ge=0, le=1000),
    price_max: float = Query(130.0, ge=0, le=1000),
    min_scale: float = Query(2.0, ge=0, le=100, description="剩余规模下限（亿元）"),
    min_amount: float = Query(1000.0, ge=0, description="成交额下限（万元，估算口径）"),
    exclude_redeem: bool = Query(True, description="排除已公告强赎"),
    exclude_not_convertible: bool = Query(True, description="排除未进转股期"),
    refresh: bool = Query(False, description="先同步当日快照再返回"),
):
    from app.services import convertible_bond_data as cb_data

    if refresh:
        cb_data.sync_snapshot()
        cb_data.sync_kline(datalen=5, sleep=0.15)
        cb_data.fill_amount_est()
    return cb_data.dual_low_payload(
        n=n, min_rating=min_rating, price_min=price_min, price_max=price_max,
        min_scale=min_scale, min_amount=min_amount,
        exclude_redeem=exclude_redeem, exclude_not_convertible=exclude_not_convertible,
    )


@router.get("/events")
def clause_events(
    days: int = Query(180, ge=1, le=3650, description="回看窗口（自然日）"),
    tier: str = Query("all", pattern="^(all|risk|watch|opportunity)$", description="风险/观察/机会三档"),
    type: str = Query("all", pattern="^(all|redeem|downward_actual|downward_proposal|put)$", description="事件类型"),
):
    """条款事件中心：强赎、下修实际、下修提议、回售 → 风险/观察/机会三档。

    当前证据只支持风险提示与观察项；``opportunity`` 固定为空，不生成买入信号。
    """
    from app.services import convertible_bond_events as cb_events

    try:
        return cb_events.list_events(days=days, tier=tier, event_type=type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/alert-settings")
def clause_alert_settings():
    """当前用户的转债条款风险提醒设置（P4-1a）。"""
    from app.services import convertible_bond_alerts as cb_alerts

    try:
        return cb_alerts.settings_payload()
    except cb_alerts.CbAlertAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.put("/alert-settings")
def update_clause_alert_settings(body: CbAlertSettingsIn):
    """开启/关闭条款风险提醒；开启时以当前事件建基线，不补推历史。"""
    from app.services import convertible_bond_alerts as cb_alerts

    try:
        if body.enabled:
            return cb_alerts.enable_for_current_user()
        return cb_alerts.disable_for_current_user()
    except cb_alerts.CbAlertAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except cb_alerts.CbAlertDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/dual-low/backtest")
def dual_low_backtest(
    n: int = Query(20, ge=1, le=100, description="取前 N 只"),
    rebalance: str = Query("weekly", pattern="^(weekly|biweekly|monthly)$", description="weekly / biweekly / monthly"),
    fee: float = Query(0.001, ge=0.0, le=0.02, description="每次调仓双边合计费率，0.001 = 0.10%"),
    conv_scale: float = Query(1.0, ge=0.5, le=1.5, description="转股价敏感性系数"),
    start: str = Query("2023-08-21", max_length=10),
    end: str | None = Query(None, max_length=10, description="结束日期，空 = 最新交易日"),
    min_rating: str = Query("AA-", max_length=8),
    price_min: float = Query(80.0, ge=0, le=1000),
    price_max: float = Query(130.0, ge=0, le=1000),
    min_scale: float = Query(2.0, ge=0, le=100),
    buffer: float = Query(1.0, ge=1.0, le=4.0, description="持仓缓冲倍数，>1 表示老持仓跌出前 N×buffer 才卖"),
    initial_capital: float = Query(1_000_000.0, ge=1_000, le=1_000_000_000, description="初始资金（元）"),
    sensitivity: bool = Query(False, description="返回四档敏感性汇总"),
):
    from app.services import convertible_bond_backtest as bt

    if price_min >= price_max:
        raise HTTPException(status_code=400, detail="价格下限必须小于上限")
    kwargs = dict(
        n=n, rebalance=rebalance, fee=fee, conv_scale=conv_scale, start=start, end=end,
        min_rating=min_rating, price_min=price_min, price_max=price_max, min_scale=min_scale,
        buffer=buffer, initial_capital=initial_capital,
    )
    if sensitivity:
        return bt.sensitivity(**{k: v for k, v in kwargs.items() if k not in ("conv_scale", "initial_capital")})
    return bt.run(**kwargs)


@router.get("/kline")
def bond_kline(
    code: str = Query(..., min_length=5, max_length=6, description="转债代码，如 128142"),
    days: int = Query(400, ge=30, le=800, description="返回最近 N 根日线"),
):
    """单只转债日线（本地 cb_kline_daily）。"""
    from app.services import convertible_bond_data as cb_data

    rows = cb_data.bond_kline(code, days)
    return {"code": str(code).zfill(6), "count": len(rows), "rows": rows}


@router.get("/intraday")
def bond_intraday(
    code: str = Query(..., min_length=5, max_length=6),
    scale: int = Query(5, ge=1, le=60, description="分钟粒度"),
):
    """单只转债当日分时（新浪分钟线，非入库数据）。"""
    from app.services import convertible_bond_data as cb_data

    return cb_data.bond_intraday(code, scale=scale)


@router.get("/data/health")
def data_health():
    from app.services import convertible_bond_data as cb_data

    return cb_data.health()


@router.get("/announcements/coverage")
def announcements_coverage(
    start: str = Query("2023-08-21", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
):
    """历史转股价券-日覆盖率（免费公告链路 P3-1a 的验收口径）。"""
    from app.services import convertible_bond_announcements as ann

    return ann.coverage(start, end)


@router.get("/announcements/health")
def announcements_health():
    from app.services import convertible_bond_announcements as ann

    return ann.health()


@router.post("/announcements/sync")
def announcements_sync(
    start: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    download: bool = Query(True),
    _: dict = Depends(require_admin),
):
    """手动回补公告；日常增量由调度器跑 sync_recent。"""
    from app.services import convertible_bond_announcements as ann

    return ann.sync_range(start, end, download=download)
