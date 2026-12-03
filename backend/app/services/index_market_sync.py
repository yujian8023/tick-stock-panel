"""指数日K全量补全 — 东财 push2his 直连（零第三方依赖）。

背景：管道原有的指数日K同步走 tickflow 数据源，对内部 599 个指数里只有 8 个
（上证/深成/创业板/科创50 等主力）能拿到日线，其余 591 个每天不更新，导致
历史与日更同时截断。本模块用东财公开日K接口按 symbol 拉取最近窗口，upsert 进
`kline_index_daily` 与 `kline_index_enriched` 两张分区表，保持与原有分区 schema 一致。

设计要点：
- 幂等：按 (symbol, date) 覆盖，重复跑不会重复写；
- 只动窗口内日期分区，其它分区不读不写；
- 原子写：先写 .tmp 再 os.replace，避免半截文件；
- 软失败：单个 symbol 抓取失败只记 warning，不抛给调用方；
- 限流退避：东财连续请求会断连，默认 0.2s 间隔，单标的网络错误指数退避重试；
- 失败明细：返回 failed_symbols，由盘后管道决定 TickFlow 兜底或阶段告警，避免
  “508 个失败仍报成功”。
"""

from __future__ import annotations

import os
import time
from datetime import date, timedelta
from pathlib import Path

import polars as pl
import requests

logger = __import__("logging").getLogger(__name__)

EM_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EM_HEAD = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
EM_FIELDS = {
    "fields1": "f1,f2,f3,f4,f5,f6",
    "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
    "klt": "101",
    "fqt": "1",
    "lmt": "10000",
}

DAILY_COLS = ["symbol", "close", "open", "high", "low", "volume", "amount", "quote_ts", "date"]
ENRICHED_COLS = ["symbol", "date", "open", "high", "low", "close", "volume", "amount",
                 "raw_close", "raw_high", "raw_low", "quote_ts"]


def _secids(symbol: str) -> list[str]:
    code, sfx = symbol.split(".") if "." in symbol else (symbol, "SH")
    if sfx == "SH":
        return [f"1.{code}"]
    if sfx == "SZ":
        return [f"0.{code}"]
    return [f"0.{code}", f"1.{code}"]


def fetch_symbol(
    symbol: str,
    beg: str,
    end: str,
    timeout: int = 15,
    retries: int = 2,
    backoff_s: float = 0.8,
) -> pl.DataFrame:
    """抓单个指数在 [beg, end] 的日K；失败返回空表。

    东财在批量请求时经常直接断开连接（不是 HTTP 4xx/5xx，而是 RemoteDisconnected），
    这里做有限次指数退避重试。若接口正常返回但 klines 为空（停牌/无该日行情），
    不做重试，避免把“确实没有数据”误判成网络故障。
    """
    for attempt in range(retries + 1):
        had_error = False
        for secid in _secids(symbol):
            try:
                r = requests.get(
                    EM_URL,
                    params={**EM_FIELDS, "secid": secid, "beg": beg, "end": end},
                    headers=EM_HEAD,
                    timeout=timeout,
                )
                data = (r.json() or {}).get("data") or {}
                klines = data.get("klines") or []
            except Exception as e:  # noqa: BLE001
                had_error = True
                logger.debug("index fetch %s (%s) failed: %s", symbol, secid, e)
                continue
            if not klines:
                continue
            rows = []
            for k in klines:
                f = k.split(",")
                rows.append({
                    "symbol": symbol,
                    "date": date.fromisoformat(f[0]),
                    "open": float(f[1]),
                    "close": float(f[2]),
                    "high": float(f[3]),
                    "low": float(f[4]),
                    "volume": float(f[5]),
                    "amount": float(f[6]),
                })
            if rows:
                return pl.DataFrame(rows)

        # 接口有响应但没有 K 线：属于“当日无行情”，直接返回空表。
        if not had_error:
            break
        if attempt < retries:
            time.sleep(backoff_s * (2 ** attempt))
    return pl.DataFrame()


