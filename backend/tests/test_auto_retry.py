"""盘后自动补抓：只在当日台账不完整时触发一次管道重跑。"""

from __future__ import annotations

from app.jobs import daily_pipeline as dp
from app.services import data_quality
from app.tickflow.capabilities import Cap, CapabilityLimits, CapabilitySet


def _capset() -> CapabilitySet:
    return CapabilitySet({Cap.KLINE_DAILY_BATCH: CapabilityLimits(batch=50, rpm=30)})


class _Repo:
    class store:
        data_dir = "/tmp/does-not-matter"


def _patch_day(monkeypatch, payload):
    monkeypatch.setattr(data_quality, "day_public", lambda *a, **k: payload)


def _patch_runner(monkeypatch):
    calls = []
    monkeypatch.setattr(dp, "_run_tracked", lambda fn, label: calls.append(label) or True)
    return calls


def test_retry_runs_when_day_is_partial(monkeypatch):
    _patch_day(monkeypatch, {
        "exists": True,
        "overall": "partial",
        "datasets": [{"key": "etf_daily", "status": "partial"}],
    })
    calls = _patch_runner(monkeypatch)
    dp._auto_retry_after_pipeline(_Repo(), _capset())
    assert calls == [dp.AUTO_RETRY_JOB_ID]


def test_retry_skips_when_day_is_ok(monkeypatch):
    _patch_day(monkeypatch, {"exists": True, "overall": "ok", "datasets": []})
    calls = _patch_runner(monkeypatch)
    dp._auto_retry_after_pipeline(_Repo(), _capset())
    assert calls == []


def test_retry_skips_without_manifest(monkeypatch):
    _patch_day(monkeypatch, {"exists": False, "overall": "unknown", "datasets": []})
    calls = _patch_runner(monkeypatch)
    dp._auto_retry_after_pipeline(_Repo(), _capset())
    assert calls == []


def test_retry_skips_without_batch_capability(monkeypatch):
    _patch_day(monkeypatch, {
        "exists": True, "overall": "failed",
        "datasets": [{"key": "stock_daily", "status": "failed"}],
    })
    calls = _patch_runner(monkeypatch)
    dp._auto_retry_after_pipeline(_Repo(), CapabilitySet({}))
    assert calls == []
