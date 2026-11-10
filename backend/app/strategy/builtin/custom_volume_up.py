"""温和放量上涨 — 量放大至前5日均量1.5倍以上且当天收涨"""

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
    "id": "custom_volume_up",
    "name": "温和放量上涨",
    "description": "成交量放大至前5日均量的1.5倍以上, 且当天收涨(放量+上涨组合, 放量下跌为出逃信号)",
    "tags": ["量价", "放量", "上涨", "短线"],
    "asset_types": ["stock", "etf"],
    "timeframes": ["1d"],
    "params": [
        {
            "id": "vol_ratio_min",
            "label": "最低量比(相对前5日均量)",
            "type": "float",
            "default": 1.5,
            "min": 1.0,
            "max": 4.0,
            "step": 0.1,
        },
    ],
    "scoring": {"vol_ratio_5d": 0.5, "momentum_5d": 0.3, "change_pct": 0.2},
    "order_by": "score",
    "descending": True,
    "limit": 100,
}

EXECUTION_BACKEND = "matrix_native"
ENTRY_SIGNALS = ["signal_volume_up"]
EXIT_SIGNALS = ["signal_exit_break_ma5"]
STOP_LOSS = -0.05
MAX_HOLD_DAYS = 5


class VolumeUpMatrixStrategy:
    def required_fields(self) -> frozenset[str]:
        return frozenset({"close", "volume"})

    def required_warmup_bars(self, params: dict) -> int:
        del params
        return 30

    def compute_signals(self, market: MarketDataMatrix, params: dict) -> SignalMatrix:
        close = market.close
        vol_min = float(params.get("vol_ratio_min", 1.5))
        entry = matrix_feature(market, "vol_ratio_5d") >= vol_min
        entry &= matrix_feature(market, "change_pct") > 0.0
        ma5 = matrix_feature(market, "ma5")
        exit_ = np.isfinite(ma5) & (close < ma5)
        return make_signal_matrix(
            market.shape,
            entry=entry.astype(np.uint8),
            exit=exit_.astype(np.uint8),
            entry_signal_code=np.where(entry, 0, -1).astype(np.int16),
            exit_signal_code=np.where(exit_, 0, -1).astype(np.int16),
            entry_signal_ids=("signal_volume_up",),
            exit_signal_ids=("signal_exit_break_ma5",),
        )


MATRIX_STRATEGY = VolumeUpMatrixStrategy()
