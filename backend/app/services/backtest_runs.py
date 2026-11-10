"""回测 run 持久化 — 供模拟盘"绑定回测实例"。

策略回测结果原本只经 SSE 流式返回、不落盘; 用户要按"某次回测的参数组合"
在模拟盘上向前实盘模拟 (paper trading), 必须先保存 run 记录 (参数快照),
再让模拟盘账户绑定 run_id, 按快照 + 调仓频率每日重放信号。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from app.market_time import cn_now
from app.services.fs_utils import atomic_write_text

logger = logging.getLogger(__name__)

# 模拟盘绑定支持的调仓频率 (与回测 factor.rebalance 三档对齐)
REBALANCE_FREQUENCIES = ("daily", "weekly", "monthly")

_STATS_KEEP = (
    "total_return",
    "annual_return",
    "max_drawdown",
    "sharpe",
    "win_rate",
    "total_trades",
    "avg_hold_days",
)


def runs_dir(data_dir: Path, uid: int | None) -> Path:
    """用户回测 run 记录目录 (无 uid 时为全局目录, 兼容旧数据)。"""
    if uid is None:
        d = data_dir / "backtest_runs"
    else:
        d = data_dir / "user_data" / "users" / str(uid) / "backtest_runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_run(data_dir: Path, uid: int | None, result: dict, frequency: str = "daily") -> dict | None:
    """保存一次完成的回测为 run 记录 (含完整参数快照, 供模拟盘绑定重放)。

    result: asdict(StrategyBacktestResult) 后的 dict (含 run_id/config/stats/
    strategy_info)。frequency: 调仓频率 (daily/weekly/monthly), 默认日频。
    返回保存的 run 记录; 缺少 run_id/config 时返回 None。
    """
    run_id = result.get("run_id")
    config = result.get("config")
    if not run_id or not config:
        logger.warning("backtest run 落盘跳过: 缺少 run_id/config")
        return None
    if frequency not in REBALANCE_FREQUENCIES:
        frequency = "daily"
    stats = result.get("stats") or {}
    strategy_info = result.get("strategy_info") or {}
    run = {
        "run_id": run_id,
        "strategy_id": config.get("strategy_id"),
        "strategy_name": strategy_info.get("name"),
        "config": config,  # 参数快照: params/overrides/entry_fill/max_positions/...
        "frequency": frequency,
        "stats": {k: stats.get(k) for k in _STATS_KEEP if k in stats},
        "created_at": cn_now().isoformat(),
    }
    p = runs_dir(data_dir, uid) / f"{run_id}.json"
    try:
        atomic_write_text(p, json.dumps(run, ensure_ascii=False, indent=2))
        logger.info("backtest run 已落盘: %s (%s)", run_id, config.get("strategy_id"))
        return run
    except Exception as e:  # noqa: BLE001
        logger.warning("backtest run 落盘失败 %s: %s", run_id, e)
        return None


def load_run(data_dir: Path, uid: int | None, run_id: str) -> dict | None:
    p = runs_dir(data_dir, uid) / f"{run_id}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        logger.warning("backtest run 读取失败 %s: %s", run_id, e)
        return None


def list_runs(data_dir: Path, uid: int | None) -> list[dict]:
    """按创建时间倒序列出该用户全部回测 run (供模拟盘绑定选择)。"""
    d = runs_dir(data_dir, uid)
    out: list[dict] = []
    for p in sorted(d.glob("*.json")):
        try:
            run = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        out.append({
            "run_id": run.get("run_id"),
            "strategy_id": run.get("strategy_id"),
            "strategy_name": run.get("strategy_name"),
            "frequency": run.get("frequency", "daily"),
            "created_at": run.get("created_at"),
            "stats": run.get("stats") or {},
        })
    out.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return out


def _iso_now() -> str:
    return datetime.now().isoformat()
