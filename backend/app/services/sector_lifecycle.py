"""概念 / 行业生命周期阶段识别（P0-2）。

口径（与 `docs/open-source-integration-plan.md` P0-2 一致）：

- **板块日线即时合成，不依赖历史成分**：对每个交易日，取当日成分（静态快照）内的个股，
  等权聚合「平均涨幅 / 最高涨幅 / 最低涨幅 / 成交额合计 / 涨停家数」。成分变化不回溯，
  属于已知近似。
- 个股涨幅用 `raw_close` 对前收计算，避免复权价在除权日失真。
- 合成指数 `idx` 以窗口首日为基准逐日累乘（1+avg_pct），MA20 只在有 20 根时参与判定。
- 事件识别按固定优先级链：
  `climax > accel > ignite > break > gap > stall > ebb > pull > high`，
  相邻 1 日内低级别事件被高级别吞并。
- 阶段由「最近事件」映射：climax→高潮，accel→加速，ignite→启动，
  ebb/pull/break→退潮，无事件→蓄势。

纯统计，不构成投资建议。
"""
from __future__ import annotations

import logging
import time
from datetime import date
from pathlib import Path

logger = logging.getLogger(__name__)

_CACHE_TTL_S = 300.0
_CACHE: dict[tuple, tuple[float, dict]] = {}

# 事件优先级：数字越小越强
_EVENT_PRIORITY = {
    "climax": 0,
    "accel": 1,
    "ignite": 2,
    "break": 3,
    "gap": 4,
    "stall": 5,
    "ebb": 6,
    "pull": 7,
    "high": 8,
}

_EVENT_LABEL = {
    "climax": "高潮",
    "accel": "加速",
    "ignite": "启动",
    "break": "跌破20日线",
    "gap": "跳空",
    "stall": "高位滞涨",
    "ebb": "退潮",
    "pull": "回调",
    "high": "创新高",
}

_STAGE_ORDER = ["seed", "ignite", "accel", "climax", "ebb"]
_STAGE_LABEL = {
    "seed": "蓄势",
    "ignite": "启动",
    "accel": "加速",
    "climax": "高潮",
    "ebb": "退潮",
}

_MIN_MEMBERS = 3


def _member_frame(kind: str, data_dir: Path, source: str | None = None) -> "object":
    """成分快照 → (sector, symbol)。概念按分号拆分，行业直接取。"""
    import polars as pl

    if kind == "industry":
        # 行业列表页用的是内置预设 ext_hy_ths（49 个同花顺行业），名称必须与其一致，
        # 否则前端「行业矩阵」的 key 匹配不上阶段。ext_hy_em 作为兜底。
        ths = Path(data_dir) / "ext_data" / "ext_hy_ths" / "part.parquet"
        em = Path(data_dir) / "ext_data" / "ext_hy_em" / "part.parquet"
        # 行业名必须与页面当前数据源一致（同花顺 49 个 / 东财 129 个），否则 key 匹配不上
        if source == "em" and em.exists():
            path, col = em, "所属行业"
        elif source == "ths" and ths.exists():
            path, col = ths, "所属同花顺行业"
        elif ths.exists():
            path, col = ths, "所属同花顺行业"
        else:
            path, col = em, "所属行业"
        raw = pl.read_parquet(path, columns=["symbol", col])
    else:
        path = Path(data_dir) / "ext_data" / "ext_gn_ths" / "part.parquet"
        col = "所属概念"
        raw = pl.read_parquet(path, columns=["symbol", col])
        raw = raw.with_columns(pl.col(col).str.split(";")).explode(col)

    return (
        raw.with_columns(pl.col(col).cast(pl.Utf8).str.strip_chars().alias("sector"))
        .filter(
            pl.col("sector").is_not_null()
            & (pl.col("sector").str.len_chars() > 0)
            & (pl.col("sector") != "-")
        )
        .select(["sector", "symbol"])
        .unique()
    )


