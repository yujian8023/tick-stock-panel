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
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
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

# ── 确认库（只增不改，笔/中枢一旦让位即冻结）──────────────────
# 设计见 docs/chan-confirmed-structure-plan.md
CONFIRMED_DIRNAME = "chan_confirmed"
CONFIRMED_CONFLICT_DIRNAME = "chan_confirmed_conflicts"
CONFIRMED_SHARDS = 8  # 按 symbol CRC32 分片，避免每日重写单一大表

CONFIRMED_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.Utf8,
    "kind": pl.Utf8,        # bi / zs
    "a_dt": pl.Date,        # 笔起点日 / 中枢起始日
    "b_dt": pl.Date,        # 笔终点日 / 中枢结束日
    "a_price": pl.Float64,
    "b_price": pl.Float64,
    "direction": pl.Utf8,
    "zg": pl.Float64,
    "zd": pl.Float64,
    "confirm_dt": pl.Date,  # 该笔让位（首次进入非末位）的确认日
    "src_bi_len": pl.Int32,
}


def available() -> bool:
    """czsc 是否已安装可用。"""
    return _CZSC_AVAILABLE


def _read_daily_window(
    data_dir: Path | str,
    end_date: date,
    days: int = WARMUP_DAYS,
    symbols: list[str] | None = None,
) -> pl.DataFrame:
    """读截至 end_date、每个标的最近 days 根交易日 K 线，映射为 czsc 标准列。

    days 是交易日口径（P2 修正）：分区按自然日粗筛（1.8 倍 + 15 天，覆盖周末与长假），
    再按 symbol 取最近 days 根，避免此前「150 自然日 ≈ 105 根」导致中枢数量偏少。
    symbols 非空时在读取阶段下推过滤，单标的序列接口不必扫全市场。
    """
    data_dir = Path(data_dir)
    daily_dir = data_dir / "kline_daily"
    if not daily_dir.exists():
        return pl.DataFrame()

    parts = sorted(p for p in daily_dir.glob("date=*/part.parquet"))
    cal_days = int(days * 1.8) + 15
    cutoff = (end_date - timedelta(days=cal_days)).isoformat()
    end = end_date.isoformat()
    parts = [p for p in parts if cutoff <= p.parent.name.split("=")[1] <= end]
    parts = parts[-(cal_days + 10):]  # 上限保护

    frames = []

    def _load_part(p: Path) -> pl.DataFrame:
        df = pl.read_parquet(p)
        if symbols and "symbol" in df.columns:
            df = df.filter(pl.col("symbol").is_in(symbols))
        return df

    # 分区按日是一片，单标的窗口也要打开 ~270 个文件；并行读取把 500ms 级降到 130ms 级
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(parts)))) as ex:
        for df in ex.map(_load_part, parts):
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
    std = raw.with_columns([
        pl.when(pl.col("quote_ts").is_not_null())
        .then(pl.col("quote_ts").cast(pl.Datetime("ms")))
        .otherwise(pl.col("date").cast(pl.Datetime("us")))
        .alias("dt"),
        pl.col("volume").alias("vol"),
    ]).select(["symbol", "dt", "open", "close", "high", "low", "vol", "amount"]).sort(["symbol", "dt"])

    # 每个标的只保留最近 days 根（交易日口径）
    return (
        std.with_columns(pl.col("dt").rank("ordinal", descending=True).over("symbol").alias("_rk"))
        .filter(pl.col("_rk") <= days)
        .drop("_rk")
        .sort(["symbol", "dt"])
    )


