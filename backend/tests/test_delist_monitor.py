"""退市监控：代码域、阈值、连续天数、TTM、分级与快照集成（不打网络）。"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import polars as pl

from app.services import delist_monitor as dm


def test_board_and_a_share_domain():
    assert dm.board_of("000028.SZ") == "main"
    assert dm.board_of("600519.SH") == "main"
    assert dm.board_of("300750.SZ") == "gem"
    assert dm.board_of("688009.SH") == "star"
    assert dm.board_of("920575.BJ") == "bj"
    assert dm.is_a_share("000028.SZ")
    assert dm.is_a_share("920575.BJ")
    assert not dm.is_a_share("200028.SZ")
    assert not dm.is_a_share("900901.SH")
    assert not dm.is_a_share("400001.NQ")
    assert dm.price_limit_days("main") == 20
    assert dm.price_limit_days("bj") == 60
    assert dm.mv_line("main") == 5e8
    assert dm.mv_line("gem") == 3e8
    assert dm.revenue_line("main") == 3e8
    assert dm.revenue_line("star") == 1e8
    assert dm.revenue_line("bj") is None


def test_price_limit_pct_and_lock_math():
    assert dm.price_limit_pct("main", False) == 0.10
    assert dm.price_limit_pct("main", True) == 0.05
    assert dm.price_limit_pct("gem", True) == 0.20
    assert dm.price_limit_pct("star", True) == 0.20
    assert dm.price_limit_pct("bj", False) == 0.30
    # 0.26 连续 1 个 5% 涨停，分位四舍五入到 0.27，仍低于 1 元
    assert dm.max_close_after_limit_ups(0.26, 1, 0.05) == 0.27
    assert dm.max_close_after_limit_ups(0.45, 7, 0.10) == 0.89
    assert dm.max_close_after_limit_ups(0.58, 5, 0.10) == 0.94
    assert dm.max_close_after_limit_ups(0.50, 13, 0.05) == 0.96
    assert dm.max_close_after_limit_ups(0.95, 1, 0.10) == 1.05


def test_price_locked_promotes_to_triggered():
    level, hits, tags = dm.classify(_m(price_streak=19, price_locked=True, price_lock_max=0.27))
    assert level == "triggered"
    assert "T01" in hits and "面值锁定" in tags
    level, _, tags = dm.classify(_m(price_streak=13, price_locked=True, price_lock_max=0.89))
    assert level == "triggered"
    level, _, tags = dm.classify(_m(price_streak=16, price_gap=-0.35, price_locked=False))
    assert level == "high" and "面值锁定" not in tags


def test_streak_counts_tail_only():
    assert dm._streak([1.2, 0.9, 0.8, 0.7], 1.0) == 3
    assert dm._streak([0.9, 0.8, 1.2], 1.0) == 0
    assert dm._streak([], 1.0) == 0
    assert dm._streak([1.2, 0.9, 0.8, 0.7], 1.0) == 3


def test_ttm_from_annual_plus_ytd_minus_last_year():
    rows = [
        {"pe": "2025-12-31", "revenue": 100.0, "total_profit": 11.0, "net_income": 10.0, "net_income_attributable": 9.0},
        {"pe": "2026-09-30", "revenue": 80.0, "total_profit": 9.0, "net_income": 8.0, "net_income_attributable": 7.0},
        {"pe": "2025-09-30", "revenue": 70.0, "total_profit": 8.0, "net_income": 7.0, "net_income_attributable": 6.0},
    ]
    ttm = dm._ttm_of(rows)
    assert ttm["ttm_period"] == "2026-09-30"
    assert ttm["revenue_ttm"] == 110.0
    assert ttm["np_ttm"] == 10.0


def _m(**kw):
    base = {
        "board": "main", "halted": False, "price_limit": 20, "mv_limit": 5e8,
        "revenue_line": 3e8, "price_streak": 0, "mv_streak": 0,
        "combo_fy": False, "combo_fy_prev": False, "combo_ttm": False,
        "equity_fy": 1e9, "equity_fy_prev": 1e9, "equity_latest": 1e9,
        "st": False, "revenue_ttm": 1e9, "price_gap": 8.0, "mv_gap": 8.0,
        "fin_applicable": True, "exempt": False, "name": "测试",
        "delist_status": "normal",
    }
    base.update(kw)
    return base


def test_classify_price_and_halt():
    level, hits, tags = dm.classify(_m(price_streak=20))
    assert level == "triggered" and "T01" in hits
    # 停牌不改变“已经连续满 20 日”的事实
    level, _, _ = dm.classify(_m(price_streak=20, halted=True))
    assert level == "triggered"
    level, _, _ = dm.classify(_m(price_streak=19, halted=True))
    assert level == "high"
    level, _, _ = dm.classify(_m(price_streak=2, price_gap=-0.8))
    assert level == "high"


def test_classify_pure_near_line_is_watch_not_high():
    """价格贴着 1 元但尚未跌破时，只算预警，不占高危名额。"""
    level, hits, _ = dm.classify(_m(price_gap=0.0))
    assert level == "watch"
    assert hits == []
    # 已经跌破 1 元但未满 20 日，才是高危
    level, hits, _ = dm.classify(_m(price_streak=1, price_gap=-0.01))
    assert level == "high"
    assert hits == ["T01"]


def test_delist_status_and_observe_override():
    assert dm.delist_status_of("萃华退", None, "2026-12-23") == "delisting"
    assert dm.delist_status_of("国华退", "2026-07-14", "2026-12-23") == "delisted"
    assert dm.delist_status_of("贵州茅台", None, "2026-12-23") == "normal"
    level, hits, tags = dm.classify(_m(price_streak=20, delist_status="delisting"))
    assert level == "observe"
    assert "T01" in hits and "退市整理期" in tags


def test_classify_financial_two_years_vs_single_year():
    """单年亏损+营收不达标只够 *ST，连续两年才触发终止上市。"""
    level, hits, _ = dm.classify(_m(combo_fy=True))
    assert level == "high" and "F01" in hits
    level, _, _ = dm.classify(_m(combo_fy=True, combo_fy_prev=True))
    assert level == "triggered"
    level, _, _ = dm.classify(_m(equity_fy=-1.0, equity_fy_prev=1.0))
    assert level == "high"
    level, _, _ = dm.classify(_m(equity_fy=-1.0, equity_fy_prev=-2.0, equity_latest=-3.0))
    assert level == "triggered"
    # 两年年报为负但最新季已转正：不直接触发，标待核
    level, _, tags = dm.classify(_m(equity_fy=-1.0, equity_fy_prev=-2.0, equity_latest=5.0))
    assert level == "high" and "净资产转正待核" in tags


def _write_kline(data_dir: Path, symbols: list[str], days: int = 25) -> None:
    start = date(2026, 1, 1)
    for i in range(days):
        d = start + timedelta(days=i)
        rows = []
        for j, sym in enumerate(symbols):
            close = 0.5 if j == 0 else 10.0
            rows.append({
                "symbol": sym, "close": close, "open": close, "high": close,
                "low": close, "volume": 1_000_000.0, "amount": 1_000_000.0,
                "quote_ts": f"{d}T15:00:00+08:00", "date": d.isoformat(),
            })
        p = data_dir / "kline_daily" / f"date={d.isoformat()}"
        p.mkdir(parents=True, exist_ok=True)
        pl.DataFrame(rows).write_parquet(p / "part.parquet")


def _write_financials(data_dir: Path, symbol: str, *, equity: float, combo: bool) -> None:
    rev = 1e8 if combo else 1e10
    np_ = -1e8 if combo else 1e9
    income = pl.DataFrame([
        {"symbol": symbol, "period_end": "2024-12-31", "announce_date": "2025-03-01",
         "revenue": rev, "total_profit": np_, "net_income": np_, "net_income_attributable": np_},
        {"symbol": symbol, "period_end": "2025-12-31", "announce_date": "2026-03-01",
         "revenue": rev, "total_profit": np_, "net_income": np_, "net_income_attributable": np_},
        {"symbol": symbol, "period_end": "2026-09-30", "announce_date": "2026-10-25",
         "revenue": rev / 2, "total_profit": np_ / 2, "net_income": np_ / 2,
         "net_income_attributable": np_ / 2},
    ])
    balance = pl.DataFrame([
        {"symbol": symbol, "period_end": "2024-12-31", "announce_date": "2025-03-01",
         "total_equity": equity, "total_assets": 1e10, "total_liabilities": 1e10 - equity},
        {"symbol": symbol, "period_end": "2025-12-31", "announce_date": "2026-03-01",
         "total_equity": equity, "total_assets": 1e10, "total_liabilities": 1e10 - equity},
        {"symbol": symbol, "period_end": "2026-09-30", "announce_date": "2026-10-25",
         "total_equity": equity / 2, "total_assets": 1e10, "total_liabilities": 1e10 - equity / 2},
    ])
    for name, df in (("income", income), ("balance_sheet", balance)):
        p = data_dir / "financials" / name
        p.mkdir(parents=True, exist_ok=True)
        target = p / "part.parquet"
        if target.exists():
            old = pl.read_parquet(target)
            df = pl.concat([old.filter(pl.col("symbol") != symbol), df], how="vertical_relaxed")
        df.write_parquet(target)
    shares = pl.DataFrame([{"symbol": symbol, "period_end": "2026-09-30", "total_shares": 1.2e9}])
    p = data_dir / "financials" / "shares"
    p.mkdir(parents=True, exist_ok=True)
    target = p / "part.parquet"
    if target.exists():
        old = pl.read_parquet(target)
        shares = pl.concat([old.filter(pl.col("symbol") != symbol), shares], how="vertical_relaxed")
    shares.write_parquet(target)


def test_build_snapshot_filters_delisted_and_marks_triggered(tmp_path: Path):
    risk, healthy, gone, delisting = "600001.SH", "600002.SH", "600003.SH", "600004.SH"
    instruments = pl.DataFrame([
        {"symbol": risk, "name": "*ST测试", "type": "stock", "listing_date": "2000-01-01", "total_shares": 1.2e9},
        {"symbol": healthy, "name": "健康测试", "type": "stock", "listing_date": "2000-01-01", "total_shares": 1.2e9},
        {"symbol": gone, "name": "退市测试", "type": "stock", "listing_date": "2000-01-01", "total_shares": 1.2e9},
        {"symbol": delisting, "name": "测试退", "type": "stock", "listing_date": "2000-01-01", "total_shares": 1.2e9},
    ])
    (tmp_path / "instruments").mkdir(parents=True)
    instruments.write_parquet(tmp_path / "instruments" / "instruments.parquet")
    _write_kline(tmp_path, [risk, healthy, gone, delisting], days=25)
    _write_financials(tmp_path, risk, equity=-1e8, combo=True)
    _write_financials(tmp_path, healthy, equity=1e10, combo=False)
    _write_financials(tmp_path, gone, equity=-1e8, combo=True)
    pl.DataFrame([{"symbol": gone, "code": "600003", "name": "退市测试",
                   "exchange": "SH", "listing_date": "2000-01-01",
                   "delist_date": "2026-01-10"}]).write_parquet(tmp_path / "universe_delisted.parquet")

    out = dm.build_snapshot(tmp_path)
    assert out["ok"] is True
    assert out["universe"] == 3
    assert out["counts"]["triggered"] >= 1
    assert out["delisting"] == 1
    assert out["flagged"] == 1

    df = pl.read_parquet(tmp_path / "delist" / "snapshot.parquet")
    assert gone not in set(df["symbol"].to_list())
    row = df.filter(pl.col("symbol") == risk).row(0, named=True)
    assert row["risk_level"] == "triggered"
    assert row["price_days_below_1"] == 25
    assert row["amount"] is not None
    # pct_chg 与前端 fmtPct 对齐，使用小数（-0.1 = -10%），不是百分数点
    assert row["pct_chg"] is None or abs(row["pct_chg"]) < 1
    del_row = df.filter(pl.col("symbol") == delisting).row(0, named=True)
    assert del_row["delist_status"] == "delisting"
    assert del_row["risk_level"] == "observe"
    assert "退市整理期" in del_row["risk_tags"]

    summary = dm.summary(tmp_path)
    assert summary["delisting"] == 1
    assert summary["flagged"] == 1
    assert summary["near_price"] == 1

    q = dm.query(tmp_path, level="triggered")
    assert q["total"] == 1 and q["items"][0]["symbol"] == risk

    q_normal = dm.query(tmp_path, level="all")
    assert {r["symbol"] for r in q_normal["items"]} == {risk, healthy}
    q_delisting = dm.query(tmp_path, level="all", status="delisting")
    assert [r["symbol"] for r in q_delisting["items"]] == [delisting]
    q_near = dm.query(tmp_path, level="all", near="price")
    assert [r["symbol"] for r in q_near["items"]] == [risk]

    q_gap = dm.query(tmp_path, level="all", sort="price_gap", order="asc")
    assert q_gap["items"][0]["symbol"] == risk
    q_gap_desc = dm.query(tmp_path, level="all", sort="price_gap", order="desc")
    assert q_gap_desc["items"][0]["symbol"] == healthy

    q_t = dm.query(tmp_path, level="flagged", rule="T")
    assert q_t["total"] == 1
    assert all(any(str(h).startswith("T") for h in r["rule_hits"]) for r in q_t["items"])
    q_f = dm.query(tmp_path, level="flagged", rule="F")
    assert q_f["total"] == 1
    assert all(any(str(h).startswith("F") for h in r["rule_hits"]) for r in q_f["items"])

    d = dm.detail(tmp_path, risk)
    assert d["ok"] is True
    rule_map = {r["id"]: r for r in d["rules"]}
    assert rule_map["T01"]["status"] == "已触及"
    assert rule_map["F03"]["status"] == "已触及"
    # 快照要带营收红线，详情阈值才不是“—”
    assert rule_map["F01"]["threshold"]["revenue_max"] == 3e8
    # 未解析扣除后营收时不展示“扣除后 —”
    assert "扣除后 —" not in rule_map["F01"]["note"]


def test_classify_audit_nonstandard_single_and_two_years():
    """单年非标只够 *ST，连续两年非标才触发终止上市。"""
    level, hits, tags = dm.classify(_m(audit_bad=True))
    assert level == "high" and "F04" in hits and "审计非标" in tags
    level, _, _ = dm.classify(_m(audit_bad=True, audit_bad_prev=True))
    assert level == "triggered"
    # 强调事项段不算非标，不会进入 F04
    level, hits, _ = dm.classify(_m(audit_bad=False, audit_bad_prev=False))
    assert level == "none" and "F04" not in hits


def test_cases_join_reason_and_fallback(tmp_path):
    pl.DataFrame(
        {
            "symbol": ["600001.SH", "600002.SH", "600003.SH"],
            "code": ["600001", "600002", "600003"],
            "name": ["案例一", "案例二", "案例三"],
            "exchange": ["SH", "SH", "SH"],
            "listing_date": [date(2000, 1, 1)] * 3,
            "delist_date": [date(2026, 1, 5), date(2023, 1, 5), date(2026, 2, 5)],
        }
    ).write_parquet(tmp_path / "universe_delisted.parquet")
    (tmp_path / "delist").mkdir()
    pl.DataFrame(
        {
            "symbol": ["600001.SH"],
            "reason_code": ["face_value"],
            "reason_label": ["面值退市"],
            "reason_type": ["risk"],
            "reason_tags": [["face_value"]],
            "reason_source": ["eastmoney_announcement_pdf"],
            "announcement_title": ["案例一终止上市公告"],
            "announcement_url": ["https://example.com/1"],
            "notice_date": ["2026-01-02"],
        }
    ).write_parquet(tmp_path / "delist" / "reasons.parquet")

    out = dm.cases(tmp_path, year=2026)
    assert out["total"] == 2
    rows = {r["symbol"]: r for r in out["items"]}
    assert rows["600001.SH"]["reason_label"] == "面值退市"
    assert rows["600001.SH"]["reason_desc"].startswith("连续 20 个交易日")
    assert rows["600001.SH"]["announcement_url"] == "https://example.com/1"
    assert rows["600003.SH"]["reason_label"] == "未收录"

    old = dm.cases(tmp_path, year=2023)
    assert old["items"][0]["reason_desc"] == "未匹配到终止上市公告"