def _recent_dates(data_dir: Path, lookback: int, as_of: date | None) -> list[str]:
    """取 <= as_of 的最近 lookback 个日线分区（字符串 YYYY-MM-DD，升序）。"""
    import re

    root = Path(data_dir) / "kline_daily_enriched"
    if not root.is_dir():
        return []
    dates: list[str] = []
    for p in root.iterdir():
        m = re.match(r"date=(\d{4}-\d{2}-\d{2})", p.name)
        if m:
            dates.append(m.group(1))
    dates.sort()
    if as_of is not None:
        dates = [d for d in dates if d <= str(as_of)]
    return dates[-lookback:]


def _sector_daily(kind: str, data_dir: Path, dates: list[str], source: str | None = None) -> "object":
    """按日聚合板块日线：avg/hi/lo 涨幅、成交额合计、涨停家数、成员数。"""
    import polars as pl

    frames = []
    for d in dates:
        p = Path(data_dir) / "kline_daily_enriched" / f"date={d}" / "part.parquet"
        try:
            frames.append(pl.read_parquet(
                p,
                columns=["symbol", "date", "raw_close", "raw_high", "raw_low", "amount",
                         "consecutive_limit_ups"],
            ))
        except Exception as e:  # noqa: BLE001
            logger.debug("读取日线分区失败 %s: %s", d, e)
    if not frames:
        return pl.DataFrame()

    daily = pl.concat(frames).sort(["symbol", "date"])
    # 个股涨跌幅：raw_close 对前收（不复权，除权日跳空不可避免）
    daily = daily.with_columns(pl.col("raw_close").shift(1).over("symbol").alias("prev"))
    daily = daily.with_columns([
        ((pl.col("raw_close") / pl.col("prev") - 1) * 100).alias("pct"),
        ((pl.col("raw_high") / pl.col("prev") - 1) * 100).alias("hi_pct"),
        ((pl.col("raw_low") / pl.col("prev") - 1) * 100).alias("lo_pct"),
        (pl.col("consecutive_limit_ups") >= 1).alias("is_limit_up"),
    ]).filter(pl.col("prev").is_not_null() & pl.col("pct").is_not_null())

    members = _member_frame(kind, data_dir, source)
    joined = daily.join(members, on="symbol", how="inner")
    if joined.height == 0:
        return pl.DataFrame()

    return (
        joined.group_by(["sector", "date"])
        .agg([
            pl.col("pct").mean().alias("avg_pct"),
            pl.col("hi_pct").mean().alias("hi_pct"),
            pl.col("lo_pct").mean().alias("lo_pct"),
            pl.col("amount").sum().alias("amount"),
            (pl.col("pct") > 0).sum().alias("ups"),
            (pl.col("pct") < 0).sum().alias("downs"),
            pl.col("is_limit_up").sum().alias("limit_ups"),
            pl.len().alias("count"),
        ])
        .sort(["sector", "date"])
    )


def _with_metrics(agg: "object") -> "object":
    """滚动指标：r3/r5、20 日量比、合成指数与 MA20、20 日新高。"""
    import polars as pl

    agg = agg.with_columns([
        pl.col("avg_pct").rolling_sum(3).over("sector").alias("r3"),
        pl.col("avg_pct").rolling_sum(5).over("sector").alias("r5"),
        pl.col("amount").rolling_mean(20, min_samples=5).shift(1).over("sector").alias("amt_ma20"),
    ])
    agg = agg.with_columns(
        pl.when(pl.col("amt_ma20") > 0).then(pl.col("amount") / pl.col("amt_ma20")).otherwise(None)
        .alias("vol_ratio"),
    )
    agg = agg.with_columns(
        (1 + pl.col("avg_pct") / 100).cum_prod().over("sector").alias("idx"),
    )
    # polars 同一批 with_columns 不能引用本批新列, ma20/prev_* 分三步算
    agg = agg.with_columns([
        pl.col("idx").rolling_mean(20, min_samples=5).over("sector").alias("ma20"),
        pl.col("idx").rolling_max(20, min_samples=5).over("sector").alias("idx_max20"),
    ])
    agg = agg.with_columns([
        pl.col("idx").shift(1).over("sector").alias("prev_idx"),
        pl.col("ma20").shift(1).over("sector").alias("prev_ma20"),
    ])
    return agg


