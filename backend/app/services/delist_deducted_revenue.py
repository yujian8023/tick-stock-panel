"""年报「营业收入扣除情况表」解析与回补。

财务类退市规则用的是扣除与主营业务无关、不具备商业实质收入后的营业收入。
本地利润表只有营业收入原值，东方财富主指标也没有扣除后营收，因此对财务
候选公司直接解析年报里的标准表格：

    营业收入金额                    144,499,960.99
    营业收入扣除项目合计金额         52,605,214.77

扣除后营收 = 营业收入金额 - 扣除项目合计金额。

只回补财务候选（亏损且营收接近红线）和退市样本，不逐份解析全市场 5,000+
份年报。产物：``data/delist/deducted_revenue.parquet`` 与同名 json。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import polars as pl
import requests

from app.services import delist_audit as da
from app.services import delist_backfill as bf
from app.services.fs_utils import atomic_write_parquet, atomic_write_text

logger = logging.getLogger(__name__)

DEDUCTED_VERSION = "v1"
DEDUCTED_FILE = "deducted_revenue.parquet"
DEDUCTED_META_FILE = "deducted_revenue.json"

_CNINFO_TOP_URL = "http://www.cninfo.com.cn/new/information/topSearch/query"
_CNINFO_QUERY_URL = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
_CNINFO_PDF_URL = "http://static.cninfo.com.cn/{path}"
_CNINFO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
    ),
    "Referer": "http://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice",
    "X-Requested-With": "XMLHttpRequest",
}
_CNINFO_MIN_INTERVAL = 0.4
_cninfo_lock = threading.Lock()
_cninfo_last = 0.0
_org_cache: dict[str, str] = {}

_NUM = r"([0-9][0-9,]*(?:\.[0-9]+)?)"
_UNIT = r"(?:（[^）]{1,6}）|\([^)]{1,6}\))?"
_REV_PATTERNS = (
    re.compile(r"营业收入金额" + _UNIT + r"\s+" + _NUM),
    re.compile(r"营业收入" + _UNIT + r"\s+" + _NUM),
)
_DED_PATTERNS = (
    re.compile(r"营业收入扣除项目合计金额" + _UNIT + r"\s+" + _NUM),
    re.compile(r"营业收入扣除金额合计" + _UNIT + r"\s+" + _NUM),
    re.compile(r"扣除项目合计金额" + _UNIT + r"\s+" + _NUM),
    re.compile(r"营业收入扣除金额" + _UNIT + r"\s+" + _NUM),
)
# 多数公司只披露三行简表：营业收入 / 营业收入扣除金额 / 营业收入扣除后金额。
# 无扣除项时「扣除金额」留空，只能靠「扣除后金额」直接取值。
_DEDUCTED_PATTERNS = (
    re.compile(r"营业收入扣除后金额" + _UNIT + r"\s+" + _NUM),
    re.compile(r"营业收入扣除后营业收入" + _UNIT + r"\s+" + _NUM),
    re.compile(r"扣除后营业收入" + _UNIT + r"\s+" + _NUM),
)
_ANCHOR = "营业收入扣除"


def _board_of(symbol: str) -> str:
    code = symbol.split(".")[0]
    if symbol.endswith(".BJ") or code.startswith(("43", "83", "87", "88", "92")):
        return "bj"
    if code.startswith(("300", "301", "302")):
        return "gem"
    if code.startswith(("688", "689")):
        return "star"
    return "main"


def _revenue_line(board: str) -> float | None:
    if board == "bj":
        return None
    return 1e8 if board in ("gem", "star") else 3e8


def _min_num(*vals: Any) -> float | None:
    xs = [x for x in (_to_float(v) for v in vals) if x is not None]
    return min(xs) if xs else None


def _to_float(text: str | None) -> float | None:
    if not text:
        return None
    try:
        return float(str(text).replace(",", ""))
    except ValueError:
        return None


def parse_deducted_revenue(
    text: str,
    *,
    reported_revenue: float | None = None,
) -> dict[str, Any]:
    """从年报正文提取扣除后营业收入。

    以「营业收入扣除情况表」为锚点，避免命中业绩预告、往年叙述里的
    “扣除后营业收入”。营收原值与利润表差异超过 2% 时判为解析失败。
    """
    if not text:
        return {"ok": False, "error": "empty_text"}
    anchors = [m.start() for m in re.finditer(_ANCHOR, text)]
    if not anchors:
        return {"ok": False, "error": "table_not_found"}
    rev = ded = deducted_direct = None
    unit_scale = 1.0
    used_anchor = -1
    for anchor in anchors[:12]:
        start = max(0, anchor - 2000)
        window = text[start : anchor + 12000]
        header = text[anchor : anchor + 800]
        m_unit = re.search(
            r"(?:金额)?单位[：:]\s*(?:人民币)?\s*(亿元|万元|元)", header
        )
        candidate_scale = {"亿元": 1e8, "万元": 1e4, "元": 1.0}.get(
            m_unit.group(1), 1.0
        ) if m_unit else 1.0
        r = None
        for pat in _REV_PATTERNS:
            m = pat.search(window)
            if m:
                r = _to_float(m.group(1))
                if r:
                    break
        if r is None:
            continue
        d = None
        for pat in _DED_PATTERNS:
            m = pat.search(window)
            if m:
                d = _to_float(m.group(1))
                if d is not None:
                    break
        dd = None
        for pat in _DEDUCTED_PATTERNS:
            m = pat.search(window)
            if m:
                dd = _to_float(m.group(1))
                if dd is not None:
                    break
        if d is None and dd is None:
            continue
        rev, ded, deducted_direct, unit_scale, used_anchor = (
            r,
            d,
            dd,
            candidate_scale,
            anchor,
        )
        break
    if used_anchor < 0:
        return {"ok": False, "error": "amount_not_found"}
    # 年报表格单位可能是元、万元或亿元；有利润表原值时用原值反推单位。
    scales = [1.0, 1e4, 1e8]
    if reported_revenue and reported_revenue > 0:
        matched = [
            s
            for s in scales
            if abs(rev * s - reported_revenue) / reported_revenue <= 0.02
        ]
        if matched:
            unit_scale = matched[0]
        else:
            return {
                "ok": False,
                "error": "revenue_mismatch",
                "reported_revenue": rev * unit_scale,
                "deduction_amount": (ded if ded is not None else 0.0) * unit_scale,
                "table_revenue": rev,
            }
    rev *= unit_scale
    if deducted_direct is not None:
        deducted = deducted_direct * unit_scale
        ded = rev - deducted
        method = "annual_report_deducted_amount"
    else:
        assert ded is not None
        ded *= unit_scale
        deducted = rev - ded
        method = "annual_report_table"
    if ded < 0 or ded > rev * 1.2:
        return {
            "ok": False,
            "error": "deduction_out_of_range",
            "table_revenue": rev,
            "deduction_amount": ded,
        }
    return {
        "ok": True,
        "reported_revenue": rev,
        "deduction_amount": ded,
        "deducted_revenue": deducted,
        "deduction_ratio": (ded / rev) if rev else None,
        "method": method,
        "unit_scale": unit_scale,
    }


def _annual_revenue_map(data_dir: Path, year: int) -> dict[str, float]:
    path = data_dir / "financials" / "income" / "part.parquet"
    if not path.exists():
        return {}
    df = pl.read_parquet(path).filter(pl.col("period_end") == f"{year:04d}-12-31")
    out: dict[str, float] = {}
    for r in df.select("symbol", "revenue").iter_rows(named=True):
        v = _to_float(r.get("revenue"))
        if v is not None:
            out[str(r["symbol"])] = v
    return out


def candidate_symbols(
    data_dir: Path | str,
    year: int,
    *,
    max_multiple: float = 2.0,
) -> list[str]:
    """亏损且营收低于红线 2 倍的 A 股，作为扣除后营收解析候选。"""
    path = Path(data_dir) / "financials" / "income" / "part.parquet"
    if not path.exists():
        return []
    df = pl.read_parquet(path).filter(pl.col("period_end") == f"{year:04d}-12-31")
    out: list[str] = []
    for r in df.iter_rows(named=True):
        sym = str(r.get("symbol") or "")
        if not da._is_a_share_code(sym):  # noqa: SLF001 - 同包内部复用
            continue
        line = _revenue_line(_board_of(sym))
        if line is None:
            continue
        rev = _to_float(r.get("revenue"))
        np = _min_num(
            r.get("total_profit"), r.get("net_income"), r.get("net_income_attributable")
        )
        if rev is None or np is None or np >= 0:
            continue
        if rev < max_multiple * line:
            out.append(sym)
    return sorted(set(out))


def _throttle() -> None:
    global _cninfo_last
    with _cninfo_lock:
        wait = _CNINFO_MIN_INTERVAL - (time.monotonic() - _cninfo_last)
        if wait > 0:
            time.sleep(wait)
        _cninfo_last = time.monotonic()


def _cninfo_post(url: str, data: dict[str, Any], *, attempts: int = 4) -> Any:
    last_exc: Exception | None = None
    for i in range(attempts):
        try:
            _throttle()
            r = requests.post(url, data=data, headers=_CNINFO_HEADERS, timeout=25)
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if i + 1 < attempts:
                time.sleep(1.2 * (2**i))
    raise RuntimeError(f"巨潮请求失败 {url}: {last_exc}")


def _cninfo_org(code: str) -> str:
    if code in _org_cache:
        return _org_cache[code]
    rows = _cninfo_post(_CNINFO_TOP_URL, {"keyWord": code, "maxNum": "10"}) or []
    for r in rows:
        if str(r.get("code")) == code and r.get("orgId"):
            _org_cache[code] = str(r["orgId"])
            return _org_cache[code]
    if rows and rows[0].get("orgId"):
        _org_cache[code] = str(rows[0]["orgId"])
        return _org_cache[code]
    raise RuntimeError(f"巨潮未找到 orgId: {code}")


def _cninfo_annual_report(code: str, year: int) -> dict[str, Any] | None:
    org = _cninfo_org(code)
    data = {
        "pageNum": 1,
        "pageSize": 30,
        "column": "sse",
        "tabName": "fulltext",
        "plate": "",
        "stock": f"{code},{org}",
        "searchkey": "",
        "secid": "",
        "category": "category_ndbg_szsh",
        "trade": "",
        "seDate": f"{year + 1}-01-01~{year + 2}-06-30",
        "sortName": "",
        "sortType": "",
        "isHLtitle": "true",
    }
    payload = _cninfo_post(_CNINFO_QUERY_URL, data) or {}
    rows = list(payload.get("announcements") or [])
    target = f"{year}年年度报告"
    picked: list[dict[str, Any]] = []
    for r in rows:
        title = str(r.get("announcementTitle") or "").replace("<em>", "").replace("</em>", "")
        if target not in title:
            continue
        if any(x in title for x in ("摘要", "英文", "已取消", "意见", "说明")):
            continue
        picked.append(r)
    if not picked:
        return None
    picked.sort(
        key=lambda r: (
            1 if ("修订" in str(r.get("announcementTitle")) or "更新后" in str(r.get("announcementTitle"))) else 0,
            int(r.get("announcementTime") or 0),
        ),
        reverse=True,
    )
    return picked[0]


def _cninfo_pdf_text(ann: dict[str, Any]) -> tuple[str, str]:
    path = str(ann.get("adjunctUrl") or "")
    if not path:
        return "", ""
    url = path if path.startswith("http") else _CNINFO_PDF_URL.format(path=path.lstrip("/"))
    last_exc: Exception | None = None
    for i in range(3):
        try:
            _throttle()
            r = requests.get(url, headers=_CNINFO_HEADERS, timeout=40)
            r.raise_for_status()
            return bf._pdf_to_text(r.content).strip(), "cninfo_annual_report_pdf"  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if i < 2:
                time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"巨潮年报 PDF 解析失败: {last_exc}")


def _date_from_ms(value: Any) -> str | None:
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return None
    if ms <= 0:
        return None
    tz = timezone(timedelta(hours=8))
    return datetime.fromtimestamp(ms / 1000, tz).date().isoformat()


def _build_one(symbol: str, year: int, reported_revenue: float | None) -> dict[str, Any]:
    code = symbol.split(".")[0]
    base: dict[str, Any] = {
        "symbol": symbol,
        "code": code,
        "fiscal_year": year,
        "period_end": f"{year:04d}-12-31",
        "announce_date": None,
        "reported_revenue": reported_revenue,
        "table_revenue": None,
        "deduction_amount": None,
        "deducted_revenue": None,
        "deduction_ratio": None,
        "art_code": None,
        "source": None,
        "method": None,
        "error": None,
    }
    try:
        text = ""
        source = ""
        # 巨潮公告列表比东方财富稳定，先走巨潮；失败再回退东财公告。
        try:
            c_ann = _cninfo_annual_report(code, year)
        except Exception as exc:  # noqa: BLE001
            logger.debug("巨潮年报列表失败 %s %s: %s", symbol, year, exc)
            c_ann = None
        if c_ann:
            base["announce_date"] = _date_from_ms(c_ann.get("announcementTime"))
            base["art_code"] = c_ann.get("announcementId")
            try:
                text, source = _cninfo_pdf_text(c_ann)
            except Exception as exc:  # noqa: BLE001
                logger.debug("巨潮年报 PDF 失败 %s %s: %s", symbol, year, exc)
        if not text:
            reports = da.list_annual_reports(code, [year])
            ann = reports.get(year)
            if not ann:
                base["error"] = "annual_report_not_found"
                return base
            base["announce_date"] = bf._iso_date(ann.get("notice_date"))  # noqa: SLF001
            base["art_code"] = ann.get("art_code")
            text, source = bf.fetch_announcement_text_with_source(str(ann.get("art_code")))
        base["source"] = source
        if not text:
            base["error"] = "empty_annual_report_text"
            return base
        parsed = parse_deducted_revenue(text, reported_revenue=reported_revenue)
        base.update(
            {
                "table_revenue": parsed.get("reported_revenue"),
                "deduction_amount": parsed.get("deduction_amount"),
                "deducted_revenue": parsed.get("deducted_revenue"),
                "deduction_ratio": parsed.get("deduction_ratio"),
                "method": parsed.get("method"),
                "error": parsed.get("error"),
            }
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("扣除营收解析失败 %s %s: %s", symbol, year, exc)
        base["error"] = str(exc)[:300]
    return base


def build_deducted_revenue(
    data_dir: Path | str,
    *,
    years: Iterable[int] = (2025,),
    symbols: Iterable[str] | None = None,
    max_multiple: float = 2.0,
    workers: int = 2,
    merge: bool = True,
    write: bool = True,
) -> dict[str, Any]:
    """解析财务候选公司年报的营业收入扣除情况表。

    默认与已有产物按 ``(symbol, period_end)`` 合并，重跑失败年份不会覆盖
    之前已成功的历史行。
    """
    data_dir = Path(data_dir)
    years = [int(y) for y in years]
    explicit = sorted({str(s) for s in symbols}) if symbols else None
    tasks: list[tuple[str, int, float | None]] = []
    for year in years:
        rev_map = _annual_revenue_map(data_dir, year)
        syms = explicit if explicit is not None else candidate_symbols(
            data_dir, year, max_multiple=max_multiple
        )
        for sym in syms:
            tasks.append((sym, year, rev_map.get(sym)))

    rows: list[dict[str, Any]] = []
    if tasks:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = {
                pool.submit(_build_one, sym, year, rev): (sym, year)
                for sym, year, rev in tasks
            }
            for i, fut in enumerate(as_completed(futures), 1):
                sym, year = futures[fut]
                try:
                    rows.append(fut.result())
                except Exception as exc:  # noqa: BLE001
                    rows.append(
                        {
                            "symbol": sym,
                            "code": sym.split(".")[0],
                            "fiscal_year": year,
                            "period_end": f"{year:04d}-12-31",
                            "error": str(exc)[:300],
                        }
                    )
                if i % 25 == 0:
                    logger.info("扣除营收解析进度 %s/%s", i, len(tasks))

    schema = {
        "symbol": pl.Utf8,
        "code": pl.Utf8,
        "fiscal_year": pl.Int64,
        "period_end": pl.Utf8,
        "announce_date": pl.Utf8,
        "reported_revenue": pl.Float64,
        "table_revenue": pl.Float64,
        "deduction_amount": pl.Float64,
        "deducted_revenue": pl.Float64,
        "deduction_ratio": pl.Float64,
        "art_code": pl.Utf8,
        "source": pl.Utf8,
        "method": pl.Utf8,
        "error": pl.Utf8,
    }
    df = pl.DataFrame(rows, schema=schema) if rows else pl.DataFrame(schema=schema)
    if not df.is_empty():
        df = df.unique(subset=["symbol", "period_end"], keep="last").sort(
            ["fiscal_year", "symbol"]
        )
    run_df = df
    run_ok = run_df.filter(pl.col("error").is_null()) if not run_df.is_empty() else run_df
    if merge and write:
        old_path = data_dir / "delist" / DEDUCTED_FILE
        if old_path.exists():
            old = pl.read_parquet(old_path)
            old = old.select([c for c in schema if c in old.columns])
            if not df.is_empty():
                old = old.join(
                    df.select("symbol", "period_end"),
                    on=["symbol", "period_end"],
                    how="anti",
                )
            df = pl.concat([old, df], how="diagonal_relaxed").select(
                [pl.col(c).cast(t) for c, t in schema.items()]
            )
            df = df.sort(["fiscal_year", "symbol"])
    ok_df = df.filter(pl.col("error").is_null()) if not df.is_empty() else df
    meta = {
        "version": DEDUCTED_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "years": years,
        "requested": len(tasks),
        "run_parsed": run_ok.height,
        "run_error_count": int(run_df.filter(pl.col("error").is_not_null()).height)
        if not run_df.is_empty()
        else 0,
        "rows": df.height,
        "parsed": ok_df.height,
        "symbols": ok_df["symbol"].n_unique() if not ok_df.is_empty() else 0,
        "methods": (
            ok_df.group_by("method").len().to_dicts() if not ok_df.is_empty() else []
        ),
        "error_count": int(df.filter(pl.col("error").is_not_null()).height)
        if not df.is_empty()
        else 0,
        "errors": (
            df.filter(pl.col("error").is_not_null())
            .select("symbol", "fiscal_year", "error")
            .head(50)
            .to_dicts()
            if not df.is_empty()
            else []
        ),
    }
    if write:
        out_dir = data_dir / "delist"
        out_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_parquet(df, out_dir / DEDUCTED_FILE)
        atomic_write_text(
            out_dir / DEDUCTED_META_FILE,
            json.dumps(meta, ensure_ascii=False, indent=2),
        )
        meta["path"] = str(out_dir / DEDUCTED_FILE)
    return {"ok": True, "data": df, "meta": meta}


def load_deducted_revenue(data_dir: Path | str) -> dict[str, Any]:
    path = Path(data_dir) / "delist" / DEDUCTED_FILE
    if not path.exists():
        return {"ok": False, "data": pl.DataFrame(), "meta": {}, "path": str(path)}
    df = pl.read_parquet(path)
    meta_path = path.with_name(DEDUCTED_META_FILE)
    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    return {"ok": True, "data": df, "meta": meta, "path": str(path)}
