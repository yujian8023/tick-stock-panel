"""十大股东整表抓取的行映射与写入口径单测（不打网络）。"""

from __future__ import annotations

from datetime import date

import polars as pl

from app.services.share_holders_em import _is_quarter_end, _rows_from_records


def _rec(**kw) -> dict:
    base = {
        "SECUCODE": "600519.SH",
        "END_DATE": "2026-09-30 00:00:00",
        "HOLDER_NAME": "中国贵州茅台酒厂(集团)有限责任公司",
        "HOLDER_RANK": 1,
        "HOLD_NUM": 100,
        "HOLD_NUM_RATIO": 12.5,
        "FREE_HOLDNUM_RATIO": 30.0,
        "CHANGE_RATIO": 1.0,
        "IS_HOLDORG": "1",
        "HOLDER_CODE": "10001234",
        "HOLDER_MARKET_CAP": 1.0e9,
        "NOTICE_DATE": "2026-10-20 00:00:00",
    }
    base.update(kw)
    return base


def test_quarter_end_only():
    assert _is_quarter_end(date(2026, 9, 30))
    assert _is_quarter_end(date(2026, 12, 31))
    assert not _is_quarter_end(date(2026, 10, 13))


def test_bulk_rows_take_symbol_from_secucode_and_ratio_by_board():
    df = _rows_from_records([_rec()], "total")
    assert df.height == 1
    row = df.row(0, named=True)
    assert row["symbol"] == "600519.SH"
    assert row["ratio"] == 12.5
    assert row["holder_code"] == "10001234"

    flt = _rows_from_records([_rec()], "float")
    assert flt.row(0, named=True)["ratio"] == 30.0


def test_rows_drop_non_quarter_end_and_incomplete():
    df = _rows_from_records(
        [
            _rec(END_DATE="2026-10-13 00:00:00"),  # 变动日，口径不同
            _rec(HOLDER_NAME="  "),  # 空名字
            _rec(HOLDER_RANK=None),  # 无名次
            _rec(SECUCODE=None),  # 整表抓取缺代码
        ],
        "total",
    )
    assert df.is_empty()


def test_rank_ties_are_kept():
    """同一标的第 10 名多人并列时必须全部保留，不能按 (symbol, rank) 去重。"""
    recs = [_rec(HOLDER_RANK=10, HOLDER_NAME=f"股东{i}", HOLD_NUM=3500000, HOLDER_CODE=None) for i in range(5)]
    df = _rows_from_records(recs, "total")
    assert df.height == 5
    assert set(df["rank"].to_list()) == {10}


def test_single_symbol_mode_ignores_secucode():
    df = _rows_from_records([_rec(SECUCODE=None)], "total", symbol="000001.SZ")
    assert df.height == 1
    assert df.row(0, named=True)["symbol"] == "000001.SZ"


def test_schema_has_holder_code():
    df = _rows_from_records([_rec()], "total")
    assert isinstance(df, pl.DataFrame)
    assert "holder_code" in df.columns
