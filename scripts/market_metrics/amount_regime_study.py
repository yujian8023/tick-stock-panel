"""全A成交额三种口径 → 上证顶底 / 前瞻收益回测。

回答一个问题：绝对值（亿）、近5年分位、年量能倍数，哪一个能跨期判断冷热与顶底。

用法（容器内）：
    docker cp scripts/market_metrics/backtest_engine.py tsp:/tmp/bt.py
    docker cp scripts/market_metrics/amount_regime_study.py tsp:/tmp/amt_study.py
    docker exec -w /app tsp /app/.venv/bin/python /tmp/amt_study.py

口径与页面一致：ZigZag 30% 的 5 顶 5 底；顶/底命中 = 该档任一日落在转折 ±30 日内；
分位 = 1,250 日滚动、最少 250 样本；年量能 = 成交额 ÷ 250 日均额。
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

sys.path.insert(0, "/tmp")
import bt  # noqa: E402

df = pd.read_parquet(bt.PARQUET).sort_values("date").reset_index(drop=True)
df["date"] = pd.to_datetime(df["date"])
px = df["sh_close"].to_numpy(dtype="float64")
piv = bt.zigzag(px, 0.30)
peaks = [i for i, k in piv if k == "peak"]
troughs = [i for i, k in piv if k == "trough"]


def near(idx: list[int], w: int = 30) -> np.ndarray:
    mask = np.zeros(len(df), dtype=bool)
    for i in idx:
        mask[max(0, i - w): i + w + 1] = True
    return mask


top_near, bot_near = near(peaks), near(troughs)
pct = np.round(bt.rolling_pct(df["amount_yi"].to_numpy(dtype="float64")))
ratio = df["amount_ratio250"].to_numpy(dtype="float64")
f60 = bt.forward(px, 60)
f250 = bt.forward(px, 250)
dd250 = bt.fwd_maxdd(px, 250)

print(f"样本 {df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}，{len(df)} 行")
print(f"ZigZag 30%：{len(peaks)} 顶 / {len(troughs)} 底；基线 顶 {top_near.mean():.1%} / 底 {bot_near.mean():.1%}")
print("\n转折点读数：")
print(f"{'类型':<6}{'日期':<12}{'上证':>9}{'成交额(亿)':>11}{'5年分位':>8}{'年量能':>8}")
for i, kind in piv:
    print(f"{'牛顶' if kind == 'peak' else '熊底':<6}{str(df.date[i].date()):<12}{px[i]:>9.1f}"
          f"{df.amount_yi[i]:>11.0f}{pct[i]:>7.1f}%{ratio[i]:>7.2f}x")


def table(col: str, bands: list[tuple[float, float]], label: str) -> None:
    print(f"\n### {label}")
    print(f"{'档位':<16}{'天数':>5}{'占比':>7}{'见顶':>7}{'倍数':>6}"
          f"{'见底':>7}{'倍数':>6}{'60日':>9}{'250日':>9}{'最大回撤':>9}{'顶覆盖':>7}{'底覆盖':>7}")
    base_t, base_b = top_near.mean(), bot_near.mean()
    for lo, hi in bands:
        m = (df[col] >= lo) & (df[col] < hi) & df[col].notna()
        n = int(m.sum())
        if not n:
            continue
        t, b = top_near[m].mean(), bot_near[m].mean()
        cov_t = sum(bool(np.any(m.iloc[max(0, i - 30): i + 31])) for i in peaks)
        cov_b = sum(bool(np.any(m.iloc[max(0, i - 30): i + 31])) for i in troughs)
        print(f"{lo:>6.2f}-{hi:>7.2f}{n:>5}{n/len(df):>6.1%}{t:>7.1%}{t/base_t:>5.2f}"
              f"{b:>7.1%}{b/base_b:>5.2f}"
              f"{np.nanmean(f60[m]):>+8.1%}{np.nanmean(f250[m]):>+8.1%}"
              f"{np.nanmedian(dd250[m]):>8.1%}{cov_t:>6}/5{cov_b:>6}/5")


table("amount_yi", [(0, 3000), (3000, 5000), (5000, 8000), (8000, 10000),
                    (10000, 13000), (13000, 16000), (16000, 20000), (20000, 1e9)], "绝对值（亿）")
table("amount_pct5y", [(0, 10), (10, 20), (20, 40), (40, 60), (60, 80),
                       (80, 90), (90, 95), (95, 101)], "近5年分位")
table("amount_ratio250", [(0, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 0.85), (0.85, 1.0),
                          (1.0, 1.15), (1.15, 1.3), (1.3, 1.6), (1.6, 2.0), (2.0, 99)], "年量能倍数")

print("\n### 分位分布（扩容导致右偏）")
print(df.amount_pct5y.quantile([0.1, 0.25, 0.5, 0.75, 0.9]).round(1).to_string())
print("\n### 关键阈值")
for label, m in (
    ("分位 95–100", (pct >= 95) & (pct <= 100)),
    ("年量能 ≤0.6x", ratio <= 0.6),
    ("年量能 ≥2.0x", ratio >= 2.0),
):
    m = m & ~np.isnan(pct if "分位" in label else ratio)
    print(f"{label}: n={m.sum()} 顶={top_near[m].mean():.1%} 底={bot_near[m].mean():.1%} "
          f"顶覆盖={sum(bool(np.any(m[max(0, i-30): i+31])) for i in peaks)}/5 "
          f"底覆盖={sum(bool(np.any(m[max(0, i-30): i+31])) for i in troughs)}/5")
