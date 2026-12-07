"""上证指数四度空间（Market Profile / TPO）轮廓。

口径：
- 以 30 分钟 K 线为一个 TPO 周期，把每根 K 线的 [low, high] 覆盖到的价格桶各记 1 个 TPO；
- 统计最近 N 个完整交易日的复合轮廓；
- POC = TPO 最多的价格桶；价值区 = 从 POC 向两侧扩展到覆盖 70% TPO 的区间（VAH/VAL）。

数据源优先使用自定义分钟源的 30m 数据（当前 stocksdk 约保留 31 个交易日），
不可用时降级为日线近似（每个交易日按 high/low 记 1 个 TPO），并在响应里标注 source。
"""
from __future__ import annotations

import logging
import math
import threading
import time
from datetime import date, datetime, time as dtime, timedelta
from typing import Any

import polars as pl

from app.market_time import CN_TZ, cn_now, cn_today
from app.services import kline_sync

logger = logging.getLogger(__name__)

PROFILE_MAX_DAYS = 20
PROFILE_VALUE_AREA = 0.70
_CACHE_TTL = 300.0
_CACHE_MAX = 8
_cache: dict[tuple[str, int, str], tuple[float, dict[str, Any]]] = {}
_cache_lock = threading.Lock()


def _bin_size(last_close: float) -> float:
    """价格桶宽度：上证 3000 点以上用 5 点，避免桶过细导致轮廓毛刺。"""
    return 5.0 if last_close >= 2000 else 1.0


def _last_complete_dates(bars: list[dict[str, Any]], days: int, now: datetime) -> list[date]:
    dates = sorted({b["date"] for b in bars if b.get("date") is not None})
    if not dates:
        return []
    # 盘中不把当天算进复合轮廓，避免半天数据把 POC/价值区拉偏
    if dates[-1] == now.date() and now.time() < dtime(15, 0):
        dates = dates[:-1]
    return dates[-days:]


def compute_tpo_profile(
    bars: list[dict[str, Any]],
    *,
    days: int,
    bin_size: float,
) -> dict[str, Any]:
    """纯计算：bars 需含 date/high/low/close（30m 或日线均可）。"""
    if not bars:
        return {}
    now = cn_now()
    keep = set(_last_complete_dates(bars, days, now))
    rows = [b for b in bars if b.get("date") in keep]
    if not rows:
        return {}

    lows = [float(b["low"]) for b in rows if b.get("low") is not None]
    highs = [float(b["high"]) for b in rows if b.get("high") is not None]
    if not lows or not highs:
        return {}
    base = math.floor(min(lows) / bin_size) * bin_size
    top = math.ceil(max(highs) / bin_size) * bin_size
    n_bins = max(1, int(round((top - base) / bin_size)))
    counts = [0] * n_bins

    for b in rows:
        low = float(b["low"])
        high = float(b["high"])
        if high < low:
            low, high = high, low
        lo = max(0, int(math.floor((low - base) / bin_size)))
        # high 恰好落在桶边界时归入下方桶，避免多算一个空桶
        hi = min(n_bins - 1, int(math.floor((high - base - 1e-9) / bin_size)))
        if hi < lo:
            hi = lo
        for i in range(lo, hi + 1):
            counts[i] += 1

    total = sum(counts)
    last = rows[-1]
    last_close = float(last.get("close") or (highs[-1] + lows[-1]) / 2)
    poc_idx = max(
        range(n_bins),
        key=lambda i: (counts[i], -abs(base + (i + 0.5) * bin_size - last_close)),
    )
    target = total * PROFILE_VALUE_AREA
    lo_i = hi_i = poc_idx
    cum = counts[poc_idx]
    while cum < target and (lo_i > 0 or hi_i < n_bins - 1):
        left = counts[lo_i - 1] if lo_i > 0 else -1
        right = counts[hi_i + 1] if hi_i < n_bins - 1 else -1
        if left >= right:
            lo_i -= 1
            cum += left
        else:
            hi_i += 1
            cum += right

    bins = []
    for i, c in enumerate(counts):
        p_low = base + i * bin_size
        p_high = p_low + bin_size
        bins.append(
            {
                "price_low": round(p_low, 2),
                "price_high": round(p_high, 2),
                "mid": round((p_low + p_high) / 2, 2),
                "tpo": c,
                "in_va": lo_i <= i <= hi_i,
                "is_poc": i == poc_idx,
            }
        )

    val = round(base + lo_i * bin_size, 2)
    vah = round(base + (hi_i + 1) * bin_size, 2)
    poc = round(base + (poc_idx + 0.5) * bin_size, 2)
    position = "above" if last_close > vah else "below" if last_close < val else "inside"
    return {
        "days": len(keep),
        "bin_size": bin_size,
        "poc": poc,
        "vah": vah,
        "val": val,
        "last_close": round(last_close, 2),
        "position": position,
        "total_tpo": total,
        "value_area_pct": round(cum / total * 100, 1) if total else 0,
        "session_count": len(keep),
        "bar_count": len(rows),
        "as_of": str(max(keep)),
        "start": str(min(keep)),
        "bins": bins,
    }


