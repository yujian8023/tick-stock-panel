"""P4-1a 可转债条款事件提醒（后端最小闭环）。

职责：
  - 管理每用户 ``cb_alert_enabled`` 开关；
  - 在公告增量后，把“窗口内新出现的风险事件”写入 ``alert_store``；
  - 通过 ``QuoteService.push_alerts`` 按 uid 推给在线用户；
  - 用独立状态文件记录已推事件键，避免 18:40/23:10 重复推送。

边界：
  - 只推强赎、下修实施；下修提议、回售只进事件中心；
  - 首次开启只建基线，不补推历史；
  - 断跑超过 3 天重置基线，避免一次补推一周；
  - 不接飞书/企微/邮件/系统通知。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import settings
from app.services import alert_store, preferences, tenant
from app.services.convertible_bond_events import list_events
from app.services.fs_utils import atomic_write_text

logger = logging.getLogger(__name__)

_TZ = timezone(timedelta(hours=8))
_STATE_NAME = "cb_alert_state.json"
_STATE_VERSION = 1
_WINDOW_DAYS = 7
_MAX_PER_RUN = 5
_GAP_RESET_SECONDS = 3 * 86400
_SEEN_LIMIT = 500
_RISK_TYPES = ("redeem", "downward_actual")

_lock = threading.Lock()


class CbAlertAuthError(RuntimeError):
    """未登录（面板密码会话/无租户）调用个人提醒设置。"""


class CbAlertDataError(RuntimeError):
    """事件库不可读，不能安全建立基线。"""


def _require_login() -> int:
    uid = tenant.current_user_id()
    if uid is None:
        raise CbAlertAuthError("需登录后使用转债条款提醒")
    return int(uid)


def _now_iso() -> str:
    return datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _state_path():
    return tenant.priv_path(_STATE_NAME)


def _load_state() -> dict[str, Any]:
    p = _state_path()
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("cb_alert_state malformed: %s", exc)
        return {}
    return raw if isinstance(raw, dict) else {}


def _save_state(state: dict[str, Any]) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(state, ensure_ascii=False, indent=2))


def _event_key(event: dict[str, Any]) -> str:
    """事件身份：类型 + 券代码 + 事件日。

    不用 notice_date：同一事件的多轮提示会不断刷新最新公告日，
    但不应重复推送。
    """
    return (
        f"{str(event.get('event_type') or '').strip()}:"
        f"{str(event.get('code') or '').strip()}:"
        f"{str(event.get('event_date') or '').strip()}"
    )


def _event_keys(events: list[dict[str, Any]]) -> list[str]:
    return [k for k in (_event_key(e) for e in events) if k.count(":") == 2 and k.split(":")[-1]]


def _merge_seen(old: list[str], current: list[str]) -> list[str]:
    """合并已推键，保留最近 500 个。"""
    seen: dict[str, None] = {}
    for key in old:
        if key:
            seen[key] = None
    for key in current:
        if key:
            seen[key] = None
    return list(seen.keys())[-_SEEN_LIMIT:]


def _baseline(events: list[dict[str, Any]], now_ts: int) -> dict[str, Any]:
    return {
        "version": _STATE_VERSION,
        "seen": _event_keys(events)[-_SEEN_LIMIT:],
        "last_run_ts": int(now_ts),
        "updated_at": _now_iso(),
    }


def _load_events() -> list[dict[str, Any]]:
    try:
        payload = list_events(days=_WINDOW_DAYS)
    except Exception as exc:  # noqa: BLE001
        raise CbAlertDataError(f"条款事件库不可读: {exc}") from exc
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise CbAlertDataError("条款事件库返回结构异常")
    return items


def settings_payload() -> dict[str, Any]:
    """当前用户的提醒设置与状态摘要（不返回完整 seen 列表）。"""
    _require_login()
    prefs = preferences.load()
    state = _load_state()
    return {
        "enabled": bool(prefs.get("cb_alert_enabled", False)),
        "types": list(_RISK_TYPES),
        "max_per_run": _MAX_PER_RUN,
        "window_days": _WINDOW_DAYS,
        "seen_count": len(state.get("seen") or []),
        "enabled_at": state.get("enabled_at"),
        "last_run_at": (
            datetime.fromtimestamp(int(state["last_run_ts"]), _TZ)
            .strftime("%Y-%m-%dT%H:%M:%S+08:00")
            if state.get("last_run_ts") else None
        ),
    }


def enable_for_current_user() -> dict[str, Any]:
    """开启提醒：以当前窗口事件为基线，首次不补推历史。"""
    _require_login()
    events = _load_events()
    now_ts = int(time.time())
    with _lock:
        state = _baseline(events, now_ts)
        state["enabled_at"] = _now_iso()
        _save_state(state)
        preferences.save({"cb_alert_enabled": True})
    logger.info("cb alert enabled: baseline %d events", len(state["seen"]))
    return settings_payload()


def disable_for_current_user() -> dict[str, Any]:
    """关闭提醒：只关开关，保留状态，便于观测和再次开启。"""
    _require_login()
    preferences.save({"cb_alert_enabled": False})
    return settings_payload()


def _build_alert(event: dict[str, Any], ts: int) -> dict[str, Any]:
    event_type = str(event.get("event_type") or "")
    label = str(event.get("event_label") or event_type)
    name = str(event.get("name") or event.get("code") or "")
    code = str(event.get("code") or "")
    status = str(event.get("status") or "")
    summary = str(event.get("summary") or "")
    message = f"{label}｜{name}（{code}）{status}；{summary}"
    severity = "critical" if event_type == "redeem" else "warn"
    return {
        "ts": int(ts),
        "rule_id": "cb_terms",
        "rule_name": "转债条款风险提醒",
        "source": "cb_event",
        "type": event_type,
        "symbol": code,
        "name": name,
        "message": message,
        "price": None,
        "change_pct": None,
        "signals": [],
        "severity": severity,
        "event_key": _event_key(event),
        "event_date": event.get("event_date"),
        "notice_date": event.get("notice_date"),
        "announcement_id": event.get("announcement_id"),
        "source_url": event.get("source_url"),
    }


def _build_digest(count: int, ts: int) -> dict[str, Any]:
    return {
        "ts": int(ts),
        "rule_id": "cb_terms",
        "rule_name": "转债条款风险提醒",
        "source": "cb_event",
        "type": "digest",
        "symbol": "",
        "name": None,
        "message": f"新增 {count} 条转债条款风险，请到事件中心查看",
        "price": None,
        "change_pct": None,
        "signals": [],
        "severity": "warn",
        "event_key": "",
        "event_date": None,
        "notice_date": None,
        "announcement_id": None,
        "source_url": "/convertible-bond/events",
    }


def _persist_and_push(alerts: list[dict[str, Any]], uid: int, quote_service: Any | None) -> None:
    if not alerts:
        return
    # alert_store 按当前租户落盘；调用前已由 dispatch_all 设置 tenant。
    alert_store.append_many(settings.data_dir, alerts)
    if quote_service is not None:
        try:
            quote_service.push_alerts([{**a, "uid": uid} for a in alerts])
        except Exception:  # noqa: BLE001
            logger.warning("cb alert SSE push failed", exc_info=True)


def dispatch_current_user(quote_service: Any | None = None) -> dict[str, Any]:
    """对当前租户执行一次事件分发。

    调用方负责设置 ``tenant``；API 请求内可直接调用，调度任务由
    ``dispatch_all`` 逐用户设置。
    """
    uid = _require_login()
    if not bool(preferences.load().get("cb_alert_enabled", False)):
        return {"status": "disabled", "pushed": 0}

    events = _load_events()
    now_ts = int(time.time())
    with _lock:
        state = _load_state()
        last_run = int(state.get("last_run_ts") or 0)
        if not state or last_run <= 0:
            _save_state(_baseline(events, now_ts))
            return {"status": "baseline", "pushed": 0}
        if now_ts - last_run > _GAP_RESET_SECONDS:
            _save_state(_baseline(events, now_ts))
            return {"status": "gap_reset", "pushed": 0}

        old_seen = list(state.get("seen") or [])
        current_keys = _event_keys(events)
        new_keys = set(current_keys) - set(old_seen)
        risk_events = [
            e for e in events
            if e.get("tier") == "risk"
            and e.get("event_type") in _RISK_TYPES
            and _event_key(e) in new_keys
        ]

        next_state = {
            "version": _STATE_VERSION,
            "seen": _merge_seen(old_seen, current_keys),
            "last_run_ts": now_ts,
            "updated_at": _now_iso(),
        }
        if state.get("enabled_at"):
            next_state["enabled_at"] = state["enabled_at"]

        # 先落盘/推送，再标记已见；中途异常时宁可在下一轮重试，也不静默丢告警。
        if risk_events:
            base_ts = int(time.time() * 1000)
            if len(risk_events) > _MAX_PER_RUN:
                alerts = [_build_digest(len(risk_events), base_ts)]
            else:
                alerts = [_build_alert(e, base_ts + i) for i, e in enumerate(risk_events)]
            _persist_and_push(alerts, uid, quote_service)
            _save_state(next_state)
            logger.info("cb alert pushed: uid=%s events=%d", uid, len(risk_events))
            return {
                "status": "pushed",
                "pushed": len(risk_events),
                "digest": len(risk_events) > _MAX_PER_RUN,
                "events": [_event_key(e) for e in risk_events],
            }

        _save_state(next_state)
        return {"status": "noop", "pushed": 0, "new_keys": len(new_keys)}


def dispatch_all(quote_service: Any | None = None) -> dict[str, Any]:
    """遍历所有账号，逐用户执行一次分发；单用户失败不影响其余用户。"""
    from app.services import user_store

    prev_uid = tenant.current_user_id()
    users = user_store.list_users()
    enabled = 0
    pushed = 0
    errors = 0
    results = 0
    try:
        for user in users:
            uid = int(user.get("id") or 0)
            if uid <= 0:
                continue
            tenant.set_current_user(uid)
            try:
                result = dispatch_current_user(quote_service)
                results += 1
                if result.get("status") == "pushed":
                    enabled += 1
                    pushed += int(result.get("pushed") or 0)
            except Exception:  # noqa: BLE001
                errors += 1
                logger.warning("cb alert dispatch failed: uid=%s", uid, exc_info=True)
    finally:
        tenant.set_current_user(prev_uid)
    summary = {
        "users": len(users),
        "checked": results,
        "pushed_users": enabled,
        "pushed_events": pushed,
        "errors": errors,
    }
    logger.info("cb alert dispatch all: %s", summary)
    return summary
