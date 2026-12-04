"""分钟K缺口体检 (P1-2.2 第二步) 的判据测试。"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import polars as pl

from app.services.minute_gaps import _session_minutes_elapsed, scan_minute_gaps

CN = ZoneInfo("Asia/Shanghai")


def _write_minute(root, day: date, counts: dict[str, int]) -> None:
    rows = []
    for sym, n in counts.items():
        rows += [
            {"symbol": sym, "datetime": datetime(day.year, day.month, day.day, 9, 31),
             "close": 10.0}
            for _ in range(n)
        ]
    if not rows:
        return
    df = pl.DataFrame(rows).with_columns(pl.col("datetime").cast(pl.Datetime("us")))
    df = df.with_columns(
        (pl.col("datetime") + pl.duration(minutes=pl.int_range(0, pl.len()).over("symbol")))
        .alias("datetime")
    )
    out = root / "kline_minute" / f"date={day}" / "part.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(out)


def _write_daily(root, day: date, volumes: dict[str, float]) -> None:
    df = pl.DataFrame({
        "symbol": list(volumes),
        "volume": list(volumes.values()),
        "date": [day] * len(volumes),
    })
    out = root / "kline_daily" / f"date={day}" / "part.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(out)


def test_covered_scope_flags_short_only(tmp_path):
    day = date(2026, 12, 3)
    _write_daily(tmp_path, day, {"A": 1000.0, "B": 1000.0, "C": 1000.0, "S": 0.0})
    _write_minute(tmp_path, day, {"A": 240, "B": 100})

    res = scan_minute_gaps(tmp_path, days=5, today=date(2026, 12, 4))

    assert res["days_scanned"] == 1
    s = res["summary"][0]
    assert s["expected_bars"] == 240
    assert s["universe"] == 2          # 只体检有分钟数据的标的
    assert s["covered"] == 2
    assert s["missing"] == 0
    assert s["short"] == 1             # B 只有 100 根
    assert {(i["symbol"], i["kind"], i["bars"]) for i in res["issues"]} == {("B", "short", 100)}


def test_all_scope_flags_missing_and_skips_suspended(tmp_path):
    day = date(2026, 12, 3)
    _write_daily(tmp_path, day, {"A": 1000.0, "B": 1000.0, "C": 1000.0, "S": 0.0})
    _write_minute(tmp_path, day, {"A": 240, "B": 100})

    res = scan_minute_gaps(tmp_path, days=5, scope="all", today=date(2026, 12, 4))

    s = res["summary"][0]
    assert s["universe"] == 3          # 停牌 S 不计入
    assert s["missing"] == 1           # C 有日K无分钟
    assert s["short"] == 1             # B 只有 100 根
    kinds = {(i["symbol"], i["kind"]) for i in res["issues"]}
    assert kinds == {("B", "short"), ("C", "missing")}


def test_missing_partition_marks_all_active_symbols(tmp_path):
    day = date(2026, 12, 2)
    _write_daily(tmp_path, day, {"A": 1.0, "B": 1.0})

    res = scan_minute_gaps(tmp_path, days=5, scope="all", today=date(2026, 12, 3))

    s = res["summary"][0]
    assert s["covered"] == 0
    assert s["missing"] == 2
    assert res["total_issues"] == 2


def test_today_uses_elapsed_minutes(tmp_path):
    today = date(2026, 12, 4)
    _write_daily(tmp_path, today, {"A": 1.0, "B": 1.0})
    _write_minute(tmp_path, today, {"A": 60, "B": 30})

    res = scan_minute_gaps(
        tmp_path, days=2, today=today,
        now=datetime(2026, 12, 4, 10, 30, tzinfo=CN),
    )

    s = res["summary"][0]
    assert s["expected_bars"] == 60
    assert s["short"] == 1
    assert [i["symbol"] for i in res["issues"]] == ["B"]


def test_items_are_truncated_but_totals_are_not(tmp_path):
    day = date(2026, 12, 3)
    _write_daily(tmp_path, day, {f"S{i}": 1.0 for i in range(5)})
    _write_minute(tmp_path, day, {})

    res = scan_minute_gaps(
        tmp_path, days=5, max_items=2, scope="all", today=date(2026, 12, 4),
    )

    assert res["total_issues"] == 5
    assert len(res["issues"]) == 2
    assert res["truncated"] is True


def test_session_elapsed_boundaries():
    mk = lambda h, m: datetime(2026, 12, 4, h, m, tzinfo=CN)  # noqa: E731
    assert _session_minutes_elapsed(mk(9, 20)) == 0
    assert _session_minutes_elapsed(mk(9, 31)) == 1
    assert _session_minutes_elapsed(mk(11, 30)) == 120
    assert _session_minutes_elapsed(mk(12, 0)) == 120
    assert _session_minutes_elapsed(mk(13, 1)) == 121
    assert _session_minutes_elapsed(mk(15, 0)) == 240
    assert _session_minutes_elapsed(mk(15, 30)) == 240
