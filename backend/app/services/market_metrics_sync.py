"""市场指标宽表的盘后同步。

宽表 ``market_metrics.parquet`` 是「regime 情绪序列 + 外部指数/股指序列 + 行业拥挤度」
的装配结果，此前由 ``scripts/market_metrics/build_market_metrics.py`` 手工重建。
本模块把同一套口径服务化，挂在盘后管道 regime 步骤之后，让指标每个交易日收盘后自动追平。

设计取舍
--------
* **整表重算而不是尾部切片**：源表都很小（regime 0.3MB、ext 合计 <1MB、crowd 0.1MB，
  产物 0.8MB），全量重算 <5s；整表重算能一并修复历史脏行和口径漂移，避免尾部分段与
  全量口径分裂。它是每日一次的离线任务，不在前端热路径上。
* **交易日对齐**：regime 可能残留非交易日行（曾出现过 2026-10-06 假期脏行），这类行在
  ext 序列里没有点位，会让 rolling 窗口出现 null 并毒化之后 250 天。这里以行情分区
  日期集合为准过滤。
* **缺失点位前向填充**：外部序列偶发缺点时用前值填充，同样是为了保护 rolling 统计。
"""

from __future__ import annotations

import logging
import os
from datetime import date
from pathlib import Path

import polars as pl

logger = logging.getLogger(__name__)

EXT_DIRNAME = "market_metrics/ext"
METRICS_DIRNAME = "market_metrics"
METRICS_FILENAME = "market_metrics.parquet"
CROWD_FILENAME = "industry_crowd.parquet"
REGIME_DIRNAME = "regime_history"

REGIME_COLS = [
    "date", "score", "limit_up", "limit_down", "up_ratio", "above_ma20_pct",
    "seal_rate", "max_consecutive", "total_amount", "avg_turnover",
    "broken_limit", "promo_rate",
]

# 外部序列 → 宽表列。键是 ext/*.parquet 里的列名，值是宽表列名。
EXT_SERIES: list[tuple[str, dict[str, str]]] = [
    ("csi_div", {"date": "date", "close": "csi_div_close"}),
    ("hs300", {"date": "date", "close": "hs300_close"}),
    ("csi1000", {"date": "date", "close": "csi1000_close"}),
    ("allshare_value", {"date": "date", "close": "value_close"}),
    ("allshare_growth", {"date": "date", "close": "growth_close"}),
    ("sh", {"date": "date", "close": "sh_close"}),
    ("cyb", {"date": "date", "close": "cyb_close"}),
    ("kc", {"date": "date", "close": "kc_close"}),
    ("cn10y", {"date": "date", "cn10y": "cn10y"}),
    ("hs300_pe", {"date": "date", "pe_ttm": "hs300_pe"}),
]

# ext/*.parquet 是离线快照，没有自动同步任务，会冻结在最后回补日（且可能抓到盘中价）。
# 这四类宽基指数在本地指数库 kline_index_daily 里有每日更新的权威收盘价，优先取本地。
LOCAL_INDEX = {
    "sh": "000001.SH",
    "hs300": "000300.SH",
    "csi1000": "000852.SH",
    "cyb": "399006.SZ",
    "kc": "000680.SH",
    "csi_div": "000922.SH",
    "allshare_value": "000058.SH",
    "allshare_growth": "000057.SH",
}


