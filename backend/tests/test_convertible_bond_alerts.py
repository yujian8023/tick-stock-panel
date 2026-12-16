"""P4-1a 可转债条款风险提醒：基线、去重、上限、断跑重置与用户隔离。"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.config import settings
from app.market_time import cn_today
from app.services import alert_store
from app.services import convertible_bond_alerts as cb_alerts
from app.services import convertible_bond_announcements as ann
from app.services import preferences, tenant


class FakeQuoteService:
    def __init__(self) -> None:
        self.alerts: list[dict] = []

    def push_alerts(self, alerts: list[dict]) -> None:
        self.alerts.extend(alerts)


@contextmanager
def as_user(uid: int):
    prev = tenant.current_user_id()
    tenant.set_current_user(uid)
    preferences._invalidate_cache()
    try:
        yield
    finally:
        tenant.set_current_user(prev)
        preferences._invalidate_cache()


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    tenant.set_current_user(None)
    preferences._invalidate_cache()
    conn = ann._conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cb_instruments (
          code TEXT PRIMARY KEY,
          name TEXT,
          stock_code TEXT,
          stock_name TEXT,
          list_date TEXT,
          delist_date TEXT,
          convert_price REAL,
          redeem_dt TEXT,
          maturity_dt TEXT
        );
        """
    )
    conn.close()
    yield tmp_path
    tenant.set_current_user(None)
    preferences._invalidate_cache()


def _instrument(conn, code: str, name: str, stock: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO cb_instruments (code,name,stock_code,stock_name) VALUES (?,?,?,?)",
        (code, name, stock, f"{name}正股"),
    )


