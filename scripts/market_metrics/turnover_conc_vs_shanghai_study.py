"""成交额头部集中度(前5%个股成交占比) vs 上证指数 — 顶底识别力回测。

用法(容器内, 数据已挂载):
    docker exec tsp /app/.venv/bin/python /app/scripts/market_metrics/turnover_conc_vs_shanghai_study.py

口径与顶底识别卡一致:
  - 分位 = 5 年滚动分位(1,250 日窗口, 最少 250 日), 不含未来信息
  - 顶/底 = ZigZag 30% 识别的上证收盘转折
  - 顶/底概率 = 该档任一日落在转折前后 30 日内的占比; 倍数 = 概率 ÷ 无条件基线
  - 前瞻收益以上证收盘计, 不含分红/成本; 逐日观测重叠, 概率不等于独立样本胜率
输出同时落盘 market_metrics/turnover_conc_study.json, 供文档引用。
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

PARQUET = os.environ.get("MM_PARQUET", "/app/data/market_metrics/market_metrics.parquet")
OUT_JSON = os.environ.get("OUT_JSON", "/app/data/market_metrics/turnover_conc_study.json")
WIN, MINW = 1250, 250
NEAR = 30
BANDS = [(95, 100), (90, 95), (80, 90), (60, 80), (40, 60), (20, 40), (10, 20), (5, 10), (0, 5)]
MIN_N = 100


def load() -> pd.DataFrame:
    df = pd.read_parquet(PARQUET)[["date", "tc_top5_share", "tc_top1_share", "tc_tail50_share",
                                   "tc_head_mult", "amount_yi", "sh_close"]]
    df["date"] = pd.to_datetime(df["date"])
    return df[df.sh_close.notna()].sort_values("date").reset_index(drop=True)


def rolling_pct(v: np.ndarray) -> np.ndarray:
    out = np.full(len(v), np.nan)
    for i in range(len(v)):
        w = v[max(0, i - WIN + 1): i + 1]
        w = w[~np.isnan(w)]
        if len(w) >= MINW and not np.isnan(v[i]):
            out[i] = (w <= v[i]).mean() * 100
    return out


def forward(px: np.ndarray, h: int) -> np.ndarray:
    f = np.full(len(px), np.nan)
    f[: len(px) - h] = px[h:] / px[: len(px) - h] - 1
    return f


def zigzag(prices: np.ndarray, thresh: float) -> list[tuple[int, str]]:
    piv, direction, ext = [], 0, 0
    for i in range(1, len(prices)):
        if direction >= 0:
            if prices[i] >= prices[ext]:
                if direction == 0:
                    direction = 1
                ext = i
            elif prices[i] <= prices[ext] * (1 - thresh):
                piv.append((ext, "peak"))
                direction, ext = -1, i
        if direction <= 0:
            if prices[i] <= prices[ext]:
                if direction == 0:
                    direction = -1
                ext = i
            elif prices[i] >= prices[ext] * (1 + thresh):
                piv.append((ext, "trough"))
                direction, ext = 1, i
    return piv


def band_rows(df: pd.DataFrame, pct: np.ndarray, peak_near: np.ndarray, trough_near: np.ndarray,
              peaks: list[int], troughs: list[int], f250: np.ndarray) -> list[dict]:
    ok = ~np.isnan(pct)
    base_t, base_b = peak_near[ok].mean(), trough_near[ok].mean()
    rows = []
    for lo, hi in BANDS:
        upper = (pct <= hi) if hi == 100 else (pct < hi)
        mask = ok & (pct >= lo) & upper
        if mask.sum() < MIN_N:
            continue
        idx_t = np.flatnonzero(mask & peak_near)
        idx_b = np.flatnonzero(mask & trough_near)
        n_tc = len({min(peaks, key=lambda x: abs(x - i)) for i in idx_t}) if len(idx_t) else 0
        n_bc = len({min(troughs, key=lambda x: abs(x - i)) for i in idx_b}) if len(idx_b) else 0
        rows.append({
            "label": f"{lo}–{hi}", "lo": lo, "hi": hi, "n": int(mask.sum()),
            "top": round(float(peak_near[mask].mean()) * 100, 1),
            "topMult": round(float(peak_near[mask].mean() / base_t), 2),
            "bot": round(float(trough_near[mask].mean()) * 100, 1),
            "botMult": round(float(trough_near[mask].mean() / base_b), 2),
            "fwd": round(float(np.nanmean(f250[mask])) * 100, 1) if np.any(~np.isnan(f250[mask])) else None,
            "topCnt": n_tc, "botCnt": n_bc,
        })
    return rows


def main() -> None:
    df = load()
    n = len(df)
    px = df.sh_close.to_numpy(dtype=float)
    v = df.tc_top5_share.to_numpy(dtype=float)
    df["pct"] = rolling_pct(v)
    for h in (20, 60, 120, 250):
        df[f"fwd{h}"] = forward(px, h)

    piv = zigzag(px, 0.30)
    peaks = [i for i, k in piv if k == "peak"]
    troughs = [i for i, k in piv if k == "trough"]
    peak_near = np.zeros(n, dtype=bool)
    trough_near = np.zeros(n, dtype=bool)
    for i in peaks:
        peak_near[max(0, i - NEAR): i + NEAR + 1] = True
    for i in troughs:
        trough_near[max(0, i - NEAR): i + NEAR + 1] = True
    f250 = df.fwd250.to_numpy(dtype=float)

    valid = v[~np.isnan(v)]
    print(f"样本 {df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}，{n} 行；"
          f"集中度 min {valid.min():.1f}% / p10 {np.percentile(valid,10):.1f}% / 中位 {np.median(valid):.1f}% / "
          f"p90 {np.percentile(valid,90):.1f}% / max {valid.max():.1f}%")
    last = df.iloc[-1]
    print(f"当前 {last.date.date()} 前5%占比 {last.tc_top5_share:.2f}%  5年分位 {last.pct:.0f}%  "
          f"前1% {last.tc_top1_share:.2f}%  后50% {last.tc_tail50_share:.2f}%  头部/中位 {last.tc_head_mult:.1f}x")

    print("\n[A] 按 5 年滚动分位分档（顶/底 = ±30 日窗口；前瞻收益按上证）")
    print("分位      样本  顶概率(倍)      底概率(倍)      250日均/胜")
    base_t, base_b = peak_near[~np.isnan(df.pct.to_numpy())].mean(), trough_near[~np.isnan(df.pct.to_numpy())].mean()
    print(f"基线       —     {base_t*100:.1f}%           {base_b*100:.1f}%")
    rows = band_rows(df, df.pct.to_numpy(), peak_near, trough_near, peaks, troughs, f250)
    for r in rows:
        s = df.loc[(df.pct >= r["lo"]) & ((df.pct <= r["hi"]) if r["hi"] == 100 else (df.pct < r["hi"])), "fwd250"].dropna()
        print(f"{r['label']:<9}{r['n']:>5}  {r['top']:>5.1f}%({r['topMult']:.2f}x)  "
              f"{r['bot']:>5.1f}%({r['botMult']:.2f}x)  {r['fwd']:>+6.1f}% /{(s>0).mean()*100:>3.0f}%")

    print("\n[B] ZigZag(30%) 顶底当日的集中度读数")
    print("类型  日期          上证       前5%   分位   前1%  后50%")
    for idx, kind in piv:
        r = df.iloc[idx]
        print(f"{'牛顶' if kind=='peak' else '熊底'}  {r.date.date()}  {r.sh_close:>9.2f}  "
              f"{r.tc_top5_share:>6.1f}%  {r.pct:>4.0f}%  {r.tc_top1_share:>4.1f}%  {r.tc_tail50_share:>4.1f}%")

    print("\n[C] 极值事件（连续段取首日，间隔≥120 日）")
    for label, cond in (("分位≥90(极端集中)", df.pct >= 90), ("分位≤10(极端分散)", df.pct <= 10)):
        idx = np.flatnonzero(cond.to_numpy())
        ev: list[int] = []
        for i in idx:
            if not ev or i - ev[-1] >= 120:
                ev.append(int(i))
        print(f"\n{label}: {len(ev)} 次")
        print("日期          上证      前5%   分位   +20    +60   +120   +250")
        for i in ev:
            vals = [f"{px[i+h]/px[i]-1:+.1%}" if i + h < n else "-" for h in (20, 60, 120, 250)]
            print(f"{df.date.iloc[i].date()}  {px[i]:>8.1f}  {v[i]:>5.1f}%  {df.pct.iloc[i]:>4.0f}%  "
                  + "  ".join(f"{x:>6}" for x in vals))

    print("\n[D] 交叉检验：集中度 × 全A成交额分位（未来 250 日，上证）")
    amt_pct = rolling_pct(df.amount_yi.to_numpy(dtype=float))
    for name, m in (
        ("集中高+量能高", (df.pct >= 80) & (amt_pct >= 80)),
        ("集中高+量能低", (df.pct >= 80) & (amt_pct <= 20)),
        ("集中低+量能低", (df.pct <= 20) & (amt_pct <= 20)),
        ("集中低+量能高", (df.pct <= 20) & (amt_pct >= 80)),
    ):
        s = df.loc[m, "fwd250"].dropna()
        print(f"{name:<14} 样本 {len(s):>4}  均值 {s.mean()*100:+.1f}%  胜率 {(s>0).mean()*100:.0f}%")

    print("\n[E] 判定（≥1.8x 基线才算能判）")
    best_t = max(rows, key=lambda r: r["topMult"]) if rows else None
    best_b = max(rows, key=lambda r: r["botMult"]) if rows else None
    print(f"最强顶档 {best_t['label']} {best_t['top']:.1f}% ({best_t['topMult']:.2f}x)；"
          f"最强底档 {best_b['label']} {best_b['bot']:.1f}% ({best_b['botMult']:.2f}x)")

    payload = {
        "meta": {"sample": f"{df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}", "days": n,
                 "zigzag": 0.30, "near": NEAR,
                 "baseTop": round(float(base_t) * 100, 1), "baseBot": round(float(base_b) * 100, 1),
                 "current": {"date": str(last.date.date()), "value": float(last.tc_top5_share),
                              "pct": None if np.isnan(last.pct) else float(last.pct)}},
        "bands": rows,
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"\n已写入 {OUT_JSON}")


if __name__ == "__main__":
    main()
