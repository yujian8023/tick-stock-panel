"""免费股本历史源：东方财富 F10 股本结构(按需补齐单只标的)。

背景: 生效源扶摇无股本接口, TickFlow 免费档无 FINANCIAL 权限 → `financials/shares` 长期为空。
本模块按 symbol 拉取「股本变动事件」序列, 映射为项目 shares 契约:
  symbol / period_end / announce_date / total_shares / float_shares / change_reason / source

策略(最小闭环, 见 docs/share-capital-source-probe.md §5):
  - 按需: 只有管理员显式触发才请求, 不打全市场;
  - 缓存: `financials/shares/_em_meta.json` 记录每只标的最近成功拉取时间, TTL 7 天;
  - 合并: 复用 financial_sync._merge_report_history / _write_table, 按 (symbol, period_end)
    合并写入, 不覆盖已有 TickFlow 存量;
  - 降级: 请求失败/字段缺失时保留旧数据, 只返回原因, 由调用方决定提示。
"""
from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import polars as pl

from app.services.financial_sync import _merge_report_history, _write_table

logger = logging.getLogger(__name__)

EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
}
# 股本变动是低频事件; 7 天内不重复拉取
_CACHE_TTL_SECONDS = 7 * 24 * 3600
_META_FILE = "_em_meta.json"


def _meta_path(data_dir: Path) -> Path:
    return data_dir / "financials" / "shares" / _META_FILE


def _load_meta(data_dir: Path) -> dict:
    path = _meta_path(data_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except Exception as e:  # 损坏不影响主流程
        logger.warning("读取股本缓存元数据失败: %s", e)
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


def _code_of(symbol: str) -> str:
    return symbol.split(".")[0]


def is_etf_symbol(symbol: str) -> bool:
    """ETF/LOF 无股本概念(份额另存 etf_share), 不进入 shares 表。"""
    code = _code_of(symbol)
    return code.startswith(("51", "56", "58", "159", "501", "502", "506"))


def _fetch_em_frame(symbol: str) -> pl.DataFrame:
    """拉取单只标的全部股本变动, 返回项目 shares 列。失败抛异常由上层兜底。"""
    params = {
        "reportName": "RPT_F10_EH_EQUITY",
        "columns": "ALL",
        "filter": f'(SECURITY_CODE="{_code_of(symbol)}")',
        "pageNumber": "1",
        "pageSize": "200",
        "sortColumns": "END_DATE",
        "sortTypes": "-1",
        "source": "HSF10",
        "client": "PC",
    }
    with httpx.Client(timeout=15.0, headers=EM_HEADERS, follow_redirects=True) as client:
        resp = client.get(EM_URL, params=params)
        resp.raise_for_status()
        payload = resp.json()

    result = payload.get("result")
    if not result or not result.get("data"):
        return pl.DataFrame()

    rows: list[dict] = []
    for r in result["data"]:
        end = (r.get("END_DATE") or "")[:10]
        total = r.get("TOTAL_SHARES")
        float_shares = r.get("UNLIMITED_SHARES")
        if not end or total in (None, 0):
            continue
        try:
            period_end = date.fromisoformat(end)
        except ValueError:
            continue
        notice = (r.get("NOTICE_DATE") or "")[:10]
        try:
            announce_date = date.fromisoformat(notice) if notice else None
        except ValueError:
            announce_date = None
        listing = (r.get("LISTING_DATE") or "")[:10]
        try:
            listing_date = date.fromisoformat(listing) if listing else None
        except ValueError:
            listing_date = None
        rows.append({
            "symbol": symbol,
            "period_end": period_end,
            "announce_date": announce_date,
            "listing_date": listing_date,
            "total_shares": float(total),
            "float_shares": float(float_shares) if float_shares is not None else None,
            "limited_shares": _opt_float(r.get("LIMITED_SHARES")),
            "total_shares_change": _opt_float(r.get("TOTAL_SHARES_CHANGE")),
            "float_shares_change": _opt_float(r.get("UNLIMITED_SHARES_CHANGE")),
            "change_reason": r.get("CHANGE_REASON"),
            "source": "eastmoney",
        })

    if not rows:
        return pl.DataFrame()

    return (
        pl.DataFrame(rows, schema={
            "symbol": pl.String,
            "period_end": pl.Date,
            "announce_date": pl.Date,
            "listing_date": pl.Date,
            "total_shares": pl.Float64,
            "float_shares": pl.Float64,
            "limited_shares": pl.Float64,
            "total_shares_change": pl.Float64,
            "float_shares_change": pl.Float64,
            "change_reason": pl.String,
            "source": pl.String,
        })
        .unique(subset=["symbol", "period_end"], keep="last")
        .sort("period_end")
    )


def ensure_symbol_shares(
    data_dir: Path,
    symbol: str,
    *,
    ttl_seconds: int = _CACHE_TTL_SECONDS,
    force: bool = False,
) -> dict:
    """按需补齐单只标的股本历史。

    返回 {ok, symbol, source, rows, total_rows, cached, reason?}
    - cached=True: 命中 TTL, 未发请求;
    - ok=False: 未写入, 旧数据保留 (reason 说明原因)。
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
            existing = _existing_rows(data_dir)
            return {
                "ok": True, "symbol": symbol, "source": "eastmoney",
                "cached": True, "rows": entry.get("rows", 0),
                "total_rows": existing,
            }

    if is_etf_symbol(symbol):
        return {
            "ok": False, "symbol": symbol, "cached": False,
            "reason": "ETF 无股本概念, 份额见 etf_share 数据集, 不写入股本表",
        }

    try:
        fetched = _fetch_em_frame(symbol)
    except Exception as e:
        logger.warning("股本补齐失败 %s: %s", symbol, e)
        return {"ok": False, "symbol": symbol, "cached": False,
                "reason": f"上游请求失败: {type(e).__name__}"}

    if fetched.is_empty():
        return {"ok": False, "symbol": symbol, "cached": False,
                "reason": "上游无该标的股本记录"}

    existing = _read_shares(data_dir)
    merged = _merge_report_history(existing, fetched) if not existing.is_empty() else fetched
    total = _write_table("shares", merged, data_dir)

    meta[symbol] = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "rows": fetched.height,
    }
    _save_meta(data_dir, meta)

    logger.info("股本补齐完成 %s: %d 条 (累计 %d 行)", symbol, fetched.height, total)
    return {
        "ok": True, "symbol": symbol, "source": "eastmoney",
        "cached": False, "rows": fetched.height, "total_rows": total,
    }


def _read_shares(data_dir: Path) -> pl.DataFrame:
    path = data_dir / "financials" / "shares" / "part.parquet"
    if not path.exists():
        return pl.DataFrame()
    try:
        return pl.read_parquet(path)
    except Exception as e:
        logger.warning("读取 shares 表失败: %s", e)
        return pl.DataFrame()


def _existing_rows(data_dir: Path) -> int:
    df = _read_shares(data_dir)
    return df.height if not df.is_empty() else 0
