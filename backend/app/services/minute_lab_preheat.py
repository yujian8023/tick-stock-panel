"""做T实验室样本池的盘后分钟预热（P1-1 横截面窗口累积）。

为什么需要单独一层：`minute_preheat` 面向「用户自选票补齐到画像可用（5 日）」，
一旦某票已有 5 日就不再拉，因此**不会把横截面窗口往后延长**；而做T策略族评价
要的是固定样本池每个交易日都齐、并逐日累积到 18 日以上。

口径：
- 固定样本池（默认 11 只，覆盖低波动 / 均值回归 / 混合三桶），可用
  `preferences.json` 的 `minute_lab_universe` 覆盖；固定池保证每个交易日横截面
  成员一致，不随自选变动。
- 每个交易日盘后只补 2 天（当天 + 前一天），幂等：当日分区已有该票则跳过。
  免费源只保留近 5 个交易日，2 天窗口留了补漏余量（当天漏跑，次日照样补齐）。
- 串行逐票、总耗时上限，失败软跳过，绝不阻断盘后管道。
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

logger = logging.getLogger(__name__)

# 默认样本池：与 P1-1 首轮矩阵的 11 只一致，保证窗口连续可比。
LAB_UNIVERSE: list[str] = [
    "000798.SZ", "000858.SZ", "002121.SZ", "002594.SZ", "300750.SZ",
    "301141.SZ", "510310.SH", "600737.SH", "600745.SH", "601318.SH",
    "688400.SH",
]

DAYS = 2
MAX_SECONDS = 240


def universe() -> list[str]:
    """样本池：偏好覆盖优先，否则用默认 11 只。"""
    try:
        from app.services import preferences

        override = preferences.get_minute_lab_universe()
    except Exception as e:  # noqa: BLE001
        logger.debug("读取实验室样本池偏好失败: %s", e)
        override = None
    return override or list(LAB_UNIVERSE)


def _has_date_rows(sym: str, data_dir: Path, day: str) -> bool:
    """当日分区里是否已有该票的行（幂等判断，避免重复拉取）。"""
    import polars as pl

    part_dir = Path(data_dir) / "kline_minute" / f"date={day}"
    if not part_dir.is_dir():
        return False
    for path in sorted(part_dir.glob("*.parquet")):
        try:
            df = pl.read_parquet(path, columns=["symbol"])
        except Exception:  # noqa: BLE001
            continue
        if sym in set(df["symbol"].unique().to_list()):
            return True
    return False


def preheat_lab(repo, capset, *, max_seconds: int = MAX_SECONDS) -> dict:
    """补齐实验室样本池近 DAYS 天分钟K，返回统计。"""
    from app.market_time import cn_today
    from app.services import kline_sync, minute_backfill

    stat = {
        "universe": 0, "skipped_today": 0, "synced": 0, "rows": 0,
        "failed": 0, "dates": 0, "skipped_reason": None,
    }
    if repo is None:
        stat["skipped_reason"] = "no repo"
        return stat
    if not minute_backfill.minute_source_available(capset):
        stat["skipped_reason"] = "minute source unavailable"
        logger.info("做T实验室预热跳过: 分钟源不可用")
        return stat

    symbols = universe()
    stat["universe"] = len(symbols)
    data_dir = Path(repo.store.data_dir)
    today = cn_today().isoformat()
    t0 = time.monotonic()

    for sym in symbols:
        if time.monotonic() - t0 > max_seconds:
            logger.info("做T实验室预热达到耗时上限 %ss，剩余留到下次", max_seconds)
            break
        try:
            if _has_date_rows(sym, data_dir, today):
                stat["skipped_today"] += 1
                continue
        except Exception as e:  # noqa: BLE001
            logger.debug("实验室幂等检查失败 %s: %s", sym, e)
        try:
            rows = kline_sync.sync_and_persist_minute(
                [sym], repo, capset, days=DAYS, force_full_days=True,
            )
            if rows:
                stat["synced"] += 1
                stat["rows"] += int(rows)
            else:
                stat["failed"] += 1
        except Exception as e:  # noqa: BLE001
            stat["failed"] += 1
            logger.warning("做T实验室预热失败 %s: %s", sym, e)

    stat["dates"] = len(list((data_dir / "kline_minute").glob("date=*")))

    if stat["rows"]:
        try:
            from app.services import intraday_t_signal, t_strategy_lab

            t_strategy_lab.invalidate_lab_cache()
            for sym in symbols:
                intraday_t_signal.invalidate_fit_cache(sym)
        except Exception as e:  # noqa: BLE001
            logger.debug("预热后清缓存失败: %s", e)
        try:
            from app.jobs.daily_pipeline import _refresh_single_view

            _refresh_single_view(repo, "kline_minute")
        except Exception as e:  # noqa: BLE001
            logger.warning("预热后刷新 kline_minute 视图失败: %s", e)

    logger.info(
        "做T实验室预热: 池 %d 只, 当日已齐 %d 只, 成功 %d 只/%d 行, 失败 %d 只, 分区 %d 天, 用时 %.1fs",
        stat["universe"], stat["skipped_today"], stat["synced"], stat["rows"],
        stat["failed"], stat["dates"], time.monotonic() - t0,
    )
    return stat
