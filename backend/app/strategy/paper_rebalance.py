"""模拟盘绑定回测实例 — 绑定模型 + 调仓引擎。

用户需求: 模拟盘不是"绑定策略实时跟单", 而是"绑定某次回测" —
把那次回测的策略 + 参数快照 + 调仓频率锁定, 在实时数据上向前重放
(forward paper trading), 每日按目标持仓平衡调仓, 结果可与回测对照。

绑定存储: accounts/{account_id}/bound_run.json
  {run_id, strategy_id, frequency(daily|weekly|monthly), config(参数快照),
   bound_at, last_rebalance_date}

调仓时机: 收盘定版轮 (quote_service._fetch_quotes final=True → _evaluate_monitors)
  用当日完整 enriched 重放信号 → 挂 next_open 订单 → 次日盘后按开盘价成交。
  调仓日: daily=每个交易日; weekly=每周首个交易日; monthly=每月首个交易日。
  日去重: 当天已调仓的账户跳过 (last_rebalance_date == today)。
"""
from __future__ import annotations

import json
import logging
from datetime import date as _date
from datetime import timedelta
from pathlib import Path

import polars as pl

from app.market_time import cn_now
from app.services.fs_utils import atomic_write_text
from app.strategy import paper
from app.strategy.engine import StrategyDataContext

logger = logging.getLogger(__name__)

FREQUENCIES = ("daily", "weekly", "monthly")


# ── 绑定模型 ──────────────────────────────────────────────────────────

def _bound_path(data_dir: Path, account_id: str) -> Path:
    return paper._root(data_dir, account_id) / "bound_run.json"


