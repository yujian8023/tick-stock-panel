from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl
import pytest

from app.services import instrument_sync


def _write_daily(root: Path, day: date, closes: dict[str, float]) -> None:
    part = root / "kline_daily" / f"date={day.isoformat()}"
    part.mkdir(parents=True)
    pl.DataFrame({
        "symbol": list(closes),
        "date": [day] * len(closes),
        "close": list(closes.values()),
    }).write_parquet(part / "part.parquet")


def test_sync_instruments_derives_limits_from_previous_close(tmp_path, monkeypatch):
    _write_daily(tmp_path, date(2026, 12, 24), {
        "600392.SH": 14.23,
        "002012.SZ": 5.18,
        "002882.SZ": 19.11,
        "300340.SZ": 6.84,
        "301999.SZ": 10.00,
    })
    # as_of 当天分区必须被排除: 若误用当日收盘, 600392 的涨停价会变成 109.99。
    _write_daily(tmp_path, date(2026, 12, 25), {
        "600392.SH": 99.99,
        "002012.SZ": 99.99,
        "002882.SZ": 99.99,
        "300340.SZ": 99.99,
        "301999.SZ": 99.99,
    })

    rows = [
        {
            "symbol": "600392.SH", "name": "盛和资源", "code": "600392",
            "exchange": "SH", "region": "CN", "type": "stock",
            "listing_date": date(2003, 5, 29),
            # 上游残留的上一交易日涨停价, 必须被本地自算覆盖。
            "limit_up": 15.96, "limit_down": 13.06,
        },
        {
            "symbol": "002012.SZ", "name": "凯恩股份", "code": "002012",
            "exchange": "SZ", "region": "CN", "type": "stock",
            "listing_date": date(2004, 7, 15),
            "limit_up": 5.71, "limit_down": 4.66,
        },
        {
            "symbol": "002882.SZ", "name": "金龙羽", "code": "002882",
            "exchange": "SZ", "region": "CN", "type": "stock",
            "listing_date": date(2017, 7, 17),
            "limit_up": 21.10, "limit_down": 17.20,
        },
        {
            "symbol": "300340.SZ", "name": "科恒股份", "code": "300340",
            "exchange": "SZ", "region": "CN", "type": "stock",
            "listing_date": date(2012, 8, 13),
            "limit_up": 8.29, "limit_down": 5.47,
        },
        {
            "symbol": "301999.SZ", "name": "C新股", "code": "301999",
            "exchange": "SZ", "region": "CN", "type": "stock",
            "listing_date": date(2026, 12, 22),
            "limit_up": 100000.0, "limit_down": None,
        },
    ]
    monkeypatch.setattr(
        instrument_sync, "_fetch_instruments_via_provider", lambda: rows
    )

    count = instrument_sync.sync_instruments(tmp_path, as_of=date(2026, 12, 25))

    assert count == len(rows)
    out = pl.read_parquet(tmp_path / "instruments" / "instruments.parquet")
    by_symbol = {row["symbol"]: row for row in out.to_dicts()}

    assert by_symbol["600392.SH"]["limit_up"] == pytest.approx(15.65)
    assert by_symbol["600392.SH"]["limit_down"] == pytest.approx(12.81)
    assert by_symbol["002012.SZ"]["limit_up"] == pytest.approx(5.70)
    assert by_symbol["002882.SZ"]["limit_up"] == pytest.approx(21.02)
    assert by_symbol["300340.SZ"]["limit_up"] == pytest.approx(8.21)
    assert by_symbol["300340.SZ"]["limit_down"] == pytest.approx(5.47)
    # 注册制新股无涨跌幅窗口: 保留哨兵值, 不按 20% 自算。
    assert by_symbol["301999.SZ"]["limit_up"] == pytest.approx(100000.0)
    assert by_symbol["301999.SZ"]["limit_down"] is None
    assert all(value == date(2026, 12, 25) for value in out["as_of"].to_list())

    # 显式 as_of 必须真正生效: 12-26 的昨收应取 12-25 分区(99.99), 而不是当天。
    instrument_sync.sync_instruments(tmp_path, as_of=date(2026, 12, 26))
    out2 = pl.read_parquet(tmp_path / "instruments" / "instruments.parquet")
    row = out2.filter(pl.col("symbol") == "600392.SH").to_dicts()[0]
    assert row["limit_up"] == pytest.approx(109.99)
    assert row["limit_down"] == pytest.approx(89.99)
    assert row["as_of"] == date(2026, 12, 26)
