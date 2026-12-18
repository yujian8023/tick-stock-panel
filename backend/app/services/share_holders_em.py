"""免费十大股东源：东方财富 F10 十大股东 / 十大流通股东（按需补齐单只标的）。

背景: 现有财务源无股东结构数据。东财 F10 两个接口可直接取:
  - RPT_F10_EH_HOLDERS     十大股东（占总股本比例）
  - RPT_F10_EH_FREEHOLDERS 十大流通股东（占流通股本比例）

落库契约 `financials/holders`:
  symbol / board(total|float) / period_end / rank / holder_name / holder_type /
  shares / ratio / change_text / change_ratio / market_cap / notice_date / source

策略与股本一致:
  - 按需: 仅管理员显式触发, 不打全市场;
  - 缓存: `financials/holders/_em_meta.json`, TTL 7 天;
  - 写入: 同一 symbol 整体替换（两个 board 一次请求全量返回，无需逐列合并）;
  - 降级: 上游失败/无记录时保留旧数据, 返回 ok=false + reason。
"""
from __future__ import annotations

import json
import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import polars as pl

from app.services.financial_sync import _write_table
from app.services.share_capital_em import EM_HEADERS, EM_URL, is_etf_symbol

logger = logging.getLogger(__name__)

REPORTS = {
    "total": "RPT_F10_EH_HOLDERS",
    "float": "RPT_F10_EH_FREEHOLDERS",
}
BOARDS = ("total", "float")
_CACHE_TTL_SECONDS = 7 * 24 * 3600
_META_FILE = "_em_meta.json"
# 整表抓取：1000 行/页、3 并发；2026-09-30 一期约 57 页/board，两个 board 合计 24–38 秒
_BULK_PAGE_SIZE = 1000
_BULK_CONCURRENCY = 3
_BULK_MAX_PAGES = 400


def _meta_path(data_dir: Path) -> Path:
    return data_dir / "financials" / "holders" / _META_FILE


