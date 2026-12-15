"""可转债公告 → 历史转股价（免费源 P3-1a）。

链路：巨潮资讯可转债公告分类 → 标题分类 → 只下载“实际调整转股价”公告
→ ``pdftotext -layout`` 抽正文 → 正则取转债代码 / 调整前后价格 / 生效日
→ ``cb_announcement_raw`` + ``cb_conv_price_history``。

口径：
    - 只在标题明确是“调整/修正转股价格”时下载，排除“不向下修正”“预计触发”
      “可能触发”“提示性公告”“回售”“强赎”等噪声。
    - 历史起点用东财 ``INITIAL_TRANSFER_PRICE`` + 上市日种一条 initial 事件；
      公告解析出的调整事件覆盖其后区间。
    - 解析结果必须通过代码、价格、幅度、生效日窗口四道校验才入库。
"""
from __future__ import annotations

import html
import json
import logging
import re
import sqlite3
import subprocess
import time
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.market_time import cn_today

logger = logging.getLogger(__name__)

_CNINFO_QUERY_URL = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
_CNINFO_STATIC_BASE = "https://static.cninfo.com.cn/"
_CB_CATEGORY = "category_kzzq_szsh"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Referer": "https://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice",
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/plain, */*",
}
_client = httpx.Client(timeout=30.0, headers=_HEADERS, follow_redirects=True)
_CN_TZ = timezone(timedelta(hours=8))

_TABLES = """
CREATE TABLE IF NOT EXISTS cb_kline_daily (
  code            TEXT NOT NULL,
  trade_date      TEXT NOT NULL,
  open            REAL,
  high            REAL,
  low             REAL,
  close           REAL,
  volume          REAL,
  PRIMARY KEY (code, trade_date)
);

CREATE TABLE IF NOT EXISTS cb_announcement_raw (
  announcement_id TEXT PRIMARY KEY,
  bond_code       TEXT,
  bond_name       TEXT,
  stock_code      TEXT,
  stock_name      TEXT,
  title           TEXT,
  publish_time    TEXT,
  doc_type        TEXT,
  pdf_url         TEXT,
  parse_status    TEXT,
  text_path       TEXT,
  error           TEXT,
  created_at      TEXT,
  updated_at      TEXT
);

CREATE INDEX IF NOT EXISTS idx_cb_ann_raw_publish
  ON cb_announcement_raw(publish_time);
CREATE INDEX IF NOT EXISTS idx_cb_ann_raw_doc_type
  ON cb_announcement_raw(doc_type);

CREATE TABLE IF NOT EXISTS cb_conv_price_history (
  bond_code             TEXT NOT NULL,
  effective_date        TEXT NOT NULL,
  price_before          REAL,
  price_after           REAL,
  event_type            TEXT,
  source_announcement_id TEXT,
  source_url            TEXT,
  confidence            TEXT,
  created_at            TEXT,
  PRIMARY KEY (bond_code, effective_date)
);
"""

# 标题命中但正文可能没有数字，不能仅凭标题入库
_ACTUAL_WORDS = ("调整", "修正")
_EXCLUDE_WORDS = (
    "董事会提议",
    "提议向下修正",
    "预计满足",
    "未发生变化",
    "不向下修正",
    "不修正",
    "不调整",
    "不予修正",
    "不进行修正",
    "预计触发",
    "可能触发",
    "触发转股价格",
    "提示性公告",
    "风险提示",
    "回售",
    "强赎",
    "赎回",
    "摘牌",
    "终止",
    "受托管理",
)
_TRIGGER_WORDS = ("预计触发", "预计满足", "可能触发", "触发转股价格", "提示性公告")
_NUM = r"([0-9]+(?:\.[0-9]+)?)"
_DATE_CN = r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"


def db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


def doc_dir() -> Path:
    p = Path(settings.data_dir) / "convertible_bond" / "announcements"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _conn() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    conn.executescript(_TABLES)
    return conn


def _now() -> str:
    return datetime.now(_CN_TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _clean(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def strip_html(s: Any) -> str:
    """巨潮标题带 ``<em>`` 高亮，先剥标签再反转义。"""
    return re.sub(r"<[^>]+>", "", html.unescape(str(s or ""))).strip()


def classify_title(title: str) -> str:
    """公告标题 → doc_type。

    ``actual_adjustment`` 才进入 PDF 下载；其余只留元数据，避免把
    不修正 / 触发提示 / 回售 / 强赎当成转股价调整。
    """
    t = re.sub(r"\s+", "", strip_html(title))
    if not t:
        return "other"
    if any(w in t for w in _EXCLUDE_WORDS):
        if "不向下修正" in t or "不修正" in t or "不调整" in t:
            return "no_adjustment"
        if any(w in t for w in _TRIGGER_WORDS):
            return "trigger"
        return "other"
    if "转股价" not in t:
        return "other"
    if "向下修正" in t:
        return "actual_adjustment"
    if any(w in t for w in _ACTUAL_WORDS):
        return "actual_adjustment"
    return "other"


def event_type_of(title: str, text: str = "") -> str:
    s = f"{strip_html(title)} {text[:300]}"
    if "向下修正" in s:
        return "downward_revision"
    if any(w in s for w in ("权益分派", "分红", "派送", "利润分配", "现金股利")):
        return "dividend"
    if any(w in s for w in ("限制性股票", "激励", "归属", "行权")):
        return "stock_incentive"
    if any(w in s for w in ("配股", "增发", "向特定对象发行", "发行新股")):
        return "rights_issue"
    return "other_adjustment"


def _date_from_match(m: re.Match[str]) -> str | None:
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def _parse_effective_date(head: str, announce_date: str | None = None, body: str | None = None) -> str | None:
    """收集所有“生效/实施/起始”日期，按公告日窗口挑最接近的一条。

    公告正文常引用历史调整日；只取第一条会把“上一次生效日”当成这一次。
    """
    patterns = (
        rf"(?:转股价(?:格)?)?(?:调整|修正)?(?:生效|实施|起始|实行)(?:日期|日\s*期|日|时间)?(?:为)?[：:\s]*{_DATE_CN}",
        rf"(?:自|于)\s*{_DATE_CN}\s*(?:起)?(?:生效|实施)",
    )
    def collect(text: str) -> list[str]:
        out: list[str] = []
        for pat in patterns:
            for m in re.finditer(pat, text):
                d = _date_from_match(m)
                if d:
                    out.append(d)
        return out

    # 头部“重要内容提示”优先级最高；正文里的历史生效日只作兜底。
    head_candidates = collect(head)
    body_candidates = collect(body or "")
    if not head_candidates and not body_candidates:
        return None
    if not announce_date:
        return head_candidates[0] if head_candidates else body_candidates[0]
    try:
        ann = date.fromisoformat(str(announce_date)[:10])
    except ValueError:
        return head_candidates[0] if head_candidates else body_candidates[0]

    def pick(cands: list[str]) -> str | None:
        in_window = []
        for d in cands:
            try:
                eff = date.fromisoformat(d)
            except ValueError:
                continue
            if ann - timedelta(days=30) <= eff <= ann + timedelta(days=180):
                in_window.append((abs((eff - ann).days), d))
        return min(in_window)[1] if in_window else None

    return pick(head_candidates) or pick(body_candidates) or (head_candidates[0] if head_candidates else body_candidates[0])


def parse_adjustment_text(
    text: str,
    title: str = "",
    announce_date: str | None = None,
) -> dict[str, Any]:
    """从公告正文抽字段。正文优先取“特别提示/重要内容提示”前 1600 字。"""
    clean = text.replace("\u3000", " ").replace("\xa0", " ")
    # 优先只取“重要内容提示”段，避免把历次调整的历史生效日当成这一次。
    raw = clean[:2400]
    m = re.search(r"\n\s*(?:一|二)、", raw)
    head_text = raw[: m.start()] if m and m.start() > 120 else clean[:1200]
    # 公告 PDF 常把“实施日/期”拆行；折叠空白后再匹配，避免跨行字段漏掉。
    head = re.sub(r"\s+", " ", head_text)

    code = None
    for pat in (
        r"(?:转债|债券)代码[^0-9]{0,12}([0-9]{6})",
        r"(?:转债|债券)代码为[“\"']?([0-9]{6})",
    ):
        m = re.search(pat, clean)
        if m:
            code = m.group(1)
            break

    bond_name = None
    m = re.search(r"(?:转债|债券)简称[：:\s]*[“\"']?([^”\"'\s，,；;]+)", clean)
    if m:
        bond_name = m.group(1).strip()

    before = after = None
    for pat in (
        rf"(?:本次)?(?:调整|修正)前[^。；\n]{{0,40}}?转股价(?:格)?(?:为\s*[：:]?|[：:])?\s*(?:不超过)?\s*(?:人民币)?\s*{_NUM}",
        rf"原转股价(?:格)?(?:为\s*[：:]?|[：:])?\s*(?:不超过)?\s*(?:人民币)?\s*{_NUM}",
    ):
        m = re.search(pat, head)
        if m:
            before = float(m.group(1))
            break
    for pat in (
        rf"(?:本次)?(?:调整|修正)后[^。；\n]{{0,40}}?转股价(?:格)?(?:为\s*[：:]?|[：:])?\s*(?:不超过)?\s*(?:人民币)?\s*{_NUM}",
        rf"转股价(?:格)?(?:调整|修正)为\s*(?:不超过)?\s*(?:人民币)?\s*{_NUM}",
    ):
        m = re.search(pat, head)
        if m:
            after = float(m.group(1))
            break
    if before is None or after is None:
        m = re.search(
            rf"转股价(?:格)?(?:由|从)\s*(?:不超过)?\s*(?:人民币)?\s*{_NUM}\s*元/股[^。；\n]{{0,30}}?"
            rf"(?:向下)?(?:调整|修正)为\s*(?:不超过)?\s*(?:人民币)?\s*{_NUM}\s*元/股",
            head,
        )
        if m:
            before, after = float(m.group(1)), float(m.group(2))

    # 有些公告把生效日放在中段；用全文候选 + 公告日窗口筛选，避免取到历史日期。
    if (before is None or after is None) and bond_name:
        # 同一公告含多只转债时常用表格：名称 + 调整前 + 调整后。
        m = re.search(
            rf"{re.escape(bond_name)}\s+{_NUM}\s*元/股\s+{_NUM}\s*元/股", head
        )
        if m:
            before, after = float(m.group(1)), float(m.group(2))

    effective = _parse_effective_date(head, announce_date, re.sub(r"\s+", " ", clean))
    if effective is None:
        m = re.search(rf"(?:自|于)\s*{_DATE_CN}\s*起", head)
        if m:
            effective = _date_from_match(m)

    return {
        "bond_code": code,
        "bond_name": bond_name,
        "price_before": before,
        "price_after": after,
        "effective_date": effective,
        "event_type": event_type_of(title, clean),
    }


def validate_fields(
    fields: dict[str, Any],
    *,
    announce_date: str | None = None,
) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    code = str(fields.get("bond_code") or "")
    if not re.fullmatch(r"1[1238]\d{4}", code):
        reasons.append("bad_bond_code")
    before = fields.get("price_before")
    after = fields.get("price_after")
    if not after or after <= 0:
        reasons.append("missing_price")
    elif before is not None and before > 0:
        if abs(after - before) / before > 0.8:
            reasons.append("price_move_too_large")
        elif abs(after - before) < 1e-9:
            reasons.append("price_unchanged")
    effective = fields.get("effective_date")
    if not effective:
        reasons.append("missing_effective_date")
    elif announce_date:
        try:
            eff = date.fromisoformat(str(effective))
            ann = date.fromisoformat(str(announce_date)[:10])
        except ValueError:
            reasons.append("bad_date")
        else:
            if eff < ann - timedelta(days=30) or eff > ann + timedelta(days=180):
                reasons.append("effective_date_out_of_window")
    return (not reasons, reasons)


def _publish_time(v: Any) -> str | None:
    if v in (None, ""):
        return None
    try:
        ts = float(v)
        if ts > 1e11:
            ts /= 1000
        return datetime.fromtimestamp(ts, _CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return str(v)[:19]


def _query_page(start: str, end: str, page: int, page_size: int = 30) -> dict[str, Any]:
    data = {
        "pageNum": str(page),
        "pageSize": str(page_size),
        "column": "szse",
        # 巨潮分类查询在空 searchkey 下会退化；一个空格作为通配，能返回该分类全量。
        "searchkey": " ",
        "tabName": "fulltext",
        "plate": "sz;sh",
        "stock": "",
        "secid": "",
        "category": _CB_CATEGORY,
        "trade": "",
        "seDate": f"{start}~{end}",
        "sortName": "",
        "sortType": "",
        "isHLtitle": "true",
    }
    resp = _client.post(_CNINFO_QUERY_URL, data=data)
    resp.raise_for_status()
    body = resp.json()
    if not isinstance(body, dict):
        raise RuntimeError(f"巨潮公告返回异常: {str(body)[:80]}")
    return body


def _upsert_raw(conn: sqlite3.Connection, a: dict[str, Any]) -> str:
    aid = str(a.get("announcementId") or "").strip()
    if not aid:
        return ""
    title = strip_html(a.get("announcementTitle"))
    doc_type = classify_title(title)
    pdf_url = _CNINFO_STATIC_BASE + str(a.get("adjunctUrl") or "").lstrip("/")
    now = _now()
    cur = conn.execute(
        """
        INSERT INTO cb_announcement_raw
          (announcement_id, bond_code, bond_name, stock_code, stock_name, title,
           publish_time, doc_type, pdf_url, parse_status, created_at, updated_at)
        VALUES (?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(announcement_id) DO UPDATE SET
          stock_code=COALESCE(excluded.stock_code, cb_announcement_raw.stock_code),
          stock_name=COALESCE(excluded.stock_name, cb_announcement_raw.stock_name),
          title=excluded.title,
          publish_time=COALESCE(excluded.publish_time, cb_announcement_raw.publish_time),
          doc_type=excluded.doc_type,
          pdf_url=excluded.pdf_url,
          updated_at=excluded.updated_at
        """,
        (
            aid,
            _clean(a.get("secCode")),
            _clean(a.get("secName")),
            title,
            _publish_time(a.get("announcementTime")),
            doc_type,
            pdf_url,
            "classified" if doc_type != "actual_adjustment" else "pending",
            now,
            now,
        ),
    )
    conn.commit()
    return aid


def _download_pdf(url: str, aid: str) -> Path:
    path = doc_dir() / f"{aid}.pdf"
    if path.exists() and path.stat().st_size > 1000:
        return path
    resp = _client.get(url)
    resp.raise_for_status()
    if len(resp.content) > 15 * 1024 * 1024:
        raise RuntimeError("pdf_too_large")
    path.write_bytes(resp.content)
    return path


def _extract_text(pdf_path: Path) -> str:
    """``pdftotext`` 是 poppler-utils 的一部分，文本型公告足够；扫描件会返回空。"""
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", str(pdf_path), "-"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("pdftotext_not_installed") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"pdftotext_failed:{proc.returncode}")
    text = proc.stdout.decode("utf-8", errors="replace").strip()
    if not text:
        raise RuntimeError("pdf_text_empty")
    return text


def _handle_adjustment(conn: sqlite3.Connection, aid: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM cb_announcement_raw WHERE announcement_id=?", (aid,)
    ).fetchone()
    if not row:
        return {"id": aid, "status": "missing"}
    if row["parse_status"] in ("parsed", "invalid_fields"):
        return {"id": aid, "status": row["parse_status"], "skipped": True}
    if not row["pdf_url"]:
        return {"id": aid, "status": "no_pdf_url"}

    pdf_path = text_path = None
    try:
        pdf_path = _download_pdf(str(row["pdf_url"]), aid)
        text = _extract_text(pdf_path)
        text_path = doc_dir() / f"{aid}.txt"
        text_path.write_text(text, encoding="utf-8")
        ann_date = str(row["publish_time"] or "")[:10]
        fields = parse_adjustment_text(text, str(row["title"] or ""), ann_date)
        if not fields.get("bond_code") and row["stock_code"]:
            # 少数公告正文只写股票代码，用标的池的唯一映射补转债代码。
            hit = conn.execute(
                "SELECT code FROM cb_instruments WHERE stock_code=? LIMIT 2", (row["stock_code"],)
            ).fetchall()
            if len(hit) == 1:
                fields["bond_code"] = hit[0]["code"]
        ok, reasons = validate_fields(fields, announce_date=ann_date)
        if not ok:
            conn.execute(
                """UPDATE cb_announcement_raw SET bond_code=?, bond_name=?,
                   parse_status='invalid_fields', text_path=?, error=?, updated_at=?
                   WHERE announcement_id=?""",
                (
                    fields.get("bond_code"),
                    fields.get("bond_name"),
                    str(text_path),
                    ",".join(reasons),
                    _now(),
                    aid,
                ),
            )
            conn.commit()
            return {"id": aid, "status": "invalid_fields", "reasons": reasons, "fields": fields}

        code = str(fields["bond_code"])
        try:
            pool_n = conn.execute("SELECT COUNT(*) n FROM cb_instruments").fetchone()["n"]
        except sqlite3.OperationalError:
            pool_n = 0
        if pool_n and not conn.execute(
            "SELECT 1 FROM cb_instruments WHERE code=?", (code,)
        ).fetchone():
            conn.execute(
                """UPDATE cb_announcement_raw SET bond_code=?, bond_name=?,
                   parse_status='invalid_fields', text_path=?, error='not_in_pool', updated_at=?
                   WHERE announcement_id=?""",
                (code, fields.get("bond_name"), str(text_path), _now(), aid),
            )
            conn.commit()
            return {"id": aid, "status": "invalid_fields", "reasons": ["not_in_pool"]}
        conn.execute(
            """INSERT INTO cb_conv_price_history
               (bond_code, effective_date, price_before, price_after, event_type,
                source_announcement_id, source_url, confidence, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'high', ?)
               ON CONFLICT(bond_code, effective_date) DO UPDATE SET
                 price_before=excluded.price_before,
                 price_after=excluded.price_after,
                 event_type=excluded.event_type,
                 source_announcement_id=excluded.source_announcement_id,
                 source_url=excluded.source_url,
                 confidence=excluded.confidence""",
            (
                code,
                fields["effective_date"],
                fields["price_before"],
                fields["price_after"],
                fields["event_type"],
                aid,
                row["pdf_url"],
                _now(),
            ),
        )
        conn.execute(
            """UPDATE cb_announcement_raw SET bond_code=?, bond_name=?,
               parse_status='parsed', text_path=?, error=NULL, updated_at=?
               WHERE announcement_id=?""",
            (code, fields.get("bond_name"), str(text_path), _now(), aid),
        )
        conn.commit()
        return {"id": aid, "status": "parsed", "fields": fields}
    except Exception as exc:  # noqa: BLE001
        logger.warning("公告解析失败 %s: %s", aid, exc)
        conn.execute(
            "UPDATE cb_announcement_raw SET parse_status='parse_failed', error=?, updated_at=? WHERE announcement_id=?",
            (str(exc)[:200], _now(), aid),
        )
        conn.commit()
        return {"id": aid, "status": "parse_failed", "error": str(exc)[:200]}


def reparse_all_actual() -> dict[str, int]:
    """解析规则升级后重建事件表：保留 initial 种子，重放全部实际调整公告。"""
    stats = {"candidates": 0, "parsed": 0, "invalid_fields": 0, "parse_failed": 0}
    with _conn() as conn:
        conn.execute("DELETE FROM cb_conv_price_history WHERE event_type != 'initial'")
        conn.execute(
            "UPDATE cb_announcement_raw SET parse_status='pending' "
            "WHERE doc_type='actual_adjustment'"
        )
        conn.commit()
        rows = conn.execute(
            "SELECT announcement_id FROM cb_announcement_raw "
            "WHERE doc_type='actual_adjustment' ORDER BY publish_time"
        ).fetchall()
        for r in rows:
            stats["candidates"] += 1
            res = _handle_adjustment(conn, str(r["announcement_id"]))
            status = res.get("status")
            if status in stats:
                stats[status] += 1
    return stats


def reclassify_titles() -> dict[str, int]:
    """规则升级后按当前标题重算 doc_type（不联网）。"""
    counts: dict[str, int] = {}
    with _conn() as conn:
        rows = conn.execute("SELECT announcement_id, title, doc_type FROM cb_announcement_raw").fetchall()
        for r in rows:
            new_type = classify_title(str(r["title"] or ""))
            counts[new_type] = counts.get(new_type, 0) + 1
            if new_type != r["doc_type"]:
                conn.execute(
                    "UPDATE cb_announcement_raw SET doc_type=?, updated_at=? WHERE announcement_id=?",
                    (new_type, _now(), r["announcement_id"]),
                )
        conn.commit()
    return counts


def reparse_invalid(limit: int | None = None) -> dict[str, int]:
    """规则升级后重试 invalid_fields 的公告；PDF/文本已落盘，不重复下载。"""
    stats = {"candidates": 0, "parsed": 0, "invalid_fields": 0, "parse_failed": 0}
    with _conn() as conn:
        rows = conn.execute(
            """SELECT announcement_id FROM cb_announcement_raw
               WHERE doc_type='actual_adjustment' AND parse_status='invalid_fields'
               ORDER BY publish_time LIMIT ?""",
            (limit or -1,),
        ).fetchall()
        for r in rows:
            stats["candidates"] += 1
            conn.execute(
                "UPDATE cb_announcement_raw SET parse_status='pending' WHERE announcement_id=?",
                (r["announcement_id"],),
            )
            res = _handle_adjustment(conn, str(r["announcement_id"]))
            status = res.get("status")
            if status in stats:
                stats[status] += 1
    return stats


def sync_range(
    start: str,
    end: str,
    *,
    download: bool = True,
    page_size: int = 30,
    max_pages: int = 200,
    sleep: float = 0.12,
) -> dict[str, Any]:
    """按日期区间同步公告元数据；只对 actual_adjustment 下载解析。"""
    stats = {
        "start": start,
        "end": end,
        "pages": 0,
        "announcements": 0,
        "actual_adjustment": 0,
        "parsed": 0,
        "invalid_fields": 0,
        "parse_failed": 0,
        "classified_other": 0,
    }
    page = 1
    total = None
    with _conn() as conn:
        while page <= max_pages:
            body = _query_page(start, end, page, page_size)
            rows = body.get("announcements") or []
            if total is None:
                total = int(body.get("totalRecordNum") or 0)
            stats["pages"] = page
            if not rows:
                break
            for a in rows:
                aid = _upsert_raw(conn, a)
                if not aid:
                    continue
                stats["announcements"] += 1
                row = conn.execute(
                    "SELECT doc_type, parse_status FROM cb_announcement_raw WHERE announcement_id=?",
                    (aid,),
                ).fetchone()
                if not row or row["doc_type"] != "actual_adjustment":
                    stats["classified_other"] += 1
                    continue
                stats["actual_adjustment"] += 1
                if not download:
                    continue
                # parse_failed 不跳过：下次同步重试；parsed / invalid 已有定论。
                if row["parse_status"] in ("parsed", "invalid_fields"):
                    stats[row["parse_status"]] = stats.get(row["parse_status"], 0) + 1
                    continue
                result = _handle_adjustment(conn, aid)
                status = result.get("status")
                if status in stats:
                    stats[status] += 1
            if total is not None and page * page_size >= total:
                break
            page += 1
            if sleep:
                time.sleep(sleep)
    logger.info("cb announcements sync: %s", stats)
    return stats


def sync_recent(days: int = 7) -> dict[str, Any]:
    end = cn_today()
    start = end - timedelta(days=max(0, days - 1))
    return sync_range(start.isoformat(), end.isoformat())


def seed_initial_prices(em_rows: list[dict[str, Any]] | None = None) -> int:
    """东财初始转股价 + 上市日 → initial 事件，补齐公告开始前的历史。"""
    if em_rows is None:
        from app.services import convertible_bond_data as cb_data

        em_rows = cb_data.fetch_em_all()
    now = _now()
    n = 0
    with _conn() as conn:
        for r in em_rows:
            code = str(r.get("SECURITY_CODE") or "").strip()
            initial = r.get("INITIAL_TRANSFER_PRICE")
            list_date = str(r.get("LISTING_DATE") or "")[:10]
            if not re.fullmatch(r"1[1238]\d{4}", code) or not initial or not list_date:
                continue
            try:
                price = float(initial)
                date.fromisoformat(list_date)
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            conn.execute(
                """INSERT INTO cb_conv_price_history
                   (bond_code, effective_date, price_before, price_after, event_type,
                    source_announcement_id, source_url, confidence, created_at)
                   VALUES (?, ?, NULL, ?, 'initial', 'seed:em', NULL, 'seed', ?)
                   ON CONFLICT(bond_code, effective_date) DO UPDATE SET
                     price_after=excluded.price_after
                   WHERE cb_conv_price_history.event_type='initial'""",
                (code, list_date, price, now),
            )
            n += 1
        conn.commit()
    logger.info("cb initial convert price seeded: %s", n)
    return n


def conversion_price_at(bond_code: str, trade_date: str) -> float | None:
    with _conn() as conn:
        row = conn.execute(
            """SELECT price_after FROM cb_conv_price_history
               WHERE bond_code=? AND effective_date<=?
               ORDER BY effective_date DESC LIMIT 1""",
            (bond_code, trade_date),
        ).fetchone()
    return float(row["price_after"]) if row and row["price_after"] is not None else None


def coverage(start: str = "2023-08-21", end: str | None = None) -> dict[str, Any]:
    """券-日覆盖率：每个有日线的转债交易日，是否有生效中的转股价。"""
    end = end or cn_today().isoformat()
    with _conn() as conn:
        k_rows = conn.execute(
            """SELECT code, trade_date FROM cb_kline_daily
               WHERE trade_date BETWEEN ? AND ? ORDER BY code, trade_date""",
            (start, end),
        ).fetchall()
        h_rows = conn.execute(
            """SELECT bond_code, effective_date, price_after FROM cb_conv_price_history
               WHERE effective_date<=? ORDER BY bond_code, effective_date""",
            (end,),
        ).fetchall()
        types = conn.execute(
            """SELECT event_type, COUNT(*) n FROM cb_conv_price_history
               WHERE effective_date BETWEEN ? AND ? GROUP BY event_type""",
            (start, end),
        ).fetchall()

    hist: dict[str, tuple[list[str], list[float]]] = {}
    for r in h_rows:
        if r["price_after"] is None:
            continue
        dates, prices = hist.setdefault(r["bond_code"], ([], []))
        dates.append(str(r["effective_date"]))
        prices.append(float(r["price_after"]))
    kline: dict[str, list[str]] = {}
    for r in k_rows:
        kline.setdefault(str(r["code"]), []).append(str(r["trade_date"]))

    total = covered = 0
    by_year: dict[str, list[int]] = {}
    uncovered_bonds: set[str] = set()
    for code, dates in kline.items():
        ds, ps = hist.get(code, ([], []))
        for d in dates:
            total += 1
            year = d[:4]
            bucket = by_year.setdefault(year, [0, 0])
            bucket[0] += 1
            if ds:
                idx = bisect_right(ds, d) - 1
                if idx >= 0:
                    covered += 1
                    bucket[1] += 1
                    continue
            uncovered_bonds.add(code)

    type_counts = {str(r["event_type"]): int(r["n"]) for r in types}
    return {
        "start": start,
        "end": end,
        "bonds_with_kline": len(kline),
        "bonds_with_history": len(hist),
        "bond_days": total,
        "covered_bond_days": covered,
        "coverage": round(covered / total, 4) if total else 0.0,
        "uncovered_bonds": len(uncovered_bonds),
        "event_types": type_counts,
        "by_year": {
            y: {"bond_days": v[0], "covered": v[1], "coverage": round(v[1] / v[0], 4) if v[0] else 0}
            for y, v in sorted(by_year.items())
        },
    }


def health() -> dict[str, Any]:
    with _conn() as conn:
        rows = conn.execute(
            """SELECT doc_type, parse_status, COUNT(*) n
               FROM cb_announcement_raw GROUP BY doc_type, parse_status"""
        ).fetchall()
        latest = conn.execute(
            "SELECT MAX(publish_time) t FROM cb_announcement_raw"
        ).fetchone()
    return {
        "latest_publish_time": latest["t"] if latest else None,
        "by_type_status": [dict(r) for r in rows],
    }


def dump_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)
