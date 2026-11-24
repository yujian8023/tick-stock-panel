"""周期启动 — 「启动期首破 250 日高」的放量启动事件跟随。

信号口径:
  事件式启动 = 首次站上 250 日高位 + 量比≥2 + 收盘落在当日振幅上 1/3,
  默认只覆盖流通市值 ≥ 300 亿(与 /cycle 页面的推送门限一致)。
出场: 阶段转入退潮期 或 跌破 MA20; 硬止损 -6%, 最长持有 25 日。

注意: 本信号(首破新高启动)与 /cycle 页面的「突破信号」(主升/狂热 + 温和放量)
是两个不同的交易意图, 收益结构不同, 不应合并。本策略的独立分层收益数字暂不
在此展示 — 历史上出现过的 +5.97%/+0.93% 等口径已与长窗口复核(同层基准,
2015-2026)不可比, 详见 docs/cycle-long-window-review.md。

阶段判定与 /cycle 页面共用 services/cycle_core.py 的阈值、权重与并列取舍规则,
由 scripts/cycle_parity_check.py 抽样对账。
"""

import numpy as np

from app.backtest.matrix import (
    MarketDataMatrix,
    SignalMatrix,
    make_signal_matrix,
    matrix_feature,
)
from app.services.cycle_core import compute_features, evaluate

META = {
    "id": "cycle_launch",
    "name": "周期启动",
    "description": (
        "放量首破 250 日高位且收盘强势的启动事件 — "
        "默认只覆盖流通市值 ≥300 亿(与 /cycle 推送口径一致); "
        "跌破MA20或转入退潮离场; 阶段判定与 /cycle 页面共用同一套阈值与并列规则"
    ),
    "tags": ["周期", "启动", "量价", "中大盘"],
    "asset_types": ["stock"],
    "timeframes": ["1d"],
    "params": [
        {
            "id": "min_cap_yi",
            "label": "流通市值下限(亿元)",
            "type": "float",
            "default": 300.0,
            "min": 0.0,
            "max": 2000.0,
            "step": 10.0,
        },
        {
            "id": "vol_ratio_min",
            "label": "量比下限(vs 20日均量)",
            "type": "float",
            "default": 2.0,
            "min": 1.0,
            "max": 5.0,
            "step": 0.1,
        },
        {
            "id": "close_strength",
            "label": "收盘强度下限(当日振幅位置)",
            "type": "float",
            "default": 0.667,
            "min": 0.0,
            "max": 1.0,
            "step": 0.033,
        },
        {
            "id": "require_high250",
            "label": "要求首破 250 日高位",
            "type": "bool",
            "default": True,
        },
        {
            "id": "require_stage",
            "label": "要求处于启动期或主升期",
            "type": "bool",
            "default": False,
        },
        {
            "id": "use_market_filter",
            "label": "要求全市场等权指数在均线上方",
            "type": "bool",
            "default": True,
        },
        {
            "id": "market_ma",
            "label": "市场趋势均线(日)",
            "type": "int",
            "default": 20,
            "min": 5,
            "max": 120,
            "step": 5,
        },
        {
            "id": "exit_below_ma20",
            "label": "跌破 MA20 即离场",
            "type": "bool",
            "default": True,
        },
        {
            "id": "require_stage_conf",
            "label": "并要求阶段置信度高中(配合上一项)",
            "type": "bool",
            "default": False,
        },
    ],
    "scoring": {"momentum_20d": 0.4, "vol_ratio_10d": 0.3, "turnover_ratio_5d": 0.3},
    "order_by": "score",
    "descending": True,
    "limit": 50,
}

EXECUTION_BACKEND = "matrix_native"
ENTRY_SIGNALS = ["signal_cycle_launch"]
EXIT_SIGNALS = ["signal_cycle_ebb"]
STOP_LOSS = -0.12
MAX_HOLD_DAYS = 25


