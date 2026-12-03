"""ETF 除权因子推导 — 天天基金分红送配页 + 本地日K前收盘。"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

from app.services import etf_adj_factor as eaf


_SAMPLE_HTML = """
<table class='w782 comm cfxq'><thead><tr><th>年份</th><th>权益登记日</th>
<th>除息日</th><th>每10份分红</th><th>分红发放日</th></tr></thead><tbody>
<tr><td>2026年</td><td>2026-01-16</td><td>2026-01-19</td><td>每10份派现金1.2300元</td><td>2026-01-27</td></tr>
<tr><td>2025年</td><td>2025-06-17</td><td>2025-06-18</td><td>每10份派现金0.8800元</td><td>2025-06-27</td></tr>
</tbody></table>
<table class='w782 comm fhxq'><thead><tr><th>年份</th><th>拆分折算日</th>
<th>拆分类型</th><th>拆分折算比例</th></tr></thead><tbody>
<tr><td>2026年</td><td>2026-07-02</td><td>份额分拆</td><td>1:2.0000</td></tr>
</tbody></table>
"""


def _series(pairs):
    return [(date.fromisoformat(d), float(c)) for d, c in pairs]


def test_parse_fhsp_extracts_dividend_and_split():
    divs, splits = eaf.parse_fhsp(_SAMPLE_HTML)
    assert divs == [
        (date(2026, 1, 19), 0.123),
        (date(2025, 6, 18), 0.088),
    ]
    assert splits == [(date(2026, 7, 2), 2.0)]


def test_dividend_factor_uses_previous_close():
    """除息日因子 = 前收 / (前收 - 每份现金)，前收取上一交易日收盘。"""
    series = _series([
        ("2026-01-15", 4.875),
        ("2026-01-16", 4.859),
        ("2026-01-19", 4.738),
    ])
    rows = eaf.build_factor_rows("510300.SH", [(date(2026, 1, 19), 0.123)], [], series)
    assert len(rows) == 1
    assert rows[0]["trade_date"] == date(2026, 1, 19)
    assert abs(rows[0]["ex_factor"] - 4.859 / (4.859 - 0.123)) < 1e-9


def test_split_factor_effective_next_trading_day():
    """折算日 T 登记、T+1 除权：因子落在折算日之后的第一个交易日。"""
    series = _series([
        ("2026-07-01", 2.943),
        ("2026-07-02", 2.700),
        ("2026-07-03", 1.331),
    ])
    rows = eaf.build_factor_rows("512480.SH", [], [(date(2026, 7, 2), 2.0)], series)
    assert [r["trade_date"] for r in rows] == [date(2026, 7, 3)]
    assert rows[0]["ex_factor"] == 2.0


def test_event_before_history_is_skipped():
    """本地序列覆盖不到的事件没有前收，跳过（同比例缩放不影响相对涨跌）。"""
    series = _series([("2025-11-03", 3.0), ("2025-11-04", 3.1)])
    rows = eaf.build_factor_rows(
        "510500.SH",
        [(date(2024, 5, 17), 0.087)],
        [(date(2022, 8, 26), 1.1454)],
        series,
    )
    assert rows == []


def test_non_trading_ex_dividend_date_rolls_forward():
    """除息日落在非交易日时顺延到下一个交易日。"""
    series = _series([("2026-12-04", 2.965), ("2026-12-07", 2.910)])
    rows = eaf.build_factor_rows("510050.SH", [(date(2026, 12, 5), 0.052)], [], series)
    assert [r["trade_date"] for r in rows] == [date(2026, 12, 7)]
    assert abs(rows[0]["ex_factor"] - 2.965 / (2.965 - 0.052)) < 1e-9


def test_dividend_larger_than_previous_close_is_skipped():
    series = _series([("2026-01-15", 0.05), ("2026-01-16", 0.05)])
    rows = eaf.build_factor_rows("999999.SH", [(date(2026, 1, 16), 0.1)], [], series)
    assert rows == []


class _FakeStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir


class _FakeRepo:
    def __init__(self, data_dir: Path) -> None:
        self.store = _FakeStore(data_dir)


def _write_etf_daily(data_dir: Path, symbol: str, pairs) -> None:
    part = data_dir / "kline_etf_daily" / "date=2026-01-19"
    part.mkdir(parents=True, exist_ok=True)
    rows = [(symbol, date.fromisoformat(d), float(c)) for d, c in pairs]
    pl.DataFrame(
        rows,
        schema={"symbol": pl.String, "date": pl.Date, "close": pl.Float64},
        orient="row",
    ).write_parquet(part / "part.parquet")


def test_sync_from_fund_pages_is_idempotent(tmp_path, monkeypatch):
    _write_etf_daily(tmp_path, "510300.SH", [
        ("2026-01-15", 4.875), ("2026-01-16", 4.859), ("2026-01-19", 4.738),
    ])
    repo = _FakeRepo(tmp_path)
    monkeypatch.setattr(eaf, "_fetch_html", lambda code, session=None: _SAMPLE_HTML)
    monkeypatch.setattr(eaf.time, "sleep", lambda *_: None)

    added, affected, ok = eaf.sync_from_fund_pages(repo, ["510300.SH"])
    assert ok is True
    assert added == 1  # 2025-06-18 事件早于本地序列, 只落 2026-01-19
    assert affected == ["510300.SH"]
    factor_path = tmp_path / "adj_factor_etf" / "all.parquet"
    first = pl.read_parquet(factor_path)
    assert first.height == 1
    assert first["trade_date"][0] == date(2026, 1, 19)

    added2, affected2, ok2 = eaf.sync_from_fund_pages(repo, ["510300.SH"])
    assert (added2, ok2) == (0, True)
    assert affected2 == []  # 没有新增/改值, 不该触发重算
    assert pl.read_parquet(factor_path).height == 1


def test_sync_reports_source_down_when_all_fetches_fail(tmp_path, monkeypatch):
    repo = _FakeRepo(tmp_path)

    def _boom(code, session=None):
        raise RuntimeError("network down")

    monkeypatch.setattr(eaf, "_fetch_html", _boom)
    added, affected, ok = eaf.sync_from_fund_pages(repo, ["510300.SH"])
    assert (added, affected, ok) == (0, [], False)
