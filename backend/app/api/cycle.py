"""个股周期阶段 API — 全市场快照 + 单票时序。

计算在 app.services.cycle_stage(纯离线), 本层只做读取/筛选/序列化。
快照由 scan_market 落盘到 data/cycle_scan/date=YYYY-MM-DD/part.parquet。
"""
from __future__ import annotations

import threading
import time
import traceback
from typing import Any

import polars as pl
from fastapi import APIRouter, HTTPException, Query

from app.services import cycle_stage

router = APIRouter(prefix="/api/cycle", tags=["cycle"])

STAGE_META: list[dict[str, Any]] = [
    {"id": 1, "name": "酝酿期", "color": "#94a3b8",
     "desc": "低位缩量、跌势趋缓，仍在底部左侧", "action": "观察，等放量突破"},
    {"id": 2, "name": "启动期", "color": "#f59e0b",
     "desc": "放量突破前 60 日箱体、站上均线", "action": "中大盘可跟；小盘多为一日游"},
    {"id": 3, "name": "主升期", "color": "#ef4444",
     "desc": "多头排列、沿 MA20 上行、回踩不破", "action": "持有"},
    {"id": 4, "name": "狂热期", "color": "#f97316",
     "desc": "极高分位 + 极高换手 + 动能背离", "action": "减仓，不追高"},
    {"id": 5, "name": "退潮期", "color": "#22c55e",
     "desc": "跌破 MA20、均线拐头、反弹受压", "action": "回避"},
    {"id": 6, "name": "磨底期", "color": "#3b82f6",
     "desc": "极低位 + 极低波动 + 长期横盘", "action": "观察列表，胜率 53-57% 但收益薄"},
]

_run_lock = threading.Lock()
_run_state: dict[str, Any] = {"running": False, "last": None, "error": None}


def _json_safe(records: list[dict]) -> list[dict]:
    out = []
    for r in records:
        d = {}
        for k, v in r.items():
            if k == "date" and v is not None:
                d[k] = str(v)
            elif isinstance(v, float) and (v != v):  # NaN
                d[k] = None
            else:
                d[k] = v
        out.append(d)
    return out


@router.get("/stages")
def stages() -> dict:
    """阶段定义 + 回测结论(前端图例用)。"""
    return {
        "stages": STAGE_META,
        "backtest": {
            "window": "560 交易日(2024-08~2026-11) 诊断 + 2015-2026 长窗口复核(8669 个信号)",
            "note": (
                "突破信号=首上250日高位+量比2~3倍+收上1/3, 且排除启动期(stage2)与<50亿; "
                "长窗口(2015-2026, 8669 个信号)同市值层内超额: 大盘 +0.85 / 中盘 -0.18; "
                "同一批信号改用全市场等权基准时大盘仅 -0.08, 差额来自小盘长期溢价, 故以同层基准为准; "
                "560 日窗口的大盘 +2.01 属窗口偏误; "
                "中盘(50-300 亿)因同层超额为负, 已降级为「仅观察不推送」; "
                "启动期触发 20 日超额 -2.08%, 已剔除"
            ),
            "breakout_excess": {"中盘": -0.18, "大盘": 0.85},
            "breakout_excess_basis": "同市值层内等权基准, 2015-2026",
            "min_cap_for_signal": 50,
        },
    }


@router.get("/summary")
def summary() -> dict:
    """最新快照的阶段分布与突破信号统计。"""
    df, d = cycle_stage.latest_snapshot()
    if df.is_empty():
        return {"date": "", "total": 0, "stages": [], "breakout": None, "cap_groups": []}
    stages = []
    for meta in STAGE_META:
        sub = df.filter(pl.col("stage") == meta["id"])
        stages.append({
            **meta,
            "count": sub.height,
            "high_conf": sub.filter(pl.col("stage_conf") == "高").height,
        })
    br = df.filter(pl.col("breakout") == True)  # noqa: E712
    # breakout_signal 只含「强」(≥300 亿, 推送); signal_grade 另含「一般」(中盘, 仅观察)
    sig = br.filter(pl.col("breakout_signal") == True)  # noqa: E712
    # signal_grade 是 P1-A 新增列; 未回补的旧快照没有该列, 降级为空数组而不是报错
    # 有该列时固定返回 强/一般 两档(含 0), 前端据此区分「分级生效但无信号」与「旧快照」
    if "signal_grade" in df.columns:
        graded = br.filter(pl.col("signal_grade").is_not_null())
        _cnt = dict(graded.group_by("signal_grade").len().rows())
        grades = [{"name": g, "count": int(_cnt.get(g, 0))} for g in ("强", "一般")]
        candidates = graded.height
    else:
        grades, candidates = [], sig.height
    cap_groups = [
        {"name": g, "count": int(c)}
        for g, c in df.group_by("cap_group").len().sort("cap_group").rows()
    ] if df.height else []
    return {
        "date": d,
        "total": df.height,
        "stages": stages,
        "breakout": {
            "total": br.height,
            "signal": sig.height,      # 推送信号 = 强
            "candidate": candidates,   # 观察池 = 强 + 一般
            "by_grade": grades,
            "by_cap": [
                {"name": g, "count": int(c)}
                for g, c in br.group_by("cap_group").len().sort("cap_group").rows()
            ] if br.height else [],
        },
        "cap_groups": cap_groups,
    }