def _market_uptrend(market: MarketDataMatrix, window: int) -> np.ndarray:
    """全市场等权指数是否位于自身 window 日均线之上, 逐日给出 (T,) 布尔。"""
    close = market.close
    prev = np.empty_like(close)
    prev[0, :] = np.nan
    prev[1:, :] = close[:-1, :]
    valid = np.isfinite(close) & np.isfinite(prev) & (prev > 0)
    ret = np.where(valid, close / np.where(valid, prev, 1.0) - 1.0, np.nan)
    with np.errstate(all="ignore"):
        day = np.nanmean(ret, axis=1)
    day = np.where(np.isfinite(day), day, 0.0)
    index = np.cumprod(1.0 + day)
    w = max(int(window), 1)
    ma = np.full(index.shape[0], np.nan)
    cum = np.concatenate([[0.0], np.cumsum(index)])
    for i in range(w - 1, index.shape[0]):
        ma[i] = (cum[i + 1] - cum[i + 1 - w]) / w
    trend = index > ma
    trend[: w - 1] = False
    return trend


class CycleLaunchMatrixStrategy:
    def required_fields(self) -> frozenset[str]:
        return frozenset(
            {"close", "high", "low", "volume", "turnover_rate", "float_shares"}
        )

    def required_warmup_bars(self, params: dict) -> int:
        del params
        return 260

    def compute_signals(self, market: MarketDataMatrix, params: dict) -> SignalMatrix:
        close = market.close
        feats = compute_features(
            close=close,
            high=market.high,
            low=market.low,
            volume=market.volume,
            turnover_rate=market.field("turnover_rate"),
            atr_pct=matrix_feature(market, "atr_pct"),
            macd_hist=matrix_feature(market, "macd_hist"),
        )
        ev = evaluate(feats)
        stage = ev["stage"]
        conf = ev["stage_conf"]

        # 阶段默认只作可选过滤: 跨 9 年实测介入阶段门槛不提升超额, 但大幅减少信号
        if bool(params.get("require_stage", False)):
            stage_ok = np.isin(stage, (2, 3))
            if bool(params.get("require_stage_conf", False)):
                stage_ok &= np.isin(conf, ("高", "中"))
        else:
            stage_ok = np.ones(stage.shape, dtype=bool)

        # 量比与市值门槛
        vr = np.where(np.isfinite(feats["vol_ratio20"]), feats["vol_ratio20"], 0.0)
        vr_ok = vr >= float(params.get("vol_ratio_min", 2.0))

        cap_yi = close * market.field("float_shares") / 1e8
        cap_ok = np.where(np.isfinite(cap_yi), cap_yi, 0.0) >= float(
            params.get("min_cap_yi", 300.0)
        )

        # 首破 250 日高位(当日即区间最高, 前一日不是)
        if bool(params.get("require_high250", True)):
            at_high = close >= feats["max250"]
            prev = np.zeros_like(at_high)
            prev[1:] = at_high[:-1]
            first_high = at_high & ~prev
        else:
            first_high = np.ones_like(stage_ok)

        # 收盘落在当日振幅上 1/3
        pos_in_bar = matrix_feature(market, "close_position")
        strong_close = np.where(
            np.isfinite(pos_in_bar), pos_in_bar, 0.0
        ) >= float(params.get("close_strength", 0.667))

        entry = stage_ok & vr_ok & cap_ok & first_high & strong_close

        # 全市场等权指数的均线方向: 追高事件只在整体趋势向上时有效
        # (2025-2026 实测: 无过滤时中盘/小盘净值 -42%~-64%)
        if bool(params.get("use_market_filter", True)):
            entry &= _market_uptrend(market, int(params.get("market_ma", 20)))[:, None]

        # 出场: 转入退潮期, 或跌破 MA20
        ma20 = feats["ma20"]
        below_ma20 = np.where(np.isfinite(ma20), close < ma20, False)
        if bool(params.get("exit_below_ma20", True)):
            exit_ = (stage == 5) | below_ma20
        else:
            exit_ = stage == 5

        return make_signal_matrix(
            market.shape,
            entry=entry.astype(np.uint8),
            exit=exit_.astype(np.uint8),
            entry_signal_code=np.where(entry, 0, -1).astype(np.int16),
            exit_signal_code=np.where(exit_, 0, -1).astype(np.int16),
            entry_signal_ids=("signal_cycle_launch",),
            exit_signal_ids=("signal_cycle_ebb",),
        )


MATRIX_STRATEGY = CycleLaunchMatrixStrategy()
