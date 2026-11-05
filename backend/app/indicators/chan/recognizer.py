"""缠论结构识别适配层（阶段 2，识别引擎模式）。

职责边界：
- 只做「识别」：读现有日K parquet → czsc 批量识别 → 输出标准化「当日缠论状态快照」
  （每标的当日一行：分型/末笔/中枢状态 + 基础规则信号），写入 kline_daily_chan/ 分区。
- 不引入 CzscTrader 流式交易器、不依赖 wbt 回测、不引入 lightweight-charts。
- czsc 未安装（镜像未重建）时整体降级为空输出，不阻断现有 pipeline。

数据口径（2026-11-04 实测）：
- 日K 列：symbol/close/open/high/low/volume/amount/quote_ts(Int64 ms)/date(Date)
- 早期分区缺 quote_ts 时回退 date 列；volume 类型不一需统一 cast Float64
- czsc.format_standard_kline 接收 pandas DataFrame；fx.mark 为 Mark.G/D 枚举
- 全市场 ~5,600 标的 × 150 日识别约 20s
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path

import polars as pl

logger = logging.getLogger(__name__)

# czsc 是否可用（未安装时降级为空输出，不拖垮现有功能）
try:
    from czsc import CZSC, Freq, Mark, format_standard_kline  # noqa: F401

    _CZSC_AVAILABLE = True
except Exception:  # noqa: BLE001
    _CZSC_AVAILABLE = False

# ── 输出分区名 ─────────────────────────────────────────────
CHAN_DIRNAME = "kline_daily_chan"

# ── 识别 warmup 窗口（日）── 满足 czsc 分型/笔形成的最小历史
WARMUP_DAYS = 150

# ── 快照列（join 到 enriched 后供 SQL 条件/评分引用）─────────
# 状态列（客观识别结果）
CHAN_STATE_COLS: tuple[str, ...] = (
    "chan_fx_mark",        # 当前最新分型方向: G(顶)/D(底)/None
    "chan_fx_dt",          # 最新分型日期
    "chan_fx_price",       # 最新分型价格
    "chan_bi_direction",   # 末笔方向: up/down/None
    "chan_bi_a_dt",        # 末笔起点日期
    "chan_bi_b_dt",        # 末笔终点日期
    "chan_bi_a_price",     # 末笔起点价格
    "chan_bi_b_price",     # 末笔终点价格
    "chan_bi_len",         # 末笔长度(构成 K 线数)
    "chan_zs_count",       # 已确认中枢数量
    "chan_last_zs_high",   # 最新中枢上沿
    "chan_last_zs_low",    # 最新中枢下沿
    "chan_low_60d",        # 识别窗口内 60 日最低价（供底部判定）
)

# 规则信号列（bool；口径明确、可复现，观察期后可换 czsc 官方信号）
CHAN_SIGNAL_COLS: tuple[str, ...] = (
    "signal_chan_buy_1",      # 简化1买: 最新分型为底分型 且 末笔向下（下跌笔结束+底部确认）
    "signal_chan_zs_breakout",  # 中枢突破: 当日收盘 > 最新中枢上沿 且 前收 <= 上沿
    "signal_chan_bottom_bi",   # 底部笔起跳: 末笔向上 且 末笔起点 <= 60日最低*1.02
)

CHAN_ALL_COLS: tuple[str, ...] = CHAN_STATE_COLS + CHAN_SIGNAL_COLS


def available() -> bool:
    """czsc 是否已安装可用。"""
    return _CZSC_AVAILABLE


def _read_daily_window(data_dir: Path | str, end_date: date, days: int = WARMUP_DAYS) -> pl.DataFrame:
    """读 [end-days, end] 全市场日K，映射为 czsc 标准列（兼容缺列/类型不一分区）。"""
    data_dir = Path(data_dir)
    daily_dir = data_dir / "kline_daily"
    if not daily_dir.exists():
        return pl.DataFrame()

    parts = sorted(p for p in daily_dir.glob("date=*/part.parquet"))
    cutoff = (end_date - timedelta(days=days)).isoformat()
    end = end_date.isoformat()
    parts = [p for p in parts if cutoff <= p.parent.name.split("=")[1] <= end]
    parts = parts[-days * 3:]  # 上限保护（最多 days*3 个自然日）

    frames = []
    for p in parts:
        df = pl.read_parquet(p)
        if df.height == 0 or "symbol" not in df.columns:
            continue
        for c in ("quote_ts", "date"):
            if c not in df.columns:
                dtype = pl.Int64 if c == "quote_ts" else pl.Date
                df = df.with_columns(pl.lit(None, dtype=dtype).alias(c))
        frames.append(
            df.select(["symbol", "close", "open", "high", "low", "volume", "amount", "quote_ts", "date"])
            .with_columns([pl.col("volume").cast(pl.Float64), pl.col("amount").cast(pl.Float64)])
        )
    if not frames:
        return pl.DataFrame()

    raw = pl.concat(frames)
    return raw.with_columns([
        pl.when(pl.col("quote_ts").is_not_null())
        .then(pl.col("quote_ts").cast(pl.Datetime("ms")))
        .otherwise(pl.col("date").cast(pl.Datetime("us")))
        .alias("dt"),
        pl.col("volume").alias("vol"),
    ]).select(["symbol", "dt", "open", "close", "high", "low", "vol", "amount"]).sort(["symbol", "dt"])


def _snapshot_for_symbol(std: pl.DataFrame) -> pl.DataFrame | None:
    """单标的 CZSC 识别 → 当日状态快照行（1 行）。"""
    import czsc

    if std.height < 30:  # 数据不足无法形成有效结构
        return None

    c = CZSC(format_standard_kline(std.to_pandas(), freq=czsc.Freq.D))

    row: dict = {"symbol": std["symbol"][0], "date": std["dt"][-1].date()}
    for col in CHAN_ALL_COLS:
        row[col] = None

    # 最新分型
    if c.fx_list:
        fx = c.fx_list[-1]
        row["chan_fx_mark"] = fx.mark.value if hasattr(fx.mark, "value") else str(fx.mark)
        row["chan_fx_dt"] = fx.dt.date() if hasattr(fx.dt, "date") else fx.dt
        row["chan_fx_price"] = float(fx.fx)

    # 末笔
    if c.bi_list:
        bi = c.bi_list[-1]
        row["chan_bi_direction"] = bi.direction.value if hasattr(bi.direction, "value") else str(bi.direction)
        for key, fx in (("chan_bi_a_dt", bi.fx_a), ("chan_bi_a_price", bi.fx_a), ("chan_bi_b_dt", bi.fx_b), ("chan_bi_b_price", bi.fx_b)):
            if key.endswith("_dt"):
                row[key] = fx.dt.date() if hasattr(fx.dt, "date") else fx.dt
            else:
                row[key] = float(fx.fx)
        row["chan_bi_len"] = int(len(bi.bars)) if bi.bars else None

    # 中枢 (czsc 1.0.2: zg=上沿, zd=下沿; 0.9 的 high/low 已改)
    row["chan_zs_count"] = int(len(c.zs_list)) if c.zs_list else 0
    if c.zs_list:
        zs = c.zs_list[-1]
        row["chan_last_zs_high"] = float(getattr(zs, "zg", None) or 0) or None
        row["chan_last_zs_low"] = float(getattr(zs, "zd", None) or 0) or None

    # 60 日最低（底部判定基准）
    row["chan_low_60d"] = float(std["low"].tail(60).min())

    # ── 规则信号（口径明确）──────────────────────────────
    mark = row["chan_fx_mark"]
    bi_dir = row["chan_bi_direction"]
    low60 = row["chan_low_60d"] or 0.0
    close = float(std["close"][-1])
    prev_close = float(std["close"][-2]) if std.height >= 2 else None

    # 简化1买: 最新分型为底分型 且 末笔向下 → 下跌笔在底分型处结束
    row["signal_chan_buy_1"] = bool(mark == "底分型" and bi_dir == "向下")

    # 中枢突破: 当日收盘 > 中枢上沿 且 前收 <= 上沿
    zs_high = row["chan_last_zs_high"]
    if zs_high and prev_close is not None:
        row["signal_chan_zs_breakout"] = bool(close > zs_high and prev_close <= zs_high)
    else:
        row["signal_chan_zs_breakout"] = False

    # 底部笔起跳: 末笔向上 且 笔起点接近 60 日最低（±2%）
    bi_a = row["chan_bi_a_price"]
    if bi_dir == "向上" and bi_a and low60:
        row["signal_chan_bottom_bi"] = bool(bi_a <= low60 * 1.02)
    else:
        row["signal_chan_bottom_bi"] = False

    return pl.DataFrame([row])


def recognize_all(
    data_dir: Path | str,
    end_date: date,
    symbols: list[str] | None = None,
) -> pl.DataFrame:
    """全市场（或指定标的）批量识别，返回当日快照 DataFrame（未落盘）。"""
    if not _CZSC_AVAILABLE:
        logger.warning("czsc 未安装，缠论识别降级为空输出")
        return pl.DataFrame()

    data_dir = Path(data_dir)
    std = _read_daily_window(data_dir, end_date)
    if std.is_empty():
        return pl.DataFrame()
    if symbols:
        std = std.filter(pl.col("symbol").is_in(symbols))

    rows = []
    for sym, grp in std.group_by("symbol"):
        try:
            snap = _snapshot_for_symbol(grp.sort("dt"))
            if snap is not None:
                rows.append(snap)
        except Exception as e:  # noqa: BLE001
            logger.warning("chan recognize %s failed: %s", sym[0], e)
    if not rows:
        return pl.DataFrame()
    return pl.concat(rows)


def publish_chan(
    data_dir: Path | str,
    end_date: date,
    symbols: list[str] | None = None,
) -> Path | None:
    """识别并落盘 kline_daily_chan/date=.../part.parquet。返回分区路径或 None。"""
    data_dir = Path(data_dir)
    snap = recognize_all(data_dir, end_date, symbols)
    if snap.is_empty():
        return None
    out_dir = data_dir / CHAN_DIRNAME / f"date={end_date.isoformat()}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "part.parquet"
    snap.write_parquet(out)
    logger.info("chan 快照落盘: %s, %d 标的", out, snap.height)
    return out


def load_chan_snapshot(data_dir: Path | str, target_date: date) -> pl.DataFrame:
    """读指定日期的缠论快照（无则回退 ≤ target_date 的最近分区；再无可返回空 DataFrame）。

    盘后管道在最新交易日生成快照; 页面 as_of 可能领先快照一个交易日 (当日未收盘),
    此时回退最近可用分区, 保证 chan 状态列不因日期错位整体置空。
    """
    p = Path(data_dir) / CHAN_DIRNAME / f"date={target_date.isoformat()}" / "part.parquet"
    if not p.exists():
        parts_dir = Path(data_dir) / CHAN_DIRNAME
        if parts_dir.exists():
            candidates = []
            for d in parts_dir.iterdir():
                name = d.name
                if not name.startswith("date="):
                    continue
                try:
                    candidates.append((date.fromisoformat(name[5:]), d))
                except ValueError:
                    continue
            if candidates:
                latest = max((d for d, _ in candidates if d <= target_date), default=None)
                if latest is not None:
                    p = Path(data_dir) / CHAN_DIRNAME / f"date={latest.isoformat()}" / "part.parquet"
        if not p.exists():
            return pl.DataFrame()
    try:
        return pl.read_parquet(p)
    except Exception as e:  # noqa: BLE001
        logger.warning("读 chan 快照失败 %s: %s", p, e)
        return pl.DataFrame()


def series_for_symbol(
    data_dir: Path | str,
    symbol: str,
    end_date: date,
    days: int = WARMUP_DAYS,
) -> dict | None:
    """单标的逐日缠论结构序列（阶段 3 前端 K 线叠加用）。

    返回窗口内全部 分型(fx)/笔(bi)/中枢(zs) 的扁平结构 + 最新日状态快照；
    数据不足(<30 根)或 czsc 未装时返回 None。
    """
    if not _CZSC_AVAILABLE:
        logger.warning("czsc 未安装，缠论序列降级为空")
        return None

    import czsc

    std = _read_daily_window(data_dir, end_date, days).filter(pl.col("symbol") == symbol).sort("dt")
    if std.height < 30:
        return None

    c = CZSC(format_standard_kline(std.to_pandas(), freq=czsc.Freq.D))

    def _d(v) -> str:
        """Timestamp/datetime/date → 'YYYY-MM-DD'（K 线轴按日期对齐，非 0 时刻归一）。"""
        if hasattr(v, "date"):
            d = v.date()
            return d.isoformat() if hasattr(d, "isoformat") else str(d)
        return str(v)[:10]

    fx = [
        {"dt": _d(f.dt), "type": f.mark.value if hasattr(f.mark, "value") else str(f.mark), "price": float(f.fx)}
        for f in c.fx_list
    ]
    bi = [
        {
            "a_dt": _d(b.fx_a.dt), "a_price": float(b.fx_a.fx),
            "b_dt": _d(b.fx_b.dt), "b_price": float(b.fx_b.fx),
            "direction": b.direction.value if hasattr(b.direction, "value") else str(b.direction),
        }
        for b in c.bi_list
    ]
    zs = [
        {"start": _d(z.sdt), "end": _d(z.edt), "zg": float(z.zg), "zd": float(z.zd)}
        for z in c.zs_list
    ]

    snap = _snapshot_for_symbol(std)
    return {
        "symbol": symbol,
        "end_date": end_date.isoformat(),
        "dates": [str(x)[:10] for x in std["dt"]],
        "fx": fx,
        "bi": bi,
        "zs": zs,
        "snapshot": snap.to_dicts()[0] if snap is not None else None,
    }
