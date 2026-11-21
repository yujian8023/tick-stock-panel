"""导出 27 个指标的顶底识别分档数据，供前端卡片直接消费。

输出 JSON：每个指标 9 个分位档，含顶概率、底概率、一年后收益、天数、覆盖的顶底个数，
以及最优档与判定。判定只看「实时倍数」——读数极端时未来 30 日内出现真转折的概率相对基线的倍数。
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.environ.get("BT_DIR", "/tmp"))
import bt  # noqa: E402

df = pd.read_parquet(bt.PARQUET).sort_values("date").reset_index(drop=True)
df["date"] = pd.to_datetime(df["date"])
px = df["sh_close"].to_numpy(dtype="float64")
piv = bt.zigzag(px, 0.30)
peaks = [i for i, k in piv if k == "peak"]
troughs = [i for i, k in piv if k == "trough"]

NEAR = 30
top_near = np.zeros(len(df), dtype=bool)
bot_near = np.zeros(len(df), dtype=bool)
for i in peaks:
    top_near[max(0, i - NEAR): i + NEAR + 1] = True
for i in troughs:
    bot_near[max(0, i - NEAR): i + NEAR + 1] = True
f250 = np.array([(px[i + 250] / px[i] - 1) if i + 250 < len(px) and np.isfinite(px[i]) else np.nan
                 for i in range(len(px))])

BANDS = [(95, 100), (90, 95), (80, 90), (60, 80), (40, 60), (20, 40), (10, 20), (5, 10), (0, 5)]
MIN_N = 100
MULT_MIN = 1.8

from app.services.market_metrics import METRICS  # noqa: E402


def series(key: str):
    if key == "ind_switch_20":
        return np.round(bt.rolling_pct(
            pd.Series(df["ind_top1_switch"]).fillna(0).rolling(20).sum().to_numpy(dtype="float64")))
    if key in df.columns:
        return np.round(bt.rolling_pct(df[key].to_numpy(dtype="float64")))
    return None


def side_of(vals):
    if len(vals) < 3:
        return ""
    hi_n = sum(1 for x in vals if x >= 80)
    lo_n = sum(1 for x in vals if x <= 20)
    if max(hi_n, lo_n) >= 3 and max(hi_n, lo_n) >= 0.6 * len(vals) and min(hi_n, lo_n) <= 1:
        return "high" if hi_n >= lo_n else "low"
    return ""


out = []
for m in METRICS:
    key, name = m["key"], m["name"]
    pct = series(key)
    rec = {"key": key, "name": name, "verdict": "样本不足", "bands": []}
    if pct is None:
        out.append(rec)
        continue
    ok = ~np.isnan(pct)
    tp_vals = [float(pct[i]) for i in peaks if not np.isnan(pct[i])]
    bp_vals = [float(pct[i]) for i in troughs if not np.isnan(pct[i])]
    if ok.sum() < 500 or len(tp_vals) < 3 or len(bp_vals) < 3:
        out.append(rec)
        continue

    base_t = float(top_near[ok].mean())
    base_b = float(bot_near[ok].mean())
    t_side, b_side = side_of(tp_vals), side_of(bp_vals)

    bands = []
    for lo, hi in BANDS:
        upper = (pct <= hi) if hi == 100 else (pct < hi)
        mask = ok & (pct >= lo) & upper
        if mask.sum() < MIN_N:
            continue
        idx_t = np.flatnonzero(mask & top_near)
        idx_b = np.flatnonzero(mask & bot_near)
        n_tc = len({min(peaks, key=lambda x: abs(x - i)) for i in idx_t}) if len(idx_t) else 0
        n_bc = len({min(troughs, key=lambda x: abs(x - i)) for i in idx_b}) if len(idx_b) else 0
        bands.append({
            "label": f"{lo}–{hi}",
            "lo": lo,
            "hi": hi,
            "n": int(mask.sum()),
            "top": round(float(top_near[mask].mean()) * 100, 1),
            "bot": round(float(bot_near[mask].mean()) * 100, 1),
            "fwd": round(float(np.nanmean(f250[mask])) * 100, 1) if np.any(~np.isnan(f250[mask])) else None,
            "topCnt": n_tc,
            "botCnt": n_bc,
        })

    pool_t = [x for x in bands if (x["lo"] >= 60 if t_side == "high" else x["hi"] <= 40)] if t_side else []
    pool_b = [x for x in bands if (x["lo"] >= 60 if b_side == "high" else x["hi"] <= 40)] if b_side else []
    best_t = max(pool_t, key=lambda x: (x["top"] / base_t * 100, x["n"]), default=None)
    best_b = max(pool_b, key=lambda x: (x["bot"] / base_b * 100, x["n"]), default=None)
    tm = (best_t["top"] / (base_t * 100)) if best_t else 0.0
    bm = (best_b["bot"] / (base_b * 100)) if best_b else 0.0

    if tm >= MULT_MIN and bm >= MULT_MIN:
        verdict = "双向可辨"
    elif tm >= MULT_MIN:
        verdict = "仅能判顶"
    elif bm >= MULT_MIN:
        verdict = "仅能判底"
    else:
        verdict = "判不出"

    rec.update({
        "verdict": verdict,
        "baseTop": round(base_t * 100, 1),
        "baseBot": round(base_b * 100, 1),
        "bestTop": {"label": best_t["label"], "prob": best_t["top"], "mult": round(tm, 2),
                    "cnt": best_t["topCnt"], "fwd": best_t["fwd"]} if best_t else None,
        "bestBot": {"label": best_b["label"], "prob": best_b["bot"], "mult": round(bm, 2),
                    "cnt": best_b["botCnt"], "fwd": best_b["fwd"]} if best_b else None,
        "tops": [int(x) for x in tp_vals],
        "bots": [int(x) for x in bp_vals],
        "bands": bands,
    })
    out.append(rec)

print(json.dumps({"meta": {
    "sample": f"{df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}",
    "days": int(len(df)),
    "zigzag": 0.30,
    "near": NEAR,
    "baseTop": round(float(top_near.mean()) * 100, 1),
    "baseBot": round(float(bot_near.mean()) * 100, 1),
}, "metrics": out}, ensure_ascii=False, indent=1))