def get_bound(data_dir: Path, account_id: str) -> dict | None:
    p = _bound_path(data_dir, account_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def bind_run(data_dir: Path, uid: int | None, account_id: str, run: dict, frequency: str = "daily") -> dict:
    """把账户绑定到一条回测 run (参数快照)。旧绑定直接覆盖。"""
    if frequency not in FREQUENCIES:
        frequency = "daily"
    bound = {
        "run_id": run["run_id"],
        "strategy_id": run.get("strategy_id"),
        "strategy_name": run.get("strategy_name"),
        "frequency": frequency,
        "config": run.get("config") or {},
        "stats": run.get("stats") or {},
        "bound_at": cn_now().isoformat(),
        "last_rebalance_date": None,
    }
    atomic_write_text(_bound_path(data_dir, account_id), json.dumps(bound, ensure_ascii=False, indent=2))
    logger.info("模拟盘账户 %s 已绑定回测 %s (%s, %s)", account_id, run["run_id"], bound["strategy_id"], frequency)
    return bound


def unbind_run(data_dir: Path, account_id: str) -> bool:
    p = _bound_path(data_dir, account_id)
    if p.exists():
        p.unlink()
        logger.info("模拟盘账户 %s 已解除回测绑定", account_id)
        return True
    return False


# ── 调仓日判定 ─────────────────────────────────────────────────────────

def _trading_days(data_dir: Path, start: str, end: str) -> set[str]:
    """从 enriched parquet 分区日期取 [start, end] 内的交易日集合 (轻量 scan)。"""
    import polars as _pl

    base = Path(data_dir) / "kline_daily_enriched"
    if not base.exists():
        return set()
    try:
        days = (
            _pl.scan_parquet(f"{base}/**/*.parquet")
            .select(_pl.col("date").cast(_pl.Utf8).str.slice(0, 10))
            .unique()
            .collect()
            .to_series()
            .to_list()
        )
    except Exception:  # noqa: BLE001
        return set()
    return {d for d in days if start <= d <= end}


def _is_rebalance_day(data_dir: Path, today, frequency: str) -> bool:
    """today 是否为调仓日: daily 恒真; weekly 每周首个交易日; monthly 每月首个交易日。"""
    if frequency == "daily":
        return True
    iso = today.isocalendar()
    if frequency == "weekly":
        start = today - timedelta(days=iso.weekday)  # 本周一
    else:  # monthly
        start = today.replace(day=1)
    end = today.isoformat()
    days = _trading_days(data_dir, start.isoformat(), end)
    return bool(days) and min(days) == today.isoformat()


# ── 信号重放 → 目标持仓 ────────────────────────────────────────────────

def _target_positions(
    engine,
    strategy_id: str,
    config: dict,
    enriched_today: pl.DataFrame,
    max_positions: int,
) -> list[dict]:
    """用回测参数快照在当日 enriched 上重放策略选股, 取 score 前 N 作为目标池。

    返回 [{symbol, score}...]; 策略不存在/执行失败/matrix 策略返回空并记日志。
    """
    s = None
    try:
        s = engine.get(strategy_id)
    except Exception:  # noqa: BLE001
        s = None
    if s is None:
        logger.warning("调仓重放: 策略 %s 不存在, 跳过", strategy_id)
        return []
    if getattr(s, "execution_backend", "polars_expr") == "matrix_native":
        logger.warning("调仓重放: 策略 %s 为 matrix 原生, 暂不支持绑定模拟盘", strategy_id)
        return []
    overrides = config.get("overrides") or {}
    params = config.get("params")
    if params is None:
        params = dict(overrides.get("params") or {})
    try:
        ctx = StrategyDataContext(
            asset_type=config.get("asset_type", "stock"),
            timeframe="1d",
            as_of=cn_now().date(),
            current=enriched_today,
        )
        result = engine.run(
            strategy_id, ctx,
            overrides=overrides,
            params=params,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("调仓重放: 策略 %s 执行失败: %s", strategy_id, e)
        return []
    rows = result.rows or []
    if not rows:
        return []
    scored = []
    for row in rows:
        symbol = str(row.get("symbol", ""))
        if not symbol:
            continue
        score = row.get("score", result.scores.get(symbol) if hasattr(result, "scores") else None)
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            score = 0.0
        scored.append({"symbol": symbol, "score": float(score) if score is not None else 0.0})
    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored[: max(1, max_positions)]


# ── 退出规则 (回测设定: 止损/止盈/最长持有) ──────────────────────────

def _normalize_pct(value) -> float | None:
    """与回测撮合口径一致: 取绝对百分比 (stop_loss=-10% → 0.1; 触发时 pnl <= -0.1)。"""
    if value is None or value == "":
        return None
    try:
        return abs(float(value))
    except (TypeError, ValueError):
        return None


def _exit_rules(data_dir: Path, uid: int | None, bound: dict) -> dict:
    """读取绑定回测的退出规则 (止损/止盈/移动止损/最长持有)。

    来源优先级: 绑定快照 config.overrides > 用户策略覆盖文件
    (users/{uid}/strategy_overrides/{strategy_id}.json, 兜底全局 user_data/strategy_overrides)。
    只取调仓引擎可执行的字段; 与回测撮合语义对齐 (stop_loss/take_profit/trailing_stop 为正百分比)。
    """
    rules: dict = {}
    base_overrides = (bound.get("config") or {}).get("overrides") or {}
    for k in ("stop_loss", "take_profit", "trailing_stop", "max_hold_days"):
        v = base_overrides.get(k)
        if v is not None:
            rules[k] = v
    strategy_id = bound.get("strategy_id")
    if strategy_id:
        candidates = []
        if uid is not None:
            candidates.append(data_dir / "user_data" / "users" / str(uid) / "strategy_overrides" / f"{strategy_id}.json")
        candidates.append(data_dir / "user_data" / "strategy_overrides" / f"{strategy_id}.json")
        for p in candidates:
            try:
                if not p.exists():
                    continue
                ov = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            for k in ("stop_loss", "take_profit", "trailing_stop", "max_hold_days"):
                if k not in rules and ov.get(k) is not None:
                    rules[k] = ov.get(k)
            break  # 命中用户/全局任一文件即止
    return rules


def _hold_trading_days(data_dir: Path, entry_date: str, today) -> int:
    """持仓自 entry_date 起的交易日数 (含 entry 当日; 与回测 hold_days 逐交易日累加对齐)。

    enriched 分区不可读时退化为自然日, 保证最长持有兜底仍生效。
    """
    try:
        entry_d = _date.fromisoformat(str(entry_date)[:10])
    except Exception:  # noqa: BLE001
        return 0
    if today is None:
        return 0
    base = Path(data_dir) / "kline_daily_enriched"
    if not base.exists():
        return max((today - entry_d).days, 0)
    try:
        days = (
            pl.scan_parquet(f"{base}/**/*.parquet")
            .select(pl.col("date").cast(pl.Utf8).str.slice(0, 10))
            .unique()
            .collect()
            .to_series()
            .to_list()
        )
    except Exception:  # noqa: BLE001
        return max((today - entry_d).days, 0)
    return sum(1 for d in days if entry_d.isoformat() <= d <= today.isoformat())


def _exit_orders(
    data_dir: Path,
    account_id: str,
    bound: dict,
    positions: dict,
    close_map: dict[str, float],
    exit_rules: dict,
    today,
    created: list[dict],
    sell_symbols: set[str],
) -> None:
    """回测设定退出规则检查: 止损 / 止盈 / 移动止损 / 最长持有 → next_open 卖出 (先于目标池对比)。

    与回测撮合 (PanelBacktester) 对齐: 止损/止盈用当日 close 对成本价判断;
    移动止损用持仓期峰值回撤; max_hold 用持仓最早买入日起交易日数;
    任一命中即全量卖出, 记 order.reason。触发优先级: 止损 > 止盈 > 移动止损 > 最长持有。
    """
    stop_loss = _normalize_pct(exit_rules.get("stop_loss"))
    take_profit = _normalize_pct(exit_rules.get("take_profit"))
    trailing_stop = _normalize_pct(exit_rules.get("trailing_stop"))
    max_hold_days = exit_rules.get("max_hold_days")
    if stop_loss is None and take_profit is None and trailing_stop is None and max_hold_days is None:
        return
    peaks = paper.load_peaks(data_dir, account_id) if trailing_stop is not None else {}
    for symbol, pos in positions.items():
        if symbol in sell_symbols:
            continue
        avail = pos.get("available_qty") or pos.get("qty") or 0
        if avail <= 0:
            continue
        close = close_map.get(symbol)
        avg_cost = pos.get("avg_cost")
        reason = None
        if stop_loss is not None and close and avg_cost and avg_cost > 0:
            pnl = (close - avg_cost) / avg_cost
            if pnl <= -stop_loss:
                reason = "stop_loss"
        if reason is None and take_profit is not None and close and avg_cost and avg_cost > 0:
            pnl = (close - avg_cost) / avg_cost
            if pnl >= take_profit:
                reason = "take_profit"
        if reason is None and trailing_stop is not None and close and close > 0:
            peak = peaks.get(symbol) or (avg_cost or 0.0)
            if peak > 0:
                drawdown = (close - peak) / peak
                if drawdown <= -trailing_stop:
                    reason = "trailing_stop"
        if reason is None and max_hold_days is not None:
            lots = pos.get("lots") or []
            entry_dates = [l.get("date") for l in lots if l.get("date")]
            entry_date = min(entry_dates) if entry_dates else None
            if entry_date and _hold_trading_days(data_dir, entry_date, today) >= int(max_hold_days):
                reason = "max_hold"
        if reason is None:
            continue
        order, err = paper.create_order(
            data_dir, symbol, "sell",
            account_id=account_id, qty=int(avail),
            order_type="next_open", ref_price=close,
            source=f"bound:{bound['run_id']}",
        )
        if err:
            logger.info("账户 %s 退出卖出 %s (%s) 被拒: %s", account_id, symbol, reason, err)
            continue
        order["reason"] = reason
        try:
            paper.save_order(data_dir, order, account_id)
        except Exception:  # noqa: BLE001
            pass
        created.append(order)
        sell_symbols.add(symbol)
        logger.info("账户 %s 退出卖出 %s (%s, 成本 %.4f 现价 %.4f)", account_id, symbol, reason, avg_cost, close)


# ── 调仓执行 ───────────────────────────────────────────────────────────

def _regime_allowed(data_dir: Path, bound: dict, today) -> bool:
    """市场环境过滤 (T-1): 调仓日买入需前一日环境满足 states/min_score。

    与回测 build_regime_filter_mask 口径一致 (states 匹配原始五级状态, min_score 门槛);
    差异: 环境数据缺失/异常时模拟盘**降级不过滤** (不阻断调仓, 记日志), 回测侧 fail-closed。
    仅约束买入 (入场); 卖出/退出规则不受环境过滤影响。
    """
    rf = (bound.get("config") or {}).get("regime_filter")
    if not rf:
        return True
    allowed_states = {str(s) for s in (rf.get("states") or [])}
    min_score = rf.get("min_score")
    if not allowed_states and min_score is None:
        return True
    try:
        from app.services import regime_builder
        df = regime_builder.load_regime_history(data_dir)
    except Exception as e:  # noqa: BLE001
        logger.warning("市场环境过滤不可用, 本次调仓跳过过滤: %s", e)
        return True
    if df is None or df.is_empty() or "date" not in df.columns:
        return True
    try:
        prev_df = (
            df.filter(pl.col("date").cast(pl.Utf8).str.slice(0, 10) < today.isoformat())
            .sort("date")
            .tail(1)
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("市场环境过滤读取失败, 本次调仓跳过过滤: %s", e)
        return True
    if prev_df.is_empty():
        return True  # 无前一交易日环境, 不过滤 (模拟盘不阻断)
    row = prev_df.row(0, named=True)
    state = str(row.get("state", "") or "")
    score = float(row.get("score") or 0)
    ok_state = (not allowed_states) or (state in allowed_states)
    ok_score = (min_score is None) or (score >= float(min_score))
    if not (ok_state and ok_score):
        logger.info(
            "市场环境过滤: %s 前日环境 %s/%.1f 不满足 (states=%s min_score=%s), 跳过买入",
            today, state, score, sorted(allowed_states), min_score,
        )
    return ok_state and ok_score


def run_rebalance(
    data_dir: Path,
    uid: int | None,
    account_id: str,
    enriched_today: pl.DataFrame,
    engine_factory,
) -> list[dict]:
    """对绑定回测的账户执行当日调仓。返回创建的订单列表 (空=无需调仓/已调仓/失败)。

    流程: 读绑定 → 调仓日判定 → 日去重 → 重放信号得目标池 → 对比持仓
    (卖出移出目标、买入新入选) → next_open 下单 → 记录调仓日。
    """
    bound = get_bound(data_dir, account_id)
    if not bound:
        return []
    today = cn_now().date()
    if bound.get("last_rebalance_date") == today.isoformat():
        return []
    if not _is_rebalance_day(data_dir, today, bound.get("frequency", "daily")):
        return []
    if enriched_today is None or enriched_today.is_empty():
        logger.info("账户 %s 调仓跳过: 无当日 enriched", account_id)
        return []

    engine = engine_factory()
    if engine is None:
        return []
    config = bound.get("config") or {}
    max_positions = int(config.get("max_positions") or 10)
    targets = _target_positions(
        engine, bound.get("strategy_id"), config, enriched_today, max_positions,
    )
    if not targets:
        logger.info("账户 %s 调仓跳过: 策略无选股结果", account_id)
        return []
    target_set = {t["symbol"] for t in targets}

    positions = paper.load_positions(data_dir, account_id)
    acc = paper.get_account(data_dir, account_id)
    if acc is None:
        return []

    # 最近收盘价 (调仓日收盘数据)
    close_map: dict[str, float] = {}
    try:
        close_map = {
            r["symbol"]: float(r["close"])
            for r in enriched_today.select(["symbol", "close"]).iter_rows(named=True)
            if r["close"] is not None
        }
    except Exception:  # noqa: BLE001
        pass

    created: list[dict] = []
    sell_symbols: set[str] = set()
    with paper.PAPER_LOCK:
        # 退出规则 (回测设定: 止损/止盈/最长持有) — 先于目标池对比, 命中即全量卖出
        _exit_orders(
            data_dir, account_id, bound, positions, close_map,
            _exit_rules(data_dir, uid, bound), today, created, sell_symbols,
        )
        # 卖出: 持仓中已不在目标池的 (signal 退出)
        for symbol, pos in positions.items():
            if symbol in sell_symbols or symbol in target_set:
                continue
            avail = pos.get("available_qty") or pos.get("qty") or 0
            if avail <= 0:
                continue
            ref = close_map.get(symbol)
            order, err = paper.create_order(
                data_dir, symbol, "sell",
                account_id=account_id, qty=int(avail),
                order_type="next_open", ref_price=ref,
                source=f"bound:{bound['run_id']}",
            )
            if err:
                logger.info("账户 %s 调仓卖出 %s 被拒: %s", account_id, symbol, err)
            else:
                created.append(order)
                sell_symbols.add(symbol)
        # 买入: 目标池中无持仓的 (等权分配) — 市场环境过滤(T-1)不满足时跳过买入, 卖出/退出照常
        regime_ok = _regime_allowed(data_dir, bound, today)
        nav_rows = paper.load_nav(data_dir, account_id)
        equity = nav_rows[-1]["nav"] if nav_rows else float(acc["cash"])
        max_exposure = float(config.get("max_exposure_pct") or 1.0)
        per_pos = equity * max_exposure / max(max_positions, 1)
        for t in targets:
            if not regime_ok:
                break  # 环境过滤不满足: 本次调仓不生成任何买入
            if t["symbol"] in positions:
                continue
            ref = close_map.get(t["symbol"])
            if not ref or ref <= 0:
                logger.info("账户 %s 调仓买入 %s 无参考价, 跳过", account_id, t["symbol"])
                continue
            order, err = paper.create_order(
                data_dir, t["symbol"], "buy",
                account_id=account_id, amount=per_pos,
                order_type="next_open", ref_price=ref,
                source=f"bound:{bound['run_id']}",
            )
            if err:
                logger.info("账户 %s 调仓买入 %s 被拒: %s", account_id, t["symbol"], err)
            else:
                created.append(order)

    bound["last_rebalance_date"] = today.isoformat()
    atomic_write_text(_bound_path(data_dir, account_id), json.dumps(bound, ensure_ascii=False, indent=2))
    if created:
        logger.info("账户 %s 调仓完成: %d 笔订单 (目标 %d 只)", account_id, len(created), len(targets))
    return created
