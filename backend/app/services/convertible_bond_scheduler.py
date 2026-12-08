"""可转债打新生命周期的日更调度。

工作日 18:40（盘后日线入库之后）跑一次：抓待发数据 → 写生命周期表 →
补采样开盘价 → 算收益 → 冻结到期评分。用户明确「日更这个频率够了」，
不做盘中实时。

独立于盘后管道：避免把打新助手的失败牵连到行情管道，反之亦然。
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


def run_once() -> dict:
    from app.services import convertible_bond as cb
    from app.services import convertible_bond_lifecycle as lifecycle

    payload = cb.get_ipo_payload(force=True)
    cb._apply_lifecycle(payload, force=True)
    summary = payload.get("summary") or {}
    # 已离开待发列表的券不会再被 observe 遍历到，单独补采上市开盘价
    retry = lifecycle.retry_listing_samples()
    # 日更收尾备份一次生命周期库（保留 7 份）；失败只告警，不影响当日采样
    backup = lifecycle.backup_db()
    result = {
        "total": summary.get("total"),
        "scored": summary.get("scored"),
        "source": payload.get("source"),
        "stale": payload.get("stale"),
        "retry": retry,
        "backup": backup,
    }
    logger.info("cb lifecycle daily: %s", result)
    return result


def start() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    sched = AsyncIOScheduler(timezone="Asia/Shanghai")
    sched.add_job(
        run_once,
        trigger=CronTrigger(day_of_week="mon-fri", hour=18, minute=40, timezone="Asia/Shanghai"),
        id="cb_lifecycle_daily",
        misfire_grace_time=3600,
        replace_existing=True,
    )
    sched.start()
    _scheduler = sched
    logger.info("cb lifecycle scheduler started (mon-fri 18:40)")
    return sched


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            pass
        _scheduler = None
