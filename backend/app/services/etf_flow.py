"""核心 ETF 成交额活跃度 — 取数、落盘、序列计算。

口径说明（重要）：
本模块只用 ETF 二级市场的「成交额」，**不是**一级市场净申赎。
成交额放大 ≠ 资金净流入，展示文案不得写成"资金流入"。

数据源：东方财富公开日K接口（无需 key，字段 6 = 成交额，单位元）。

落盘：data/etf_flow/daily.parquet（长表 date / symbol / name / close / amount_yi）
派生指标（写入 market_metrics 宽表）：
- etf_amount_yi  篮子当日成交额合计（亿）
- etf_ratio20    篮子成交额 / 前 20 个交易日篮子中位数（倍数）
- etf_ratio60    篮子成交额 / 前 60 个交易日篮子中位数（倍数）
- etf_breadth    单只 ETF 的 20 日中位倍数 ≥ 1.5 的只数占比（%）

基准用中位数而非算术均值：单只 ETF 偶发的爆量日（如 510300 出现 190 亿）会把均值抬高
两三倍，导致正常交易日被判成"极度缩量"，排序会失真。
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl
import requests

logger = logging.getLogger(__name__)

DIRNAME = "etf_flow"
FILENAME = "daily.parquet"

# 20 只核心 ETF（宽基为主 + 主要行业/跨境），与岗位看板「核心篮子」口径一致
CORE_ETFS: list[tuple[str, str]] = [
    ("510300", "沪深300ETF华泰柏瑞"),
    ("510500", "中证500ETF南方"),
    ("512100", "中证1000ETF南方"),
    ("159915", "创业板ETF易方达"),
    ("588000", "科创50ETF华夏"),
    ("510050", "上证50ETF华夏"),
    ("159919", "沪深300ETF嘉实"),
    ("510310", "沪深300ETF易方达"),
    ("512880", "证券ETF国泰"),
    ("512480", "半导体ETF国联安"),
    ("512760", "芯片ETF国泰"),
    ("512170", "医疗ETF华宝"),
    ("159928", "消费ETF汇添富"),
    ("518880", "黄金ETF华安"),
    ("513100", "纳指ETF国泰"),
    ("513050", "中概互联网ETF易方达"),
    ("515790", "光伏ETF华泰柏瑞"),
    ("515030", "新能源车ETF华夏"),
    ("512690", "酒ETF鹏华"),
    ("159995", "芯片ETF华夏"),
]

_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}
_BREAKOUT_RATIO = 1.5  # "放量"阈值：单只 ETF 20 日中位倍数达到该值
_MIN_SAMPLES_20 = 20
_MIN_SAMPLES_60 = 60


def _secid(code: str) -> str:
    """沪市 ETF（5xxxxx / 588xxx）→ 1.；深市（159xxx）→ 0."""
    return ("1." if code.startswith(("5", "58")) else "0.") + code


def file_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / DIRNAME / FILENAME


def fetch_klines(code: str, beg: str, end: str = "20500101", timeout: float = 12.0) -> list[list[str]]:
    """拉单只 ETF 日K。返回原始行：[日期, 开, 收, 高, 低, 成交量, 成交额, ...]。"""
    params = {
        "secid": _secid(code),
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": "101",
        "fqt": "1",
        "beg": beg,
        "end": end,
        "lmt": "1000",
    }
    resp = requests.get(_URL, params=params, headers=_UA, timeout=timeout)
    resp.raise_for_status()
    data = resp.json().get("data") or {}
    return [line.split(",") for line in (data.get("klines") or [])]


def _tickflow_fallback(
    codes: list[str],
    start: str,
    end: datetime | None = None,
) -> pl.DataFrame:
    """东财失败时用 TickFlow 批量补 ETF 成交额，返回 etf_flow 长表 schema。

    TickFlow 与东财同为二级市场日K口径；只在东财被限流时兜底，不改变正常取数路径。
    """
    if not codes:
        return pl.DataFrame()
    from app.services import kline_sync

    names = {c: n for c, n in CORE_ETFS}
    symbols = [c + (".SH" if c.startswith(("5", "58")) else ".SZ") for c in codes]
    start_dt = datetime.strptime(start, "%Y%m%d")
    raw = kline_sync.sync_daily_batch(
        symbols,
        start_time=start_dt,
        end_time=end or datetime.now(),
    )
    if raw.is_empty():
        return pl.DataFrame()
    out = (
        raw.with_columns(
            pl.col("symbol").str.split(".").list.first().alias("symbol"),
            (pl.col("amount") / 1e8).round(4).alias("amount_yi"),
        )
        .filter(pl.col("symbol").is_in(codes) & (pl.col("amount_yi") > 0))
        .with_columns(
            pl.col("symbol").replace_strict(names, default=pl.col("symbol")).alias("name"),
            pl.col("date").cast(pl.Date),
        )
        .select(["date", "symbol", "name", "close", "amount_yi"])
    )
    return out.unique(subset=["date", "symbol"], keep="last")


def sync(data_dir: str | Path, beg: str | None = None, days: int = 30,
         sleep: float = 0.4) -> dict:
    """拉取并合并落盘。

    beg 显式起始日（首次回补用，如 "20150101"）；缺省时按 days 取最近窗口做增量。
    单只失败不阻断整体：失败后等待再试下一只，最后用 TickFlow 批量兜底。
    """
    root = Path(data_dir)
    if beg is None:
        start = (datetime.now() - timedelta(days=max(days, 20) * 2)).strftime("%Y%m%d")
    else:
        start = beg.replace("-", "")

    frames: list[pl.DataFrame] = []
    failed: list[str] = []
    for code, name in CORE_ETFS:
        try:
            rows = fetch_klines(code, start)
        except Exception as e:  # noqa: BLE001
            logger.warning("etf_flow 拉取失败 %s %s: %s", code, name, e)
            failed.append(code)
            continue
        finally:
            # 失败路径之前直接 continue，导致 20 只 ETF 瞬时打满被限流；
            # 这里无论成败都留出间隔。
            time.sleep(sleep)
        rec = []
        for r in rows:
            if len(r) < 7:
                continue
            try:
                d = date.fromisoformat(r[0])
                amount = float(r[6])
                close = float(r[2])
            except ValueError:
                continue
            if amount <= 0:
                continue  # 停牌/无成交日不入库
            rec.append({"date": d, "symbol": code, "name": name, "close": close,
                        "amount_yi": round(amount / 1e8, 4)})
        if rec:
            frames.append(pl.DataFrame(rec))

    fallback_rows = 0
    if failed:
        try:
            fb = _tickflow_fallback(failed, start)
            if not fb.is_empty():
                frames.append(fb)
                fallback_rows = fb.height
                got = set(fb["symbol"].to_list())
                failed = [c for c in failed if c not in got]
                logger.info(
                    "etf_flow TickFlow fallback: %d symbols -> %d rows, remaining failed=%d",
                    len(got), fallback_rows, len(failed),
                )
        except Exception as e:  # noqa: BLE001
            logger.warning("etf_flow TickFlow fallback failed: %s", e)

    if not frames:
        return {"written": 0, "failed": len(failed), "failed_codes": failed,
                "fallback_rows": 0, "as_of": None}

    new = pl.concat(frames).with_columns(pl.col("date").cast(pl.Date))

    dst = root / DIRNAME
    dst.mkdir(parents=True, exist_ok=True)
    out = dst / FILENAME
    if out.exists():
        old = pl.read_parquet(out).with_columns(pl.col("date").cast(pl.Date))
        merged = pl.concat([old, new], how="vertical_relaxed")
        # 同一天同一只以新拉到的为准（东财偶有当日数据被修正）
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
        "failed": len(failed),
        "failed_codes": failed,
        "fallback_rows": fallback_rows,
        "as_of": str(merged["date"].max()),
    }


def load_daily(data_dir: str | Path) -> pl.DataFrame:
    p = file_path(data_dir)
    if not p.exists():
        return pl.DataFrame()
    return pl.read_parquet(p).sort(["symbol", "date"])


def build_series(data_dir: str | Path) -> pl.DataFrame:
    """把长表压成「每日一行」的四个指标列，供 market_metrics 宽表 join。

    返回列：date, etf_amount_yi, etf_ratio20, etf_ratio60, etf_breadth
    数据不足时对应列为 null（而不是 0），避免污染分位。
    """
    d = load_daily(data_dir)
    if d.is_empty():
        return pl.DataFrame()

    # 单只 ETF 的 20 日 / 60 日中位基准（用前 N 日，不含当日）
    d = d.with_columns([
        pl.col("amount_yi").shift(1).over("symbol").rolling_median(
            window_size=_MIN_SAMPLES_20, min_samples=_MIN_SAMPLES_20
        ).over("symbol").alias("med20"),
        pl.col("amount_yi").shift(1).over("symbol").rolling_median(
            window_size=_MIN_SAMPLES_60, min_samples=_MIN_SAMPLES_60
        ).over("symbol").alias("med60"),
    ])
    d = d.with_columns([
        pl.when(pl.col("med20") > 0).then(pl.col("amount_yi") / pl.col("med20")).otherwise(None).alias("r20"),
    ])

    basket = (
        d.group_by("date")
        .agg([
            pl.col("amount_yi").sum().alias("etf_amount_yi"),
            pl.col("symbol").n_unique().alias("n_funds"),
            (pl.col("r20") >= _BREAKOUT_RATIO).sum().alias("n_breakout"),
            pl.col("r20").is_not_null().sum().alias("n_scored"),
        ])
        .sort("date")
    )

    basket = basket.with_columns([
        pl.when(pl.col("n_scored") > 0)
        .then(pl.col("n_breakout") / pl.col("n_scored") * 100.0)
        .otherwise(None)
        .alias("etf_breadth"),
        # 篮子自身的基准同样用中位数；不足 N 天时给 null
        pl.when(
            pl.col("etf_amount_yi").shift(1).rolling_median(
                window_size=_MIN_SAMPLES_20, min_samples=_MIN_SAMPLES_20) > 0
        ).then(
            pl.col("etf_amount_yi") / pl.col("etf_amount_yi").shift(1).rolling_median(
                window_size=_MIN_SAMPLES_20, min_samples=_MIN_SAMPLES_20)
        ).otherwise(None).alias("etf_ratio20"),
        pl.when(
            pl.col("etf_amount_yi").shift(1).rolling_median(
                window_size=_MIN_SAMPLES_60, min_samples=_MIN_SAMPLES_60) > 0
        ).then(
            pl.col("etf_amount_yi") / pl.col("etf_amount_yi").shift(1).rolling_median(
                window_size=_MIN_SAMPLES_60, min_samples=_MIN_SAMPLES_60)
        ).otherwise(None).alias("etf_ratio60"),
    ])

    return basket.select(["date", "etf_amount_yi", "etf_ratio20", "etf_ratio60", "etf_breadth"])


if __name__ == "__main__":  # 手工回补: python -m app.services.etf_flow
    import json
    import sys

    logging.basicConfig(level=logging.INFO)
    from app.config import settings

    beg = sys.argv[1] if len(sys.argv) > 1 else None
    print(json.dumps(sync(settings.data_dir, beg=beg), ensure_ascii=False))
