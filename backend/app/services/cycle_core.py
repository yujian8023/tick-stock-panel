"""周期六阶段打分 — 数值核心。

页面(services/cycle_stage.py, polars)与策略(strategy/builtin/cycle_launch.py, numpy)
共用本模块的阈值、权重、门控与置信度参数, 保证「页面显示的阶段」与「策略判定的阶段」
不会各说各话。公式结构两处各自实现(一边 polars 表达式, 一边 numpy), 参数单源,
由 scripts/cycle_parity_check.py 抽样对账。

阶段定义见 /Users/yujian/Downloads/个股周期分析.md 一期口径:
1 酝酿 2 启动 3 主升 4 狂热 5 退潮 6 磨底, 各 100 分权重。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

STAGE_NAMES: dict[int, str] = {
    1: "酝酿期",
    2: "启动期",
    3: "主升期",
    4: "狂热期",
    5: "退潮期",
    6: "磨底期",
}

# ── 阈值 ────────────────────────────────────────────────────────────
TH = {
    # 酝酿
    "pos_low": 0.25,
    "pos_gate": 0.35,
    "slope_gate": -0.02,
    "to_low": 0.35,
    "atr_low": 0.04,
    "slope_flat": -0.01,
    # 启动
    "vr_mid": 1.5,
    "vr_gate": 1.2,
    "pos_band_lo": 0.15,
    "pos_band_hi": 0.75,
    "short_up_cap": 1.20,
    # 主升
    "pos_mid": 0.5,
    "ret20_strong": 0.05,
    # 狂热
    "pos_hot": 0.85,
    "to_hot": 0.85,
    "vr_hot": 2.0,
    "ret5_stall": 0.02,
    "vr_stall": 1.5,
    # 退潮
    "slope_down": -0.01,
    "dd_hi": -0.15,
    "dd_lo": -0.55,
    "vr_ebb": 1.3,
    "ret5_drop": -0.05,
    # 磨底
    "pos_bottom": 0.12,
    "atr_bottom": 0.025,
    "to_bottom": 0.15,
    "rng_bottom": 0.12,
}

# ── 权重(每阶段满分 100) ───────────────────────────────────────────
W = {
    1: dict(pos_low=30, below_ma120=15, to_low=20, atr_low=15, slope_flat=10, not_low20=10),
    2: dict(above_box=25, vol=25, above_ma20=15, slope_up=15, pos_band=10, no_short_up=10),
    3: dict(align=30, above_ma20=15, slope_up=15, pos_mid=15, ret20=10, not_rebound_cap=15),
    4: dict(pos_hot=25, to_hot=25, vr_hot=15, stall=15, macd_div=20),
    5: dict(below_ma20=20, slope_down=20, low20=15, rebound_cap=15, dd=15, vol_drop=15),
    6: dict(pos_bottom=25, atr_bottom=20, to_bottom=20, rng_bottom=20, not_low20=15),
}

# ── 必要条件门控: 缺核心前提时的折算系数 ───────────────────────────
GATE = {1: 0.35, 2: 0.45, 3: 0.55, 4: 0.40, 5: 0.45}

# ── 置信度 ─────────────────────────────────────────────────────────
CONF = {"low_score": 60, "low_gap": 12, "mid_score": 75, "mid_gap": 20}

# ── 参数默认值(空值填充口径, 与页面一致) ──────────────────────────
FILL = {
    "pos250": 0.0, "dd250": -1.0, "turnover_rank60": 0.5, "vol_ratio20": 1.0,
    "range60": 1.0, "atr_pct": 0.05, "ret5": 0.0, "ret20": 0.0, "slope20": 0.0,
}

SMOOTH = 3


def _df(a: np.ndarray) -> pd.DataFrame:
    return pd.DataFrame(a)


def _nan(a: np.ndarray, default: float) -> np.ndarray:
    return np.where(np.isfinite(a), a, default).astype(np.float64)


def _b(mask: np.ndarray) -> np.ndarray:
    """布尔/含 NaN 的掩码 → 0/1 浮点(NaN 视为未命中)。"""
    return np.where(mask.astype(bool) & ~np.isnan(np.asarray(mask, dtype=np.float64)), 1.0, 0.0)


def compute_features(
    close: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    volume: np.ndarray,
    turnover_rate: np.ndarray,
    atr_pct: np.ndarray,
    macd_hist: np.ndarray,
) -> dict[str, np.ndarray]:
    """(T, S) 数组 → 周期特征。滚动口径与 polars 版本逐一对应。"""
    c, h, l, v = _df(close), _df(high), _df(low), _df(volume)
    to, atr, macd = _df(turnover_rate), _df(atr_pct), _df(macd_hist)

    ma20 = c.rolling(20).mean()
    ma60 = c.rolling(60).mean()
    ma120 = c.rolling(120).mean()

    min250 = c.rolling(250).min()
    max250 = c.rolling(250).max()
    # 前 60 日箱体上沿(不含当日), 避免自我实现
    box_high_60 = c.rolling(60).max().shift(1)

    vol_ma20 = v.rolling(20).mean()
    q80 = to.rolling(60).quantile(0.8)
    q20 = to.rolling(60).quantile(0.2)

    min20 = c.rolling(20).min()
    max20 = c.rolling(20).max()
    max60 = c.rolling(60).max()
    min60 = c.rolling(60).min()

    span = (q80 - q20)
    # 分母塌陷(窗口内换手几乎不变)时退回 0.5, 结果夹在 [0,1]
    to_rank = ((to - q20) / span).where(span.abs() >= 1e-6, 0.5).clip(0.0, 1.0)

    f: dict[str, np.ndarray] = {
        "close": c.to_numpy(),
        "high": h.to_numpy(),
        "low": l.to_numpy(),
        "ma20": ma20.to_numpy(),
        "ma60": ma60.to_numpy(),
        "ma120": ma120.to_numpy(),
        "max250": max250.to_numpy(),
        "pos250": ((c - min250) / (max250 - min250 + 1e-9)).to_numpy(),
        "dd250": (c / max250 - 1.0).to_numpy(),
        "box_high_60": box_high_60.to_numpy(),
        "vol_ratio20": (v / vol_ma20).to_numpy(),
        "turnover_rank60": to_rank.to_numpy(),
        "atr_pct": atr.to_numpy(),
        "slope20": (ma20 / ma20.shift(5) - 1.0).to_numpy(),
        "ret5": (c / c.shift(5) - 1.0).to_numpy(),
        "ret20": (c / c.shift(20) - 1.0).to_numpy(),
        "range60": ((max60 - min60) / c).to_numpy(),
        "is_low20": (l == min20).to_numpy(),
        "is_high20": (c == max20).to_numpy(),
        "below_ma20": (c < ma20).to_numpy(),
        "rebound_cap_ma20": (h.rolling(5).max() < ma20).to_numpy(),
        "macd_hist": macd.to_numpy(),
        "macd_hist_prev": macd.shift(1).to_numpy(),
    }
    return f


def score_stages(f: dict[str, np.ndarray]) -> dict[int, np.ndarray]:
    """六阶段原始分数(0-100, 已含门控, 未平滑)。"""
    pos = _nan(f["pos250"], FILL["pos250"])
    dd = _nan(f["dd250"], FILL["dd250"])
    to_r = _nan(f["turnover_rank60"], FILL["turnover_rank60"])
    vr = _nan(f["vol_ratio20"], FILL["vol_ratio20"])
    slope20 = _nan(f["slope20"], FILL["slope20"])
    rng60 = _nan(f["range60"], FILL["range60"])
    atr = _nan(f["atr_pct"], FILL["atr_pct"])
    ret5 = _nan(f["ret5"], FILL["ret5"])
    ret20 = _nan(f["ret20"], FILL["ret20"])

    close, ma20, ma60, ma120 = f["close"], f["ma20"], f["ma60"], f["ma120"]

    b_below20 = _b(f["below_ma20"])
    b_low20 = _b(f["is_low20"])
    b_high20 = _b(f["is_high20"])
    b_rebound_cap = _b(f["rebound_cap_ma20"])
    b_above120 = _b(close > ma120)
    b_above_box = _b(close > f["box_high_60"])
    b_align = _b((ma20 > ma60) & (ma60 > ma120))
    b_macd_down = _b(f["macd_hist"] < f["macd_hist_prev"])
    b_no_short_up = _b(close / ma120 < TH["short_up_cap"])

    w1, w2, w3, w4, w5, w6 = W[1], W[2], W[3], W[4], W[5], W[6]

    # 1 酝酿期: 低位 + 缩量 + 跌势趋缓
    s1 = (_b(pos < TH["pos_low"]) * w1["pos_low"]
          + (1 - b_above120) * w1["below_ma120"]
          + _b(to_r < TH["to_low"]) * w1["to_low"]
          + _b(atr < TH["atr_low"]) * w1["atr_low"]
          + _b(slope20 > TH["slope_flat"]) * w1["slope_flat"]
          + (1 - b_low20) * w1["not_low20"])

    # 2 启动期: 放量突破箱体 + 站上均线 + 均线拐头
    s2 = (b_above_box * w2["above_box"]
          + _b(vr >= TH["vr_mid"]) * w2["vol"]
          + (1 - b_below20) * w2["above_ma20"]
          + _b(slope20 > 0) * w2["slope_up"]
          + _b((pos >= TH["pos_band_lo"]) & (pos <= TH["pos_band_hi"])) * w2["pos_band"]
          + b_no_short_up * w2["no_short_up"])

    # 3 主升期: 多头排列 + 沿 MA20 上行 + 回踩不破
    s3 = (b_align * w3["align"]
          + (1 - b_below20) * w3["above_ma20"]
          + _b(slope20 > 0) * w3["slope_up"]
          + _b(pos > TH["pos_mid"]) * w3["pos_mid"]
          + _b(ret20 > TH["ret20_strong"]) * w3["ret20"]
          + (1 - b_rebound_cap) * w3["not_rebound_cap"])

    # 4 狂热期: 极高分位 + 极高换手 + 放量滞涨/动能背离
    s4 = (_b(pos > TH["pos_hot"]) * w4["pos_hot"]
          + _b(to_r > TH["to_hot"]) * w4["to_hot"]
          + _b(vr > TH["vr_hot"]) * w4["vr_hot"]
          + _b((ret5 < TH["ret5_stall"]) & (vr > TH["vr_stall"])) * w4["stall"]
          + _b((b_macd_down > 0.5) & (b_high20 > 0.5)) * w4["macd_div"])

    # 5 退潮期: 跌破 MA20 + 均线拐头 + 创新低 + 反弹受压 + 高位回落
    s5 = (b_below20 * w5["below_ma20"]
          + _b(slope20 < TH["slope_down"]) * w5["slope_down"]
          + b_low20 * w5["low20"]
          + b_rebound_cap * w5["rebound_cap"]
          + _b((dd < TH["dd_hi"]) & (dd > TH["dd_lo"])) * w5["dd"]
          + _b((vr > TH["vr_ebb"]) & (ret5 < TH["ret5_drop"])) * w5["vol_drop"])

    # 6 磨底期: 极低位 + 极低波动 + 极低换手 + 长期横盘
    s6 = (_b(pos < TH["pos_bottom"]) * w6["pos_bottom"]
          + _b(atr < TH["atr_bottom"]) * w6["atr_bottom"]
          + _b(to_r < TH["to_bottom"]) * w6["to_bottom"]
          + _b(rng60 < TH["rng_bottom"]) * w6["rng_bottom"]
          + (1 - b_low20) * w6["not_low20"])

    # 必要条件门控
    s1 = s1 * np.where((pos < TH["pos_gate"]) & (slope20 > TH["slope_gate"]), 1.0, GATE[1])
    s2 = s2 * np.where((b_above_box > 0.5) & (vr >= TH["vr_gate"]), 1.0, GATE[2])
    s4 = s4 * np.where(pos > TH["pos_hot"], 1.0, GATE[4])
    s5 = s5 * np.where(b_below20 > 0.5, 1.0, GATE[5])
    s3 = s3 * np.where(b_align > 0.5, 1.0, GATE[3])

    raw = {1: s1, 2: s2, 3: s3, 4: s4, 5: s5, 6: s6}
    return {k: v / 100.0 * 100.0 for k, v in raw.items()}


def smooth_scores(scores: dict[int, np.ndarray]) -> dict[int, np.ndarray]:
    """3 日均值平滑(不足窗口保留原值) — 周期是中期概念, 单日噪声不应翻转标签。"""
    out = {}
    for k, s in scores.items():
        r = pd.DataFrame(s).rolling(SMOOTH).mean().to_numpy()
        out[k] = np.where(np.isfinite(r), r, s)
    return out


TIE_BREAK = "min_stage_id"
"""并列同分时的取舍规则(单源): 取阶段号更小的那个。

