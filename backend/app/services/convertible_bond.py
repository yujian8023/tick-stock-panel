"""可转债打新助手数据服务（P0：转债上市前）。

数据源与口径：
- 集思录 ``https://www.jisilu.cn/webapi/cb/pre/``：免登录返回全量待发转债
  （实测 74 条），含发行流程六阶段、预计转股价、正股价、每股配售、配售 10 张
  所需股数、股东配售率、中签率、单账户顶格中签、包销比例。
- 该接口是收盘快照（与 redeem/put 一致），不是盘中实时数据；日更一次即可。
- 金额单位为元，规模单位为亿元，比率单位为百分点，与集思录页面保持一致。

字段口径（写进代码是因为这几个字段极易误用）：
- ``cb_amount`` 是"百元股票含权"，即每 100 元正股市值对应的配售额；
- ``apply10`` 是"配售 10 张所需股数"，是集思录按股权登记日收盘价算好的权威值，
  **不要用 1000 / 每股配售额 自行反推**，实测会差 3~5 股；
- ``pma_rt`` 是"正股现价比转股价"，<100% 意味着转债上市初始转股价值不足 100 元；
- ``progress`` 阶段码会滞后于实际进度（圣晖已开放申购但 progress 仍是 90），
  是否"已申购"以 ``apply_date`` 是否有值为准。

缓存策略：
- 进程内 TTL 10 分钟；
- 每次成功抓取落盘一份 ``data_dir/convertible_bond/ipo_latest.json``，并按抓取日归档到
  ``ipo_snapshots/YYYY-MM-DD.json``（同日留最后一份，保留 180 天）；
- 落盘前过条数骤降护栏（72 小时内相对上一份少 40% 且少 10 只以上 → 判残缺，不覆盖快照，
  本次返回体标 ``partial=true``）；
- 上游失败时退回最近成功快照，返回体标 ``stale=true``，不静默补默认值。
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

import httpx

from app.config import settings
from app.market_time import cn_today

logger = logging.getLogger(__name__)

_PRE_URL = "https://www.jisilu.cn/webapi/cb/pre/"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Referer": "https://www.jisilu.cn/web/data/cb/pre",
    "Accept": "application/json, text/plain, */*",
}

_TTL_SECONDS = 600
_BACKUP_TTL_SECONDS = 1200  # 备用源要打两个站点，缓存久一点，别把降级态打成新的压力源
_REFRESH_COOLDOWN = 30
# 界面优先读本地快照：超过这个时长说明日更没有成功跑过，回落到实时抓取（避免长期展示陈旧数据）
_SNAPSHOT_FIRST_MAX_AGE_HOURS = 36.0

# 快照按日归档（同日只留最后一份），以及条数骤降护栏的阈值
_ARCHIVE_DIRNAME = "ipo_snapshots"
_ARCHIVE_KEEP_DAYS = 180
_GUARD_MAX_GAP_HOURS = 72.0   # 距上一份快照超过 72 小时，视为自然衰减，不做骤降判断
_GUARD_MIN_PREV_ROWS = 20     # 上一份小于 20 只时不判，避免小样本误伤
_GUARD_DROP_RATIO = 0.6       # 新条数低于上一份的 60%
_GUARD_DROP_ABS = 10          # 且绝对少 10 只以上

_lock = threading.Lock()
_cache: dict[str, Any] = {"ts": 0.0, "payload": None, "last_error": None}
_last_force_ts = 0.0
_client = httpx.Client(timeout=20.0, headers=_HEADERS, follow_redirects=True)

# ── 登录态 cookie ────────────────────────────────────────────────────
# 集思录待发接口本身游客可读，登录态主要用于避开匿名限流、以及后续会员接口（评分表）。
# cookie 只落盘在 data_dir，不进 git；也可以用 JISILU_COOKIE 环境变量覆盖。
_COOKIE_ENV = "JISILU_COOKIE"
_COOKIE_FILENAME = "jisilu_cookie.txt"

# ── 备用源（集思录不可用时）────────────────────────────────────────
# 东财可转债报表：只收已公告发行的券（LISTING_DATE 为空即待上市）
_EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_EM_HEADERS = {
    "User-Agent": _HEADERS["User-Agent"],
    "Referer": "https://data.eastmoney.com/",
}
# 同花顺可转债打新日历：含申购代码/配售代码/中签率，listing_date=0 表示未上市
_THS_URL = "https://data.10jqka.com.cn/ipo/kzz/"
_THS_HEADERS = {
    "User-Agent": _HEADERS["User-Agent"],
    "Referer": "https://data.10jqka.com.cn/",
}
_BACKUP_LOOKBACK_DAYS = 60

# 发行流程六阶段（与集思录待发页流程条一致）
_STAGE_ORDER = ["10", "20", "50", "80", "90", "N"]
_STAGE_LABELS = {
    "10": "董事会预案",
    "20": "股东大会批准",
    "50": "交易所受理",
    "80": "上市委通过",
    "90": "同意注册",
    "N": "发行公告·申购",
}

# 阶段"发行进展"权重：数值越大越接近发行（N=申购排最前），排序用
_STAGE_RANK = {"10": 1, "20": 2, "50": 3, "80": 4, "90": 5, "N": 6}

# 评级分档（用于启发式排序，不代表投资建议）
_RATING_SCORE = {"AAA": 1.0, "AA+": 0.9, "AA": 0.8, "AA-": 0.7, "A+": 0.5, "A": 0.3, "A-": 0.2}

_DISCLAIMER = (
    "抢权配售的收益来自配售额度，代价是正股在股权登记日之后的波动；"
    "正股跌幅超过配售收益是常见结局。本页只做测算，不构成参与建议。"
)

_COVERAGE_NOTE = (
    "集思录待发接口不可用，已降级到备用源（东财可转债列表 + 同花顺打新日历）。"
    "备用源只覆盖已公告发行的转债（发行公告·申购阶段）；董事会预案、股东大会批准、"
    "交易所受理、上市委通过、同意注册等早期阶段依赖公告人工整理，备用源无法提供，"
    "缺失字段保持为空，不填默认值。"
)


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _num(v: Any, default: float | None = None) -> float | None:
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _clean_text(s: Any) -> str:
    s = str(s or "")
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


def _parse_progress_full(raw: Any) -> list[dict[str, str]]:
    """把六阶段时间线文本解析为 [{date,label}]，解析不出的行直接丢弃。"""
    lines = [x.strip() for x in str(raw or "").splitlines() if x.strip()]
    out: list[dict[str, str]] = []
    for line in lines:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(.+)$", line)
        if m:
            out.append({"date": m.group(1), "label": m.group(2).strip()})
    return out


def _stage_of(row: dict[str, Any]) -> tuple[str, str]:
    """返回 (阶段码, 阶段名)。已开放申购的一律归到 N，避免 progress 滞后的误判。"""
    if str(row.get("apply_date") or "").strip():
        return "N", _STAGE_LABELS["N"]
    code = str(row.get("progress") or "").strip()
    if code in _STAGE_LABELS:
        return code, _STAGE_LABELS[code]
    return "?", f"阶段 {code or '未知'}"


def _score_base(row: dict[str, Any]) -> float:
    """抢权分（60 分制）。走势分单独算，只有进入同意注册后才叠加。

    口径见 docs/convertible-bond-lifecycle-and-score.md：
    现价比转股价 25（110% 封顶）+ 百元含权 20（20 元封顶）+ 评级 10 + 小规模 5。
    评级读 ``rating``（集思录 ``rating_cd`` 由 _normalize 落到该字段）。
    """
    pma = _num(row.get("pma_rt"), 0.0) or 0.0
    cb_amount = _num(row.get("cb_amount"), 0.0) or 0.0
    rating = _RATING_SCORE.get(str(row.get("rating") or "").strip(), 0.1)
    amount = _num(row.get("amount"), 30.0) or 30.0
    return round(
        25.0 * _clamp(pma / 110.0)
        + 20.0 * _clamp(cb_amount / 20.0)
        + 10.0 * rating
        + 5.0 * (1.0 - _clamp(amount / 30.0)),
        1,
    )


def _trend_score(closes: list[float]) -> tuple[float | None, str, dict[str, Any]]:
    """正股走势分（40 分制）：均线排列 20 + 近 5 日动能 12 + MA20 斜率 8。

    只用最近 21 根日线收盘（含 MA20 与 5 日斜率所需），不做趋势预测。
    """
    if len(closes) < 21:
        return None, "unknown", {}
    c0 = closes[-1]
    ma5 = sum(closes[-5:]) / 5
    ma10 = sum(closes[-10:]) / 10
    ma20 = sum(closes[-20:]) / 20
    ma20_prev = sum(closes[-25:-5]) / 20 if len(closes) >= 25 else ma20
    r5 = c0 / closes[-6] - 1 if closes[-6] else 0.0
    slope = ma20 / ma20_prev - 1 if ma20_prev else 0.0

    if c0 > ma5 > ma10 > ma20:
        rank = 20
    elif c0 > ma5 and c0 > ma20:
        rank = 15
    elif c0 > ma20:
        rank = 10
    elif c0 > ma5:
        rank = 8
    elif slope > 0:
        rank = 5
    else:
        rank = 0

    if r5 >= 0.03:
        mom = 12
    elif r5 >= 0:
        mom = 10
    elif r5 >= -0.02:
        mom = 7
    elif r5 >= -0.05:
        mom = 4
    else:
        mom = 1

    sl = 8 if slope >= 0.01 else (5 if slope >= -0.01 else 1)
    total = float(rank + mom + sl)
    bearish = (not (c0 > ma5 > ma10 > ma20)) and r5 < -0.03
    flag = "bearish" if bearish else ("up" if total >= 34 else ("flat" if total >= 20 else "down"))
    return round(total, 1), flag, {
        "ma5": round(ma5, 3), "ma10": round(ma10, 3), "ma20": round(ma20, 3),
        "r5": round(r5 * 100, 2), "slope": round(slope * 100, 2),
        "rank": rank, "mom": mom, "slope_pts": sl,
    }


def _flags(row: dict[str, Any]) -> tuple[list[str], list[str]]:
    """返回 (正向标签, 风险标签)，只做事实标注，不下结论。"""
    good: list[str] = []
    risk: list[str] = []
    pma = _num(row.get("pma_rt"), 0.0) or 0.0
    cb_amount = _num(row.get("cb_amount"), 0.0) or 0.0
    rating = str(row.get("rating") or "").strip()
    amount = _num(row.get("amount"), 0.0) or 0.0
    underwriter = _num(row.get("underwriter_rt"), 0.0) or 0.0
    ration = _num(row.get("ration_rt"), 0.0) or 0.0

    if pma >= 100.0:
        good.append("现价高于转股价")
    elif pma and pma < 90.0:
        risk.append("现价低于转股价 10% 以上")
    if cb_amount >= 15.0:
        good.append("含权高")
    if rating in ("AAA", "AA+"):
        good.append("评级高")
    if 0 < amount <= 5.0:
        good.append("小盘弹性")
    if underwriter >= 5.0:
        risk.append("包销比例偏高")
    if ration >= 80.0:
        good.append("原股东认购积极")
    if rating and _RATING_SCORE.get(rating, 1.0) <= 0.3:
        risk.append(f"评级偏低 {rating}")
    return good, risk


def _normalize(raw: dict[str, Any]) -> dict[str, Any]:
    stock_price = _num(raw.get("price"))
    convert_price = _num(raw.get("convert_price"))
    pma = _num(raw.get("pma_rt"))
    if pma is None and stock_price and convert_price:
        pma = round(stock_price / convert_price * 100.0, 2)

    apply10 = _num(raw.get("apply10"))
    bond_id = str(raw.get("bond_id") or "").strip()
    bond_nm = str(raw.get("bond_nm") or "").strip()
    stock_id = str(raw.get("stock_id") or "").strip()
    stock_nm = str(raw.get("stock_nm") or "").strip()
    # 待发阶段的券尚未定代码/名称（实测 74 条里只有已进入申购的那 1 条有 bond_id），
    # 展示名用正股名兜底，行 key 不能依赖 bond_id。
    display_name = bond_nm or f"{stock_nm}·待发行"
    row: dict[str, Any] = {
        "row_key": bond_id or f"{stock_id}-{raw.get('progress')}",
        "bond_id": bond_id,
        "bond_nm": bond_nm,
        "display_name": display_name,
        "stock_id": stock_id,
        "stock_nm": stock_nm,
        "cb_type": _clean_text(raw.get("cb_type")) or "可转债",
        "rating": str(raw.get("rating_cd") or "").strip(),
        "amount": _num(raw.get("amount")),
        "stock_price": stock_price,
        "convert_price": convert_price,
        "ma20_price": _num(raw.get("ma20_price")),
        "pma_rt": round(pma, 2) if pma is not None else None,
        "pb": _num(raw.get("pb")),
        "cb_amount": _num(raw.get("cb_amount")),
        "apply10": int(apply10) if apply10 else None,
        "per_share": round(1000.0 / apply10, 3) if apply10 else None,
        "record_dt": str(raw.get("record_dt") or "").strip() or None,
        "record_price": _num(raw.get("record_price")),
        "ration_rt": _num(raw.get("ration_rt")),
        "online_amount": _num(raw.get("online_amount")),
        "lucky_draw_rt": _num(raw.get("lucky_draw_rt")),
        "single_draw": _num(raw.get("single_draw")),
        "valid_apply": _num(raw.get("valid_apply")),
        "underwriter_rt": _num(raw.get("underwriter_rt")),
        "apply_date": str(raw.get("apply_date") or "").strip() or None,
        "apply_cd": str(raw.get("apply_cd") or "").strip() or None,
        "ration_cd": str(raw.get("ration_cd") or "").strip() or None,
        "list_date": str(raw.get("list_date") or "").strip() or None,
        "list_price": _num(raw.get("list_price")),
        "progress": str(raw.get("progress") or "").strip(),
        "progress_dt": str(raw.get("progress_dt") or "").strip() or None,
        "progress_text": _clean_text(raw.get("progress_nm")),
        "progress_full": _parse_progress_full(raw.get("progress_full")),
    }
    stage_key, stage_label = _stage_of(raw)
    row["stage"] = stage_key
    row["stage_label"] = stage_label
    row["stage_rank"] = _STAGE_RANK.get(stage_key, 0)
    row["score_base"] = _score_base(row)
    # 综合分要等正股走势分算出来：只有同意注册之后的券才有总分，
    # 早期阶段保持 None，前端显示「—」，避免用半套因子误导排序。
    row["score"] = None
    row["trend_score"] = None
    row["trend_flag"] = "unknown"
    row["trend_asof"] = None
    good, risk = _flags(row)
    row["good_flags"] = good
    row["risk_flags"] = risk
    return row


def _cookie_file():
    return settings.data_dir / "convertible_bond" / _COOKIE_FILENAME


def get_cookie() -> str | None:
    """读登录态 cookie：环境变量优先，其次 data_dir 里的落盘文件。"""
    env = os.environ.get(_COOKIE_ENV, "").strip()
    if env:
        return env
    path = _cookie_file()
    try:
        if path.exists():
            raw = path.read_text(encoding="utf-8").strip()
            return raw or None
    except Exception as exc:  # noqa: BLE001
        logger.warning("集思录 cookie 读取失败: %s", exc)
    return None


def cookie_configured() -> bool:
    return bool(get_cookie())


def save_cookie(raw: str | None) -> dict[str, Any]:
    """写入/清除登录态 cookie。落盘权限 600，目录 700。"""
    path = _cookie_file()
    text = (raw or "").strip()
    if text:
        if "\n" in text or "\r" in text:
            raise ValueError("cookie 不能包含换行")
        if "=" not in text:
            raise ValueError("cookie 需为 name=value; name=value 形式")
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        tmp = path.with_suffix(".txt.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    elif path.exists():
        path.unlink()
    with _lock:
        # 换了 cookie 就让缓存失效，避免继续用旧登录态的数据
        _cache["payload"] = None
        _cache["ts"] = 0.0
    return {"configured": bool(text), "length": len(text)}


def _fetch_pre(cookie: str | None) -> list[dict[str, Any]]:
    """抓集思录待发接口。带 cookie 时复用连接池但显式覆盖 Cookie 头。"""
    headers = dict(_HEADERS)
    if cookie:
        headers["Cookie"] = cookie
    resp = _client.get(_PRE_URL, headers=headers)
    resp.raise_for_status()
    text = (resp.text or "").strip()
    if text.startswith("<"):
        raise ValueError("集思录返回 HTML（疑似登录墙或风控拦截）")
    body = resp.json()
    data = body.get("data") or []
    if not isinstance(data, list):
        raise ValueError(f"待发转债接口返回结构异常: {type(data).__name__}")
    if not data:
        raise ValueError("待发转债接口返回空列表")
    return data


def _fetch_rows() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """优先登录态，失败自动退匿名；返回 (原始行, 抓取元信息)。"""
    cookie = get_cookie()
    meta: dict[str, Any] = {"auth": "anonymous", "cookie_configured": bool(cookie)}
    if cookie:
        try:
            return _fetch_pre(cookie), {**meta, "auth": "cookie"}
        except Exception as exc:  # noqa: BLE001
            logger.warning("集思录登录态抓取失败，退回匿名请求: %s", exc)
            meta["auth"] = "anonymous_after_cookie_fail"
            meta["cookie_error"] = f"{type(exc).__name__}: {exc}"
    return _fetch_pre(None), meta


def _fetch_eastmoney() -> list[dict[str, Any]]:
    params = {
        "reportName": "RPT_BOND_CB_LIST",
        "columns": "ALL",
        "pageNumber": 1,
        "pageSize": 200,
        "sortColumns": "PUBLIC_START_DATE",
        "sortTypes": -1,
    }
    resp = _client.get(_EM_URL, params=params, headers=_EM_HEADERS)
    resp.raise_for_status()
    body = resp.json() or {}
    rows = ((body.get("result") or {}).get("data")) or []
    if not isinstance(rows, list):
        raise ValueError("东财可转债报表结构异常")
    cutoff = (datetime.now() - timedelta(days=_BACKUP_LOOKBACK_DAYS)).date().isoformat()
    out: list[dict[str, Any]] = []
    for r in rows:
        listing = str(r.get("LISTING_DATE") or "").strip()
        start = str(r.get("PUBLIC_START_DATE") or "").strip()[:10]
        if listing:
            continue  # 已上市的不属于打新助手
        if start and start < cutoff:
            continue
        out.append(r)
    return out


def _fetch_ths() -> list[dict[str, Any]]:
    resp = _client.get(_THS_URL, headers=_THS_HEADERS)
    resp.raise_for_status()
    body = resp.json() or {}
    rows = body.get("list") or []
    if not isinstance(rows, list):
        raise ValueError("同花顺可转债接口结构异常")
    cutoff = (datetime.now() - timedelta(days=_BACKUP_LOOKBACK_DAYS)).date().isoformat()
    out: list[dict[str, Any]] = []
    for r in rows:
        listing = str(r.get("listing_date") or "0").strip()
        if listing not in ("", "0"):
            continue  # 已上市
        sub_date = str(r.get("sub_date") or "").strip()[:10]
        if sub_date and sub_date < cutoff:
            continue
        out.append(r)
    return out


def _raw_from_em(r: dict[str, Any]) -> dict[str, Any]:
    start = str(r.get("PUBLIC_START_DATE") or "").strip()[:10]
    return {
        "stock_id": str(r.get("CONVERT_STOCK_CODE") or "").strip(),
        "stock_nm": str(r.get("SECURITY_SHORT_NAME") or "").strip(),
        "bond_id": str(r.get("SECURITY_CODE") or "").strip(),
        "bond_nm": str(r.get("SECURITY_NAME_ABBR") or "").strip(),
        "amount": r.get("ACTUAL_ISSUE_SCALE"),
        "convert_price": r.get("INITIAL_TRANSFER_PRICE"),
        "rating_cd": str(r.get("RATING") or "").strip(),
        "apply_date": start or None,
        "record_dt": str(r.get("RECORD_DATE_SH") or "").strip()[:10] or None,
        "progress": "N",
        "progress_nm": "发行公告·申购（备用源）",
        "_backup": "eastmoney",
    }


def _raw_from_ths(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "stock_id": str(r.get("code") or "").strip(),
        "stock_nm": str(r.get("name") or "").strip(),
        "bond_id": str(r.get("bond_code") or "").strip(),
        "bond_nm": str(r.get("bond_name") or "").strip(),
        "amount": r.get("issue_total") or r.get("plan_total"),
        "convert_price": r.get("price"),
        "apply_date": str(r.get("sub_date") or "").strip()[:10] or None,
        "apply_cd": str(r.get("sub_code") or "").strip() or None,
        "ration_cd": str(r.get("share_code") or "").strip() or None,
        # 同花顺 success_rate 口径与集思录 lucky_draw_rt 一致（已是百分比数值）
        "lucky_draw_rt": r.get("success_rate"),
        "progress": "N",
        "progress_nm": "发行公告·申购（备用源）",
        "_backup": "ths",
    }


def _fetch_backup() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """备用源：东财（评级/规模/转股价/登记日）+ 同花顺（申购码/配售码/中签率）按转债代码合并。

    只覆盖已公告发行的券（N 阶段）。早期阶段（预案/股东大会/受理/上市委/注册）
    依赖公告人工整理，备用源给不出来，宁可缺失也不补默认值。
    """
    errors: list[str] = []
    em_rows: list[dict[str, Any]] = []
    ths_rows: list[dict[str, Any]] = []
    try:
        em_rows = _fetch_eastmoney()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"eastmoney: {type(exc).__name__}: {exc}")
    try:
        ths_rows = _fetch_ths()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"ths: {type(exc).__name__}: {exc}")

    merged: dict[str, dict[str, Any]] = {}
    for r in em_rows:
        raw = _raw_from_em(r)
        key = raw["bond_id"] or raw["stock_id"]
        if key:
            merged[key] = raw
    for r in ths_rows:
        raw = _raw_from_ths(r)
        key = raw["bond_id"] or raw["stock_id"]
        if not key:
            continue
        base = merged.get(key)
        if base:
            # 东财为主，同花顺补缺失字段（申购码、配售码、中签率、转股价）
            for k, v in raw.items():
                if v not in (None, "") and base.get(k) in (None, ""):
                    base[k] = v
            base["_backup"] = "eastmoney+ths"
        else:
            merged[key] = raw

    if not merged:
        raise RuntimeError("备用源均不可用: " + "; ".join(errors or ["无数据"]))
    meta = {
        "auth": "none",
        "cookie_configured": cookie_configured(),
        "backup_errors": errors,
        "backup_sources": {"eastmoney": len(em_rows), "ths": len(ths_rows)},
    }
    return list(merged.values()), meta


def _snapshot_path():
    return settings.data_dir / "convertible_bond" / "ipo_latest.json"


def _save_snapshot(payload: dict[str, Any]) -> None:
    path = _snapshot_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("可转债待发快照落盘失败: %s", exc)


def _load_snapshot() -> dict[str, Any] | None:
    path = _snapshot_path()
    try:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("可转债待发快照读取失败: %s", exc)
        return None


def _snapshot_age_seconds(payload: dict[str, Any]) -> float | None:
    """快照抓取时间距今多少秒；解析失败返回 None（由调用方决定是否放行）。"""
    try:
        dt = datetime.fromisoformat(str(payload.get("fetched_at") or ""))
    except Exception:  # noqa: BLE001
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return max(0.0, (datetime.now(dt.tzinfo) - dt).total_seconds())


def _archive_dir():
    return settings.data_dir / "convertible_bond" / _ARCHIVE_DIRNAME


def _archive_snapshot(payload: dict[str, Any]) -> str | None:
    """按抓取日归档一份完整快照，同一天只留最后一份。

    只归档主源完整数据（调用点已保证），失败只告警：归档是旁路，不能影响刷新主链路。
    """
    at = str(payload.get("fetched_at") or "")
    try:
        day = datetime.fromisoformat(at).date().isoformat() if at else cn_today().isoformat()
    except ValueError:
        day = cn_today().isoformat()
    path = _archive_dir() / f"{day}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        _prune_archive()
        return str(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("可转债待发快照归档失败: %s", exc)
        return None


def _prune_archive(base=None) -> None:
    """删掉超过保留期的归档文件（按文件名日期判断，不读内容）。``base`` 仅供测试注入。"""
    try:
        root = base or _archive_dir()
        cutoff = cn_today() - timedelta(days=_ARCHIVE_KEEP_DAYS)
        for p in root.glob("*.json"):
            try:
                if date.fromisoformat(p.stem) < cutoff:
                    p.unlink()
            except ValueError:
                continue
    except Exception as exc:  # noqa: BLE001
        logger.warning("可转债快照归档清理失败: %s", exc)


def _snapshot_guard(prev_rows: int, new_rows: int, gap_hours: float | None) -> str | None:
    """条数骤降判定（纯函数，便于单测）。

    上游风控/截断时可能返回「非空但残缺」的列表（历史上游客态只给 30 条），
    这种情况如果照常落盘，会把好快照打废。返回拒绝理由；None 表示可以落盘。
    """
    if prev_rows < _GUARD_MIN_PREV_ROWS or new_rows >= prev_rows:
        return None
    if gap_hours is not None and gap_hours > _GUARD_MAX_GAP_HOURS:
        return None  # 隔了几天，待发券自然减少是正常的
    if new_rows >= prev_rows * _GUARD_DROP_RATIO or prev_rows - new_rows < _GUARD_DROP_ABS:
        return None
    return f"上游条数骤降 {prev_rows} → {new_rows}，疑似残缺返回，已拒绝覆盖快照"


def _apply_snapshot_guard(payload: dict[str, Any]) -> dict[str, Any]:
    """对即将落盘的快照做骤降护栏；命中时把 payload 降级为 partial 并写明原因。"""
    prev = _load_snapshot() or {}
    prev_rows = len(prev.get("rows") or [])
    new_rows = len(payload.get("rows") or [])
    gap_hours: float | None = None
    try:
        if prev.get("fetched_at"):
            gap_hours = (
                datetime.fromisoformat(str(payload.get("fetched_at")))
                - datetime.fromisoformat(str(prev["fetched_at"]))
            ).total_seconds() / 3600.0
    except Exception:  # noqa: BLE001
        gap_hours = None
    reason = _snapshot_guard(prev_rows, new_rows, gap_hours)
    if not reason:
        return payload
    out = dict(payload)
    out["partial"] = True
    out["coverage_note"] = reason
    err = str(out.get("error") or "")
    out["error"] = f"{err}; {reason}" if err else reason
    logger.warning("可转债待发%s", reason)
    return out


# ---------- 打新助手视图口径 ----------
# 页面只从「上市委通过」起算：董事会预案/股东大会批准/交易所受理属于更早的前置流程，
# 与打新决策无关，列表与漏斗都不再展示（数据仍照常采集，供生命周期库留档）。
_VIEW_STAGE_ORDER = ["80", "90", "N", "L"]
_VIEW_STAGE_LABELS = {
    "80": "上市委通过",
    "90": "同意注册",
    "N": "发行公告·申购",
    "L": "已上市",
}
# 抽屉「发行流程」里同样从上市委通过开始，前置环节不再展示
_EARLY_PROGRESS_LABELS = {"董事会预案", "股东大会通过", "股东大会批准", "交易所受理"}


def _trim_progress(row: dict[str, Any]) -> None:
    steps = row.get("progress_full") or []
    if not steps:
        return
    row["progress_full"] = [
        s for s in steps if str((s or {}).get("label") or "").strip() not in _EARLY_PROGRESS_LABELS
    ]


def _listed_payload_row(rec: dict[str, Any]) -> dict[str, Any]:
    """把生命周期库里的已上市记录还原成列表行（源站上市后会把它移出待发池）。"""
    import json

    stock_id = str(rec.get("stock_id") or "").strip()
    bond_id = str(rec.get("bond_id") or "").strip()
    bond_nm = str(rec.get("bond_nm") or "").strip()
    stock_nm = str(rec.get("stock_nm") or "").strip()
    list_date = str(rec.get("list_date") or "").strip() or None
    returns = None
    if rec.get("returns"):
        try:
            returns = json.loads(rec["returns"])
        except (TypeError, ValueError):
            returns = None
    row: dict[str, Any] = {
        "row_key": f"listed:{stock_id}",
        "bond_id": bond_id,
        "bond_nm": bond_nm,
        "display_name": bond_nm or f"{stock_nm}·已上市",
        "stock_id": stock_id,
        "stock_nm": stock_nm,
        "cb_type": "可转债",
        "rating": "",
        "amount": None,
        "stock_price": None,
        "convert_price": None,
        "ma20_price": None,
        "pma_rt": None,
        "pb": None,
        "cb_amount": rec.get("cb_amount"),
        "apply10": None,
        "per_share": None,
        "record_dt": str(rec.get("record_dt") or "").strip() or None,
        "record_price": None,
        "ration_rt": None,
        "online_amount": None,
        "lucky_draw_rt": None,
        "single_draw": None,
        "valid_apply": None,
        "underwriter_rt": None,
        "apply_date": str(rec.get("apply_date") or "").strip() or None,
        "apply_cd": None,
        "ration_cd": None,
        "list_date": list_date,
        "list_price": rec.get("list_open_cb"),
        "progress": "L",
        "progress_dt": list_date,
        "progress_text": "已上市",
        "progress_full": [],
        "stage": "L",
        "stage_label": _VIEW_STAGE_LABELS["L"],
        "stage_rank": 0,
        "score_base": rec.get("score_base") if rec.get("score_base") is not None else rec.get("score"),
        "score": rec.get("score"),
        "trend_score": rec.get("trend_score"),
        "trend_flag": rec.get("trend_flag") or "unknown",
        "trend_asof": rec.get("trend_asof"),
        "good_flags": [],
        "risk_flags": [],
        "listed": True,
        "lifecycle": {
            "status": "listed",
            "agree_dt": rec.get("agree_dt"),
            "record_dt": rec.get("record_dt"),
            "apply_date": rec.get("apply_date"),
            "list_date": list_date,
            "agree_next_open": rec.get("agree_next_open"),
            "record_open": rec.get("record_open"),
            "apply_open": rec.get("apply_open"),
            "list_open_stock": rec.get("list_open_stock"),
            "list_open_cb": rec.get("list_open_cb"),
            "trend_score": rec.get("trend_score"),
            "trend_flag": rec.get("trend_flag"),
            "trend_asof": rec.get("trend_asof"),
            "trend_frozen_at": rec.get("trend_frozen_at"),
            "score": rec.get("score"),
            "returns": returns,
        },
    }
    return row


def ipo_view(payload: dict[str, Any], *, include_listed: bool = False) -> dict[str, Any]:
    """按「打新助手」口径裁剪 payload：上市委通过起算，已上市默认隐藏。

    - 阶段 < 80（董事会预案/股东大会批准/交易所受理）一律不返回；
    - 已上市的券（生命周期库 status=listed）默认不进列表，``include_listed=True`` 时补回，
      来源站已不再返回的券用生命周期库还原（收益/评分来自上市当天的冻结值）；
    - 摘要里的 stages 固定为 上市委通过/同意注册/发行公告·申购/已上市 四档，
      已上市计数始终给出，作为可筛选入口。
    """
    listed: dict[str, dict[str, Any]] = {}
    try:
        from app.services import convertible_bond_lifecycle as lifecycle

        listed = {
            str(r.get("stock_id") or "").strip(): r
            for r in lifecycle.listed_records()
            if str(r.get("stock_id") or "").strip()
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取已上市清单失败（不影响打新列表）：%s", exc)

    rows: list[dict[str, Any]] = []
    present: set[str] = set()
    for src in payload.get("rows") or []:
        # 只改视图副本：payload 是进程内缓存，原地改 stage 会污染后续请求与快照
        row = dict(src)
        stage = str(row.get("stage") or "")
        if stage not in ("80", "90", "N"):
            continue
        stock_id = str(row.get("stock_id") or "").strip()
        _trim_progress(row)
        is_listed = bool(row.get("listed")) or str((row.get("lifecycle") or {}).get("status") or "") == "listed"
        if is_listed:
            row["stage"] = "L"
            row["stage_label"] = _VIEW_STAGE_LABELS["L"]
            row["stage_rank"] = 0
            row["listed"] = True
            if not row.get("list_date"):
                row["list_date"] = (row.get("lifecycle") or {}).get("list_date")
        rows.append(row)

    if include_listed:
        for stock_id, rec in listed.items():
            if stock_id and stock_id not in present:
                rows.append(_listed_payload_row(rec))
    else:
        rows = [r for r in rows if str(r.get("stage")) != "L"]

    counts = {k: 0 for k in _VIEW_STAGE_ORDER}
    for r in rows:
        counts[str(r.get("stage"))] = counts.get(str(r.get("stage")), 0) + 1
    counts["L"] = len(listed)

    scored = [r for r in rows if r.get("score") is not None]
    summary = {
        "total": len([r for r in rows if str(r.get("stage")) != "L"]),
        "applying": counts.get("N", 0),
        "listed": counts["L"],
        "stages": [
            {"key": k, "label": _VIEW_STAGE_LABELS[k], "count": counts.get(k, 0)}
            for k in _VIEW_STAGE_ORDER
        ],
        "avg_score": round(sum(r["score"] for r in scored) / len(scored), 1) if scored else None,
        "scored": len(scored),
    }

    body = {k: v for k, v in payload.items() if k != "rows"}
    body["rows"] = rows
    body["summary"] = summary
    body["include_listed"] = include_listed
    return body


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {k: 0 for k in _STAGE_ORDER}
    for r in rows:
        counts[r["stage"]] = counts.get(r["stage"], 0) + 1
    stages = [
        {"key": k, "label": _STAGE_LABELS[k], "count": counts.get(k, 0)}
        for k in _STAGE_ORDER
    ]
    return {
        "total": len(rows),
        "applying": counts.get("N", 0),
        "stages": stages,
        "avg_score": (
            round(sum(r["score"] for r in rows if r.get("score") is not None)
                  / max(1, sum(1 for r in rows if r.get("score") is not None)), 1)
            if any(r.get("score") is not None for r in rows) else None
        ),
        "scored": sum(1 for r in rows if r.get("score") is not None),
    }


def _build_payload(
    raw_rows: list[dict[str, Any]],
    *,
    source: str = "jisilu:webapi/cb/pre",
    auth: str = "anonymous",
    partial: bool = False,
    note: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    rows = [
        _normalize(x)
        for x in raw_rows
        if (x.get("stock_id") or x.get("bond_id")) and (x.get("stock_nm") or x.get("bond_nm"))
    ]
    rows.sort(key=lambda r: r.get("score_base") or 0.0, reverse=True)

    return {
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "stale": False,
        "source": source,
        "auth": auth,
        "partial": partial,
        "coverage_note": note,
        "error": error,
        "summary": _summarize(rows),
        "rows": rows,
        "disclaimer": _DISCLAIMER,
    }


def _prepare_snapshot_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """旧快照里的行是旧口径 normalize 的产物；补新字段，避免评分/生命周期读空。"""
    for r in rows:
        r["score_base"] = _score_base(r)
        r["score"] = None
        r.setdefault("trend_score", None)
        r.setdefault("trend_flag", "unknown")
        r.setdefault("trend_asof", None)
        r.setdefault("list_date", None)
    return rows


def _merge_with_snapshot(backup_payload: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """集思录挂掉时：早期阶段沿用最近快照，发行阶段(N)用备用源。

    备用源只能覆盖已公告发行的券，早期阶段（预案→同意注册）它给不出来；
    与其让页面只剩一两只，不如把快照的早期阶段拼回来，并明确标注数据新旧分层。
    """
    snapshot_at = snapshot.get("fetched_at")
    snap_rows = _prepare_snapshot_rows(
        [r for r in (snapshot.get("rows") or []) if str(r.get("stage")) != "N"]
    )
    backup_rows = list(backup_payload.get("rows") or [])
    rows = backup_rows + snap_rows
    merged = dict(backup_payload)
    merged["rows"] = rows
    merged["summary"] = _summarize(rows)
    merged["stale"] = True
    merged["snapshot_at"] = snapshot_at
    merged["coverage_note"] = (
        f"集思录待发接口不可用。发行阶段（申购/待上市）取自备用源（东财+同花顺，{len(backup_rows)} 条）；"
        f"董事会预案→同意注册等早期阶段取自最近成功快照（{snapshot_at or '时间未知'}，"
        f"{len(snap_rows)} 条，可能已滞后）。"
    )
    return merged


_LIFECYCLE_DATE: str | None = None


def _apply_lifecycle(payload: dict[str, Any], *, force: bool = False) -> None:
    """写生命周期表并回填评分（每天一次；重启后首次请求补跑）。

    取日线是同步开销（74 只约 10s），因此按自然日节流；日更任务用 force=True。
    读接口每次只 attach（读 SQLite，毫秒级），保证冻结分不会随日线更新漂移。
    """
    global _LIFECYCLE_DATE
    rows = payload.get("rows") or []
    if not rows:
        return
    from app.services import convertible_bond_lifecycle as lifecycle

    today = cn_today().isoformat()
    try:
        if force or _LIFECYCLE_DATE != today:
            lifecycle.observe(rows, score_fn=_trend_score)
            lifecycle.attach(rows)
            _LIFECYCLE_DATE = today
        else:
            lifecycle.attach(rows)
        payload["summary"] = _summarize(rows)
    except Exception as exc:  # noqa: BLE001
        logger.warning("生命周期写入/回填失败（不影响行情返回）：%s", exc)


def get_ipo_payload(force: bool = False) -> dict[str, Any]:
    """取待发转债数据：缓存 → 本地快照（非强制刷新）→ 集思录 → 备用源 → 快照。

    页面首屏走 ``force=False``，直接返回本地采集结果（快照 36 小时内），不阻塞等上游；
    「刷新」按钮与日更任务走 ``force=True``，才真正打集思录。

    降级顺序固定，任何一级失败都不静默补默认值：
    1. 集思录 webapi/cb/pre（带 Cookie，失败自动退匿名）；
    2. 备用源（东财 + 同花顺），返回体标 ``partial=true`` 并在 ``coverage_note`` 说明缺口；
    3. 最近一次成功快照（``stale=true``）；
    4. 空列表 + error。
    """
    global _last_force_ts
    now = time.time()
    with _lock:
        cached = _cache["payload"]
        ttl = _BACKUP_TTL_SECONDS if (cached or {}).get("partial") else _TTL_SECONDS
        fresh = cached and (now - float(_cache["ts"])) < ttl
        if fresh and not force:
            return cached
        if force and now - _last_force_ts < _REFRESH_COOLDOWN:
            # 手动刷新冷却，避免前端连点打上游
            return cached or _load_snapshot() or _empty_payload("refreshing too fast")
        if not force:
            # 界面读本地采集结果：非强制刷新不阻塞首屏去抓上游，快照够新就直接返回
            snap = _load_snapshot()
            if snap and snap.get("rows"):
                age = _snapshot_age_seconds(snap)
                if age is None or age <= _SNAPSHOT_FIRST_MAX_AGE_HOURS * 3600:
                    # 只贴库里的生命周期摘要（毫秒级、不写库），采样与评分交给日更任务
                    try:
                        from app.services import convertible_bond_lifecycle as lifecycle

                        lifecycle.attach(snap["rows"])
                        snap["summary"] = _summarize(snap["rows"])
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("快照附带生命周期失败（不影响行情返回）: %s", exc)
                    return snap
        if force:
            _last_force_ts = now

        errors: list[str] = []
        payload: dict[str, Any] | None = None

        try:
            raw_rows, meta = _fetch_rows()
            payload = _build_payload(
                raw_rows,
                source="jisilu:webapi/cb/pre",
                auth=str(meta.get("auth") or "anonymous"),
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"jisilu: {type(exc).__name__}: {exc}")

        if payload is None:
            try:
                raw_rows, meta = _fetch_backup()
                payload = _build_payload(
                    raw_rows,
                    source="backup:eastmoney+ths",
                    auth="none",
                    partial=True,
                    note=_COVERAGE_NOTE,
                    error="; ".join(errors),
                )
                snap_for_merge = cached or _load_snapshot()
                if snap_for_merge and snap_for_merge.get("rows"):
                    payload = _merge_with_snapshot(payload, snap_for_merge)
                logger.warning("可转债待发已降级到备用源，条数 %s", len(raw_rows))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"backup: {type(exc).__name__}: {exc}")

        if payload is not None:
            # 骤降护栏要在写 cache 之前做，否则缓存里留下未标记的版本
            if not payload.get("partial"):
                payload = _apply_snapshot_guard(payload)
            _cache["payload"] = payload
            _cache["ts"] = time.time()
            _cache["last_error"] = "; ".join(errors) if errors else None
            # 只有主源完整数据才落快照与按日归档：降级态（备用源/快照拼接/骤降）落盘会污染
            # 下次的"最近成功快照"
            if not payload.get("partial"):
                _save_snapshot(payload)
                _archive_snapshot(payload)
            _apply_lifecycle(payload)
            return payload

        _cache["last_error"] = "; ".join(errors)
        logger.warning("可转债待发抓取失败（含备用源）: %s", _cache["last_error"])
        snapshot = cached or _load_snapshot()
        if snapshot:
            fallback = dict(snapshot)
            fallback["rows"] = _prepare_snapshot_rows([dict(r) for r in (snapshot.get("rows") or [])])
            fallback["summary"] = _summarize(fallback["rows"])
            fallback["stale"] = True
            fallback["error"] = _cache["last_error"]
            _apply_lifecycle(fallback)
            return fallback
        return _empty_payload(_cache["last_error"])


def _empty_payload(error: str) -> dict[str, Any]:
    return {
        "fetched_at": None,
        "stale": True,
        "source": "jisilu:webapi/cb/pre",
        "auth": "none",
        "partial": True,
        "coverage_note": _COVERAGE_NOTE,
        "summary": {"total": 0, "applying": 0, "stages": [], "avg_score": None},
        "rows": [],
        "disclaimer": _DISCLAIMER,
        "error": error,
    }


def health() -> dict[str, Any]:
    with _lock:
        payload = _cache["payload"] or _load_snapshot()
        ts = float(_cache["ts"])
        err = _cache["last_error"]
    age = int(time.time() - ts) if ts else None
    lc: dict[str, Any] | None = None
    try:
        from app.services import convertible_bond_lifecycle as lifecycle

        lc = lifecycle.coverage()
    except Exception as exc:  # noqa: BLE001
        logger.warning("生命周期覆盖统计失败: %s", exc)
    return {
        "ok": bool(payload and not payload.get("stale")),
        "count": (payload or {}).get("summary", {}).get("total"),
        "fetched_at": (payload or {}).get("fetched_at"),
        "age_seconds": age,
        "stale": bool((payload or {}).get("stale")),
        "source": (payload or {}).get("source"),
        "auth": (payload or {}).get("auth"),
        "partial": bool((payload or {}).get("partial")),
        "cookie_configured": cookie_configured(),
        "last_error": err,
        "lifecycle": lc,
    }


def calc_parcel(
    apply10: int,
    shares: int,
    stock_price: float,
    cb_gain_pct: float,
    stock_move_pct: float,
) -> dict[str, Any]:
    """抢权配售测算。

    口径：
    - 配售张数 = floor(股数 / apply10) * 10，apply10 为"配售 10 张所需股数"；
    - 转债端收益 = 配售市值 × 预期上市涨幅；
    - 正股端盈亏 = 持股成本 × 登记日后涨跌幅（负数即亏损）；
    - 平衡点 = 抵消正股亏损所需的转债涨幅。

    这是线性近似，未计佣金、印花税、缴款占用与配售取整细则，页面需同步标注。
    """
    if apply10 <= 0 or shares <= 0 or stock_price <= 0:
        raise ValueError("apply10、shares、stock_price 必须为正数")
    lots = math.floor(shares / apply10)
    bonds = lots * 10
    parcel_value = bonds * 100.0
    stock_cost = shares * stock_price
    bond_pnl = parcel_value * cb_gain_pct / 100.0
    stock_pnl = stock_cost * stock_move_pct / 100.0
    net = bond_pnl + stock_pnl
    breakeven = (-stock_pnl / parcel_value * 100.0) if parcel_value else None
    return {
        "apply10": apply10,
        "shares": shares,
        "lots": lots,
        "bonds": bonds,
        "parcel_value": round(parcel_value, 2),
        "stock_cost": round(stock_cost, 2),
        "bond_pnl": round(bond_pnl, 2),
        "stock_pnl": round(stock_pnl, 2),
        "net_pnl": round(net, 2),
        "breakeven_cb_gain_pct": round(breakeven, 2) if breakeven is not None else None,
        "assumptions": [
            "配售张数按 floor(股数/apply10)*10 近似，实际以券商配售取整为准",
            "未计佣金、印花税、缴款资金占用与卖出滑点",
            "正股涨跌幅为股权登记日收盘价到卖出价的区间变动",
        ],
    }