def _load_meta(data_dir: Path) -> dict:
    path = _meta_path(data_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except Exception as e:  # 损坏不影响主流程
        logger.warning("读取股东缓存元数据失败: %s", e)
        return {}


def _save_meta(data_dir: Path, meta: dict) -> None:
    path = _meta_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    tmp.replace(path)


def _opt_float(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _opt_date(value) -> date | None:
    text = (value or "")[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _fetch_board(symbol: str, board: str) -> pl.DataFrame:
    """拉取单只标的一个 board 的股东历史（pageSize=200 ≈ 20 期 × 10 名）。"""
    params = {
        "reportName": REPORTS[board],
        "columns": "ALL",
        "filter": f'(SECUCODE="{symbol}")',
        "pageNumber": "1",
        "pageSize": "200",
        "sortColumns": "END_DATE,HOLDER_RANK",
        "sortTypes": "-1,1",
        "source": "WEB",
        "client": "WEB",
    }
    with httpx.Client(timeout=15.0, headers=EM_HEADERS, follow_redirects=True) as client:
        resp = client.get(EM_URL, params=params)
        resp.raise_for_status()
        payload = resp.json()

    result = payload.get("result") or {}
    data = result.get("data") or []
    return _rows_from_records(data, board, symbol=symbol)


_HOLDER_SCHEMA: dict[str, pl.DataType] = {
    "symbol": pl.String,
    "board": pl.String,
    "period_end": pl.Date,
    "rank": pl.Int16,
    "holder_name": pl.String,
    "holder_type": pl.String,
    "shares": pl.Float64,
    "ratio": pl.Float64,
    "change_text": pl.String,
    "change_ratio": pl.Float64,
    "market_cap": pl.Float64,
    "notice_date": pl.Date,
    "holder_code": pl.String,
    "source": pl.String,
}


_QUARTER_ENDS = {(3, 31), (6, 30), (9, 30), (12, 31)}


def _is_quarter_end(d: date) -> bool:
    """十大股东报告期只认季末；东财个别记录 END_DATE 是「变动日」，口径不同不落库。"""
    return (d.month, d.day) in _QUARTER_ENDS


def _rows_from_records(
    data: list[dict],
    board: str,
    *,
    symbol: str | None = None,
) -> pl.DataFrame:
    """把东财原始记录映射为落库行；整表抓取时 symbol 取 SECUCODE。"""
    rows: list[dict] = []
    for r in data:
        period_end = _opt_date(r.get("END_DATE"))
        name = (r.get("HOLDER_NAME") or "").strip()
        rank = r.get("HOLDER_RANK")
        sym = symbol or (r.get("SECUCODE") or "").strip()
        if period_end is None or not name or not rank or not sym:
            continue
        if not _is_quarter_end(period_end):
            continue
        ratio = r.get("HOLD_NUM_RATIO") if board == "total" else r.get("FREE_HOLDNUM_RATIO")
        holder_type = r.get("HOLDER_TYPE") or (
            "机构" if str(r.get("IS_HOLDORG") or "") == "1" else "个人"
        )
        holder_code = r.get("HOLDER_CODE")
        rows.append({
            "symbol": sym,
            "board": board,
            "period_end": period_end,
            "rank": int(rank),
            "holder_name": name,
            "holder_type": holder_type,
            "shares": _opt_float(r.get("HOLD_NUM")),
            "ratio": _opt_float(ratio),
            "change_text": (r.get("HOLD_NUM_CHANGE") or None),
            "change_ratio": _opt_float(r.get("CHANGE_RATIO")),
            "market_cap": _opt_float(r.get("HOLDER_MARKET_CAP")),
            "notice_date": _opt_date(r.get("NOTICE_DATE")),
            "holder_code": str(holder_code) if holder_code else None,
            "source": "eastmoney",
        })

    if not rows:
        return pl.DataFrame()

    return pl.DataFrame(rows, schema=_HOLDER_SCHEMA).sort(
        ["period_end", "rank"], descending=[True, False]
    )


def _bulk_params(board: str, period_end: date, page: int, page_size: int) -> dict:
    # 两张报表的字段集不同(如 FREEHOLDERS 无 NOTICE_DATE)，整表抓取用 ALL，
    # 映射层对缺失字段一律取 None，避免因个别字段名不存在整期失败。
    return {
        "reportName": REPORTS[board],
        "columns": "ALL",
        "filter": f"(END_DATE='{period_end.isoformat()}')",
        "pageNumber": str(page),
        "pageSize": str(page_size),
        "sortColumns": "SECUCODE,HOLDER_RANK",
        "sortTypes": "1,1",
        "source": "WEB",
        "client": "WEB",
    }


def _fetch_bulk_page(
    client: httpx.Client,
    board: str,
    period_end: date,
    page_no: int,
    page_size: int,
    *,
    attempts: int = 6,
) -> dict:
    """抓一页；东财深层分页会返回 9701「服务器繁忙」，按指数退避重试。"""
    last_err = "unknown"
    for i in range(attempts):
        try:
            resp = client.get(
                EM_URL, params=_bulk_params(board, period_end, page_no, page_size)
            )
            resp.raise_for_status()
            body = resp.json()
            if body.get("success") and body.get("result") is not None:
                return body["result"]
            last_err = body.get("message") or f"code={body.get('code')}"
        except Exception as e:  # noqa: BLE001 - 瞬时网络错误同样退避重试
            last_err = f"{type(e).__name__}: {e}"
        time.sleep(min(1.0 * (2 ** i), 10.0) + random.uniform(0, 0.4))
    raise RuntimeError(f"{board} p{page_no} 重试 {attempts} 次仍失败: {last_err}")


def _bulk_fetch_board(
    client: httpx.Client,
    board: str,
    period_end: date,
    *,
    page_size: int = _BULK_PAGE_SIZE,
    max_pages: int = _BULK_MAX_PAGES,
) -> tuple[pl.DataFrame, dict]:
    """按报告期整表抓一个 board；返回 (df, 抓取统计)。"""
    result = _fetch_bulk_page(client, board, period_end, 1, page_size)
    pages = int(result.get("pages") or 0)
    count = int(result.get("count") or 0)
    frames = [_rows_from_records(result.get("data") or [], board)]

    if pages > max_pages:
        raise RuntimeError(f"{board} {period_end} 页数 {pages} 超过上限 {max_pages}")

    failed: list[tuple[int, str]] = []
    if pages > 1:
        page_nos = list(range(2, pages + 1))

        def _one(page_no: int) -> tuple[int, pl.DataFrame | None, str]:
            try:
                body = _fetch_bulk_page(client, board, period_end, page_no, page_size)
                return page_no, _rows_from_records(body.get("data") or [], board), ""
            except Exception as e:  # noqa: BLE001 - 汇总后统一报错
                return page_no, None, str(e)

        with ThreadPoolExecutor(max_workers=_BULK_CONCURRENCY) as pool:
            for page_no, frame, err in pool.map(_one, page_nos):
                if frame is None:
                    failed.append((page_no, err))
                elif not frame.is_empty():
                    frames.append(frame)

    # 并发下仍失败的页串行再补一轮(降速)，仍有缺口就整体报错，避免写出半张表
    if failed:
        still: list[tuple[int, str]] = []
        for page_no, _err in failed:
            try:
                body = _fetch_bulk_page(client, board, period_end, page_no, page_size)
                frame = _rows_from_records(body.get("data") or [], board)
                if frame.is_empty():
                    still.append((page_no, "空页"))
                else:
                    frames.append(frame)
            except Exception as e:  # noqa: BLE001
                still.append((page_no, str(e)))
            time.sleep(0.4)
        if still:
            raise RuntimeError(
                f"{board} {period_end} 仍有 {len(still)} 页失败: "
                f"{[p for p, _ in still][:5]} / {still[0][1]}"
            )

    non_empty = [f for f in frames if not f.is_empty()]
    df = pl.concat(non_empty, how="diagonal_relaxed") if non_empty else pl.DataFrame()
    # 不做 (symbol, rank) 去重: 同一标的第 10 名常有多人并列持股，
    # 按 rank 去重会丢掉真实股东。上游 count 与落库行数一致才是完整性判据。
    if not df.is_empty() and df.height != count:
        logger.warning(
            "%s %s 行数不一致: 落库 %d / 上游 count %d", board, period_end, df.height, count
        )
    return df, {"board": board, "pages": pages, "count": count, "rows": df.height}


def sync_period(
    data_dir: Path,
    period_end: date,
    *,
    boards: tuple[str, ...] = BOARDS,
) -> dict:
    """按报告期整表补齐全市场十大股东 / 十大流通股东。

    与单只补齐的区别：一次抓一个报告期（约 114 页 × 500），替换该期全部行，
    不会一只一只发请求。整期成功才写盘；任一步失败保留旧数据并返回 ok=False。
    """
    started = datetime.now(UTC)
    stats: list[dict] = []
    frames: list[pl.DataFrame] = []
    try:
        with httpx.Client(
            timeout=40.0,
            headers=EM_HEADERS,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=_BULK_CONCURRENCY + 2),
        ) as client:
            for board in boards:
                df, stat = _bulk_fetch_board(client, board, period_end)
                stats.append(stat)
                if not df.is_empty():
                    frames.append(df)
    except Exception as e:  # noqa: BLE001
        logger.warning("股东整期同步失败 %s: %s", period_end, e)
        return {
            "ok": False,
            "period_end": period_end.isoformat(),
            "reason": f"{type(e).__name__}: {e}",
            "boards": stats,
        }

    if not frames:
        return {
            "ok": False,
            "period_end": period_end.isoformat(),
            "reason": "上游无该报告期数据",
            "boards": stats,
        }

    incoming = pl.concat(frames, how="diagonal_relaxed")
    existing = _read_holders(data_dir)
    if not existing.is_empty() and "period_end" in existing.columns:
        existing = existing.filter(pl.col("period_end") != period_end)
    merged = (
        pl.concat([existing, incoming], how="diagonal_relaxed")
        if not existing.is_empty()
        else incoming
    )
    merged = merged.sort(
        ["symbol", "board", "period_end", "rank"], descending=[False, False, True, False]
    )
    total = _write_table("holders", merged, data_dir)

    meta = _load_meta(data_dir)
    bulk = meta.get("_bulk") if isinstance(meta.get("_bulk"), dict) else {}
    for stat in stats:
        bulk[f"{period_end.isoformat()}:{stat['board']}"] = {
            "fetched_at": datetime.now(UTC).isoformat(),
            "rows": stat["rows"],
            "pages": stat["pages"],
        }
    meta["_bulk"] = bulk
    _save_meta(data_dir, meta)

    elapsed = (datetime.now(UTC) - started).total_seconds()
    logger.info(
        "股东整期同步完成 %s: %d 行 / %d 只 / %.1fs (累计 %d 行)",
        period_end,
        incoming.height,
        incoming.select(pl.col("symbol").n_unique()).item(),
        elapsed,
        total,
    )
    return {
        "ok": True,
        "period_end": period_end.isoformat(),
        "rows": incoming.height,
        "symbols": incoming.select(pl.col("symbol").n_unique()).item(),
        "boards": stats,
        "total_rows": total,
        "elapsed_seconds": round(elapsed, 1),
        "source": "eastmoney",
    }


def ensure_symbol_holders(
    data_dir: Path,
    symbol: str,
    *,
    ttl_seconds: int = _CACHE_TTL_SECONDS,
    force: bool = False,
) -> dict:
    """按需补齐单只标的十大股东 + 十大流通股东。

    返回 {ok, symbol, source, rows, periods, total_rows, cached, reason?}
    """
    meta = _load_meta(data_dir)
    entry = meta.get(symbol) or {}
    last = entry.get("fetched_at")
    if not force and last:
        try:
            age = (datetime.now(UTC) - datetime.fromisoformat(last)).total_seconds()
        except ValueError:
            age = ttl_seconds + 1
        if age < ttl_seconds:
            return {
                "ok": True, "symbol": symbol, "source": "eastmoney",
                "cached": True, "rows": entry.get("rows", 0),
                "periods": entry.get("periods", 0),
                "total_rows": _existing_rows(data_dir),
            }

    if is_etf_symbol(symbol):
        return {
            "ok": False, "symbol": symbol, "cached": False,
            "reason": "ETF 无股东结构, 不写入股东表",
        }

    try:
        frames = [_fetch_board(symbol, board) for board in BOARDS]
    except Exception as e:
        logger.warning("股东补齐失败 %s: %s", symbol, e)
        return {"ok": False, "symbol": symbol, "cached": False,
                "reason": f"上游请求失败: {type(e).__name__}"}

    fetched = [f for f in frames if not f.is_empty()]
    if not fetched:
        return {"ok": False, "symbol": symbol, "cached": False,
                "reason": "上游无该标的股东记录（北交所/ETF 可能不覆盖）"}

    incoming = pl.concat(fetched, how="diagonal_relaxed")
    existing = _read_holders(data_dir)
    if not existing.is_empty() and "symbol" in existing.columns:
        existing = existing.filter(pl.col("symbol") != symbol)
    merged = pl.concat([existing, incoming], how="diagonal_relaxed") if not existing.is_empty() else incoming
    merged = merged.sort(["symbol", "board", "period_end", "rank"], descending=[False, False, True, False])
    total = _write_table("holders", merged, data_dir)

    periods = incoming.select(pl.col("period_end").unique()).height
    meta[symbol] = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "rows": incoming.height,
        "periods": periods,
    }
    _save_meta(data_dir, meta)

    logger.info("股东补齐完成 %s: %d 条 / %d 期 (累计 %d 行)", symbol, incoming.height, periods, total)
    return {
        "ok": True, "symbol": symbol, "source": "eastmoney",
        "cached": False, "rows": incoming.height, "periods": periods,
        "total_rows": total,
    }


def _read_holders(data_dir: Path) -> pl.DataFrame:
    path = data_dir / "financials" / "holders" / "part.parquet"
    if not path.exists():
        return pl.DataFrame()
    try:
        return pl.read_parquet(path)
    except Exception as e:
        logger.warning("读取 holders 表失败: %s", e)
        return pl.DataFrame()


def _existing_rows(data_dir: Path) -> int:
    df = _read_holders(data_dir)
    return df.height if not df.is_empty() else 0
