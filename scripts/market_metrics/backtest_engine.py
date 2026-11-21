"""市场指标 → 上证指数 规律回测引擎。

设计原则（与 ERP 那次不同，这里是通用版）：
  - 引擎只产出「统计事实」，不产出文字结论；每个指标的语义（方向、目标、
    事件定义、可比起点）必须由 SPECS 里的人工配置声明。
  - 主口径 = 与产品页一致的 5 年滚动分位（窗口 1250、最少 250 样本）；
    对存在长期漂移的指标（成交额、行业集中度）额外给「去趋势 z」口径做稳健性。
  - 一年期前瞻在 5000 个日观测上高度重叠，真实独立样本只有 20 段左右，
    因此相关系数一律附块 bootstrap（block=250）95% 区间，单看 p 值会误判。

用法（容器内）：
    docker cp scripts/market_metrics/backtest_engine.py tsp:/tmp/bt.py
    docker exec tsp /app/.venv/bin/python /tmp/bt.py ind_conc5
    docker exec tsp /app/.venv/bin/python /tmp/bt.py ma250_dev amount_yi
环境变量：
    MM_PARQUET  数据文件路径，默认 /app/data/market_metrics/market_metrics.parquet
    BT_BOOT     bootstrap 次数，默认 1000
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

PARQUET = os.environ.get("MM_PARQUET", "/app/data/market_metrics/market_metrics.parquet")
WIN, MINW = 1250, 250          # 与 backend/app/services/market_metrics.py 一致
ATTRIB_WIN = 250               # 块 bootstrap 块长，约等于一年交易日

# ---------------------------------------------------------------- 指标语义配置
# direction:  +1 = 数值越高越「热」；-1 = 数值越高越「冷/便宜」
# drift:      True 表示存在长期水平漂移，需要去趋势 z 口径并列
# note:       语义提醒，会打印在报告头
SPECS: dict[str, dict] = {
    "ind_conc5": {
        "name": "前5行业成交占比",
        "direction": +1,
        "drift": True,
        "event_hi": 90,
        "event_lo": 10,
        "note": "越高=成交额越集中在少数行业(抱团/主线明确)，低=资金分散(无主线/普跌)",
    },
    "ma250_dev": {
        "name": "距MA250偏离",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "越高=指数越高于年线(强势/超买)，低=越低于年线(弱势/超跌)",
    },
    "amount_yi": {
        "name": "全A成交额",
        "direction": +1,
        "drift": True,
        "event_hi": 90,
        "event_lo": 10,
        "note": "越高=量能越热；绝对水平20年增长约200倍，只能用分位/z，不能用绝对值",
    },
    "dd250": {
        "name": "距250日高点回撤",
        "direction": -1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "数值为负，越深(越负)=回撤越大=热度越高(便宜)；0=接近新高",
    },
    "seal_rate": {
        "name": "封板率",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "涨停未开板占比，越高=承接越强=情绪越热",
    },
    "avg_turnover": {
        "name": "个股平均成交额",
        "direction": +1,
        "drift": True,
        "event_hi": 90,
        "event_lo": 10,
        "note": "单票平均成交额，随市场扩容长期上行，必须看分位/z",
    },
    "ma60_dev": {
        "name": "距MA60偏离",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "越高=短期越偏离季线(超买)，低=越低于季线(超跌)；与MA250偏离同源但更快",
    },
    "limit_down": {
        "name": "跌停家数",
        "direction": -1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "跌停越多=恐慌越重=热度越低(冷)；热度高=几乎没有跌停的平静/亢奋状态",
    },
    "max_consecutive": {
        "name": "连板高度",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "最高连板数，越高=接力情绪越强；离散小整数，分位含义为『历史上少有的高度』",
    },
    "vol60": {
        "name": "60日年化波动",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "越高=波动越大(恐慌或亢奋)，低=低波平静",
    },
    "amount_ma20_ratio": {
        "name": "量能放大倍数",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "成交额/20日均值，比值型已自除长期漂移，可直接用分位",
    },
    "etf_ratio20": {
        "name": "ETF量能倍数",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "核心ETF成交额/20日均值，越高=ETF端放量",
    },
    "etf_breadth": {
        "name": "ETF放量广度",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "放量ETF占比，越高=越多ETF同步放量(资金一致性)",
    },
    "score": {
        "name": "情绪综合分",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "0-100 综合情绪分，越高=越热；合成指标，与分项重复，需注意多重共线",
    },
    "limit_up": {
        "name": "涨停家数",
        "direction": +1,
        "drift": True,
        "event_hi": 90,
        "event_lo": 10,
        "note": "当日涨停家数；随上市公司数量增长存在长期漂移，分位口径优于绝对值",
    },
    "up_ratio": {
        "name": "涨跌家数比",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "上涨家数/下跌家数，越高=普涨；极端高值常出现在单日反弹",
    },
    "above_ma20_pct": {
        "name": "站上MA20占比",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "收盘站上20日均线的个股占比，越高=趋势广度越好",
    },
    "vol20": {
        "name": "20日年化波动",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "note": "越高=短期波动越大；与vol60同源，注意不要重复计入",
    },
    # ── 无冷热方向（产品 heat=0）：水平值没有「越高越热」语义，统一改用 20 日变化口径 ──
    "div_growth": {
        "name": "红利/成长",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "mode": "chg20",
        "note": "中证红利÷创业板指；分档为20日变化，升高=红利相对走强加速，不代表冷热",
    },
    "large_small": {
        "name": "大盘/小盘",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "mode": "chg20",
        "note": "沪深300÷中证1000；分档为20日变化，升高=大盘相对走强加速",
    },
    "value_growth": {
        "name": "价值/成长",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "mode": "chg20",
        "note": "全指价值÷全指成长；分档为20日变化，升高=价值相对走强加速",
    },
    "etf_amount_yi": {
        "name": "核心ETF成交额",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "mode": "chg20",
        "note": "20只核心ETF成交额合计；规模逐年扩张，水平不可比，用20日变化",
    },
    "etf_net_sub_yi": {
        "name": "沪市核心ETF净申购",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "mode": "chg20",
        "note": "可正可负；分档为20日变化，升高=净申购改善，不代表冷热",
    },
    "etf_net_sub_5d": {
        "name": "沪市核心ETF净申购5日",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "mode": "chg20",
        "note": "5日累计净申购；分档为20日变化，升高=资金流入加速",
    },
    "ind_dispersion": {
        "name": "行业涨跌离散度",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "mode": "chg20",
        "note": "行业涨跌分化程度；分档为20日变化，升高=分化加剧",
    },
    "ind_switch_20": {
        "name": "20日领涨切换次数",
        "direction": +1,
        "drift": False,
        "event_hi": 90,
        "event_lo": 10,
        "source": "ind_top1_switch",
        "transform": "roll20sum",
        "note": "由 ind_top1_switch 20日累计派生；次数本身可比（0~20），用水平分位，越高=轮动越快",
    },
}


# ---------------------------------------------------------------- 基础计算
def rolling_pct(v: np.ndarray) -> np.ndarray:
    """过去 WIN 日内 <= 当前值的占比(%)，与产品页 heat 分位同口径。"""
    n = len(v)
    out = np.full(n, np.nan)
    for i in range(n):
        if np.isnan(v[i]):
            continue
        w = v[max(0, i - WIN + 1): i + 1]
        w = w[~np.isnan(w)]
        if len(w) >= MINW:
            out[i] = (w <= v[i]).mean() * 100
    return out


def rolling_z(v: np.ndarray) -> np.ndarray:
    """5 年滚动 z 值：剔除长期水平漂移后的相对高低。"""
    s = pd.Series(v, dtype="float64")
    m = s.rolling(WIN, min_periods=MINW).mean()
    sd = s.rolling(WIN, min_periods=MINW).std()
    return ((s - m) / sd).to_numpy()


def forward(px: np.ndarray, h: int) -> np.ndarray:
    f = np.full(len(px), np.nan)
    f[: len(px) - h] = px[h:] / px[: len(px) - h] - 1
    return f


def fwd_maxdd(px: np.ndarray, h: int = 250) -> np.ndarray:
    """未来 h 日内相对起点的最大回撤（负数）。"""
    n = len(px)
    out = np.full(n, np.nan)
    for i in range(n - h):
        seg = px[i: i + h + 1]
        out[i] = seg.min() / px[i] - 1
    return out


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


def spearman(x: np.ndarray, y: np.ndarray) -> float:
    s = pd.Series(x).corr(pd.Series(y), method="spearman")
    return float("nan") if pd.isna(s) else float(s)


def block_bootstrap_corr(x: np.ndarray, y: np.ndarray, block: int = ATTRIB_WIN,
                         b: int = 1000, seed: int = 7) -> tuple[float, float]:
    """按块重采样，返回 95% 置信区间；块内保留重叠结构，块间近似独立。"""
    rng = np.random.default_rng(seed)
    n = len(x)
    nb = int(np.ceil(n / block))
    vals = np.empty(b)
    for k in range(b):
        starts = rng.integers(0, n - block + 1, size=nb)
        idx = np.concatenate([np.arange(s, s + block) for s in starts])[:n]
        vals[k] = spearman(x[idx], y[idx])
    return float(np.nanpercentile(vals, 2.5)), float(np.nanpercentile(vals, 97.5))


# ---------------------------------------------------------------- 报表片段
def band_table(df: pd.DataFrame, col: str, bands=((0, 20), (20, 40), (40, 60),
                                                  (60, 80), (80, 101))) -> str:
    lines = [f"{'档位':<10}{'天数':>6}{'60日(均/胜)':>16}{'250日(均/胜)':>18}{'250日最大回撤中位':>18}"]
    for lo, hi in bands:
        m = (df[col] >= lo) & (df[col] < hi)
        n = int(m.sum())
        if not n:
            continue
        row = f"{lo}-{min(hi,100):<7}{n:>6}"
        for h in (60, 250):
            s = df.loc[m, f"fwd{h}"].dropna()
            row += f"{s.mean()*100:>+8.1f}%/{('%.0f%%' % ((s>0).mean()*100)):>6}" if len(s) else f"{'-':>16}"
        s = df.loc[m, "fdd250"].dropna()
        row += f"{s.median()*100:>14.1f}%" if len(s) else f"{'-':>18}"
        lines.append(row)
    return "\n".join(lines)


def z_band_table(df: pd.DataFrame, col: str) -> str:
    bands = ((-np.inf, -1), (-1, -0.5), (-0.5, 0.5), (0.5, 1), (1, np.inf))
    lines = [f"{'z档':<10}{'天数':>6}{'60日(均/胜)':>16}{'250日(均/胜)':>18}"]
    for lo, hi in bands:
        m = (df[col] > lo) & (df[col] <= hi)
        n = int(m.sum())
        label = f"({lo:+.1f},{hi:+.1f}]" if lo > -99 else f"≤{hi:+.1f}"
        if not n:
            continue
        row = f"{label:<12}{n:>6}"
        for h in (60, 250):
            s = df.loc[m, f"fwd{h}"].dropna()
            row += f"{s.mean()*100:>+8.1f}%/{('%.0f%%' % ((s>0).mean()*100)):>6}" if len(s) else f"{'-':>16}"
        lines.append(row)
    return "\n".join(lines)


def event_study(df: pd.DataFrame, cond: pd.Series, label: str, gap: int = 120) -> str:
    idx = np.flatnonzero(cond.fillna(False).to_numpy())
    ev: list[int] = []
    for i in idx:
        if not ev or i - ev[-1] >= gap:
            ev.append(int(i))
    if not ev:
        return f"{label}: 无事件"
    lines = [f"{label}: {len(ev)} 次（连续段取首日，间隔≥{gap}日）",
             f"{'日期':<12}{'数值':>8}{'分位':>7}{'+20':>8}{'+60':>8}{'+120':>8}{'+250':>9}"]
    for i in ev:
        r = df.iloc[i]
        vals = []
        for h in (20, 60, 120, 250):
            f = r.get(f"fwd{h}")
            vals.append(f"{f:+.1%}" if pd.notna(f) else "-")
        lines.append(f"{str(r.date)[:10]:<12}{r['_v']:>8.3f}{r['_pct']:>6.0f}%"
                     + "".join(f"{v:>8}" for v in vals))
    return "\n".join(lines)


def runs_summary(cond: pd.Series, min_len: int = 20) -> str:
    mask = cond.fillna(False).to_numpy()
    runs, s0 = [], None
    for i, v in enumerate(mask):
        if v and s0 is None:
            s0 = i
        elif not v and s0 is not None:
            runs.append((s0, i - 1)); s0 = None
    if s0 is not None:
        runs.append((s0, len(mask) - 1))
    runs = [r for r in runs if r[1] - r[0] + 1 >= min_len]
    if not runs:
        return f"无长度≥{min_len}日的连续段"
    lens = [b - a + 1 for a, b in runs]
    return f"{len(runs)} 段（≥{min_len}日），中位 {np.median(lens):.0f} 日，最长 {max(lens)} 日"


# ---------------------------------------------------------------- 主流程
def study(key: str) -> pd.DataFrame:
    spec = SPECS[key]
    df = pd.read_parquet(PARQUET)
    df = df.sort_values("date").reset_index(drop=True)
    df["date"] = pd.to_datetime(df["date"])
    px = df["sh_close"].to_numpy(dtype="float64")
    src = spec.get("source", key)
    v = df[src].to_numpy(dtype="float64")
    if spec.get("transform") == "roll20sum":
        # 部分指标未落盘，需由原子列派生（如 ind_switch_20 = ind_top1_switch 的 20 日累计）
        v = pd.Series(v, dtype="float64").fillna(0).rolling(20).sum().to_numpy(dtype="float64")
    mode = spec.get("mode")
    if mode == "chg20":
        # 无「冷热方向」的指标（风格比值、资金流、行业结构）改用 20 日变化做信号：
        # 分档含义变为「20 日变化在过去 5 年中的相对位置」，衡量变化动能而非水平冷热
        v = pd.Series(v, dtype="float64").diff(20).to_numpy(dtype="float64")
    df["_v"] = v
    df["_pct"] = rolling_pct(v)
    dirn = spec["direction"]
    df["_heat"] = df["_pct"] if dirn > 0 else 100 - df["_pct"]
    df["_z"] = rolling_z(v)
    df["_zheat"] = df["_z"] if dirn > 0 else -df["_z"]
    for h in (20, 60, 120, 250):
        df[f"fwd{h}"] = forward(px, h)
    df["fdd250"] = fwd_maxdd(px, 250)

    valid = df[df["_pct"].notna()]
    first = df[df[src].notna()]["date"].iloc[0]
    last = df.iloc[-1]
    tag = "（20日变化口径）" if mode == "chg20" else ""
    print(f"\n{'='*78}\n{spec['name']} ({key})  方向 {dirn:+d}{tag}  {spec['note']}")
    print(f"{'='*78}")
    print(f"样本 {df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}，{len(df)} 行；"
          f"{src} 非空 {int(df[src].notna().sum())} 行，起始 {first.date()}；"
          f"分位可算 {len(valid)} 行")
    print(f"当前 {last.date.date()}  值 {last['_v']:.4f}  5年分位 {last['_pct']:.0f}%  "
          f"热度 {last['_heat']:.0f}%  z {last['_z']:+.2f}")

    print("\n[1] 主口径：5 年滚动分位（热度越高=档位越高）")
    print(band_table(valid, "_heat"))

    print("\n[2] 稳健性：去趋势 z 分档（z 已剔除长期水平漂移）")
    zv = df[df["_z"].notna()]
    print(z_band_table(zv, "_zheat"))

    print("\n[3] 极值事件")
    print(event_study(df, df["_heat"] >= spec.get("event_hi", 90), f"热度≥{spec.get('event_hi',90)}"))
    print()
    print(event_study(df, df["_heat"] <= spec.get("event_lo", 10), f"热度≤{spec.get('event_lo',10)}"))

    print("\n[4] ZigZag(30%) 牛顶/熊底当日读数")
    print(f"{'类型':<6}{'日期':<12}{'上证':>9}{'数值':>9}{'分位':>7}{'热度':>7}")
    for idx, kind in zigzag(px, 0.30):
        r = df.iloc[idx]
        raw = r[spec.get("source", key)]
        print(f"{'牛顶' if kind=='peak' else '熊底':<6}{str(r.date)[:10]:<12}{r.sh_close:>9.1f}"
              f"{(raw if pd.notna(raw) else float('nan')):>9.3f}"
              f"{(r['_pct'] if pd.notna(r['_pct']) else -1):>7.0f}"
              f"{(r['_heat'] if pd.notna(r['_heat']) else -1):>7.0f}")

    print("\n[5] 相关性 + 块 bootstrap 95% 区间（block=250）")
    for h in (20, 60, 250):
        sub = df[["_heat", f"fwd{h}"]].dropna()
        x, y = sub["_heat"].to_numpy(), sub[f"fwd{h}"].to_numpy()
        lo, hi = block_bootstrap_corr(x, y, b=int(os.environ.get("BT_BOOT", 1000)))
        print(f"  heat vs fwd{h:<4} n={len(x):>5}  ρ={spearman(x,y):+.3f}  95%CI [{lo:+.3f}, {hi:+.3f}]")

    print("\n[6] 双窗口：全样本 vs 2010-06 起（剔除 2007/2008 主导）")
    for label, start in (("全样本", None), ("2010-06起", "2010-06-01")):
        sub = df if start is None else df[df.date >= start]
        sub = sub[["_heat", "fwd250"]].dropna()
        x, y = sub["_heat"].to_numpy(), sub["fwd250"].to_numpy()
        hot = sub[sub["_heat"] >= 80]["fwd250"]
        cold = sub[sub["_heat"] <= 20]["fwd250"]
        print(f"  {label:<10} n={len(sub):>5}  ρ(fwd250)={spearman(x,y):+.3f}  "
              f"过热档胜率 {(hot>0).mean()*100 if len(hot) else float('nan'):.0f}% ({len(hot)})  "
              f"过冷档胜率 {(cold>0).mean()*100 if len(cold) else float('nan'):.0f}% ({len(cold)})")

    print("\n[7] 连续段")
    print(f"  热度≥80：{runs_summary(df['_heat'] >= 80)}")
    print(f"  热度≤20：{runs_summary(df['_heat'] <= 20)}")

    return df


def main() -> None:
    keys = sys.argv[1:] or ["ind_conc5"]
    for k in keys:
        if k not in SPECS:
            print(f"未配置语义的指标: {k}（先补 SPECS 再跑）")
            continue
        study(k)


if __name__ == "__main__":
    main()
