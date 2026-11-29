"""缠论结构识别适配层：czsc 仅作识别引擎，输出标准化当日快照（kline_daily_chan/）。

对外入口：
- recognize_all(data_dir, end_date, symbols=None, collect_confirmed=False)  批量识别（不落盘）
- publish_chan(data_dir, end_date, symbols=None) -> Path | None    识别+落盘快照+追加确认库
- load_chan_snapshot(data_dir, target_date) -> pl.DataFrame         读当日快照
- load_confirmed(data_dir, symbols=None) -> pl.DataFrame           读确认库（只增不改）
- append_confirmed(data_dir, confirmed) -> dict                    追加确认库，返回 new/dup/conflict
- CHAN_ALL_COLS / CHAN_STATE_COLS / CHAN_SIGNAL_COLS              列名清单
- CONFIRMED_SCHEMA / CONFIRMED_DIRNAME                            确认库结构与目录

设计约束见 recognizer.py 模块注释与 docs/chan-confirmed-structure-plan.md。
czsc 未安装时 available()=False，各函数返回空输出。
"""

from .recognizer import (
    CHAN_ALL_COLS,
    CHAN_DIRNAME,
    CHAN_SIGNAL_COLS,
    CHAN_STATE_COLS,
    CONFIRMED_CONFLICT_DIRNAME,
    CONFIRMED_DIRNAME,
    CONFIRMED_SCHEMA,
    WARMUP_DAYS,
    append_confirmed,
    available,
    load_chan_snapshot,
    load_confirmed,
    publish_chan,
    recognize_all,
    series_for_symbol,
)

__all__ = [
    "CHAN_ALL_COLS",
    "CHAN_DIRNAME",
    "CHAN_SIGNAL_COLS",
    "CHAN_STATE_COLS",
    "CONFIRMED_CONFLICT_DIRNAME",
    "CONFIRMED_DIRNAME",
    "CONFIRMED_SCHEMA",
    "WARMUP_DAYS",
    "append_confirmed",
    "available",
    "load_chan_snapshot",
    "load_confirmed",
    "publish_chan",
    "recognize_all",
    "series_for_symbol",
]
