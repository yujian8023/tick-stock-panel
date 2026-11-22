"""M2 / M1-M2 剪刀差 vs 上证指数 — 顶底识别回测。

用法（容器内）：
    docker exec tsp /app/.venv/bin/python /app/scripts/market_metrics/m2_vs_shanghai_study.py

频率口径（本脚本的核心约束，勿改）：
  - 指标是**月频**（央行月度货币供应量），上证是**日频**。
  - 不允许把日线降采样成月末，也不允许把月度值直接贴到统计月月末
    （金融统计数据在次月 10~15 日才发布，贴到统计月末会引入前视偏差）。
  - 主口径：每条月观测带一个「最早可用日」= 次月 15 日（保守；实测 10 月数据
    在 11 月 13 日发布），顶/底按该日之前**已发布**的最近一条月观测取值。
  - 对照口径：按可用日做前向填充成日频阶梯，再跑 1250 日滚动分位，用于检验结论稳定性。

判定口径与 27 指标一致：
  - ZigZag 30% 标记上证牛顶/熊底；
  - 5 年滚动分位（月频 = 60 个月窗口，至少 36 个月）；
  - 命中力 = 命中率 / 基线（基线 = 该档在全部月度观测中的占比），>=1.8 才算「能判」。

输出：控制台报告 + data/market_metrics/m2_study_result.json
"""
from __future__ import annotations

import json
import os
from datetime import date

import numpy as np
import pandas as pd
import requests

PARQUET = os.environ.get("MM_PARQUET", "/app/data/market_metrics/market_metrics.parquet")
CACHE = os.environ.get("M2_CACHE", "/app/data/market_metrics/m2_monthly.json")
OUT = os.environ.get("M2_OUT", "/app/data/market_metrics/m2_study_result.json")

API = (
    "https://datacenter-web.eastmoney.com/api/data/v1/get?columns=ALL"
    "&pageNumber=1&pageSize=300&reportName=RPT_ECONOMY_CURRENCY_SUPPLY"
    "&sortColumns=REPORT_DATE&sortTypes=1&source=WEB&client=WEB"
)

WIN_MONTHS, MIN_MONTHS = 60, 36
THRESHOLD = 0.30
HIT_RATIO = 1.8


