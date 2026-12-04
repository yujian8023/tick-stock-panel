"""分钟 K 缺口体检 — 按交易日 × 标的分根数, 找出残缺与整日缺失。

背景: 本地分钟分区可能来自不同源 (TickFlow 240/241 根、新浪免费源 238 根、盘中
实时 flush 的片段), 出问题时表现为"某天分时突然白屏/根数变少", 而 `/api/kline/minute`
只回一个空态, 无法定位是哪天、哪些标的、缺多少。

判据 (对齐上游 `32d90927` minute_gaps):
- 完整基准 240 根 (09:31-11:30 + 13:01-15:00), 容差 0.9 → 少于 216 根算"残缺";
- 当日 (未收盘) 按已开盘分钟折算, 不用 240 硬判;
- 预期标的取当日日 K 中 volume > 0 的标的, 有日 K 但没分钟行 → "整日缺失";
- 日 K volume = 0 (停牌) 不计缺口, 也不计入预期;
- 单次最多返回 200 条明细, 汇总始终按全量统计。

只读: 只读 parquet, 不写任何数据。修复仍走现有"按日重拉"。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time
from pathlib import Path

import polars as pl

from app.market_time import CN_TZ

logger = logging.getLogger(__name__)

EXPECTED_BARS = 240
TOLERANCE = 0.9
MAX_ITEMS = 200
DEFAULT_DAYS = 10

_MORNING = (dt_time(9, 31), dt_time(11, 30))
_AFTERNOON = (dt_time(13, 1), dt_time(15, 0))


@dataclass(frozen=True)
class MinuteGap:
    day: date
    symbol: str
    bars: int
    expected: int
    kind: str  # short=根数不足 / missing=整日缺失


def _session_minutes_elapsed(now: datetime | None = None) -> int:
    """当日已收盘的分钟根数 (09:31 起算, 上限 240)。"""
    now = now or datetime.now(CN_TZ)
    t = now.timetz().replace(tzinfo=None)
    if t < _MORNING[0]:
        return 0
    if t <= _MORNING[1]:
        return max(0, (now.hour * 60 + now.minute) - (9 * 60 + 30))
    morning = 120
    if t < _AFTERNOON[0]:
        return morning
    if t <= _AFTERNOON[1]:
        return morning + max(0, (now.hour * 60 + now.minute) - (13 * 60))
    return EXPECTED_BARS


def _expected_for(day: date, *, today: date, now: datetime) -> int:
    if day < today:
        return EXPECTED_BARS
    return min(EXPECTED_BARS, _session_minutes_elapsed(now))


def _minute_counts(part: Path) -> dict[str, int]:
    if not part.exists():
        return {}
    try:
        df = pl.read_parquet(part, columns=["symbol"])
    except Exception:  # noqa: BLE001 — 坏文件按整日缺失处理, 不阻断体检
        logger.warning("读取分钟分区失败: %s", part, exc_info=True)
        return {}
    if df.is_empty():
        return {}
    return dict(df.group_by("symbol").len().iter_rows())


def _daily_volumes(part: Path) -> dict[str, float] | None:
    """当日日K的 {symbol: volume}; 分区不存在返回 None。"""
    if not part.exists():
        return None
    try:
        df = pl.read_parquet(part, columns=["symbol", "volume"])
    except Exception:  # noqa: BLE001
        logger.warning("读取日K分区失败: %s", part, exc_info=True)
        return None
    return {s: (v or 0.0) for s, v in df.iter_rows()}


def scan_minute_gaps(
    data_dir: Path,
    *,
    days: int = DEFAULT_DAYS,
    max_items: int = MAX_ITEMS,
    scope: str = "covered",
    today: date | None = None,
    now: datetime | None = None,
) -> dict:
    """扫描最近 `days` 个自然日的分钟覆盖, 返回汇总 + 明细。

    scope:
    - "covered" (默认): 只体检窗口内有分钟数据的标的。分钟 K 本就只覆盖预热/自选
      子集, 用全市场当日 K 做分母会得到"99.6% 缺失"的噪声报告。
    - "all": 用当日有成交的全市场标的做分母, 用于整体覆盖率审计。
    """
    if scope not in ("covered", "all"):
        raise ValueError(f"未知 scope: {scope} (可选 covered/all)")
    today = today or datetime.now(CN_TZ).date()
    now = now or datetime.now(CN_TZ)
    minute_root = data_dir / "kline_minute"
    daily_root = data_dir / "kline_daily"

    day_dirs = []
    if minute_root.exists():
        for d in minute_root.glob("date=*"):
            try:
                day_dirs.append((date.fromisoformat(d.name[5:]), d / "part.parquet"))
            except ValueError:
                continue
    if daily_root.exists():
        seen = {d for d, _ in day_dirs}
        for d in daily_root.glob("date=*"):
            try:
                day = date.fromisoformat(d.name[5:])
            except ValueError:
                continue
            if day not in seen:
                day_dirs.append((day, minute_root / f"date={day}" / "part.parquet"))

    day_dirs = [x for x in day_dirs if x[0] <= today]
    day_dirs.sort(reverse=True)
    day_dirs = day_dirs[: max(1, days)]

    counts_by_day = {day: _minute_counts(part) for day, part in day_dirs}
    covered_universe: set[str] = set()
    for counts in counts_by_day.values():
        covered_universe |= set(counts)

    summary: list[dict] = []
    issues: list[MinuteGap] = []
    for day, _ in day_dirs:
        expected = _expected_for(day, today=today, now=now)
        if expected <= 0:
            continue
        volumes = _daily_volumes(daily_root / f"date={day}" / "part.parquet")
        counts = counts_by_day[day]
        if scope == "all":
            universe = set(volumes or {}) | set(counts)
        else:
            universe = set(counts)
            if volumes is not None:
                # 窗口内有分钟数据的标的, 若当天有日K却没分钟行 → 整日缺失
                universe |= covered_universe & set(volumes)
        # 停牌 (日K volume=0) 本身没有分钟行, 不算缺口
        if volumes is not None:
            universe = {s for s in universe if volumes.get(s, 1.0) > 0}
        if not universe:
            continue
        threshold = max(1, int(expected * TOLERANCE))
        missing = 0
        short = 0
        bars_list: list[int] = []
        for sym in sorted(universe):
            bars = counts.get(sym, 0)
            bars_list.append(bars)
            if bars == 0:
                missing += 1
                issues.append(MinuteGap(day, sym, 0, expected, "missing"))
            elif bars < threshold:
                short += 1
                issues.append(MinuteGap(day, sym, bars, expected, "short"))
        covered = len(universe) - missing
        bars_sorted = sorted(bars_list)
        summary.append({
            "date": day.isoformat(),
            "expected_bars": expected,
            "universe": len(universe),
            "covered": covered,
            "missing": missing,
            "short": short,
            "coverage_pct": round(covered / len(universe) * 100, 1) if universe else None,
            "median_bars": bars_sorted[len(bars_sorted) // 2] if bars_sorted else 0,
            "min_bars": bars_sorted[0] if bars_sorted else 0,
        })

    issues.sort(key=lambda g: (g.kind != "short", g.day, g.symbol), reverse=False)
    limited = issues[: max(1, max_items)]
    return {
        "days_scanned": len(summary),
        "total_issues": len(issues),
        "summary": summary,
        "issues": [
            {
                "date": g.day.isoformat(), "symbol": g.symbol,
                "bars": g.bars, "expected": g.expected, "kind": g.kind,
            }
            for g in limited
        ],
        "truncated": len(issues) > len(limited),
    }