def _load_local_index(data_dir: Path, symbol: str, target_col: str) -> pl.DataFrame | None:
    root = Path(data_dir) / "kline_index_daily"
    if not root.exists():
        return None
    try:
        df = (
            pl.scan_parquet(str(root / "date=*" / "*.parquet"))
            .filter(pl.col("symbol") == symbol)
            .select([pl.col("date"), pl.col("close").cast(pl.Float64).alias(target_col)])
            .collect()
            .sort("date")
            .unique(subset=["date"], keep="last")
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("market_metrics: 本地指数 %s 读取失败 %s", symbol, exc)
        return None
    return df if not df.is_empty() else None


def _paths(data_dir: Path) -> tuple[Path, Path, Path]:
    root = Path(data_dir)
    metrics_dir = root / METRICS_DIRNAME
    return (
        root / REGIME_DIRNAME / "part.parquet",
        metrics_dir / CROWD_FILENAME,
        metrics_dir / METRICS_FILENAME,
    )


def _trading_days(data_dir: Path) -> set[date]:
    """行情分区日期集合，作为交易日权威口径。"""
    root = Path(data_dir)
    days: set[date] = set()
    for dirname in ("kline_daily_enriched", "kline_index_daily"):
        d = root / dirname
        if not d.exists():
            continue
        for entry in os.scandir(d):
            if not entry.name.startswith("date="):
                continue
            try:
                days.add(date.fromisoformat(entry.name[5:]))
            except ValueError:
                continue
        if days:
            break
    return days


def _pick_ext(ext_dir: Path, name: str, mapping: dict[str, str]) -> pl.DataFrame | None:
    p = ext_dir / f"{name}.parquet"
    if not p.exists():
        return None
    d = pl.read_parquet(p)
    missing = [k for k in mapping if k not in d.columns]
    if missing:
        logger.warning("ext series %s missing columns %s, skipped", name, missing)
        return None
    return d.select([pl.col(k).alias(v) for k, v in mapping.items()])


def build(data_dir: Path) -> pl.DataFrame:
    """按既定口径装配宽表，返回 DataFrame（不落盘）。"""
    regime_p, crowd_p, _ = _paths(data_dir)
    if not regime_p.exists():
        raise FileNotFoundError(f"regime 历史不存在: {regime_p}")

    schema = pl.read_parquet_schema(regime_p)
    reg = (
        pl.read_parquet(regime_p)
        .select([c for c in REGIME_COLS if c in schema])
        .sort("date")
    )

    # 交易日对齐：剔除 regime 里残留的非交易日行
    days = _trading_days(data_dir)
    dropped = 0
    if days:
        keep = reg.filter(pl.col("date").is_in(list(days)))
        dropped = reg.height - keep.height
        if dropped:
            logger.info("market_metrics: 剔除 %d 个非交易日行", dropped)
        reg = keep

    base = reg
    ext_dir = Path(data_dir) / EXT_DIRNAME
    for name, mapping in EXT_SERIES:
        frame = _pick_ext(ext_dir, name, mapping)
        sym = LOCAL_INDEX.get(name)
        if sym and mapping.get("close"):
            local = _load_local_index(data_dir, sym, mapping["close"])
            if local is not None:
                # 本地权威值覆盖同日 ext；ext 独有的尾部日期保留（本地尚未同步到的部分）
                frame = local if frame is None else (
                    pl.concat([local, frame], how="vertical")
                    .unique(subset=["date"], keep="first")
                    .sort("date")
                )
        if frame is None:
            logger.warning("market_metrics: ext 序列缺失 %s，相关指标置空", name)
            for src, dst in mapping.items():
                if src != "date":
                    base = base.with_columns(pl.lit(None, dtype=pl.Float64).alias(dst))
            continue
        base = base.join(frame, on="date", how="left")

    # 月频 PE／低频序列前向填充到日频；指数缺点位同样前向填充，避免毒化 rolling
    base = base.sort("date").with_columns([
        pl.col("hs300_pe").forward_fill(),
        pl.col("cn10y").forward_fill(),
        pl.col("sh_close").forward_fill(),
    ])

    base = base.with_columns([
        # 股债性价比：沪深300 盈利收益率(%) - 10Y 国债收益率(%)
        ((1.0 / pl.col("hs300_pe")) * 100.0 - pl.col("cn10y")).alias("erp"),
        # 风格轮动比值
        (pl.col("csi_div_close") / pl.col("cyb_close")).alias("div_growth"),
        (pl.col("hs300_close") / pl.col("csi1000_close")).alias("large_small"),
        (pl.col("value_close") / pl.col("growth_close")).alias("value_growth"),
        (pl.col("total_amount") / 1e8).alias("amount_yi"),
        (pl.col("sh_close") / pl.col("sh_close").shift(1) - 1).alias("sh_ret"),
    ])

    # 指数序列前向填充已在上面统一处理，这里直接算滚动统计
    base = base.with_columns([
        (pl.col("sh_ret").rolling_std(20) * (252 ** 0.5) * 100).alias("vol20"),
        (pl.col("sh_ret").rolling_std(60) * (252 ** 0.5) * 100).alias("vol60"),
        (pl.col("sh_close") / pl.col("sh_close").rolling_mean(60) - 1).alias("ma60_dev"),
        (pl.col("sh_close") / pl.col("sh_close").rolling_mean(250) - 1).alias("ma250_dev"),
        (pl.col("sh_close") / pl.col("sh_close").rolling_max(250) - 1).alias("dd250"),
        (pl.col("amount_yi") / pl.col("amount_yi").rolling_mean(20)).alias("amount_ma20_ratio"),
        # 去规模效应：成交额在近 5 年（1250 日）窗口内的百分位，以及相对 250 日均额的倍数。
        # 绝对成交额随市场扩容长期增长（2005 年 66 亿 ≈ 2026 年 1.7 万亿），跨期只能看相对读数。
        (pl.col("amount_yi") / pl.col("amount_yi").rolling_mean(250, min_samples=120)).alias(
            "amount_ratio250"
        ),
        (
            pl.col("amount_yi").rolling_rank(1250, method="max", min_samples=250)
            / pl.col("amount_yi").is_not_null().cast(pl.Int32).rolling_sum(1250, min_samples=250)
            * 100
        ).alias("amount_pct5y"),
    ]).drop("sh_ret")

    if crowd_p.exists():
        base = base.join(pl.read_parquet(crowd_p), on="date", how="left")
    else:
        logger.warning("market_metrics: 行业拥挤度表缺失 %s", crowd_p)

    # 核心 ETF 篮子成交额序列（flow 分类 3 列）。缺失时留 null, 页面按无数据处理。
    try:
        from app.services import etf_flow

        etf_series = etf_flow.build_series(data_dir)
        if not etf_series.is_empty():
            base = base.join(etf_series, on="date", how="left")
        else:
            logger.warning("market_metrics: ETF 篮子序列为空，etf_* 指标置空")
    except Exception as exc:  # noqa: BLE001
        logger.warning("market_metrics: ETF 篮子序列构建失败 %s", exc)

    # 沪市核心 ETF 净申购序列（flow 分类 2 列）。份额源为上交所披露，缺数据时留 null。
    try:
        from app.services import etf_share

        net_series = etf_share.build_series(data_dir)
        if not net_series.is_empty():
            base = base.join(net_series, on="date", how="left")
        else:
            logger.warning("market_metrics: ETF 净申购序列为空，etf_net_sub_* 置空")
    except Exception as exc:  # noqa: BLE001
        logger.warning("market_metrics: ETF 净申购序列构建失败 %s", exc)

    # 成交额头部集中度（flow 分类 tc_* 5 列）。逐日扫个股成交额，带缓存增量更新。
    try:
        from app.services import turnover_conc

        tc_series = turnover_conc.build_series(data_dir)
        if not tc_series.is_empty():
            base = base.join(tc_series, on="date", how="left")
        else:
            logger.warning("market_metrics: 集中度序列为空，tc_* 指标置空")
    except Exception as exc:  # noqa: BLE001
        logger.warning("market_metrics: 集中度序列构建失败 %s", exc)

    return base.with_columns(pl.col("date").cast(pl.Date)).sort("date")


def rebuild(data_dir: Path) -> dict:
    """重算宽表并原子替换落盘，返回摘要。"""
    _, _, out_p = _paths(data_dir)
    # 行业拥挤度是宽表 4 列(ind_*)的上游, 必须同批更新, 否则当日这些列为 null。
    # 失败不阻断宽表: 宽表照常产出, ind_* 记空值, 由页面按缺失处理。
    try:
        from app.services import industry_crowd_sync

        industry_crowd_sync.rebuild(data_dir)
    except Exception as exc:  # noqa: BLE001
        logger.warning("industry_crowd rebuild failed (soft): %s", exc)
    # ETF 篮子成交额是 flow 分类 3 列的来源；增量拉取失败不阻断宽表（列记空值）。
    try:
        from app.services import etf_flow

        etf_flow.sync(data_dir, days=30)
    except Exception as exc:  # noqa: BLE001
        logger.warning("etf_flow sync failed (soft): %s", exc)
    # ETF 每日份额是 flow 分类 etf_net_sub_* 两列的来源；增量回补最近窗口，失败不阻断宽表。
    try:
        from app.services import etf_share

        etf_share.sync_shares(data_dir, days=10)
        etf_share.sync_nav_if_stale(data_dir)
    except Exception as exc:  # noqa: BLE001
        logger.warning("etf_share sync failed (soft): %s", exc)
    # 国债收益率 / 沪深300 估值这两个外部序列本地库没有，需自己续到最新交易日。
    try:
        from app.services import ext_series

        ext_series.sync(data_dir)
    except Exception as exc:  # noqa: BLE001
        logger.warning("ext_series sync failed (soft): %s", exc)
    base = build(data_dir)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_p.with_suffix(".parquet.tmp")
    base.write_parquet(tmp)
    os.replace(tmp, out_p)
    summary = {
        "rows": base.height,
        "cols": base.width,
        "start": str(base["date"].min()),
        "end": str(base["date"].max()),
        "file": str(out_p),
    }
    logger.info(
        "market_metrics rebuilt: %s rows=%d %s -> %s",
        out_p, base.height, summary["start"], summary["end"],
    )
    return summary


def sync_after_pipeline(data_dir: Path) -> dict:
    """盘后调用入口：宽表落后于 regime 时重算。无缺口则跳过，省一次写入。

    异常不在此吞掉，交由调用方按管道约定记入 stage_errors。
    """
    regime_p, _, out_p = _paths(data_dir)
    if not regime_p.exists():
        return {"skipped": "no_regime"}
    regime_max = pl.read_parquet(regime_p, columns=["date"])["date"].max()
    metrics_max = (
        pl.read_parquet(out_p, columns=["date"])["date"].max() if out_p.exists() else None
    )
    if metrics_max is not None and regime_max is not None and metrics_max >= regime_max:
        # 仅日期不落后还不够: 同日 regime 被覆写(如盘中触发后盘后重算)时宽表仍是旧值。
        # 用 mtime 判定 regime 是否比宽表新, 是则重算(整表重算 <5s, 代价可忽略)。
        try:
            if out_p.stat().st_mtime >= regime_p.stat().st_mtime:
                return {"skipped": "up_to_date", "as_of": str(metrics_max)}
        except OSError:
            pass
    return rebuild(data_dir)


if __name__ == "__main__":  # 手工重建: python -m app.services.market_metrics_sync
    logging.basicConfig(level=logging.INFO)
    import json

    from app.config import settings

    print(json.dumps(rebuild(Path(settings.data_dir)), ensure_ascii=False))
