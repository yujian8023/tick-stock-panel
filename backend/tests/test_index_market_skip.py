"""指数补全阶段：当日已覆盖的代码应跳过，不再逐个打东财。"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

from app.services import index_market_sync as ims

DAY = date(2026, 12, 3)


def _seed(data_dir: Path, symbols: list[str]) -> None:
    part = data_dir / "kline_index_daily" / f"date={DAY.isoformat()}"
    part.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        [(s, DAY, 1.0) for s in symbols],
        schema={"symbol": pl.String, "date": pl.Date, "close": pl.Float64},
        orient="row",
    ).write_parquet(part / "part.parquet")


def test_all_covered_returns_skipped_without_fetch(tmp_path, monkeypatch):
    _seed(tmp_path, ["000001.SH", "399001.SZ"])
    monkeypatch.setattr(ims, "_safe_end_date", lambda: DAY)

    called: list[str] = []

    def _fetch(symbol, beg, end, **kwargs):
        called.append(symbol)
        return pl.DataFrame()

    monkeypatch.setattr(ims, "fetch_symbol", _fetch)
    res = ims.sync_recent(tmp_path, symbols=["000001.SH", "399001.SZ"])

    assert res["status"] == "skipped"
    assert res["skipped_covered"] == 2
    assert res["symbols"] == 2
    assert res["failed"] == 0
    assert called == []


def test_only_missing_symbols_are_fetched(tmp_path, monkeypatch):
    _seed(tmp_path, ["000001.SH"])
    monkeypatch.setattr(ims, "_safe_end_date", lambda: DAY)

    called: list[str] = []

    def _fetch(symbol, beg, end, **kwargs):
        called.append(symbol)
        return pl.DataFrame(
            [(symbol, DAY, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0)],
            schema={
                "symbol": pl.String, "date": pl.Date, "open": pl.Float64,
                "high": pl.Float64, "low": pl.Float64, "close": pl.Float64,
                "volume": pl.Float64, "amount": pl.Float64,
            },
            orient="row",
        )

    monkeypatch.setattr(ims, "fetch_symbol", _fetch)
    res = ims.sync_recent(tmp_path, symbols=["000001.SH", "399001.SZ"], sleep_s=0)

    assert called == ["399001.SZ"]
    assert res["skipped_covered"] == 1
    assert res["symbols"] == 2  # 1 已覆盖 + 1 新抓
    assert res["failed"] == 0
