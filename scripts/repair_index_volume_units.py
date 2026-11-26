"""指数日K成交量单位修复与缺失标的回补 — 「股」→「手」。

背景: 盘中实时快照(扶摇指数接口)的 volume 单位是「股」，而 kline_index_daily /
kline_index_enriched 历史统一存「手」。实时行 merge 进当日分区后，成交量被放大
100 倍（2026-11-25 深市三指数、2026-11-26 核心八指数），污染成交量副图、VOL 均线
与量比。写入侧已在 quote_service._normalize_index_volume 加量级守卫，本脚本处理
两类存量问题:

1. --fix-units: 对指定日期分区，按「近 5 日中位数」识别 ×100 行并 ÷100；
2. --fill-missing: 以参考日全量为基准，用东财权威日K 回补目标日缺失标的，
   同时用权威值覆盖当天带 quote_ts 的实时行（顺带修正单位）。

用法(容器内):
    docker cp scripts/repair_index_volume_units.py tsp:/tmp/fixunits.py
    docker exec -w /app tsp /app/.venv/bin/python /tmp/fixunits.py --fix-units 2026-11-25 --dry-run
    docker exec -w /app tsp /app/.venv/bin/python /tmp/fixunits.py --fix-units 2026-11-25
    docker exec -w /app tsp /app/.venv/bin/python /tmp/fixunits.py --fill-missing 2026-11-24 2026-11-25

注意: index_market_sync.sync_recent 的窗口上限受 _safe_end_date 约束 —
15:05 前只写到昨天，因此回补当日(如 2026-11-26)需等收盘后再跑。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path

import polars as pl

TABLES = ("kline_index_daily", "kline_index_enriched")
BASE_WINDOW = 5
RATIO_LO = 20.0      # 今日量 / 近 5 日中位数 ≥ 20 倍 → 视为「股」
RATIO_HI = 1000.0    # 上限，防极端脏值
POST_RATIO_MAX = 10.0  # ÷100 后仍 >10 倍 → 口径异常，保留原值


def _baseline(data_dir: Path, before: str, n: int = BASE_WINDOW) -> dict[str, float]:
    """取 before 日期之前 n 个交易日的 volume 中位数（抗单日 ×100 污染）。"""
    root = data_dir / "kline_index_daily"
    dates = sorted(p.name[5:] for p in root.glob("date=*") if p.is_dir() and p.name[5:] < before)
    frames: list[pl.DataFrame] = []
    for d in dates[-n:]:
        p = root / f"date={d}" / "part.parquet"
        if p.exists():
            try:
                frames.append(pl.read_parquet(p, columns=["symbol", "volume"]))
            except Exception:  # noqa: BLE001
                continue
    if not frames:
        return {}
    agg = (
        pl.concat(frames, how="diagonal_relaxed")
        .filter(pl.col("volume").is_not_null() & (pl.col("volume") > 0))
        .group_by("symbol")
        .agg(pl.col("volume").median())
    )
    return dict(zip(agg["symbol"].to_list(), agg["volume"].to_list()))


def _atomic_write(path: Path, df: pl.DataFrame) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    df.write_parquet(tmp)
    os.replace(tmp, path)


def fix_units(data_dir: Path, dates: list[str], dry_run: bool) -> int:
    """把明显「股」口径的 volume ÷100；返回修正行数。"""
    fixed_total = 0
    for d in dates:
        base = _baseline(data_dir, d)
        if not base:
            print(f"{d}: 无历史基准，跳过")
            continue
        prev_df = pl.DataFrame({"symbol": list(base.keys()), "_base": list(base.values())}).with_columns(
            pl.col("symbol").cast(pl.Utf8), pl.col("_base").cast(pl.Float64)
        )
        for table in TABLES:
            p = data_dir / table / f"date={d}" / "part.parquet"
            if not p.exists():
                continue
            df = pl.read_parquet(p)
            if "volume" not in df.columns or df.is_empty():
                continue
            joined = df.join(prev_df, on="symbol", how="left")
            ratio = pl.col("volume").cast(pl.Float64) / pl.col("_base")
            flag = (ratio >= RATIO_LO) & (ratio <= RATIO_HI)
            joined = joined.with_columns(
                pl.when(flag).then(pl.col("volume") / 100.0).otherwise(pl.col("volume")).alias("_new")
            )
            suspicious = joined.filter(
                flag & ((pl.col("_new").cast(pl.Float64) / pl.col("_base")) > POST_RATIO_MAX)
            )
            hit = joined.filter(flag).height
            if hit == 0:
                print(f"{d} {table}: 无异常 (rows={df.height})")
                continue
            out = joined.with_columns(
                pl.when(
                    flag
                    & ~(
                        (pl.col("_new").cast(pl.Float64) / pl.col("_base")) > POST_RATIO_MAX
                    )
                )
                .then(pl.col("_new"))
                .otherwise(pl.col("volume"))
                .alias("volume")
            ).select(df.columns)
            fixed_total += hit - suspicious.height
            sample = joined.filter(flag).select("symbol", "volume", "_new", "_base").rows()[:3]
            print(f"{d} {table}: 命中 {hit} 行 (可疑回退 {suspicious.height}) 例: {sample}")
            if suspicious.height:
                print(f"  可疑行(÷100 后仍 >{POST_RATIO_MAX} 倍): {suspicious.select('symbol', '_new', '_base').rows()[:5]}")
            if not dry_run:
                _atomic_write(p, out)
                print(f"  已写回 {p}")
    print(f"合计修正 {fixed_total} 行{' (dry-run 未写盘)' if dry_run else ''}")
    return fixed_total


def fill_missing(
    data_dir: Path,
    ref_date: str,
    target_date: str,
    dry_run: bool,
    sleep_s: float = 0.35,
    batch: int = 100,
    pause: int = 20,
) -> int:
    """以 ref_date 全量为基准回补 target_date 缺失标的 + 覆盖实时行。

    东财对高频串行请求会限流（一次 500+ 连发时大面积返回空），因此按批发送、
    批间暂停，整批失败时再退避重试一次。
    """
    ref_p = data_dir / "kline_index_daily" / f"date={ref_date}" / "part.parquet"
    tgt_p = data_dir / "kline_index_daily" / f"date={target_date}" / "part.parquet"
    if not ref_p.exists():
        print(f"参考分区不存在: {ref_p}")
        return 1
    ref = set(pl.read_parquet(ref_p, columns=["symbol"])["symbol"].to_list())
    if tgt_p.exists():
        tgt_df = pl.read_parquet(tgt_p, columns=["symbol", "quote_ts"])
        tgt = set(tgt_df["symbol"].to_list())
        realtime = set(tgt_df.filter(pl.col("quote_ts").is_not_null())["symbol"].to_list())
    else:
        tgt, realtime = set(), set()
    missing = sorted(ref - tgt)
    symbols = sorted(set(missing) | realtime)
    print(f"ref={len(ref)} target={len(tgt)} missing={len(missing)} realtime={len(realtime)} 待回补={len(symbols)}")
    if not symbols:
        return 0
    if dry_run:
        print("dry-run, 不执行同步。样例:", symbols[:8])
        return 0
    import time

    from app.services import index_market_sync

    total_rows = 0
    for i in range(0, len(symbols), batch):
        part = symbols[i : i + batch]
        res = index_market_sync.sync_recent(data_dir, lookback_days=3, symbols=part, sleep_s=sleep_s)
        total_rows += res.get("rows", 0)
        print(f"批 {i // batch + 1}: {res}")
        if res.get("failed", 0) >= len(part) and i + batch < len(symbols):
            print("整批失败(疑似限流), 退避 60s 后重试该批")
            time.sleep(60)
            res = index_market_sync.sync_recent(data_dir, lookback_days=3, symbols=part, sleep_s=sleep_s * 2)
            total_rows += res.get("rows", 0)
            print(f"  重试: {res}")
        if i + batch < len(symbols):
            time.sleep(pause)
    print(f"回补累计写入 {total_rows} 行")
    return 0


def _tencent_symbol(symbol: str) -> str:
    code, sfx = (symbol.split(".") + ["SH"])[:2] if "." in symbol else (symbol, "SH")
    return ("sh" if sfx.upper() == "SH" else "sz") + code


def _fetch_tencent(symbol: str, n: int = 8, timeout: int = 15, retries: int = 2) -> pl.DataFrame:
    """腾讯日K备用源: [date, open, close, high, low, volume(手)]；无成交额。

    腾讯在限流时会返回非 JSON 空响应，必须异常兜底 + 退避重试，否则整批中断。
    """
    import time

    import requests

    code = _tencent_symbol(symbol)
    rows: list = []
    for attempt in range(retries + 1):
        try:
            r = requests.get(
                "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                params={"param": f"{code},day,,,{n},qfq"},
                timeout=timeout,
            )
            data = (r.json() or {}).get("data") or {}
            node = data.get(code) or {}
            rows = node.get("day") or node.get("qfqday") or []
            break
        except Exception:  # noqa: BLE001
            rows = []
            time.sleep(1.0 + attempt * 2)
    out = []
    for it in rows:
        if len(it) < 6:
            continue
        try:
            out.append(
                {
                    "symbol": symbol,
                    "date": date.fromisoformat(str(it[0])),
                    "open": float(it[1]),
                    "close": float(it[2]),
                    "high": float(it[3]),
                    "low": float(it[4]),
                    "volume": float(it[5]),
                    "amount": None,
                }
            )
        except (TypeError, ValueError):
            continue
    return pl.DataFrame(out) if out else pl.DataFrame()


def fill_from_tencent(
    data_dir: Path, ref_date: str, target_date: str, sleep_s: float, dry_run: bool
) -> int:
    """东财限流时的备用回补: 用腾讯日K补齐目标日缺失标的的 OHLCV（amount 为空）。

    腾讯接口不提供历史成交额，amount 留空并记录，待东财恢复后再用
    --fill-missing 覆盖补额（upsert 会整行替换同 symbol 同日行）。
    """
    from app.services import index_market_sync as ims

    ref_p = data_dir / "kline_index_daily" / f"date={ref_date}" / "part.parquet"
    tgt_p = data_dir / "kline_index_daily" / f"date={target_date}" / "part.parquet"
    ref = set(pl.read_parquet(ref_p, columns=["symbol"])["symbol"].to_list())
    tgt = set(pl.read_parquet(tgt_p, columns=["symbol"])["symbol"].to_list()) if tgt_p.exists() else set()
    missing = sorted(ref - tgt)
    print(f"ref={len(ref)} target={len(tgt)} missing={len(missing)}")
    if dry_run or not missing:
        print("dry-run 或无缺口", missing[:6])
        return 0
    import time

    target = date.fromisoformat(target_date)
    frames: list[pl.DataFrame] = []
    failed: list[str] = []
    for i, sym in enumerate(missing, 1):
        df = _fetch_tencent(sym)
        if df.is_empty():
            failed.append(sym)
        else:
            hit = df.filter(pl.col("date") == target).select(
                "symbol", "date", "open", "high", "low", "close", "volume", "amount"
            )
            if not hit.is_empty():
                frames.append(hit)
        if i % 50 == 0:
            print(f"  进度 {i}/{len(missing)} 成功 {len(frames)} 失败 {len(failed)}")
        time.sleep(sleep_s)
    if frames:
        raw = pl.concat(frames)
        ims._upsert(data_dir, "kline_index_daily", ims.DAILY_COLS, raw)
        enriched = raw.with_columns(
            pl.col("close").alias("raw_close"),
            pl.col("high").alias("raw_high"),
            pl.col("low").alias("raw_low"),
        )
        ims._upsert(data_dir, "kline_index_enriched", ims.ENRICHED_COLS, enriched)
        print(f"腾讯补量: 写入 {raw.height} 行 (amount 待东财恢复后补)")
    print(f"失败 {len(failed)} 只: {failed[:10]}")
    return 0


# 同花顺指数内部代码（d.10jqka.com.cn）映射：仅收录已逐只验证过的
THS_INDEX_MAP = {
    "000001.SH": "1A0001",  # 上证指数
    "000002.SH": "1A0002",  # Ａ股指数
    "000003.SH": "1A0003",  # Ｂ股指数
    "000680.SH": "1B0680",  # 科创综指
    "000688.SH": "1B0688",  # 科创50
}


def _ths_symbol(symbol: str) -> str | None:
    """指数代码 → 同花顺内部代码；无法确定映射的返回 None（不猜测）。"""
    if symbol in THS_INDEX_MAP:
        return THS_INDEX_MAP[symbol]
    code, mkt = symbol.split(".")
    if mkt == "SZ" and code.startswith("399"):
        return code
    return None


def _fetch_ths(code: str, target: date, timeout: int = 10, retries: int = 2) -> dict | None:
    """同花顺日K last.js（140 根，含量(股)与额(元)），取目标日行。"""
    import json
    import time

    import requests

    url = f"http://d.10jqka.com.cn/v6/line/hs_{code}/01/last.js"
    headers = {
        "Referer": "http://stockpage.10jqka.com.cn/",
        "User-Agent": "Mozilla/5.0",
    }
    for k in range(retries + 1):
        try:
            r = requests.get(url, headers=headers, timeout=timeout)
            t = r.text.strip()
            if not (t.endswith(")") and "(" in t):
                raise ValueError(f"非 JSONP 响应: {t[:40]}")
            obj = json.loads(t[t.index("(") + 1: t.rindex(")")])
            for line in obj.get("data", "").split(";"):
                f = line.split(",")
                if len(f) >= 7 and f[0] == target.strftime("%Y%m%d"):
                    return {
                        "open": float(f[1]),
                        "high": float(f[2]),
                        "low": float(f[3]),
                        "close": float(f[4]),
                        "volume": float(f[5]) / 100.0,  # 股 → 手
                        "amount": float(f[6]),
                    }
            return None  # 该日无数据
        except Exception as e:
            if k < retries:
                time.sleep(2 + k * 2)
            else:
                print(f"  {code} 失败: {e}")
    return None


def fill_from_ths(
    data_dir: Path, target_date: str, sleep_s: float, batch: int, pause: int, dry_run: bool
) -> int:
    """同花顺第三方源回补：覆盖目标日可映射指数的 OHLCV + 成交额。

    覆盖范围：深市 399 段（代码直接映射）+ 已验证的 5 个沪市核心指数。
    沪市其余 000xxx 指数无可靠映射，跳过。请求按 sleep/pause 限速。
    """
    from app.services import index_market_sync as ims

    tgt_p = data_dir / "kline_index_daily" / f"date={target_date}" / "part.parquet"
    if not tgt_p.exists():
        print(f"目标分区不存在: {tgt_p}")
        return 1
    tgt = pl.read_parquet(tgt_p)
    candidates = [s for s in tgt["symbol"].to_list() if _ths_symbol(s)]
    need = sorted(set(candidates))
    print(f"目标日 {len(tgt)} 行，可映射 {len(need)} 只（399 段 + 5 核心）")
    if dry_run:
        print("dry-run 未写盘")
        return 0

    target = date.fromisoformat(target_date)
    import time

    frames: list[pl.DataFrame] = []
    failed: list[str] = []
    offset = 0
    while offset < len(need):
        chunk = need[offset: offset + batch]
        for j, sym in enumerate(chunk, 1):
            row = _fetch_ths(_ths_symbol(sym), target)
            if row:
                frames.append(pl.DataFrame([{"symbol": sym, "date": target, **row}]))
            else:
                failed.append(sym)
            time.sleep(sleep_s)
            if (offset + j) % 25 == 0:
                print(f"  进度 {offset + j}/{len(need)} 成功 {len(frames)} 失败 {len(failed)}")
        if frames:
            raw = pl.concat(frames)
            ims._upsert(data_dir, "kline_index_daily", ims.DAILY_COLS, raw)
            enriched = raw.with_columns(
                pl.col("close").alias("raw_close"),
                pl.col("high").alias("raw_high"),
                pl.col("low").alias("raw_low"),
            )
            ims._upsert(data_dir, "kline_index_enriched", ims.ENRICHED_COLS, enriched)
            print(f"  批 {offset // batch + 1} 落盘，累计 {raw.height} 行")
        offset += batch
        if offset < len(need):
            time.sleep(pause)
    print(f"同花顺回补: 写入 {len(frames)} 行")
    print(f"失败 {len(failed)} 只: {failed[:10]}")
    return 0


def _fetch_qt(symbols: list[str], timeout: int = 12) -> pl.DataFrame:
    """腾讯实时快照（收盘后即收盘值）: OHLCV + amount。

    字段位置易错，解析后做自检（high ≥ max(open,close)、low ≤ min(open,close)），
    不通过则跳过该标的并打印，避免把错字段写成日K。
    """
    import requests

    qs = ",".join(_tencent_symbol(s) for s in symbols)
    r = requests.get(f"https://qt.gtimg.cn/q={qs}", timeout=timeout)
    text = r.content.decode("gbk", errors="ignore")
    rows = []
    for line in text.split(";"):
        line = line.strip()
        if not line or "=" not in line:
            continue
        _, val = line.split("=", 1)
        f = val.strip().strip('"').split("~")
        if len(f) < 38:
            continue
        code = f[2]
        sym = next((s for s in symbols if s.split(".")[0] == code), None)
        if not sym:
            continue
        try:
            close, openp, vol = float(f[3]), float(f[5]), float(f[6])
            high, low = float(f[33]), float(f[34])
            amount = float(f[37]) * 1e4 if f[37] not in ("", "0", "0.00") else None
        except ValueError:
            continue
        if not (high >= max(openp, close) and low <= min(openp, close) and vol > 0):
            print(f"  {sym} 字段自检失败 high={high} low={low} open={openp} close={close}")
            continue
        rows.append(
            {
                "symbol": sym,
                "date": date.fromisoformat(f[30][:10]) if len(f) > 30 and f[30][:4].isdigit() else None,
                "open": openp,
                "high": high,
                "low": low,
                "close": close,
                "volume": vol,
                "amount": amount,
            }
        )
    return pl.DataFrame(rows) if rows else pl.DataFrame()


def refresh_from_qt(data_dir: Path, target_date: str, symbols: list[str], dry_run: bool) -> int:
    """用腾讯收盘快照覆盖指定日期核心指数的 OHLCV+成交额（修正非收盘时点写入）。"""
    from app.services import index_market_sync as ims

    df = _fetch_qt(symbols)
    if df.is_empty():
        print("腾讯快照为空，跳过")
        return 1
    df = df.drop("date").with_columns(pl.lit(date.fromisoformat(target_date)).alias("date"))
    print(df.select("symbol", "close", "volume", "amount").to_pandas().to_string())
    if dry_run:
        print("dry-run 未写盘")
        return 0
    ims._upsert(data_dir, "kline_index_daily", ims.DAILY_COLS, df)
    enriched = df.with_columns(
        pl.col("close").alias("raw_close"),
        pl.col("high").alias("raw_high"),
        pl.col("low").alias("raw_low"),
    )
    ims._upsert(data_dir, "kline_index_enriched", ims.ENRICHED_COLS, enriched)
    print(f"已覆盖 {df.height} 个核心指数 {target_date} 行")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="指数日K成交量单位修复与缺失回补")
    ap.add_argument("--data-dir", default="/app/data")
    ap.add_argument("--fix-units", help="逗号分隔日期, 如 2026-11-25,2026-11-26")
    ap.add_argument("--fill-missing", nargs=2, metavar=("REF_DATE", "TARGET_DATE"))
    ap.add_argument("--fill-tencent", nargs=2, metavar=("REF_DATE", "TARGET_DATE"),
                    help="东财限流时的备用回补(腾讯, amount 为空)")
    ap.add_argument("--refresh-core", metavar="DATE",
                    help="用腾讯收盘快照覆盖该日核心指数 OHLCV+额(修正非收盘时点写入)")
    ap.add_argument("--symbols", default="000001.SH,000002.SH,000680.SH,000688.SH,"
                                        "399001.SZ,399006.SZ,399102.SZ,399107.SZ")
    ap.add_argument("--fill-ths", metavar="DATE",
                    help="用同花顺日K覆盖该日可映射指数(399段+5核心)的 OHLCV+额")
    ap.add_argument("--ths-sleep", type=float, default=1.0, help="同花顺单只请求间隔秒")
    ap.add_argument("--ths-batch", type=int, default=60, help="同花顺每批落盘标的数")
    ap.add_argument("--ths-pause", type=int, default=8, help="同花顺批间暂停秒")
    ap.add_argument("--sleep", type=float, default=0.35, help="单只请求间隔秒(防东财限流)")
    ap.add_argument("--batch", type=int, default=100, help="每批标的数")
    ap.add_argument("--pause", type=int, default=20, help="批间暂停秒")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    data_dir = Path(args.data_dir)
    if not data_dir.exists():
        print(f"数据目录不存在: {data_dir}")
        return 1
    rc = 0
    if args.fix_units:
        dates = [d.strip() for d in args.fix_units.split(",") if d.strip()]
        for d in dates:
            date.fromisoformat(d)
        fix_units(data_dir, dates, args.dry_run)
    if args.fill_missing:
        rc = fill_missing(
            data_dir, args.fill_missing[0], args.fill_missing[1], args.dry_run,
            sleep_s=args.sleep, batch=args.batch, pause=args.pause,
        )
    if args.fill_tencent:
        fill_from_tencent(
            data_dir, args.fill_tencent[0], args.fill_tencent[1], args.sleep, args.dry_run
        )
    if args.refresh_core:
        syms = [s.strip() for s in args.symbols.split(",") if s.strip()]
        rc = refresh_from_qt(data_dir, args.refresh_core, syms, args.dry_run)
    if args.fill_ths:
        rc = fill_from_ths(
            data_dir, args.fill_ths, args.ths_sleep, args.ths_batch, args.ths_pause, args.dry_run
        )
    if not any([args.fix_units, args.fill_missing, args.fill_tencent, args.refresh_core, args.fill_ths]):
        print("请指定 --fix-units 或 --fill-missing")
        return 2
    return rc


if __name__ == "__main__":
    sys.exit(main())
