"""盘后自选股分钟K预热（做T画像覆盖率）。

动机：做T画像依赖近 5 日分钟K，而分钟K只在被请求时落盘。盘后把「每个用户自选股」
里还没有足够分钟样本的票批量补齐，用户第二天打开就是有画像的状态。

与 Step 2.5（全市场分钟同步）的区别：那一步要求 kline.minute.batch 能力，免费源
环境永远被跳过；本步骤只认「分钟源是否可拉」（custom 源默认 stocksdk 即可），
数据量按自选去重后限量，不碰全市场。

节流：串行逐票、单票 5 日、总量与耗时都有上限，失败软跳过。
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_PER_USER = 20
MAX_TOTAL = 120
MAX_SECONDS = 300


def collect_symbols(
    data_dir: Path,
    *,
    per_user: int = MAX_PER_USER,
    total: int = MAX_TOTAL,
) -> list[str]:
    """收集所有用户自选（去重、按用户限量、总体截断）。

    读取顺序：全局 watchlist.parquet → 各租户 user_data/users/<uid>/watchlist.parquet。
    任一文件损坏只跳过，不影响其余用户。
    """
    import polars as pl

    seen: set[str] = set()
    out: list[str] = []

    def _take(path: Path) -> None:
        try:
            df = pl.read_parquet(path)
        except Exception as e:  # noqa: BLE001
            logger.debug("读取自选失败 %s: %s", path, e)
            return
        if "symbol" not in df.columns:
            return
        for sym in df["symbol"].to_list()[:per_user]:
            s = str(sym or "").strip().upper()
            if not s or s in seen:
                continue
            seen.add(s)
            out.append(s)

    root = Path(data_dir) / "user_data"
    _take(root / "watchlist.parquet")
    users_dir = root / "users"
    if users_dir.is_dir():
        for sub in sorted(users_dir.iterdir()):
            if len(out) >= total:
                break
            if sub.is_dir():
                _take(sub / "watchlist.parquet")
    return out[:total]


def preheat(repo, capset, *, days: int = 5, total: int = MAX_TOTAL,
            max_seconds: int = MAX_SECONDS) -> dict:
    """为「画像样本不足」的自选票补齐近 N 日分钟K，返回统计。"""
    from app.services import intraday_t_signal, kline_sync, minute_backfill
    from datetime import date

    stat = {"candidates": 0, "need": 0, "synced": 0, "rows": 0, "failed": 0, "skipped": 0}
    if repo is None:
        return stat
    if not minute_backfill.minute_source_available(capset):
        stat["skipped"] = -1  # 语义: 数据源不支持
        logger.info("自选分钟预热跳过: 分钟源不可用")
        return stat

    symbols = collect_symbols(repo.store.data_dir, total=total)
    stat["candidates"] = len(symbols)
    today = date.today()

    # 先判定缺口，只补画像确实不足的票（多数票本地已有 5 日，避免重复拉取）
    need: list[str] = []
    for sym in symbols:
        try:
            fit = intraday_t_signal.compute_t_fit(repo, repo.store.data_dir, sym, today)
        except Exception as e:  # noqa: BLE001
            logger.debug("画像预检失败 %s: %s", sym, e)
            need.append(sym)
            continue
        if fit.get("insufficient"):
            need.append(sym)
    stat["need"] = len(need)

    t0 = time.monotonic()
    for sym in need:
        if time.monotonic() - t0 > max_seconds:
            logger.info("自选分钟预热达到耗时上限 %ss，剩余 %d 只留到下次", max_seconds, len(need))
            break
        try:
            rows = kline_sync.sync_and_persist_minute(
                [sym], repo, capset, days=days, force_full_days=True,
            )
            if rows:
                stat["synced"] += 1
                stat["rows"] += int(rows)
            else:
                stat["failed"] += 1
        except Exception as e:  # noqa: BLE001
            stat["failed"] += 1
            logger.warning("自选分钟预热失败 %s: %s", sym, e)

    if stat["synced"]:
        try:
            from app.services import intraday_t_signal

            for sym in symbols:
                intraday_t_signal.invalidate_fit_cache(sym)
        except Exception as e:  # noqa: BLE001
            logger.debug("画像缓存批量清理失败: %s", e)
        try:
            from app.jobs.daily_pipeline import _refresh_single_view

            _refresh_single_view(repo, "kline_minute")
        except Exception as e:  # noqa: BLE001
            logger.warning("自选分钟预热后刷新视图失败: %s", e)

    logger.info(
        "自选分钟预热完成: 自选 %d 只, 缺口 %d 只, 成功 %d 只/%d 行, 失败 %d 只, 用时 %.1fs",
        stat["candidates"], stat["need"], stat["synced"], stat["rows"],
        stat["failed"], time.monotonic() - t0,
    )
    return stat
