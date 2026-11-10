"""突破后回踩不破 — 放量突破60日新高后, 回踩缩量且不破前高支撑"""

import numpy as np

from app.backtest.matrix import (
    MarketDataMatrix,
    SignalMatrix,
    make_signal_matrix,
    matrix_feature,
)
from app.backtest.matrix import (
    valid_shift as shift,
)

META = {
    "id": "custom_breakout_pullback",
    "name": "突破后回踩不破",
    "description": "放量突破前60日高点后, 回调缩量且不跌破原压力位(回踩确认, 胜率高于直接追突破)",
    "tags": ["突破", "回踩", "确认"],
    "asset_types": ["stock", "etf"],
    "timeframes": ["1d"],
    "params": [
        {
            "id": "break_vol_ratio",
            "label": "突破日最低量比",
            "type": "float",
            "default": 1.5,
            "min": 1.0,
            "max": 4.0,
            "step": 0.1,
        },
        {
            "id": "pullback_vol_ratio_max",
            "label": "回踩日最大量比",
            "type": "float",
            "default": 1.2,
            "min": 0.5,
            "max": 3.0,
            "step": 0.1,
        },
        {
            "id": "support_tol",
            "label": "支撑容忍度(不破前高比例)",
            "type": "float",
            "default": 0.03,
            "min": 0.0,
            "max": 0.1,
            "step": 0.01,
        },
        {
            "id": "lookback_days",
            "label": "回踩检测窗口(天)",
            "type": "int",
            "default": 5,
            "min": 2,
            "max": 10,
            "step": 1,
        },
    ],
    "scoring": {"momentum_20d": 0.4, "vol_ratio_5d": 0.3, "change_pct": 0.3},
    "order_by": "score",
    "descending": True,
    "limit": 100,
}

EXECUTION_BACKEND = "matrix_native"
ENTRY_SIGNALS = ["signal_breakout_pullback"]
EXIT_SIGNALS = ["signal_exit_break_support"]
STOP_LOSS = -0.06
MAX_HOLD_DAYS = 10


class BreakoutPullbackMatrixStrategy:
    def required_fields(self) -> frozenset[str]:
        return frozenset({"close", "volume"})

    def required_warmup_bars(self, params: dict) -> int:
        del params
        return 70

    def compute_signals(self, market: MarketDataMatrix, params: dict) -> SignalMatrix:
        close = market.close
        high_60d = matrix_feature(market, "high_60d")
        prior_high = shift(high_60d, 1)  # 昨日及以前的60日高点 = 压力位/前高
        break_vol = float(params.get("break_vol_ratio", 1.5))
        pullback_vol = float(params.get("pullback_vol_ratio_max", 1.2))
        tol = float(params.get("support_tol", 0.03))
        window = int(params.get("lookback_days", 5))

        # 放量突破日: 收盘突破前60日高点且量比达标
        breakout_day = (
            np.isfinite(prior_high)
            & (close > prior_high)
            & (matrix_feature(market, "vol_ratio_5d") >= break_vol)
        )
        # 近 window 日内出现过放量突破
        recent_breakout = breakout_day.astype(np.float32)
        for k in range(1, window + 1):
            recent_breakout += shift(breakout_day, k).astype(np.float32)
        recent_breakout = recent_breakout > 0.0

        # 回踩日: 未跌破前高*(1-tol), 缩量, 且未再创新高
        pullback = (
            np.isfinite(prior_high)
            & (close >= prior_high * (1.0 - tol))
            & (close < prior_high)
            & (matrix_feature(market, "vol_ratio_5d") <= pullback_vol)
        )
        entry = recent_breakout & pullback

        # 退出: 跌破前高支撑位(前高*0.93)
        support_exit = np.isfinite(prior_high) & (close < prior_high * 0.93)
        return make_signal_matrix(
            market.shape,
            entry=entry.astype(np.uint8),
            exit=support_exit.astype(np.uint8),
            entry_signal_code=np.where(entry, 0, -1).astype(np.int16),
            exit_signal_code=np.where(support_exit, 0, -1).astype(np.int16),
            entry_signal_ids=("signal_breakout_pullback",),
            exit_signal_ids=("signal_exit_break_support",),
        )


MATRIX_STRATEGY = BreakoutPullbackMatrixStrategy()
