"""财务数据 API — 独立路由, Cap.FINANCIAL 门控。"""
from __future__ import annotations

import logging

import polars as pl
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.admin_users import require_admin
from app.services.financial_sync import FINANCIAL_TABLES, get_financial_df
from app.services.financial_analyzer import analyze_financials_stream
from app.services import ai_reports
from app.services.ndjson_heartbeat import with_heartbeat
from app.tickflow.capabilities import Cap

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/financials", tags=["financials"])


def _financial_allowed(capset) -> bool:
    """是否有财务数据访问权限 (TickFlow FINANCIAL 套餐 或 custom 财务源)。"""
    if capset.has(Cap.FINANCIAL):
        return True
    from app.services.financial_sync import _financial_is_custom
    return _financial_is_custom()


def _require_financial(capset) -> None:
    """_require_financial(capset) 的 custom 感知版本。"""
    if not _financial_allowed(capset):
        from app.tickflow.capabilities import CapabilityDenied
        raise CapabilityDenied(Cap.FINANCIAL)


@router.get("/status")
def financial_status(request: Request):
    """返回各财务表的同步状态。无需 FINANCIAL 权限（前端根据 available 决定是否展示）。"""
    capset = request.app.state.capabilities
    if not _financial_allowed(capset):
        return {"available": False, "tables": {}}

    data_dir = request.app.state.repo.store.data_dir
    tables = {}

    for table in FINANCIAL_TABLES:
        path = data_dir / "financials" / table / "part.parquet"
        if path.exists():
            try:
                df = pl.read_parquet(path, columns=["symbol"])
                tables[table] = {
                    "rows": len(df),
                    "symbols": df["symbol"].n_unique() if not df.is_empty() else 0,
                }
            except Exception:
                tables[table] = {"rows": 0, "symbols": 0}
        else:
            tables[table] = {"rows": 0, "symbols": 0}

    fs = getattr(request.app.state, "financial_scheduler", None)
    last_sync = fs.last_sync if fs else {}

    return {
        "available": True,
        "tables": tables,
        "last_sync": last_sync,
        # 服务端是否正在同步(手动触发)——前端据此显示"同步中"并防重复点击,
        # 且刷新页面后仍能正确反映服务端状态。
        "syncing": bool(fs and fs.is_syncing),
    }


@router.get("/metrics")
def get_metrics(request: Request, symbol: str | None = None):
    """查询核心财务指标。"""
    capset = request.app.state.capabilities
    _require_financial(capset)

    df = get_financial_df(request.app.state.repo.store.data_dir, "metrics")
    if df.is_empty():
        return {"data": []}
    if symbol:
        df = df.filter(pl.col("symbol") == symbol)
    return {"data": df.to_dicts()}


@router.get("/income")
def get_income(request: Request, symbol: str | None = None):
    """查询利润表。"""
    capset = request.app.state.capabilities
    _require_financial(capset)

    df = get_financial_df(request.app.state.repo.store.data_dir, "income")
    if df.is_empty():
        return {"data": []}
    if symbol:
        df = df.filter(pl.col("symbol") == symbol)
    return {"data": df.to_dicts()}


@router.get("/balance-sheet")
def get_balance_sheet(request: Request, symbol: str | None = None):
    """查询资产负债表。"""
    capset = request.app.state.capabilities
    _require_financial(capset)

    df = get_financial_df(request.app.state.repo.store.data_dir, "balance_sheet")
    if df.is_empty():
        return {"data": []}
    if symbol:
        df = df.filter(pl.col("symbol") == symbol)
    return {"data": df.to_dicts()}


@router.get("/cash-flow")
def get_cash_flow(request: Request, symbol: str | None = None):
    """查询现金流量表。"""
    capset = request.app.state.capabilities
    _require_financial(capset)

    df = get_financial_df(request.app.state.repo.store.data_dir, "cash_flow")
    if df.is_empty():
        return {"data": []}
    if symbol:
        df = df.filter(pl.col("symbol") == symbol)
    return {"data": df.to_dicts()}


@router.get("/redflags")
def get_redflags(request: Request, symbol: str):
    """财务质量红旗预筛：纯规则计算，返回结构化疑点清单（不调用 LLM）。"""
    _require_financial(request.app.state.capabilities)
    from app.services.financial_redflags import screen

    return screen(request.app.state.repo.store.data_dir, symbol)


@router.get("/shares")
def get_shares(request: Request, symbol: str | None = None):
    """查询历史股本表。"""
    capset = request.app.state.capabilities
    _require_financial(capset)

    df = get_financial_df(request.app.state.repo.store.data_dir, "shares")
    if df.is_empty():
        return {"data": []}
    if symbol:
        df = df.filter(pl.col("symbol") == symbol)
    return {"data": df.to_dicts()}


@router.get("/holders")
def get_holders(request: Request, symbol: str | None = None, board: str | None = None):
    """查询十大股东(总股本口径) / 十大流通股东(流通口径)。"""
    capset = request.app.state.capabilities
    _require_financial(capset)

    path = request.app.state.repo.store.data_dir / "financials" / "holders" / "part.parquet"
    if not path.exists():
        return {"data": []}
    try:
        df = pl.read_parquet(path)
    except Exception as e:  # noqa: BLE001
        logger.warning("读取 holders 表失败: %s", e)
        return {"data": []}
    if df.is_empty():
        return {"data": []}
    if symbol:
        df = df.filter(pl.col("symbol") == symbol)
    if board in ("total", "float"):
        df = df.filter(pl.col("board") == board)
    if {"period_end", "rank"} <= set(df.columns):
        df = df.sort(["period_end", "rank"], descending=[True, False])
    return {"data": df.to_dicts()}


