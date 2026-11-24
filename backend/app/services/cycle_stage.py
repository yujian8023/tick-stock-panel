"""个股周期阶段引擎 v1（A 方案内核，纯离线计算）。

六阶段（源自《个股周期分析》方法论）:
  1 酝酿期 / 2 启动期 / 3 主升期 / 4 狂热期 / 5 退潮期 / 6 磨底期

v1 只使用本地已有数据: 复权日线 + 换手率 + 量能 + 位置。
财务(as-of 公告日)、消息密度、筹码集中度作为后续维度接入, 不在此处强行推断。

每个阶段由若干可解释条件加权打分(0-100), 取最高分作为当日阶段;
最高与次高差距过小视为过渡态(置信度低)。
"""
from __future__ import annotations

import glob
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import polars as pl

from app.indicators.pipeline import compute_indicators

logger = logging.getLogger(__name__)

DATA_DIR = Path("/app/data/kline_daily_enriched")

STAGE_NAMES = {
    1: "酝酿期",
    2: "启动期",
    3: "主升期",
    4: "狂热期",
    5: "退潮期",
    6: "磨底期",
}


def load_panel(
    symbols: list[str] | None = None,
    tail_files: int = 800,
    data_dir: Path = DATA_DIR,
) -> pl.DataFrame:
    """读取最近 N 个交易日的日线(enriched 分区按日期)。"""
    files = sorted(glob.glob(str(data_dir / "date=*" / "*.parquet")))
    if not files:
        raise RuntimeError(f"enriched 分区不存在: {data_dir}")
    files = files[-tail_files:]
    df = pl.read_parquet(files)
    if symbols:
        df = df.filter(pl.col("symbol").is_in(symbols))
    logger.info("周期引擎读入 %d 文件 / %d 行", len(files), df.height)
    return df


def add_features(df: pl.DataFrame) -> pl.DataFrame:
    """补指标 + 周期特征。MA/ATR/量比复用 indicators.pipeline。"""
    df = compute_indicators(
        df,
        needed={
            "ma5", "ma20", "ma60", "atr_14", "vol_ma5", "vol_ma10",
            "vol_ratio_5d", "high_60d", "low_60d", "macd_hist", "amplitude",
        },
    )
    df = df.sort(["symbol", "date"])

    df = df.with_columns(
        pl.col("close").rolling_mean(120).over("symbol").alias("ma120"),
        pl.col("close").rolling_min(250).over("symbol").alias("_min250"),
        pl.col("close").rolling_max(250).over("symbol").alias("_max250"),
        # 前 60 日箱体上沿(不含当日, 避免自我实现)
        pl.col("close").rolling_max(60).shift(1).over("symbol").alias("box_high_60"),
        pl.col("volume").rolling_mean(20).over("symbol").alias("vol_ma20"),
        # 换手率近 60 日分位
        pl.col("turnover_rate").rolling_quantile(0.8, "linear", window_size=60).over("symbol").alias("_to_q80"),
        pl.col("turnover_rate").rolling_quantile(0.2, "linear", window_size=60).over("symbol").alias("_to_q20"),
        (pl.col("ma20") / pl.col("ma20").shift(5).over("symbol") - 1).alias("ma20_slope5"),
        (pl.col("ma60") / pl.col("ma60").shift(5).over("symbol") - 1).alias("ma60_slope5"),
        (pl.col("close") / pl.col("close").shift(20).over("symbol") - 1).alias("ret20"),
        (pl.col("close") / pl.col("close").shift(5).over("symbol") - 1).alias("ret5"),
        pl.col("close").rolling_min(20).over("symbol").alias("_min20"),
        pl.col("close").rolling_max(20).over("symbol").alias("_max20"),
        ((pl.col("close").rolling_max(60).over("symbol") - pl.col("close").rolling_min(60).over("symbol"))
         / pl.col("close")).alias("range60"),
    ).with_columns(
        ((pl.col("close") - pl.col("_min250"))
         / (pl.col("_max250") - pl.col("_min250") + 1e-9)).alias("pos250"),
        (pl.col("close") / pl.col("_max250") - 1).alias("dd250"),
        (pl.col("volume") / pl.col("vol_ma20")).alias("vol_ratio20"),
        # 换手分位: 分母塌陷(窗口内换手几乎不变)时退回 0.5, 结果夹在 [0,1]
        pl.when((pl.col("_to_q80") - pl.col("_to_q20")).abs() < 1e-6)
        .then(pl.lit(0.5))
        .otherwise((pl.col("turnover_rate") - pl.col("_to_q20"))
                   / (pl.col("_to_q80") - pl.col("_to_q20")))
        .clip(0.0, 1.0).alias("turnover_rank60"),
        (pl.col("atr_14") / pl.col("close")).alias("atr_pct"),
        (pl.col("low") == pl.col("_min20")).alias("is_low20"),
        (pl.col("close") == pl.col("_max20")).alias("is_high20"),
        (pl.col("close") < pl.col("ma20")).alias("below_ma20"),
        (pl.col("high").rolling_max(5).over("symbol") < pl.col("ma20")).alias("rebound_cap_ma20"),
    )
    return df


