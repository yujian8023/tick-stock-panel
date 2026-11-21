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

top_near = np.zeros(len(df), dtype=bool)
bot_near = np.zeros(len(df), dtype=bool)
for i in peaks:
    top_near[max(0, i - 30): i + 31] = True
for i in troughs:
    bot_near[max(0, i - 30): i + 31] = True
f250 = np.array([(px[i + 250] / px[i] - 1) if i + 250 < len(px) else np.nan
                 for i in range(len(px))])

BANDS = ((95, 101), (90, 95), (80, 90), (60, 80), (40, 60), (20, 40),
         (10, 20), (5, 10), (0, 5.1))
MIN_N = 100

def load_keys():
    try:
        from app.services.market_metrics import METRICS
        return [(m["key"], m["name"], m.get("heat", 0)) for m in METRICS]
    except Exception:
        return []

def series(key):
    if key == "ind_switch_20":
        v = pd.Series(df["ind_top1_switch"]).fillna(0).rolling(20).sum().to_numpy()
    elif key in df.columns:
        v = df[key].to_numpy(dtype="float64")
    else:
        return None
    return np.round(bt.rolling_pct(v))

keys = load_keys()
print(f"指标数 {len(keys)}")
print(f"{'指标':<14}{'最优顶档':>9}{'顶概率':>8}{'倍':>6}{'后250':>8}{'覆盖':>5}"
      f"{'最优底档':>9}{'底概率':>8}{'倍':>6}{'后250':>8}{'覆盖':>5}{'判定':>10}")

for key, name, heat in keys:
    pct = series(key)
    if pct is None:
        print(f"{name:<14}{'—':>10}{'—':>8}{'—':>6}{'—':>8}{'—':>10}{'—':>8}{'—':>6}{'—':>8}{'无数据':>10}")
        continue
    ok = ~np.isnan(pct)
    if ok.sum() < 500:
        print(f"{name:<14}{'—':>10}{'—':>8}{'—':>6}{'—':>8}{'—':>10}{'—':>8}{'—':>6}{'—':>8}{'样本少':>10}")
        continue
    base_t = top_near[ok].mean()
    base_b = bot_near[ok].mean()

    stats = []
    for lo, hi in BANDS:
        m = ok & (pct >= lo) & (pct < hi)
        if m.sum() < MIN_N:
            continue
        idx_t = np.flatnonzero(m & top_near)
        idx_b = np.flatnonzero(m & bot_near)
        n_pk = len({min(peaks, key=lambda x: abs(x - i)) for i in idx_t}) if len(idx_t) else 0
        n_tr = len({min(troughs, key=lambda x: abs(x - i)) for i in idx_b}) if len(idx_b) else 0
        stats.append({
            "lo": lo, "hi": min(hi, 100), "n": int(m.sum()), "npk": n_pk, "ntr": n_tr,
            "tp": top_near[m].mean(), "bp": bot_near[m].mean(),
            "f": np.nanmean(f250[m]) if np.any(~np.isnan(f250[m])) else np.nan,
        })
    if not stats:
        print(f"{name:<14}{'档位样本均<100':>10}")
        continue

    # 方向由顶底当天读数归纳（反向指标的顶在低分位），再在对应侧找最优档
    tp_vals = [float(pct[i]) for i in peaks if not np.isnan(pct[i])]
    bp_vals = [float(pct[i]) for i in troughs if not np.isnan(pct[i])]

    def side_of(vals):
        if len(vals) < 3:
            return ""
        hi_n = sum(1 for x in vals if x >= 80)
        lo_n = sum(1 for x in vals if x <= 20)
        if max(hi_n, lo_n) >= 3 and max(hi_n, lo_n) >= 0.6 * len(vals) and min(hi_n, lo_n) <= 1:
            return "high" if hi_n >= lo_n else "low"
        return ""

    if len(tp_vals) < 3 or len(bp_vals) < 3:
        print(f"{name:<14}{'—':>9}{'—':>8}{'—':>6}{'—':>8}{'—':>5}{'—':>9}{'—':>8}{'—':>6}{'—':>8}{'—':>5}{'样本不足':>10}")
        continue
    t_side, b_side = side_of(tp_vals), side_of(bp_vals)
    top_pool = [x for x in stats if (x["lo"] >= 60 if t_side == "high" else x["hi"] <= 40)]
    bot_pool = [x for x in stats if (x["lo"] >= 60 if b_side == "high" else x["hi"] <= 40)]
    top_best = max(top_pool, key=lambda x: (x["tp"] / base_t, x["n"]), default=None) if t_side else None
    bot_best = max(bot_pool, key=lambda x: (x["bp"] / base_b, x["n"]), default=None) if b_side else None

    def fmt(s, is_top):
        if not s:
            return f"{'—':>10}{'—':>8}{'—':>6}{'—':>8}"
        lab = f"{int(s['lo'])}-{int(s['hi'])}"
        p = s["tp"] if is_top else s["bp"]
        mult = p / (base_t if is_top else base_b)
        cnt = s["npk"] if is_top else s["ntr"]
        return f"{lab:>9}{p:>7.1%}{mult:>6.2f}{s['f']:>8.1%}{cnt:>5}"

    tm = (top_best["tp"] / base_t) if top_best else 0.0
    bm = (bot_best["bp"] / base_b) if bot_best else 0.0
    if tm >= 1.8 and bm >= 1.8:
        verdict = "双向"
    elif tm >= 1.8:
        verdict = "仅判顶"
    elif bm >= 1.8:
        verdict = "仅判底"
    else:
        verdict = "判不出"
    print(f"{name:<14}{fmt(top_best, True)}{fmt(bot_best, False)}{verdict:>10}")
