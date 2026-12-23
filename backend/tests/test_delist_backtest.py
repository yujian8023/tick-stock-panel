"""退市回测：阈值、最后一段连续、最小端到端产物。"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import polars as pl

from app.services import delist_backtest as db


def test_horizon_snapshot_critical_and_trigger():
    closes = [2.0] * 20 + [0.9] * 20
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(40)]
    # 最后 20 日都在 1 元以下；T-10 只连续 10 日 -> 临界，最后一日 -> 已触发
    t10 = db._horizon_snapshot(closes, dates, 10, 20)
    assert t10["available"]
    assert t10["below_line"] is True
    assert t10["streak"] == 10
    assert t10["status"] == "critical"
    assert t10["remaining"] == 10
    last = db._horizon_snapshot(closes, dates, 0, 20)
    assert last["streak"] == 20
    assert last["status"] == "triggered"
    # 北交所 60 日口径：同样 20 日仍是临界
    bj = db._horizon_snapshot(closes, dates, 0, 60)
    assert bj["status"] == "critical"
    assert bj["remaining"] == 40


def test_horizon_snapshot_unavailable_when_history_short():
    out = db._horizon_snapshot([0.9] * 5, [f"2024-01-0{i}" for i in range(1, 6)], 60, 20)
    assert out == {"horizon": 60, "available": False}


def test_final_streak_metrics_ignore_earlier_recovery():
    closes = [0.8] * 5 + [1.5] * 10 + [0.9] * 20
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(35)]
    stats = db._case_stats("000001.SZ", "测试", "2024-02-20", dates, closes, board="main")
    assert stats["rows"] == 35
    assert stats["last"]["streak"] == 20
    assert stats["ever_triggered"] is True
    assert stats["final_below"]["date"] == "2024-01-16"
    assert stats["final_below"]["lead_trading_days"] == 19
    assert stats["final_trigger"]["date"] == "2024-02-04"
    assert stats["final_trigger"]["lead_trading_days"] == 0


def test_build_backtest_writes_json(tmp_path: Path):
    rows = []
    start = date(2024, 1, 1)
    for i in range(40):
        d = start + timedelta(days=i)
        rows.append({
            "symbol": "000001.SZ",
            "date": d.isoformat(),
            "close": 2.0 if i < 20 else 0.9,
        })
    for d in sorted({r["date"] for r in rows}):
        part = tmp_path / "kline_daily" / f"date={d}"
        part.mkdir(parents=True)
        pl.DataFrame([r for r in rows if r["date"] == d]).write_parquet(part / "part.parquet")

    pl.DataFrame([{
        "symbol": "000001.SZ",
        "code": "000001",
        "name": "测试退",
        "exchange": "SZ",
        "listing_date": "2000-01-01",
        "delist_date": "2024-02-20",
    }]).write_parquet(tmp_path / "universe_delisted.parquet")

    out = db.build_backtest(tmp_path, since_year=2024, write=True)
    assert out["ok"] is True
    assert out["summary"]["cases_total"] == 1
    assert out["summary"]["with_kline"] == 1
    assert out["summary"]["horizons"]["10"]["critical"] == 1
    assert out["summary"]["horizons"]["10"]["triggered"] == 0
    assert (tmp_path / "delist" / "backtest.json").exists()

    loaded = db.load_backtest(tmp_path)
    assert loaded["ok"] is True
    assert loaded["summary"]["cases_total"] == 1
    summary = db.summary_only(loaded)
    assert "cases" not in summary
    assert summary["summary"]["cases_total"] == 1


def test_market_cap_series_uses_shares_effective_on_date():
    shares = [
        {"end_date": "2023-01-01", "total_shares": 100.0},
        {"end_date": "2024-01-01", "total_shares": 200.0},
    ]
    values = db._market_cap_series(
        ["2023-12-29", "2024-01-02", "2024-01-03"],
        [1.0, 1.0, 2.0],
        shares,
    )
    assert values == [100.0, 200.0, 400.0]


def test_latest_annual_respects_announce_date():
    rows = [
        {
            "period_end": "2023-12-31",
            "announce_date": "2024-04-30",
            "revenue": 1e8,
            "net_income_attributable": -1.0,
            "bps": -0.1,
        },
        {
            "period_end": "2024-12-31",
            "announce_date": "2025-04-30",
            "revenue": 1e8,
            "net_income_attributable": -1.0,
            "bps": -0.1,
        },
    ]
    assert db._latest_annual(rows, "2024-04-29") is None
    hit = db._latest_annual(rows, "2024-05-01")
    assert hit is not None
    assert hit["period_end"] == "2023-12-31"


def test_financial_snapshot_f01_f03_and_year_line():
    rows = [{
        "period_end": "2023-12-31",
        "announce_date": "2024-04-30",
        "fiscal_year": 2023,
        "revenue": 0.95e8,
        "net_income_attributable": -1.0,
        "deduct_net_income": -2.0,
        "bps": -0.5,
        "total_equity": -1.0,
    }]
    snap = db._financial_snapshot(rows, "2024-05-01", board="main")
    assert snap["available"] is True
    assert snap["revenue_line"] == 1e8  # 2023 年报仍按修订前主板 1 亿元
    assert snap["F01"] is True
    assert snap["F03"] is True


def test_financial_snapshot_f04_from_bad_audit_opinion():
    rows = [{
        "period_end": "2023-12-31",
        "announce_date": "2024-04-30",
        "fiscal_year": 2023,
        "revenue": 10e8,
        "net_income_attributable": 1.0,
        "bps": 2.0,
        "audit_opinion": "disclaimer",
        "audit_label": "无法表示意见",
        "audit_bad": True,
    }]
    snap = db._financial_snapshot(rows, "2024-05-01", board="main")
    assert snap["audit_available"] is True
    assert snap["F04"] is True
    assert snap["F01"] is False
    assert snap["F03"] is False


def test_financial_snapshot_f04_emphasis_does_not_trigger():
    rows = [{
        "period_end": "2023-12-31",
        "announce_date": "2024-04-30",
        "fiscal_year": 2023,
        "revenue": 10e8,
        "net_income_attributable": 1.0,
        "bps": 2.0,
        "audit_opinion": "emphasis",
        "audit_label": "带强调事项段的无保留意见",
        "audit_bad": False,
    }]
    snap = db._financial_snapshot(rows, "2024-05-01", board="main")
    assert snap["audit_available"] is True
    assert snap["F04"] is False


def test_financial_combined_recall_hits_when_any_rule_triggers():
    def case(symbol: str, f01: bool, f04: bool, f03: bool) -> dict:
        snapshot = {"available": True, "audit_available": True, "F01": f01, "F04": f04, "F03": f03}
        block = {"horizons": {"10": dict(snapshot)}, "final": dict(snapshot)}
        return {
            "symbol": symbol,
            "reason_code": "financial",
            "F01": block,
            "F04": block,
            "F03": block,
        }

    cases = [
        case("000001.SZ", False, False, False),
        case("000002.SZ", False, True, False),
        case("000003.SZ", True, False, False),
    ]
    out = db._financial_combined_recall(cases)
    assert out["denominator"] == 3
    assert out["at"]["10"]["hit"] == 2
    assert out["at"]["10"]["hit_rate"] == 66.7
    assert out["final"]["hit"] == 2


def test_case_stats_t02_market_cap_trigger():
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(40)]
    closes = [10.0] * 40
    shares = [{"end_date": "2020-01-01", "total_shares": 1e7}]
    stats = db._case_stats(
        "000001.SZ", "测试", "2024-02-20", dates, closes,
        board="main", shares=shares,
    )
    # 10 元 × 1000 万股 = 1 亿元，低于主板 5 亿元；40 日足够触发 20 日
    assert stats["T02"]["last"]["available"] is True
    assert stats["T02"]["last"]["triggered"] is True
    assert stats["T02"]["last"]["value"] == 1e8