def _b(expr: pl.Expr) -> pl.Expr:
    """布尔条件 → 0/1 浮点(null 视为未命中)。"""
    return expr.cast(pl.Float64).fill_null(0.0)


def _n(expr: pl.Expr, default: float = 0.0) -> pl.Expr:
    """数值列 → 空值填默认。"""
    return expr.cast(pl.Float64).fill_null(default)


def score_stages(df: pl.DataFrame) -> pl.DataFrame:
    """六阶段打分(0-100), 取最高者为 stage。"""
    pos = _n(pl.col("pos250"))
    dd = _n(pl.col("dd250"), -1.0)
    to_r = _n(pl.col("turnover_rank60"), 0.5)
    vr = _n(pl.col("vol_ratio20"), 1.0)
    slope20 = _n(pl.col("ma20_slope5"))
    rng60 = _n(pl.col("range60"), 1.0)
    atr = _n(pl.col("atr_pct"), 0.05)
    ret5 = _n(pl.col("ret5"))
    ret20 = _n(pl.col("ret20"))

    b_below20 = _b(pl.col("below_ma20"))
    b_low20 = _b(pl.col("is_low20"))
    b_high20 = _b(pl.col("is_high20"))
    b_rebound_cap = _b(pl.col("rebound_cap_ma20"))
    b_above120 = _b(pl.col("close") > pl.col("ma120"))
    b_above_box = _b(pl.col("close") > pl.col("box_high_60"))
    b_align = _b((pl.col("ma20") > pl.col("ma60")) & (pl.col("ma60") > pl.col("ma120")))
    b_macd_down = _b(pl.col("macd_hist") < pl.col("macd_hist").shift(1).over("symbol"))
    b_no_short_up = _b(pl.col("close") / pl.col("ma120") < 1.20)

    # 1 酝酿期: 低位 + 缩量 + 跌势趋缓
    s1 = (_b(pos < 0.25) * 30
          + (1 - b_above120) * 15
          + _b(to_r < 0.35) * 20
          + _b(atr < 0.04) * 15
          + _b(slope20 > -0.01) * 10
          + (1 - b_low20) * 10)

    # 2 启动期: 放量突破箱体 + 站上均线 + 均线拐头
    s2 = (b_above_box * 25
          + _b(vr >= 1.5) * 25
          + (1 - b_below20) * 15
          + _b(slope20 > 0) * 15
          + _b(pos.is_between(0.15, 0.75)) * 10
          + b_no_short_up * 10)

    # 3 主升期: 多头排列 + 沿 MA20 上行 + 回踩不破
    s3 = (b_align * 30
          + (1 - b_below20) * 15
          + _b(slope20 > 0) * 15
          + _b(pos > 0.5) * 15
          + _b(ret20 > 0.05) * 10
          + (1 - b_rebound_cap) * 15)

    # 4 狂热期: 极高分位 + 极高换手 + 放量滞涨/动能背离
    s4 = (_b(pos > 0.85) * 25
          + _b(to_r > 0.85) * 25
          + _b(vr > 2.0) * 15
          + _b((ret5 < 0.02) & (vr > 1.5)) * 15
          + _b((b_macd_down > 0.5) & (b_high20 > 0.5)) * 20)

    # 5 退潮期: 跌破 MA20 + 均线拐头 + 创新低 + 反弹受压 + 高位回落
    s5 = (b_below20 * 20
          + _b(slope20 < -0.01) * 20
          + b_low20 * 15
          + b_rebound_cap * 15
          + _b((dd < -0.15) & (dd > -0.55)) * 15
          + _b((vr > 1.3) & (ret5 < -0.05)) * 15)

    # 6 磨底期: 极低位 + 极低波动 + 极低换手 + 长期横盘(比酝酿更严格)
    s6 = (_b(pos < 0.12) * 25
          + _b(atr < 0.025) * 20
          + _b(to_r < 0.15) * 20
          + _b(rng60 < 0.12) * 20
          + (1 - b_low20) * 15)

    # 必要条件(门控): 缺了核心前提就大幅降权, 避免"条件凑够就上标签"
    # 酝酿: 必须处在低位(否则高位缩量也会被算成酝酿)
    s1 = s1 * pl.when((pos < 0.35) & (slope20 > -0.02)).then(1.0).otherwise(0.35)
    # 启动: 必须放量突破前 60 日箱体
    s2 = s2 * pl.when((b_above_box > 0.5) & (vr >= 1.2)).then(1.0).otherwise(0.45)
    # 狂热: 必须处于 250 日高位
    s4 = s4 * pl.when(pos > 0.85).then(1.0).otherwise(0.40)
    # 退潮: 必须已跌破 MA20
    s5 = s5 * pl.when(b_below20 > 0.5).then(1.0).otherwise(0.45)
    # 主升: 必须是多头排列
    s3 = s3 * pl.when(b_align > 0.5).then(1.0).otherwise(0.55)

    total_w = 100.0
    df = df.with_columns([
        (s1 / total_w * 100).alias("s1"),
        (s2 / total_w * 100).alias("s2"),
        (s3 / total_w * 100).alias("s3"),
        (s4 / total_w * 100).alias("s4"),
        (s5 / total_w * 100).alias("s5"),
        (s6 / total_w * 100).alias("s6"),
    ])

    score_cols = [f"s{i}" for i in range(1, 7)]
    # 3 日均值平滑: 周期阶段是中期概念, 单日噪声不应翻转标签
    df = df.with_columns([
        pl.col(c).rolling_mean(3).over("symbol").fill_null(pl.col(c)).alias(c) for c in score_cols
    ])
    df = df.with_columns(
        # 先统一到展示精度(0.1 分), 再比大小: 否则 1e-13 级浮点差异会让并列票
        # 在两侧各取一头, 出现"页面显示 s1=s6=80 却判成 6"的口径分叉
        pl.concat_list([pl.col(c).round(1) for c in score_cols]).alias("_scores"),
    ).with_columns(
        # 并列同分取阶段号更小者: polars arg_max 返回首个最大值索引, 与
        # cycle_core.TIE_BREAK(min_stage_id) 同规则, 改动需同步跑 scripts/cycle_parity_check.py
        (pl.col("_scores").list.arg_max() + 1).cast(pl.Int8).alias("stage"),
        pl.col("_scores").list.max().round(1).alias("stage_score"),
        (pl.col("_scores").list.max()
         - pl.col("_scores").list.sort(descending=True).list.get(1)).round(1).alias("stage_gap"),
    ).with_columns(
        pl.when(pl.col("pos250").is_null() | pl.col("ma120").is_null())
        .then(None).otherwise(pl.col("stage")).cast(pl.Int8).alias("stage"),
    )

    df = df.with_columns(pl.col("stage").rle_id().over("symbol").alias("_rle"))
    df = df.with_columns(
        pl.col("date").rank("ordinal").over(["symbol", "_rle"]).cast(pl.Int32).alias("days_in_stage"),
    ).with_columns(
        # 置信度: 最高分不够高 或 与次高拉开不够, 视为低置信(阶段边界本就模糊)
        pl.when((pl.col("stage_score") < 60) | (pl.col("stage_gap") < 12))
        .then(pl.lit("低"))
        .when((pl.col("stage_score") < 75) | (pl.col("stage_gap") < 20))
        .then(pl.lit("中"))
        .otherwise(pl.lit("高")).alias("stage_conf"),
    ).with_columns(
        pl.when(pl.col("stage").is_null())
        .then(pl.lit("数据不足"))
        .when(pl.col("stage_conf") == "低")
        .then(pl.lit("过渡态"))
        .otherwise(pl.col("stage").replace_strict(STAGE_NAMES, default="过渡态", return_dtype=pl.Utf8))
        .alias("stage_name"),
    )
    return df


