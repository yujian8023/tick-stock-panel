"""P3-B 退市样本审计意见回补。

退市规则里的 F04（财务会计报告被出具保留意见、无法表示意见或否定意见）
需要按年报公告日做 point-in-time 回放。东方财富 F10 主指标接口不返回
审计意见，因此这里直接取「年度报告」公告 PDF，从「重要提示」里的
“XX 会计师事务所……出具了……的审计报告”句子提取意见类型。

只回补退市样本，不覆盖全市场财务表。产物：
``data/delist/audit_opinions.parquet`` 与 ``audit.json``。
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import polars as pl

from app.services import delist_backfill as bf
from app.services.fs_utils import atomic_write_parquet, atomic_write_text

logger = logging.getLogger(__name__)

AUDIT_VERSION = "v1"
AUDIT_FILE = "audit_opinions.parquet"
AUDIT_META_FILE = "audit.json"

MARKET_AUDIT_VERSION = "v1"
MARKET_AUDIT_FILE = "audit_market.parquet"
MARKET_AUDIT_META_FILE = "audit_market.json"
SECURITIES_DATACENTER_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"

_OPINION_CODE_BY_TEXT = {
    "标准无保留意见": "standard",
    "带强调事项段的无保留意见": "emphasis",
    "带强调事项段/持续经营重大不确定性段落的无保留意见": "emphasis",
    "带解释性说明的无保留意见": "emphasis",
    "保留意见": "qualified",
    "无法表示意见": "disclaimer",
    "否定意见": "adverse",
    "未经审计": "unaudited",
}

_OPINION_LABELS = {
    "standard": "标准无保留意见",
    "emphasis": "带强调事项段/持续经营重大不确定性段落的无保留意见",
    "qualified": "保留意见",
    "disclaimer": "无法表示意见",
    "adverse": "否定意见",
    "unaudited": "未经审计",
    "unknown": "未识别",
}
_BAD = {"qualified", "disclaimer", "adverse"}
_NONSTANDARD = _BAD | {"emphasis"}

_BAD_TITLE_WORDS = (
    "摘要",
    "英文",
    "更正",
    "问询",
    "专项说明",
    "审计报告",
    "内部控制",
    "监事会",
    "董事会",
    "预约",
    "披露时间",
    "提示性",
    "说明会",
    "工作函",
    "回复",
    "修订公告",
    "披露",
    "编制",
    "进展",
    "关于",
)


def _annual_report_year(title: str) -> int | None:
    """只接受“公司名:2023年年度报告(更新后)”这类正式年报标题。"""
    t = _compact(title)
    if any(w in t for w in _BAD_TITLE_WORDS):
        return None
    m = re.search(r"(20\d{2})年年度报告", t)
    if not m:
        return None
    prefix = t[: m.start()]
    if any(w in prefix for w in ("关于", "提示", "说明", "回复", "披露", "编制", "进展")):
        return None
    suffix = t[m.end() :]
    if suffix and not re.fullmatch(
        r"(?:全文)?(?:[（(](?:更新后|修订版|二次修订版|三次修订版)[）)])?(?:修订版)?",
        suffix,
    ):
        return None
    return int(m.group(1))


def _compact(text: str) -> str:
    return re.sub(r"[\s\u3000]+", "", text or "")


def _classify_phrase(phrase: str) -> str:
    if "否定意见" in phrase:
        return "adverse"
    if "无法表示意见" in phrase or "拒绝表示意见" in phrase:
        return "disclaimer"
    # “非标准无保留意见”是强调事项段/持续经营段的常用抬头，不是保留意见。
    if "非标准无保留" in phrase:
        return "emphasis"
    if "保留意见" in phrase and "无保留意见" not in phrase:
        return "qualified"
    if "强调事项" in phrase or "持续经营重大不确定性" in phrase:
        return "emphasis"
    if "标准无保留" in phrase or "无保留意见" in phrase:
        return "standard"
    if "我们认为" in phrase and ("公允反映" in phrase or "在所有重大方面" in phrase):
        return "standard"
    if "未经审计" in phrase:
        return "unaudited"
    return "unknown"


_AUDIT_TYPE_RE = re.compile(
    r"审计意见类型[：:]?"
    r"(标准无保留意见|带强调事项段的无保留意见|带持续经营重大不确定性段落的无保留意见"
    r"|非标准无保留意见|保留意见|无法表示意见|否定意见)"
)


def _audit_type_from_table(compact: str) -> tuple[str, str] | None:
    """从年报“第八节财务报告—审计报告”的审计意见类型表直接取类型。

    这比全文找“出具了……审计报告”可靠：董事会说明、内控审计、上一年度
    回顾都会重复出现意见字样，容易把“非标准无保留意见”误判成标准意见。
    """
    hits: list[tuple[str, str]] = []
    for m in _AUDIT_TYPE_RE.finditer(compact):
        context = compact[max(0, m.start() - 60) : m.start()].rsplit("。", 1)[-1]
        if "内部控制" in context or "内控" in context:
            continue
        hits.append((m.group(1), m.group(0)))
    if not hits:
        return None
    phrase = hits[-1][0]
    code = {
        "标准无保留意见": "standard",
        "带强调事项段的无保留意见": "emphasis",
        "带持续经营重大不确定性段落的无保留意见": "emphasis",
        "非标准无保留意见": "emphasis",
        "保留意见": "qualified",
        "无法表示意见": "disclaimer",
        "否定意见": "adverse",
    }[phrase]
    return code, phrase


def _audit_section(text: str) -> str:
    """从财报正文里定位“一、审计意见”段落。

    部分年报的“重要提示”只写“审计报告正文见后”，没有“出具了……”句；
    这时用最后一处“审计意见”小节，最后一处通常就是财务报表审计报告。
    """
    marks = list(re.finditer(r"(?:一|（一）|1[、．.])\s*审计意见", text))
    for m in reversed(marks):
        window = text[m.start() : m.start() + 3000]
        if "我们审计" in window or "财务报表" in window:
            return window
    for m in reversed(list(re.finditer("审计意见", text))):
        window = text[m.start() : m.start() + 2000]
        if "我们审计" in window:
            return window
    return ""


def classify_audit_opinion(text: str) -> dict[str, Any]:
    """从年报正文提取审计意见类型。

    优先匹配“出具了……的审计报告”；匹配不到时退回财报正文最后一处
    “审计意见”小节。分类只认财务报表审计意见，不把内部控制审计的
    “否定意见”误当成财报意见。
    """
    c = _compact(text)
    table = _audit_type_from_table(c)
    if table:
        code, phrase = table
        return {
            "opinion_type": code,
            "opinion_label": _OPINION_LABELS[code],
            "opinion_phrase": f"审计意见类型：{phrase}"[:200],
            "is_standard": code == "standard",
            "is_bad": code in _BAD,
            "is_nonstandard": code in _NONSTANDARD,
        }
    phrase = ""
    def _candidate(m: re.Match[str]) -> str | None:
        context = c[max(0, m.start() - 80) : m.start()].rsplit("。", 1)[-1]
        if "内部控制" in context or "内控" in context:
            return None
        return m.group(1).split("出具了")[-1].split("出具的")[-1].lstrip("《“")

    candidates = [
        p
        for m in re.finditer(r"出具(?:了|的)([^。]{0,120}?)(?:的)?[《“]?审计报告", c)
        if (p := _candidate(m))
    ]

    def _internal(p: str) -> bool:
        return ("内部控制" in p or "内控" in p) and "财务报告" not in p

    usable = [p for p in candidates if not _internal(p)]
    specific = [
        p
        for p in usable
        if any(
            k in p
            for k in (
                "否定意见",
                "无法表示意见",
                "拒绝表示意见",
                "保留意见",
                "无保留意见",
                "强调事项",
                "未经审计",
            )
        )
    ]
    if specific:
        phrase = specific[-1]
    elif usable:
        phrase = usable[0]
    section = _audit_section(c)
    code = _classify_phrase(phrase) if phrase else "unknown"
    if code == "unknown" and section:
        code = _classify_phrase(section[:2000])
        phrase = section[:2000]

    return {
        "opinion_type": code,
        "opinion_label": _OPINION_LABELS[code],
        "opinion_phrase": phrase[:200],
        "is_standard": code == "standard",
        "is_bad": code in _BAD,
        "is_nonstandard": code in _NONSTANDARD,
    }


def fetch_announcements_page(code: str, page_index: int) -> list[dict[str, Any]]:
    """带页码的公告列表；复用回补模块的请求与重试。"""
    d = bf._request_json(  # noqa: SLF001 - 同包内部复用
        bf.ANN_LIST_URL,
        {
            "sr": -1,
            "page_size": 100,
            "page_index": page_index,
            "ann_type": "A",
            "client_source": "web",
            "stock_list": code,
            "f_node": 0,
            "s_node": 0,
        },
    )
    return list(d.get("data", {}).get("list") or [])


def list_annual_reports(
    code: str,
    years: Iterable[int],
    *,
    pages: int = 6,
) -> dict[int, dict[str, Any]]:
    """按年份挑年度报告公告，优先修订版，其次最新公告日。"""
    wanted = {int(y) for y in years}
    best: dict[int, tuple[tuple[int, str], dict[str, Any]]] = {}
    for page in range(1, pages + 1):
        rows = fetch_announcements_page(code, page)
        if not rows:
            break
        for a in rows:
            title = _compact(a.get("title") or "")
            year = _annual_report_year(title)
            if year is None:
                continue
            if wanted and year not in wanted:
                continue
            notice = bf._iso_date(a.get("notice_date")) or ""  # noqa: SLF001
            score = (1 if ("修订" in title or "更新后" in title) else 0, notice)
            if year not in best or score > best[year][0]:
                best[year] = (score, a)
    return {y: v[1] for y, v in sorted(best.items())}


def build_audit_row(case: dict[str, Any], ann: dict[str, Any], year: int) -> dict[str, Any]:
    sym = str(case["symbol"])
    code = str(case.get("code") or sym.split(".")[0])
    art_code = str(ann.get("art_code") or "")
    row: dict[str, Any] = {
        "symbol": sym,
        "code": code,
        "name": case.get("name") or "",
        "fiscal_year": year,
        "period_end": f"{year:04d}-12-31",
        "announce_date": bf._iso_date(ann.get("notice_date")),  # noqa: SLF001
        "opinion_type": "unknown",
        "opinion_label": _OPINION_LABELS["unknown"],
        "opinion_phrase": "",
        "is_standard": False,
        "is_bad": False,
        "is_nonstandard": False,
        "art_code": art_code or None,
        "announcement_title": ann.get("title"),
        "announcement_url": (
            f"https://data.eastmoney.com/notices/detail/{code}/{art_code}.html"
            if art_code
            else None
        ),
        "source": "unavailable",
        "error": None,
    }
    try:
        text, source = bf.fetch_announcement_text_with_source(art_code)
        if not text:
            row["error"] = "empty_annual_report_text"
            return row
        info = classify_audit_opinion(text)
        row.update(info)
        row["source"] = source
        if info["opinion_type"] == "unknown":
            row["error"] = "opinion_not_matched"
    except Exception as exc:  # noqa: BLE001
        logger.warning("审计意见回补失败 %s %s: %s", sym, year, exc)
        row["error"] = str(exc)[:300]
    return row


def _financial_years(data_dir: Path) -> dict[str, list[tuple[int, str]]]:
    path = data_dir / "delist" / bf.FINANCIALS_FILE
    if not path.exists():
        return {}
    df = pl.read_parquet(path)
    if df.is_empty() or "symbol" not in df.columns:
        return {}
    out: dict[str, list[tuple[int, str]]] = {}
    for r in df.select("symbol", "fiscal_year", "announce_date").iter_rows(named=True):
        fy = r.get("fiscal_year")
        if fy is None:
            continue
        out.setdefault(str(r["symbol"]), []).append(
            (int(fy), str(r.get("announce_date") or "")[:10])
        )
    return {k: sorted(set(v)) for k, v in out.items()}


def build_audit_backfill(
    data_dir: Path | str,
    *,
    since_year: int = 2024,
    limit: int | None = None,
    sleep: float = 0.15,
    write: bool = True,
    years_back: int = 2,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    cases = bf.load_cases(data_dir, since_year)
    if limit:
        cases = cases[:limit]
    fy_map = _financial_years(data_dir)
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for i, case in enumerate(cases, 1):
        sym = str(case["symbol"])
        code = str(case.get("code") or sym.split(".")[0])
        delist = str(case.get("delist_date") or "")[:10]
        eligible = [
            y
            for y, ann in fy_map.get(sym, [])
            if ann and (not delist or ann <= delist)
        ]
        if eligible:
            years = sorted(set(eligible))[-max(1, years_back) :]
        else:
            y = int(delist[:4]) if delist else 2024
            years = list(range(y - years_back, y))
        reports = list_annual_reports(code, years)
        if not reports:
            errors.append({"symbol": sym, "error": "annual_report_list_empty"})
        for y in years:
            ann = reports.get(y)
            if not ann:
                errors.append({"symbol": sym, "year": y, "error": "annual_report_not_found"})
                continue
            rows.append(build_audit_row(case, ann, y))
            if sleep:
                time.sleep(sleep)
        if i % 10 == 0:
            logger.info("审计意见回补进度 %s/%s", i, len(cases))

    df = pl.DataFrame(rows) if rows else pl.DataFrame(
        schema={
            "symbol": pl.Utf8,
            "code": pl.Utf8,
            "name": pl.Utf8,
            "fiscal_year": pl.Int64,
            "period_end": pl.Utf8,
            "announce_date": pl.Utf8,
            "opinion_type": pl.Utf8,
            "opinion_label": pl.Utf8,
            "opinion_phrase": pl.Utf8,
            "is_standard": pl.Boolean,
            "is_bad": pl.Boolean,
            "is_nonstandard": pl.Boolean,
            "art_code": pl.Utf8,
            "announcement_title": pl.Utf8,
            "announcement_url": pl.Utf8,
            "source": pl.Utf8,
            "error": pl.Utf8,
        }
    )
    opinions = (
        df.group_by("opinion_type").len().sort("len", descending=True).to_dicts()
        if not df.is_empty()
        else []
    )
    meta = {
        "version": AUDIT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "since_year": since_year,
        "cases": len(cases),
        "rows": df.height,
        "symbols": df["symbol"].n_unique() if not df.is_empty() else 0,
        "fiscal_years": sorted(df["fiscal_year"].unique().to_list()) if not df.is_empty() else [],
        "opinion_counts": {str(x["opinion_type"]): int(x["len"]) for x in opinions},
        "bad_symbols": (
            sorted(df.filter(pl.col("is_bad"))["symbol"].unique().to_list())
            if not df.is_empty()
            else []
        ),
        "standard_symbols": (
            sorted(df.filter(pl.col("is_standard"))["symbol"].unique().to_list())
            if not df.is_empty()
            else []
        ),
        "error_count": len(errors),
        "errors": errors[:100],
    }
    if write:
        out_dir = data_dir / "delist"
        out_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_parquet(df, out_dir / AUDIT_FILE)
        atomic_write_text(
            out_dir / AUDIT_META_FILE,
            json.dumps(meta, ensure_ascii=False, indent=2),
        )
        meta["path"] = str(out_dir / AUDIT_FILE)
    return {"ok": True, "data": df, "meta": meta}


def load_audit_opinions(data_dir: Path | str) -> dict[str, Any]:
    path = Path(data_dir) / "delist" / AUDIT_FILE
    if not path.exists():
        return {
            "ok": False,
            "data": pl.DataFrame(),
            "meta": {},
            "path": str(path),
        }
    df = pl.read_parquet(path)
    meta_path = path.with_name(AUDIT_META_FILE)
    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    return {"ok": True, "data": df, "meta": meta, "path": str(path)}


# ---------------------------------------------------------------------------
# 全市场年报审计意见：东方财富 F10「原始财报」结构化接口
# ---------------------------------------------------------------------------

def normalize_market_opinion(text: str | None) -> str:
    """把 F10 的中文审核意见归一成与 PDF 回补一致的枚举。"""
    if not text:
        return "unknown"
    s = _compact(str(text))
    if s in _OPINION_CODE_BY_TEXT:
        return _OPINION_CODE_BY_TEXT[s]
    return _classify_phrase(s)


def fetch_market_audit_page(
    year: int,
    page: int,
    *,
    page_size: int = 500,
) -> dict[str, Any]:
    """取某一会计年度全市场年报的审计意见页。"""
    return bf._request_json(  # noqa: SLF001 - 同包内部复用
        SECURITIES_DATACENTER_URL,
        {
            "reportName": "RPT_PCF10_ORIG_REPORT",
            "columns": (
                "SECUCODE,SECURITY_CODE,YEAR,REPORT_TYPE,REPORT_DATE,"
                "PUBLISH_SITUATIONS,OPINION_TYPE"
            ),
            "filter": (
                f'(REPORT_TYPE="年报")(REPORT_DATE=\'{year}-12-31\')'
            ),
            "pageNumber": page,
            "pageSize": page_size,
            "sortColumns": "SECURITY_CODE",
            "sortTypes": 1,
        },
    )


def _is_a_share_code(secucode: str) -> bool:
    return bool(re.fullmatch(r"\d{6}\.(?:SH|SZ|BJ)", secucode or ""))


def build_market_audit(
    data_dir: Path | str,
    *,
    years: Iterable[int] = (2023, 2024, 2025),
    page_size: int = 500,
    write: bool = True,
) -> dict[str, Any]:
    """拉全市场年报审计意见。

    东方财富 F10「原始财报」接口一次返回 5,000+ 条年报的 ``OPINION_TYPE``，
    不需要逐份下载 PDF。这里按会计年度分页，只保留 A 股/北交所代码。
    """
    data_dir = Path(data_dir)
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for year in years:
        page = 1
        pages = 1
        while page <= pages:
            try:
                d = fetch_market_audit_page(year, page, page_size=page_size)
            except Exception as exc:  # noqa: BLE001
                logger.warning("全市场审计意见 %s 第 %s 页失败: %s", year, page, exc)
                errors.append({"year": year, "page": page, "error": str(exc)[:300]})
                break
            result = d.get("result") or {}
            pages = int(result.get("pages") or 0)
            for item in result.get("data") or []:
                secucode = str(item.get("SECUCODE") or "")
                if not _is_a_share_code(secucode):
                    continue
                code = str(item.get("SECURITY_CODE") or secucode.split(".")[0])
                opinion = normalize_market_opinion(item.get("OPINION_TYPE"))
                rows.append(
                    {
                        "symbol": secucode,
                        "code": code,
                        "fiscal_year": int(item.get("YEAR") or year),
                        "period_end": f"{year:04d}-12-31",
                        "announce_date": None,
                        "opinion_type": opinion,
                        "opinion_label": _OPINION_LABELS[opinion],
                        "is_standard": opinion == "standard",
                        "is_bad": opinion in _BAD,
                        "is_nonstandard": opinion in _NONSTANDARD,
                        "art_code": item.get("PUBLISH_SITUATIONS"),
                        "source": "eastmoney_rpt_pcf10_orig_report",
                        "error": None,
                    }
                )
            logger.info("全市场审计意见 %s 第 %s/%s 页", year, page, pages)
            page += 1

    schema = {
        "symbol": pl.Utf8,
        "code": pl.Utf8,
        "fiscal_year": pl.Int64,
        "period_end": pl.Utf8,
        "announce_date": pl.Utf8,
        "opinion_type": pl.Utf8,
        "opinion_label": pl.Utf8,
        "is_standard": pl.Boolean,
        "is_bad": pl.Boolean,
        "is_nonstandard": pl.Boolean,
        "art_code": pl.Utf8,
        "source": pl.Utf8,
        "error": pl.Utf8,
    }
    df = pl.DataFrame(rows, schema=schema) if rows else pl.DataFrame(schema=schema)
    df = df.unique(subset=["symbol", "period_end"], keep="last").sort(
        ["fiscal_year", "symbol"]
    )
    counts = (
        df.group_by("opinion_type").len().sort("len", descending=True).to_dicts()
        if not df.is_empty()
        else []
    )
    meta = {
        "version": MARKET_AUDIT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "years": sorted(df["fiscal_year"].unique().to_list()) if not df.is_empty() else [],
        "rows": df.height,
        "symbols": df["symbol"].n_unique() if not df.is_empty() else 0,
        "opinion_counts": {str(x["opinion_type"]): int(x["len"]) for x in counts},
        "bad_rows": int(df.filter(pl.col("is_bad")).height) if not df.is_empty() else 0,
        "bad_symbols": (
            sorted(df.filter(pl.col("is_bad"))["symbol"].unique().to_list())
            if not df.is_empty()
            else []
        ),
        "error_count": len(errors),
        "errors": errors[:50],
        "source": "eastmoney_rpt_pcf10_orig_report",
    }
    if write:
        out_dir = data_dir / "delist"
        out_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_parquet(df, out_dir / MARKET_AUDIT_FILE)
        atomic_write_text(
            out_dir / MARKET_AUDIT_META_FILE,
            json.dumps(meta, ensure_ascii=False, indent=2),
        )
        meta["path"] = str(out_dir / MARKET_AUDIT_FILE)
    return {"ok": True, "data": df, "meta": meta}


def load_market_audit(data_dir: Path | str) -> dict[str, Any]:
    path = Path(data_dir) / "delist" / MARKET_AUDIT_FILE
    if not path.exists():
        return {"ok": False, "data": pl.DataFrame(), "meta": {}, "path": str(path)}
    df = pl.read_parquet(path)
    meta_path = path.with_name(MARKET_AUDIT_META_FILE)
    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
    return {"ok": True, "data": df, "meta": meta, "path": str(path)}
