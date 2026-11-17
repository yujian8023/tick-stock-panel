"""AI 大盘复盘 API — 流式复盘 + 报告持久化 + 龙虎榜 + 盘前风向标。

路由前缀: /api/market-recap

端点:
  POST /analyze                AI 流式大盘复盘(NDJSON)
  GET  /reports                历史复盘列表
  POST /reports                保存一条复盘报告
  DELETE /reports/{report_id}  删除一条复盘报告
  GET  /dragon-tiger           龙虎榜三榜 (fuyao 专有, 历史按日缓存)
  GET  /auction-benchmark      盘前风向标 (fuyao 专有, 含当日/次日真实收益)
"""
from __future__ import annotations

import logging
from datetime import date as date_cls

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.services import (
    auction_benchmark,
    auction_scan,
    auction_strategy,
    dragon_tiger,
    market_recap_reports,
    preferences,
)
from app.services.market_recap import recap_market_stream
from app.services.ndjson_heartbeat import with_heartbeat
from app.api.admin_users import require_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/market-recap", tags=["market-recap"])


def _current_user(request: Request) -> dict | None:
    return getattr(request.state, "user", None)


def _resolve_auction_strategy(request: Request, strategy_id: int | None, *, for_windvane: bool):
    """解析本次请求用哪个竞价策略。

    - 盘前风向标(for_windvane=True): 按入参 strategy_id → 账号偏好 → 同花顺原生名单;
    - 全市场竞价扫描(for_windvane=False): 口径固定为系统默认策略(BUILTIN_RULES),
      忽略入参 strategy_id 与账号偏好, 避免扫描结果随用户自定义条件漂移。
    返回 None 表示「系统默认」(扫描) 或「同花顺原生名单」(风向标)。
    """
    if not for_windvane:
        return None
    user = _current_user(request)
    uid = int(user["id"]) if user else 0
    sid = strategy_id
    if sid is None:
        prefs = auction_strategy.get_prefs(uid) if user else {"scan_strategy_id": 0, "windvane_strategy_id": None}
        sid = prefs.get("windvane_strategy_id")
    if sid in (None, 0):
        return None
    return auction_strategy.resolve(uid, int(sid), fallback_to_builtin=False)



class AnalyzeRequest(BaseModel):
    """AI 大盘复盘请求。"""
    as_of: str | None = None  # 可选:复盘日期(YYYY-MM-DD),缺省取最新有数据日
    focus: str = ""           # 可选:用户追加的复盘关注点


@router.get("/dragon-tiger")
def get_dragon_tiger(
    request: Request,
    date: str | None = Query(default=None, description="复盘目标日 YYYY-MM-DD, 缺省取最近已发布交易日"),
):
    """龙虎榜三榜 (全部/机构/游资)。fuyao 专有, 未配置时 state=source_unavailable。

    非交易日/当日未发布由服务层自动回退到上一交易日 (state=fallback_prev)。
    """
    target = None
    if date:
        try:
            target = date_cls.fromisoformat(date)
        except ValueError:
            raise HTTPException(400, f"date 格式应为 YYYY-MM-DD, 收到: {date}")
    return dragon_tiger.get_dragon_tiger(
        request.app.state.repo.store.data_dir, target
    )


@router.get("/auction-benchmark")
def get_auction_benchmark(
    request: Request,
    date: str | None = Query(default=None, description="复盘目标日 YYYY-MM-DD, 缺省取最近交易日"),
    strategy_id: int | None = Query(default=None, description="竞价策略 id; 缺省按账号偏好, 0=同花顺原生名单"),
):
    """盘前风向标。

    未选自定义策略时: 同花顺竞价筛选名单 (fuyao 专有, 含当日/次日真实收益);
    选了自定义竞价策略时: 用本地 9:26 落盘的竞价快照按该策略重算, 收益同样现算。
    """
    target = None
    if date:
        try:
            target = date_cls.fromisoformat(date)
        except ValueError:
            raise HTTPException(400, f"date 格式应为 YYYY-MM-DD, 收到: {date}")
    data_dir = request.app.state.repo.store.data_dir
    strategy = _resolve_auction_strategy(request, strategy_id, for_windvane=True)
    if strategy is not None:
        return auction_benchmark.get_strategy_benchmark(
            request.app.state.repo, data_dir, target, strategy
        )
    return auction_benchmark.get_auction_benchmark(data_dir, target)