即同分时优先更早阶段(酝酿/启动)。页面侧(cycle_stage.py)用 polars `list.arg_max()`,
实测其并列行为是「返回首个最大值的索引」, 与本函数的 stable argsort 同向;
由 scripts/cycle_parity_check.py 抽样对账守护, 不得单边修改。
"""


def pick_stage(scores: dict[int, np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """取最高分阶段 → (stage_id, 最高分, 与次高分差距)。无数据位置返回 0。

    并列同分按 TIE_BREAK 规则取阶段号更小者(见模块常量), 与页面侧口径一致。
    """
    keys = sorted(scores)
    # 与页面侧一致: 先统一到 0.1 分展示精度, 再比大小, 消除 1e-13 级浮点分叉
    stack = np.round(np.stack([scores[k] for k in keys], axis=0), 1)  # (6, T, S)
    # stable argsort: 同分时保持原顺序 → 取首个最大值, 即阶段号最小(见 TIE_BREAK)
    order = np.argsort(-stack, axis=0, kind="stable")
    top = order[0]
    best = np.take_along_axis(stack, top[None], axis=0)[0]
    second = np.take_along_axis(stack, order[1][None], axis=0)[0]
    stage = np.array(keys)[top].astype(np.int16)
    gap = best - second

    valid = np.isfinite(scores[1])
    valid &= np.all(np.isfinite(stack), axis=0)
    stage = np.where(valid, stage, 0)
    best = np.where(valid, best, np.nan)
    gap = np.where(valid, gap, np.nan)
    return stage, np.round(best, 1), np.round(gap, 1)


def confidence(stage_score: np.ndarray, stage_gap: np.ndarray, stage: np.ndarray) -> np.ndarray:
    """置信度分级(高/中/低)。低置信在前端显示为「阶段·过渡」。"""
    out = np.full(stage.shape, "高", dtype=object)
    low = (stage_score < CONF["low_score"]) | (stage_gap < CONF["low_gap"])
    mid = (~low) & ((stage_score < CONF["mid_score"]) | (stage_gap < CONF["mid_gap"]))
    out[mid] = "中"
    out[low] = "低"
    out[stage == 0] = ""
    return out


def evaluate(f: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """一步到位的阶段判定(策略侧入口)。"""
    scores = smooth_scores(score_stages(f))
    stage, stage_score, stage_gap = pick_stage(scores)
    conf = confidence(stage_score, stage_gap, stage)
    return {
        "stage": stage,
        "stage_score": stage_score,
        "stage_gap": stage_gap,
        "stage_conf": conf,
        **{f"s{k}": v for k, v in scores.items()},
    }
