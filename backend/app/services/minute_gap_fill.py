"""分钟 K 缺口自动补缺 — 体检出缺口后, 用免费源按日回填。

背景: 当前部署往往没有 `kline.minute.batch` 能力 (内置 stocksdk 只给日 K),
`sync_and_persist_minute` 会直接返回 0, 分钟数据只能靠免费源 (新浪, 近 5 日
1 分钟线) 在"被请求时"落盘。一旦某天没人点, 那天就是空的 —— 12-03 只剩 1 只
就是这么来的。

本模块把"体检 → 取数 → 合并落盘"固化成一条可定时执行的链路:

1. `minute_gaps.scan_minute_gaps(scope="covered")` 找残缺/整日缺失;
2. 按"日期从旧到新"排队 (免费源窗口约 5 个交易日, 老数据先失效);
3. 每只标的只拉一次免费源, 再按日期切片, 经 `_write_minute_partition` 合并;
4. 写前做口径校验: 用本地已有交易日收盘价与免费源比对, 偏差 > 0.5% 视为
   复权口径不一致, 跳过该标的 (宁缺勿错, 混口径会画出断裂的分时)。

只补 `covered` 口径 (窗口内有过分钟数据的标的), 不对全市场扫射: 免费源承受不了,
且全市场"缺失"多数是本来就没预热, 不是故障。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime
from pathlib import Path

import polars as pl

from app.market_time import CN_TZ
from app.services import minute_free, minute_gaps
from app.services.kline_sync import _write_minute_partition

logger = logging.getLogger(__name__)

FREE_LOOKBACK_DAYS = 6          # 免费源 1 分钟线覆盖约 5 个交易日, 多取 1 天做锚点
DEFAULT_DAYS = 3                # 默认只补最近 3 个自然日
DEFAULT_MAX_SYMBOLS = 200       # 单轮上限, 免费源是外部服务
BASIS_TOLERANCE = 0.005         # 收盘价相对偏差容忍度
MAX_SECONDS = 900               # 单轮耗时上限, 超时留到下一轮

_running = threading.Lock()


def _local_last_close(minute_dir: Path, day: date, symbol: str) -> float | None:
    """本地某日该标的最后一根收盘价; 无数据返回 None。"""
    part = minute_dir / f"date={day}" / "part.parquet"
    if not part.exists():
        return None
    try:
        df = pl.read_parquet(part, columns=["symbol", "datetime", "close"])
    except Exception:  # noqa: BLE001 — 坏分区按无锚点处理, 不阻断补缺
        logger.warning("读取分钟分区失败: %s", part, exc_info=True)
        return None
    df = df.filter((pl.col("symbol") == symbol) & pl.col("close").is_not_null())
    if df.is_empty():
        return None
    df = df.sort("datetime")
    return float(df["close"][-1])


def _free_last_close(frame: pl.DataFrame, day: date) -> float | None:
    if frame.is_empty() or "datetime" not in frame.columns:
        return None
    sub = frame.filter(pl.col("datetime").dt.date() == day).sort("datetime")
    if sub.is_empty():
        return None
    return float(sub["close"][-1])


def check_basis(
    minute_dir: Path, symbol: str, frame: pl.DataFrame, *, lookback_days: int = FREE_LOOKBACK_DAYS,
) -> tuple[bool, float | None, str | None]:
    """用最近一个有本地数据的交易日做口径锚点。

    返回 (是否可信, 比值, 锚点日期)。找不到锚点时视为"无可校验" → 可信 (只有这一
    天数据, 不存在混口径断裂), 但调用方会计入 basis_unverified。
    """
    days = sorted({d for d in frame["datetime"].dt.date().unique().to_list() if d}, reverse=True)
    for day in days[:lookback_days]:
        local = _local_last_close(minute_dir, day, symbol)
        if local is None or local <= 0:
            continue
        free = _free_last_close(frame, day)
        if free is None or free <= 0:
            continue
        ratio = free / local
        return abs(ratio - 1.0) <= BASIS_TOLERANCE, round(ratio, 6), day.isoformat()
    return True, None, None


def plan(
    data_dir: Path,
    *,
    days: int = DEFAULT_DAYS,
    max_symbols: int = DEFAULT_MAX_SYMBOLS,
    today: date | None = None,
    now: datetime | None = None,
) -> dict:
    """体检并按"日期从旧到新"排出补缺清单 (只排, 不写)。"""
    days = max(1, min(FREE_LOOKBACK_DAYS, int(days)))
    max_symbols = max(1, min(2000, int(max_symbols)))
    scan = minute_gaps.scan_minute_gaps(
        data_dir, days=days, max_items=5000, scope="covered", today=today, now=now,
    )
    items: list[tuple[date, str, str]] = []
    for iss in scan["issues"]:
        try:
            d = date.fromisoformat(iss["date"])
        except (KeyError, ValueError):
            continue
        items.append((d, iss["symbol"], iss["kind"]))
    # 老日期先补: 免费源窗口滚动, 拖一天就可能永远拉不到了
    items.sort(key=lambda x: (x[0], x[2] != "missing", x[1]))
    picked = items[:max_symbols]
    return {
        "scanned_issues": scan["total_issues"],
        "planned": len(picked),
        "truncated": len(items) > len(picked),
        "items": [{"date": d.isoformat(), "symbol": s, "kind": k} for d, s, k in picked],
        "summary": scan["summary"],
    }


def run(
    repo,
    *,
    days: int = DEFAULT_DAYS,
    max_symbols: int = DEFAULT_MAX_SYMBOLS,
    dry_run: bool = False,
    today: date | None = None,
    now: datetime | None = None,
    fetcher=None,
) -> dict:
    """执行补缺。fetcher 仅供测试注入, 生产走免费源。"""
    stat: dict = {
        "status": "ok", "dry_run": dry_run, "days": days,
        "scanned_issues": 0, "planned": 0, "truncated": False,
        "symbols": 0, "filled": 0, "bars": 0,
        "skipped_no_source": 0, "basis_mismatch": 0, "basis_unverified": 0,
        "failed": 0, "elapsed_s": 0.0, "remaining_issues": None,
    }
    if repo is None:
        stat.update(status="no_repo")
        return stat
    if not _running.acquire(blocking=False):
        stat.update(status="already_running")
        return stat
    t0 = time.monotonic()
    try:
        data_dir = Path(repo.store.data_dir)
        minute_dir = data_dir / "kline_minute"
        plan_out = plan(data_dir, days=days, max_symbols=max_symbols, today=today, now=now)
        stat.update(
            scanned_issues=plan_out["scanned_issues"],
            planned=plan_out["planned"],
            truncated=plan_out["truncated"],
        )
        if dry_run or not plan_out["items"]:
            stat["elapsed_s"] = round(time.monotonic() - t0, 2)
            return stat

        by_symbol: dict[str, list[date]] = {}
        for it in plan_out["items"]:
            by_symbol.setdefault(it["symbol"], []).append(date.fromisoformat(it["date"]))
        stat["symbols"] = len(by_symbol)

        fetch = fetcher or (
            lambda sym: minute_free.fetch_minute_free_range(
                sym, days=FREE_LOOKBACK_DAYS,
            )[0]
        )
        for sym, dates in by_symbol.items():
            if time.monotonic() - t0 > MAX_SECONDS:
                logger.info("分钟补缺达到耗时上限 %ss, 剩余标的留到下一轮", MAX_SECONDS)
                break
            try:
                frame = fetch(sym)
            except Exception as e:  # noqa: BLE001 — 单票失败不影响其余
                stat["failed"] += 1
                logger.warning("分钟补缺取数失败 %s: %s", sym, e)
                continue
            if frame is None or frame.is_empty():
                stat["skipped_no_source"] += len(dates)
                continue

            ok, ratio, anchor = check_basis(minute_dir, sym, frame)
            if not ok:
                stat["basis_mismatch"] += len(dates)
                logger.warning(
                    "分钟补缺跳过错口径标的 %s: 锚点 %s 免费源/本地=%.4f", sym, anchor, ratio or 0,
                )
                continue
            if ratio is None:
                stat["basis_unverified"] += len(dates)

            for day in sorted(set(dates)):
                part = frame.filter(pl.col("datetime").dt.date() == day)
                if part.is_empty():
                    stat["skipped_no_source"] += 1
                    continue
                try:
                    with repo._write_lock:
                        _write_minute_partition(part, minute_dir)
                    stat["filled"] += 1
                    stat["bars"] += part.height
                except Exception as e:  # noqa: BLE001
                    stat["failed"] += 1
                    logger.warning("分钟补缺落盘失败 %s %s: %s", sym, day, e)

        if stat["filled"]:
            try:
                from app.jobs.daily_pipeline import _refresh_single_view

                _refresh_single_view(repo, "kline_minute")
            except Exception as e:  # noqa: BLE001
                logger.warning("分钟补缺后刷新视图失败: %s", e)

        remaining = minute_gaps.scan_minute_gaps(
            data_dir, days=days, max_items=1, scope="covered", today=today, now=now,
        )
        stat["remaining_issues"] = remaining["total_issues"]
        stat["elapsed_s"] = round(time.monotonic() - t0, 2)
        logger.info(
            "分钟补缺完成: 计划 %d 条/失败 %d, 落盘 %d 条 %d 根, 跳过(无源) %d, "
            "口径不符 %d, 剩余缺口 %d 条, 用时 %.1fs",
            stat["planned"], stat["failed"], stat["filled"], stat["bars"],
            stat["skipped_no_source"], stat["basis_mismatch"],
            stat["remaining_issues"], stat["elapsed_s"],
        )
        return stat
    except Exception as e:  # noqa: BLE001 — 定时任务不向上抛, 只记录
        logger.exception("分钟补缺异常: %s", e)
        stat.update(status="error", error=str(e), elapsed_s=round(time.monotonic() - t0, 2))
        return stat
    finally:
        _running.release()
