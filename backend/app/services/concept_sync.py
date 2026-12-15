"""概念快照同步：东财数据中心全量「股票→概念板块」关系。

为什么单独成服务：
- 概念快照要按周自动刷新，不能只靠手工脚本；
- 刷新失败时必须保留上一份完整快照，不能把半份数据写成正式文件，
  也不能用一次失败尝试覆盖 `meta.json` 的完整性状态；
- 同步结果写 `sync_status.json`，供排障和后续数据健康检查读取。

输出目录 `data_dir/ext_data/ext_gn_em/`：
- `part.parquet`：完整快照，只有全部概念板块都有成员时才写；
- `part.partial.parquet`：不完整尝试，失败时写，不覆盖正式文件；
- `meta.json`：完整快照元数据，只有完整时才更新；
- `meta.partial.json`：失败尝试元数据；
- `sync_status.json`：最近一次自动同步的状态。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import polars as pl
import requests

logger = logging.getLogger(__name__)

REPORT_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORT_NAME = "RPT_F10_CORETHEME_BOARDTYPE"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_LOCK = threading.Lock()
_LAST = [0.0]
_RATE = 5.0


def _throttle() -> None:
    with _LOCK:
        interval = 1.0 / max(0.5, _RATE)
        wait = interval - (time.time() - _LAST[0])
        if wait > 0:
            time.sleep(wait)
        _LAST[0] = time.time()


def _fetch_page(page: int, page_size: int) -> dict[str, Any]:
    last: Exception | None = None
    for attempt in range(4):
        _throttle()
        try:
            resp = requests.get(
                REPORT_URL,
                params={
                    "reportName": REPORT_NAME,
                    "columns": "ALL",
                    "pageNumber": page,
                    "pageSize": page_size,
                    "sortColumns": "SECURITY_CODE",
                    "sortTypes": "1",
                },
                headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/"},
                timeout=30,
            )
            resp.raise_for_status()
            payload = resp.json()
            if not payload.get("success"):
                raise RuntimeError(f"report 返回失败: {payload.get('message')}")
            return payload["result"] or {}
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(min(20, 2 ** attempt))
    raise RuntimeError(f"page={page} 请求失败: {last}")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _atomic_write_parquet(path: Path, rows: list[dict[str, Any]]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    if rows:
        pl.DataFrame(rows).write_parquet(tmp)
    else:
        pl.DataFrame(schema={
            "股票代码": pl.Utf8,
            "股票简称": pl.Utf8,
            "所属概念": pl.Utf8,
            "symbol": pl.Utf8,
            "code": pl.Utf8,
        }).write_parquet(tmp)
    tmp.replace(path)


def _read_meta(data_dir: Path) -> dict[str, Any]:
    path = data_dir / "ext_data" / "ext_gn_em" / "meta.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def fetch_snapshot(
    data_dir: str | Path,
    *,
    page_size: int = 1000,
    workers: int = 4,
    rate: float = 5.0,
    max_pages: int = 0,
) -> dict[str, Any]:
    """抓取全量概念快照。完整才写正式文件，不完整只写 partial。"""
    global _RATE
    _RATE = max(0.5, float(rate))
    data_dir = Path(data_dir)
    out_dir = data_dir / "ext_data" / "ext_gn_em"
    boards_path = out_dir / "boards.parquet"
    if not boards_path.exists():
        raise FileNotFoundError(f"缺少概念板块清单 {boards_path}")

    boards = pl.read_parquet(boards_path, columns=["code", "name"]).to_dicts()
    board_names = {str(row["code"]): str(row["name"]) for row in boards}
    if not board_names:
        raise ValueError("概念板块清单为空")

    started = time.time()
    first = _fetch_page(1, page_size)
    total_pages = int(first.get("pages") or 1)
    pages = min(total_pages, max_pages) if max_pages else total_pages
    rows: list[dict[str, Any]] = list(first.get("data") or [])
    page_failures: list[int] = []
    if pages > 1:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            future_map = {pool.submit(_fetch_page, page, page_size): page for page in range(2, pages + 1)}
            done = 1
            for future in as_completed(future_map):
                page = future_map[future]
                done += 1
                try:
                    rows.extend((future.result() or {}).get("data") or [])
                except Exception as exc:  # noqa: BLE001
                    page_failures.append(page)
                    logger.warning("concept snapshot page %s failed: %s", page, exc)
                if done % 20 == 0 or done == pages:
                    logger.info("concept snapshot pages %s/%s rows=%s", done, pages, len(rows))

    by_code: dict[str, dict[str, Any]] = {}
    board_members: dict[str, int] = {}
    for row in rows:
        board_code = str(row.get("NEW_BOARD_CODE") or "").strip()
        if board_code not in board_names:
            continue
        symbol = str(row.get("SECUCODE") or "").strip().upper()
        code = str(row.get("SECURITY_CODE") or "").strip()
        if not symbol or not code:
            continue
        item = by_code.setdefault(symbol, {"code": code, "names": set(), "concepts": set()})
        item["names"].add(str(row.get("SECURITY_NAME_ABBR") or ""))
        item["concepts"].add(board_names[board_code])
        board_members[board_code] = board_members.get(board_code, 0) + 1

    inst_path = data_dir / "instruments" / "instruments.parquet"
    inst_names: dict[str, str] = {}
    if inst_path.exists():
        try:
            for row in pl.read_parquet(inst_path, columns=["symbol", "name"]).to_dicts():
                inst_names[str(row["symbol"])] = str(row["name"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("concept snapshot instruments read failed: %s", exc)

    out_rows: list[dict[str, Any]] = []
    concept_counts: dict[str, int] = {}
    for symbol, item in sorted(by_code.items()):
        concepts = sorted(item["concepts"])
        for concept in concepts:
            concept_counts[concept] = concept_counts.get(concept, 0) + 1
        out_rows.append({
            "股票代码": symbol,
            "股票简称": inst_names.get(symbol) or (sorted(item["names"])[0] if item["names"] else symbol),
            "所属概念": ";".join(concepts),
            "symbol": symbol,
            "code": item["code"],
        })

    missing_boards = [f"{code}:{name}" for code, name in board_names.items() if board_members.get(code, 0) <= 0]
    complete = not missing_boards and not page_failures and pages >= total_pages
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta = {
        "source": "eastmoney datacenter RPT_F10_CORETHEME_BOARDTYPE",
        "fetched_at": fetched_at,
        "elapsed_sec": round(time.time() - started, 1),
        "pages": pages,
        "total_pages": total_pages,
        "page_size": page_size,
        "rows": len(rows),
        "matched_rows": sum(len(item["concepts"]) for item in by_code.values()),
        "boards": len(board_names),
        "boards_with_members": len(board_names) - len(missing_boards),
        "stocks": len(out_rows),
        "concepts": len(concept_counts),
        "relations": sum(len(item["concepts"]) for item in by_code.values()),
        "complete": complete,
        "missing_boards": missing_boards,
        "failed_boards": missing_boards,
        "page_failures": page_failures,
        "rate_per_sec": _RATE,
        "written": complete,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    if complete:
        _atomic_write_parquet(out_dir / "part.parquet", out_rows)
        _atomic_write_json(out_dir / "meta.json", meta)
        partial = out_dir / "part.partial.parquet"
        if partial.exists():
            partial.unlink()
    else:
        _atomic_write_parquet(out_dir / "part.partial.parquet", out_rows)
        _atomic_write_json(out_dir / "meta.partial.json", meta)
    logger.info(
        "concept snapshot complete=%s boards=%s/%s stocks=%s elapsed=%.1fs",
        complete,
        meta["boards_with_members"],
        meta["boards"],
        meta["stocks"],
        meta["elapsed_sec"],
    )
    return meta


def _write_status(data_dir: Path, payload: dict[str, Any]) -> None:
    out_dir = data_dir / "ext_data" / "ext_gn_em"
    out_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(out_dir / "sync_status.json", payload)


def sync_if_stale(
    data_dir: str | Path,
    *,
    max_age_days: int = 7,
    force: bool = False,
    page_size: int = 1000,
    workers: int = 4,
    rate: float = 5.0,
) -> dict[str, Any]:
    """快照超过 max_age_days 才刷新；失败保留上一份完整快照。"""
    data_dir = Path(data_dir)
    now = datetime.now(timezone.utc)
    old_meta = _read_meta(data_dir)
    fetched_at = _parse_ts(old_meta.get("fetched_at"))
    age_days = (now - fetched_at).total_seconds() / 86400 if fetched_at else None
    if not force and age_days is not None and age_days < max_age_days:
        status = {
            "last_attempt_at": now.isoformat(timespec="seconds"),
            "status": "skipped",
            "message": f"快照 {age_days:.1f} 天，未超过 {max_age_days} 天",
            "snapshot_fetched_at": old_meta.get("fetched_at"),
            "snapshot_age_days": round(age_days, 2),
            "written": False,
        }
        _write_status(data_dir, status)
        logger.info("concept snapshot skipped: age=%.1fd", age_days)
        return status

    _write_status(data_dir, {
        "last_attempt_at": now.isoformat(timespec="seconds"),
        "status": "running",
        "message": "正在抓取概念快照",
        "snapshot_fetched_at": old_meta.get("fetched_at"),
        "written": False,
    })
    try:
        meta = fetch_snapshot(data_dir, page_size=page_size, workers=workers, rate=rate)
        status = "ok" if meta.get("complete") else "partial"
        result = {
            "last_attempt_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": status,
            "message": (
                f"完整快照已更新，{meta.get('boards_with_members')}/{meta.get('boards')} 个板块"
                if status == "ok"
                else f"抓取不完整，保留旧快照；缺失 {len(meta.get('missing_boards') or [])} 个板块"
            ),
            "snapshot_fetched_at": meta.get("fetched_at"),
            "snapshot_age_days": 0.0,
            "written": bool(meta.get("complete")),
            "missing_boards": meta.get("missing_boards") or [],
            "page_failures": meta.get("page_failures") or [],
            "elapsed_sec": meta.get("elapsed_sec"),
            "stocks": meta.get("stocks"),
            "concepts": meta.get("concepts"),
            "relations": meta.get("relations"),
        }
        _write_status(data_dir, result)
        return result
    except Exception as exc:  # noqa: BLE001
        result = {
            "last_attempt_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "error",
            "message": f"{type(exc).__name__}: {exc}"[:300],
            "snapshot_fetched_at": old_meta.get("fetched_at"),
            "snapshot_age_days": round(age_days, 2) if age_days is not None else None,
            "written": False,
        }
        _write_status(data_dir, result)
        logger.warning("concept snapshot sync failed (keeping old snapshot): %s", exc)
        return result