def _latest_local_date(data_dir: Path) -> date | None:
    root = data_dir / "kline_index_daily"
    if not root.exists():
        return None
    names = [d.name[5:] for d in root.glob("date=*") if d.is_dir()]
    if not names:
        return None
    return max(date.fromisoformat(n) for n in names)


def _covered_symbols(data_dir: Path, day: date) -> set[str]:
    """读取某日 kline_index_daily 分区里已有的指数代码。"""
    path = data_dir / "kline_index_daily" / f"date={day.isoformat()}" / "part.parquet"
    if not path.exists():
        return set()
    try:
        return set(pl.read_parquet(path, columns=["symbol"])["symbol"].to_list())
    except Exception as e:  # noqa: BLE001
        logger.warning("读取指数分区覆盖失败 %s: %s", path, e)
        return set()


def _safe_end_date() -> date:
    """只允许写入已收盘的交易日。

    东财接口在盘中会返回当日未收盘的快照价，直接落盘会污染历史，
    因此收盘(EOD 15:05)前一律以昨天为窗口上限。
    """
    from datetime import datetime

    now = datetime.now()
    if (now.hour, now.minute) >= (15, 5):
        return now.date()
    return now.date() - timedelta(days=1)


def _upsert(data_dir: Path, table: str, cols: list[str], rows: pl.DataFrame) -> int:
    """把 rows 按日期分区 upsert 进 table；返回涉及的日期数。"""
    if rows.is_empty():
        return 0
    root = data_dir / table
    root.mkdir(parents=True, exist_ok=True)
    written = 0
    for (d,), sub in rows.group_by("date", maintain_order=True):
        dpath = root / f"date={d.isoformat()}"
        dpath.mkdir(parents=True, exist_ok=True)
        p = dpath / "part.parquet"
        if p.exists():
            old = pl.read_parquet(p)
            old = old.filter(~pl.col("symbol").is_in(sub["symbol"].to_list()))
            out = pl.concat([old.select([c for c in cols if c in old.columns]),
                             sub.select([c for c in cols if c in sub.columns])],
                            how="diagonal_relaxed")
        else:
            out = sub
        out = out.with_columns(
            *[pl.col(c).cast(pl.Float64) for c in out.columns if c in ("open", "high", "low", "close", "volume", "amount", "raw_close", "raw_high", "raw_low")],
            pl.col("symbol").cast(pl.Utf8),
            pl.col("date").cast(pl.Date),
        )
        if "quote_ts" not in out.columns:
            out = out.with_columns(pl.lit(None, dtype=pl.Int64).alias("quote_ts"))
        out = out.select([c for c in cols if c in out.columns]).sort("symbol")
        tmp = dpath / "part.parquet.tmp"
        out.write_parquet(tmp)
        os.replace(tmp, p)
        written += 1
    return written