def _announcement(conn, aid: str, stock: str, title: str, day: str) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO cb_announcement_raw
          (announcement_id,bond_code,stock_code,stock_name,title,publish_time,pdf_url)
        VALUES (?,?,?,?,?,?,?)
        """,
        (aid, None, stock, f"{title}正股", title, f"{day} 00:00:00", f"https://example.com/{aid}.pdf"),
    )


def _seed_actual(conn, code: str, name: str, stock: str, aid: str, day: str) -> None:
    _instrument(conn, code, name, stock)
    _announcement(conn, aid, stock, f"关于向下修正“{name}”转股价格的公告", day)
    conn.execute(
        """
        INSERT OR REPLACE INTO cb_conv_price_history
          (bond_code,effective_date,price_before,price_after,event_type,source_announcement_id,source_url)
        VALUES (?,?,?,?,?,?,?)
        """,
        (code, day, 10.0, 9.5, "downward_revision", aid, f"https://example.com/{aid}.pdf"),
    )


def _seed_redeem(conn, code: str, name: str, stock: str, aid: str, day: str) -> None:
    _instrument(conn, code, name, stock)
    _announcement(conn, aid, stock, f"关于提前赎回“{name}”的首次提示性公告", day)


def test_first_enable_baselines_without_backfill(env: Path) -> None:
    today = str(cn_today())
    conn = ann._conn()
    _seed_actual(conn, "113649", "丰山转债", "603810", "a1", today)
    conn.commit()
    conn.close()

    qs = FakeQuoteService()
    with as_user(101):
        payload = cb_alerts.enable_for_current_user()
        assert payload["enabled"] is True
        assert payload["seen_count"] >= 1
        result = cb_alerts.dispatch_current_user(qs)
        assert result["status"] == "noop"
        assert qs.alerts == []


def test_new_event_pushes_once_and_dedupes(env: Path) -> None:
    today = str(cn_today())
    conn = ann._conn()
    _seed_actual(conn, "113649", "丰山转债", "603810", "a1", today)
    conn.commit()
    conn.close()

    qs = FakeQuoteService()
    with as_user(101):
        cb_alerts.enable_for_current_user()
        # 新增一只强赎，事件键与基线不同
        conn = ann._conn()
        _seed_redeem(conn, "127110", "广核转债", "003816", "a2", today)
        conn.commit()
        conn.close()

        first = cb_alerts.dispatch_current_user(qs)
        assert first["status"] == "pushed"
        assert first["pushed"] == 1
        assert len(qs.alerts) == 1
        assert qs.alerts[0]["uid"] == 101
        assert qs.alerts[0]["source"] == "cb_event"
        assert qs.alerts[0]["symbol"] == "127110"

        second = cb_alerts.dispatch_current_user(qs)
        assert second["status"] == "noop"
        assert len(qs.alerts) == 1

        events = alert_store.list_recent(settings.data_dir, source="cb_event")
        assert len(events) == 1
        assert events[0]["symbol"] == "127110"


def test_over_limit_merges_to_digest(env: Path) -> None:
    today = str(cn_today())
    with as_user(101):
        cb_alerts.enable_for_current_user()  # 空库基线

    conn = ann._conn()
    for i in range(6):
        _seed_redeem(
            conn,
            f"12701{i}",
            f"测试转债{i}",
            f"00381{i}",
            f"a{i}",
            today,
        )
    conn.commit()
    conn.close()

    qs = FakeQuoteService()
    with as_user(101):
        result = cb_alerts.dispatch_current_user(qs)
        assert result["status"] == "pushed"
        assert result["pushed"] == 6
        assert result["digest"] is True
        assert len(qs.alerts) == 1
        assert qs.alerts[0]["type"] == "digest"
        assert "6 条" in qs.alerts[0]["message"]


def test_gap_over_three_days_resets_baseline(env: Path) -> None:
    today = str(cn_today())
    conn = ann._conn()
    _seed_actual(conn, "113649", "丰山转债", "603810", "a1", today)
    conn.commit()
    conn.close()

    qs = FakeQuoteService()
    with as_user(101):
        cb_alerts.enable_for_current_user()
        state_path = tenant.priv_path(cb_alerts._STATE_NAME)
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["last_run_ts"] = int(time.time()) - 5 * 86400
        state_path.write_text(json.dumps(state), encoding="utf-8")

        conn = ann._conn()
        _seed_redeem(conn, "127110", "广核转债", "003816", "a2", today)
        conn.commit()
        conn.close()

        result = cb_alerts.dispatch_current_user(qs)
        assert result["status"] == "gap_reset"
        assert result["pushed"] == 0
        assert qs.alerts == []

        # 重置后新事件已进基线，同轮不会补推
        again = cb_alerts.dispatch_current_user(qs)
        assert again["status"] == "noop"


def test_dispatch_all_isolates_users(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    today = str(cn_today())
    conn = ann._conn()
    _seed_actual(conn, "113649", "丰山转债", "603810", "a1", today)
    conn.commit()
    conn.close()

    with as_user(101):
        cb_alerts.enable_for_current_user()
    with as_user(102):
        cb_alerts.disable_for_current_user()

    conn = ann._conn()
    _seed_redeem(conn, "127110", "广核转债", "003816", "a2", today)
    conn.commit()
    conn.close()

    from app.services import user_store
    monkeypatch.setattr(user_store, "list_users", lambda: [{"id": 101}, {"id": 102}])

    qs = FakeQuoteService()
    summary = cb_alerts.dispatch_all(qs)
    assert summary["pushed_events"] == 1
    assert summary["errors"] == 0
    assert [a["uid"] for a in qs.alerts] == [101]

    with as_user(101):
        assert len(alert_store.list_recent(settings.data_dir, source="cb_event")) == 1
    with as_user(102):
        assert alert_store.list_recent(settings.data_dir, source="cb_event") == []


def test_event_key_ignores_notice_date(env: Path) -> None:
    base = {
        "event_type": "redeem",
        "code": "127110",
        "event_date": str(cn_today() - timedelta(days=1)),
        "notice_date": str(cn_today() - timedelta(days=1)),
    }
    changed = {**base, "notice_date": str(cn_today())}
    assert cb_alerts._event_key(base) == cb_alerts._event_key(changed)


def test_run_announcements_calls_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import convertible_bond_scheduler as sched

    monkeypatch.setattr(ann, "sync_recent", lambda days: {"ok": True})
    monkeypatch.setattr(cb_alerts, "dispatch_all", lambda quote_service: {"pushed_events": 1})
    result = sched.run_announcements()
    assert result["alerts"]["pushed_events"] == 1