def _confirmed_rows(c, symbol: str, confirm_dt: date) -> list[dict]:
    """从当日 CZSC 结构抽取「已让位」的笔与中枢（非末位），作为确认库待写入行。

    末位是进行中状态（会延伸/重划），不能冻结；非末位已让位，按方案在让位当日写死。
    首日建库会把窗口内全部非末位结构一次性 bootstrap 进来，之后只增量追加。
    """
    rows: list[dict] = []

    def _d(v):
        return v.date() if hasattr(v, "date") else v

    for b in c.bi_list[:-1]:
        rows.append({
            "symbol": symbol,
            "kind": "bi",
            "a_dt": _d(b.fx_a.dt),
            "b_dt": _d(b.fx_b.dt),
            "a_price": float(b.fx_a.fx),
            "b_price": float(b.fx_b.fx),
            "direction": b.direction.value if hasattr(b.direction, "value") else str(b.direction),
            "zg": None,
            "zd": None,
            "confirm_dt": confirm_dt,
            "src_bi_len": int(len(b.bars)) if b.bars else None,
        })
    for z in c.zs_list[:-1]:
        rows.append({
            "symbol": symbol,
            "kind": "zs",
            "a_dt": _d(z.sdt),
            "b_dt": _d(z.edt),
            "a_price": None,
            "b_price": None,
            "direction": None,
            "zg": float(z.zg),
            "zd": float(z.zd),
            "confirm_dt": confirm_dt,
            "src_bi_len": None,
        })
    return rows


def _snapshot_for_symbol(
    std: pl.DataFrame,
    confirm_dt: date | None = None,
) -> tuple[pl.DataFrame | None, list[dict]]:
    """单标的 CZSC 识别 → (当日状态快照行, 确认库待写入行)。"""
    import czsc

    if std.height < 30:  # 数据不足无法形成有效结构
        return None, []

    c = CZSC(format_standard_kline(std.to_pandas(), freq=czsc.Freq.D))
    symbol = std["symbol"][0]

    row: dict = {"symbol": symbol, "date": std["dt"][-1].date()}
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

    # 简化1买 (P4 收紧): 最新分型为底分型 + 末笔向下, 且
    #   ① 收盘距 60 日低点 ≤5%（真正在低位, 不是下跌途中任意一个分型）
    #   ② 收盘已从该底分型低点反弹 ≥1%（底部确认, 不是还在下跌）
    # 上证 883 采样实测: 精度 17.1% → 29.0%, 20 日胜率 51.1% → 54.5%
    fx_low = row["chan_fx_price"]
    row["signal_chan_buy_1"] = bool(
        mark == "底分型" and bi_dir == "向下"
        and low60 > 0 and close <= low60 * 1.05
        and fx_low is not None and close >= fx_low * 1.01
    )

    # 中枢突破 (P4 收紧): 收盘上穿中枢上沿且幅度 ≥1%（过滤贴线假突破）
    zs_high = row["chan_last_zs_high"]
    if zs_high and prev_close is not None:
        row["signal_chan_zs_breakout"] = bool(
            close > zs_high * 1.01 and prev_close <= zs_high
        )
    else:
        row["signal_chan_zs_breakout"] = False

    # 底部笔起跳 (P4 收紧): 末笔向上 + 起点接近 60 日最低（±2%）+
    #   已从起点涨 ≥3% + 笔已走 ≥5 根（确认真的起跳, 而不是刚转身）
    # 上证实测: 20 日均值 0.16%→0.46%, 胜率 51.8%→56.5%
    bi_a = row["chan_bi_a_price"]
    bi_len = row["chan_bi_len"] or 0
    if bi_dir == "向上" and bi_a and low60:
        row["signal_chan_bottom_bi"] = bool(
            bi_a <= low60 * 1.02 and close >= bi_a * 1.03 and bi_len >= 5
        )
    else:
        row["signal_chan_bottom_bi"] = False

    return pl.DataFrame([row]), _confirmed_rows(c, symbol, confirm_dt) if confirm_dt is not None else []


