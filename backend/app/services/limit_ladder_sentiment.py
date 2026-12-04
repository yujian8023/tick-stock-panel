"""连板梯队 · 打板情绪块。

口径:
- live: 全市场梯队口径(含 ST/北交), 与页面顶部涨停/炸板数同源 (同一份 enriched df);
- history: market_metrics 收盘序列近 1250 交易日分位, value 为当日 live 值;
- phase: regime_history 的 phase 标签与连续天数。

不新增数据请求: 全部基于已加载的 df + 两只小 parquet (market_metrics / regime_history),
按 (path, mtime, size) 做进程内缓存。
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import polars as pl

logger = logging.getLogger(__name__)

_SH_TZ = timezone(timedelta(hours=8))
HIST_WINDOW = 1250
MIN_SAMPLES = 120
MIN_PREMIUM_SAMPLES = 5
MIN_POOL_FOR_RATE = 10
MIN_TIER_POOL_FOR_RATE = 3

_FILE_CACHE: dict[str, tuple[tuple[float, int], pl.DataFrame]] = {}
_FILE_CACHE_LOCK = threading.Lock()


def _load_cached(path: Path) -> pl.DataFrame:
    """按 (mtime, size) 缓存小 parquet, 避免每次请求重复读盘。"""
    try:
        st = path.stat()
    except OSError:
        return pl.DataFrame()
    key = str(path)
    sig = (st.st_mtime, st.st_size)
    with _FILE_CACHE_LOCK:
        hit = _FILE_CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    try:
        df = pl.read_parquet(path)
    except Exception as e:  # noqa: BLE001
        logger.warning("limit_ladder_sentiment: 读取 %s 失败 %s", path, e)
        return pl.DataFrame()
    with _FILE_CACHE_LOCK:
        _FILE_CACHE[key] = (sig, df)
    return df


def _round(v: float | None, n: int = 1) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return round(f, n)


def _quantile_block(values: list[float], value: float | None, *, min_samples: int = MIN_SAMPLES) -> dict:
    """返回 {value, pct, p10, p50, p90}。样本不足时 pct/分位为 None。"""
    out = {"value": _round(value, 1), "pct": None, "p10": None, "p50": None, "p90": None}
    if value is None:
        return out
    vals = [float(v) for v in values if v is not None and float(v) == float(v)]
    if len(vals) < min_samples:
        return out
    below = sum(1 for v in vals if v <= value)
    out["pct"] = int(round(below / len(vals) * 100))
    s = pl.Series(vals)
    out["p10"] = _round(s.quantile(0.1, interpolation="linear"), 1)
    out["p50"] = _round(s.quantile(0.5, interpolation="linear"), 1)
    out["p90"] = _round(s.quantile(0.9, interpolation="linear"), 1)
    return out


def _phase_block(regime: pl.DataFrame, as_of: date) -> dict | None:
    if regime.is_empty() or "phase" not in regime.columns or "date" not in regime.columns:
        return None
    from app.services.market_phase import PHASE_LABELS

    rows = regime.filter(pl.col("date") <= as_of).sort("date")
    if rows.is_empty():
        return None
    last = rows.tail(1).to_dicts()[0]
    phase = last.get("phase")
    if not phase:
        return None
    days = 1
    tail = rows.tail(60).to_dicts()
    for r in reversed(tail[:-1]):
        if r.get("phase") != phase:
            break
        days += 1
    return {
        "key": phase,
        "label": PHASE_LABELS.get(phase, phase),
        "days": days,
        "promo_rate": _round(last.get("promo_rate"), 4),
        "seal_rate": _round(last.get("seal_rate"), 4),
        "first_board": last.get("first_board"),
        "ge2_count": last.get("ge2_count"),
        "as_of": str(last.get("date")),
        "smoothed": True,
    }


def _mode(as_of: date, latest: date | None) -> str:
    now = datetime.now(_SH_TZ)
    if latest and as_of < latest:
        return "closed"
    return "closed" if now.time() >= time(15, 5) else "intraday"


def build_sentiment(as_of: date, df: pl.DataFrame, svc, data_dir: Path, latest: date | None) -> dict | None:
    """按队列表构建 sentiment 块; df 需含 status/boards/consecutive_limit_ups/change_pct/name/open/raw_close。"""
    if df.is_empty() or "status" not in df.columns:
        return None

    up_df = df.filter(pl.col("status") == "limit_up")
    broken_n = df.filter(pl.col("status") == "broken").height
    failed_n = df.filter(pl.col("status") == "failed").height
    up_n = up_df.height

    name_u = pl.col("name").cast(pl.Utf8, strict=False).str.to_uppercase().fill_null("")
    is_st = name_u.str.contains("ST")
    consec = pl.col("consecutive_limit_ups").fill_null(0)

    def _max_height(frame: pl.DataFrame) -> int | None:
        if frame.is_empty():
            return None
        v = frame.select(consec.max()).item()
        return int(v) if v is not None else None

    height = _max_height(up_df.filter(~is_st))
    height_st = _max_height(up_df.filter(is_st))

    seal_rate = round(up_n / (up_n + broken_n) * 100, 1) if (up_n + broken_n) > 0 else None

    # ── 晋级率: 昨日涨停池 (含今日停牌, 分母 91) → 今日涨停且连板 +1 ──
    promo: dict | None = None
    premium: dict | None = None
    try:
        prev = svc.load_prior_day_cols(as_of, ["symbol", "consecutive_limit_ups", "amount", "raw_close"])
    except Exception as e:  # noqa: BLE001
        logger.warning("limit_ladder_sentiment: 前一日梯队读取失败 %s", e)
        prev = pl.DataFrame()

    if not prev.is_empty() and "consecutive_limit_ups" in prev.columns:
        prev = (
            prev.rename({"consecutive_limit_ups": "prev_consec", "raw_close": "prev_raw_close"})
            .with_columns(
                pl.col("prev_consec").fill_null(0),
                pl.col("amount").fill_null(0) if "amount" in prev.columns else pl.lit(0.0).alias("amount"),
            )
        )
        # 剔除北交: 30% 涨跌幅与主板/双创不是同一套打板玩法, 也与文档基线 (91) 同口径
        pool = prev.filter(
            (pl.col("prev_consec") >= 1)
            & (pl.col("amount") > 0)
            & ~pl.col("symbol").str.ends_with(".BJ")
        )
        pool_n = pool.height

        today = df.select([
            pl.col("symbol"),
            pl.col("status"),
            consec.alias("consec"),
            pl.col("change_pct") if "change_pct" in df.columns else pl.lit(None).alias("change_pct"),
            pl.col("open") if "open" in df.columns else pl.lit(None).alias("open"),
            pl.col("raw_close") if "raw_close" in df.columns else pl.lit(None).alias("raw_close"),
        ])
        joined = pool.join(today, on="symbol", how="left")
        ok_df = joined.filter(
            (pl.col("status") == "limit_up") & (pl.col("consec") == pl.col("prev_consec") + 1)
        )
        ok_n = ok_df.height

        by_tier: list[dict] = []
        tier_pool = pool.group_by("prev_consec").agg(pl.len().alias("pool")).sort("prev_consec")
        tier_ok = ok_df.group_by("prev_consec").agg(pl.len().alias("ok"))
        merged = tier_pool.join(tier_ok, on="prev_consec", how="left").with_columns(pl.col("ok").fill_null(0))
        for r in merged.to_dicts():
            n = int(r["pool"])
            ok = int(r["ok"])
            by_tier.append({
                "from": int(r["prev_consec"]),
                "to": int(r["prev_consec"]) + 1,
                "pool": n,
                "ok": ok,
                "rate": round(ok / n * 100, 1) if n >= MIN_TIER_POOL_FOR_RATE else None,
            })

        promo = {
            "pool": pool_n,
            "ok": ok_n,
            "rate": round(ok_n / pool_n * 100, 1) if pool_n >= MIN_POOL_FOR_RATE else None,
            "min_pool": MIN_POOL_FOR_RATE,
            "by_tier": by_tier,
        }

        # ── 昨日涨停今日溢价 (收盘涨跌 / 开盘溢价) ──
        pj = joined.filter(pl.col("change_pct").is_not_null())
        # enriched 的 change_pct 是小数制 (0.0997 = +9.97%), 对外统一换算成百分数
        vals = [float(v) * 100 for v in pj["change_pct"].to_list() if v is not None]
        if len(vals) >= MIN_PREMIUM_SAMPLES:
            open_pcts: list[float] = []
            for r in pj.to_dicts():
                o, rc = r.get("open"), r.get("prev_raw_close")
                if o is None or not rc:
                    continue
                prev_close = float(rc)
                if prev_close > 0:
                    open_pcts.append((float(o) / prev_close - 1) * 100)
            s = pl.Series(vals)
            premium = {
                "pool": len(vals),
                "close_median": _round(s.median(), 2),
                "close_avg": _round(s.mean(), 2),
                "win_rate": _round(sum(1 for v in vals if v > 0) / len(vals) * 100, 1),
                "open_avg": _round(sum(open_pcts) / len(open_pcts), 2) if open_pcts else None,
                "open_win_rate": _round(sum(1 for v in open_pcts if v > 0) / len(open_pcts) * 100, 1) if open_pcts else None,
            }

    # ── 历史分位: market_metrics ──
    history: dict | None = None
    mm = _load_cached(Path(data_dir) / "market_metrics" / "market_metrics.parquet")
    if not mm.is_empty() and "date" in mm.columns:
        mm = mm.filter(pl.col("date") <= as_of).sort("date").tail(HIST_WINDOW)
        if not mm.is_empty():
            hist_as_of = mm["date"].max()
            stale = hist_as_of != as_of
            def col(name: str) -> list[float]:
                if name not in mm.columns:
                    return []
                return [float(v) * (100 if name in ("seal_rate", "promo_rate") else 1)
                        for v in mm[name].to_list() if v is not None]

            history = {
                "source": "market_metrics",
                "as_of": str(hist_as_of),
                "stale": stale,
                "limit_up": _quantile_block(col("limit_up"), float(up_n)),
                "seal_rate": _quantile_block(col("seal_rate"), seal_rate),
                "max_consecutive": _quantile_block(col("max_consecutive"), float(height) if height is not None else None),
                "promo": _quantile_block(col("promo_rate"), promo["rate"] if promo else None),
            }

    regime = _load_cached(Path(data_dir) / "regime_history" / "part.parquet")

    return {
        "as_of": str(as_of),
        "mode": _mode(as_of, latest),
        "live": {
            "limit_up": up_n,
            "broken": broken_n,
            "failed": failed_n,
            "seal_rate": seal_rate,
            "height": height,
            "height_st": height_st,
            "promo": promo,
            "premium": premium,
        },
        "history": history,
        "phase": _phase_block(regime, as_of),
        "notes": [
            "live 为全市场梯队口径（含 ST/北交），与顶部涨停/炸板数一致",
            "分位基于 market_metrics 收盘序列（近 1250 交易日）",
            "封单/首封/开板/涨停原因来自 fuyao 特色数据，缺失为 null",
        ],
    }
