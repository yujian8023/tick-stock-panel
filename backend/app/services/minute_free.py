"""免权限分钟K兜底源（新浪财经）。

本地没有分钟数据、且当前能力档没有分钟权限（Free 版权限只有日K）时，
个股分时图不应该只剩一句"暂无数据"。这里用新浪公开的分钟K接口做只读兜底：

- ``scale=1``：1 分钟K，最多回溯约 5 个交易日（datalen=1023）
- ``scale=5``：5 分钟K，最多回溯约 22 个交易日——仅当 1 分钟窗口没覆盖到目标日时使用

只读、不落库：免费源的分辨率与本地全量分钟口径不一致（5 分钟、成交量单位、
复权基准都可能不同），写入 ``kline_minute`` 会污染做T信号与回测的输入。
需要落库的仍然是 Pro+ 的 ``sync_minute_single``。

数据形状与 ``kline_minute`` 对齐：symbol / datetime / open / high / low /
close / volume / amount。``volume`` 由新浪的"股"换算为"手"（÷100），与本地
分钟表一致。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.request
from datetime import date, datetime
from typing import Any

import polars as pl

logger = logging.getLogger(__name__)

SOURCE_NAME = "sina"
_URL = (
    "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_=/"
    "CN_MarketDataService.getKLineData?symbol={code}&scale={scale}&ma=no&datalen=1023"
)
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Referer": "https://finance.sina.com.cn/",
}
_JSONP = re.compile(r"=\((\[.*\])\)", re.S)

# 1 分钟窗口只有 ~5 个交易日、盘中每轮都要变；5 分钟窗口是历史兜底，缓存久一点。
_TTL = {1: 15.0, 5: 300.0}
_cache: dict[tuple[str, int], tuple[float, list[dict[str, Any]]]] = {}
_lock = threading.Lock()


def _sina_code(symbol: str) -> str | None:
    """``600000.SH`` → ``sh600000``；北交所新浪无分钟数据，返回 None。"""
    s = (symbol or "").strip().upper()
    if "." not in s:
        return None
    code, _, suffix = s.partition(".")
    if suffix == "SH":
        return f"sh{code}"
    if suffix == "SZ":
        return f"sz{code}"
    return None


def _load(code: str, scale: int) -> list[dict[str, Any]]:
    now = time.time()
    key = (code, scale)
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _TTL.get(scale, 60.0):
            return hit[1]

    rows: list[dict[str, Any]] = []
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(_URL.format(code=code, scale=scale), headers=_HEADERS)
            body = urllib.request.urlopen(req, timeout=6).read().decode("utf-8", "replace")
            m = _JSONP.search(body)
            rows = json.loads(m.group(1)) if m else []
            last_err = None
            break
        except Exception as e:  # noqa: BLE001
            last_err = e
            time.sleep(0.4 * (attempt + 1))
    if last_err is not None:
        logger.warning("免费分钟源(%s) 拉取失败 %s scale=%s: %s", SOURCE_NAME, code, scale, last_err)
        return []

    with _lock:
        _cache[key] = (now, rows)
    return rows


def _to_frame(rows: list[dict[str, Any]], symbol: str) -> pl.DataFrame:
    if not rows:
        return pl.DataFrame(
            schema={
                "symbol": pl.String, "datetime": pl.Datetime("us"),
                "open": pl.Float64, "high": pl.Float64, "low": pl.Float64,
                "close": pl.Float64, "volume": pl.Float64, "amount": pl.Float64,
            }
        )
    parsed = []
    for r in rows:
        try:
            dt = datetime.fromisoformat(str(r["day"]))
            close = float(r["close"])
            parsed.append({
                "symbol": symbol,
                "datetime": dt,
                "open": float(r["open"]),
                "high": float(r["high"]),
                "low": float(r["low"]),
                "close": close,
                "volume": float(r.get("volume") or 0) / 100.0,
                "amount": float(r.get("amount") or 0),
            })
        except (KeyError, TypeError, ValueError):
            continue
    if not parsed:
        return _to_frame([], symbol)
    return pl.DataFrame(parsed).with_columns(pl.col("datetime").cast(pl.Datetime("us")))


def fetch_minute_free(
    symbol: str, trade_date: date, asset_type: str = "stock",
) -> tuple[pl.DataFrame, int]:
    """取某只标的某交易日的免费分钟K。

    返回 ``(df, granularity)``；取不到时返回空 DataFrame 与 0。
    ``granularity`` 是实际分辨率（1 或 5 分钟），调用方据此在响应里标注。
    """
    if asset_type == "index":
        return _to_frame([], symbol), 0
    code = _sina_code(symbol)
    if not code:
        return _to_frame([], symbol), 0

    day = trade_date.isoformat()
    for scale in (1, 5):
        rows = _load(code, scale)
        picked = [r for r in rows if str(r.get("day", ""))[:10] == day]
        if picked:
            return _to_frame(picked, symbol).sort("datetime"), scale
    return _to_frame([], symbol), 0


def fetch_minute_free_range(
    symbol: str, asset_type: str = "stock", days: int = 10,
) -> tuple[pl.DataFrame, int]:
    """取最近 N 个交易日的免费分钟K（多日分时兜底）。

    1 分钟窗口（~5 日）覆盖到的日期用 1 分钟；更早的日期用 5 分钟补齐，
    两者按 ``datetime`` 天然不重叠（同一日只会来自其中一个分辨率）。
    返回 ``(df, 使用到的最细分辨率)``。
    """
    if asset_type == "index":
        return _to_frame([], symbol), 0
    code = _sina_code(symbol)
    if not code:
        return _to_frame([], symbol), 0

    def _by_date(scale: int) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in _load(code, scale):
            grouped.setdefault(str(r.get("day", ""))[:10], []).append(r)
        return grouped

    fine, coarse = _by_date(1), _by_date(5)
    merged: dict[str, list[dict[str, Any]]] = dict(coarse)
    merged.update(fine)  # 同日优先 1 分钟
    dates = sorted(d for d in merged if d)[-days:]
    rows = [r for d in dates for r in merged[d]]
    gran = 1 if any(d in fine for d in dates) else (5 if dates else 0)
    return _to_frame(rows, symbol).sort("datetime"), gran