def _load_30m(symbol: str, days: int, now: datetime) -> tuple[list[dict[str, Any]], str]:
    end = datetime.combine(now.date(), dtime(15, 30), tzinfo=CN_TZ)
    start = end - timedelta(days=days * 4 + 15)
    df = kline_sync.fetch_minute_range(
        symbol, start_time=start, end_time=end, asset_type="index", freq="30m"
    )
    if df.is_empty() or "datetime" not in df.columns:
        return [], "none"
    df = df.with_columns(pl.col("datetime").dt.date().alias("date"))
    rows = [
        {
            "date": r["date"],
            "high": r["high"],
            "low": r["low"],
            "close": r["close"],
        }
        for r in df.select(["date", "high", "low", "close"]).to_dicts()
        if r["date"] <= now.date()
    ]
    return rows, "30m"


def _load_daily(repo, symbol: str, days: int, now: datetime) -> tuple[list[dict[str, Any]], str]:
    start = now.date() - timedelta(days=days * 4 + 30)
    df = repo.get_index_daily(
        symbol, start, now.date(), columns=["date", "high", "low", "close"]
    )
    if df.is_empty():
        return [], "none"
    rows = [
        {"date": r["date"], "high": r["high"], "low": r["low"], "close": r["close"]}
        for r in df.to_dicts()
        if r.get("date") is not None and r.get("high") is not None
    ]
    return rows, "daily_approx"


def load_market_profile(
    repo, symbol: str = "000001.SH", days: int = PROFILE_MAX_DAYS
) -> dict[str, Any]:
    """读取并缓存上证指数 TPO 轮廓。仅支持 1–20 个交易日。"""
    days = max(1, min(int(days), PROFILE_MAX_DAYS))
    now = cn_now()
    today = cn_today().isoformat()
    key = (symbol, days, today)
    ts = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
    if hit and ts - hit[0] < _CACHE_TTL:
        return hit[1]

    rows, source = _load_30m(symbol, days, now)
    if not rows:
        rows, source = _load_daily(repo, symbol, days, now)
    if not rows:
        return {
            "symbol": symbol,
            "days": days,
            "source": "none",
            "bins": [],
            "bins_note": "30 分钟与日线数据均不可用",
        }

    # 以最后一根 K 的收盘价决定桶宽，再用同一个桶宽重算
    last_close = float(rows[-1].get("close") or 0)
    result = compute_tpo_profile(rows, days=days, bin_size=_bin_size(last_close))
    if not result:
        return {
            "symbol": symbol,
            "days": days,
            "source": source,
            "bins": [],
            "bins_note": "没有完整交易日样本",
        }
    result.update({"symbol": symbol, "source": source})
    if source == "daily_approx":
        result["bins_note"] = "30 分钟源不可用，当前为日线近似轮廓（精度较低）"
    with _cache_lock:
        _cache[key] = (ts, result)
        while len(_cache) > _CACHE_MAX:
            oldest = min(_cache, key=lambda k: _cache[k][0])
            del _cache[oldest]
    return result
