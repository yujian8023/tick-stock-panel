"""成交额头部集中度(前5%个股成交占比) vs 沪深300/中证1000 — 风格轮动相关性回测。

用法(容器内):
    docker exec tsp /app/.venv/bin/python /app/scripts/market_metrics/turnover_conc_style_study.py

关注的问题: 头部成交集中度变化，是否领先于大盘/小盘风格切换。
口径:
  - 分位 = 5 年滚动分位(1,250 日, 最少 250 日)，不含未来信息
  - 风格价差 = 中证1000 区间收益 − 沪深300 区间收益（正 = 小盘跑赢）
  - 前瞻窗口 h = 20/60/120/250 交易日，逐日重叠，显著性按 n/h 个独立块粗估
  - 中证1000 指数 2014-10 发布，之前为回溯编制数据，2014 前结论置信度打折
输出落盘 market_metrics/turnover_conc_style_study.json。
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

PARQUET = os.environ.get("MM_PARQUET", "/app/data/market_metrics/market_metrics.parquet")
OUT_JSON = os.environ.get("OUT_JSON", "/app/data/market_metrics/turnover_conc_style_study.json")
WIN, MINW = 1250, 250
HS = (20, 60, 120, 250)
BANDS = [(95, 100), (90, 95), (80, 90), (60, 80), (40, 60), (20, 40), (10, 20), (5, 10), (0, 5)]
MIN_N = 100
C1000_START = pd.Timestamp("2014-10-17")


def load() -> pd.DataFrame:
    df = pd.read_parquet(PARQUET)[["date", "tc_top5_share", "sh_close", "hs300_close", "csi1000_close"]]
    df["date"] = pd.to_datetime(df["date"])
    df = df.dropna(subset=["hs300_close", "csi1000_close", "tc_top5_share"]).sort_values("date")
    return df.reset_index(drop=True)


def rolling_pct(v: np.ndarray) -> np.ndarray:
    out = np.full(len(v), np.nan)
    for i in range(len(v)):
        w = v[max(0, i - WIN + 1): i + 1]
        w = w[~np.isnan(w)]
        if len(w) >= MINW and not np.isnan(v[i]):
            out[i] = (w <= v[i]).mean() * 100
    return out


def forward_ret(px: np.ndarray, h: int) -> np.ndarray:
    f = np.full(len(px), np.nan)
    if h < len(px):
        f[: len(px) - h] = px[h:] / px[: len(px) - h] - 1
    return f


def spearman(x: np.ndarray, y: np.ndarray) -> float:
    m = ~(np.isnan(x) | np.isnan(y))
    if m.sum() < 30:
        return float("nan")
    xr = pd.Series(x[m]).rank().to_numpy()
    yr = pd.Series(y[m]).rank().to_numpy()
    return float(np.corrcoef(xr, yr)[0, 1])


def corr_block(x: np.ndarray, y: np.ndarray) -> dict:
    m = ~(np.isnan(x) | np.isnan(y))
    n = int(m.sum())
    if n < 60:
        return {"n": n, "pearson": None, "spearman": None}
    r = float(np.corrcoef(x[m], y[m])[0, 1])
    return {"n": n, "pearson": round(r, 3), "spearman": round(spearman(x, y), 3)}


def partial_corr(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> float:
    """x、y 的相关系数，剔除 z 的线性影响。"""
    m = ~(np.isnan(x) | np.isnan(y) | np.isnan(z))
    if m.sum() < 60:
        return float("nan")
    rxy = float(np.corrcoef(x[m], y[m])[0, 1])
    rxz = float(np.corrcoef(x[m], z[m])[0, 1])
    ryz = float(np.corrcoef(y[m], z[m])[0, 1])
    return (rxy - rxz * ryz) / np.sqrt(max(1e-12, (1 - rxz ** 2) * (1 - ryz ** 2)))


def band_table(df: pd.DataFrame, pct: np.ndarray, cols: dict[str, np.ndarray]) -> list[dict]:
    ok = ~np.isnan(pct)
    rows = []
    for lo, hi in BANDS:
        upper = (pct <= hi) if hi == 100 else (pct < hi)
        mask = ok & (pct >= lo) & upper
        if mask.sum() < MIN_N:
            continue
        row = {"label": f"{lo}–{hi}", "lo": lo, "hi": hi, "n": int(mask.sum())}
        for h in (60, 250):
            sp = cols[f"spread{h}"][mask]
            r1 = cols[f"r300_{h}"][mask]
            r2 = cols[f"r1000_{h}"][mask]
            row[f"spread{h}"] = round(float(np.nanmean(sp)) * 100, 1) if np.any(~np.isnan(sp)) else None
            row[f"med{h}"] = round(float(np.nanmedian(sp)) * 100, 1) if np.any(~np.isnan(sp)) else None
            valid_sp = sp[~np.isnan(sp)]
            row[f"win{h}"] = round(float((valid_sp > 0).mean()) * 100, 1) if len(valid_sp) else None
            row[f"r300_{h}"] = round(float(np.nanmean(r1)) * 100, 1) if np.any(~np.isnan(r1)) else None
            row[f"r1000_{h}"] = round(float(np.nanmean(r2)) * 100, 1) if np.any(~np.isnan(r2)) else None
        rows.append(row)
    return rows


def quintile_delta(df: pd.DataFrame, v: np.ndarray, cols: dict[str, np.ndarray]) -> list[dict]:
    d = np.full(len(v), np.nan)
    d[20:] = v[20:] - v[:-20]
    q = np.nanquantile(d, [0.2, 0.4, 0.6, 0.8])
    edges = [-np.inf, *q, np.inf]
    rows = []
    for i in range(5):
        m = (d >= edges[i]) & (d < edges[i + 1])
        m &= ~np.isnan(d)
        if m.sum() < MIN_N:
            continue
        s60 = cols["spread60"][m]; s60 = s60[~np.isnan(s60)]
        s250 = cols["spread250"][m]; s250 = s250[~np.isnan(s250)]
        rows.append({
            "label": f"Q{i + 1}", "lo": round(float(edges[i]), 2) if np.isfinite(edges[i]) else None,
            "hi": round(float(edges[i + 1]), 2) if np.isfinite(edges[i + 1]) else None,
            "n": int(m.sum()),
            "spread60": round(float(np.mean(s60)) * 100, 1) if len(s60) else None,
            "spread250": round(float(np.mean(s250)) * 100, 1) if len(s250) else None,
            "win60": round(float((s60 > 0).mean()) * 100, 1) if len(s60) else None,
            "win250": round(float((s250 > 0).mean()) * 100, 1) if len(s250) else None,
        })
    return rows


def main() -> None:
    df = load()
    n = len(df)
    v = df.tc_top5_share.to_numpy(dtype=float)
    p300 = df.hs300_close.to_numpy(dtype=float)
    p1000 = df.csi1000_close.to_numpy(dtype=float)
    df["pct"] = rolling_pct(v)

    cols: dict[str, np.ndarray] = {}
    for h in HS:
        cols[f"r300_{h}"] = forward_ret(p300, h)
        cols[f"r1000_{h}"] = forward_ret(p1000, h)
        cols[f"spread{h}"] = cols[f"r1000_{h}"] - cols[f"r300_{h}"]

    print(f"样本 {df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}，{n} 行")
    print(f"当前 前5%占比 {v[-1]:.2f}%  分位 {df.pct.iloc[-1]:.0f}%  "
          f"large_small={p300[-1] / p1000[-1]:.3f}")

    # [A] 同期相关：集中度水平 vs 300/1000 比值水平
    ratio = p300 / p1000
    a = corr_block(v, ratio)
    print(f"\n[A] 集中度水平 与 沪深300/中证1000 比值（同期）: r={a['pearson']} rho={a['spearman']} n={a['n']}")

    # [B] 前瞻风格价差相关
    print("\n[B] 集中度 → 未来风格价差（中证1000 − 沪深300）")
    print("口径        Pearson   Spearman  样本   折算独立块  t(粗估)")
    corr_rows = {}
    for key, x in (("level", v), ("pct", df.pct.to_numpy(dtype=float))):
        for h in HS:
            c = corr_block(x, cols[f"spread{h}"])
            n_eff = max(6, c["n"] // h) if c["n"] else 0
            t = (c["pearson"] * np.sqrt(n_eff - 2) / np.sqrt(1 - c["pearson"] ** 2)
                 if c["pearson"] is not None and n_eff > 3 else None)
            corr_rows[f"{key}_{h}"] = {**c, "nEff": n_eff, "tApprox": round(float(t), 2) if t else None}
            print(f"{key:<6}+{h:<4} {c['pearson']:>+7.3f}   {c['spearman']:>+8.3f}  {c['n']:>5}   "
                  f"{n_eff:>6}      {('%.2f' % t) if t else '-':>6}")

    # [C] 分档：未来 60/250 日风格价差
    print("\n[C] 分位分档 → 未来风格价差（正=小盘跑赢）")
    print("分位      样本  60日价差  60日胜率  250日价差  250日胜率  300·250  1000·250")
    bands = band_table(df, df.pct.to_numpy(dtype=float), cols)
    for r in bands:
        print(f"{r['label']:<9}{r['n']:>5}  {r['spread60']:>+7.1f}%  {r['win60']:>6.1f}%  "
              f"{r['spread250']:>+8.1f}%  {r['win250']:>7.1f}%  {r['r300_250']:>+7.1f}%  {r['r1000_250']:>+8.1f}%")

    # [D] 20 日集中度变化 → 未来价差（风格切换的“变化”视角）
    print("\n[D] 20 日集中度变化五分档 → 未来风格价差")
    print("档   区间(%pt)        样本  60日价差  60日胜率  250日价差  250日胜率")
    deltas = quintile_delta(df, v, cols)
    for r in deltas:
        print(f"{r['label']}  {str(r['lo']):>6}~{str(r['hi']):<6} {r['n']:>5}  {r['spread60']:>+7.1f}%  "
              f"{r['win60']:>6.1f}%  {r['spread250']:>+8.1f}%  {r['win250']:>7.1f}%")

    # [E] 子区间相关稳定性（level vs 未来 60 日价差）
    print("\n[E] 子区间稳定性（集中度水平 vs 未来 60 日价差，Pearson）")
    segs = [("2005–2009", "2005-01-01", "2009-12-31"), ("2010–2014", "2010-01-01", "2014-12-31"),
            ("2015–2019", "2015-01-01", "2019-12-31"), ("2020–2026", "2020-01-01", "2026-12-31"),
            ("2014-10 以来", "2014-10-17", "2026-12-31")]
    seg_rows = {}
    for name, s, e in segs:
        m = (df.date >= s) & (df.date <= e)
        c = corr_block(v[m.to_numpy()], cols["spread60"][m.to_numpy()])
        seg_rows[name] = c
        print(f"{name:<12} r={c['pearson']}  rho={c['spearman']}  n={c['n']}")

    # [F] 滚动 500 日相关
    r_roll = pd.Series(v).rolling(500).corr(pd.Series(cols["spread60"]))
    valid = r_roll.dropna()
    print(f"\n[F] 滚动 500 日相关(level vs 未来60日价差): 中位 {valid.median():+.2f}  "
          f"p10 {valid.quantile(.1):+.2f}  p90 {valid.quantile(.9):+.2f}  "
          f"为正占 {(valid > 0).mean() * 100:.0f}%")

    # [G] 极端段
    print("\n[G] 极端集中/分散段（首日，间隔≥120 日）")
    ext_rows = []
    for label, cond in (("high", df.pct >= 90), ("low", df.pct <= 10)):
        idx = np.flatnonzero(cond.to_numpy())
        ev = []
        for i in idx:
            if not ev or i - ev[-1] >= 120:
                ev.append(int(i))
        print(f"\n{'极端集中' if label == 'high' else '极端分散'}: {len(ev)} 次")
        print("日期          前5%   分位  +60价差  +250价差  300·250  1000·250")
        items = []
        for i in ev:
            s60 = cols['spread60'][i] if i + 60 < n else np.nan
            s250 = cols['spread250'][i] if i + 250 < n else np.nan
            r3 = cols['r300_250'][i] if i + 250 < n else np.nan
            r1 = cols['r1000_250'][i] if i + 250 < n else np.nan
            fmt = lambda x: f"{x * 100:>+7.1f}%" if not np.isnan(x) else "      -"
            print(f"{df.date.iloc[i].date()}  {v[i]:>5.1f}%  {df.pct.iloc[i]:>4.0f}  "
                  f"{fmt(s60):>8}  {fmt(s250):>8}  {fmt(r3):>7}  {fmt(r1):>8}")
            items.append({"date": str(df.date.iloc[i].date()), "value": round(float(v[i]), 2),
                          "pct": float(df.pct.iloc[i]),
                          "spread60": None if np.isnan(s60) else round(float(s60) * 100, 1),
                          "spread250": None if np.isnan(s250) else round(float(s250) * 100, 1)})
        ext_rows.append({"kind": label, "events": items})

    # [H] 同期 vs 前瞻，谁领先：过去 20 日价差 vs 未来集中度变化
    past20 = np.full(n, np.nan)
    past20[20:] = p1000[20:] / p1000[:-20] - p300[20:] / p300[:-20]
    d20 = np.full(n, np.nan)
    d20[20:] = v[20:] - v[:-20]
    h1 = corr_block(past20, d20)
    print(f"\n[H] 过去 20 日价差 → 之后 20 日集中度变化: r={h1['pearson']} rho={h1['spearman']} n={h1['n']}")

    # [I] 极端事件聚合（离散事件，不重叠）
    print("\n[I] 极端段离散事件：未来价差的中位数与胜率（均值易被单次行情带偏）")
    agg_rows = {}
    for row in ext_rows:
        ev = row["events"]
        s60 = np.array([e["spread60"] for e in ev if e["spread60"] is not None], dtype=float)
        s250 = np.array([e["spread250"] for e in ev if e["spread250"] is not None], dtype=float)
        agg_rows[row["kind"]] = {
            "n": len(ev),
            "n60": int(len(s60)), "n250": int(len(s250)),
            "med60": round(float(np.median(s60)), 1) if len(s60) else None,
            "win60": round(float((s60 > 0).mean()) * 100, 1) if len(s60) else None,
            "med250": round(float(np.median(s250)), 1) if len(s250) else None,
            "win250": round(float((s250 > 0).mean()) * 100, 1) if len(s250) else None,
        }
        name = "极端集中" if row["kind"] == "high" else "极端分散"
        print(f"{name} {len(ev):>2} 次  60日 中位 {agg_rows[row['kind']]['med60']:>+5.1f}% 胜率 "
              f"{agg_rows[row['kind']]['win60']:>4.1f}%  250日 中位 {agg_rows[row['kind']]['med250']:>+5.1f}% 胜率 "
              f"{agg_rows[row['kind']]['win250']:>4.1f}%")

    # [J] 偏相关：剔除「300/1000 比值水平」和「过去 60 日价差」后，集中度还剩多少独立信息
    ratio = p300 / p1000
    past60 = np.full(n, np.nan)
    past60[60:] = p1000[60:] / p1000[:-60] - p300[60:] / p300[:-60]
    print("\n[J] 偏相关（剔除风格动量/比值后）")
    pc_ratio60 = partial_corr(v, cols["spread60"], ratio)
    pc_past60 = partial_corr(v, cols["spread60"], past60)
    pc_ratio250 = partial_corr(v, cols["spread250"], ratio)
    print(f"level vs 未来60日价差  原始 {corr_rows['level_60']['pearson']:+.3f}  "
          f"剔除比值 {pc_ratio60:+.3f}  剔除过去60日价差 {pc_past60:+.3f}")
    print(f"level vs 未来250日价差 原始 {corr_rows['level_250']['pearson']:+.3f}  剔除比值 {pc_ratio250:+.3f}")
    print(f"300/1000 比值水平 vs 未来60日价差 {corr_block(ratio, cols['spread60'])['pearson']:+.3f}  "
          f"vs 250日价差 {corr_block(ratio, cols['spread250'])['pearson']:+.3f}")

    # [K] 2014-10 以来（中证1000 正式发布后）复核分档
    sub = (df.date >= C1000_START).to_numpy()
    print("\n[K] 2014-10 以来分档（中证1000 正式发布后）")
    print("分位      样本  60日均/中位/胜率        250日均/中位/胜率")
    bands_post = band_table(df[sub].reset_index(drop=True), df.pct.to_numpy()[sub], {k: x[sub] for k, x in cols.items()})
    for r in bands_post:
        print(f"{r['label']:<9}{r['n']:>5}  {r['spread60']:>+6.1f}%/{r['med60']:>+5.1f}%/{r['win60']:>4.0f}%   "
              f"{r['spread250']:>+7.1f}%/{r['med250']:>+6.1f}%/{r['win250']:>4.0f}%")

    payload = {
        "meta": {"sample": f"{df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}", "days": n,
                 "csi1000Start": str(C1000_START.date()), "window": WIN,
                 "current": {"value": round(float(v[-1]), 2), "pct": float(df.pct.iloc[-1]),
                             "largeSmall": round(float(p300[-1] / p1000[-1]), 3)}},
        "levelVsRatio": a,
        "corr": corr_rows,
        "bands": bands,
        "bandsSince2014": bands_post,
        "deltaQuintiles": deltas,
        "segments": seg_rows,
        "rolling500": {"median": round(float(valid.median()), 3),
                       "p10": round(float(valid.quantile(.1)), 3),
                       "p90": round(float(valid.quantile(.9)), 3),
                       "posShare": round(float((valid > 0).mean()) * 100, 1)},
        "extremes": ext_rows,
        "extremeAgg": agg_rows,
        "leadLagPastSpread": h1,
        "partial": {"spread60_givenRatio": round(pc_ratio60, 3), "spread60_givenPast60": round(pc_past60, 3),
                    "spread250_givenRatio": round(pc_ratio250, 3),
                    "ratioVsSpread60": corr_block(ratio, cols["spread60"])["pearson"],
                    "ratioVsSpread250": corr_block(ratio, cols["spread250"])["pearson"]},
    }
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"\n已写入 {OUT_JSON}")


if __name__ == "__main__":
    main()
