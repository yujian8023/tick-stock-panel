"""数据质量台账单元测试 — 状态判定 / 失败不覆盖 ok / 缺口重试。

用临时 Parquet 分区构造最小场景，不依赖真实行情。
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from app.services import data_quality as dq

DAY = date(2026, 12, 2)


def _write(root: Path, table: str, day: date, symbols: list[str], *, valid: bool = True) -> None:
    part = root / table / f"date={day.isoformat()}"
    part.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({
        "symbol": symbols,
        "date": [day] * len(symbols),
        "open": [10.0 if valid else None] * len(symbols),
        "high": [10.1 if valid else None] * len(symbols),
        "close": [10.0] * len(symbols),
    }).write_parquet(part / "part.parquet")


def _seed(root: Path, *, daily_symbols: list[str], enriched_symbols: list[str],
          index_symbols: list[str], index_actual: list[str],
          etf_symbols: list[str], etf_actual: list[str],
          daily_actual: list[str] | None = None) -> None:
    # 前 20 个分区组成活跃股票池
    for i in range(20):
        d = DAY - timedelta(days=20 - i)
        _write(root, "kline_daily", d, daily_symbols)
    _write(root, "kline_daily", DAY, daily_actual if daily_actual is not None else daily_symbols)
    _write(root, "kline_daily_enriched", DAY, enriched_symbols)
    _write(root, "kline_index_daily", DAY, index_actual)
    _write(root, "kline_index_enriched", DAY, index_actual)
    _write(root, "kline_etf_daily", DAY, etf_actual)
    _write(root, "kline_etf_enriched", DAY, etf_actual)

    inst = root / "instruments_index"
    inst.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({"symbol": index_symbols}).write_parquet(inst / "instruments_index.parquet")


@pytest.fixture
def etf_universe(monkeypatch):
    monkeypatch.setattr(dq, "_etf_core_universe", lambda _root: {"510300.SH", "510500.SH"})


def test_capture_day_marks_partial_and_missing(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ", "000002.SZ"],
        daily_actual=["000001.SZ"],
        enriched_symbols=["000001.SZ"],
        index_symbols=["000300.SH", "000905.SH"],
        index_actual=["000300.SH"],
        etf_symbols=["510300.SH", "510500.SH"],
        etf_actual=["510300.SH"],
    )
    manifest = dq.capture_day(tmp_path, DAY)

    assert manifest["date"] == DAY.isoformat()
    stock = manifest["datasets"]["stock_daily"]
    assert stock["status"] == "partial"
    assert stock["missing_count"] == 1
    assert stock["updated_at"]  # 实际分区落盘时间，供管理员判断各数据集更新差异
    assert stock["missing_symbols"] == ["000002.SZ"]

    enriched = manifest["datasets"]["stock_enriched"]
    assert enriched["status"] == "ok"
    assert enriched["missing_count"] == 0

    index = manifest["datasets"]["index_daily"]
    assert index["status"] == "partial"
    assert index["missing_symbols"] == ["000905.SH"]

    etf = manifest["datasets"]["etf_daily"]
    assert etf["status"] == "partial"
    assert etf["missing_symbols"] == ["510500.SH"]

    # 指标集合与日K一致 -> ok
    assert manifest["datasets"]["index_enriched"]["status"] == "ok"
    assert manifest["datasets"]["etf_enriched"]["status"] == "ok"


def test_enriched_partial_when_daily_has_more(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ", "000002.SZ"],
        enriched_symbols=["000001.SZ"],
        index_symbols=["000300.SH"],
        index_actual=["000300.SH"],
        etf_symbols=["510300.SH"],
        etf_actual=["510300.SH"],
    )
    manifest = dq.capture_day(tmp_path, DAY)
    stock = manifest["datasets"]["stock_daily"]
    assert stock["status"] == "ok"
    assert stock["missing_count"] == 0
    enriched = manifest["datasets"]["stock_enriched"]
    assert enriched["status"] == "partial"
    assert enriched["expected_count"] == 2
    assert enriched["missing_symbols"] == ["000002.SZ"]


def test_stock_gap_within_threshold_is_ok(tmp_path, etf_universe):
    symbols = [f"{i:06d}.SZ" for i in range(1, 101)]
    _seed(
        tmp_path,
        daily_symbols=symbols,
        daily_actual=symbols[:99],  # 1 只停牌，缺口 1%
        enriched_symbols=symbols[:99],
        index_symbols=["000300.SH"],
        index_actual=["000300.SH"],
        etf_symbols=["510300.SH"],
        etf_actual=["510300.SH"],
    )
    manifest = dq.capture_day(tmp_path, DAY)
    stock = manifest["datasets"]["stock_daily"]
    assert stock["status"] == "ok"  # 1% < 3% 阈值，不误判为数据故障
    assert stock["missing_count"] == 1
    assert stock["missing_symbols"] == ["000100.SZ"]
    enriched = manifest["datasets"]["stock_enriched"]
    assert enriched["status"] == "ok"
    assert enriched["missing_count"] == 0


def test_failed_does_not_overwrite_confirmed_ok(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ", "000002.SZ"],
        enriched_symbols=["000001.SZ", "000002.SZ"],
        index_symbols=["000300.SH", "000905.SH"],
        index_actual=["000300.SH", "000905.SH"],
        etf_symbols=["510300.SH"],
        etf_actual=["510300.SH"],
    )
    first = dq.capture_day(tmp_path, DAY)
    assert first["datasets"]["index_daily"]["status"] == "ok"
    raw_path = first["datasets"]["index_daily"]["raw_path"]

    # 模拟抓取失败：分区被删 + 阶段错误；已确认的 ok 数据不能被 failed 覆盖
    for p in (tmp_path / "kline_index_daily" / f"date={DAY.isoformat()}").glob("*.parquet"):
        p.unlink()
    second = dq.capture_day(
        tmp_path, DAY,
        stage_errors=["index/etf sync: quota exceeded"],
    )
    index = second["datasets"]["index_daily"]
    assert index["status"] == "ok"
    assert index["stale"] is True
    assert index["actual_count"] == 2
    assert index["raw_path"] == raw_path
    assert index["last_attempt"]["status"] == "failed"
    assert index["retry"]["status"] == "pending"
    assert "保留上次确认数据" in index["note"]


def test_status_ok_overwrites_failed(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ"],
        enriched_symbols=[],
        index_symbols=["000300.SH"],
        index_actual=[],
        etf_symbols=["510300.SH"],
        etf_actual=[],
    )
    first = dq.capture_day(tmp_path, DAY)
    assert first["datasets"]["index_daily"]["status"] == "failed"
    assert first["datasets"]["stock_enriched"]["status"] == "failed"

    _write(tmp_path, "kline_index_daily", DAY, ["000300.SH"])
    _write(tmp_path, "kline_index_enriched", DAY, ["000300.SH"])
    _write(tmp_path, "kline_daily_enriched", DAY, ["000001.SZ"])
    _write(tmp_path, "kline_etf_daily", DAY, ["510300.SH"])
    _write(tmp_path, "kline_etf_enriched", DAY, ["510300.SH"])
    second = dq.capture_day(tmp_path, DAY)
    assert second["datasets"]["index_daily"]["status"] == "ok"
    assert second["datasets"]["index_daily"]["retry"]["status"] == "not_needed"
    assert second["datasets"]["stock_enriched"]["status"] == "ok"


def test_overview_summary_and_pending_retry(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ"],
        enriched_symbols=["000001.SZ"],
        index_symbols=["000300.SH", "000905.SH"],
        index_actual=["000300.SH"],
        etf_symbols=["510300.SH"],
        etf_actual=["510300.SH"],
    )
    dq.capture_day(tmp_path, DAY)
    # 旧 manifest 没有 updated_at 时，overview 应按分区 mtime 回填
    path = dq.manifest_path(tmp_path, DAY)
    manifest = json.loads(path.read_text("utf-8"))
    manifest["datasets"]["stock_daily"].pop("updated_at", None)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    overview = dq.overview(tmp_path, days=1)
    assert overview["days"][0]["date"] == DAY.isoformat()
    assert overview["summary"]["partial"] >= 1
    assert overview["summary"]["pending_retry"] >= 1
    assert any(x["dataset"] == "index_daily" for x in overview["pending_retries"])
    assert overview["dataset_order"][0]["key"] == "stock_daily"
    assert overview["days"][0]["datasets"]["stock_daily"]["updated_at"]


def test_consume_retry_days_only_recent_pending(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ"],
        enriched_symbols=["000001.SZ"],
        index_symbols=["000300.SH", "000905.SH"],
        index_actual=["000300.SH"],
        etf_symbols=["510300.SH"],
        etf_actual=["510300.SH"],
    )
    dq.capture_day(tmp_path, DAY)
    path = dq.manifest_path(tmp_path, DAY)
    manifest = json.loads(path.read_text("utf-8"))
    manifest["datasets"]["index_daily"]["retry"]["next_retry_at"] = "2000-01-01T00:00:00+08:00"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    due = dq.consume_retry_days(tmp_path, DAY + timedelta(days=1))
    assert due["index_daily"] == DAY
    # 超过 5 天窗口的旧缺口不自动消费
    assert dq.consume_retry_days(tmp_path, DAY + timedelta(days=10)) == {}


def test_day_public_hides_symbols(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ"],
        enriched_symbols=["000001.SZ"],
        index_symbols=["000300.SH", "000905.SH"],
        index_actual=["000300.SH"],
        etf_symbols=["510300.SH"],
        etf_actual=["510300.SH"],
    )
    dq.capture_day(tmp_path, DAY)
    public = dq.day_public(tmp_path, DAY)
    assert public["overall"] == "partial"
    assert public["datasets"][0]["key"] == "index_daily"
    assert "missing_symbols" not in public["datasets"][0]
    assert "raw_path" not in public["datasets"][0]


def test_sync_index_market_error_only_marks_index(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ"],
        enriched_symbols=["000001.SZ"],
        index_symbols=["000300.SH"],
        index_actual=["000300.SH"],
        etf_symbols=["510300.SH", "510500.SH"],
        etf_actual=["510300.SH", "510500.SH"],
    )
    manifest = dq.capture_day(
        tmp_path, DAY,
        stage_errors=["sync_index_market: 5 个指数仍缺失"],
    )
    assert manifest["datasets"]["index_daily"]["status"] == "partial"
    assert manifest["datasets"]["etf_daily"]["status"] == "ok"


def test_skip_preserves_ok_and_marks_attempt(tmp_path, etf_universe):
    _seed(
        tmp_path,
        daily_symbols=["000001.SZ"],
        enriched_symbols=["000001.SZ"],
        index_symbols=["000300.SH"],
        index_actual=["000300.SH"],
        etf_symbols=["510300.SH"],
        etf_actual=["510300.SH"],
    )
    dq.capture_day(tmp_path, DAY)
    second = dq.capture_day(
        tmp_path, DAY,
        enabled={"stock_daily": False, "stock_enriched": False, "index_daily": False,
                 "index_enriched": False, "etf_daily": False, "etf_enriched": False},
    )
    assert second["datasets"]["stock_daily"]["status"] == "ok"
    assert second["datasets"]["stock_daily"]["last_attempt"]["status"] == "skipped"
