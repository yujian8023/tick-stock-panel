"""分钟缺口自动补缺: 选股、口径校验、落盘与幂等。"""
from __future__ import annotations

import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from app.market_time import CN_TZ
from app.services import minute_gap_fill

DAY2 = date(2026, 12, 2)
DAY1 = date(2026, 12, 1)
NOW = datetime(2026, 12, 2, 16, 0, tzinfo=CN_TZ)  # 已收盘, 12-02 预期 240 根
SYMS = ["000001.SZ", "000002.SZ", "600000.SH"]


class _Store:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir


class _Repo:
    """只需 store.data_dir 与 _write_lock; 视图刷新失败会被服务层吞掉。"""

    def __init__(self, data_dir: Path):
        self.store = _Store(data_dir)
        self._write_lock = threading.Lock()


def _frame(symbol: str, day: date, n: int = 241, close: float = 10.0) -> pl.DataFrame:
    start = datetime(day.year, day.month, day.day, 9, 30)
    stamps = [start + timedelta(minutes=i) for i in range(n)]
    return pl.DataFrame({
        "symbol": [symbol] * n,
        "datetime": stamps,
        "open": [close] * n,
        "high": [close] * n,
        "low": [close] * n,
        "close": [close] * n,
        "volume": [1000.0] * n,
        "amount": [close * 1000] * n,
    }).with_columns(pl.col("datetime").cast(pl.Datetime("us")))


def _write_minute(data_dir: Path, day: date, frames: list[pl.DataFrame]) -> None:
    out = data_dir / "kline_minute" / f"date={day}" / "part.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    pl.concat(frames).sort("symbol", "datetime").write_parquet(out)


def _write_daily(data_dir: Path, day: date, symbols: list[str]) -> None:
    out = data_dir / "kline_daily" / f"date={day}" / "part.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({
        "symbol": symbols,
        "close": [10.0] * len(symbols),
        "open": [10.0] * len(symbols),
        "high": [10.0] * len(symbols),
        "low": [10.0] * len(symbols),
        "volume": [100000.0] * len(symbols),
        "amount": [1e6] * len(symbols),
    }).write_parquet(out)


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    # 12-01 三只都完整 → 进入 covered
    _write_minute(tmp_path, DAY1, [_frame(s, DAY1) for s in SYMS])
    # 12-02: 000001 只有 50 根(残缺), 600000 完整, 000002 整日缺失
    _write_minute(tmp_path, DAY2, [_frame(SYMS[0], DAY2, n=50), _frame(SYMS[2], DAY2)])
    _write_daily(tmp_path, DAY2, SYMS)
    return tmp_path


def _free(symbol: str, day: date, n: int = 238, close: float = 10.0) -> pl.DataFrame:
    return _frame(symbol, day, n=n, close=close)


def _fetcher(close: float = 10.0, days=(DAY1, DAY2), empty: bool = False):
    def _f(symbol: str) -> pl.DataFrame:
        if empty:
            return pl.DataFrame()
        return pl.concat([_free(symbol, d, close=close) for d in days])
    return _f


def test_plan_orders_missing_first_and_caps(data_dir: Path):
    out = minute_gap_fill.plan(data_dir, days=2, max_symbols=10, today=DAY2, now=NOW)
    assert out["planned"] == 2
    assert {i["symbol"] for i in out["items"]} == {"000001.SZ", "000002.SZ"}
    # 整日缺失排在根数不足前
    assert out["items"][0]["kind"] == "missing"


def test_backfill_writes_and_clears_gaps(data_dir: Path):
    repo = _Repo(data_dir)
    stat = minute_gap_fill.run(
        repo, days=2, today=DAY2, now=NOW, fetcher=_fetcher(),
    )
    assert stat["status"] == "ok"
    assert stat["filled"] == 2 and stat["bars"] == 2 * 238
    assert stat["remaining_issues"] == 0

    part = pl.read_parquet(data_dir / "kline_minute" / "date=2026-12-02" / "part.parquet")
    bars = {s: part.filter(pl.col("symbol") == s).height for s in SYMS}
    assert bars["000001.SZ"] == 238
    assert bars["000002.SZ"] == 238
    assert bars["600000.SH"] == 241  # 未触及标的保持原样


def test_second_run_is_noop(data_dir: Path):
    repo = _Repo(data_dir)
    minute_gap_fill.run(repo, days=2, today=DAY2, now=NOW, fetcher=_fetcher())
    stat = minute_gap_fill.run(repo, days=2, today=DAY2, now=NOW, fetcher=_fetcher())
    assert stat["planned"] == 0
    assert stat["filled"] == 0


def test_basis_mismatch_skips_symbol(data_dir: Path):
    repo = _Repo(data_dir)
    stat = minute_gap_fill.run(repo, days=2, today=DAY2, now=NOW, fetcher=_fetcher(close=20.0))
    assert stat["basis_mismatch"] == 2
    assert stat["filled"] == 0
    part = pl.read_parquet(data_dir / "kline_minute" / "date=2026-12-02" / "part.parquet")
    assert part.filter(pl.col("symbol") == "000001.SZ").height == 50


def test_max_symbols_truncates(data_dir: Path):
    repo = _Repo(data_dir)
    stat = minute_gap_fill.run(repo, days=2, max_symbols=1, today=DAY2, now=NOW, fetcher=_fetcher())
    assert stat["planned"] == 1 and stat["truncated"] is True
    assert stat["filled"] == 1


def test_dry_run_writes_nothing(data_dir: Path):
    repo = _Repo(data_dir)
    stat = minute_gap_fill.run(repo, days=2, dry_run=True, today=DAY2, now=NOW, fetcher=_fetcher())
    assert stat["planned"] == 2 and stat["filled"] == 0
    part = pl.read_parquet(data_dir / "kline_minute" / "date=2026-12-02" / "part.parquet")
    assert part.filter(pl.col("symbol") == "000001.SZ").height == 50


def test_empty_source_counts_skipped(data_dir: Path):
    repo = _Repo(data_dir)
    stat = minute_gap_fill.run(repo, days=2, today=DAY2, now=NOW, fetcher=_fetcher(empty=True))
    assert stat["skipped_no_source"] == 2
    assert stat["filled"] == 0