@router.get("/history")
def history(days: int = Query(120, ge=5, le=400)) -> dict:
    """每日各阶段股票数(历史快照聚合, 供阶段分布趋势图)。

    数据源为 data/cycle_scan/date=*/ 下的每日快照; 缺少的日期自动跳过。
    注意: 历史快照由 backfill_snapshots 用当前算法回算, 与当日旧版本可能有算法迭代差异。
    """
    return cycle_stage.history_counts(days)


@router.get("/scan")
def scan(
    q: str | None = Query(None, description="按代码或名称模糊搜索"),
    stage: int | None = Query(None, ge=1, le=6),
    cap_group: str | None = Query(None),
    conf: str | None = Query(None),
    signal_only: bool = Query(False),
    grade: str | None = Query(None, description="信号分级: 强(大盘) / 一般(中盘)"),
    limit: int = Query(200, ge=1, le=2000),
    order_by: str = Query("cap_yi"),
) -> dict:
    """最新快照筛选。

    signal_only=true 只返回推送信号(强: ≥300 亿, 已排除启动期与量比≥3)。
    grade 按 signal_grade 筛选: 强=推送 / 一般=中盘观察; 旧快照无该列时忽略而不报错。
    """
    df, d = cycle_stage.latest_snapshot()
    if df.is_empty():
        raise HTTPException(404, "周期快照不存在，请先运行全市场扫描")
    if q and q.strip():
        import re as _re
        pat = _re.escape(q.strip().upper())
        df = df.filter(
            pl.col("symbol").str.to_uppercase().str.contains(pat)
            | pl.col("name").fill_null("").str.to_uppercase().str.contains(pat)
        )
    if stage is not None:
        df = df.filter(pl.col("stage") == stage)
    if cap_group:
        df = df.filter(pl.col("cap_group") == cap_group)
    if conf:
        df = df.filter(pl.col("stage_conf") == conf)
    if signal_only:
        df = df.filter(pl.col("breakout_signal") == True)  # noqa: E712
    if grade and "signal_grade" in df.columns:
        # grade=一般 即「仅观察」: 该档 breakout_signal 为 false, 不能叠加推送条件
        df = df.filter(pl.col("signal_grade") == grade)
    sort_col = order_by if order_by in df.columns else "cap_yi"
    df = df.sort(sort_col, descending=True, nulls_last=True)
    rows = _json_safe(df.head(limit).to_dicts())
    return {"date": d, "total": df.height, "returned": len(rows), "rows": rows}


@router.get("/stock/{symbol}")
def stock(symbol: str, days: int = Query(180, ge=20, le=400)) -> dict:
    """单票阶段时序(前端画阶段色带)。"""
    try:
        df = cycle_stage.stock_series(symbol, days=days)
    except FileNotFoundError:
        raise HTTPException(404, "无该标的行情")
    if df.is_empty():
        raise HTTPException(404, f"未找到 {symbol} 的行情数据")
    cur = df.tail(1).to_dicts()[0]
    hist = df.select([
        "date", "close", "stage", "stage_name", "stage_score", "stage_conf",
        "days_in_stage", "pos250", "vol_ratio20",
    ])
    return {
        "symbol": symbol,
        "name": cur.get("name"),
        "current": _json_safe([cur])[0],
        "series": _json_safe(hist.to_dicts()),
        "stage_meta": STAGE_META,
    }


@router.post("/scan/run")
def run_scan(tail_files: int = Query(500, ge=260, le=1200)) -> dict:
    """重算全市场快照(后台线程, 免阻塞请求)。"""
    if _run_state["running"]:
        return {"ok": False, "message": "扫描已在运行中", **_run_state}
    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "message": "扫描已在运行中", **_run_state}

    def _work() -> None:
        _run_state.update({"running": True, "error": None})
        try:
            t0 = time.time()
            snap = cycle_stage.scan_market(tail_files=tail_files)
            _run_state["last"] = {
                "date": str(snap["date"].max()),
                "rows": snap.height,
                "cost_s": round(time.time() - t0, 1),
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        except Exception as exc:  # noqa: BLE001
            _run_state["error"] = f"{exc}\n{traceback.format_exc()[-800:]}"
        finally:
            _run_state["running"] = False
            _run_lock.release()

    threading.Thread(target=_work, name="cycle-scan", daemon=True).start()
    return {"ok": True, "message": "扫描已启动", "state": _run_state}


@router.get("/scan/status")
def scan_status() -> dict:
    return dict(_run_state)
