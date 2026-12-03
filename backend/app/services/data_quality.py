"""数据质量台账 — 日级 / 数据集级 manifest。

设计目标（阶段 0）：
- 任何一天、任意核心数据集，都能回答“数据全不全、缺哪些、来源是谁、什么时候抓的、
  失败会不会重试”。
- 失败 / 空返回不覆盖已确认的 ok 数据；原始分区路径与 SHA-256 留痕。
- 缺口进入重试队列；下一次盘后管道会把最早的到期缺口并入拉取起点。
- manifest 只是“观测层”，不改动 kline_* 的 Parquet 表结构，避免全量重写。

落盘：
  data/quality/date=YYYY-MM-DD/manifest.json
读取：overview() 按最近交易日聚合，供管理员数据健康页使用。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from app.market_time import CN_TZ, cn_now, cn_today

logger = logging.getLogger(__name__)

# 数据集顺序 / 展示名 — 前端按此渲染列，避免前后端各维护一份 label。
DATASETS: tuple[tuple[str, str], ...] = (
    ("stock_daily", "股票日K"),
    ("stock_enriched", "股票指标"),
    ("index_daily", "指数日K"),
    ("index_enriched", "指数指标"),
    ("etf_daily", "ETF日K"),
    ("etf_enriched", "ETF指标"),
)
DATASET_KEYS = [key for key, _ in DATASETS]
DATASET_LABELS = dict(DATASETS)
DATASET_TABLES = {
    "stock_daily": "kline_daily",
    "stock_enriched": "kline_daily_enriched",
    "index_daily": "kline_index_daily",
    "index_enriched": "kline_index_enriched",
    "etf_daily": "kline_etf_daily",
    "etf_enriched": "kline_etf_enriched",
}

# 股票日K缺失率阈值：超过则 partial。正常停牌 / 退市会让每日有几十只缺口，
# 不能把“停牌”误判成数据故障；低于阈值时仍记录 missing 供人工核对。
STOCK_MISSING_RATIO_PARTIAL = 0.03

MAX_MISSING_SYMBOLS = 200
MAX_EXTRA_SYMBOLS = 50
RETRY_MAX_ATTEMPTS = 3
RETRY_DELAY_MINUTES = 15


def manifest_path(data_dir: Path | str, day: date | str) -> Path:
    ds = day.isoformat() if isinstance(day, date) else str(day)
    return Path(data_dir) / "quality" / f"date={ds}" / "manifest.json"


def _now_iso() -> str:
    return cn_now().isoformat(timespec="seconds")


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _part_files(data_dir: Path, table: str, day: str) -> list[Path]:
    return sorted((data_dir / table / f"date={day}").glob("*.parquet"))


def _read_symbols(data_dir: Path, table: str, day: str) -> set[str]:
    """返回分区内 symbol 集合；分区不存在 / 无文件 / 列缺失时为空。"""
    files = _part_files(data_dir, table, day)
    if not files:
        return set()
    try:
        frames = [pl.read_parquet(p, columns=["symbol"]) for p in files]
    except Exception as e:  # noqa: BLE001
        logger.debug("quality: read %s/%s symbols failed: %s", table, day, e)
        return set()
    if not frames:
        return set()
    df = pl.concat(frames, how="vertical_relaxed")
    return {str(s) for s in df["symbol"].drop_nulls().to_list()}


def _read_daily_expected(data_dir: Path, day: str) -> set[str]:
    """股票指标应有集合 = 当日日K中有效交易标的（open/high 为正）。"""
    files = _part_files(data_dir, "kline_daily", day)
    if not files:
        return set()
    try:
        frames = [pl.read_parquet(p, columns=["symbol", "open", "high"]) for p in files]
    except Exception:  # noqa: BLE001
        return _read_symbols(data_dir, "kline_daily", day)
    if not frames:
        return set()
    df = pl.concat(frames, how="vertical_relaxed")
    if "open" not in df.columns or "high" not in df.columns:
        return {str(s) for s in df["symbol"].drop_nulls().to_list()}
    valid = df.filter(
        pl.col("symbol").is_not_null()
        & pl.col("open").is_not_null()
        & pl.col("high").is_not_null()
        & (pl.col("open") > 0)
        & (pl.col("high") > 0)
    )
    return {str(s) for s in valid["symbol"].drop_nulls().to_list()}


def _active_stock_universe(data_dir: Path, day: str, cache: dict[str, set[str]] | None = None) -> set[str]:
    """当日“应交易”股票池 = 之前 20 个日K分区出现过的标的。

    不直接用 instruments 全量：instruments 含未上市 / 长期停牌 / 退市标的，
    会把正常无成交标的算成每日缺口。用最近 20 个交易日的实际出现集合，
    可以覆盖“昨日还在交易、今日停牌/失败”的缺口，同时过滤长期无数据标的。
    """
    if cache is not None and day in cache:
        return cache[day]
    root = data_dir / "kline_daily"
    parts = sorted(
        (p.name[5:] for p in root.glob("date=*") if p.is_dir() and p.name.startswith("date=")),
    )
    prior = [d for d in parts if d < day][-20:]
    if len(prior) < 5:
        prior = [d for d in parts if d <= day][-20:]
    symbols: set[str] = set()
    for d in prior:
        symbols.update(_read_symbols(data_dir, "kline_daily", d))
    if cache is not None:
        cache[day] = symbols
    return symbols


def _index_universe(data_dir: Path) -> set[str]:
    base = data_dir / "instruments_index"
    flat = base / "instruments_index.parquet"
    files = [flat] if flat.is_file() else sorted(base.glob("*.parquet"))
    if not files:
        return set()
    try:
        frames = [pl.read_parquet(p, columns=["symbol"]) for p in files]
        return {str(s) for s in pl.concat(frames, how="vertical_relaxed")["symbol"].drop_nulls().to_list()}
    except Exception:  # noqa: BLE001
        return set()


def _etf_core_universe(data_dir: Path) -> set[str]:
    """核心 ETF 清单（与盘后管道 Step 2.3 一致）；导入失败时退回最近 ETF 分区。"""
    try:
        from app.services.etf_flow import CORE_ETFS

        return {
            code + (".SH" if code.startswith(("51", "56", "58")) else ".SZ")
            for code, _ in CORE_ETFS
        }
    except Exception:  # noqa: BLE001
        root = data_dir / "kline_etf_daily"
        parts = sorted(p.name[5:] for p in root.glob("date=*") if p.is_dir())
        return _read_symbols(data_dir, "kline_etf_daily", parts[-1]) if parts else set()


def _mtime_iso(mtime: float) -> str:
    return datetime.fromtimestamp(mtime, tz=CN_TZ).isoformat(timespec="seconds")


def _raw_meta(data_dir: Path, table: str, day: str, old: dict[str, Any] | None) -> dict[str, Any]:
    """分区文件路径 / 大小 / SHA-256 / 实际落盘时间；文件未变时复用旧摘要。"""
    files = _part_files(data_dir, table, day)
    if not files:
        return {"raw_path": None, "raw_size": None, "raw_sha256": None, "updated_at": None}
    paths = [p.relative_to(data_dir).as_posix() for p in files]
    raw_path = paths[0] if len(paths) == 1 else (data_dir / table / f"date={day}").relative_to(data_dir).as_posix()
    size = sum(p.stat().st_size for p in files)
    mtime = max(p.stat().st_mtime for p in files)
    updated_at = _mtime_iso(mtime)
    if (
        old
        and old.get("raw_size") == size
        and old.get("_raw_mtime") == mtime
        and old.get("raw_sha256")
    ):
        return {
            "raw_path": raw_path,
            "raw_size": size,
            "raw_sha256": old["raw_sha256"],
            "_raw_mtime": mtime,
            "updated_at": updated_at,
        }
    digest = hashlib.sha256()
    for p in files:
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
    return {
        "raw_path": raw_path,
        "raw_size": size,
        "raw_sha256": digest.hexdigest(),
        "_raw_mtime": mtime,
        "updated_at": updated_at,
    }


def _missing_payload(expected: set[str], actual: set[str]) -> dict[str, Any]:
    missing = sorted(expected - actual)
    return {
        "missing_count": len(missing),
        "missing_symbols": missing[:MAX_MISSING_SYMBOLS],
        "missing_truncated": len(missing) > MAX_MISSING_SYMBOLS,
        "extra_count": len(actual - expected),
        "extra_symbols": sorted(actual - expected)[:MAX_EXTRA_SYMBOLS],
    }


def _stage_error(key: str, stage_errors: list[str] | None) -> str | None:
    """把管道阶段错误映射到数据集；只映射确定影响该数据的阶段。"""
    for err in stage_errors or []:
        low = str(err).lower()
        # 任务整体中止（异常/取消）影响所有启用数据集；有旧数据则 partial，无数据则 failed。
        if "pipeline abort" in low:
            return str(err)
        if key in ("stock_daily",) and ("sync_daily" in low or "日k" in low):
            return str(err)
        if key in ("stock_enriched",) and ("compute_enriched" in low or "enriched" in low):
            return str(err)
        if key in ("index_daily", "index_enriched") and (
            "index/etf sync" in low or "sync_index_market" in low
        ):
            return str(err)
        if key in ("etf_daily", "etf_enriched") and (
            "index/etf sync" in low or "etf adj_factor" in low
        ):
            return str(err)
    return None


def _dataset_status(
    key: str,
    *,
    expected: set[str],
    actual: set[str],
    stage_error: str | None,
    skipped: bool,
    strict: bool,
) -> str:
    if skipped:
        return "skipped"
    if not actual:
        # 当日应有数据却一条都没有：明确 failed，不写 empty。
        return "failed" if expected or stage_error else "empty"
    if stage_error:
        return "partial"
    if not expected:
        return "unknown"
    missing = len(expected - actual)
    if strict and missing:
        return "partial"
    if not strict and missing / max(1, len(expected)) > STOCK_MISSING_RATIO_PARTIAL:
        return "partial"
    return "ok"


def _note_for(key: str, status: str, expected: set[str], actual: set[str], stage_error: str | None) -> str:
    missing = len(expected - actual)
    if stage_error:
        return f"阶段失败：{stage_error}" + (f"；缺口 {missing} 只" if missing else "")
    if status == "failed":
        return "当日分区缺失或无有效记录"
    if status == "skipped":
        return "本次管道未启用该数据集"
    if status == "empty":
        return "当日无数据（非交易日或尚未采集）"
    if status == "unknown":
        return "缺少应覆盖标的清单，无法判断完整度"
    if key == "stock_daily":
        return f"{missing} 只标的当日无成交（停牌/退市/数据缺失，需人工核对）" if missing else ""
    if key == "stock_enriched":
        return f"{missing} 只标的指标未生成" if missing else ""
    if key in ("index_daily", "index_enriched"):
        return f"{missing} 只指数未覆盖" if missing else ""
    if key in ("etf_daily", "etf_enriched"):
        return f"{missing} 只核心 ETF 未覆盖" if missing else ""
    return ""


def _retry_payload(
    old: dict[str, Any] | None,
    *,
    status: str,
    note: str,
    now: datetime,
) -> dict[str, Any]:
    old_retry = (old or {}).get("retry") if isinstance((old or {}).get("retry"), dict) else {}
    previous_attempts = int(old_retry.get("attempts") or 0)
    previous_status = str(old_retry.get("status") or "not_needed")
    last_attempt = old_retry.get("last_attempt_at")

    if status in ("ok", "skipped", "empty"):
        return {
            "status": "not_needed",
            "attempts": 0,
            "next_retry_at": None,
            "last_attempt_at": last_attempt,
            "last_error": None,
        }

    # 同一轮管道可能成功路径 + API finally 各 capture 一次；5 分钟内不重复计次。
    duplicate = False
    if last_attempt:
        try:
            duplicate = (now - datetime.fromisoformat(last_attempt)).total_seconds() < 300
        except ValueError:
            duplicate = False
    attempts = previous_attempts if duplicate else previous_attempts + 1
    if attempts >= RETRY_MAX_ATTEMPTS:
        return {
            "status": "exhausted",
            "attempts": attempts,
            "next_retry_at": None,
            "last_attempt_at": now.isoformat(timespec="seconds"),
            "last_error": note or previous_status,
        }
    return {
        "status": "pending",
        "attempts": attempts,
        "next_retry_at": (now + timedelta(minutes=RETRY_DELAY_MINUTES)).isoformat(timespec="seconds"),
        "last_attempt_at": now.isoformat(timespec="seconds"),
        "last_error": note or f"status={status}",
    }


def _merge_entry(
    old_entry: dict[str, Any] | None,
    new_entry: dict[str, Any],
    *,
    now: datetime,
) -> dict[str, Any]:
    """失败/空返回不覆盖已确认的 ok；保留旧计数、旧 raw、旧来源。"""
    old_status = str((old_entry or {}).get("status") or "")
    new_status = str(new_entry["status"])
    if old_status == "ok" and new_status in ("failed", "empty"):
        preserved = dict(old_entry)
        preserved["stale"] = True
        preserved["last_attempt"] = {
            "status": new_status,
            "at": now.isoformat(timespec="seconds"),
            "note": new_entry.get("note") or "",
            "source": new_entry.get("source"),
        }
        preserved["retry"] = _retry_payload(
            old_entry, status=new_status, note=new_entry.get("note") or "", now=now,
        )
        preserved["note"] = "本次抓取失败，保留上次确认数据" + (
            f"；{new_entry.get('note')}" if new_entry.get("note") else ""
        )
        return preserved
    if old_status == "ok" and new_status == "skipped":
        preserved = dict(old_entry)
        preserved["last_attempt"] = {
            "status": "skipped",
            "at": now.isoformat(timespec="seconds"),
            "note": new_entry.get("note") or "",
            "source": new_entry.get("source"),
        }
        preserved["retry"] = _retry_payload(old_entry, status="ok", note="", now=now)
        return preserved

    merged = dict(new_entry)
    merged["stale"] = False
    if old_status == "ok" and new_status == "ok":
        merged["last_ok_at"] = old_entry.get("last_ok_at") or old_entry.get("fetched_at")
    elif new_status == "ok":
        merged["last_ok_at"] = new_entry.get("fetched_at")
    else:
        merged["last_ok_at"] = (old_entry or {}).get("last_ok_at")
    merged["retry"] = _retry_payload(
        old_entry, status=new_status, note=new_entry.get("note") or "", now=now,
    )
    return merged


def _build_entry(
    data_dir: Path,
    key: str,
    day: str,
    *,
    expected: set[str],
    actual: set[str],
    source: str,
    stage_error: str | None,
    skipped: bool,
    strict: bool,
    old: dict[str, Any] | None,
) -> dict[str, Any]:
    status = _dataset_status(
        key, expected=expected, actual=actual, stage_error=stage_error, skipped=skipped, strict=strict,
    )
    payload = _missing_payload(expected, actual)
    raw = _raw_meta(data_dir, DATASET_TABLES[key], day, old)
    return {
        "key": key,
        "label": DATASET_LABELS[key],
        "status": status,
        "expected_count": len(expected),
        "actual_count": len(actual),
        **payload,
        "source": source,
        "updated_at": raw["updated_at"],
        "fetched_at": _now_iso(),
        "raw_path": raw["raw_path"],
        "raw_size": raw["raw_size"],
        "raw_sha256": raw["raw_sha256"],
        "_raw_mtime": raw.get("_raw_mtime"),
        "note": _note_for(key, status, expected, actual, stage_error),
        "stage_error": stage_error,
    }


def capture_day(
    data_dir: Path | str,
    day: date | str,
    *,
    stage_errors: list[str] | None = None,
    skipped_stages: list[str] | None = None,
    enabled: dict[str, bool] | None = None,
    source_map: dict[str, str] | None = None,
    universe_cache: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """生成 / 合并某日 manifest；返回 manifest。任何单数据集异常都降级为 unknown。"""
    root = Path(data_dir)
    ds = day.isoformat() if isinstance(day, date) else str(day)
    now = cn_now()
    errors = list(stage_errors or [])
    skipped = set(skipped_stages or [])
    enabled = enabled or {k: True for k in DATASET_KEYS}
    sources = source_map or {}

    old_manifest = _read_json(manifest_path(root, ds)) or {"date": ds, "datasets": {}}
    old_entries: dict[str, Any] = old_manifest.get("datasets") or {}

    # 上游集合
    try:
        stock_universe = _active_stock_universe(root, ds, universe_cache)
    except Exception as e:  # noqa: BLE001
        logger.warning("quality: active stock universe failed %s: %s", ds, e)
        stock_universe = set()
    stock_actual = _read_symbols(root, "kline_daily", ds)
    # 首个交易日 / 历史分区的“前 20 日”为空时，退回当日实际集合，至少能判断空/失败。
    stock_expected = stock_universe or stock_actual
    enriched_expected = _read_daily_expected(root, ds)
    enriched_actual = _read_symbols(root, "kline_daily_enriched", ds)
    index_universe = _index_universe(root)
    index_actual = _read_symbols(root, "kline_index_daily", ds)
    index_enriched_actual = _read_symbols(root, "kline_index_enriched", ds)
    etf_universe = _etf_core_universe(root)
    etf_actual = _read_symbols(root, "kline_etf_daily", ds)
    etf_enriched_actual = _read_symbols(root, "kline_etf_enriched", ds)

    new_entries: dict[str, Any] = {}
    specs = {
        "stock_daily": {
            "expected": stock_expected, "actual": stock_actual,
            "source": sources.get("stock_daily", "pipeline"),
            "stage_error": _stage_error("stock_daily", errors),
            "skipped": bool(skipped & {"sync_daily"}) or not enabled.get("stock_daily", True),
            "strict": False,
        },
        "stock_enriched": {
            "expected": enriched_expected, "actual": enriched_actual,
            "source": sources.get("stock_enriched", "本地计算"),
            "stage_error": _stage_error("stock_enriched", errors),
            "skipped": bool(skipped & {"compute_enriched"}) or not enabled.get("stock_enriched", True),
            "strict": True,
        },
        "index_daily": {
            "expected": index_universe, "actual": index_actual,
            "source": sources.get("index_daily", "tickflow/eastmoney"),
            "stage_error": _stage_error("index_daily", errors),
            "skipped": bool(skipped & {"sync_index"}) or not enabled.get("index_daily", True),
            "strict": True,
        },
        "index_enriched": {
            "expected": index_actual, "actual": index_enriched_actual,
            "source": sources.get("index_enriched", "本地计算"),
            "stage_error": _stage_error("index_enriched", errors),
            "skipped": bool(skipped & {"sync_index"}) or not enabled.get("index_enriched", True),
            "strict": True,
        },
        "etf_daily": {
            "expected": etf_universe, "actual": etf_actual,
            "source": sources.get("etf_daily", "tickflow"),
            "stage_error": _stage_error("etf_daily", errors),
            "skipped": bool(skipped & {"sync_index"}) or not enabled.get("etf_daily", True),
            "strict": True,
        },
        "etf_enriched": {
            "expected": etf_actual, "actual": etf_enriched_actual,
            "source": sources.get("etf_enriched", "本地计算"),
            "stage_error": _stage_error("etf_enriched", errors),
            "skipped": bool(skipped & {"sync_index"}) or not enabled.get("etf_enriched", True),
            "strict": True,
        },
    }

    for key, spec in specs.items():
        try:
            entry = _build_entry(
                root, key, ds,
                expected=spec["expected"], actual=spec["actual"],
                source=spec["source"], stage_error=spec["stage_error"],
                skipped=spec["skipped"], strict=spec["strict"],
                old=old_entries.get(key),
            )
            new_entries[key] = _merge_entry(old_entries.get(key), entry, now=now)
        except Exception as e:  # noqa: BLE001
            logger.warning("quality: build %s/%s failed: %s", ds, key, e)
            old_entry = old_entries.get(key) or {}
            new_entries[key] = {
                **old_entry,
                "key": key,
                "label": DATASET_LABELS[key],
                "status": "unknown",
                "note": f"质量台账计算失败：{e}",
                "fetched_at": _now_iso(),
                "retry": _retry_payload(old_entry, status="unknown", note=str(e), now=now),
            }

    manifest = {
        "date": ds,
        "generated_at": _now_iso(),
        "datasets": new_entries,
    }
    _write_json_atomic(manifest_path(root, ds), manifest)
    return manifest


def capture_range(
    data_dir: Path | str,
    start: date | str,
    end: date | str | None = None,
    **kwargs,
) -> list[dict[str, Any]]:
    start_d = start if isinstance(start, date) else date.fromisoformat(str(start))
    end_d = end if isinstance(end, date) else date.fromisoformat(str(end)) if end else cn_today()
    cache: dict[str, set[str]] = {}
    results: list[dict[str, Any]] = []
    d = start_d
    while d <= end_d:
        if d.weekday() < 5:
            results.append(capture_day(data_dir, d, universe_cache=cache, **kwargs))
        d += timedelta(days=1)
    return results


def capture_recent(data_dir: Path | str, days: int = 10, **kwargs) -> list[dict[str, Any]]:
    """回填最近 N 个已有日K分区的 manifest（管理员“重新扫描”）。"""
    day_list = sorted(_available_days(data_dir, days))
    cache: dict[str, set[str]] = {}
    results: list[dict[str, Any]] = []
    for ds in day_list:
        try:
            d = date.fromisoformat(ds)
        except ValueError:
            continue
        if d.weekday() < 5:
            results.append(capture_day(data_dir, d, universe_cache=cache, **kwargs))
    return results


def _available_days(data_dir: Path, days: int) -> list[str]:
    root = Path(data_dir)
    kline_dates = {
        p.name[5:] for p in (root / "kline_daily").glob("date=*") if p.is_dir()
    }
    manifest_dates = {
        p.name[5:] for p in (root / "quality").glob("date=*") if p.is_dir()
    }
    return sorted(kline_dates | manifest_dates, reverse=True)[:max(1, days)]


def _strip_private(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in entry.items() if not k.startswith("_")}


def _partition_updated_at(root: Path, key: str, ds: str) -> str | None:
    """旧 manifest 没存 updated_at 时，按当前分区文件 mtime 回填给 API。"""
    table = DATASET_TABLES.get(key)
    if not table:
        return None
    files = _part_files(root, table, ds)
    if not files:
        return None
    return _mtime_iso(max(p.stat().st_mtime for p in files))


def overview(data_dir: Path | str, days: int = 10) -> dict[str, Any]:
    root = Path(data_dir)
    day_list = sorted(_available_days(root, days), reverse=True)
    rows: list[dict[str, Any]] = []
    summary = {k: 0 for k in ("ok", "partial", "failed", "empty", "unknown", "skipped")}
    pending: list[dict[str, Any]] = []

    for ds in day_list:
        manifest = _read_json(manifest_path(root, ds))
        if not manifest:
            rows.append({
                "date": ds,
                "manifest_exists": False,
                "datasets": {},
                "note": "尚未生成质量台账",
            })
            summary["unknown"] += len(DATASET_KEYS)
            continue
        datasets = {
            k: _strip_private(v)
            for k, v in (manifest.get("datasets") or {}).items()
            if isinstance(v, dict)
        }
        for key, entry in datasets.items():
            if not entry.get("updated_at"):
                entry["updated_at"] = _partition_updated_at(root, key, ds)
        row = {"date": ds, "manifest_exists": True, "datasets": datasets, "note": ""}
        rows.append(row)
        for key in DATASET_KEYS:
            entry = datasets.get(key)
            if not entry:
                summary["unknown"] += 1
                continue
            status = str(entry.get("status") or "unknown")
            if status not in summary:
                summary[status] = 0
            summary[status] += 1
            retry = entry.get("retry") or {}
            if retry.get("status") in ("pending", "exhausted"):
                pending.append({
                    "date": ds,
                    "dataset": key,
                    "label": DATASET_LABELS.get(key, key),
                    "status": status,
                    "attempts": retry.get("attempts", 0),
                    "next_retry_at": retry.get("next_retry_at"),
                    "last_error": retry.get("last_error"),
                    "missing_count": entry.get("missing_count", 0),
                })

    return {
        "window_days": days,
        "generated_at": _now_iso(),
        "dataset_order": [{"key": k, "label": v} for k, v in DATASETS],
        "summary": {**summary, "pending_retry": len(pending)},
        "days": rows,
        "pending_retries": pending,
    }


def consume_retry_days(
    data_dir: Path | str,
    today: date | None = None,
    *,
    max_age_days: int = 5,
) -> dict[str, date]:
    """返回各数据集最早到期的重试日（按数据集隔离，避免指数缺口拖累股票全量回补）。"""
    root = Path(data_dir)
    today = today or cn_today()
    cutoff = today - timedelta(days=max_age_days)
    now = cn_now()
    due: dict[str, date] = {}
    for ds in _available_days(root, max_age_days + 2):
        if ds < cutoff.isoformat():
            continue
        manifest = _read_json(manifest_path(root, ds))
        if not manifest:
            continue
        for key in DATASET_KEYS:
            entry = (manifest.get("datasets") or {}).get(key) or {}
            retry = entry.get("retry") or {}
            if retry.get("status") != "pending":
                continue
            next_at = retry.get("next_retry_at")
            if next_at:
                try:
                    if datetime.fromisoformat(next_at) > now:
                        continue
                except ValueError:
                    pass
            day = date.fromisoformat(ds)
            if key not in due or day < due[key]:
                due[key] = day
    return due


def consume_retry_start(
    data_dir: Path | str,
    today: date | None = None,
    *,
    max_age_days: int = 5,
) -> date | None:
    """兼容入口：所有数据集里最早到期的重试日。"""
    days = consume_retry_days(data_dir, today, max_age_days=max_age_days)
    return min(days.values()) if days else None


def day_public(data_dir: Path | str, day: date | str) -> dict[str, Any]:
    """公开日级覆盖摘要：只暴露状态/缺口数量/说明，不暴露标的清单与原始路径。"""
    ds = day.isoformat() if isinstance(day, date) else str(day)
    manifest = _read_json(manifest_path(data_dir, ds))
    if not manifest:
        return {
            "date": ds,
            "exists": False,
            "overall": "unknown",
            "stale": False,
            "datasets": [],
            "note": "尚未生成质量台账",
        }

    datasets: list[dict[str, Any]] = []
    statuses: list[str] = []
    stale = False
    for key in DATASET_KEYS:
        entry = (manifest.get("datasets") or {}).get(key) or {}
        status = str(entry.get("status") or "unknown")
        statuses.append(status)
        stale = stale or bool(entry.get("stale"))
        if status in ("failed", "partial", "empty", "unknown"):
            datasets.append({
                "key": key,
                "label": DATASET_LABELS.get(key, key),
                "status": status,
                "missing_count": entry.get("missing_count", 0),
                "note": entry.get("note") or "",
            })

    if "failed" in statuses:
        overall = "failed"
    elif stale or "partial" in statuses:
        overall = "partial"
    elif all(s in ("ok", "skipped") for s in statuses):
        overall = "ok"
    elif all(s == "empty" for s in statuses):
        overall = "empty"
    else:
        overall = "unknown"

    return {
        "date": ds,
        "exists": True,
        "overall": overall,
        "stale": stale,
        "datasets": datasets,
        "note": "覆盖不完整，空值/0 不代表真实无数据" if overall in ("partial", "failed") else "",
    }


def retry_queue(data_dir: Path | str) -> list[dict[str, Any]]:
    return overview(data_dir, days=10).get("pending_retries", [])


def mark_retry_result(data_dir: Path | str, day: date | str, dataset: str, *, note: str = "") -> None:
    """可选：外部重试明确失败时写入 note；状态由下一次 capture 自动收敛。"""
    manifest = _read_json(manifest_path(data_dir, day))
    if not manifest:
        return
    entry = (manifest.get("datasets") or {}).get(dataset)
    if not entry:
        return
    retry = entry.get("retry") or {}
    retry["last_error"] = note or retry.get("last_error")
    entry["retry"] = retry
    _write_json_atomic(manifest_path(data_dir, day), manifest)