def sync_recent(
    data_dir: str | Path,
    lookback_days: int = 10,
    symbols: list[str] | None = None,
    sleep_s: float = 0.2,
) -> dict:
    """抓最近窗口并 upsert 到 daily + enriched。

    返回 {status, attempted, symbols, rows, daily_parts, enriched_parts, failed,
    failed_symbols, end}。failed_symbols 供管道做 TickFlow 兜底与阶段告警。
    """
    data_dir = Path(data_dir)
    inst_path = data_dir / "instruments_index" / "instruments_index.parquet"
    if symbols is None:
        if not inst_path.exists():
            return {"status": "no_instruments", "failed_symbols": []}
        symbols = pl.read_parquet(inst_path)["symbol"].to_list()
    symbols = sorted(set(s for s in symbols if s))

    end = _safe_end_date()
    beg = end - timedelta(days=max(1, lookback_days))
    latest = _latest_local_date(data_dir)
    if latest and (end - latest).days > 180:
        # 长期停机后不追全量，交给回补工具处理
        logger.warning("index daily 落后 %s 天，仅同步窗口", (end - latest).days)

    # 当日分区已存在时只补缺口：管道前面的 TickFlow 阶段通常已把 599 只补齐，
    # 再逐个打东财会白跑半小时、且大概率触发限流（2026-12-03 实测 586 次失败）。
    total_symbols = len(symbols)
    skipped_covered = 0
    if latest == end:
        covered = _covered_symbols(data_dir, end)
        if covered:
            pending = [s for s in symbols if s not in covered]
            skipped_covered = total_symbols - len(pending)
            if not pending:
                logger.info("index market sync: %s 已全覆盖 %d 只, 跳过", end, skipped_covered)
                return {
                    "status": "skipped",
                    "attempted": total_symbols,
                    "symbols": skipped_covered,
                    "rows": 0,
                    "daily_parts": 0,
                    "enriched_parts": 0,
                    "failed": 0,
                    "failed_symbols": [],
                    "end": end.isoformat(),
                    "skipped_covered": skipped_covered,
                }
            logger.info(
                "index market sync: %s 已覆盖 %d 只, 只补 %d 只",
                end, skipped_covered, len(pending),
            )
            symbols = pending

    beg_s, end_s = beg.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    frames: list[pl.DataFrame] = []
    failed: list[str] = []
    for i, sym in enumerate(symbols):
        df = fetch_symbol(sym, beg_s, end_s)
        if df.is_empty():
            failed.append(sym)
        else:
            frames.append(df)
        if sleep_s and i + 1 < len(symbols):
            time.sleep(sleep_s)

    if not frames:
        logger.warning(
            "index market sync: 0/%d symbols, %d failed (%s)",
            len(symbols), len(failed), ", ".join(failed[:8]),
        )
        return {
            "status": "empty",
            "attempted": total_symbols,
            "symbols": skipped_covered,
            "failed": len(failed),
            "failed_symbols": failed,
            "end": None,
            "skipped_covered": skipped_covered,
        }

    raw = pl.concat(frames, how="diagonal_relaxed")
    rows = raw.unique(subset=["symbol", "date"], keep="last")

    daily_rows = rows.with_columns(pl.lit(None, dtype=pl.Int64).alias("quote_ts")).select(DAILY_COLS)
    enriched_rows = rows.with_columns(
        pl.col("close").alias("raw_close"),
        pl.col("high").alias("raw_high"),
        pl.col("low").alias("raw_low"),
        pl.lit(None, dtype=pl.Int64).alias("quote_ts"),
    ).select(ENRICHED_COLS)

    d_parts = _upsert(data_dir, "kline_index_daily", DAILY_COLS, daily_rows)
    e_parts = _upsert(data_dir, "kline_index_enriched", ENRICHED_COLS, enriched_rows)
    logger.info(
        "index market sync: %d/%d symbols (%d 已覆盖跳过), %d rows, %d/%d parts, %d failed",
        len(frames) + skipped_covered, total_symbols, skipped_covered,
        rows.height, d_parts, e_parts, len(failed),
    )
    if failed:
        logger.warning("index market sync failed symbols (%d): %s",
                       len(failed), ", ".join(failed[:20]))
    return {
        "status": "ok",
        "attempted": total_symbols,
        "symbols": len(frames) + skipped_covered,
        "rows": rows.height,
        "daily_parts": d_parts,
        "enriched_parts": e_parts,
        "failed": len(failed),
        "failed_symbols": failed,
        "end": rows["date"].max().isoformat() if rows.height else None,
        "skipped_covered": skipped_covered,
    }


if __name__ == "__main__":
    import logging
    import sys

    logging.basicConfig(level=logging.INFO)
    target = sys.argv[1] if len(sys.argv) > 1 else "/app/data"
    print(sync_recent(target))