def _classify_event(row: dict) -> str | None:
    """单日事件判定，严格按优先级顺序；返回第一个命中的事件类型。"""
    avg = row.get("avg_pct")
    r3 = row.get("r3")
    r5 = row.get("r5")
    vr = row.get("vol_ratio")
    idx = row.get("idx")
    ma20 = row.get("ma20")
    lo = row.get("lo_pct")
    prev_idx = row.get("prev_idx")
    prev_ma20 = row.get("prev_ma20")
    idx_max20 = row.get("idx_max20")
    if avg is None:
        return None

    # 高潮 = 近 5 日累计大涨 + 当日未转跌，否则昨天还在高潮、今天大跌仍判高潮（2024-10-09 实测）
    if r5 is not None and r5 >= 18 and avg >= 0:
        return "climax"
    if r3 is not None and r3 >= 9 and avg >= 2.5:
        return "accel"
    if avg >= 3 and ((vr is not None and vr >= 1.6) or avg >= 5):
        return "ignite"
    if idx is not None and ma20 is not None and prev_idx is not None and prev_ma20 is not None:
        if idx < ma20 and prev_idx >= prev_ma20:
            return "break"
    if lo is not None and lo >= 1.5:
        return "gap"
    if r5 is not None and r5 >= 8 and avg <= 0 and vr is not None and vr >= 1.5:
        return "stall"
    if r5 is not None and r5 <= -3 and avg <= -1.5:
        return "ebb"
    if r5 is not None and r5 >= 5 and avg <= -1.5:
        return "pull"
    if idx is not None and idx_max20 is not None and idx >= idx_max20:
        return "high"
    return None


def _stage_from_events(events: list[dict], recs: list[dict]) -> tuple[str, int]:
    """阶段 = 「近期是否被点燃 + 当前强弱」，返回 (stage, 距阶段起点天数)。

    只看最近一个事件会把"昨天退潮、今天暴涨"的板块误判为退潮（实测 CPO 就是），
    所以按结构判定：
      1. 近 3 日有 climax/accel/ignite → 直接定性；
      2. 近 10 日内启动过：仍强 → 延续原阶段，已转弱（r5<0 或跌破 MA20）→ 退潮；
      3. 15 日内启动过且近 3 日累计还在跌 → 退潮；
      4. 其余 → 蓄势。
    """
    if not recs:
        return "seed", 0
    last = recs[-1]
    r5 = last.get("r5")
    r3 = last.get("r3")
    idx = last.get("idx")
    ma20 = last.get("ma20")
    avg = last.get("avg_pct") or 0
    n = len(recs)

    def age(etype: str) -> int:
        cands = [n - 1 - e["_i"] for e in events if e["type"] == etype]
        return min(cands) if cands else 10**6

    a_climax, a_accel, a_ignite = age("climax"), age("accel"), age("ignite")
    weak = (r5 is not None and r5 < 0) or (idx is not None and ma20 is not None and idx < ma20)

    # 急跌即退潮：近 3 日出现回调/退潮事件且当日跌超 1.5%，即使 5 日累计仍为正
    # （924 行情 2024-10-09 上证大跌，滚动 r5 还在高位，只按 r5 判会把全线高潮延续到 10 月中）
    # stall（高位滞涨）与 break（跌破 20 日线）同样属于转弱信号，与 pull/ebb 合并计龄
    drop_age = min(age("pull"), age("ebb"), age("stall"), age("break"))
    if drop_age <= 3 and avg <= -1.5:
        return "ebb", drop_age

    # 高潮后首根大阴线：转弱事件会被「相邻吞并」吃掉（10-08 高潮优先级更高），
    # 所以这里直接用当日跌幅兜底，避免 2024-10-09 全线大跌仍显示高潮。
    launched_any = min(a_climax, a_accel, a_ignite)
    if avg <= -2.0 and launched_any <= 15:
        return "ebb", 0

    if a_climax <= 3:
        return "climax", a_climax
    if a_accel <= 3:
        return "accel", a_accel
    if a_ignite <= 3:
        return "ignite", a_ignite

    launched = min(a_climax, a_accel, a_ignite)
    if launched <= 10:
        etype = "climax" if a_climax == launched else ("accel" if a_accel == launched else "ignite")
        if weak:
            return "ebb", launched
        return etype, launched
    if launched <= 15 and weak and r3 is not None and r3 < 0:
        return "ebb", launched
    return "seed", 0


