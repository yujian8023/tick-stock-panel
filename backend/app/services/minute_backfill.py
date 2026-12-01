"""个股分钟K 按需补齐（做T画像预热）。

背景：分钟数据默认走内置免费源（stock-sdk，近 5 交易日），但只在被显式请求时落盘。
于是做T画像的覆盖率 = "用户手动点过获取分钟K的票"，首次打开任何没落过盘的票都是空画像。

本模块提供两处入口，共用同一套节流：

- `kick()`：画像请求发现该票无分钟数据时，异步补一次近 5 日，对应"打开即补齐"。
- `services/minute_preheat.py`：盘后对每个用户的自选股批量补齐（限量）。

约束（外部免费源不能被打爆）：
- 单进程单线程池（max_workers=1），同时只有一只票在拉；
- 同一 symbol 冷却 10 分钟，重复请求返回 cooldown 而不是排队；
- 在途任务数上限 8，满了直接返回 busy。

全部软失败：补齐失败只记日志，不抛给调用方，画像继续按"样本不足"降级。
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

_BACKFILL_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="minute-backfill")
_BACKFILL_DAYS = 5
_COOLDOWN_S = 600
_MAX_INFLIGHT = 8

_lock = threading.Lock()
_last_kick: dict[str, float] = {}
_inflight: set[str] = set()


def minute_source_available(capset) -> bool:
    """分钟数据是否可拉：有批量能力，或配置了可用的自定义分钟源（默认 stocksdk）。

    与 api.kline._minute_allowed 同口径；单列一份是为了让服务层不依赖 API 模块。
    """
    from app.services import kline_sync, preferences

    try:
        from app.tickflow.capabilities import Cap

        if capset is not None and capset.has(Cap.KLINE_MINUTE_BATCH):
            return True
    except Exception as e:  # noqa: BLE001
        logger.debug("minute capability probe failed: %s", e)

    provider = preferences.get_minute_data_provider()
    _provider, fallback, err = kline_sync._resolve_minute_provider(provider)
    if err is not None:
        logger.warning("分钟源解析失败(按不可用处理): %s", err)
        return False
    return not fallback


def kick(
    symbol: str,
    repo,
    capset,
    *,
    days: int = _BACKFILL_DAYS,
    reason: str = "t_fit",
) -> dict:
    """异步补齐该票近 N 日分钟K。永不阻塞、永不抛异常。

    返回 {"status": queued|cooldown|busy|unsupported, "message": str}，
    供接口回给前端展示"正在补齐/已排队"。
    """
    sym = (symbol or "").strip().upper()
    if not sym or repo is None:
        return {"status": "unsupported", "message": "缺少标的或数据仓库"}

    if not minute_source_available(capset):
        return {"status": "unsupported", "message": "当前数据源不支持分钟K补齐"}

    now = time.monotonic()
    with _lock:
        if sym in _inflight:
            return {"status": "cooldown", "message": "该票分钟K正在补齐"}
        last = _last_kick.get(sym)
        if last is not None and now - last < _COOLDOWN_S:
            return {"status": "cooldown", "message": "刚补齐过，稍候即可生成画像"}
        if len(_inflight) >= _MAX_INFLIGHT:
            return {"status": "busy", "message": "补齐队列已满，稍后自动重试"}
        _last_kick[sym] = now
        _inflight.add(sym)
        # 冷却表只保留最近 1 小时，避免长期运行时无限增长
        if len(_last_kick) > 2000:
            for key, ts in list(_last_kick.items()):
                if now - ts > 3600:
                    _last_kick.pop(key, None)

    try:
        _BACKFILL_POOL.submit(_run, sym, repo, capset, days, reason)
    except Exception as e:  # noqa: BLE001
        with _lock:
            _inflight.discard(sym)
        logger.warning("分钟补齐提交失败 %s: %s", sym, e)
        return {"status": "unsupported", "message": "补齐任务提交失败"}

    logger.info("分钟补齐已排队 %s (days=%d, reason=%s)", sym, days, reason)
    return {"status": "queued", "message": "正在补齐近 5 日分钟K"}


def _run(symbol: str, repo, capset, days: int, reason: str) -> None:
    from app.services import kline_sync

    t0 = time.monotonic()
    try:
        rows = kline_sync.sync_and_persist_minute(
            [symbol], repo, capset, days=days, force_full_days=True,
        )
        if rows:
            # 清画像缓存: 否则 "无分钟数据" 的结论会继续被缓存返回最多 60s
            try:
                from app.services import intraday_t_signal

                intraday_t_signal.invalidate_fit_cache(symbol)
            except Exception as e:  # noqa: BLE001
                logger.debug("画像缓存清理失败 %s: %s", symbol, e)
            try:
                from app.jobs.daily_pipeline import _refresh_single_view

                _refresh_single_view(repo, "kline_minute")
            except Exception as e:  # noqa: BLE001
                logger.warning("分钟补齐后刷新视图失败 %s: %s", symbol, e)
        logger.info(
            "分钟补齐完成 %s: %d 行, %.1fs (reason=%s)",
            symbol, rows, time.monotonic() - t0, reason,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("分钟补齐失败 %s (%.1fs): %s", symbol, time.monotonic() - t0, e)
    finally:
        with _lock:
            _inflight.discard(symbol)
