"""低位放量 — 股价处于60日低位区间时量能显著放大"""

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
    "id": "custom_low_position_volume",
    "name": "低位放量",
    "description": "股价位于60日高低区间下沿(低位), 成交量较前5日均量显著放大(波动率/换手放大, 区分高位出货)",
    "tags": ["量价", "低位", "放量", "反转"],
    "asset_types": ["stock"],
    "timeframes": ["1d"],
    "params": [
        {
            "id": "position_max",
            "label": "60日位置上限(0-1)",
            "type": "float",
            "default": 0.35,
            "min": 0.1,
            "max": 0.6,
            "step": 0.05,
        },
        {
            "id": "vol_ratio_min",
            "label": "最低量比(相对前5日均量)",
            "type": "float",
            "default": 1.8,
            "min": 1.0,
            "max": 5.0,
            "step": 0.1,
        },
    ],
    "scoring": {"momentum_20d": 0.4, "vol_ratio_5d": 0.3, "amplitude": 0.3},
    "order_by": "score",
    "descending": True,
    "limit": 100,
}

EXECUTION_BACKEND = "matrix_native"
ENTRY_SIGNALS = ["signal_low_position_volume"]
EXIT_SIGNALS = ["signal_exit_break_ma10"]
STOP_LOSS = -0.06
MAX_HOLD_DAYS = 10


class LowPositionVolumeMatrixStrategy:
    def required_fields(self) -> frozenset[str]:
        return frozenset({"close", "volume"})

    def required_warmup_bars(self, params: dict) -> int:
        del params
        return 70

    def compute_signals(self, market: MarketDataMatrix, params: dict) -> SignalMatrix:
        close = market.close
        high_60d = matrix_feature(market, "high_60d")
        low_60d = matrix_feature(market, "low_60d")
        valid = np.isfinite(high_60d) & np.isfinite(low_60d) & (high_60d > low_60d)
        pos_max = float(params.get("position_max", 0.35))
        vol_min = float(params.get("vol_ratio_min", 1.8))
        position = np.full(market.shape, np.nan, dtype=np.float32)
        np.divide(close - low_60d, high_60d - low_60d, out=position, where=valid)
        entry = valid & np.isfinite(position) & (position <= pos_max)
        entry &= matrix_feature(market, "vol_ratio_5d") >= vol_min
        ma10 = matrix_feature(market, "ma10")
        exit_ = np.isfinite(ma10) & (close < ma10)
        return make_signal_matrix(
            market.shape,
            entry=entry.astype(np.uint8),
            exit=exit_.astype(np.uint8),
            entry_signal_code=np.where(entry, 0, -1).astype(np.int16),
            exit_signal_code=np.where(exit_, 0, -1).astype(np.int16),
            entry_signal_ids=("signal_low_position_volume",),
            exit_signal_ids=("signal_exit_break_ma10",),
        )


MATRIX_STRATEGY = LowPositionVolumeMatrixStrategy()
