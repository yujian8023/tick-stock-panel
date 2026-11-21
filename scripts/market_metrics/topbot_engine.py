"""市场指标 → 上证「牛顶/熊底」识别力评估。

与 backtest_engine.py 的区别：
  - 那边测的是「分位档位 → 未来一年收益」的单调关系；
  - 这边测的是「指标在真实顶底当天是否处在极端档」，直接回答能不能判顶/判底。

口径：
  - 顶底由 ZigZag 在上证收盘上识别，主口径 30%，敏感性 20%；
  - 读数取**卡片上显示的水平值**（不是 20 日变化版），分位用 5 年滚动分位；
  - 有方向指标（heat≠0）：顶命中 = 热分位 ≥80，底命中 = 热分位 ≤20；
  - 无方向指标（heat=0）：顶/底「读得出」= 原始分位 ≤10 或 ≥90，并报告落在哪一侧；
  - 纯度 lift = P(顶底±20日 | 极端档) / P(顶底±20日 | 全部日期)，
    衡量「指标喊极端时，是不是真的在顶底附近」，比命中数更稳。

用法（容器内）：
    docker cp scripts/market_metrics/topbot_engine.py tsp:/tmp/tb.py
    docker exec tsp /app/.venv/bin/python /tmp/tb.py
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.environ.get("BT_DIR", "/tmp"))
import bt  # backtest_engine：复用 rolling_pct / zigzag / SPECS

PARQUET = bt.PARQUET
THRESH_MAIN = 0.30
THRESH_SENS = 0.20
HIT_HI, HIT_LO = 80, 20
EXT_HI, EXT_LO = 90, 10
NEAR = 20  # 顶底「附近」定义为 ±20 个交易日


def load_metrics() -> list[dict]:
    """从后端拿 27 个指标的权威清单（key / name / heat）。"""
    sys.path.insert(0, "/app")
    from app.services.market_metrics import METRICS  # type: ignore

    return [
        {"key": m["key"], "name": m["name"], "heat": int(m.get("heat", 0))}
        for m in METRICS
    ]


def series_of(df: pd.DataFrame, key: str) -> np.ndarray:
    """取卡片上展示的水平值；派生列按 SPECS 的 source/transform 处理。"""
    spec = bt.SPECS.get(key, {})
    src = spec.get("source", key)
    v = df[src].to_numpy(dtype="float64")
    if spec.get("transform") == "roll20sum":
        v = pd.Series(v, dtype="float64").fillna(0).rolling(20).sum().to_numpy(dtype="float64")
    return v


def near_mask(n: int, idxs: list[int]) -> np.ndarray:
    m = np.zeros(n, dtype=bool)
    for i in idxs:
        m[max(0, i - NEAR) : min(n, i + NEAR + 1)] = True
    return m


def evaluate(df: pd.DataFrame, key: str, name: str, dirn: int, pivots: list[tuple[int, str]]) -> dict:
    """用原始分位判断顶底读数，方向由数据本身归纳，不套产品的 heat 语义。

    产品的 heat 描述的是「对未来涨跌的隐含方向」，与「当下是否处顶底」不是一回事。
    例：dd250 的 heat=-1（回撤越深越冷），但牛顶当天回撤必然≈0、原始分位≈100。
    因此这里只看原始分位是否落在极端区，再检查顶和底是否落在相反两侧。
    """
    v = series_of(df, key)
    # 与卡片显示一致：分位取整后再判档，避免「显示 80、实际 79.6 不算命中」的口径差
    pct = np.round(bt.rolling_pct(v))

    peaks = [i for i, k in pivots if k == "peak"]
    troughs = [i for i, k in pivots if k == "trough"]

    rows = []
    for kind, idxs in (("顶", peaks), ("底", troughs)):
        for i in idxs:
            rows.append(
                {
                    "kind": kind,
                    "date": str(df.date.iloc[i])[:10],
                    "px": round(float(df.sh_close.iloc[i]), 1),
                    "value": float(v[i]) if pd.notna(v[i]) else np.nan,
                    "pct": float(pct[i]) if pd.notna(pct[i]) else np.nan,
                }
            )

    tops = [r["pct"] for r in rows if r["kind"] == "顶" and pd.notna(r["pct"])]
    bots = [r["pct"] for r in rows if r["kind"] == "底" and pd.notna(r["pct"])]
    valid_days = int(pd.Series(pct).notna().sum())

    def side(values: list[float]) -> str:
        """顶/底读数是否有一致的一侧；样本少或两侧分裂时返回空串。"""
        n = len(values)
        if n < 3:
            return ""
        hi = sum(1 for x in values if x >= HIT_HI)
        lo = sum(1 for x in values if x <= HIT_LO)
        if max(hi, lo) >= 3 and max(hi, lo) >= 0.6 * n and min(hi, lo) <= 1:
            return "high" if hi >= lo else "low"
        return ""

    top_side, bot_side = side(tops), side(bots)

    def hits(values: list[float], which: str) -> int:
        if not which:
            return 0
        if which == "high":
            return sum(1 for x in values if x >= HIT_HI)
        return sum(1 for x in values if x <= HIT_LO)

    top_hit, bot_hit = hits(tops, top_side), hits(bots, bot_side)

    # lift：该侧极端档日期里落在顶/底 ±20 日的富集倍数
    def lift(idxs: list[int], which: str) -> float:
        if not idxs or not which:
            return np.nan
        base = near_mask(len(df), idxs)
        base_rate = base[~pd.isna(pct)].mean()
        if not base_rate:
            return np.nan
        ext = (pct >= EXT_HI) if which == "high" else (pct <= EXT_LO)
        ext = ext & ~pd.isna(pct)
        if not ext.sum():
            return np.nan
        return float(base[ext].mean() / base_rate)

    # 前置预警：顶前 60 日内是否曾进入「顶侧」极端区，底前 60 日同理
    def warn(idxs: list[int], which: str) -> tuple[int, int]:
        got = checked = 0
        for i in idxs:
            win = pct[max(0, i - 60) : i]
            win = win[~pd.isna(win)]
            if not len(win):
                continue
            checked += 1
            ok = (win >= EXT_HI).any() if which == "high" else (win <= EXT_LO).any()
            got += int(bool(ok))
        return got, checked

    top_warn, top_checked = warn(peaks, top_side)
    bot_warn, bot_checked = warn(troughs, bot_side)

    # 实时概率：读数为极端档时，前后 ±30 日内真出现 30% 转折的频率 vs 无条件基线。
    # 这是「后验命中」与「实时可用」的分界线：后验看顶底当天读数，实时看极端档里有多少真是顶底。
    top_near = np.zeros(len(df), dtype=bool)
    bot_near = np.zeros(len(df), dtype=bool)
    for i in peaks:
        top_near[max(0, i - 30) : i + 31] = True
    for i in troughs:
        bot_near[max(0, i - 30) : i + 31] = True
    ok = ~pd.isna(pct)
    hi_m = ok & (pct >= HIT_HI)
    lo_m = ok & (pct <= HIT_LO)
    # 反向指标（跌停家数、ERP）的「顶侧」在低分位，必须按归纳出的方向取档，不能用固定 ≥80
    top_m = hi_m if top_side == "high" else lo_m
    bot_m = hi_m if bot_side == "high" else lo_m
    base_t = float(top_near[ok].mean()) if ok.sum() else np.nan
    base_b = float(bot_near[ok].mean()) if ok.sum() else np.nan
    top_prob = float(top_near[top_m].mean()) if (top_side and top_m.sum()) else np.nan
    bot_prob = float(bot_near[bot_m].mean()) if (bot_side and bot_m.sum()) else np.nan

    return {
        "key": key,
        "name": name,
        "dir": dirn,
        "peaks": len(peaks),
        "troughs": len(troughs),
        "top_n": len(tops),
        "bot_n": len(bots),
        "top_side": top_side,
        "bot_side": bot_side,
        "top_hit": top_hit,
        "bot_hit": bot_hit,
        "top_warn": top_warn,
        "top_checked": top_checked,
        "bot_warn": bot_warn,
        "bot_checked": bot_checked,
        "lift_top": round(lift(peaks, top_side), 2) if pd.notna(lift(peaks, top_side)) else np.nan,
        "lift_bot": round(lift(troughs, bot_side), 2) if pd.notna(lift(troughs, bot_side)) else np.nan,
        "valid_days": valid_days,
        "top_prob": round(top_prob * 100, 1) if pd.notna(top_prob) else np.nan,
        "bot_prob": round(bot_prob * 100, 1) if pd.notna(bot_prob) else np.nan,
        "base_prob": round(base_t * 100, 1) if pd.notna(base_t) else np.nan,
        "top_mult": round(top_prob / base_t, 2) if pd.notna(top_prob) and base_t else np.nan,
        "bot_mult": round(bot_prob / base_b, 2) if pd.notna(bot_prob) and base_b else np.nan,
        "tops": [round(x, 0) for x in tops],
        "bots": [round(x, 0) for x in bots],
        "rows": rows,
    }


def verdict_of(r: dict) -> str:
    """三分类：双向 / 仅顶 / 仅底 / 判不出，并带上命中比例。"""
    if r["top_n"] < 3 or r["bot_n"] < 3:
        return "样本不足（顶或底有效读数 <3 个）"
    tr = r["top_hit"] / r["top_n"]
    br = r["bot_hit"] / r["bot_n"]
    has_top = bool(r["top_side"]) and tr >= 0.6
    has_bot = bool(r["bot_side"]) and br >= 0.6
    tag = lambda ok, r_side, hit, n: f"{hit}/{n}{'（强）' if hit / n >= 0.8 else ''}"
    if has_top and has_bot and r["top_side"] != r["bot_side"]:
        return f"双向 · 顶{tag(1,0,r['top_hit'],r['top_n'])} · 底{tag(1,0,r['bot_hit'],r['bot_n'])}"
    if has_top and not has_bot:
        return f"仅判顶 · {tag(1,0,r['top_hit'],r['top_n'])}"
    if has_bot and not has_top:
        return f"仅判底 · {tag(1,0,r['bot_hit'],r['bot_n'])}"
    if r["top_side"] and r["bot_side"] and r["top_side"] == r["bot_side"]:
        return "顶底同侧，判不出（只是状态读数，不是位置）"
    return "判不出"


def main() -> None:
    metrics = load_metrics()
    df = pd.read_parquet(PARQUET).sort_values("date").reset_index(drop=True)
    df["date"] = pd.to_datetime(df["date"])
    px = df["sh_close"].to_numpy(dtype="float64")

    for thresh in (THRESH_MAIN, THRESH_SENS):
        piv = bt.zigzag(px, thresh)
        peaks = [i for i, k in piv if k == "peak"]
        troughs = [i for i, k in piv if k == "trough"]
        print("\n" + "=" * 96)
        print(f"ZigZag {int(thresh*100)}%：{len(peaks)} 顶 / {len(troughs)} 底 —— {len(peaks)+len(troughs)} 组")
        print("=" * 96)
        for i, k in piv:
            print(f"  {'牛顶' if k=='peak' else '熊底'} {str(df.date.iloc[i])[:10]}  {df.sh_close.iloc[i]:.1f}")

        res = [evaluate(df, m["key"], m["name"], m["heat"], piv) for m in metrics]

        print("\n[汇总] 顶=热分位≥80 命中 / 底=热分位≤20 命中；lift=P(顶底±20日|极端档)/基线")
        hdr = (f"{'指标':<22}{'顶读数':<22}{'底读数':<22}{'判顶':>5}{'判底':>5}"
               f"{'lift顶':>7}{'lift底':>7}{'实时顶':>8}{'实时底':>8}{'顶预警':>6}{'底预警':>6}  判定")
        print(hdr)
        print("-" * 96)
        for r in res:
            tp = "/".join(str(int(x)) for x in r["tops"]) or "—"
            bp = "/".join(str(int(x)) for x in r["bots"]) or "—"
            lt = f"{r['lift_top']:.2f}" if pd.notna(r["lift_top"]) else "—"
            lb = f"{r['lift_bot']:.2f}" if pd.notna(r["lift_bot"]) else "—"
            tm = f"{r['top_mult']:.2f}x" if pd.notna(r["top_mult"]) else "—"
            bm = f"{r['bot_mult']:.2f}x" if pd.notna(r["bot_mult"]) else "—"
            print(
                f"{r['name']:<22}{tp:<22}{bp:<22}"
                f"{str(r['top_hit'])+'/'+str(r['top_n']):>5}{str(r['bot_hit'])+'/'+str(r['bot_n']):>5}"
                f"{lt:>7}{lb:>7}{tm:>8}{bm:>8}"
                f"{r['top_warn']}/{r['top_checked']:<5}{r['bot_warn']}/{r['bot_checked']:<5}"
                f"  {verdict_of(r)}"
            )

        if thresh == THRESH_MAIN:
            out = pd.DataFrame(
                [{k: v for k, v in r.items() if k != "rows"} for r in res]
            )
            out["verdict"] = [verdict_of(r) for r in res]
            out.to_csv("/tmp/topbot_summary.csv", index=False, encoding="utf-8")
            print("\n[明细] 顶底当日读数（主口径 30%）")
            for r in res:
                print(f"\n--- {r['name']} ({r['key']}) dir={r['dir']}")
                for row in r["rows"]:
                    print(
                        f"    {row['kind']} {row['date']} 上证 {row['px']:>8.1f} "
                        f"值 {row['value']:>10.4f} 分位 {row['pct']:>4.0f}"
                    )
            print("\n汇总已写入 /tmp/topbot_summary.csv")


if __name__ == "__main__":
    main()
