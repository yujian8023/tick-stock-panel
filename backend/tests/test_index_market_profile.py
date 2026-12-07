from datetime import date

from app.services.index_market_profile import compute_tpo_profile


def _bars(day: date, low: float, high: float, n: int = 8):
    return [
        {"date": day, "low": low, "high": high, "close": (low + high) / 2}
        for _ in range(n)
    ]


def test_compute_tpo_profile_poc_and_value_area():
    bars = []
    for d in (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)):
        bars += _bars(d, 3500, 3509)
    bars += _bars(date(2026, 12, 4), 3520, 3529)
    bars[-1]["close"] = 3509  # 最新收盘回到价值区内，用于验证 position

    out = compute_tpo_profile(bars, days=4, bin_size=5)

    assert out["session_count"] == 4
    assert out["bar_count"] == 32
    assert out["total_tpo"] == 64
    assert out["poc"] == 3507.5  # 3500/3505 两桶同为 24，取更接近收盘的 3505–3510
    assert out["val"] == 3500
    assert out["vah"] == 3510
    assert out["value_area_pct"] == 75.0
    assert out["position"] == "inside"
    assert len(out["bins"]) == 6  # 3500–3530，每 5 点一桶


def test_compute_tpo_profile_requires_bars():
    assert compute_tpo_profile([], days=20, bin_size=5) == {}