def attach_meta(df: pl.DataFrame, data_dir: Path = Path("/app/data")) -> pl.DataFrame:
    """补名称与流通市值分层(≥300 亿大盘 / 50-300 亿中盘 / <50 亿小盘)。"""
    inst = pl.read_parquet(data_dir / "instruments" / "instruments.parquet")
    inst = inst.select(["symbol", "name", "float_shares"])
    df = df.join(inst, on="symbol", how="left")
    df = df.with_columns(
        (pl.col("close") * pl.col("float_shares") / 1e8).alias("cap_yi"),
    ).with_columns(
        pl.when(pl.col("cap_yi") >= 300).then(pl.lit("大盘"))
        .when(pl.col("cap_yi") >= 50).then(pl.lit("中盘"))
        .when(pl.col("cap_yi") > 0).then(pl.lit("小盘"))
        .otherwise(pl.lit("未知")).alias("cap_group"),
    )
    return df


def detect_breakout(df: pl.DataFrame) -> pl.DataFrame:
    """事件式突破: 首次站上 250 日高位 + 温和放量(2~3 倍) + 收盘落在当日振幅上 1/3。

    口径以 docs/cycle-breakout-optimization-plan.md 为准。560 日面板 2736 个事件诊断:
      - 59.5% 触发于主升期, 仅 9% 在启动期; stage=2(启动期)触发时 20 日超额 -2.08%
        且中位 -4.04%, 是最差子集, 故剔除 stage=2。本信号是主升/狂热的高位突破,
        不是低位启动, 命名与语义须区分。
      - 量比 3-5 倍是唯一负超额分档(-0.30), 过度放量属衰竭, 故上限 3 倍。
      - 收紧后 stage3/4 + 量比 2-3 + 大盘: 20 日 +3.57% / 超额 +3.25 / 胜率 51.5%。
      - 小盘无效(20日超额负), 仅在中大盘推送。
    原始事实事件保留 `breakout`(不加阶段/量比限制)供页面观察; `breakout_signal` 是过滤后
    可推送的信号(仅≥300 亿大盘); `signal_grade` 分三态: 强(大盘, 推送) / 一般(中盘, 仅观察)
    / null。560 日窗口曾把 50-300 亿一并推送, 2015-2026 长窗口复核后中盘同层超额 -0.18、
    中位 -1.77%, 已降级为只观察不推送, 详见 docs/cycle-long-window-review.md 的 P1-A。
    """
    raw = ((pl.col("pos250") >= 0.95)
           & (pl.col("pos250").shift(1).over("symbol") < 0.95)
           & (pl.col("vol_ratio20") >= 2.0)
           & ((pl.col("close") - pl.col("low"))
              / (pl.col("high") - pl.col("low") + 1e-9) >= 0.66))
    # gate: 信号候选池(50 亿以上 + 排除启动期 + 量比<3), 含中盘, 供观察
    gate = (raw
            & (pl.col("cap_yi") >= 50)
            & (pl.col("stage").fill_null(0) != 2)
            & (pl.col("vol_ratio20") < 3.0))
    # 只有大盘(≥300 亿)才推送: 2015-2026 长窗口复核中盘同层 20 日超额 -0.18、
    # 中位 -1.77%、8/12 年为负, 属噪声, 降级为「仅观察不推送」
    sig = gate & (pl.col("cap_yi") >= 300)
    return df.with_columns(
        raw.alias("breakout"),
    ).with_columns(
        sig.alias("breakout_signal"),
    ).with_columns(
        pl.when(sig).then(pl.lit("强"))
        .when(gate).then(pl.lit("一般"))
        .otherwise(None).alias("signal_grade"),
    )


