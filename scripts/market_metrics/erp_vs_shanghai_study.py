"""股债性价比(ERP) vs 上证指数 — 规律回测。

用法(容器内, 数据已挂载):
    docker exec tsp /app/.venv/bin/python /app/scripts/market_metrics/erp_vs_shanghai_study.py
或指定数据文件:
    MM_PARQUET=/path/to/market_metrics.parquet python erp_vs_shanghai_study.py

输出:
  1) 样本与 ERP 分布 / 当前读数
  2) 按 ERP 绝对值、按 5 年滚动分位的前瞻收益(20/60/120/250 日)与胜率
  3) ZigZag(30%) 标出的牛顶/熊底, 以及拐点当日 ERP 读数
  4) 极值信号(分位>=90 / <=10)事件研究
  5) 交叉检验: 便宜 × 近 20 日动量
口径:
  - ERP = 沪深300盈利收益率 − 10年期国债收益率(%)
  - 5 年分位 = 过去 1250 个交易日内的百分位(最少 250 日)
  - 前瞻收益均以上证收盘计, 不含分红/成本; 逐日观测相互重叠, 胜率不等于独立样本概率
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

PARQUET = os.environ.get("MM_PARQUET", "/app/data/market_metrics/market_metrics.parquet")
WIN, MINW = 1250, 250


def load() -> pd.DataFrame:
    df = pd.read_parquet(PARQUET)[["date", "erp", "sh_close"]].sort_values("date").reset_index(drop=True)
    df = df[df.sh_close.notna()].reset_index(drop=True)
    return df


def rolling_pct(erp: np.ndarray) -> np.ndarray:
    n = len(erp)
    out = np.full(n, np.nan)
    for i in range(n):
        w = erp[max(0, i - WIN + 1): i + 1]
        w = w[~np.isnan(w)]
        if len(w) >= MINW and not np.isnan(erp[i]):
            out[i] = (w <= erp[i]).mean() * 100
    return out


def forward(px: np.ndarray, h: int) -> np.ndarray:
    f = np.full(len(px), np.nan)
    f[: len(px) - h] = px[h:] / px[: len(px) - h] - 1
    return f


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


def main() -> None:
    df = load()
    n = len(df)
    px = df.sh_close.to_numpy(dtype=float)
    erp = df.erp.to_numpy(dtype=float)
    df["pct"] = rolling_pct(erp)
    for h in (20, 60, 120, 250):
        df[f"fwd{h}"] = forward(px, h)
    mom20 = np.full(n, np.nan)
    mom20[20:] = px[20:] / px[:-20] - 1
    df["mom20"] = mom20

    valid = erp[~np.isnan(erp)]
    print(f"样本 {df.date.iloc[0]} ~ {df.date.iloc[-1]}，{n} 行；ERP 非空 {len(valid)} 行，"
          f"起始 {df[df.erp.notna()].date.iloc[0]}")
    print(f"ERP min {valid.min():.2f} / p10 {np.percentile(valid,10):.2f} / 中位 {np.median(valid):.2f} / "
          f"p90 {np.percentile(valid,90):.2f} / max {valid.max():.2f}")
    last = df.iloc[-1]
    print(f"当前 {last.date} 上证 {last.sh_close:.2f} ERP {last.erp:.2f} 5年分位 {last.pct:.0f}%")

    print("\n[A] 按 ERP 绝对值分档")
    print("区间      样本   60日(均/胜)    120日(均/胜)   250日(均/胜)")
    for lo, hi in ((None, 0), (0, 2), (2, 4), (4, 6), (6, 8), (8, None)):
        m = pd.Series(True, index=df.index)
        if lo is not None:
            m &= df.erp >= lo
        if hi is not None:
            m &= df.erp < hi
        row = (f"(<0)" if lo is None else f"[{lo},{'+' if hi is None else hi})").ljust(10) + f"{int(m.sum()):>5}"
        for h in (60, 120, 250):
            s = df.loc[m, f"fwd{h}"].dropna()
            row += f"  {s.mean()*100:>+6.1f}% /{(s>0).mean()*100:>3.0f}%" if len(s) else "     - /-  "
        print(row)

    print("\n[B] 按 5 年滚动分位分档")
    print("分位      样本   60日(均/胜)    120日(均/胜)   250日(均/胜)")
    for lo, hi in ((0, 20), (20, 40), (40, 60), (60, 80), (80, 101)):
        m = (df.pct >= lo) & (df.pct < hi)
        row = f"{lo}-{min(hi,100)}".ljust(10) + f"{int(m.sum()):>5}"
        for h in (60, 120, 250):
            s = df.loc[m, f"fwd{h}"].dropna()
            row += f"  {s.mean()*100:>+6.1f}% /{(s>0).mean()*100:>3.0f}%" if len(s) else "     - /-  "
        print(row)

    print("\n[C] ZigZag(30%) 牛顶/熊底 与当日 ERP")
    print("类型  日期          上证       ERP   5年分位")
    for idx, kind in zigzag(px, 0.30):
        r = df.iloc[idx]
        print(f"{'牛顶' if kind=='peak' else '熊底'}  {r.date}  {r.sh_close:>9.2f}  {r.erp:>6.2f}  {r.pct:>5.0f}%")

    print("\n[D] 极值信号事件(连续段取首日, 间隔>=120 日)")
    for label, cond in (("分位>=90(极便宜)", df.pct >= 90), ("分位<=10(极贵)", df.pct <= 10)):
        idx = np.flatnonzero(cond.to_numpy())
        ev: list[int] = []
        for i in idx:
            if not ev or i - ev [-1] >= 120:
                ev.append(int(i))
        print(f"\n{label}: {len(ev)} 次")
        print("日期          上证      ERP   +60    +120   +250")
        for i in ev:
            vals = []
            for h in (60, 120, 250):
                vals.append(f"{px[i+h]/px[i]-1:+.1%}" if i + h < n else "-")
            print(f"{df.date.iloc[i]}  {px[i]:>8.1f}  {erp[i]:>5.2f}  " + "  ".join(f"{v:>6}" for v in vals))

    print("\n[E] 交叉: 分位 × 近20日动量 (未来250日)")
    for name, m in (("便宜>=80+上涨", (df.pct >= 80) & (df.mom20 > 0)),
                    ("便宜>=80+下跌", (df.pct >= 80) & (df.mom20 <= 0)),
                    ("贵<=20+上涨", (df.pct <= 20) & (df.mom20 > 0)),
                    ("贵<=20+下跌", (df.pct <= 20) & (df.mom20 <= 0))):
        s = df.loc[m, "fwd250"].dropna()
        print(f"{name:<14} 样本 {len(s):>4}  均值 {s.mean()*100:+.1f}%  胜率 {(s>0).mean()*100:.0f}%")

    print("\n[F] ERP 分位>=80 的连续段(>=20 日) 时长")
    mask = (df.pct >= 80).to_numpy()
    runs, s0 = [], None
    for i, v in enumerate(mask):
        if v and s0 is None:
            s0 = i
        elif not v and s0 is not None:
            runs.append((s0, i - 1))
            s0 = None
    if s0 is not None:
        runs.append((s0, n - 1))
    runs = [r for r in runs if r[1] - r[0] + 1 >= 20]
    if runs:
        lens = [b - a + 1 for a, b in runs]
        print(f"共 {len(runs)} 段，中位 {np.median(lens):.0f} 日，最长 {max(lens)} 日")


if __name__ == "__main__":
    main()
