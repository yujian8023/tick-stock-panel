"""P3-1B 退市样本数据回补。

目标是把 ``universe_delisted.parquet`` 里 2024 年以来 A 股退市样本补齐三块
point-in-time 数据，供 ``delist_backtest`` 回放 F01/F03/T02：

1. 退市原因：从东方财富公告正文的《终止上市暨摘牌公告》/交易所终止上市公告
   归类，保留原文、公告日和 art_code，避免只落一个不可追溯的标签。
2. 历史年报：东方财富数据中心利润表/资产负债表，按 ``NOTICE_DATE`` 作为
   announce_date，回测时只能使用锚点之前已经公告的报告。
3. 历史总股本：东方财富 F10 股本变动表，按 ``END_DATE`` 生效，回测时取
   锚点之前最近一条记录还原总市值。

数据落在 ``data/delist/`` 下，不覆盖 ``financials/*`` 现有全市场表：
退市样本是补丁数据，混进主表会被下一次全市场同步覆盖，也会让主表口径
（当前挂牌标的）失真。

用法见 ``scripts/delist_backfill.py``。
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import polars as pl
import requests

from app.services.delist_monitor import is_a_share
from app.services.fs_utils import atomic_write_parquet, atomic_write_text

logger = logging.getLogger(__name__)

BACKFILL_VERSION = "v1"
REASONS_FILE = "reasons.parquet"
FINANCIALS_FILE = "financials_annual.parquet"
SHARES_FILE = "shares.parquet"
META_FILE = "backfill.json"

ANN_LIST_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
ANN_CONTENT_URL = "https://np-cnotice-stock.eastmoney.com/api/content/ann"
ANN_PDF_URL = "https://pdf.dfcfw.com/pdf/H2_{art_code}_1.pdf"
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Referer": "https://data.eastmoney.com/",
}

# 只用于公告正文缺失/接口失败时的兜底，不覆盖公告已经给出的结论。
_MANUAL_REASON: dict[str, tuple[str, str]] = {
    # 吸收合并/主动终止，公告正文一般能识别；这里保留人工兜底，避免接口波动
    # 把非风险样本算进召回分母。
    "600837.SH": ("merger", "海通证券被国泰君安吸收合并，主动终止上市"),
    "601059.SH": ("merger", "信达证券被吸收合并，主动终止上市"),
    "601198.SH": ("merger", "东兴证券被吸收合并，主动终止上市"),
    "601989.SH": ("merger", "中国重工被中国船舶吸收合并，主动终止上市"),
}

_REASON_LABELS = {
    "face_value": "面值退市",
    "market_cap": "市值退市",
    "financial": "财务类退市",
    "major_violation": "重大违法强制退市",
    "compliance": "规范类退市",
    "merger": "吸收合并/重组退市",
    "active": "主动终止上市",
    "other": "其他/未识别",
}
_NON_RISK = {"merger", "active"}

_DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_ARRANGE_RE = re.compile(
    r"(?:自|于)?\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
    r"\s*(?:起)?\s*(?:进入|开始进入)\s*退市整理期"
)
_LAST_TRADE_RE = re.compile(
    r"最后交易日(?:期)?\s*(?:为|是)?\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)


def _norm_text(text: str) -> str:
    """公告正文里经常有软换行/全角空格，去掉空白再做关键词判断。

    PDF 版公告会在词中间断行（如“收 盘价”“无法表 示意见”），保留空格会让
    正则漏判；中文语义不依赖空格，统一压紧更稳。
    """
    return re.sub(r"[\s\u3000]+", "", text or "").strip()


def _iso_date(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value)[:10]
    try:
        date.fromisoformat(s)
    except ValueError:
        return None
    return s


def _date_from_match(m: re.Match[str] | None) -> str | None:
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def classify_reason(text: str) -> dict[str, Any]:
    """从终止上市公告正文提取原因标签。

    返回 ``reason_code``（主分类）、``reason_tags``（命中的全部标签）、
    ``reason_type``（risk/non_risk）。同一份公告可能同时提到面值和财务，
    标签全保留，主分类按“重大违法 > 面值 > 市值 > 规范 > 财务 > 重组 >
    主动 > 其他”取。未按期披露年报导致终止上市的，即使此前有财务类退市
    风险警示，也归为规范类，因为最终触发的是信息披露义务。
    """
    t = _norm_text(text)
    tags: list[str] = []
    if re.search(r"欺诈发行|重大违法.{0,6}强制退市|触及.{0,20}重大违法", t) or (
        "行政处罚决定书" in t
        and re.search(r"第?10\.5\.1条|第?10\.5\.2条", t)
    ):
        tags.append("major_violation")
    if re.search(
        r"连续(?:二十|20)\d?个?交易日.{0,60}?收盘价.{0,6}?低于(?:人民币)?1元",
        t,
    ) or re.search(
        r"连续(?:二十|20)\d?个?交易日.{0,80}?(?:每日)?(?:股票)?收盘价.{0,20}?低于.{0,10}?(?:股票|每股)?面值",
        t,
    ):
        tags.append("face_value")
    if re.search(
        r"连续(?:二十|20)\d?个?交易日.{0,80}?收盘(?:总)?市值(?:均)?低于",
        t,
    ):
        tags.append("market_cap")
    if (
        re.search(
            r"(?:财务会计报告|年度报告|审计报告).{0,80}?(?:无法表示意见|否定意见|保留意见)",
            t,
        )
        or re.search(
            r"(?:利润总额|净利润|扣除非经常性损益后的净利润).{0,80}?孰低.{0,20}?为负"
            r".{0,100}?(?:营业收入|扣除后的营业收入).{0,30}?低于3亿元",
            t,
        )
        or re.search(r"净利润为负(?:值)?且.{0,40}?营业收入低于(?:1|3)亿元", t)
        or re.search(r"(?:期末)?净资产为负", t)
        or re.search(
            r"连续(?:三|3)个?会计年度.{0,100}?(?:净利润|归属于.{0,12}?净利润).{0,30}?为负",
            t,
        )
        or "连续三年亏损" in t
    ):
        tags.append("financial")
    if re.search(
        r"未在法定期限内披露|未(?:能)?披露.{0,30}?(?:年度报告|年报)|信息披露.{0,20}?重大缺陷|规范类"
        r"|责令改正.{0,80}?未在.{0,30}?完成整改|仍未披露经改正的财务会计报告",
        t,
    ):
        tags.append("compliance")
    if re.search(r"吸收合并|被吸收合并|换股吸收合并", t):
        tags.append("merger")
    if re.search(r"主动终止上市|主动撤回.{0,12}(?:股票|上市)|股东大会.{0,20}终止上市", t):
        tags.append("active")

    order = [
        "major_violation",
        "face_value",
        "market_cap",
        "compliance",
        "financial",
        "merger",
        "active",
    ]
    code = next((x for x in order if x in tags), "other")
    return {
        "reason_code": code,
        "reason_label": _REASON_LABELS[code],
        "reason_type": "non_risk" if code in _NON_RISK else "risk",
        "reason_tags": tags,
    }


def extract_dates(text: str) -> dict[str, str | None]:
    """从公告正文提取退市整理期起始日、公告口径最后交易日。"""
    t = _norm_text(text)
    return {
        "delist_arrange_start": _date_from_match(_ARRANGE_RE.search(t)),
        "last_trade_date_notice": _date_from_match(_LAST_TRADE_RE.search(t)),
    }


def _request_json(url: str, params: dict[str, Any], *, attempts: int = 3) -> dict[str, Any]:
    last_exc: Exception | None = None
    for i in range(attempts):
        try:
            r = requests.get(url, params=params, headers=_HEADERS, timeout=25)
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if i + 1 < attempts:
                time.sleep(0.8 * (i + 1))
    raise RuntimeError(f"请求失败 {url}: {last_exc}")


def _request_bytes(url: str, *, attempts: int = 3) -> bytes:
    last_exc: Exception | None = None
    for i in range(attempts):
        try:
            r = requests.get(url, headers=_HEADERS, timeout=30)
            r.raise_for_status()
            return r.content
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if i + 1 < attempts:
                time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"请求失败 {url}: {last_exc}")


def _pdf_to_text(pdf: bytes) -> str:
    """用 poppler 的 pdftotext 解析公告 PDF。

    东方财富正文接口在高频请求下会直接断开连接，PDF 静态文件不受同一限流，
    因此原因识别优先走 PDF。扫描件可能没有文本层，返回空串后由调用方回退。
    """
    if not pdf[:4] == b"%PDF":
        raise RuntimeError("返回内容不是 PDF")
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", "-", "-"],
            input=pdf,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("容器缺少 pdftotext，无法解析公告 PDF") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"pdftotext 失败: {proc.stderr.decode('utf-8', 'ignore')[:200]}")
    return proc.stdout.decode("utf-8", "ignore")


def fetch_announcements(code: str) -> list[dict[str, Any]]:
    d = _request_json(
        ANN_LIST_URL,
        {
            "sr": -1,
            "page_size": 100,
            "page_index": 1,
            "ann_type": "A",
            "client_source": "web",
            "stock_list": code,
            "f_node": 0,
            "s_node": 0,
        },
    )
    return list(d.get("data", {}).get("list") or [])


def fetch_announcement_text(art_code: str) -> str:
    """获取公告全文，优先 PDF，正文接口兜底。

    ``np-cnotice-stock`` 在连续请求后会 ``RemoteDisconnected``，而
    ``pdf.dfcfw.com`` 的静态公告仍可用；两者解析出的都是同一份公告。
    """
    text, _ = fetch_announcement_text_with_source(art_code)
    return text


def fetch_announcement_text_with_source(art_code: str) -> tuple[str, str]:
    try:
        text = _pdf_to_text(_request_bytes(ANN_PDF_URL.format(art_code=art_code)))
        text = text.strip()
        if text:
            return text, "eastmoney_announcement_pdf"
    except Exception as exc:  # noqa: BLE001
        logger.debug("公告 PDF 解析失败 %s: %s", art_code, exc)

    d = _request_json(
        ANN_CONTENT_URL,
        {"art_code": art_code, "client_source": "web", "page_index": 1},
        attempts=2,
    )
    return str(d.get("data", {}).get("notice_content") or "").strip(), "eastmoney_announcement"


def _announcement_score(ann: dict[str, Any]) -> int:
    title = str(ann.get("title") or "")
    columns = " ".join(str(c.get("column_name") or "") for c in ann.get("columns") or [])
    score = 0
    if "暨摘牌" in title:
        score += 20
    if "终止上市" in title:
        score += 6
    if "终止上市" in columns:
        score += 4
    if title.startswith("关于") and ":" not in title:
        score += 2  # 交易所公告通常比公司公告更短，但正文也含决定主文
    for bad in ("风险提示", "决定", "受理", "申请", "去向", "法律意见", "财务顾问", "说明"):
        if bad in title:
            score -= 15
    return score


def rank_delist_announcements(
    anns: Iterable[dict[str, Any]],
    *,
    delist_date: str,
    limit: int = 1,
) -> list[dict[str, Any]]:
    """按“含终止上市原因”的可能性排序，返回前 limit 个候选。

    优先公司《终止上市暨摘牌公告》，其次交易所《股票终止上市的公告》；
    风险提示、董事会决定、受理申请、法律意见等一律降权。
    """
    try:
        dd = date.fromisoformat(delist_date)
    except ValueError:
        dd = None
    rows = []
    for a in anns:
        title = str(a.get("title") or "")
        if "终止上市" not in title and "终止上市" not in str(a.get("columns")):
            continue
        nd = _iso_date(a.get("notice_date"))
        if dd and nd:
            gap = (dd - date.fromisoformat(nd)).days
            if gap < -10 or gap > 400:
                continue
        rows.append((_announcement_score(a), nd or "", a))
    if not rows:
        return []
    rows.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [a for _, _, a in rows[: max(1, limit)]]


def pick_delist_announcement(
    anns: Iterable[dict[str, Any]],
    *,
    delist_date: str,
) -> dict[str, Any] | None:
    rows = rank_delist_announcements(anns, delist_date=delist_date, limit=1)
    return rows[0] if rows else None


def build_reason_row(case: dict[str, Any]) -> dict[str, Any]:
    sym = str(case["symbol"])
    code = str(case.get("code") or sym.split(".")[0])
    base: dict[str, Any] = {
        "symbol": sym,
        "code": code,
        "name": case.get("name") or "",
        "exchange": case.get("exchange") or sym.split(".")[-1],
        "delist_date": case.get("delist_date"),
        "reason_code": "other",
        "reason_label": _REASON_LABELS["other"],
        "reason_type": "risk",
        "reason_tags": [],
        "reason_text": "",
        "reason_source": "unavailable",
        "art_code": None,
        "announcement_title": None,
        "announcement_url": None,
        "notice_date": None,
        "delist_arrange_start": None,
        "last_trade_date_notice": None,
        "reason_error": None,
    }

    try:
        anns = fetch_announcements(code)
        candidates = rank_delist_announcements(
            anns, delist_date=case["delist_date"], limit=4
        )
        if not candidates:
            base["reason_error"] = "no_delist_announcement"
        else:
            fallback: dict[str, Any] | None = None
            chosen: dict[str, Any] | None = None
            for ann in candidates:
                art_code = str(ann.get("art_code") or "")
                try:
                    text, text_source = fetch_announcement_text_with_source(art_code)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("公告正文获取失败 %s %s: %s", sym, art_code, exc)
                    continue
                if not text:
                    continue
                info = classify_reason(text)
                payload = {
                    **info,
                    **extract_dates(text),
                    "reason_text": text[:20000],
                    "reason_source": text_source,
                    "art_code": art_code or None,
                    "announcement_title": ann.get("title"),
                    "announcement_url": f"https://data.eastmoney.com/notices/detail/{code}/{art_code}.html",
                    "notice_date": _iso_date(ann.get("notice_date")),
                    "reason_error": None,
                }
                if info["reason_code"] != "other":
                    chosen = payload
                    break
                if fallback is None:
                    fallback = payload
            chosen = chosen or fallback
            if chosen:
                base.update(chosen)
                return base
            base["reason_error"] = "empty_announcement_text"
            base["art_code"] = str(candidates[0].get("art_code") or "") or None
            base["announcement_title"] = candidates[0].get("title")
            base["notice_date"] = _iso_date(candidates[0].get("notice_date"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("退市原因回补失败 %s: %s", sym, exc)
        base["reason_error"] = str(exc)[:300]

    manual = _MANUAL_REASON.get(sym)
    if manual:
        code_, label = manual
        base.update(
            {
                "reason_code": code_,
                "reason_label": _REASON_LABELS.get(code_, label),
                "reason_type": "non_risk" if code_ in _NON_RISK else "risk",
                "reason_tags": [code_],
                "reason_text": label,
                "reason_source": "manual",
                "reason_error": None,
            }
        )
    return base


def _em_rows(report_name: str, flt: str, *, page_size: int = 100) -> list[dict[str, Any]]:
    d = _request_json(
        DATACENTER_URL,
        {
            "reportName": report_name,
            "columns": "ALL",
            "filter": flt,
            "pageNumber": 1,
            "pageSize": page_size,
            "sortColumns": "REPORT_DATE",
            "sortTypes": -1,
        },
    )
    return list(d.get("result", {}).get("data") or [])


def _f10_code(symbol: str) -> str:
    """东方财富 F10 用 SH/SZ/BJ 前缀 + 6 位代码，不接受 000004.SZ。"""
    code, _, ex = symbol.partition(".")
    prefix = {"SH": "SH", "SZ": "SZ", "BJ": "BJ"}.get(ex.upper(), ex.upper())
    return f"{prefix}{code}"


def fetch_annual_financials(symbol: str, code: str) -> list[dict[str, Any]]:
    """拉取单只退市股的历史年报。

    优先 F10 主要财务指标 ``ZYZBAjaxNew?type=1``：退市多年后数据中心
    ``RPT_DMSK_FN_*`` 会返回空，但 F10 仍保留 9 期年报，含营收、归母净利、
    扣非净利、每股净资产和公告日，足够回放 F01/F03。

    ``RPT_DMSK_FN_*`` 作为兜底：少数标的 F10 缺失时还能拿到三表。
    """
    out: dict[str, dict[str, Any]] = {}
    try:
        d = _request_json(
            "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/ZYZBAjaxNew",
            {"type": 1, "code": _f10_code(symbol)},
        )
        for r in d.get("data") or []:
            pe = _iso_date(r.get("REPORT_DATE"))
            if not pe or not pe.endswith("12-31"):
                continue
            out[pe] = {
                "symbol": symbol,
                "fiscal_year": int(pe[:4]),
                "period_end": pe,
                "announce_date": _iso_date(r.get("NOTICE_DATE")),
                "revenue": _num(r.get("TOTALOPERATEREVE")),
                "total_profit": None,
                "net_income": None,
                "net_income_attributable": _num(r.get("PARENTNETPROFIT")),
                "deduct_net_income": _num(r.get("KCFJCXSYJLR")),
                "bps": _num(r.get("BPS")),
                "total_assets": None,
                "total_liabilities": None,
                "total_equity": None,
                "source": "eastmoney_f10_main",
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("F10 财务失败 %s: %s", symbol, exc)

    if out:
        return sorted(out.values(), key=lambda x: x["period_end"])

    income = _em_rows("RPT_DMSK_FN_INCOME", f'(SECURITY_CODE="{code}")')
    balance = _em_rows("RPT_DMSK_FN_BALANCE", f'(SECURITY_CODE="{code}")')
    bal_by_period: dict[str, dict[str, Any]] = {}
    for r in balance:
        pe = _iso_date(r.get("REPORT_DATE"))
        if pe:
            bal_by_period[pe] = r

    for r in income:
        pe = _iso_date(r.get("REPORT_DATE"))
        if not pe or not pe.endswith("12-31"):
            continue
        b = bal_by_period.get(pe, {})
        notice = _iso_date(r.get("NOTICE_DATE")) or _iso_date(b.get("NOTICE_DATE"))
        out[pe] = {
            "symbol": symbol,
            "fiscal_year": int(pe[:4]),
            "period_end": pe,
            "announce_date": notice,
            "revenue": _num(r.get("TOTAL_OPERATE_INCOME")),
            "total_profit": _num(r.get("TOTAL_PROFIT")),
            "net_income": None,
            "net_income_attributable": _num(r.get("PARENT_NETPROFIT")),
            "deduct_net_income": _num(r.get("DEDUCT_PARENT_NETPROFIT")),
            "bps": None,
            "total_assets": _num(b.get("TOTAL_ASSETS")),
            "total_liabilities": _num(b.get("TOTAL_LIABILITIES")),
            "total_equity": _num(b.get("TOTAL_EQUITY")),
            "source": "eastmoney_datacenter",
        }
    return sorted(out.values(), key=lambda x: x["period_end"])


def fetch_share_history(symbol: str, code: str) -> list[dict[str, Any]]:
    d = _request_json(
        DATACENTER_URL,
        {
            "reportName": "RPT_F10_EH_EQUITY",
            "columns": "ALL",
            "filter": f'(SECUCODE="{symbol}")',
            "pageNumber": 1,
            "pageSize": 100,
            "sortColumns": "END_DATE",
            "sortTypes": -1,
        },
    )
    rows = list(d.get("result", {}).get("data") or [])
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        end = _iso_date(r.get("END_DATE"))
        shares = _num(r.get("TOTAL_SHARES"))
        if not end or not shares or shares <= 0:
            continue
        out[end] = {
            "symbol": symbol,
            "end_date": end,
            "total_shares": shares,
            "change_reason": (r.get("CHANGE_REASON") or "")[:200],
            "source": "eastmoney_f10_equity",
        }
    return sorted(out.values(), key=lambda x: x["end_date"])


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def load_cases(data_dir: Path, since_year: int) -> list[dict[str, Any]]:
    path = data_dir / "universe_delisted.parquet"
    if not path.exists():
        return []
    df = pl.read_parquet(path)
    if not {"symbol", "delist_date"} <= set(df.columns):
        return []
    df = df.with_columns(
        pl.col("symbol").cast(pl.Utf8),
        pl.col("delist_date").cast(pl.Utf8).str.slice(0, 10),
    )
    df = df.filter(
        pl.col("symbol").map_elements(is_a_share, return_dtype=pl.Boolean)
        & (pl.col("delist_date") >= f"{since_year:04d}-01-01")
    )
    out = []
    for r in df.sort("delist_date").iter_rows(named=True):
        sym = str(r["symbol"])
        out.append(
            {
                "symbol": sym,
                "code": str(r.get("code") or sym.split(".")[0]),
                "name": str(r.get("name") or ""),
                "exchange": str(r.get("exchange") or sym.split(".")[-1]),
                "delist_date": str(r["delist_date"]),
            }
        )
    return out


def build_backfill(
    data_dir: Path | str,
    *,
    since_year: int = 2024,
    limit: int | None = None,
    sleep: float = 0.15,
    write: bool = True,
    only_reasons: bool = False,
) -> dict[str, Any]:
    """回补退市原因、历史年报、历史股本，并落盘 coverage 元信息。

    ``only_reasons=True`` 时复用已有年报/股本表，只重跑原因，避免公告接口
    修复后重复拉取已经完整的数据。
    """
    data_dir = Path(data_dir)
    cases = load_cases(data_dir, since_year)
    if limit:
        cases = cases[:limit]
    if not cases:
        return {"ok": False, "reason": f"没有 {since_year} 年以来 A 股退市样本"}

    existing = load_backfill(data_dir) if only_reasons else {}
    reasons: list[dict[str, Any]] = []
    financials: list[dict[str, Any]] = (
        existing.get("financials", pl.DataFrame()).to_dicts() if only_reasons else []
    )
    shares: list[dict[str, Any]] = (
        existing.get("shares", pl.DataFrame()).to_dicts() if only_reasons else []
    )
    errors: list[dict[str, str]] = []

    for i, c in enumerate(cases, 1):
        sym = c["symbol"]
        logger.info("回补 %s/%s %s %s", i, len(cases), sym, c["name"])
        try:
            row = build_reason_row(c)
            reasons.append(row)
            if row.get("reason_source") == "unavailable":
                errors.append(
                    {
                        "symbol": sym,
                        "stage": "reason",
                        "error": str(row.get("reason_error") or "公告正文获取失败")[:300],
                    }
                )
        except Exception as exc:  # noqa: BLE001
            errors.append({"symbol": sym, "stage": "reason", "error": str(exc)[:300]})
            reasons.append(build_reason_row(c))
        if only_reasons:
            if sleep:
                time.sleep(sleep)
            continue
        try:
            financials.extend(fetch_annual_financials(sym, c["code"]))
        except Exception as exc:  # noqa: BLE001
            errors.append({"symbol": sym, "stage": "financials", "error": str(exc)[:300]})
        try:
            shares.extend(fetch_share_history(sym, c["code"]))
        except Exception as exc:  # noqa: BLE001
            errors.append({"symbol": sym, "stage": "shares", "error": str(exc)[:300]})
        if sleep:
            time.sleep(sleep)

    reasons_df = pl.DataFrame(reasons) if reasons else pl.DataFrame()
    fin_df = pl.DataFrame(financials) if financials else pl.DataFrame()
    shares_df = pl.DataFrame(shares) if shares else pl.DataFrame()

    by_reason: dict[str, int] = {}
    if not reasons_df.is_empty():
        by_reason = {
            str(k): int(v)
            for k, v in reasons_df.group_by("reason_code").len().iter_rows()
        }

    meta = {
        "version": BACKFILL_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "since_year": since_year,
        "cases": len(cases),
        "reasons": reasons_df.height,
        "reason_symbols": reasons_df["symbol"].n_unique() if not reasons_df.is_empty() else 0,
        "reason_breakdown": by_reason,
        "reason_unavailable": (
            int((reasons_df["reason_source"] == "unavailable").sum())
            if not reasons_df.is_empty()
            else 0
        ),
        "reason_sources": (
            {str(k): int(v) for k, v in reasons_df.group_by("reason_source").len().iter_rows()}
            if not reasons_df.is_empty()
            else {}
        ),
        "non_risk": int((reasons_df["reason_type"] == "non_risk").sum()) if not reasons_df.is_empty() else 0,
        "financial_rows": fin_df.height,
        "financial_symbols": fin_df["symbol"].n_unique() if not fin_df.is_empty() else 0,
        "financial_annual_symbols": (
            fin_df.filter(pl.col("period_end").str.ends_with("12-31"))["symbol"].n_unique()
            if not fin_df.is_empty()
            else 0
        ),
        "share_rows": shares_df.height,
        "share_symbols": shares_df["symbol"].n_unique() if not shares_df.is_empty() else 0,
        "errors": errors[:50],
        "error_count": len(errors),
        "source": {
            "reason": "eastmoney announcement PDF (fallback: content API)",
            "financials": "eastmoney F10 main indicators (fallback: RPT_DMSK_FN_INCOME/BALANCE)",
            "shares": "eastmoney F10 RPT_F10_EH_EQUITY",
        },
    }

    if write:
        out_dir = data_dir / "delist"
        out_dir.mkdir(parents=True, exist_ok=True)
        if not reasons_df.is_empty():
            atomic_write_parquet(reasons_df, out_dir / REASONS_FILE)
        if not fin_df.is_empty():
            atomic_write_parquet(fin_df, out_dir / FINANCIALS_FILE)
        if not shares_df.is_empty():
            atomic_write_parquet(shares_df, out_dir / SHARES_FILE)
        atomic_write_text(
            out_dir / META_FILE,
            json.dumps(meta, ensure_ascii=False, indent=2),
        )
        meta["path"] = str(out_dir)

    return {"ok": True, "meta": meta, "reasons": reasons_df, "financials": fin_df, "shares": shares_df}


def load_backfill(data_dir: Path | str) -> dict[str, Any]:
    """读取回补数据；缺表时返回空 DataFrame，不抛异常。"""
    base = Path(data_dir) / "delist"

    def read(name: str) -> pl.DataFrame:
        p = base / name
        if not p.exists():
            return pl.DataFrame()
        try:
            return pl.read_parquet(p)
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取回补表失败 %s: %s", p, exc)
            return pl.DataFrame()

    meta: dict[str, Any] = {}
    mp = base / META_FILE
    if mp.exists():
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            meta = {}
    return {
        "ok": bool(meta),
        "meta": meta,
        "reasons": read(REASONS_FILE),
        "financials": read(FINANCIALS_FILE),
        "shares": read(SHARES_FILE),
    }
