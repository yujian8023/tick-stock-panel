"""分时回放剧场（P1-2）：同一份信号 → 图上的点 = 日志里的成交。

两种信号源，二选一，同一模式内严格同源（图上标记与成交日志都由这里返回）：

- ``a_grade``：现有做T A档信号（`services.intraday_t_signal.compute_t_signals`），
  与个股分时图上的做T标记完全同一份，避免"图上有标记、日志里没成交"。
- ``strategy``：16 套策略里的一套（`services.t_strategy_lab.STRATEGIES`），
  按当日特征现算信号，用于回放策略在这只票这一天的实际操作。

执行模型（A 股 T+1 + 底仓做T，与 P0-3/P1-1 成本口径一致）：

- 底仓：开盘价折算名义 10 万，100 股取整；**T+1 下开盘前持有的份额当日可卖**。
- T 仓：每笔按名义 2 万折算股数，100 股取整，且卖出不得超过当前可卖份额。
- "先买后卖"是允许的：买入抬高持仓，卖出卖的是开盘前的底仓份额（净持仓不变），
  因此这里的执行比 P1-1 里"动量型一律 blocked_t1"更接近真实账户。
  当日买入的份额不可当日卖出，故不增加可卖数量。
- 收盘：净卖出未回补的份额按收盘价强制买回（尾盘平T）；净买入份额只能隔夜持有。
- 费用：万2最低5元佣金 + 印花0.05% + 过户0.001% + 滑点5bp（买卖各一次）。
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np

from app.services.t_strategy_lab import (
    BASE_NOTIONAL,
    LOT,
    STEP_NOTIONAL,
    STRATEGIES,
    CostCfg,
    build_features,
)

MAX_TRADES = 80


def _vwap_frame(minute_df):
    """给分钟数据补 avg（累计成交均价），volume 单位自适应用「手」或「股」。"""
    import polars as pl

    if "amount" not in minute_df.columns:
        minute_df = minute_df.with_columns((pl.col("close") * pl.col("volume")).alias("amount"))
        factor = 1.0
    else:
        vol = minute_df["volume"].to_numpy().astype(float)
        amt = minute_df["amount"].to_numpy().astype(float)
        px = minute_df["close"].to_numpy().astype(float)
        denom = float((vol * px).sum())
        factor = 100.0 if denom > 0 and float(np.nansum(amt)) / denom > 10.0 else 1.0
    return minute_df.with_columns(
        (pl.col("amount").cum_sum() / (pl.col("volume").cum_sum() * factor)).alias("avg_price")
    ).sort("datetime")


def _bars_of(minute_df) -> list[dict]:
    out: list[dict] = []
    for row in minute_df.iter_rows(named=True):
        px = row.get("close")
        avg = row.get("avg_price")
        if px is None:
            continue
        out.append({
            "time": row["datetime"].strftime("%H:%M"),
            "price": round(float(px), 3),
            "avg": round(float(avg), 3) if avg is not None and float(avg) > 0 else None,
            "vol": float(row.get("volume") or 0.0),
        })
    return out


def _a_grade_signals(repo, data_dir: Path, symbol: str, day: date,
                     base_pct: float | None = None) -> tuple[list[dict], dict]:
    """A档信号。base_pct 给定时按该偏离重算（仅回放用，不改线上配置）。

    未给定时走「自动灵敏度」：先用用户配置值，若当日信号 < 2 个，依次收紧到
    0.2–2.0 的一组候选，取第一个能出 2 个以上信号的值。
    依据：11 票 × 5 日的实测里，价格相对 VWAP 的日内最大偏离中位只有
    −1.15% / +1.46%，而默认阈值在 1.4%–3.8%，多数日子根本触发不到。
    """
    from app.services import intraday_t_signal

    def _calc(pct: float | None) -> tuple[list[dict], dict]:
        sigs, coef = intraday_t_signal.compute_t_signals(
            repo, data_dir, symbol, day, base_pct_override=pct,
        )
        out = [
            {"time": s["time"], "side": s["side"], "price": float(s["price"]),
             "reason": s.get("reason", "")}
            for s in sigs
        ]
        return out, coef

    if base_pct is not None:
        sigs, coef = _calc(base_pct)
        coef = {**(coef or {}), "base_pct_used": base_pct, "auto_tuned": False}
        return sigs, coef

    sigs, coef = _calc(None)
    if len(sigs) >= 2:
        return sigs, {**(coef or {}), "auto_tuned": False}

    for cand in (0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.2, 1.5, 2.0):
        sigs, coef = _calc(cand)
        if len(sigs) >= 2:
            return sigs, {**(coef or {}), "base_pct_used": cand, "auto_tuned": True}
    return sigs, {**(coef or {}), "auto_tuned": True}


def _strategy_list() -> list[dict]:
    return [{"id": sid, "name": name} for sid, name, _fn in STRATEGIES]


def _strategy_replay(minute_df, symbol: str, day: date, strategy_id: str,
                     cost: CostCfg) -> dict:
    """策略模式：完全复用 P1-1 矩阵的 replay_day 口径，保证回放数字与矩阵一致。"""
    from app.services.t_strategy_lab import replay_day

    f = build_features(minute_df)
    fn = next((fn for sid, _n, fn in STRATEGIES if sid == strategy_id), None)
    if fn is None:
        return {"available": False, "reason": "unknown_strategy", "trades": [], "summary": {}}
    name = next((n for sid, n, _f in STRATEGIES if sid == strategy_id), strategy_id)
    sig, family = fn(f)
    log: list[dict] = []
    r = replay_day(symbol, day.isoformat(), f, sig, family, cost, log=log)

    p0 = float(f.c[0])
    equity0 = max(LOT, int(BASE_NOTIONAL / p0 // LOT) * LOT) * p0
    signals = []
    for i, sv in enumerate(sig):
        if sv is None or i >= len(f.times):
            continue
        signals.append({"time": f.times[i], "side": "sell" if sv == "sell" else "buy",
                        "price": round(float(f.c[i]), 3),
                        "reason": f"{name}信号"})

    summary = {
        "base_shares": max(LOT, int(BASE_NOTIONAL / p0 // LOT) * LOT),
        "base_notional": round(equity0, 2),
        "t_notional": STEP_NOTIONAL,
        "trades": len([t for t in log if t.get("leg") in ("open", "close")]),
        "rounds": r.rounds,
        "wins": 1 if r.win else 0,
        "win_rate": None,
        "realized": round(r.pnl_pct * equity0, 2),
        "open_mark": 0.0,
        "net_pnl": round(r.pnl_pct * equity0, 2),
        "fees": round(r.cost, 2),
        "gross": round(r.gross_pnl, 2),
        "net_bp": round(r.pnl_pct * 10000, 2),
        "gross_bp": round(r.gross_pnl / equity0 * 10000, 2) if equity0 else 0.0,
        "position_end": None,
        "overnight_shares": 0,
        "prev_close": None,
        "last_price": round(float(f.c[-1]), 3),
        "blocked_t1": r.blocked_t1,
        "signals": r.signals,
        "max_dd_pct": round(r.max_dd_pct * 100, 2),
    }
    return {
        "available": True,
        "signals": signals,
        "signal_meta": {"strategy": strategy_id, "name": name, "family": family},
        "trades": log,
        "summary": summary,
    }


def build_replay(repo, data_dir: Path, symbol: str, day: date, *, mode: str = "a_grade",
                 strategy_id: str | None = None, base_pct: float | None = None,
                 cost: CostCfg | None = None) -> dict:
    """组装回放数据：分钟序列 + 信号 + 成交流水。"""
    cost = cost or CostCfg()
    minute_df = repo.get_minute(symbol, day, asset_type="stock")
    base = {
        "symbol": symbol, "date": day.isoformat(), "mode": mode,
        "strategy_id": strategy_id, "available": False,
        "strategies": _strategy_list(),
    }
    if minute_df is None or minute_df.is_empty():
        return {**base, "reason": "no_minute_data", "bars": [], "signals": [], "trades": [], "summary": {}}

    minute_df = _vwap_frame(minute_df)
    bars = _bars_of(minute_df)
    cost_json = {
        "commission_pct": cost.commission_pct,
        "min_commission": cost.min_commission,
        "stamp_tax_pct": cost.stamp_tax_pct,
        "transfer_fee_pct": cost.transfer_fee_pct,
        "slippage_bps": cost.slippage_bps,
    }

    if mode == "strategy":
        result = _strategy_replay(minute_df, symbol, day, strategy_id or "boll", cost)
        if not result.get("available"):
            return {**base, "reason": result.get("reason", "unavailable"),
                    "bars": bars, "signals": [], "trades": [], "summary": {}}
        return {
            **base, "available": True, "bars": bars, "cost": cost_json,
            "signal_meta": result["signal_meta"],
            "signals": result["signals"],
            "trades": result["trades"],
            "summary": result["summary"],
        }

    signals, meta = _a_grade_signals(repo, data_dir, symbol, day, base_pct=base_pct)
    signals = [s for s in signals if s.get("time")]
    result = simulate(bars, signals, cost)
    return {
        **base,
        "available": True,
        "bars": bars,
        "signals": signals,
        "signal_meta": meta,
        "cost": cost_json,
        "trades": result["trades"],
        "summary": result["summary"],
    }


def simulate(bars: list[dict], signals: list[dict], cost: CostCfg) -> dict:
    """真实账户口径：底仓可卖(T+1)、T 仓 2 万、允许先买后卖，收盘净卖出强制回补。"""
    if not bars:
        return {"trades": [], "summary": {}}
    p0 = bars[0]["price"]
    base_shares = max(LOT, int(BASE_NOTIONAL / p0 // LOT) * LOT)
    t_qty = min(base_shares, max(LOT, int(STEP_NOTIONAL / p0 // LOT) * LOT))
    equity0 = base_shares * p0
    slip = cost.slippage_bps / 10000.0
    cash = gross = fees = 0.0
    real = 0.0
    sold = bought = 0
    rounds = wins = 0
    leg: dict | None = None
    trades: list[dict] = []

    def _snap(t: str, action: str, label: str, detail: str, px: float, qty: int,
              amount: float, fee: float, rp: float | None) -> None:
        trades.append({
            "time": t, "action": action, "leg": ("open" if action != "close" else "close"),
            "label": label, "detail": detail, "price": round(px, 3), "qty": qty,
            "amount": round(amount, 2), "fee": round(fee, 2), "cash": round(cash, 2),
            "position": base_shares + bought - sold, "realized": round(real, 2),
            "round_pnl": None if rp is None else round(rp, 2),
        })

    for sg in signals:
        t = sg["time"]
        px_ref = float(sg["price"])
        net = sold - bought
        if net != 0:
            # 只允许一个未平腿，只处理平仓
            qty = min(t_qty, abs(net))
            if net > 0 and sg["side"] == "buy":
                px = px_ref * (1 + slip)
                amt = px * qty
                fee = cost.buy_cost(amt)
                cash -= amt + fee
                fees += fee
                gross += (leg["px"] - px) * qty if leg else 0.0
                rp = None if not leg else (leg["px"] - px) * qty - leg["fee"] - fee
                bought += qty
                rounds += 1
                wins += 1 if (rp or 0) > 0 else 0
                real += rp or 0.0
                _snap(t, "close", "止盈回补" if (rp or 0) > 0 else "止损回补",
                      "买回此前卖出的份额", px, qty, amt, fee, rp)
                leg = None
            elif net < 0 and sg["side"] == "sell":
                px = px_ref * (1 - slip)
                amt = px * qty
                fee = cost.sell_cost(amt)
                cash += amt - fee
                fees += fee
                gross += (px - leg["px"]) * qty if leg else 0.0
                rp = None if not leg else (px - leg["px"]) * qty - leg["fee"] - fee
                sold += qty
                rounds += 1
                wins += 1 if (rp or 0) > 0 else 0
                real += rp or 0.0
                _snap(t, "close", "止盈卖出" if (rp or 0) > 0 else "止损卖出",
                      "卖出此前买入的份额", px, qty, amt, fee, rp)
                leg = None
            continue

        # 无未平腿 → 开新腿
        if sg["side"] == "sell":
            avail = base_shares + bought - sold
            if avail < t_qty:
                continue
            px = px_ref * (1 - slip)
            amt = px * t_qty
            fee = cost.sell_cost(amt)
            cash += amt - fee
            fees += fee
            gross += (px - px_ref) * t_qty
            sold += t_qty
            leg = {"px": px, "fee": fee, "qty": t_qty, "side": "short"}
            _snap(t, "sell", "高抛开T", "卖出底仓份额，等待回补", px, t_qty, amt, fee, None)
        else:
            px = px_ref * (1 + slip)
            amt = px * t_qty
            fee = cost.buy_cost(amt)
            cash -= amt + fee
            fees += fee
            gross += (px_ref - px) * t_qty
            bought += t_qty
            leg = {"px": px, "fee": fee, "qty": t_qty, "side": "long"}
            _snap(t, "buy", "低吸开T", "买入增量，等待拉高卖出", px, t_qty, amt, fee, None)

    last = bars[-1]["price"]
    net = sold - bought
    open_mark = 0.0
    if net > 0 and leg:  # 尾盘平T
        qty = net
        px = last * (1 + slip)
        amt = px * qty
        fee = cost.buy_cost(amt)
        cash -= amt + fee
        fees += fee
        gross += (leg["px"] - px) * qty
        rp = (leg["px"] - px) * qty - leg["fee"] - fee
        bought += qty
        rounds += 1
        wins += 1 if rp > 0 else 0
        real += rp
        _snap(bars[-1]["time"], "close", "尾盘平T", "收盘未回补，按收盘价强制回补",
              px, qty, amt, fee, rp)
        leg = None
    elif net < 0 and leg:  # 隔夜持仓
        open_mark = (last - leg["px"]) * (-net)

    held = base_shares + bought - sold
    net_pnl = real + open_mark

    # 做T超额权益曲线：已平轮盈亏 + 未平腿浮盈浮亏（不含底仓本身）
    idx_of: dict[str, int] = {}
    for i, b in enumerate(bars):
        idx_of.setdefault(b["time"], i)
    events: dict[int, list[dict]] = {}
    for t in trades:
        events.setdefault(idx_of.get(t["time"], len(bars) - 1), []).append(t)
    curve: list[float] = []
    run = 0.0
    leg_now: tuple[float, int, str] | None = None
    for i, b in enumerate(bars):
        for t in events.get(i, []):
            if t["leg"] == "open":
                leg_now = (t["price"], t["qty"], "long" if t["action"] == "buy" else "short")
            elif t["leg"] == "close":
                run += t.get("round_pnl") or 0.0
                leg_now = None
        unreal = 0.0
        if leg_now is not None:
            lpx, lqty, side = leg_now
            unreal = (b["price"] - lpx) * lqty if side == "long" else (lpx - b["price"]) * lqty
        curve.append(run + unreal)
    max_dd = 0.0
    if curve and equity0 > 0:
        peak = curve[0]
        for v in curve:
            peak = max(peak, v)
            max_dd = min(max_dd, (v - peak) / equity0)

    summary = {
        "base_shares": base_shares, "base_notional": round(equity0, 2),
        "t_notional": STEP_NOTIONAL, "trades": len(trades), "rounds": rounds,
        "wins": wins, "win_rate": round(wins / rounds * 100, 1) if rounds else None,
        "realized": round(real, 2), "open_mark": round(open_mark, 2),
        "net_pnl": round(net_pnl, 2), "fees": round(fees, 2), "gross": round(gross, 2),
        "net_bp": round(net_pnl / equity0 * 10000, 2) if equity0 else 0.0,
        "gross_bp": round(gross / equity0 * 10000, 2) if equity0 else 0.0,
        "position_end": held, "overnight_shares": max(0, -net), "last_price": round(last, 3),
        "max_dd_pct": round(max_dd * 100, 2),
    }
    return {"trades": trades, "summary": summary}