def recognize_all(
    data_dir: Path | str,
    end_date: date,
    symbols: list[str] | None = None,
    collect_confirmed: bool = False,
):
    """全市场（或指定标的）批量识别，返回当日快照 DataFrame（未落盘）。

    collect_confirmed=True 时返回 (快照, 确认库待写入行)，避免为确认库重复做一遍 CZSC。
    """
    if not _CZSC_AVAILABLE:
        logger.warning("czsc 未安装，缠论识别降级为空输出")
        return (pl.DataFrame(), pl.DataFrame(schema=CONFIRMED_SCHEMA)) if collect_confirmed else pl.DataFrame()

    data_dir = Path(data_dir)
    std = _read_daily_window(data_dir, end_date)
    if std.is_empty():
        return (pl.DataFrame(), pl.DataFrame(schema=CONFIRMED_SCHEMA)) if collect_confirmed else pl.DataFrame()
    if symbols:
        std = std.filter(pl.col("symbol").is_in(symbols))

    rows = []
    conf_rows: list[dict] = []
    for sym, grp in std.group_by("symbol"):
        try:
            snap, conf = _snapshot_for_symbol(grp.sort("dt"), confirm_dt=end_date if collect_confirmed else None)
            if snap is not None:
                rows.append(snap)
            if conf:
                conf_rows.extend(conf)
        except Exception as e:  # noqa: BLE001
            logger.warning("chan recognize %s failed: %s", sym[0], e)
    snap_df = pl.concat(rows) if rows else pl.DataFrame()
    if not collect_confirmed:
        return snap_df
    conf_df = pl.DataFrame(conf_rows, schema=CONFIRMED_SCHEMA) if conf_rows else pl.DataFrame(schema=CONFIRMED_SCHEMA)
    return snap_df, conf_df


def _shard_of(symbol: str) -> int:
    """稳定分片（不能用 Python 内置 hash，进程间会变）。"""
    return zlib.crc32(symbol.encode("utf-8")) % CONFIRMED_SHARDS


def _confirm_values(kind: str, r: dict) -> tuple:
    """冲突判定用：不同类型取不同的关键值。"""
    if kind == "bi":
        return (r.get("b_dt"), round(float(r["b_price"]), 4)) if r.get("b_price") is not None else (r.get("b_dt"),)
    return (r.get("b_dt"), round(float(r["zg"]), 4) if r.get("zg") is not None else None, round(float(r["zd"]), 4) if r.get("zd") is not None else None)


