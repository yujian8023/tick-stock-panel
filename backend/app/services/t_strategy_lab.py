"""做T策略族离线评价（P1-1）。

16 套做T策略在「底仓 + T 仓」约束下逐日回放：
- A 股 T+1：当日买入的股份当日不可卖出，所以日内做 T 只能"先卖底仓、后低位回补"（反 T）。
  动量型策略（先买后卖）的信号在当日无法卖出，一律记 blocked_t1，不成交——这本身就是结论。
- 成本沿用 backtest.MatcherConfig 的金额口径：佣金万2 且每笔最低 5 元、印花 0.05%（仅卖出）、
  过户费 0.001%（双边）、滑点 5bp（双边）。
- 每日收盘强制回补未买回的份额（做 T 的本意是日内回补），未回补部分按收盘价买回并计成本。
- 数据口径：内置分钟源没有 open 列（整列空），开盘价用当日首根 close 代替，已在文档标注。

输出「策略 × 画像桶」矩阵 + 每票 Top2 推荐；样本不足（<10 个票-日）的桶标 low 置信度。
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import polars as pl

LOT = 100
BASE_NOTIONAL = 100_000.0    # 底仓名义 10 万（与回测 P0-3 单票口径一致）
STEP_NOTIONAL = 20_000.0     # 每轮 T 仓名义 2 万（底仓的 1/5）
MAX_ROUNDS = 3               # 单日最多 3 轮
MIN_BARS = 200           # 当日分钟K 完整性门槛（241 根为完整）
MIN_BUCKET_DATES = 10    # 置信度门槛：桶内独立交易日数
MIN_SYMBOLS_PER_DATE = 8 # 横截面完整日门槛（低于此的稀疏日整日剔除）
MIN_ROUNDS_FOR_TOP = 3   # 个股 Top 推荐的最小成交轮次（低于此视为噪声）


@dataclass(frozen=True)
class CostCfg:
    commission_pct: float = 0.0002
    min_commission: float = 5.0
    stamp_tax_pct: float = 0.0005
    transfer_fee_pct: float = 0.00001
    slippage_bps: float = 5.0

    def buy_cost(self, amount: float) -> float:
        return max(amount * self.commission_pct, self.min_commission) + amount * self.transfer_fee_pct

    def sell_cost(self, amount: float) -> float:
        return (
            max(amount * self.commission_pct, self.min_commission)
            + amount * (self.stamp_tax_pct + self.transfer_fee_pct)
        )


# ── 特征 ────────────────────────────────────────────────
def _sma(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    if len(x) < n:
        return out
    cs = np.cumsum(x)
    out[n - 1:] = (cs[n - 1:] - np.concatenate(([0.0], cs[:-n]))) / n
    return out


def _rolling_max(x: np.ndarray, n: int, shift: int = 1) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    for i in range(len(x)):
        j = i - shift
        if j - n + 1 >= 0:
            out[i] = x[j - n + 1: j + 1].max()
    return out


def _rolling_min(x: np.ndarray, n: int, shift: int = 1) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    for i in range(len(x)):
        j = i - shift
        if j - n + 1 >= 0:
            out[i] = x[j - n + 1: j + 1].min()
    return out


def _ema_loop(x: np.ndarray, alpha: float) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    prev = np.nan
    for i, v in enumerate(x):
        if np.isnan(v):
            continue
        prev = v if np.isnan(prev) else alpha * v + (1 - alpha) * prev
        out[i] = prev
    return out


def _rsi(c: np.ndarray, n: int = 14) -> np.ndarray:
    d = np.diff(c, prepend=c[0])
    up = _sma(np.maximum(d, 0.0), n)
    dn = _sma(np.maximum(-d, 0.0), n)
    with np.errstate(invalid="ignore", divide="ignore"):
        return 100.0 * up / (up + dn)


def _kdj(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int = 9) -> np.ndarray:
    hh = _rolling_max(h, n, shift=0)
    ll = _rolling_min(l, n, shift=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        rsv = 100.0 * (c - ll) / (hh - ll)
    return _ema_loop(rsv, 1.0 / 3.0)


def _atr(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int = 14) -> np.ndarray:
    pc = np.concatenate(([c[0]], c[:-1]))
    tr = np.maximum.reduce([h - l, np.abs(h - pc), np.abs(l - pc)])
    return _sma(tr, n)


@dataclass
class Features:
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    minutes: np.ndarray
    vwap: np.ndarray
    ma5: np.ndarray
    ma20: np.ndarray
    std20: np.ndarray
    rsi14: np.ndarray
    kdj_k: np.ndarray
    atr14: np.ndarray
    hi20: np.ndarray
    lo20: np.ndarray
    hi10: np.ndarray
    roc10: np.ndarray
    bias6: np.ndarray
    volr: np.ndarray
    orb_hi: float
    orb_lo: float
    vol_scale: float
    times: list[str]


def build_features(df: pl.DataFrame) -> Features:
    c = df["close"].to_numpy().astype(float)
    h = df["high"].to_numpy().astype(float)
    l = df["low"].to_numpy().astype(float)
    v = df["volume"].to_numpy().astype(float)
    amt = df["amount"].to_numpy().astype(float) if "amount" in df.columns else c * v
    o = df["open"].to_numpy().astype(float) if "open" in df.columns else np.full(c.shape, np.nan)
    if np.isnan(o).mean() > 0.5:      # 内置源 open 整列为空 → 用首根 close 代开盘价
        o = c.copy()
    dt = df["datetime"].to_list()
    minutes = np.array([d.hour * 60 + d.minute - 570 for d in dt], dtype=float)

    with np.errstate(invalid="ignore", divide="ignore"):
        # volume 单位是"手"（100 股），amount 单位是元，故 VWAP = amount / (volume*100)
        vwap = np.cumsum(amt) / np.cumsum(v * 100.0)
        vol_ma5 = _sma(v, 5)
        volr = v / np.concatenate(([np.nan], vol_ma5[:-1]))
    ma5, ma20 = _sma(c, 5), _sma(c, 20)
    std20 = np.full(c.shape, np.nan)
    for i in range(19, len(c)):
        std20[i] = c[i - 19: i + 1].std()
    roc10 = np.full(c.shape, np.nan)
    roc10[10:] = c[10:] / c[:-10] - 1.0
    with np.errstate(invalid="ignore", divide="ignore"):
        bias6 = (c - _sma(c, 6)) / _sma(c, 6)

    orb_n = int(min(30, len(c)))
    r = np.diff(np.log(np.maximum(c, 1e-9)))
    vol_bps = float(np.std(r) * 1e4) if len(r) > 5 else 15.0
    vol_scale = float(np.clip(vol_bps / 15.0, 0.6, 2.0))
    return Features(
        o=o, h=h, l=l, c=c, v=v, minutes=minutes, vwap=vwap,
        ma5=ma5, ma20=ma20, std20=std20,
        rsi14=_rsi(c), kdj_k=_kdj(h, l, c), atr14=_atr(h, l, c),
        hi20=_rolling_max(h, 20, 1), lo20=_rolling_min(l, 20, 1), hi10=_rolling_max(h, 10, 1),
        roc10=roc10, bias6=bias6, volr=volr,
        orb_hi=float(h[:orb_n].max()), orb_lo=float(l[:orb_n].min()),
        vol_scale=vol_scale,
        times=[d.strftime("%H:%M") for d in dt],
    )


# ── 16 套策略 ────────────────────────────────────────────
def _sig(n: int, sell: np.ndarray, buy: np.ndarray) -> np.ndarray:
    s = np.full(n, None, dtype=object)
    s[buy] = "buy"
    s[sell] = "sell"
    return s


StrategyFn = Callable[[Features], tuple[np.ndarray, str]]


def _t(f: Features, base: float) -> float:
    """阈值按当日分钟波动缩放：低波动票收紧、高波动票放宽（同一规则作用于全部策略）。"""
    return base * f.vol_scale


def strat_grid(f: Features):
    return _sig(len(f.c), f.c >= f.o[0] * (1 + _t(f, 0.005)), f.c <= f.o[0] * (1 - _t(f, 0.005))), "revert"


def strat_ma_dev(f: Features):
    return _sig(len(f.c), f.c > f.ma20 * (1 + _t(f, 0.004)), f.c < f.ma20 * (1 - _t(f, 0.004))), "revert"


def strat_boll(f: Features):
    return _sig(len(f.c), f.c > f.ma20 + 2 * f.std20, f.c < f.ma20 - 2 * f.std20), "revert"


def strat_rsi(f: Features):
    return _sig(len(f.c), f.rsi14 >= 70, f.rsi14 <= 30), "revert"


def strat_vwap(f: Features):
    return _sig(len(f.c), f.c > f.vwap * (1 + _t(f, 0.004)), f.c < f.vwap * (1 - _t(f, 0.004))), "revert"


def strat_momentum_break(f: Features):
    return _sig(len(f.c), f.c < f.lo20, f.c > f.hi20), "momentum"


def strat_orb(f: Features):
    return _sig(len(f.c), f.c < f.orb_lo * (1 - _t(f, 0.001)), f.c > f.orb_hi * (1 + _t(f, 0.001))), "momentum"


def strat_volume_price_div(f: Features):
    pc = np.concatenate(([f.c[0]], f.c[:-1]))
    return _sig(len(f.c), (f.volr > 2.0) & (f.c <= pc), (f.volr > 2.0) & (f.c > pc)), "revert"


def strat_tail_reversion(f: Features):
    late = f.minutes >= 300
    return _sig(len(f.c), late & (f.c > f.vwap * (1 + _t(f, 0.005))), late & (f.c < f.vwap * (1 - _t(f, 0.005)))), "revert"


def strat_dual_ma(f: Features):
    g = np.nan_to_num(f.ma5 > f.ma20, nan=False)
    gold = g & ~np.concatenate(([False], g[:-1]))
    dead = (~g) & ~np.concatenate(([False], (~g)[:-1]))
    return _sig(len(f.c), dead, gold), "momentum"


def strat_open_reversion(f: Features):
    return _sig(len(f.c), f.c >= f.o[0] * (1 + _t(f, 0.006)), f.c <= f.o[0] * (1 - _t(f, 0.006))), "revert"


def strat_volume_breakout(f: Features):
    pc = np.concatenate(([f.c[0]], f.c[:-1]))
    return _sig(len(f.c), (f.volr > 2.0) & (f.c < pc), (f.volr > 2.0) & (f.c > f.hi10)), "momentum"


def strat_roc(f: Features):
    return _sig(len(f.c), f.roc10 < -_t(f, 0.008), f.roc10 > _t(f, 0.008)), "momentum"


def strat_kdj(f: Features):
    return _sig(len(f.c), f.kdj_k >= 80, f.kdj_k <= 20), "revert"


def strat_bias(f: Features):
    return _sig(len(f.c), f.bias6 >= _t(f, 0.006), f.bias6 <= -_t(f, 0.006)), "revert"


def strat_atr_break(f: Features):
    return _sig(len(f.c), f.c < f.vwap - f.atr14, f.c > f.vwap + f.atr14), "momentum"


STRATEGIES: list[tuple[str, str, StrategyFn]] = [
    ("grid", "网格", strat_grid),
    ("ma_dev", "均线偏离", strat_ma_dev),
    ("boll", "BOLL回归", strat_boll),
    ("rsi", "RSI超买超卖", strat_rsi),
    ("vwap", "VWAP偏离", strat_vwap),
    ("momentum_break", "动量突破", strat_momentum_break),
    ("orb", "ORB开盘区间", strat_orb),
    ("volume_price_div", "量价背离", strat_volume_price_div),
    ("tail_reversion", "尾盘回归", strat_tail_reversion),
    ("dual_ma", "双均线", strat_dual_ma),
    ("open_reversion", "开盘价回归", strat_open_reversion),
    ("volume_breakout", "放量突破", strat_volume_breakout),
    ("roc", "ROC动量", strat_roc),
    ("kdj", "KDJ超买超卖", strat_kdj),
    ("bias", "BIAS偏离", strat_bias),
    ("atr_break", "ATR通道突破", strat_atr_break),
]


# ── 回放引擎 ─────────────────────────────────────────────
@dataclass
class DayResult:
    symbol: str
    day: str
    rounds: int
    signals: int
    blocked_t1: int
    gross_pnl: float
    cost: float
    pnl_pct: float
    max_dd_pct: float
    win: bool


def replay_day(symbol: str, day: str, f: Features, sig: np.ndarray, family: str,
               cost: CostCfg, log: list[dict] | None = None) -> DayResult:
    p0 = float(f.c[0])
    base_qty = max(LOT, int(BASE_NOTIONAL / p0 // LOT) * LOT)
    step_qty = min(base_qty, max(LOT, int(STEP_NOTIONAL / p0 // LOT) * LOT))
    base, sold, bought, rounds = base_qty, 0, 0, 0
    n_signals = blocked = 0
    cash = gross = fees = 0.0
    real = 0.0
    equity0 = base_qty * p0
    slip = cost.slippage_bps / 10000.0
    leg: dict | None = None   # 当前未回补的腿: {"px", "fee", "qty"}

    def _log(rec: dict) -> None:
        if log is not None and len(log) < 80:
            log.append(rec)

    for i in range(len(f.c)):
        s_ = sig[i]
        if s_ is None:
            continue
        n_signals += 1
        if rounds >= MAX_ROUNDS:
            continue
        p = float(f.c[i])
        t = f.times[i] if i < len(f.times) else ""
        if s_ == "sell":
            if family == "momentum":
                blocked += 1           # 先买后卖型：当日无增量可卖，T+1 阻断
                _log({"time": t, "action": "blocked", "leg": "signal", "label": "T+1 阻断",
                      "detail": "动量型先买后卖，当日无可卖增量", "price": round(p, 3), "qty": 0, "position": base})
                continue
            if base >= step_qty and (sold - bought) == 0:
                px = p * (1 - slip)
                amt = px * step_qty
                fee = cost.sell_cost(amt)
                cash += amt - fee
                fees += fee
                gross += (px - p) * step_qty
                base -= step_qty
                sold += step_qty
                leg = {"px": px, "fee": fee, "qty": step_qty, "time": t}
                _log({"time": t, "action": "sell", "leg": "open", "label": "高抛开T",
                      "detail": "卖出底仓份额，等待回补", "price": round(px, 3),
                      "qty": step_qty, "amount": round(amt, 2), "fee": round(fee, 2),
                      "cash": round(cash, 2), "realized": round(real, 2),
                      "round_pnl": None, "position": base})
        else:
            if family == "momentum":
                blocked += 1
                _log({"time": t, "action": "blocked", "leg": "signal", "label": "T+1 阻断",
                      "detail": "动量型先买后卖，当日无可卖增量", "price": round(p, 3), "qty": 0, "position": base})
                continue
            if sold - bought > 0:
                qty = min(step_qty, sold - bought)
                px = p * (1 + slip)
                amt = px * qty
                fee = cost.buy_cost(amt)
                cash -= amt + fee
                fees += fee
                gross += (p - px) * qty
                base += qty
                bought += qty
                rounds += 1
                pnl_round = None
                if leg is not None and leg["qty"] == qty:
                    pnl_round = (leg["px"] - px) * qty - leg["fee"] - fee
                    real += pnl_round
                    leg = None
                _log({"time": t, "action": "buy", "leg": "close",
                      "label": ("止盈回补" if (pnl_round or 0) > 0 else "止损回补"),
                      "detail": "买回此前卖出的底仓份额", "price": round(px, 3),
                      "qty": qty, "amount": round(amt, 2), "fee": round(fee, 2),
                      "cash": round(cash, 2), "realized": round(real, 2),
                      "round_pnl": None if pnl_round is None else round(pnl_round, 2),
                      "position": base})

    # 收盘强制回补
    if sold - bought > 0 and rounds < MAX_ROUNDS:
        qty = sold - bought
        last = float(f.c[-1])
        px = last * (1 + slip)
        amt = px * qty
        fee = cost.buy_cost(amt)
        cash -= amt + fee
        fees += fee
        gross += (last - px) * qty
        base += qty
        rounds += 1
        pnl_round = None
        if leg is not None and leg["qty"] == qty:
            pnl_round = (leg["px"] - px) * qty - leg["fee"] - fee
            real += pnl_round
            leg = None
        _log({"time": f.times[-1] if f.times else "15:00", "action": "buy", "leg": "close",
              "label": "尾盘平T", "detail": "收盘前未回补，按收盘价强制回补",
              "price": round(px, 3), "qty": qty, "amount": round(amt, 2),
              "fee": round(fee, 2), "cash": round(cash, 2), "realized": round(real, 2),
              "round_pnl": None if pnl_round is None else round(pnl_round, 2),
              "position": base})

    # 做T超额权益曲线：扣掉底仓本身的浮盈浮亏，只保留"做T操作"带来的盈亏
    # （未回补份额按市价折算回现金口径）。底仓浮亏不计入做T回撤。
    excess = cash + (sold - bought) * f.c
    peak = np.maximum.accumulate(excess)
    dd_min = float((excess - peak).min() / equity0) if equity0 > 0 else 0.0
    pnl_pct = cash / equity0 if equity0 > 0 else 0.0
    return DayResult(symbol, day, rounds, n_signals, blocked, gross, fees, pnl_pct, dd_min, cash > 0)


# ── 画像分桶 ─────────────────────────────────────────────
def day_profile(f: Features) -> dict:
    r = np.diff(np.log(np.maximum(f.c, 1e-9)))
    if len(r) < 20:
        return {"ac1": 0.0, "er": 0.0, "vol_bps": 0.0, "range": 0.0}
    sd = float(np.std(r))
    ac1 = float(np.corrcoef(r[:-1], r[1:])[0, 1]) if sd > 0 and len(r) > 2 else 0.0
    if not np.isfinite(ac1):
        ac1 = 0.0
    er = float(abs(f.c[-1] - f.c[0]) / (np.abs(np.diff(f.c)).sum() + 1e-9))
    rng = float((f.h.max() - f.l.min()) / max(float(f.c[0]), 1e-9))
    return {"ac1": ac1, "er": er, "vol_bps": sd * 1e4, "range": rng}


BUCKETS = ("low_vol", "mean_revert", "trend", "mixed")


def classify(p: dict) -> str:
    if p["vol_bps"] < 20:
        return "low_vol"
    if p["ac1"] < -0.05 and p["er"] < 0.25:
        return "mean_revert"
    if p["er"] > 0.45:
        return "trend"
    return "mixed"


# ── 主流程 ───────────────────────────────────────────────
def load_minute_frames(data_dir: Path, asset_type: str = "stock") -> dict[str, dict[str, pl.DataFrame]]:
    sub = "kline_minute_etf" if asset_type == "etf" else "kline_minute"
    base = data_dir / sub
    if not base.exists():
        return {}
    frames: dict[str, dict[str, pl.DataFrame]] = {}
    for part in sorted(base.glob("date=*")):
        day = part.name.split("=", 1)[1]
        try:
            df = pl.read_parquet(part / "part.parquet")
        except Exception:
            continue
        df = df.filter(pl.col("close").is_not_null()).sort("datetime")
        for (sym,), g in df.group_by(["symbol"], maintain_order=True):
            if g.height < MIN_BARS:
                continue
            frames.setdefault(str(sym), {})[day] = g
    return frames


def evaluate(data_dir: Path, asset_type: str = "stock", cost: CostCfg | None = None,
             include_days: bool = False) -> dict:
    cost = cost or CostCfg()
    frames = load_minute_frames(data_dir, asset_type)
    all_dates = {d for m in frames.values() for d in m}
    keep = {d for d in all_dates
            if sum(1 for m in frames.values() if d in m) >= MIN_SYMBOLS_PER_DATE}
    frames = {s: {d: f for d, f in m.items() if d in keep} for s, m in frames.items()}
    frames = {s: m for s, m in frames.items() if m}
    availability = {
        "symbols": len(frames),
        "dates": len({d for m in frames.values() for d in m}),
        "days_per_symbol": {s: len(m) for s, m in sorted(frames.items())},
        "dates_covered": sorted({d for m in frames.values() for d in m}),
    }

    # 1) 票级画像（该票全部可用交易日的均值）→ 分桶
    prof_by_sym: dict[str, list[dict]] = {}
    for sym, by_day in frames.items():
        for df in by_day.values():
            prof_by_sym.setdefault(sym, []).append(day_profile(build_features(df)))
    sym_profile, sym_bucket = {}, {}
    for sym, rows in prof_by_sym.items():
        avg = {k: float(np.mean([r[k] for r in rows])) for k in ("ac1", "er", "vol_bps", "range")}
        sym_profile[sym] = {k: round(v, 4) for k, v in avg.items()}
        sym_bucket[sym] = classify(avg)

    # 2) 回放
    matrix: dict[str, dict[str, dict]] = {sid: {} for sid, _n, _f in STRATEGIES}
    per_symbol: dict[str, dict[str, dict]] = {sym: {} for sym in frames}
    days_out: list[dict] = []
    for sym, by_day in sorted(frames.items()):
        bucket = sym_bucket[sym]
        for day, df in sorted(by_day.items()):
            f = build_features(df)
            for sid, name, fn in STRATEGIES:
                sig, family = fn(f)
                r = replay_day(sym, day, f, sig, family, cost)
                for tgt in (matrix[sid].setdefault(bucket, {
                    "strategy": sid, "name": name, "family": family, "bucket": bucket,
                    "days": 0, "rounds": 0, "signals": 0, "blocked_t1": 0, "wins": 0,
                    "pnl_sum": 0.0, "cost_sum": 0.0, "gross_sum": 0.0, "dd_min": 0.0,
                    "symbols": set(), "dates": set(),
                }), per_symbol[sym].setdefault(sid, {
                    "strategy": sid, "name": name, "family": family, "days": 0, "rounds": 0,
                    "wins": 0, "pnl_sum": 0.0, "cost_sum": 0.0, "dd_min": 0.0,
                })):
                    tgt["days"] += 1
                    tgt["rounds"] += r.rounds
                    tgt["wins"] += 1 if r.win else 0
                    tgt["pnl_sum"] += r.pnl_pct
                    tgt["cost_sum"] += r.cost
                    tgt["dd_min"] = min(tgt["dd_min"], r.max_dd_pct)
                    if "signals" in tgt:
                        tgt["signals"] += r.signals
                        tgt["blocked_t1"] += r.blocked_t1
                        tgt["gross_sum"] += r.gross_pnl
                        tgt["symbols"].add(sym)
                        tgt["dates"].add(day)
                if include_days:
                    days_out.append(asdict(r) | {"bucket": bucket, "strategy": sid})

    def finalize(m: dict, with_bucket: bool = False) -> dict:
        d = m["days"]
        out = {
            "strategy": m["strategy"],
            "name": m["name"],
            "family": m["family"],
            "days": d,
            "rounds": m["rounds"],
            "win_rate": round(m["wins"] / d, 4) if d else 0.0,
            "avg_pnl_pct": round(m["pnl_sum"] / d, 6) if d else 0.0,
            "avg_pnl_bps": round(m["pnl_sum"] / d * 1e4, 1) if d else 0.0,
            "avg_cost": round(m["cost_sum"] / d, 2) if d else 0.0,
            "max_dd_pct": round(m["dd_min"], 6),
        }
        if with_bucket:
            out.update({
                "bucket": m["bucket"],
                "signals": m["signals"],
                "blocked_t1": m["blocked_t1"],
                "avg_gross": round(m["gross_sum"] / d, 2) if d else 0.0,
                "exec_rate": round(m["rounds"] / m["signals"], 4) if m["signals"] else 0.0,
                "dates": len(m["dates"]),
                "confidence": "low" if len(m["dates"]) < MIN_BUCKET_DATES else "normal",
                "symbols": sorted(m["symbols"]),
            })
        return out

    for sid in matrix:
        for b in list(matrix[sid]):
            matrix[sid][b] = finalize(matrix[sid][b], with_bucket=True)

    tops = {}
    for sym, row in per_symbol.items():
        row = {sid: finalize(m) for sid, m in row.items()}
        ranked = sorted(
            [(sid, m) for sid, m in row.items() if m["rounds"] >= MIN_ROUNDS_FOR_TOP],
            key=lambda kv: (kv[1]["avg_pnl_bps"], kv[1]["win_rate"]), reverse=True,
        )
        tops[sym] = {
            "bucket": sym_bucket[sym],
            "profile": sym_profile[sym],
            "top": [
                {"strategy": sid, "name": m["name"], "family": m["family"], "days": m["days"],
                 "rounds": m["rounds"], "win_rate": m["win_rate"], "avg_pnl_bps": m["avg_pnl_bps"],
                 "avg_cost": m["avg_cost"], "max_dd_pct": m["max_dd_pct"]}
                for sid, m in ranked[:2]
            ],
            "all": {sid: {"avg_pnl_bps": m["avg_pnl_bps"], "rounds": m["rounds"], "win_rate": m["win_rate"]}
                    for sid, m in row.items()},
        }

    bucket_summary = {}
    for b in BUCKETS:
        syms = [s for s, bk in sym_bucket.items() if bk == b]
        if not syms:
            continue
        bucket_summary[b] = {
            "symbols": syms,
            "symbol_days": sum(len(frames[s]) for s in syms),
            "profile_avg": {k: round(float(np.mean([sym_profile[s][k] for s in syms])), 4)
                            for k in ("ac1", "er", "vol_bps", "range")},
        }

    return {
        "meta": {
            "task": "P1-1 做T策略族离线评价",
            "constraints": {"base_notional": BASE_NOTIONAL, "step_notional": STEP_NOTIONAL,
                            "max_rounds": MAX_ROUNDS, "t1": True,
                            "open_fallback": "分钟源无 open 列，用首根 close 代开盘价"},
            "cost": asdict(cost),
            "asset_type": asset_type,
        },
        "availability": availability,
        "buckets": bucket_summary,
        "matrix": matrix,
        "per_symbol": tops,
        "day_results": days_out,
    }


# ── 在线缓存与个股视图 ───────────────────────────────────
_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_TTL = 600.0


def compute_lab(data_dir, asset_type: str = "stock", ttl: float = _CACHE_TTL) -> dict:
    """带缓存的全量矩阵计算（分钟分区只增不减，10 分钟内不重算）。"""
    import time

    key = f"{data_dir}|{asset_type}"
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    res = evaluate(Path(data_dir), asset_type)
    _CACHE[key] = (now, res)
    return res


def invalidate_lab_cache() -> None:
    _CACHE.clear()


def lab_for_symbol(res: dict, symbol: str) -> dict:
    """单票视图：画像桶、Top2 推荐、同类票（同桶）全部策略统计。"""
    sym = (symbol or "").strip().upper()
    item = res.get("per_symbol", {}).get(sym)
    if not item:
        return {"symbol": sym, "available": False,
                "reason": "该票不在当前分钟样本池（未落盘或分钟数据不足）"}
    bucket = item["bucket"]
    peer = {}
    for sid, row in res["matrix"].items():
        m = row.get(bucket)
        if m:
            peer[sid] = {
                "name": m["name"], "family": m["family"], "dates": m["dates"],
                "rounds": m["rounds"], "win_rate": m["win_rate"],
                "avg_pnl_bps": m["avg_pnl_bps"], "max_dd_pct": m["max_dd_pct"],
                "confidence": m["confidence"],
            }
    return {
        "symbol": sym, "available": True, "bucket": bucket,
        "profile": item["profile"], "top": item["top"], "peer": peer,
        "all": item["all"],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="做T策略族离线评价")
    ap.add_argument("--data-dir", default="/app/data")
    ap.add_argument("--asset-type", default="stock", choices=["stock", "etf"])
    ap.add_argument("--out", default="/tmp/t_strategy_lab.json")
    ap.add_argument("--include-days", action="store_true")
    args = ap.parse_args()
    res = evaluate(Path(args.data_dir), args.asset_type, include_days=args.include_days)
    Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "availability": {k: v for k, v in res["availability"].items() if k != "dates_covered"},
        "buckets": {k: {"n": len(v["symbols"]), "symbol_days": v["symbol_days"]}
                    for k, v in res["buckets"].items()},
        "strategies": len(STRATEGIES),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
