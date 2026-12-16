"""可转债打新生命周期的日更调度。

工作日跑两次（盘后日线入库之后）：

- 19:30 主跑：抓待发数据 → 写生命周期表 → 补采样开盘价 → 算收益 → 冻结到期评分
  → 补采离场券上市价 → 备份生命周期库；
- 23:00 兜底：同一套链路再跑一次，接住晚间才披露的公告（集思录未公布更新时间，
  实测次日凌晨前已入库，19:30 可能仍早于其盘后刷新）。

两趟都幂等：已冻结评分与已采价格不会被覆盖，事件表不重复写。用户明确
「日更这个频率够了」，不做盘中实时。

独立于盘后管道：避免把打新助手的失败牵连到行情管道，反之亦然。
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None
_quote_service: object | None = None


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


def run_announcements() -> dict:
    """巨潮可转债公告增量：只下载实际调整转股价的 PDF 并补历史价。

    公告常在晚间披露；18:40 先扫一遍，23:10 兜底重扫，按公告 ID 幂等。
    增量成功后按用户分发条款风险提醒；分发失败不影响公告入库。
    """
    from app.services import convertible_bond_alerts as cb_alerts
    from app.services import convertible_bond_announcements as ann

    try:
        result = ann.sync_recent(days=3)
    except Exception as exc:  # noqa: BLE001
        logger.warning("可转债公告增量失败: %s", exc)
        return {"error": str(exc)}
    if result.get("error"):
        return result
    try:
        result["alerts"] = cb_alerts.dispatch_all(_quote_service)
    except Exception as exc:  # noqa: BLE001
        logger.warning("可转债条款提醒分发失败: %s", exc)
        result["alerts"] = {"error": str(exc)}
    return result


def run_dual_low() -> dict:
    """双低策略日更：标的池 → 当日快照 → 补当日转债日线 → 成交额估算。

    幂等：快照与日线都按主键 upsert，重跑不产生重复行。
    """
    from app.services import convertible_bond_data as cb_data

    result = {"snapshot": None, "kline": None, "amount": None}
    try:
        result["snapshot"] = cb_data.sync_snapshot()
    except Exception as exc:  # noqa: BLE001
        logger.warning("双低快照同步失败: %s", exc)
        result["snapshot"] = {"error": str(exc)}
        return result
    # 日常增量只补最近 5 根，避免每日 311 只 × 800 根重复拉取
    try:
        result["kline"] = cb_data.sync_kline(datalen=5, sleep=0.15)
    except Exception as exc:  # noqa: BLE001
        logger.warning("双低日线增量失败: %s", exc)
        result["kline"] = {"error": str(exc)}
    try:
        result["amount"] = cb_data.fill_amount_est()
    except Exception as exc:  # noqa: BLE001
        logger.warning("成交额估算失败: %s", exc)
    logger.info("cb dual-low daily: %s", result)
    return result


def start(quote_service: object | None = None) -> AsyncIOScheduler:
    global _scheduler, _quote_service
    _quote_service = quote_service
    if _scheduler is not None:
        return _scheduler
    sched = AsyncIOScheduler(timezone="Asia/Shanghai")
    # 主跑：19:30，集思录盘后更新之后
    sched.add_job(
        run_once,
        trigger=CronTrigger(day_of_week="mon-fri", hour=19, minute=30, timezone="Asia/Shanghai"),
        id="cb_lifecycle_daily",
        misfire_grace_time=3600,
        replace_existing=True,
    )
    # 兜底：23:00 再跑一遍，接住晚间披露的公告；幂等，不会重复写事件或覆盖冻结分
    sched.add_job(
        run_once,
        trigger=CronTrigger(day_of_week="mon-fri", hour=23, minute=0, timezone="Asia/Shanghai"),
        id="cb_lifecycle_late",
        misfire_grace_time=3600,
        replace_existing=True,
    )
    # 双低日更：15:20 收盘后主跑（adjust 已落当日值），17:30 兜底重跑
    sched.add_job(
        run_dual_low,
        trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=20, timezone="Asia/Shanghai"),
        id="cb_dual_low_daily",
        misfire_grace_time=3600,
        replace_existing=True,
    )
    sched.add_job(
        run_dual_low,
        trigger=CronTrigger(day_of_week="mon-fri", hour=17, minute=30, timezone="Asia/Shanghai"),
        id="cb_dual_low_late",
        misfire_grace_time=3600,
        replace_existing=True,
    )
    # 公告增量：18:40 先扫，23:10 兜底接晚间披露；幂等，只解析实际调整公告
    for hour, minute, suffix in ((18, 40, "daily"), (23, 10, "late")):
        sched.add_job(
            run_announcements,
            trigger=CronTrigger(
                day_of_week="mon-fri", hour=hour, minute=minute, timezone="Asia/Shanghai"
            ),
            id=f"cb_announcements_{suffix}",
            misfire_grace_time=3600,
            replace_existing=True,
        )
    sched.start()
    _scheduler = sched
    logger.info(
        "cb lifecycle scheduler started (lifecycle 19:30/23:00; dual-low 15:20/17:30; "
        "announcements 18:40/23:10; alerts push=%s)",
        bool(quote_service),
    )
    return sched


def shutdown() -> None:
    global _scheduler, _quote_service
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            pass
        _scheduler = None
    _quote_service = None