def append_confirmed(data_dir: Path | str, confirmed: pl.DataFrame) -> dict:
    """把当日「已让位」的笔/中枢写入确认库（只增不改）。

    - key = symbol + kind + a_dt
    - 已存在且值一致 → 计 dup，不写
    - 已存在但值不同 → 计 conflict，旧记录保留，冲突另存审计表
    返回 {"new", "dup", "conflict"}。
    """
    stats = {"new": 0, "dup": 0, "conflict": 0}
    if confirmed.is_empty():
        return stats
    base = Path(data_dir) / CONFIRMED_DIRNAME
    base.mkdir(parents=True, exist_ok=True)

    groups: dict[int, list[dict]] = defaultdict(list)
    for r in confirmed.to_dicts():
        groups[_shard_of(r["symbol"])].append(r)

    conflict_records: list[dict] = []
    for shard, items in groups.items():
        p = base / f"shard={shard}" / "part.parquet"
        existing = pl.read_parquet(p) if p.exists() else pl.DataFrame(schema=CONFIRMED_SCHEMA)
        ex_map = {(r["symbol"], r["kind"], r["a_dt"]): r for r in existing.to_dicts()}
        # 同标的分桶的时间区间索引，用于识别「重绘产生的新起点」
        intervals: dict[tuple[str, str], list[tuple]] = defaultdict(list)
        for r in existing.to_dicts():
            if r.get("b_dt") is not None:
                intervals[(r["symbol"], r["kind"])].append((r["a_dt"], r["b_dt"]))
        new_rows: list[dict] = []
        for r in items:
            k = (r["symbol"], r["kind"], r["a_dt"])
            old = ex_map.get(k)
            if old is None:
                # 起点不同但时间区间与已冻结结构重叠 → czsc 重绘，拒绝写入，保留旧结构
                spans = intervals.get((r["symbol"], r["kind"]), [])
                if r.get("b_dt") is not None and any(
                    r["a_dt"] < b2 and r["b_dt"] > a2 for a2, b2 in spans
                ):
                    stats["conflict"] += 1
                    conflict_records.append({
                        "symbol": r["symbol"], "kind": r["kind"], "a_dt": r["a_dt"],
                        "old_b_dt": None, "new_b_dt": r["b_dt"],
                        "old_price": None,
                        "new_price": r.get("b_price") if r["kind"] == "bi" else r.get("zg"),
                        "detected_dt": r["confirm_dt"], "reason": "overlap",
                    })
                    continue
                new_rows.append(r)
                ex_map[k] = r
                if r.get("b_dt") is not None:
                    spans.append((r["a_dt"], r["b_dt"]))
                stats["new"] += 1
                continue
            if _confirm_values(r["kind"], old) == _confirm_values(r["kind"], r):
                stats["dup"] += 1
            else:
                stats["conflict"] += 1
                conflict_records.append({
                    "symbol": r["symbol"],
                    "kind": r["kind"],
                    "a_dt": r["a_dt"],
                    "old_b_dt": old.get("b_dt"),
                    "new_b_dt": r.get("b_dt"),
                    "old_price": old.get("b_price") if r["kind"] == "bi" else old.get("zg"),
                    "new_price": r.get("b_price") if r["kind"] == "bi" else r.get("zg"),
                    "detected_dt": r["confirm_dt"],
                    "reason": "value",
                })
        if new_rows:
            merged = pl.concat([existing, pl.DataFrame(new_rows, schema=CONFIRMED_SCHEMA)])
            merged = merged.sort(["symbol", "kind", "a_dt"])
            p.parent.mkdir(parents=True, exist_ok=True)
            merged.write_parquet(p)

    if conflict_records:
        cdf = pl.DataFrame(conflict_records)
        cdir = Path(data_dir) / CONFIRMED_CONFLICT_DIRNAME
        cdir.mkdir(parents=True, exist_ok=True)
        cp = cdir / "part.parquet"
        if cp.exists():
            cdf = pl.concat([pl.read_parquet(cp), cdf], how="diagonal_relaxed")
        cdf.write_parquet(cp)
        logger.warning("chan 确认库冲突 %d 条（旧值保留，见 %s）", len(conflict_records), cp)

    return stats


def load_confirmed(data_dir: Path | str, symbols: list[str] | None = None) -> pl.DataFrame:
    """读确认库（可指定标的），按 symbol/kind/a_dt 排序。

    指定标的时只读对应分片，单标的 API 调用不会扫全表。
    """
    base = Path(data_dir) / CONFIRMED_DIRNAME
    if not base.exists():
        return pl.DataFrame(schema=CONFIRMED_SCHEMA)
    if symbols:
        shards = sorted({_shard_of(s) for s in symbols})
        files = [base / f"shard={x}" / "part.parquet" for x in shards]
        files = [f for f in files if f.exists()]
    else:
        files = sorted(base.glob("shard=*/part.parquet"))
    if not files:
        return pl.DataFrame(schema=CONFIRMED_SCHEMA)
    df = pl.concat([pl.read_parquet(f) for f in files])
    if symbols:
        df = df.filter(pl.col("symbol").is_in(symbols))
    return df.sort(["symbol", "kind", "a_dt"])


