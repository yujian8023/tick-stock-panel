"""指数日K: 零成交日必须保留, 不能被个股停牌过滤误删。

背景(2026-12-03): 399289.SZ「碳中和债」12-02 的 bar 是合法数据, 但
volume=0 且 amount=0, 被 filter_halt_days 当成停牌丢弃 → 台账 598/599
判 partial, 重试永远补不回来(每次重拉都被同一过滤器删掉)。
"""
from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import polars as pl

from app.services import index_sync, kline_sync


def _zero_volume_bar() -> pl.DataFrame:
    return pl.DataFrame({
        "symbol": ["399289.SZ"],
        "date": [date(2026, 12, 2)],
        "open": [124.509],
        "high": [124.509],
        "low": [124.509],
        "close": [124.509],
        "volume": [0.0],
        "amount": [0.0],
    })


def test_normalize_daily_drops_zero_volume_by_default():
    """个股口径不变: 零成交行仍按停牌丢弃。"""
    out = kline_sync._normalize_daily(_zero_volume_bar())
    assert out.is_empty()


def test_normalize_daily_keeps_zero_volume_when_drop_halt_false():
    """指数/ETF 口径: drop_halt=False 时零成交 bar 原样保留。"""
    out = kline_sync._normalize_daily(_zero_volume_bar(), drop_halt=False)
    assert out.height == 1
    row = out.row(0, named=True)
    assert row["symbol"] == "399289.SZ"
    assert row["close"] == 124.509


def test_compute_enriched_keeps_zero_volume_when_drop_halt_false():
    """指标层同口径: 否则 enriched 会比日K少一只, index_enriched 永远 partial。"""
    from app.indicators.pipeline import compute_enriched

    assert compute_enriched(_zero_volume_bar()).is_empty()
    out = compute_enriched(_zero_volume_bar(), drop_halt=False)
    assert out.height == 1
    assert out.row(0, named=True)["symbol"] == "399289.SZ"


def test_index_daily_sync_disables_halt_filter(monkeypatch):
    """指数日K同步必须显式传 drop_halt=False, 否则债券指数又被删。"""
    captured: dict = {}

    def _fake_batch(symbols, **kwargs):
        captured.update(kwargs)
        return pl.DataFrame()

    capset = MagicMock()
    capset.has.return_value = True

    monkeypatch.setattr(index_sync.kline_sync, "sync_daily_batch", _fake_batch)
    monkeypatch.setattr(index_sync, "resolve_limit", lambda *a, **kw: MagicMock(batch=100, rpm=30))
    monkeypatch.setattr(index_sync, "min_batch", lambda *a, **kw: 100)
    monkeypatch.setattr(index_sync, "sleep_between_batches", lambda *a, **kw: None)

    repo = MagicMock()
    index_sync.sync_and_persist_index_daily(
        repo, capset, symbols_override=["399289.SZ"],
    )

    assert captured.get("drop_halt") is False


def test_etf_daily_sync_disables_halt_filter(monkeypatch):
    captured: dict = {}

    def _fake_batch(symbols, **kwargs):
        captured.update(kwargs)
        return pl.DataFrame()

    capset = MagicMock()
    capset.has.return_value = True

    monkeypatch.setattr(index_sync.kline_sync, "sync_daily_batch", _fake_batch)
    monkeypatch.setattr(index_sync, "resolve_limit", lambda *a, **kw: MagicMock(batch=100, rpm=30))
    monkeypatch.setattr(index_sync, "min_batch", lambda *a, **kw: 100)
    monkeypatch.setattr(index_sync, "sleep_between_batches", lambda *a, **kw: None)
    monkeypatch.setattr(index_sync, "_load_etf_factors", lambda repo: pl.DataFrame())

    repo = MagicMock()
    index_sync.sync_and_persist_etf_daily(
        repo, capset, symbols_override=["510300.SH"],
    )

    assert captured.get("drop_halt") is False


def test_new_index_symbols_trigger_backfill(monkeypatch):
    """新入维表的指数自动回补近 400 天, 只补新代码。"""
    calls: dict = {}

    def _fake_backfill(repo, symbols):
        calls["symbols"] = symbols
        return 1

    monkeypatch.setattr(index_sync, "_backfill_new_index_daily", _fake_backfill)
    # 能力探测在测试里不碰网络: 直接抛错走「无付费补充」分支
    from app.tickflow import policy
    monkeypatch.setattr(policy, "detect_capabilities", MagicMock(side_effect=RuntimeError("offline")))

    repo = MagicMock()
    repo.get_index_instruments.return_value = pl.DataFrame({
        "symbol": ["000001.SH"], "name": ["上证指数"], "code": ["000001"], "asset_type": ["index"],
    })

    new_inst = pl.DataFrame({
        "symbol": ["000001.SH", "932000.SH"],
        "name": ["上证指数", "中证2000"],
        "code": ["000001", "932000"],
        "asset_type": ["index", "index"],
    })
    monkeypatch.setattr(index_sync, "_fetch_instruments_by_type", lambda kind, label: new_inst)

    index_sync.sync_index_instruments(repo, pull_index=True, pull_etf=False)

    assert calls["symbols"] == ["932000.SH"]