def describe_symbol(df: pl.DataFrame, symbol: str, tail: int = 6) -> str:
    """单票最近 N 日阶段摘要(样本验证用)。"""
    sub = df.filter(pl.col("symbol") == symbol).sort("date").tail(tail)
    if sub.is_empty():
        return f"{symbol}: 无数据"
    lines = [f"\n{symbol}"]
    for r in sub.to_dicts():
        lines.append(
            "  {d} {name:>3} 分{sc:5.1f}(差{gap:4.1f}) 已{r:3d}日 | "
            "位置{p:5.1%} 量比{v:4.1f} 换手分位{t:5.0%} | 收{c:7.2f} "
            "MA20 {m20:7.2f} MA60 {m60:7.2f} MA120 {m120:7.2f}".format(
                d=str(r["date"]), name=r["stage_name"] or "-", sc=r["stage_score"] or 0,
                gap=r["stage_gap"] or 0, r=r["days_in_stage"] or 0,
                p=r["pos250"] or 0, v=r["vol_ratio20"] or 0, t=r["turnover_rank60"] or 0,
                c=r["close"] or 0, m20=r["ma20"] or 0, m60=r["ma60"] or 0, m120=r["ma120"] or 0,
            )
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 全市场快照与单票时序(供 API 使用)
# ---------------------------------------------------------------------------

SNAPSHOT_ROOT = Path("/app/data/cycle_scan")

SNAP_COLS = [
    "symbol", "name", "date", "close",
    "stage", "stage_name", "stage_conf", "stage_score", "stage_gap", "days_in_stage",
    "pos250", "vol_ratio20", "turnover_rank60", "atr_pct", "ret5", "ret20",
    "ma20", "ma60", "ma120", "cap_yi", "cap_group",
    "breakout", "breakout_signal", "signal_grade",
]


def scan_market(
    tail_files: int = 500,
    out_root: Path = SNAPSHOT_ROOT,
) -> pl.DataFrame:
    """全市场跑一遍, 取最新交易日快照落盘 (data/cycle_scan/date=YYYY-MM-DD/part.parquet)。"""
    df = load_panel(None, tail_files=tail_files)
    df = attach_meta(add_features(df))
    df = detect_breakout(score_stages(df))
    last = df["date"].max()
    snap = df.filter(pl.col("date") == last).select(SNAP_COLS)
    out = out_root / f"date={last}" / "part.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    snap.write_parquet(out)
    logger.info("周期快照落盘 %s (%d 行)", out, snap.height)
    return snap


def latest_snapshot(out_root: Path = SNAPSHOT_ROOT) -> tuple[pl.DataFrame, str]:
    """读最新一份快照, 返回 (df, date_str)。"""
    dirs = sorted(glob.glob(str(out_root / "date=*")))
    if not dirs:
        return pl.DataFrame(), ""
    path = Path(dirs[-1]) / "part.parquet"
    if not path.exists():
        return pl.DataFrame(), ""
    d = Path(dirs[-1]).name.split("=", 1)[-1]
    return pl.read_parquet(path).sort("cap_yi", descending=True, nulls_last=True), d


def stock_series(symbol: str, days: int = 180, tail_files: int = 400) -> pl.DataFrame:
    """单票阶段时序(最近 days 个交易日)。"""
    df = load_panel([symbol], tail_files=tail_files)
    if df.is_empty():
        return df
    df = attach_meta(add_features(df))
    df = detect_breakout(score_stages(df))
    return df.sort("date").tail(days)


def backfill_snapshots(
    days: int = 120,
    tail_files: int | None = None,
    out_root: Path = SNAPSHOT_ROOT,
) -> list[str]:
    """回补最近 days 个交易日的每日快照(与 scan_market 同口径)。

    - 历史快照用当前算法回算: 与当日落盘的旧版本可能有算法迭代差异, 但所有日期口径一致,
      适合做「每日各阶段股票数」趋势; 已存在的日期会被覆盖。
    - 250 日位置需要 250 日窗口, 因此读入分区数至少 days + 260, 否则最早几天 pos250 会失真。
    """
    tail = tail_files or (days + 260)
    if tail < days + 250:
        tail = days + 260
    df = load_panel(None, tail_files=tail)
    df = attach_meta(add_features(df))
    df = detect_breakout(score_stages(df))
    all_dates = sorted(df["date"].unique().to_list())
    # 当天未收盘(北京时间 15:05 前)时, 最新一根是盘中数据, 不作为收盘快照回补
    now_cn = datetime.now(timezone(timedelta(hours=8)))
    if all_dates and all_dates[-1] == now_cn.date() and (
        now_cn.hour < 15 or (now_cn.hour == 15 and now_cn.minute < 5)
    ):
        all_dates = all_dates[:-1]
    dates = all_dates[-days:]
    parts = (
        df.select(SNAP_COLS)
        .filter(pl.col("date").is_in(dates))
        .partition_by("date", as_dict=True)
    )
    written: list[str] = []
    for key, sub in parts.items():
        # polars partition_by(as_dict=True) 的键是元组, 如 (date,)
        d = key[0] if isinstance(key, tuple) else key
        if sub is None or sub.is_empty():
            continue
        out = out_root / f"date={d}" / "part.parquet"
        out.parent.mkdir(parents=True, exist_ok=True)
        sub.write_parquet(out)
        written.append(str(d))
    written.sort()
    logger.info("周期历史快照回补 %d 天 (%s → %s)", len(written), written[0] if written else '-', written[-1] if written else '-')
    return written


def history_counts(days: int = 120, out_root: Path = SNAPSHOT_ROOT) -> dict:
    """每日各阶段股票数(聚合历史快照, 供趋势图)。

    返回 {"days": n, "series": [{"date": "YYYY-MM-DD", "total": 5572,
                                 "stages": {"1": 300, ...}}]}，按日期升序。
    """
    dirs = sorted(glob.glob(str(out_root / "date=*")))[-days:]
    series: list[dict] = []
    for d in dirs:
        path = Path(d) / "part.parquet"
        if not path.exists():
            continue
        df = pl.read_parquet(path, columns=["stage"])
        cnt = df.group_by("stage").len()
        stages: dict[str, int] = {}
        for r in cnt.iter_rows(named=True):
            if r["stage"] is None:
                continue
            stages[str(int(r["stage"]))] = int(r["len"])
        series.append({
            "date": Path(d).name.split("=", 1)[-1],
            "total": df.height,
            "stages": stages,
        })
    return {"days": len(series), "series": series}