def publish_chan(
    data_dir: Path | str,
    end_date: date,
    symbols: list[str] | None = None,
) -> Path | None:
    """识别 → 落盘当日快照 → 追加确认库。返回快照分区路径或 None。"""
    data_dir = Path(data_dir)
    snap, confirmed = recognize_all(data_dir, end_date, symbols, collect_confirmed=True)
    if snap.is_empty():
        return None
    out_dir = data_dir / CHAN_DIRNAME / f"date={end_date.isoformat()}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "part.parquet"
    snap.write_parquet(out)
    logger.info("chan 快照落盘: %s, %d 标的", out, snap.height)
    try:
        st = append_confirmed(data_dir, confirmed)
        logger.info("chan 确认库: 新增 %d / 重复 %d / 冲突 %d", st["new"], st["dup"], st["conflict"])
    except Exception as e:  # noqa: BLE001
        logger.warning("chan 确认库写入失败(不影响快照): %s", e)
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
    """单标的缠论结构序列（前端 K 线叠加用）。

    返回窗口内 分型(fx) + 两段结构：
    - confirmed：确认库里的笔/中枢（已让位、只增不改），画实线
    - pending：最新重算里锚点(确认库最后一笔终点)之后的部分，画虚线
    兼容字段 bi/zs 为两段并集，旧调用方不受影响。
    无确认记录的标的回退为「全量视为已确认、pending 为空」。
    """
    if not _CZSC_AVAILABLE:
        logger.warning("czsc 未安装，缠论序列降级为空")
        return None

    import czsc

    std = _read_daily_window(data_dir, end_date, days, symbols=[symbol]).filter(pl.col("symbol") == symbol).sort("dt")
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
    bi_all = [
        {
            "a_dt": _d(b.fx_a.dt), "a_price": float(b.fx_a.fx),
            "b_dt": _d(b.fx_b.dt), "b_price": float(b.fx_b.fx),
            "direction": b.direction.value if hasattr(b.direction, "value") else str(b.direction),
        }
        for b in c.bi_list
    ]
    zs_all = [
        {"start": _d(z.sdt), "end": _d(z.edt), "zg": float(z.zg), "zd": float(z.zd)}
        for z in c.zs_list
    ]
    dates = [str(x)[:10] for x in std["dt"]]
    first_dt = date.fromisoformat(dates[0])

    # ── 确认段（只增不改）──────────────────────────────────
    conf = load_confirmed(data_dir, [symbol])
    c_bi: list[dict] = []
    c_zs: list[dict] = []
    if not conf.is_empty():
        for r in conf.filter(pl.col("kind") == "bi").to_dicts():
            if r["a_dt"] is not None and r["a_dt"] >= first_dt:
                c_bi.append({
                    "a_dt": r["a_dt"].isoformat(), "a_price": r["a_price"],
                    "b_dt": r["b_dt"].isoformat() if r["b_dt"] else None, "b_price": r["b_price"],
                    "direction": r["direction"],
                })
        for r in conf.filter(pl.col("kind") == "zs").to_dicts():
            if r["a_dt"] is not None and r["a_dt"] >= first_dt:
                c_zs.append({
                    "start": r["a_dt"].isoformat(),
                    "end": r["b_dt"].isoformat() if r["b_dt"] else None,
                    "zg": r["zg"], "zd": r["zd"],
                })

    anchor = c_bi[-1]["b_dt"] if c_bi else None
    confirmed_available = bool(c_bi)
    if confirmed_available:
        seen = {b["a_dt"] for b in c_bi}
        p_bi = [b for b in bi_all if b["a_dt"] >= anchor and b["a_dt"] not in seen]
        # 正在进行的中枢通常起点早于锚点（中枢从更早的笔开始、仍在延伸），按结束日判断
        p_zs = [z for z in zs_all if z["end"] is None or z["end"] >= anchor]
        gap = bool(p_bi) and p_bi[0]["a_dt"] != anchor
    else:
        # 该标的还没有确认记录（新上市/尚未跑确认库）→ 退回旧行为：全量按已确认展示
        c_bi, c_zs = bi_all, zs_all
        p_bi, p_zs = [], []
        gap = False

    snap, _ = _snapshot_for_symbol(std)
    return {
        "symbol": symbol,
        "end_date": end_date.isoformat(),
        "dates": dates,
        "fx": fx,
        # 兼容字段：确认段 + 进行中段的并集（旧前端直接照旧画）
        "bi": c_bi + p_bi,
        "zs": c_zs + p_zs,
        # P2 新增：分层结构
        "confirmed": {"bi": c_bi, "zs": c_zs},
        "pending": {"bi": p_bi, "zs": p_zs},
        "confirmed_available": confirmed_available,
        "anchor_dt": anchor,
        "gap": gap,
        "snapshot": snap.to_dicts()[0] if snap is not None else None,
    }
