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
    if not data:
        return pl.DataFrame()

    rows: list[dict] = []
    for r in data:
        period_end = _opt_date(r.get("END_DATE"))
        name = (r.get("HOLDER_NAME") or "").strip()
        rank = r.get("HOLDER_RANK")
        if period_end is None or not name or not rank:
            continue
        ratio = r.get("HOLD_NUM_RATIO") if board == "total" else r.get("FREE_HOLDNUM_RATIO")
        holder_type = r.get("HOLDER_TYPE") or (
            "机构" if str(r.get("IS_HOLDORG") or "") == "1" else "个人"
        )
        rows.append({
            "symbol": symbol,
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
            "source": "eastmoney",
        })

    if not rows:
        return pl.DataFrame()

    return pl.DataFrame(rows, schema={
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
        "source": pl.String,
    }).sort(["period_end", "rank"], descending=[True, False])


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