@router.post("/sync/{table}")
def sync_table(request: Request, table: str, _: dict = Depends(require_admin)):
    """手动触发同步(立即返回,后台异步执行)。

    table: metrics / income / balance_sheet / cash_flow / shares / all
    同步在后台线程执行,全量同步需数分钟。本接口立即返回 started 状态,
    前端通过轮询 GET /status 的 syncing 字段观察进度。
    """
    capset = request.app.state.capabilities
    _require_financial(capset)

    valid_tables = {*FINANCIAL_TABLES, "all"}
    if table not in valid_tables:
        raise HTTPException(400, f"invalid table: {table}, expected one of {valid_tables}")

    fs = getattr(request.app.state, "financial_scheduler", None)
    if not fs:
        return {"status": "error", "message": "FinancialScheduler not available"}

    target = None if table == "all" else table
    result = fs.trigger(target)

    return {"status": "ok", "synced": result}


class AnalyzeRequest(BaseModel):
    """AI 财务分析请求。"""
    symbol: str
    focus: str = ""  # 可选:用户追加的分析关注点


@router.post("/shares/backfill")
def backfill_shares(request: Request, symbol: str, force: bool = False,
                    _: dict = Depends(require_admin)):
    """按需补齐单只标的股本历史(免费源 东方财富)。

    仅管理员: 全局数据维护动作。命中 7 天缓存时直接返回 cached=True, 不发请求。
    上游失败时保留旧数据, ok=False + reason。
    """
    from app.services.share_capital_em import ensure_symbol_shares

    data_dir = request.app.state.repo.store.data_dir
    if not symbol or "." not in symbol:
        raise HTTPException(400, "symbol 需带交易所后缀, 如 600737.SH")
    result = ensure_symbol_shares(data_dir, symbol, force=force)
    if result.get("ok"):
        fs = getattr(request.app.state, "financial_scheduler", None)
        if fs is not None:
            try:
                fs._record_sync("shares")  # noqa: SLF001 - 统一刷新 /status 时间戳
            except Exception:  # noqa: BLE001
                pass
    return result


@router.post("/holders/backfill")
def backfill_holders(request: Request, symbol: str, force: bool = False,
                     _: dict = Depends(require_admin)):
    """按需补齐单只标的十大股东 + 十大流通股东(免费源 东方财富), 仅管理员。"""
    from app.services.share_holders_em import ensure_symbol_holders

    data_dir = request.app.state.repo.store.data_dir
    if not symbol or "." not in symbol:
        raise HTTPException(400, "symbol 需带交易所后缀, 如 300750.SZ")
    return ensure_symbol_holders(data_dir, symbol, force=force)


@router.post("/holders/sync-period")
def sync_holders_period(request: Request, period_end: str, _: dict = Depends(require_admin)):
    """按报告期整表补齐全市场十大股东 + 十大流通股东(免费源 东方财富), 仅管理员。

    一次抓一个报告期(约 114 页 × 500 行)，替换该期全部行；整期成功才写盘。
    period_end 必须是真实报告期，如 2026-09-30。
    """
    from datetime import date as _date

    from app.services.share_holders_em import sync_period

    try:
        period = _date.fromisoformat(period_end)
    except ValueError:
        raise HTTPException(400, "period_end 需为 YYYY-MM-DD")
    if (period.month, period.day) not in {(3, 31), (6, 30), (9, 30), (12, 31)}:
        raise HTTPException(400, "period_end 需为季度报告期(0331/0630/0930/1231)")

    data_dir = request.app.state.repo.store.data_dir
    return sync_period(data_dir, period)


@router.post("/analyze")
async def analyze_financials(request: Request, req: AnalyzeRequest):
    """AI 财务分析 — SSE 流式返回。

    后端读取该标的财务报表与股本表 → 注入 CFA 分析师级提示词 → 流式调用 LLM →
    逐 chunk 以 SSE 形式推给前端(JSON per line, 非 text/event-stream,
    以便前端用 ReadableStream 逐行解析,更简单可靠)。
    """
    capset = request.app.state.capabilities
    _require_financial(capset)

    if not req.symbol:
        raise HTTPException(400, "symbol 不能为空")

    data_dir = request.app.state.repo.store.data_dir

    async def stream_gen():
        async for chunk in with_heartbeat(analyze_financials_stream(data_dir, req.symbol, req.focus)):
            yield chunk + "\n"

    return StreamingResponse(
        stream_gen(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ================================================================
# AI 报告 CRUD(历史报告持久化)
# ================================================================

class SaveReportRequest(BaseModel):
    """保存一条 AI 财务分析报告。"""
    symbol: str
    name: str = ""
    focus: str = ""
    content: str
    periods: int | None = None
    summary: str = ""


@router.get("/reports")
def list_reports(request: Request):
    """获取全部历史报告(按时间降序,后端已裁剪到上限)。无需 FINANCIAL 能力读取列表元信息。"""
    capset = request.app.state.capabilities
    if not _financial_allowed(capset):
        return {"reports": []}
    return {"reports": ai_reports.list_reports()}


@router.post("/reports")
def save_report(request: Request, req: SaveReportRequest):
    """保存一条报告。"""
    capset = request.app.state.capabilities
    _require_financial(capset)
    report = ai_reports.save_report({
        "symbol": req.symbol,
        "name": req.name,
        "focus": req.focus,
        "content": req.content,
        "periods": req.periods,
        "summary": req.summary,
    })
    return {"ok": True, "report": report}


@router.delete("/reports/{report_id}")
def delete_report(request: Request, report_id: str):
    """删除一条报告。"""
    capset = request.app.state.capabilities
    _require_financial(capset)
    ok = ai_reports.delete_report(report_id)
    return {"ok": ok}
