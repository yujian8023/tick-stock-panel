"""做T分时信号 — 动态自适应阈值（A档）。

定位: 个股分时图上叠加做T买卖点提示 (纯只读, 不回测不落盘不执行)。
规则: 动态偏离阈值 = 基准值 × 波动系数 × 大盘系数 × 竞价系数 × 量比系数
      (各系数 clamp 防极端), 见《做T分时信号-A档需求.md》7.1 已确认口径。

动态维度 (全部使用已有本地数据):
- 波动系数: 近5日平均振幅% ÷ 3, clamp [0.6, 1.6]
- 大盘系数: 情绪周期 state (weak 1.2 / lean_weak 1.1 / range 1.0 /
            lean_strong 0.9 / strong 0.8) × 上证当日涨跌修正 (<-1% ×1.1, >+1% ×0.9),
            clamp [0.7, 1.4]
- 竞价系数: 高开>2% → 卖T 1.2 (高抛区放宽); 低开>2% → 买T 0.8 (低吸区收紧);
            竞价爆量(auction_scan 强度≥15) → 双方向 1.2
- 量比系数: 当前累计量 / 近5日同时刻累计量均值; >2 → 1.2, <0.8 → 0.7

触发: 右侧确认(默认开) — 买T跌破低吸区后站回均价确认; 卖T升破高抛区后回落跌破均价确认。
防误判: 开盘09:30-09:35不触发 / 尾盘14:45后不触发 / 冷却15分钟 / 单日上限8次。

参数可被全局 preferences (t_signal_*) 覆盖, 前端设置页可调。
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl

from app.market_time import cn_today, in_continuous_session
from app.services import kline_sync, preferences

logger = logging.getLogger(__name__)

# ───────────────────── 默认参数 (可被 preferences 覆盖) ─────────────────────

DEFAULTS = {
    "t_signal_style": "standard",          # conservative / standard / aggressive
    "t_signal_base_pct": 2.0,              # 基准偏离阈值 %
    "t_signal_right_confirm": True,        # 右侧确认 (买T站回均价 / 卖T跌破均价)
    "t_signal_cooldown_min": 15,           # 同方向冷却分钟
    "t_signal_max_per_day": 8,             # 单日信号上限
    "t_signal_open_filter": True,          # 09:30-09:35 不触发
    "t_signal_tail_filter": True,          # 14:45 后不触发
}

# 风格预设 → 整体阈值倍数
STYLE_MULTIPLIER = {
    "conservative": 1.2,
    "standard": 1.0,
    "aggressive": 0.8,
}

# 情绪周期 state → 大盘系数
STATE_COEF = {
    "weak": 1.2,
    "lean_weak": 1.1,
    "range": 1.0,
    "lean_strong": 0.9,
    "strong": 0.8,
}

_THRESH_CLAMP = (0.5, 8.0)   # 最终阈值 % clamp
_VOL_COEF_CLAMP = (0.6, 1.6)
_MKT_COEF_CLAMP = (0.7, 1.4)

_OPEN_FILTER_AFTER = "09:35:00"   # 开盘过滤: 该时刻起才可触发
_TAIL_FILTER_BEFORE = "14:45:00"  # 尾盘过滤: 该时刻后不触发新信号

_INDEX_SYMBOL = "000001.SH"       # 上证综指 (大盘当日涨跌修正)


def _cfg(key: str):
    """读取配置 (preferences 覆盖默认)。"""
    prefs = preferences.load()
    v = prefs.get(key)
    if v is None:
        return DEFAULTS[key]
    return v


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


_ST_NAMES_CACHE: dict[str, str] = {}


def _is_st_or_delisted(repo, data_dir: Path, symbol: str) -> bool:
    """ST / 退市警示股排除 (维表 symbol→name, 与 auction_scan 同源)。"""
    try:
        if symbol not in _ST_NAMES_CACHE:
            inst_dir = data_dir / "instruments"
            if inst_dir.exists():
                rows = repo.execute_all(
                    "SELECT symbol, name FROM read_parquet(?, union_by_name=true)",
                    [str(inst_dir / "**" / "*.parquet")],
                )
                _ST_NAMES_CACHE.update({r[0]: str(r[1]) for r in rows if r[0] and r[1]})
        name = _ST_NAMES_CACHE.get(symbol, "")
        return any(k in name for k in ("ST", "退", "*ST", "S*ST"))
    except Exception as e:  # noqa: BLE001
        logger.warning("做T ST排除维表读取失败: %s", e)
        return False


# ───────────────────── 各动态维度计算 ─────────────────────

def _recent_amplitude_pct(repo, symbol: str, trade_date: date) -> float:
    """近5个交易日平均振幅% ((高-低)/前收盘)。无数据返回 3.0 (中性)。"""
    start = trade_date - timedelta(days=12)
    end = trade_date - timedelta(days=1)
    try:
        df = repo.get_daily(symbol, start, end, columns=["date", "open", "high", "low", "close"])
    except Exception:  # noqa: BLE001
        return 3.0
    if df is None or df.is_empty():
        return 3.0
    df = df.sort("date")
    closes = df["close"].to_list()
    amps: list[float] = []
    for i in range(1, len(df)):
        prev = closes[i - 1]
        if not prev or prev <= 0:
            continue
        high = df["high"][i]
        low = df["low"][i]
        if high is None or low is None:
            continue
        amps.append((float(high) - float(low)) / float(prev) * 100.0)
    amps = amps[-5:]
    if not amps:
        return 3.0
    return sum(amps) / len(amps)


def _market_coef(repo, data_dir: Path, trade_date: date) -> float:
    """大盘系数 = 情绪周期 state 系数 × 上证当日涨跌修正, clamp。"""
    coef = 1.0
    try:
        from app.services import regime_builder
        df = regime_builder.load_regime_history(data_dir)
        if df is not None and not df.is_empty():
            latest = df.sort("date", descending=True).head(1)
            state = str(latest["state"][0]) if "state" in latest.columns else "range"
            coef *= STATE_COEF.get(state, 1.0)
    except Exception as e:  # noqa: BLE001
        logger.warning("做T 大盘系数 regime 读取失败: %s", e)

    try:
        rows = repo.execute_all(
            "SELECT date, close FROM kline_index_daily "
            "WHERE symbol = ? ORDER BY date DESC LIMIT 2",
            (_INDEX_SYMBOL,),
        )
        if len(rows) >= 2 and rows[1][1]:
            prev = float(rows[1][1])
            cur = float(rows[0][1])
            if prev > 0 and str(rows[0][0]) == str(trade_date):
                pct = (cur - prev) / prev * 100.0
                if pct < -1.0:
                    coef *= 1.1
                elif pct > 1.0:
                    coef *= 0.9
    except Exception as e:  # noqa: BLE001
        logger.warning("做T 大盘系数指数涨跌读取失败: %s", e)

    return _clamp(coef, _MKT_COEF_CLAMP[0], _MKT_COEF_CLAMP[1])


def _auction_coef(repo, data_dir: Path, symbol: str, trade_date: date) -> tuple[float, float]:
    """竞价系数 → (买T系数, 卖T系数)。

    - 高开 > 2%: 卖T 1.2 (冲高回落概率高, 高抛区放宽)
    - 低开 > 2%: 买T 0.8 (低开一步到位, 低吸区收紧)
    - 竞价爆量 (auction_scan 强度≥15): 双方向 1.2
    """
    buy_c, sell_c = 1.0, 1.0
    prev_close = None
    today_open = None
    try:
        df = repo.get_daily(symbol, trade_date - timedelta(days=5), trade_date,
                            columns=["date", "open", "close"])
        if df is not None and not df.is_empty():
            df = df.sort("date")
            dates = df["date"].to_list()
            if dates and str(dates[-1]) == str(trade_date):
                today_open = df["open"][-1]
                if len(dates) >= 2:
                    prev_close = df["close"][-2]
    except Exception:  # noqa: BLE001
        pass

    if today_open and prev_close and prev_close > 0:
        gap = (float(today_open) - float(prev_close)) / float(prev_close) * 100.0
        if gap > 2.0:
            sell_c = 1.2
        elif gap < -2.0:
            buy_c = 0.8

    # 竞价爆量: auction_scan 当日落盘命中且强度≥15
    try:
        from app.services.auction_scan import _scan_path, _read_scan
        p = _scan_path(data_dir, trade_date)
        scan = _read_scan(p) if p.exists() else None
        if scan and scan.get("items"):
            for it in scan["items"]:
                if it.get("symbol") == symbol and float(it.get("intensity_pct", 0)) >= 15.0:
                    buy_c = sell_c = 1.2
                    break
    except Exception as e:  # noqa: BLE001
        logger.warning("做T 竞价爆量读取失败: %s", e)

    return buy_c, sell_c


def _volume_ratio(repo, symbol: str, trade_date: date, minute_df: pl.DataFrame) -> float:
    """量比 = 当日截至最新分钟的累计量 / 近5交易日同时刻累计量均值。

    无历史分钟数据返回 1.0 (中性)。
    """
    if minute_df is None or minute_df.is_empty():
        return 1.0
    cur_time = minute_df["datetime"].max()
    cur_cum = float(minute_df["volume"].sum())
    if cur_time is None:
        return 1.0

    start = trade_date - timedelta(days=12)
    try:
        hist = repo.get_minute_range([symbol], start, trade_date - timedelta(days=1), asset_type="stock")
    except Exception:  # noqa: BLE001
        return 1.0
    if hist is None or hist.is_empty():
        return 1.0

    hist = hist.filter(pl.col("datetime") <= cur_time)
    if hist.is_empty():
        return 1.0

    # 按自然日分组 (get_minute_range 无 date 列, 用 datetime 的日期部分)
    by_day = hist.with_columns(pl.col("datetime").dt.date().alias("_day")).group_by("_day").agg(
        pl.col("volume").sum()
    ).sort("_day")
    vols: list[float] = [float(r[1]) for r in by_day.iter_rows() if r[1] and float(r[1]) > 0]
    vols = vols[-5:]
    if not vols:
        return 1.0
    base = sum(vols) / len(vols)
    if base <= 0:
        return 1.0
    return cur_cum / base


# ── 当日系数缓存 ────────────────────────────────────────
# _recent_amplitude_pct / _market_coef / _auction_coef 各自要扫日线或竞价分区,
# 单次合计 ~5-15s。回放剧场会用不同阈值重算同一票同一天多次, 不缓存会等十几秒。
_DAY_COEF_CACHE: dict[tuple[str, str, str], tuple[float, float, float, float, float]] = {}
_DAY_COEF_TTL = 600.0


def _day_coefficients(repo, data_dir: Path, symbol: str, trade_date: date) -> tuple[float, float, float, float]:
    """当日慢系数（波动/大盘/竞价），按 (symbol, date) 缓存 600s。

    _recent_amplitude_pct / _market_coef / _auction_coef 各自要扫日线或竞价分区,
    单次合计 ~5-15s；回放剧场会用不同阈值重算同一票同一天多次，必须缓存。
    """
    key = (str(data_dir), symbol, trade_date.isoformat())
    now = time.time()
    hit = _DAY_COEF_CACHE.get(key)
    if hit and now - hit[0] < _DAY_COEF_TTL:
        return hit[1], hit[2], hit[3], hit[4]
    vol_c = _clamp(_recent_amplitude_pct(repo, symbol, trade_date) / 3.0,
                   _VOL_COEF_CLAMP[0], _VOL_COEF_CLAMP[1])
    mkt_c = _market_coef(repo, data_dir, trade_date)
    buy_ac, sell_ac = _auction_coef(repo, data_dir, symbol, trade_date)
    if len(_DAY_COEF_CACHE) > 512:
        _DAY_COEF_CACHE.clear()
    _DAY_COEF_CACHE[key] = (now, vol_c, mkt_c, buy_ac, sell_ac)
    return vol_c, mkt_c, buy_ac, sell_ac


def _coef_snapshot(style: str, base_pct: float, vol_c: float, mkt_c: float,
                   buy_ac: float, sell_ac: float, volr_c: float,
                   buy_th: float, sell_th: float) -> dict:
    return {
        "style": style,
        "base_pct": round(base_pct, 2),
        "volatility_coef": round(vol_c, 2),
        "market_coef": round(mkt_c, 2),
        "auction_coef_buy": round(buy_ac, 2),
        "auction_coef_sell": round(sell_ac, 2),
        "volume_ratio_coef": round(volr_c, 2),
        "buy_threshold_pct": round(buy_th, 2),
        "sell_threshold_pct": round(sell_th, 2),
    }


# ───────────────────── 主入口 ─────────────────────

def compute_t_signals(repo, data_dir: Path, symbol: str, trade_date: date, capset=None,
                      meta: dict | None = None,
                      base_pct_override: float | None = None) -> tuple[list[dict], dict]:
    """计算当日做T信号。

    返回 (signals, coefficients_snapshot); 无数据返回 ([] , {})。
    signals: [{time, side: 'buy'|'sell', price, reason, coefficients}]

    base_pct_override: 仅回放/调试用。给定后覆盖配置里的基准偏离百分比，
        不写回配置；线上信号仍按用户在设置里的值计算。

    meta: 传入 dict 时填充数据可用性信息（供前端做「断供/延迟」提示）:
        minute_bars  本次用到的分钟条数
        live_fetch   是否盘中实时拉取（否则读本地分区）
        last_bar_at  最后一根分钟K的时间（YYYY-MM-DD HH:MM:SS，无数据时不写）
        last_bar_time 同上，仅 HH:MM
        stale_reason 无数据时的原因（st_or_delisted / no_minute_data）
    """
    style = str(_cfg("t_signal_style") or "standard")
    base_pct = float(_cfg("t_signal_base_pct") or 2.0)
    if base_pct_override is not None:
        base_pct = float(base_pct_override)
    right_confirm = bool(_cfg("t_signal_right_confirm"))
    cooldown_min = int(_cfg("t_signal_cooldown_min") or 15)
    max_per_day = int(_cfg("t_signal_max_per_day") or 8)
    open_filter = bool(_cfg("t_signal_open_filter"))
    tail_filter = bool(_cfg("t_signal_tail_filter"))

    # ST / 退市警示股不产生做T信号
    if _is_st_or_delisted(repo, data_dir, symbol):
        if meta is not None:
            meta["minute_bars"] = 0
            meta["live_fetch"] = False
            meta["stale_reason"] = "st_or_delisted"
        return [], {}

    style_mul = STYLE_MULTIPLIER.get(style, 1.0)

    today = cn_today()
    live = bool(trade_date == today and in_continuous_session() and capset is not None)
    if live:
        # 盘中: 与详情分时图同源, 实时拉取当日分钟K (不落盘), 保证做T标记与图上一致
        minute_df = kline_sync.fetch_minute_single(
            symbol, trade_date, asset_type="stock", capset=capset, raw_basis=False,
        )
    else:
        minute_df = repo.get_minute(symbol, trade_date, asset_type="stock")
    if minute_df is None or minute_df.is_empty():
        if meta is not None:
            meta["minute_bars"] = 0
            meta["live_fetch"] = live
            meta["stale_reason"] = "no_minute_data"
        return [], {}

    # 分时均价 (VWAP): 优先 amount 列, 缺失用 close×volume 近似
    if "amount" not in minute_df.columns:
        minute_df = minute_df.with_columns((pl.col("close") * pl.col("volume")).alias("amount"))
        vfactor = 1.0  # 自适应口径: amount 由 close×volume 合成, 单位天然一致
    else:
        # 量单位探测: stock-sdk 分钟 volume 是「手」(100 股), 也有源给「股」。
        # 用 amount/(volume*close)≈100 判定手; 不做这一步会把均价放大 100 倍,
        # 导致右侧确认模式下 price 永远「低于均价」, 全天零信号(2026-12 实测踩到)。
        try:
            vol = minute_df["volume"].to_numpy().astype(float)
            amt = minute_df["amount"].to_numpy().astype(float)
            px = minute_df["close"].to_numpy().astype(float)
            denom = float((vol * px).sum())
            vfactor = 100.0 if denom > 0 and float(amt.sum()) / denom > 10.0 else 1.0
        except Exception:  # noqa: BLE001
            vfactor = 100.0
    minute_df = minute_df.with_columns(
        (pl.col("amount").cum_sum() / (pl.col("volume").cum_sum() * vfactor)).alias("avg_price")
    ).sort("datetime")

    if meta is not None:
        meta["minute_bars"] = minute_df.height
        meta["live_fetch"] = live
        meta["vwap_unit_factor"] = vfactor
        last_dt = minute_df["datetime"][-1]
        meta["last_bar_at"] = last_dt.strftime("%Y-%m-%d %H:%M:%S")
        meta["last_bar_time"] = last_dt.strftime("%H:%M")

    vol_c, mkt_c, buy_ac, sell_ac = _day_coefficients(repo, data_dir, symbol, trade_date)
    volr_c_raw = _volume_ratio(repo, symbol, trade_date, minute_df)
    if volr_c_raw > 2.0:
        volr_c = 1.2
    elif volr_c_raw < 0.8:
        volr_c = 0.7
    else:
        volr_c = 1.0

    buy_th = _clamp(base_pct * style_mul * vol_c * mkt_c * buy_ac * volr_c,
                    _THRESH_CLAMP[0], _THRESH_CLAMP[1])
    sell_th = _clamp(base_pct * style_mul * vol_c * mkt_c * sell_ac * volr_c,
                     _THRESH_CLAMP[0], _THRESH_CLAMP[1])

    snapshot = _coef_snapshot(style, base_pct, vol_c, mkt_c, buy_ac, sell_ac, volr_c, buy_th, sell_th)

    # ── 逐分钟状态机 ──
    signals: list[dict] = []
    last_buy_at: datetime | None = None
    last_sell_at: datetime | None = None
    pending_buy: dict | None = None   # {"t": datetime, "price": float}
    pending_sell: dict | None = None

    for row in minute_df.iter_rows(named=True):
        t: datetime = row["datetime"]
        price = row["close"]
        avg = row["avg_price"]
        if price is None or avg is None or avg <= 0 or not (price > 0):
            continue
        tstr = t.strftime("%H:%M:%S")
        if open_filter and tstr < _OPEN_FILTER_AFTER:
            pending_buy = pending_sell = None
            continue
        if tail_filter and tstr >= _TAIL_FILTER_BEFORE:
            break
        if len(signals) >= max_per_day:
            break

        in_buy_zone = price < avg * (1 - buy_th / 100.0)
        in_sell_zone = price > avg * (1 + sell_th / 100.0)

        # 冷却: 同方向距上次信号不足 cooldown 分钟 — 丢弃该方向旧候选,
        # 冷却窗口内仅允许另一方向评估 (与"同方向冷却"语义一致)
        in_cd_buy = last_buy_at is not None and (t - last_buy_at).total_seconds() < cooldown_min * 60
        in_cd_sell = last_sell_at is not None and (t - last_sell_at).total_seconds() < cooldown_min * 60
        if in_cd_buy:
            pending_buy = None
        if in_cd_sell:
            pending_sell = None
        if in_cd_buy and in_cd_sell:
            continue

        # ── 买T (低吸) ──
        if not in_cd_buy:
            if right_confirm:
                # 进入低吸区记录候选 → 站回均价上方触发
                if in_buy_zone and pending_buy is None:
                    pending_buy = {"t": t, "price": price}
                elif pending_buy is not None and not in_buy_zone and price > avg:
                    signals.append({
                        "time": t.strftime("%H:%M"),
                        "side": "buy",
                        "price": round(float(price), 3),
                        "reason": f"跌破动态低吸区({buy_th:.2f}%)后站回均价, 低吸确认",
                        "coefficients": snapshot,
                    })
                    last_buy_at = t
                    pending_buy = None
            else:
                # 激进: 到位即触发
                if in_buy_zone and pending_buy is None:
                    pending_buy = {"t": t, "price": price}
                    signals.append({
                        "time": t.strftime("%H:%M"),
                        "side": "buy",
                        "price": round(float(price), 3),
                        "reason": f"价格进入动态低吸区({buy_th:.2f}%), 低吸触发",
                        "coefficients": snapshot,
                    })
                    last_buy_at = t
                    pending_buy = None

        # ── 卖T (高抛) ──
        if not in_cd_sell:
            if right_confirm:
                # 进入高抛区记录候选 → 回落跌破均价触发
                if in_sell_zone and pending_sell is None:
                    pending_sell = {"t": t, "price": price}
                elif pending_sell is not None and not in_sell_zone and price < avg:
                    signals.append({
                        "time": t.strftime("%H:%M"),
                        "side": "sell",
                        "price": round(float(price), 3),
                        "reason": f"升破动态高抛区({sell_th:.2f}%)后回落均价, 高抛确认",
                        "coefficients": snapshot,
                    })
                    last_sell_at = t
                    pending_sell = None
            else:
                # 激进: 到位即触发
                if in_sell_zone and pending_sell is None:
                    pending_sell = {"t": t, "price": price}
                    signals.append({
                        "time": t.strftime("%H:%M"),
                        "side": "sell",
                        "price": round(float(price), 3),
                        "reason": f"价格进入动态高抛区({sell_th:.2f}%), 高抛触发",
                        "coefficients": snapshot,
                    })
                    last_sell_at = t
                    pending_sell = None

    return signals, snapshot


# ───────────────────── 做T适配度画像 (P0-1) ─────────────────────
#
# 目标: 回答"这只票适不适合做T、适合哪一类做T", 而不只是标两个点。
# 口径 (全部来自近 5 个交易日 1 分钟数据, 分日计算不跨夜):
#   ac1        一阶自相关 (1 分钟收益 lag-1 Pearson)。负值越大越均值回归;
#              典型 A 股分钟收益 ac1 略负 (买卖价差反弹), 阈值取 -0.06 起算。
#   er         Kaufman 趋势效率 = |收盘-开盘| / Σ|逐分钟变动|。越接近 1 越单边。
#   vol_bps    分钟收益标准差 (bp)。<1bp 无波动无价差; 3-15bp 是做T甜区。
#   avg_range  近 5 日日均振幅% (日线口径, 复用 _recent_amplitude_pct)。
#
# 结论分档: >=70 适合 / 50-70 可做 / <50 不建议。分数为可解释加权, 非黑箱。
# 只输出研究结论与阈值建议, 不预测收益, 不构成投资建议。

_FIT_TTL_S = 60.0
_FIT_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_FIT_MIN_BARS_PER_DAY = 40
_FIT_MIN_DAYS = 3

_FIT_DISCLAIMER = "画像仅基于近 5 个交易日分钟数据统计，不构成投资建议"

_FIT_STRATEGY_LIB = {
    "grid": "网格做T",
    "bias": "乖离率BIAS回归",
    "boll": "布林带反转",
    "vwap": "VWAP均价回归",
    "open_rev": "开盘价回归",
    "rsi": "RSI超买超卖",
    "mom": "动量突破",
    "ma_cross": "双均线金叉",
    "late": "尾盘均值回归",
}


def _fit_minute_frame(repo, symbol: str, trade_date: date, days: int = 5) -> pl.DataFrame | None:
    """取近 N 个交易日分钟数据 (含当日已落库部分), 只保留连续竞价时段。"""
    start = trade_date - timedelta(days=days * 2 + 6)
    try:
        df = repo.get_minute_range([symbol], start, trade_date, asset_type="stock")
    except Exception as e:  # noqa: BLE001
        logger.warning("做T画像分钟读取失败 %s: %s", symbol, e)
        return None
    if df is None or df.is_empty() or "datetime" not in df.columns:
        return None
    df = df.with_columns(pl.col("datetime").dt.date().alias("_day")).sort("datetime")
    hhmm = pl.col("datetime").dt.strftime("%H:%M")
    df = df.filter((hhmm >= "09:30") & (hhmm <= "15:00"))
    if df.is_empty():
        return None
    day_list = sorted(df["_day"].unique().to_list())[-days:]
    return df.filter(pl.col("_day").is_in(day_list))


def _fit_day_stats(df_day: pl.DataFrame) -> dict | None:
    """单日: 收益序列 / ac1 分子分母 / ER / 波动率。"""
    closes = [float(x) for x in df_day["close"].to_list() if x is not None and float(x) > 0]
    if len(closes) < _FIT_MIN_BARS_PER_DAY:
        return None
    rets: list[float] = []
    for i in range(1, len(closes)):
        prev = closes[i - 1]
        r = closes[i] / prev - 1.0
        # 1 分钟内超过 ±8% 视为数据错误 (A 股分钟不可能), 丢弃
        if abs(r) > 0.08:
            continue
        rets.append(r)
    if len(rets) < _FIT_MIN_BARS_PER_DAY - 1:
        return None
    mean = sum(rets) / len(rets)
    dev = [r - mean for r in rets]
    var = sum(d * d for d in dev) / len(dev)
    std = var ** 0.5

    # lag-1 协方差 (仅本日内相邻分钟, 不跨夜)
    cov = sum(ret_i * ret_i1 for ret_i, ret_i1 in zip(rets[1:], rets[:-1]))
    lag_var = sum(ret_i1 * ret_i1 for ret_i1 in rets[:-1])
    ac1 = cov / lag_var if lag_var > 0 else 0.0

    # Kaufman 趋势效率
    path = sum(abs(closes[i] - closes[i - 1]) for i in range(1, len(closes)))
    net = abs(closes[-1] - closes[0])
    er = net / path if path > 0 else 0.0

    return {
        "bars": len(closes),
        "ac1": ac1,
        "er": er,
        "vol_bps": std * 10000.0,
        "intraday_range_pct": (max(closes) - min(closes)) / closes[0] * 100.0 if closes[0] else 0.0,
    }


def _fit_grade(score: float) -> tuple[str, str]:
    if score >= 70:
        return "good", "适合做T"
    if score >= 50:
        return "fair", "可做，需控制次数与止损"
    return "poor", "不建议做T"


def _fit_profile_label(profile: str) -> str:
    return {"mean_revert": "均值回归型", "trend": "趋势型", "mixed": "混合型"}.get(profile, "混合型")


def _fit_score(ac1: float, er: float, vol_bps: float, range_pct: float) -> tuple[float, dict]:
    """可解释加权: 回归性 35% + 震荡性 30% + 波动充足 20% + 振幅适中 15%。"""
    reg = _clamp(-ac1 / 0.12, 0.0, 1.0)          # ac1 <= -0.12 满分
    osc = _clamp((0.55 - er) / 0.45, 0.0, 1.0)   # er <= 0.10 满分, >= 0.55 归零

    if vol_bps <= 1.0:
        vol_s = 0.0
    elif vol_bps < 3.0:
        vol_s = (vol_bps - 1.0) / 2.0
    elif vol_bps <= 15.0:
        vol_s = 1.0
    elif vol_bps <= 25.0:
        vol_s = 1.0 - (vol_bps - 15.0) / 10.0 * 0.5
    else:
        vol_s = 0.5

    if range_pct <= 0:
        rng = 0.0
    elif range_pct < 1.5:
        rng = range_pct / 1.5 * 0.6
    elif range_pct <= 6.0:
        rng = 0.6 + (range_pct - 1.5) / 4.5 * 0.4
    elif range_pct <= 9.0:
        rng = 1.0 - (range_pct - 6.0) / 3.0 * 0.35
    else:
        rng = 0.55

    parts = {"reversion": round(reg, 3), "oscillation": round(osc, 3),
             "volatility": round(vol_s, 3), "range": round(rng, 3)}
    return 100.0 * (0.35 * reg + 0.30 * osc + 0.20 * vol_s + 0.15 * rng), parts


def _fit_recommend(profile: str, ac1: float, er: float, vol_bps: float,
                   range_pct: float, score: float) -> tuple[list[dict], dict, list[str]]:
    """按画像给策略方向与参数建议 (只给类型与粗参数, 不给收益承诺)。"""
    grid_pct = round(_clamp(range_pct * 0.2, 0.4, 2.0), 1)
    threshold_pct = round(_clamp(range_pct * 0.6, 0.8, 4.0), 1)
    suggest = {"grid_pct": grid_pct, "threshold_pct": threshold_pct}
    notes: list[str] = []

    if profile == "mean_revert":
        picks = [("grid", 0.88), ("bias", 0.84)]
        if er <= 0.25:
            picks.append(("boll", 0.80))
    elif profile == "trend":
        picks = [("mom", 0.62), ("ma_cross", 0.56)]
        notes.append("趋势型标的做逆势T容易被单边行情打穿，建议只顺势做、单日不超过 2 次")
    else:
        picks = [("vwap", 0.78), ("open_rev", 0.74)]
        if ac1 <= -0.04:
            picks.append(("rsi", 0.70))

    if vol_bps < 2.0:
        notes.append("分钟波动过小（<2bp），价差可能覆盖不了双边成本，做T性价比低")
    if range_pct >= 9.0:
        notes.append("日均振幅超过 9%，突破/跌停风险偏高，建议降低单笔仓位")
    if score < 50:
        notes.append("综合得分不足，若仍要做T建议只做尾盘回归、控制单日 1 次")

    strategies = [
        {"id": sid, "name": _FIT_STRATEGY_LIB[sid], "fit": fit}
        for sid, fit in picks[:3]
    ]
    return strategies, suggest, notes


def invalidate_fit_cache(symbol: str) -> int:
    """清掉某票所有交易日的画像缓存, 返回清除条数。

    分钟K补齐完成后必须调用: 否则之前算出的 "no_minute_data" 结论会被缓存
    继续返回最多 60s, 用户会看到 "正在补齐" 却迟迟不出画像。
    """
    sym = (symbol or "").strip().upper()
    keys = [k for k in list(_FIT_CACHE) if k[0].strip().upper() == sym]
    for k in keys:
        _FIT_CACHE.pop(k, None)
    return len(keys)


def compute_t_fit(repo, data_dir: Path, symbol: str, trade_date: date,
                  days: int = 5) -> dict:
    """做T适配度画像。样本不足时返回 {insufficient: True, ...}。"""
    cache_key = (symbol, str(trade_date))
    now = datetime.now().timestamp()
    hit = _FIT_CACHE.get(cache_key)
    if hit and now - hit[0] < _FIT_TTL_S:
        return hit[1]

    result: dict = {
        "symbol": symbol,
        "date": str(trade_date),
        "days": days,
        "disclaimer": _FIT_DISCLAIMER,
    }

    df = _fit_minute_frame(repo, symbol, trade_date, days)
    if df is None or df.is_empty():
        result.update({"insufficient": True, "reason": "no_minute_data"})
        _FIT_CACHE[cache_key] = (now, result)
        return result

    per_day: list[dict] = []
    last_day = None
    for day in sorted(df["_day"].unique().to_list()):
        stats = _fit_day_stats(df.filter(pl.col("_day") == day))
        if stats:
            per_day.append(stats)
            last_day = day

    if len(per_day) < _FIT_MIN_DAYS:
        result.update({"insufficient": True, "reason": "not_enough_days",
                       "metrics": {"days": len(per_day)}})
        _FIT_CACHE[cache_key] = (now, result)
        return result

    n = len(per_day)
    ac1 = sum(d["ac1"] for d in per_day) / n
    er = sum(d["er"] for d in per_day) / n
    vol_bps = sum(d["vol_bps"] for d in per_day) / n
    bars = sum(d["bars"] for d in per_day)
    # 振幅必须与画像同一窗口 (分钟数据覆盖的那 N 天), 不能改用日线最新 N 日,
    # 否则窗口外的行情会让 score 与阈值随查看日期漂移, 与 "近 5 个交易日" 标签不符。
    ranges = [d["intraday_range_pct"] for d in per_day if d.get("intraday_range_pct")]
    range_pct = sum(ranges) / len(ranges) if ranges else 0.0

    score, parts = _fit_score(ac1, er, vol_bps, range_pct)
    grade, verdict = _fit_grade(score)

    # 判定口径: ER 极低本身就是强震荡证据, 不必强求 ac1 同时低于 -0.06
    if (ac1 <= -0.04 and er <= 0.35) or er <= 0.15:
        profile = "mean_revert"
    elif er >= 0.55 and ac1 >= -0.02:
        profile = "trend"
    else:
        profile = "mixed"

    strategies, suggest, notes = _fit_recommend(profile, ac1, er, vol_bps, range_pct, score)
    if score >= 70 and profile == "mean_revert":
        notes.insert(0, f"分钟收益回归性较好（ac1 {ac1:+.2f}），适合以均价/均线为锚做低吸高抛")
    if er >= 0.55:
        notes.insert(0, f"日内趋势效率 {er:.2f}，单边行情居多，逆势做T的止损压力大")

    stale_days = (trade_date - last_day).days if last_day else 0
    if stale_days > 5:
        notes.insert(0, f"分钟数据截至 {last_day}（{stale_days} 天前），画像可能滞后")

    result.update({
        "insufficient": False,
        "score": round(score, 1),
        "grade": grade,
        "verdict": verdict,
        "profile": profile,
        "profile_label": _fit_profile_label(profile),
        "data_as_of": str(last_day) if last_day else None,
        "stale_days": stale_days,
        "metrics": {
            "ac1": round(ac1, 4),
            "er": round(er, 4),
            "vol_bps": round(vol_bps, 2),
            "avg_range_pct": round(range_pct, 2),
            "days": n,
            "bars": bars,
        },
        "score_parts": parts,
        "suggest": suggest,
        "strategies": strategies,
        "notes": notes[:3],
    })
    _FIT_CACHE[cache_key] = (now, result)
    return result
