"""一阳穿三线 — 开盘低于5/13/21日均线, 收盘上穿, 放量确认"""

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
    "id": "custom_yang_chuan_sanxian",
    "name": "一阳穿三线",
    "description": "开盘低于MA5/MA13/MA21, 收盘高于三条均线, 且成交量放大至前N日均量2倍以上(多指标共振过滤假信号)",
    "tags": ["多指标共振", "均线", "放量", "阳线"],
    "asset_types": ["stock", "etf"],
    "timeframes": ["1d"],
    "params": [
        {
            "id": "vol_ratio_min",
            "label": "最低量比(相对前10日均量)",
            "type": "float",
            "default": 2.0,
            "min": 1.2,
            "max": 5.0,
            "step": 0.1,
        },
    ],
    "scoring": {"momentum_20d": 0.4, "vol_ratio_5d": 0.3, "change_pct": 0.3},
    "order_by": "score",
    "descending": True,
    "limit": 100,
}

EXECUTION_BACKEND = "matrix_native"
ENTRY_SIGNALS = ["signal_yang_chuan_sanxian"]
EXIT_SIGNALS = ["signal_exit_break_ma20"]
STOP_LOSS = -0.05
MAX_HOLD_DAYS = 10


class YangChuanSanxianMatrixStrategy:
    def required_fields(self) -> frozenset[str]:
        return frozenset({"open", "close", "volume"})

    def required_warmup_bars(self, params: dict) -> int:
        del params
        return 80

    def compute_signals(self, market: MarketDataMatrix, params: dict) -> SignalMatrix:
        open_ = market.open
        close = market.close
        ma5 = matrix_feature(market, "ma5")
        ma13 = matrix_feature(market, "ma13")
        ma21 = matrix_feature(market, "ma21")
        ma20 = matrix_feature(market, "ma20")
        valid = (
            np.isfinite(ma5) & np.isfinite(ma13) & np.isfinite(ma21)
            & np.isfinite(open_) & np.isfinite(close)
        )
        vol_min = float(params.get("vol_ratio_min", 2.0))
        entry = valid & (open_ < ma5) & (open_ < ma13) & (open_ < ma21)
        entry &= (close > ma5) & (close > ma13) & (close > ma21)
        entry &= matrix_feature(market, "vol_ratio_10d") >= vol_min
        exit_ = np.isfinite(ma20) & (close < ma20)
        return make_signal_matrix(
            market.shape,
            entry=entry.astype(np.uint8),
            exit=exit_.astype(np.uint8),
            entry_signal_code=np.where(entry, 0, -1).astype(np.int16),
            exit_signal_code=np.where(exit_, 0, -1).astype(np.int16),
            entry_signal_ids=("signal_yang_chuan_sanxian",),
            exit_signal_ids=("signal_exit_break_ma20",),
        )


MATRIX_STRATEGY = YangChuanSanxianMatrixStrategy()
