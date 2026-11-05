"""缠论结构识别适配层：czsc 仅作识别引擎，输出标准化当日快照（kline_daily_chan/）。

对外入口：
- recognize_all(data_dir, end_date, symbols=None) -> pl.DataFrame  批量识别（不落盘）
- publish_chan(data_dir, end_date, symbols=None) -> Path | None    识别+落盘
- load_chan_snapshot(data_dir, target_date) -> pl.DataFrame         读当日快照
- CHAN_ALL_COLS / CHAN_STATE_COLS / CHAN_SIGNAL_COLS              列名清单

设计约束见 recognizer.py 模块注释。czsc 未安装时 available()=False，各函数返回空输出。
"""

from .recognizer import (
    CHAN_ALL_COLS,
    CHAN_DIRNAME,
    CHAN_SIGNAL_COLS,
    CHAN_STATE_COLS,
    WARMUP_DAYS,
    available,
    load_chan_snapshot,
    publish_chan,
    recognize_all,
    series_for_symbol,
)

__all__ = [
    "CHAN_ALL_COLS",
    "CHAN_DIRNAME",
    "CHAN_SIGNAL_COLS",
    "CHAN_STATE_COLS",
    "WARMUP_DAYS",
    "available",
    "load_chan_snapshot",
    "publish_chan",
    "recognize_all",
    "series_for_symbol",
]