@router.get("/auction-scan")
def get_auction_scan(
    request: Request,
    date: str | None = Query(default=None, description="目标日 YYYY-MM-DD, 缺省取最近一次扫描"),
    strategy_id: int | None = Query(default=None, description="已废弃: 全市场竞价扫描固定使用系统默认策略, 该参数被忽略"),
):
    """全市场竞价扫描结果 (9:25 竞价终态后自动采集, 按日落盘)。

    扫描口径固定为系统默认策略(高开≥5% + 竞价爆量≥15%), 不随账号偏好或入参改变;
    落盘里带了当日快照池时按默认条件重算, 策略功能上线前的历史日落回默认结果。
    """
    target = None
    if date:
        try:
            target = date_cls.fromisoformat(date)
        except ValueError:
            raise HTTPException(400, f"date 格式应为 YYYY-MM-DD, 收到: {date}")
    strategy = _resolve_auction_strategy(request, strategy_id, for_windvane=False)
    return auction_scan.get_scan_with_strategy(
        request.app.state.repo, request.app.state.repo.store.data_dir, target, strategy
    )


@router.post("/auction-scan/run")
def run_auction_scan(request: Request, _: dict = Depends(require_admin)):
    """管理员手动触发全市场竞价扫描 (force 绕过时间窗, 用于补扫/测试)。

    固定按系统默认策略执行(与自动采集口径一致), 落盘同时保存快照池。
    """
    repo = request.app.state.repo
    capset = getattr(request.app.state, "capabilities", None)
    strategy = _resolve_auction_strategy(request, None, for_windvane=False)
    return auction_scan.run_auction_scan(repo, capset, force=True, strategy=strategy)


@router.post("/analyze")
async def analyze_market(request: Request, req: AnalyzeRequest):
    """AI 大盘复盘 — NDJSON 流式返回。

    装配市场总览(指数/涨跌/连板/封板/板块/情绪雷达)→ 复盘提示词 →
    流式调用 LLM → 逐 chunk 以 NDJSON 推给前端(每行一个 JSON)。

    协议:
      {"type":"meta","as_of","emotion_score","emotion_label","summary"}
      {"type":"delta","content":"..."}
      {"type":"error","message":"..."}
      {"type":"done"}
    """
    # P1-4: AI 生成消耗 ai_daily 配额(未登录/管理员不限), 超限 429 在流启动前返回
    from app.api.quota import require_quota
    require_quota(request, "ai_daily")

    from datetime import date as date_cls
    from datetime import date as date_cls

    repo = request.app.state.repo
    quote_service = getattr(request.app.state, "quote_service", None)
    depth_service = getattr(request.app.state, "depth_service", None)

    as_of = None
    if req.as_of:
        try:
            as_of = date_cls.fromisoformat(req.as_of)
        except ValueError:
            raise HTTPException(400, f"as_of 格式应为 YYYY-MM-DD,收到: {req.as_of}")

    async def stream_gen():
        async for chunk in with_heartbeat(
            recap_market_stream(repo, quote_service, depth_service, as_of, req.focus),
        ):
            yield chunk + "\n"

    return StreamingResponse(
        stream_gen(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ================================================================
# 报告 CRUD(历史复盘持久化)
# ================================================================

class SaveReportRequest(BaseModel):
    """保存一条 AI 大盘复盘报告。"""
    as_of: str
    focus: str = ""
    content: str
    summary: str = ""
    emotion_score: int | None = None
    emotion_label: str = ""
    push: bool = False  # 是否显式外发推送(manual 模式下需显式传 true)


@router.get("/reports")
def list_reports(request: Request):
    """获取全部历史复盘(按时间降序,后端已裁剪到上限)。"""
    return {"reports": market_recap_reports.list_reports()}


@router.post("/reports")
def save_report(request: Request, req: SaveReportRequest):
    """保存一条复盘报告。req.push=True 或 review_push_mode=auto 时才推送到外部渠道。"""
    report = market_recap_reports.save_report({
        "as_of": req.as_of,
        "focus": req.focus,
        "content": req.content,
        "summary": req.summary,
        "emotion_score": req.emotion_score,
        "emotion_label": req.emotion_label,
    })
    # 推送门控: manual 模式需显式 push=True; auto 模式保持归档即推。
    # 内部 try/except 静默降级, 不影响归档返回值。
    if req.push or preferences.get_review_push_mode() == "auto":
        from app.jobs.daily_pipeline import _maybe_push_review
        _maybe_push_review(req.content, {
            "as_of": req.as_of,
            "emotion_label": req.emotion_label,
        })
    return {"ok": True, "report": report}


@router.delete("/reports/{report_id}")
def delete_report(request: Request, report_id: str):
    """删除一条复盘报告。"""
    ok = market_recap_reports.delete_report(report_id)
    return {"ok": ok}
