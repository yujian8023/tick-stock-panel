"""免费分钟K兜底源（新浪）解析与选档测试。

不联网：``_load`` 被替换为固定样本；另有一项专门验证 JSONP 解析。
"""
from __future__ import annotations

import json
from datetime import date
from io import BytesIO

import polars as pl
import pytest

from app.services import minute_free


def _rows(day: str, n: int, start_price: float = 10.0) -> list[dict]:
    out = []
    for i in range(n):
        minute = 30 + i
        hh, mm = divmod(minute, 60)
        out.append({
            "day": f"{day} {9 + hh:02d}:{mm:02d}:00",
            "open": f"{start_price + i * 0.01:.3f}",
            "high": f"{start_price + i * 0.01 + 0.02:.3f}",
            "low": f"{start_price + i * 0.01 - 0.01:.3f}",
            "close": f"{start_price + i * 0.01 + 0.01:.3f}",
            "volume": "10000",
            "amount": "100000.0",
        })
    return out


@pytest.fixture
def fake_load(monkeypatch):
    table: dict[int, list[dict]] = {}

    def _load(code: str, scale: int):
        assert code.startswith(("sh", "sz"))
        return table.get(scale, [])

    monkeypatch.setattr(minute_free, "_load", _load)
    return table


def test_one_minute_rows_and_volume_unit(fake_load):
    fake_load[1] = _rows("2026-12-03", 3)
    df, gran = minute_free.fetch_minute_free("600000.SH", date(2026, 12, 3))

    assert gran == 1
    assert df.height == 3
    assert df["symbol"][0] == "600000.SH"
    assert df["datetime"].dtype == pl.Datetime("us")
    # 新浪 volume 为股，落库口径为手
    assert df["volume"][0] == pytest.approx(100.0)
    assert df["close"][0] == pytest.approx(10.01)


def test_falls_back_to_five_minute_when_out_of_one_minute_window(fake_load):
    fake_load[1] = _rows("2026-12-03", 2)
    fake_load[5] = _rows("2026-11-10", 2)
    df, gran = minute_free.fetch_minute_free("000001.SZ", date(2026, 11, 10))

    assert gran == 5
    assert df.height == 2
    assert df["datetime"][0].date() == date(2026, 11, 10)


def test_missing_date_returns_empty(fake_load):
    fake_load[1] = _rows("2026-12-03", 2)
    df, gran = minute_free.fetch_minute_free("600000.SH", date(2026, 8, 1))

    assert gran == 0
    assert df.is_empty()
    assert df.columns == [
        "symbol", "datetime", "open", "high", "low", "close", "volume", "amount",
    ]


def test_beijing_exchange_and_index_are_not_supported(fake_load):
    fake_load[1] = _rows("2026-12-03", 2)
    assert minute_free.fetch_minute_free("430047.BJ", date(2026, 12, 3))[1] == 0
    assert minute_free.fetch_minute_free("000001.SH", date(2026, 12, 3), "index")[1] == 0


def test_range_prefers_one_minute_per_date_and_limits_days(fake_load):
    fake_load[1] = _rows("2026-12-02", 2) + _rows("2026-12-03", 2)
    fake_load[5] = _rows("2026-11-27", 2) + _rows("2026-12-02", 2)

    df, gran = minute_free.fetch_minute_free_range("600000.SH", "stock", days=3)

    assert gran == 1
    days = sorted({d.date().isoformat() for d in df["datetime"]})
    assert days == ["2026-11-27", "2026-12-02", "2026-12-03"]
    # 12-02 同时存在于 1m/5m，应只保留 1m 的 2 根
    assert df.filter(pl.col("datetime").dt.date() == date(2026, 12, 2)).height == 2


def test_jsonp_parsing(monkeypatch):
    payload = "/*<script>location.href='//sina.com';</script>*/ var _=(" + json.dumps(
        _rows("2026-12-03", 2)
    ) + ");"

    class _Resp:
        def read(self):
            return payload.encode()

    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *a, **k: _Resp(), raising=True,
    )
    minute_free._cache.clear()
    df, gran = minute_free.fetch_minute_free("600000.SH", date(2026, 12, 3))
    assert gran == 1
    assert df.height == 2
