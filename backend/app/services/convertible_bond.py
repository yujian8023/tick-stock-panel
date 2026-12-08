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
- 每次成功抓取落盘一份 ``data_dir/convertible_bond/ipo_latest.json``；
- 上游失败时退回最近成功快照，返回体标 ``stale=true``，不静默补默认值。
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from datetime import datetime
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
_REFRESH_COOLDOWN = 30

_lock = threading.Lock()
_cache: dict[str, Any] = {"ts": 0.0, "payload": None, "last_error": None}
_last_force_ts = 0.0
_client = httpx.Client(timeout=20.0, headers=_HEADERS, follow_redirects=True)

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


def _score(row: dict[str, Any]) -> float:
    """抢权性价比启发式评分（0~100），仅用于排序，不构成参与建议。

    权重：现价比转股价 40 + 百元含权 25 + 评级 20 + 小规模弹性 15。
    现价比转股价按 110% 封顶（再高对抢权边际递减），含权按 20 元封顶。
    """
    pma = _num(row.get("pma_rt"), 0.0) or 0.0
    cb_amount = _num(row.get("cb_amount"), 0.0) or 0.0
    rating = _RATING_SCORE.get(str(row.get("rating_cd") or "").strip(), 0.1)
    amount = _num(row.get("amount"), 30.0) or 30.0
    return round(
        40.0 * _clamp(pma / 110.0)
        + 25.0 * _clamp(cb_amount / 20.0)
        + 20.0 * rating
        + 15.0 * (1.0 - _clamp(amount / 30.0)),
        1,
    )


def _flags(row: dict[str, Any]) -> tuple[list[str], list[str]]:
    """返回 (正向标签, 风险标签)，只做事实标注，不下结论。"""
    good: list[str] = []
    risk: list[str] = []
    pma = _num(row.get("pma_rt"), 0.0) or 0.0
    cb_amount = _num(row.get("cb_amount"), 0.0) or 0.0
    rating = str(row.get("rating_cd") or "").strip()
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
        "progress": str(raw.get("progress") or "").strip(),
        "progress_dt": str(raw.get("progress_dt") or "").strip() or None,
        "progress_text": _clean_text(raw.get("progress_nm")),
        "progress_full": _parse_progress_full(raw.get("progress_full")),
    }
    stage_key, stage_label = _stage_of(raw)
    row["stage"] = stage_key
    row["stage_label"] = stage_label
    row["stage_rank"] = _STAGE_RANK.get(stage_key, 0)
    row["score"] = _score(row)
    good, risk = _flags(row)
    row["good_flags"] = good
    row["risk_flags"] = risk
    return row


def _fetch_rows() -> list[dict[str, Any]]:
    resp = _client.get(_PRE_URL)
    resp.raise_for_status()
    body = resp.json()
    data = body.get("data") or []
    if not isinstance(data, list):
        raise ValueError(f"待发转债接口返回结构异常: {type(data).__name__}")
    return data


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


def _build_payload(raw_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [
        _normalize(x)
        for x in raw_rows
        if (x.get("stock_id") or x.get("bond_id")) and (x.get("stock_nm") or x.get("bond_nm"))
    ]
    rows.sort(key=lambda r: r["score"], reverse=True)

    counts = {k: 0 for k in _STAGE_ORDER}
    for r in rows:
        counts[r["stage"]] = counts.get(r["stage"], 0) + 1
    stages = [
        {"key": k, "label": _STAGE_LABELS[k], "count": counts.get(k, 0)}
        for k in _STAGE_ORDER
    ]

    return {
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "stale": False,
        "source": "jisilu:webapi/cb/pre",
        "summary": {
            "total": len(rows),
            "applying": counts.get("N", 0),
            "stages": stages,
            "avg_score": round(sum(r["score"] for r in rows) / len(rows), 1) if rows else None,
        },
        "rows": rows,
        "disclaimer": _DISCLAIMER,
    }


def get_ipo_payload(force: bool = False) -> dict[str, Any]:
    """取待发转债数据：缓存 → 上游 → 快照降级。返回体始终带 stale 标记。"""
    global _last_force_ts
    now = time.time()
    with _lock:
        cached = _cache["payload"]
        fresh = cached and (now - float(_cache["ts"])) < _TTL_SECONDS
        if fresh and not force:
            return cached
        if force and now - _last_force_ts < _REFRESH_COOLDOWN:
            # 手动刷新冷却，避免前端连点打上游
            return cached or _load_snapshot() or _empty_payload("refreshing too fast")
        if force:
            _last_force_ts = now

        try:
            payload = _build_payload(_fetch_rows())
            _cache["payload"] = payload
            _cache["ts"] = time.time()
            _cache["last_error"] = None
            _save_snapshot(payload)
            return payload
        except Exception as exc:  # noqa: BLE001
            _cache["last_error"] = f"{type(exc).__name__}: {exc}"
            logger.warning("可转债待发接口抓取失败: %s", _cache["last_error"])
            snapshot = cached or _load_snapshot()
            if snapshot:
                fallback = dict(snapshot)
                fallback["stale"] = True
                fallback["error"] = _cache["last_error"]
                return fallback
            return _empty_payload(_cache["last_error"])


def _empty_payload(error: str) -> dict[str, Any]:
    return {
        "fetched_at": None,
        "stale": True,
        "source": "jisilu:webapi/cb/pre",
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
    return {
        "ok": bool(payload and not payload.get("stale")),
        "count": (payload or {}).get("summary", {}).get("total"),
        "fetched_at": (payload or {}).get("fetched_at"),
        "age_seconds": age,
        "stale": bool((payload or {}).get("stale")),
        "last_error": err,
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
