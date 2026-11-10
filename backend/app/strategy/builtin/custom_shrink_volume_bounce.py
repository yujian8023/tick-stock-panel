"""缩量后反弹 — 成交量萎缩至前5日均量0.4倍以下(抛压枯竭)"""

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
    "id": "custom_shrink_volume_bounce",
    "name": "缩量后反弹",
    "description": "成交量萎缩至前5日均量的0.4倍以下(极致缩量、抛压枯竭), 少量买盘即可推动反弹",
    "tags": ["量价", "缩量", "反弹"],
    "asset_types": ["stock"],
    "timeframes": ["1d"],
    "params": [
        {
            "id": "shrink_max",
            "label": "最大量比(相对前5日均量)",
            "type": "float",
            "default": 0.4,
            "min": 0.2,
            "max": 0.7,
            "step": 0.05,
        },
        {
            "id": "min_change_pct",
            "label": "当日最低涨幅%",
            "type": "float",
            "default": -2.0,
            "min": -5.0,
            "max": 3.0,
            "step": 0.5,
        },
    ],
    "scoring": {"momentum_5d": 0.4, "vol_ratio_5d": 0.4, "change_pct": 0.2},
    "order_by": "score",
    "descending": True,
    "limit": 100,
}

EXECUTION_BACKEND = "matrix_native"
ENTRY_SIGNALS = ["signal_shrink_volume_bounce"]
EXIT_SIGNALS = ["signal_exit_bounce_over_ma5"]
STOP_LOSS = -0.05
MAX_HOLD_DAYS = 5


class ShrinkVolumeBounceMatrixStrategy:
    def required_fields(self) -> frozenset[str]:
        return frozenset({"close", "volume"})

    def required_warmup_bars(self, params: dict) -> int:
        del params
        return 40

    def compute_signals(self, market: MarketDataMatrix, params: dict) -> SignalMatrix:
        close = market.close
        shrink_max = float(params.get("shrink_max", 0.4))
        min_change = float(params.get("min_change_pct", -2.0)) / 100.0
        entry = matrix_feature(market, "vol_ratio_5d") <= shrink_max
        entry &= matrix_feature(market, "change_pct") >= min_change
        ma5 = matrix_feature(market, "ma5")
        exit_ = np.isfinite(ma5) & (close > ma5)
        return make_signal_matrix(
            market.shape,
            entry=entry.astype(np.uint8),
            exit=exit_.astype(np.uint8),
            entry_signal_code=np.where(entry, 0, -1).astype(np.int16),
            exit_signal_code=np.where(exit_, 0, -1).astype(np.int16),
            entry_signal_ids=("signal_shrink_volume_bounce",),
            exit_signal_ids=("signal_exit_bounce_over_ma5",),
        )


MATRIX_STRATEGY = ShrinkVolumeBounceMatrixStrategy()