# ---------- 数据 ----------
def fetch_monthly() -> pd.DataFrame:
    """东财货币供应量：M2=央行各项存款口径的广义货币，M1=狭义货币，单位亿元。"""
    raw = None
    if os.path.exists(CACHE):
        raw = json.load(open(CACHE, encoding="utf-8"))
    if raw is None:
        r = requests.get(API, timeout=30)
        r.raise_for_status()
        raw = r.json()
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        json.dump(raw, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    rows = raw["result"]["data"]

    recs = []
    for r in rows:
        y, m = r["TIME"].replace("月份", "").split("年")
        stat_month = date(int(y), int(m), 1)
        # 次月 15 日可用（保守覆盖央行 10~15 日的发布窗口）
        ny, nm = (int(y) + 1, 1) if int(m) == 12 else (int(y), int(m) + 1)
        avail = date(ny, nm, 15)
        recs.append(
            {
                "month": stat_month,
                "available": avail,
                "m2_bal": r["BASIC_CURRENCY"],
                "m2_yoy": r["BASIC_CURRENCY_SAME"],
                "m1_bal": r["CURRENCY"],
                "m1_yoy": r["CURRENCY_SAME"],
                "m0_yoy": r["FREE_CASH_SAME"],
            }
        )
    df = pd.DataFrame(recs).sort_values("month").reset_index(drop=True)
    df["gap"] = df.m1_yoy - df.m2_yoy                 # M1-M2 剪刀差
    df["gap_chg3"] = df.gap - df.gap.shift(3)          # 剪刀差 3 个月变化
    df["m2_chg12"] = df.m2_yoy - df.m2_yoy.shift(12)   # M2 同比一年变化
    return df


def load_shanghai() -> pd.DataFrame:
    df = pd.read_parquet(PARQUET)[["date", "sh_close"]].sort_values("date").reset_index(drop=True)
    df["date"] = pd.to_datetime(df.date).dt.date
    return df[df.sh_close.notna()].reset_index(drop=True)


def rolling_pct(series: pd.Series, win: int, minw: int) -> pd.Series:
    out = np.full(len(series), np.nan)
    v = series.to_numpy(dtype=float)
    for i in range(len(v)):
        w = v[max(0, i - win + 1): i + 1]
        w = w[~np.isnan(w)]
        if len(w) >= minw and not np.isnan(v[i]):
            out[i] = (w <= v[i]).mean() * 100
    return pd.Series(out, index=series.index)


# ---------- 顶底 ----------
def zigzag(prices: np.ndarray, thresh: float) -> list[tuple[int, str]]:
    piv: list[tuple[int, str]] = []
    direction, ext = 0, 0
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


# ---------- 统计 ----------
def hit_stats(monthly: pd.DataFrame, piv: list[tuple[int, str]], sh: pd.DataFrame, col: str, pct_col: str) -> dict:
    """顶/底命中：顶底当日的「已发布最近值」分位，落在低档(<=30)或高档(>=70)。"""
    dates = sh.date.to_numpy()
    px = sh.sh_close.to_numpy(dtype=float)
    avail = monthly.available.to_numpy()
    pct = monthly[pct_col].to_numpy(dtype=float)

    base_low = float(np.nanmean(pct <= 30))
    base_high = float(np.nanmean(pct >= 70))

    rec = {"metric": col, "baseline_low": round(base_low * 100, 1), "baseline_high": round(base_high * 100, 1)}
    for kind in ("peak", "trough"):
        pts = [(i, k) for i, k in piv if k == kind and dates[i] >= monthly.available.iloc[0]]
        vals, idxs = [], []
        for i, _ in pts:
            pos = int(np.searchsorted(avail, dates[i], side="right") - 1)
            if pos >= 0 and not np.isnan(pct[pos]):
                vals.append(pct[pos])
                idxs.append(i)
        n = len(vals)
        low_hits = int(sum(v <= 30 for v in vals))
        high_hits = int(sum(v >= 70 for v in vals))
        rec[kind] = {
            "n": n,
            "low_hits": low_hits,
            "high_hits": high_hits,
            "readings": [round(float(v), 0) for v in vals],
        }
        if n:
            low_rate = low_hits / n * 100
            high_rate = high_hits / n * 100
            low_ratio = low_rate / (base_low * 100) if base_low else 0
            high_ratio = high_rate / (base_high * 100) if base_high else 0
            rec[kind].update(
                low_rate=round(low_rate, 1), high_rate=round(high_rate, 1),
                low_ratio=round(low_ratio, 2), high_ratio=round(high_ratio, 2),
            )
            # 双向取最强：熊底未必对应「分位低」，也可能对应「分位高」（如剪刀差由深负修复）
            best_dir, best_ratio = ("low", low_ratio) if low_ratio >= high_ratio else ("high", high_ratio)
            rec[kind]["best_dir"] = best_dir
            rec[kind]["best_ratio"] = round(best_ratio, 2)
    return rec


def forward_table(monthly: pd.DataFrame, sh: pd.DataFrame, col: str, pct_col: str) -> list[dict]:
    """按分位档统计月度观测的前瞻收益（以可用日后第一个交易日为起点）。"""
    dates = sh.date.to_numpy()
    px = sh.sh_close.to_numpy(dtype=float)
    rows = []
    for lo, hi in ((0, 20), (20, 40), (40, 60), (60, 80), (80, 100.01)):
        m = monthly[(monthly[pct_col] >= lo) & (monthly[pct_col] < hi)]
        row = {"bucket": f"{lo}-{min(int(hi),100)}", "n": int(len(m))}
        for h in (60, 120, 250):
            rets = []
            for _, r in m.iterrows():
                i = int(np.searchsorted(dates, r.available, side="left"))
                if 0 <= i < len(px) and i + h < len(px):
                    rets.append(px[i + h] / px[i] - 1)
            row[f"fwd{h}"] = round(float(np.mean(rets)) * 100, 1) if rets else None
            row[f"win{h}"] = round(float(np.mean(np.array(rets) > 0)) * 100, 0) if rets else None
        rows.append(row)
    return rows


def main() -> None:
    monthly = fetch_monthly()
    sh = load_shanghai()

    for col, pct in (("m2_yoy", "m2_pct"), ("gap", "gap_pct"), ("gap_chg3", "gapchg_pct"), ("m2_chg12", "m2chg_pct")):
        monthly[pct] = rolling_pct(monthly[col], WIN_MONTHS, MIN_MONTHS)

    px = sh.sh_close.to_numpy(dtype=float)
    piv = zigzag(px, THRESHOLD)

    last = monthly.iloc[-1]
    print(f"月观测 {len(monthly)} 条 {monthly.month.iloc[0]} ~ {monthly.month.iloc[-1]}；"
          f"上证 {sh.date.iloc[0]} ~ {sh.date.iloc[-1]}，{len(sh)} 交易日")
    print(f"当前（{last.month}，{last.available} 起可用） M2同比 {last.m2_yoy:.1f}% M1同比 {last.m1_yoy:.1f}% "
          f"剪刀差 {last.gap:+.1f}pp；剪刀差分位 {last.gap_pct:.0f}% M2分位 {last.m2_pct:.0f}%")

    print("\n[A] ZigZag(30%) 顶底 与 当时可知的月频读数")
    print("类型  日期          上证       M2同比   M1同比   剪刀差   gap分位  M2分位")
    av = monthly.available.to_numpy()
    for i, k in piv:
        d = sh.date.iloc[i]
        if d < monthly.available.iloc[0]:
            continue
        pos = int(np.searchsorted(av, d, side="right") - 1)
        r = monthly.iloc[pos] if pos >= 0 else None
        if r is None:
            continue
        gp = f"{r.gap_pct:>5.0f}%" if not np.isnan(r.gap_pct) else "   分位未就绪"
        mp = f"{r.m2_pct:>5.0f}%" if not np.isnan(r.m2_pct) else "    -"
        print(f"{'牛顶' if k=='peak' else '熊底'}  {d}  {px[i]:>8.2f}  "
              f"{r.m2_yoy:>6.1f}  {r.m1_yoy:>7.1f}  {r.gap:>+7.1f}  {gp}  {mp}")

    print(f"\n[B] 顶底命中（门槛 命中率 >= {HIT_RATIO}× 基线）")
    results = {}
    for col, pct in (("m2_yoy", "m2_pct"), ("gap", "gap_pct"), ("gap_chg3", "gapchg_pct"), ("m2_chg12", "m2chg_pct")):
        r = hit_stats(monthly, piv, sh, col, pct)
        results[col] = r
        print(f"\n-- {col}（基线 低档 {r['baseline_low']}% / 高档 {r['baseline_high']}%）")
        for kind, label in (("trough", "熊底"), ("peak", "牛顶")):
            st = r[kind]
            if not st["n"]:
                print(f"   {label}: 无样本")
                continue
            if st["n"] < 5:
                verdict = "样本不足"
            elif st["best_ratio"] >= HIT_RATIO:
                verdict = f"能判（{'低' if st['best_dir']=='low' else '高'}档 {st['best_ratio']}×）"
            else:
                verdict = "判不出"
            print(f"   {label} {st['n']} 个：低档 {st['low_hits']}/{st['n']}={st['low_rate']}%（{st['low_ratio']}×）；"
                  f"高档 {st['high_hits']}/{st['n']}={st['high_rate']}%（{st['high_ratio']}×）→ {verdict}；读数 {st['readings']}")

    print("\n[C] 分位档 → 前瞻收益（月度观测，起点=可用日后首个交易日）")
    fwd = {}
    for col, pct in (("m2_yoy", "m2_pct"), ("gap", "gap_pct")):
        print(f"\n-- {col}")
        print("分位      样本   60日(均/胜)   120日(均/胜)  250日(均/胜)")
        fwd[col] = forward_table(monthly, sh, col, pct)
        for row in fwd[col]:
            if row["fwd60"] is None:
                print(f"{row['bucket']:<9}{row['n']:>5}     无样本")
                continue
            print(f"{row['bucket']:<9}{row['n']:>5}  {row['fwd60']:>+6.1f}% /{row['win60']:>3.0f}%  "
                  f"{row['fwd120']:>+6.1f}% /{row['win120']:>3.0f}%  {row['fwd250']:>+6.1f}% /{row['win250']:>3.0f}%")

    print("\n[D] 对照：日频前向填充口径（1250 日滚动分位）")
    step = np.full(len(sh), np.nan)
    dates = sh.date.to_numpy()
    vals = monthly.gap.to_numpy(dtype=float)
    for pos in range(len(monthly)):
        i = int(np.searchsorted(dates, monthly.available.iloc[pos], side="left"))
        j = int(np.searchsorted(dates, monthly.available.iloc[pos + 1], side="left")) if pos + 1 < len(monthly) else len(sh)
        if i < len(sh):
            step[i:j] = vals[pos]
    step_pct = rolling_pct(pd.Series(step), 1250, 250).to_numpy()
    for kind in ("trough", "peak"):
        vals_at = np.array([step_pct[i] for i, k in piv
                            if k == kind and dates[i] >= monthly.available.iloc[0] and not np.isnan(step_pct[i])])
        if not vals_at.size:
            continue
        valid = ~np.isnan(step_pct)
        low = float((vals_at <= 30).mean())
        high = float((vals_at >= 70).mean())
        base_low = float((step_pct[valid] <= 30).mean())
        base_high = float((step_pct[valid] >= 70).mean())
        print(f"   剪刀差 {'熊底' if kind=='trough' else '牛顶'}: n={len(vals_at)} "
              f"低档 {low*100:.0f}%（{low/base_low:.2f}×） 高档 {high*100:.0f}%（{high/base_high:.2f}×）")

    print("\n[E] 阈值敏感性（只影响顶底样本数量；判定口径仍以 30% 为准）")
    sens = []
    for th in (0.30, 0.28, 0.25, 0.20):
        p2 = [(i, k) for i, k in zigzag(px, th) if sh.date.iloc[i] >= monthly.available.iloc[0]]
        pk = sum(1 for _, k in p2 if k == "peak")
        tr = len(p2) - pk
        sens.append({"thresh": int(th * 100), "peaks": pk, "troughs": tr, "total": len(p2)})
        print(f"   ZigZag {int(th*100)}%：牛顶 {pk} / 熊底 {tr}，共 {len(p2)} 个")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(
        {
            "generated_at": str(date.today()),
            "sample": {"monthly": len(monthly), "from": str(monthly.month.iloc[0]), "to": str(monthly.month.iloc[-1])},
            "current": {
                "month": str(last.month),
                "m2_yoy": float(last.m2_yoy),
                "m1_yoy": float(last.m1_yoy),
                "gap": float(last.gap),
                "gap_pct": float(last.gap_pct),
                "m2_pct": float(last.m2_pct),
            },
            "sensitivity": sens,
            "pivots": [
                {"date": str(sh.date.iloc[i]), "kind": k, "sh_close": float(px[i])}
                for i, k in piv if sh.date.iloc[i] >= monthly.available.iloc[0]
            ],
            "hits": results,
            "forward": fwd,
        },
        open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2,
    )
    print(f"\n结果已写入 {OUT}")


if __name__ == "__main__":
    main()