def compute_lifecycle(
    data_dir: Path,
    kind: str = "concept",
    as_of: date | None = None,
    lookback: int = 60,
    event_days: int = 20,
    source: str | None = None,
) -> dict:
    """计算全部板块的阶段与近 event_days 日事件时间线。"""
    import polars as pl

    key = (kind, str(as_of or ""), lookback, event_days, source or "")
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < _CACHE_TTL_S:
        return hit[1]

    dates = _recent_dates(data_dir, lookback, as_of)
    empty = {"date": str(as_of or ""), "kind": kind, "rows": [],
             "stats": {_STAGE_LABEL[s]: 0 for s in _STAGE_ORDER},
             "note": "无日线分区"}
    if not dates:
        return empty

    agg = _sector_daily(kind, data_dir, dates, source)
    if agg.height == 0:
        return empty
    agg = _with_metrics(agg)

    rows_out: list[dict] = []
    last_date = dates[-1]
    for part in agg.partition_by("sector", maintain_order=True):
        sector = part["sector"][0]
        recs = part.to_dicts()
        if len(recs) < 5:
            continue
        events: list[dict] = []
        prev_type: str | None = None
        for i, rec in enumerate(recs):
            etype = _classify_event(rec)
            if etype is None:
                continue
            # 相邻 1 日内低级别事件被高级别吞并
            if (prev_type is not None and _EVENT_PRIORITY[etype] > _EVENT_PRIORITY[prev_type]
                    and i - events[-1]["_i"] <= 1):
                continue
            events.append({
                "_i": i,
                "date": rec["date"],
                "type": etype,
                "label": _EVENT_LABEL[etype],
                "r5": rec.get("r5"),
                "r5_after": recs[-1].get("r5"),
            })
            prev_type = etype

        stage, age = _stage_from_events(events, recs)
        recent_date = recs[-1]["date"]
        # 只用最近 event_days 根内的事件做时间线展示
        timeline = [
            {"date": e["date"], "type": e["type"], "label": e["label"]}
            for e in events if len(recs) - e["_i"] <= event_days
        ]
        last = recs[-1]
        rows_out.append({
            "sector": sector,
            "stage": stage,
            "stage_label": _STAGE_LABEL[stage],
            "days_in_stage": age,
            "date": last["date"],
            "metrics": {
                "avg_pct": _round(last.get("avg_pct")),
                "r3": _round(last.get("r3")),
                "r5": _round(last.get("r5")),
                "vol_ratio": _round(last.get("vol_ratio"), 2),
                "limit_ups": int(last.get("limit_ups") or 0),
                "count": int(last.get("count") or 0),
                "amount": _round(last.get("amount"), 0),
                "ma20_gap_pct": _round(
                    (last["idx"] / last["ma20"] - 1) * 100
                    if last.get("idx") and last.get("ma20") else None,
                ),
            },
            "events": timeline,
        })

    stats = {_STAGE_LABEL[s]: 0 for s in _STAGE_ORDER}
    for r in rows_out:
        stats[r["stage_label"]] += 1

    result = {
        "date": last_date if not rows_out else max(r["date"] for r in rows_out),
        "kind": kind,
        "rows": rows_out,
        "stats": stats,
        "note": "板块日线为当日成分等权合成（成分取静态快照，不回溯历史成分）",
    }
    _CACHE[key] = (now, result)
    if len(_CACHE) > 32:
        for k in list(_CACHE)[:-16]:
            _CACHE.pop(k, None)
    return result


def _round(v, digits: int = 2):
    return None if v is None else round(float(v), digits)
