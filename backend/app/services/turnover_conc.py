"""成交额头部集中度 — 每日「成交额前 N% 个股的成交额占全 A 比重」。

口径
----
* 样本：``kline_daily_enriched`` 当日全部个股（沪深京，成交额 > 0），不含指数与 ETF。
* 头部：按当日成交额降序取前 ``ceil(N% × 当日股票数)`` 只，家数随上市数量浮动；
  因此指标衡量的是「资金向最活跃的那一小撮股票的倾斜程度」，不是固定只数的成交占比。
* 分母：当日样本自身的成交额合计，与个股表同源；与 regime 的 ``total_amount`` 相差 <1%
  （后者含少量已退市/停牌口径差异），这里不混用，保证分子分母可比。
* 附带三列辅助读数：前 1% 占比、后 50% 占比、头部均值 ÷ 全市场中位数。

存储
----
逐日结果缓存在 ``market_metrics/turnover_conc.parquet``；宽表重算时只补缓存里缺的
交易日（首次回补全历史，之后每天 1 行），避免每次盘后都扫 5,000+ 个分区。
"""
from __future__ import annotations

import logging
import os
from datetime import date
from pathlib import Path

import polars as pl

logger = logging.getLogger(__name__)

DIRNAME = "market_metrics"
FILENAME = "turnover_conc.parquet"
KLINE_DIRNAME = "kline_daily_enriched"
TOP_PCT = 5.0
TOP1_PCT = 1.0


def file_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / DIRNAME / FILENAME


def _partitions(data_dir: Path) -> dict[date, Path]:
    root = data_dir / KLINE_DIRNAME
    out: dict[date, Path] = {}
    if not root.exists():
        return out
    for entry in os.scandir(root):
        if not entry.name.startswith("date="):
            continue
        part = Path(entry.path) / "part.parquet"
        if not part.exists():
            continue
        try:
            out[date.fromisoformat(entry.name[5:])] = part
        except ValueError:
            continue
    return out


def _compute(paths: list[Path]) -> pl.DataFrame:
    """对给定分区做截面集中度计算，返回每日一行。"""
    if not paths:
        return pl.DataFrame()
    lf = (
        pl.scan_parquet([str(p) for p in paths])
        .select(["date", "symbol", "amount"])
        .filter(pl.col("amount") > 0)
    )
    lf = lf.with_columns([
        pl.len().over("date").alias("_n"),
        pl.col("amount").rank("ordinal", descending=True).over("date").alias("_rk"),
        pl.col("amount").median().over("date").alias("_med"),
    ]).with_columns([
        (pl.col("_rk") <= (pl.col("_n") * TOP_PCT / 100).ceil()).alias("_top5"),
        (pl.col("_rk") <= (pl.col("_n") * TOP1_PCT / 100).ceil()).alias("_top1"),
        (pl.col("_rk") > pl.col("_n") - (pl.col("_n") // 2)).alias("_tail50"),
    ])
    k_top5 = (pl.col("_n").first() * TOP_PCT / 100).ceil()
    day = lf.group_by("date").agg([
        pl.col("_n").first().alias("tc_n"),
        k_top5.cast(pl.Int32).alias("tc_top5_n"),
        (pl.col("amount").filter(pl.col("_top5")).sum() / pl.col("amount").sum() * 100).alias("tc_top5_share"),
        (pl.col("amount").filter(pl.col("_top1")).sum() / pl.col("amount").sum() * 100).alias("tc_top1_share"),
        (pl.col("amount").filter(pl.col("_tail50")).sum() / pl.col("amount").sum() * 100).alias("tc_tail50_share"),
        # 头部个股平均成交额 ÷ 全市场中位数：把所有股票当成 1 只时的倍数
        (pl.col("amount").filter(pl.col("_top5")).sum() / k_top5 / pl.col("_med").first())
        .alias("tc_head_mult"),
    ])
    return day.with_columns([
        pl.col("tc_n").cast(pl.Int32),
        pl.col("tc_top5_share").round(2),
        pl.col("tc_top1_share").round(2),
        pl.col("tc_tail50_share").round(2),
        pl.col("tc_head_mult").round(2),
        pl.col("date").cast(pl.Date),
    ]).sort("date").collect()


def build_series(data_dir: str | Path, force: bool = False) -> pl.DataFrame:
    """增量构建并追加缓存；返回完整序列（date, tc_*）。"""
    data_dir = Path(data_dir)
    parts = _partitions(data_dir)
    if not parts:
        logger.warning("turnover_conc: 个股日线分区缺失，集中度置空")
        return pl.DataFrame()

    cached = pl.DataFrame()
    p = file_path(data_dir)
    if p.exists():
        try:
            cached = pl.read_parquet(p).sort("date")
        except Exception as exc:  # noqa: BLE001
            logger.warning("turnover_conc: 缓存读取失败 %s，全量重算", exc)
            cached = pl.DataFrame()

    have = set(cached["date"].to_list()) if not cached.is_empty() else set()
    # 最新一天可能盘中落过、收盘后要覆写，因此总是重算最后一个已缓存交易日
    todo = [d for d in sorted(parts) if force or d not in have or (have and d >= max(have))]
    if not todo:
        return cached

    fresh = _compute([parts[d] for d in todo])
    if fresh.is_empty():
        return cached
    merged = pl.concat([cached, fresh], how="vertical") if not cached.is_empty() else fresh
    merged = merged.unique(subset=["date"], keep="last").sort("date")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".parquet.tmp")
    merged.write_parquet(tmp)
    os.replace(tmp, p)
    logger.info("turnover_conc: 补算 %d 个交易日，缓存共 %d 行", len(todo), merged.height)
    return merged


if __name__ == "__main__":  # 手工回补: python -m app.services.turnover_conc
    logging.basicConfig(level=logging.INFO)
    from app.config import settings

    df = build_series(Path(settings.data_dir), force=True)
    print(df.tail(3))
