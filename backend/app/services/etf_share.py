"""沪市核心 ETF 日度净申购 — 份额回补、净值对齐、序列计算。

口径（重要）：
  净申购 = 当日份额变化 × 当日单位净值（亿元），近似一级市场资金净流入。
  这与「成交额活跃度」是两回事：成交额是二级市场换手，净申购是一级市场申赎。

数据源：
- 份额：上交所官方披露接口 query.sse.com.cn（一次返回当日全市场 ETF，单位万份）
- 净值：天天基金 pingzhongdata 的 Data_netWorthTrend

局限（必须在展示文案里讲清）：
- 只覆盖沪市。深交所无免费历史日度份额源，深市 4 只（159915/159919/159928/159995）
  不在本指标口径内，故指标命名限定为「沪市核心 ETF」。
- 份额折算（拆分/合并）会让份额瞬间翻倍，若不处理会算出假天量申购。
  按 |Δ份额| / 前值 > 30% 标记 suspect，当日净申购置空（不静默当资金流）。

落盘：
- data/etf_share/shares.parquet  date / symbol / name / shares_yi
- data/etf_share/nav.parquet     date / symbol / nav

派生指标（写入 market_metrics 宽表）：
- etf_net_sub_yi  当日沪市核心 ETF 净申购合计（亿）
- etf_net_sub_5d  近 5 个交易日净申购累计（亿）
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import requests

logger = logging.getLogger(__name__)

DIRNAME = "etf_share"
SHARES_FILE = "shares.parquet"
NAV_FILE = "nav.parquet"

DEFAULT_BEG = "20150101"  # 2015 前沪市核心 ETF 不足 3 只，篮子口径不成立
SPLIT_ALERT = 0.30        # 单日份额变动超过该比例视为疑似折算
_NAV_WIN = 5

_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}

# 沪市核心 ETF（从 etf_flow.CORE_ETFS 中筛出 5xxxxx / 58xxxx，共 16 只）
SSE_ETFS: list[tuple[str, str]] = [
    ("510300", "沪深300ETF华泰柏瑞"),
    ("510500", "中证500ETF南方"),
    ("512100", "中证1000ETF南方"),
    ("588000", "科创50ETF华夏"),
    ("510050", "上证50ETF华夏"),
    ("510310", "沪深300ETF易方达"),
    ("512880", "证券ETF国泰"),
    ("512480", "半导体ETF国联安"),
    ("512760", "芯片ETF国泰"),
    ("512170", "医疗ETF华宝"),
    ("518880", "黄金ETF华安"),
    ("513100", "纳指ETF国泰"),
    ("513050", "中概互联网ETF易方达"),
    ("515790", "光伏ETF华泰柏瑞"),
    ("515030", "新能源车ETF华夏"),
    ("512690", "酒ETF鹏华"),
]

_SSE_URL = "https://query.sse.com.cn/commonQuery.do"
_SSE_SQLID = "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L"
_NAV_URL = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
_TZ = timezone(timedelta(hours=8))


def dir_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / DIRNAME


def shares_path(data_dir: str | Path) -> Path:
    return dir_path(data_dir) / SHARES_FILE


def nav_path(data_dir: str | Path) -> Path:
    return dir_path(data_dir) / NAV_FILE


# ---------------------------------------------------------------- 份额（上交所）


def fetch_sse_day(stat_date: str, timeout: float = 15.0) -> dict[str, float]:
    """拉取指定日期全市场沪市 ETF 份额。stat_date 形如 2025-06-01。

    返回 {代码: 亿份}；非交易日或节假日返回空 dict。
    """
    headers = {**_UA, "Referer": "https://www.sse.com.cn/"}
    params = {
        "isPagination": "true",
        "pageHelp.pageSize": "10000",
        "pageHelp.pageNo": "1",
        "pageHelp.beginPage": "1",
        "pageHelp.cacheSize": "1",
        "pageHelp.endPage": "1",
        "sqlId": _SSE_SQLID,
        "STAT_DATE": stat_date,
    }
    resp = requests.get(_SSE_URL, params=params, headers=headers, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    out: dict[str, float] = {}
    for row in data.get("result") or []:
        code = str(row.get("SEC_CODE") or "").strip()
        vol = row.get("TOT_VOL")
        if not code or vol in (None, ""):
            continue
        try:
            # TOT_VOL 单位是万份 → 亿份
            out[code] = round(float(vol) / 1e4, 4)
        except (TypeError, ValueError):
            continue
    return out


def _trade_days(data_dir: str | Path, beg: date, end: date) -> list[date]:
    """交易日列表。优先用 market_metrics 宽表的交易日历（A 股交易日与 ETF 披露一致），
    缺失时退化为自然日全量循环（非交易日请求返回空，由调用方跳过）。"""
    cal = Path(data_dir) / "market_metrics" / "market_metrics.parquet"
    if cal.exists():
        try:
            ds = pl.read_parquet(cal, columns=["date"])["date"].to_list()
            ds = [d for d in ds if beg <= d <= end]
            if ds:
                return sorted(ds)
        except Exception as exc:  # noqa: BLE001
            logger.warning("etf_share: 交易日历读取失败，退回自然日循环 %s", exc)
    out, d = [], beg
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def sync_shares(data_dir: str | Path, beg: str | None = None, days: int = 40,
                sleep: float = 0.08, progress_every: int = 200) -> dict:
    """按交易日循环回补沪市 ETF 份额并落盘。

    beg 显式指定回补起点（形如 20150101）；缺省时按已有数据做增量（重补最近 days 天，
    覆盖交易所事后修正）。单日失败只跳过该日，不中断整体回补。
    """
    root = Path(data_dir)
    existing = load_shares(root)
    today = datetime.now(_TZ).date()

    if beg:
        start = date(int(beg[0:4]), int(beg[4:6]), int(beg[6:8]))
    elif not existing.is_empty():
        last = existing["date"].max()
        start = last - timedelta(days=max(days, 10))
    else:
        start = date(int(DEFAULT_BEG[0:4]), int(DEFAULT_BEG[4:6]), int(DEFAULT_BEG[6:8]))

    days_list = _trade_days(root, start, today)
    frames: list[pl.DataFrame] = []
    failed: list[str] = []
    empty = 0
    names = {c: n for c, n in SSE_ETFS}

    for i, d in enumerate(days_list, 1):
        try:
            snap = fetch_sse_day(d.isoformat())
        except Exception as exc:  # noqa: BLE001
            logger.warning("etf_share: %s 拉取失败 %s", d, exc)
            failed.append(str(d))
            time.sleep(max(sleep, 0.5))  # 失败后退避，避免连续打爆接口
            continue
        if not snap:
            empty += 1  # 非交易日 / 尚未披露
        rec = [
            {"date": d, "symbol": code, "name": names[code], "shares_yi": snap[code]}
            for code, _ in SSE_ETFS
            if code in snap
        ]
        if rec:
            frames.append(pl.DataFrame(rec))
        if progress_every and i % progress_every == 0:
            logger.info("etf_share: 回补进度 %d/%d (截至 %s)", i, len(days_list), d)
        time.sleep(sleep)

    if not frames:
        return {"written": existing.height, "rows_new": 0, "failed": len(failed),
                "as_of": str(existing["date"].max()) if not existing.is_empty() else None}

    new = pl.concat(frames).with_columns(pl.col("date").cast(pl.Date))
    dst = dir_path(root)
    dst.mkdir(parents=True, exist_ok=True)
    out = shares_path(root)
    if out.exists():
        old = pl.read_parquet(out).with_columns(pl.col("date").cast(pl.Date))
        merged = pl.concat([old, new], how="vertical_relaxed")
        merged = merged.unique(subset=["date", "symbol"], keep="last", maintain_order=True)
    else:
        merged = new
    merged = merged.sort(["date", "symbol"])

    tmp = out.with_suffix(".parquet.tmp")
    merged.write_parquet(tmp)
    tmp.replace(out)

    return {
        "written": merged.height,
        "rows_new": new.height,
        "days": len(days_list),
        "empty_days": empty,
        "failed": len(failed),
        "failed_dates": failed[:10],
        "as_of": str(merged["date"].max()),
        "start": str(merged["date"].min()),
    }


def load_shares(data_dir: str | Path) -> pl.DataFrame:
    p = shares_path(data_dir)
    if not p.exists():
        return pl.DataFrame()
    return pl.read_parquet(p).with_columns(pl.col("date").cast(pl.Date))


# ---------------------------------------------------------------- 净值（天天基金）


def fetch_nav(code: str, timeout: float = 20.0) -> list[tuple[date, float]]:
    """单只 ETF 的单位净值日序列。

    时间戳必须按 UTC+8 解析（fromtimestamp + tz），用 utcfromtimestamp 会整体偏一天，
    导致净值与份额错位。
    """
    resp = requests.get(
        _NAV_URL.format(code=code),
        headers={**_UA, "Referer": "https://fund.eastmoney.com/"},
        timeout=timeout,
    )
    resp.raise_for_status()
    txt = resp.text
    m = re.search(r"Data_netWorthTrend\s*=\s*(\[.*?\])\s*;", txt, re.S)
    if not m:
        return []
    raw = m.group(1).replace("x:", '"x":').replace("y:", '"y":')
    try:
        rows = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("etf_share: 净值解析失败 %s", code)
        return []
    out: list[tuple[date, float]] = []
    for r in rows:
        try:
            d = datetime.fromtimestamp(int(r["x"]) / 1000, _TZ).date()
            out.append((d, float(r["y"])))
        except (KeyError, TypeError, ValueError, OSError):
            continue
    return out


def sync_nav(data_dir: str | Path, sleep: float = 0.1, beg: str | None = None) -> dict:
    """拉取 16 只的净值日序列并落盘（整段覆盖，净值口径稳定无增量必要）。"""
    root = Path(data_dir)
    lo = date(int(beg[0:4]), int(beg[4:6]), int(beg[6:8])) if beg else None
    frames: list[pl.DataFrame] = []
    failed: list[str] = []
    for code, name in SSE_ETFS:
        try:
            series = fetch_nav(code)
        except Exception as exc:  # noqa: BLE001
            logger.warning("etf_share: 净值拉取失败 %s %s: %s", code, name, exc)
            failed.append(code)
            continue
        rec = [
            {"date": d, "symbol": code, "nav": nav}
            for d, nav in series
            if (lo is None or d >= lo) and nav > 0
        ]
        if rec:
            frames.append(pl.DataFrame(rec))
        time.sleep(sleep)

    if not frames:
        return {"written": 0, "failed": len(failed), "failed_codes": failed}

    merged = (
        pl.concat(frames)
        .with_columns(pl.col("date").cast(pl.Date))
        .unique(subset=["date", "symbol"], keep="last")
        .sort(["date", "symbol"])
    )
    dst = dir_path(root)
    dst.mkdir(parents=True, exist_ok=True)
    out = nav_path(root)
    tmp = out.with_suffix(".parquet.tmp")
    merged.write_parquet(tmp)
    tmp.replace(out)
    return {"written": merged.height, "failed": len(failed), "failed_codes": failed,
            "start": str(merged["date"].min()), "as_of": str(merged["date"].max())}


def sync_nav_if_stale(data_dir: str | Path, max_lag_days: int = 0) -> dict:
    """净值只在缺失或落后于份额时整段重拉，避免盘后每天都打 16 次接口。

    容差必须是 0：份额每天更新，若给几天缓冲，净值会一直停在旧日期，
    新日期的净申购就会用过期净值折算。
    """
    nv = load_nav(data_dir)
    sh = load_shares(data_dir)
    if nv.is_empty() or sh.is_empty():
        return sync_nav(data_dir)
    if nv["date"].max() < sh["date"].max() - timedelta(days=max_lag_days):
        return sync_nav(data_dir)
    return {"skipped": "fresh", "as_of": str(nv["date"].max())}


def load_nav(data_dir: str | Path) -> pl.DataFrame:
    p = nav_path(data_dir)
    if not p.exists():
        return pl.DataFrame()
    return pl.read_parquet(p).with_columns(pl.col("date").cast(pl.Date))


# ---------------------------------------------------------------- 序列


def build_series(data_dir: str | Path) -> pl.DataFrame:
    """把份额 + 净值压成每日一行，供 market_metrics 宽表 join。

    返回列：date, etf_net_sub_yi, etf_net_sub_5d, etf_net_sub_pos_pct,
            etf_aum_yi, etf_net_sub_pct_aum
    数据不足时给 null（不是 0），避免污染分位。
    """
    sh = load_shares(data_dir)
    nv = load_nav(data_dir)
    if sh.is_empty():
        return pl.DataFrame()

    df = sh.sort(["symbol", "date"])
    if not nv.is_empty():
        df = df.join(nv, on=["date", "symbol"], how="left")
        df = df.with_columns(pl.col("nav").forward_fill().over("symbol"))
    else:
        df = df.with_columns(pl.lit(None, dtype=pl.Float64).alias("nav"))

    df = df.with_columns([
        pl.col("shares_yi").shift(1).over("symbol").alias("prev_sh"),
    ])
    df = df.with_columns([
        (pl.col("shares_yi") - pl.col("prev_sh")).alias("d_sh"),
    ])
    # 疑似份额折算：单日变动超过阈值 → 当日净申购置空，不外推假资金流
    df = df.with_columns([
        pl.when(
            (pl.col("prev_sh") > 0) & ((pl.col("d_sh").abs() / pl.col("prev_sh")) > SPLIT_ALERT)
        ).then(True).otherwise(False).alias("suspect"),
    ])
    df = df.with_columns([
        pl.when(pl.col("prev_sh").is_not_null() & pl.col("nav").is_not_null() & ~pl.col("suspect"))
        .then(pl.col("d_sh") * pl.col("nav"))
        .otherwise(None).alias("net_sub_yi"),
        # 份额 × 净值 = 单只 ETF 规模；按日汇总得到篮子规模
        (pl.col("shares_yi") * pl.col("nav")).alias("aum_yi"),
    ])

    basket = (
        df.group_by("date")
        .agg([
            pl.col("net_sub_yi").sum().alias("etf_net_sub_yi"),
            pl.col("net_sub_yi").is_not_null().sum().alias("n_scored"),
            (pl.col("net_sub_yi") > 0).sum().alias("n_pos"),
            pl.col("symbol").n_unique().alias("n_funds"),
            pl.col("aum_yi").sum().alias("etf_aum_yi"),
        ])
        .sort("date")
    )
    # 某日全部命中 suspect/缺净值时 sum 为 0，语义上应是"无数据"而非"零净申购"
    basket = basket.with_columns([
        pl.when(pl.col("n_scored") > 0).then(pl.col("etf_net_sub_yi")).otherwise(None).alias("etf_net_sub_yi"),
        pl.when(pl.col("n_scored") > 0)
        .then(pl.col("n_pos") / pl.col("n_scored") * 100.0)
        .otherwise(None).alias("etf_net_sub_pos_pct"),
        pl.when(pl.col("n_scored") >= 3)
        .then(
            pl.col("etf_net_sub_yi").rolling_sum(window_size=_NAV_WIN, min_samples=_NAV_WIN)
        ).otherwise(None).alias("etf_net_sub_5d"),
        # 净申购率：当日净申购 ÷ 前一交易日篮子规模，消除 ETF 规模扩张带来的绝对值失真
        pl.when(pl.col("etf_aum_yi").shift(1) > 0)
        .then(pl.col("etf_net_sub_yi") / pl.col("etf_aum_yi").shift(1) * 100.0)
        .otherwise(None).alias("etf_net_sub_pct_aum"),
    ])

    return basket.select([
        "date", "etf_net_sub_yi", "etf_net_sub_5d", "etf_net_sub_pos_pct",
        "etf_aum_yi", "etf_net_sub_pct_aum",
    ])


if __name__ == "__main__":  # 手工回补: python -m app.services.etf_share [20150101]
    import sys

    logging.basicConfig(level=logging.INFO)
    from app.config import settings

    beg = sys.argv[1] if len(sys.argv) > 1 else None
    print(json.dumps(sync_nav(settings.data_dir, beg=beg), ensure_ascii=False))
    print(json.dumps(sync_shares(settings.data_dir, beg=beg), ensure_ascii=False))
