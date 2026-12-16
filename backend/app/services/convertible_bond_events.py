"""可转债条款事件中心（P3-2）。

把 P3-1d/P3-1e 的四类条款事件统一成只读事件流：

    强赎 / 下修实际 / 下修提议 / 回售 → 风险提示 / 观察项 / 机会卡候选

口径：
    - 事件只来自本地 ``cb_announcement_raw`` 与 ``cb_conv_price_history``，
      不在这里重新判断公告真伪，也不补造未解析的回售价。
    - 当前 P3-1d/P3-1e 研究结论只有风险提示与观察项；``opportunity`` 固定为空。
      页面可以展示空机会卡，但不能把负边缘或选择偏差包装成买入信号。
    - 强赎/回售/下修提议按券合并为一条：事件日取窗口内首次提示，
      状态、标题和公告取最新一条；下修实际按生效日逐条保留。
    - 公告无法映射到 ``cb_instruments`` 时不进入事件流，避免把同名公告挂错券。
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.market_time import cn_today
from app.services.convertible_bond_announcements import db_path, strip_html

_TZ = timezone(timedelta(hours=8))

_TIER_ORDER = {"risk": 0, "watch": 1, "opportunity": 2}

_EVENT_META: dict[str, dict[str, str]] = {
    "redeem": {
        "tier": "risk",
        "label": "强赎",
        "action": "持仓需在最后交易日前卖出或转股，公告后不追买",
        "evidence": "P3-1d-3：公告后 T+1 买入 10 日超额 -1.13%（t -2.22），持有到最后交易日 -1.02%（t -2.24）",
    },
    "downward_actual": {
        "tier": "risk",
        "label": "下修实施",
        "action": "下修后不追买；已持仓者注意跑输",
        "evidence": "P3-1d-1：下修生效后 T+1 买入 10 日超额 -0.58%（t -2.78），20 日 -0.64%（t -2.16）",
    },
    "downward_proposal": {
        "tier": "watch",
        "label": "下修提议",
        "action": "只观察提议进度，不把提议当买入信号",
        "evidence": "P3-1d-2：提议后 10 日 +1.01%（t +2.88），剔除 2024 后仅 +0.10%（t +0.22），样本外 +0.19%",
    },
    "put": {
        "tier": "watch",
        "label": "回售",
        "action": "只观察申报期与回售折价，不把正折价写成无风险收益",
        "evidence": "P3-1d-4 / P3-1e：公告后 10 日 +0.01%（净 -0.09%）；268 个回售周期仅 8 个正折价且全在 2024",
    },
}

_TRIGGER_TOKENS = (
    "预计触发", "预计触及", "预计满足", "可能触发", "触发可转债", "触发转股",
    "满足转股", "触发向下", "修正条件",
)
_PUT_NOISE = (
    "回售结果", "回售期满", "回售结束", "回售完成", "回售情况", "回售申报情况",
    "风险提示", "评级", "违约", "暂停转股", "停止交易", "更正", "核查意见", "关注",
)
_REDEEM_NOISE = ("赎回结果", "赎回完成", "赎回情况", "风险提示", "评级", "违约", "更正")


_REPEATED_QUOTES = re.compile(r"'{2,}([^']+)'{2,}")


def _clean_title(value: Any) -> str:
    text = strip_html(str(value or ""))
    text = text.replace("关于拟关于", "关于拟")
    return _REPEATED_QUOTES.sub(lambda m: f"“{m.group(1)}”", text)


def _clean_date(value: Any) -> str:
    return str(value or "")[:10]


def _as_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _category(title: str | None) -> str:
    """标题分类，沿用 P3-1c 的口径，额外把回售结果/风险提示归入噪声。"""
    text = strip_html(title)
    text = re.sub(r"\s+", "", text)
    if not text:
        return "other"
    if any(token in text for token in ("不向下修正", "暂不向下修正")):
        return "downward_no"
    if "向下修正" in text or "转股价格修正" in text:
        if "提议" in text or "提出" in text or "拟" in text:
            return "downward_proposal"
        if any(token in text for token in _TRIGGER_TOKENS):
            return "downward_trigger"
        if "受托管理" in text:
            return "other"
        return "downward_actual_ann"
    if "提前赎回" in text:
        if "不提前赎回" in text:
            return "redeem_no"
        if any(token in text for token in _REDEEM_NOISE):
            return "redeem_noise"
        return "redeem"
    if "回售" in text:
        if "不回售" in text:
            return "put_no"
        if any(token in text for token in _PUT_NOISE):
            return "put_noise"
        return "put"
    return "other"


def _active_on(item: dict[str, Any], day: str) -> bool:
    list_date = _clean_date(item.get("list_date"))
    delist_date = _clean_date(item.get("delist_date"))
    if list_date and list_date > day:
        return False
    if delist_date and delist_date < day:
        return False
    return True


def _load_instruments(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT code, name, stock_code, stock_name, list_date, delist_date,
               convert_price, redeem_dt, maturity_dt
        FROM cb_instruments
        """
    ).fetchall()
    return [dict(r) for r in rows]


def _resolve_code(
    ann: dict[str, Any],
    by_code: dict[str, dict[str, Any]],
    by_stock: dict[str, list[dict[str, Any]]],
    by_name: dict[str, list[dict[str, Any]]],
) -> str | None:
    """公告 → 转债代码。优先显式 bond_code，再用正股代码 + 名称/唯一性消歧。"""
    code = str(ann.get("bond_code") or "").strip()
    if code and code in by_code:
        return code

    day = _clean_date(ann.get("publish_time"))
    stock = str(ann.get("stock_code") or "").strip()
    title = strip_html(str(ann.get("title") or ""))

    if stock and stock in by_stock:
        candidates = [x for x in by_stock[stock] if _active_on(x, day)]
        if len(candidates) == 1:
            return str(candidates[0]["code"])
        hits = [x for x in candidates if x.get("name") and str(x["name"]) in title]
        if len(hits) == 1:
            return str(hits[0]["code"])

    # 标题可能是“精工钢构关于精工转债…”，直接在完整标题里找存续转债简称。
    # 取最长命中，避免“转债”这类短名误配；命中不唯一时宁可丢弃，不猜代码。
    if title:
        hits = [
            x for x in by_name.get("__all__", [])
            if _active_on(x, day) and x.get("name") and str(x["name"]) in title
        ]
        hits.sort(key=lambda x: len(str(x.get("name") or "")), reverse=True)
        if len(hits) == 1:
            return str(hits[0]["code"])
        if len(hits) > 1:
            longest = len(str(hits[0].get("name") or ""))
            top = [x for x in hits if len(str(x.get("name") or "")) == longest]
            if len(top) == 1:
                return str(top[0]["code"])

    # 最后兜底：正股代码唯一，且公告日期在存续期内
    if stock and stock in by_stock:
        candidates = [x for x in by_stock[stock] if _active_on(x, day)]
        if len(candidates) == 1:
            return str(candidates[0]["code"])
    return None


def _source_url(ann: dict[str, Any]) -> str | None:
    return str(ann.get("pdf_url") or "").strip() or None


def _instrument_name(inst: dict[str, Any] | None) -> str:
    return str((inst or {}).get("name") or "").strip()


def _make_item(
    *,
    event_type: str,
    tier: str,
    code: str,
    inst: dict[str, Any] | None,
    event_date: str,
    title: str,
    status: str,
    summary: str,
    metric_label: str | None = None,
    metric_value: str | None = None,
    change_pct: float | None = None,
    announcement_id: str | None = None,
    source_url: str | None = None,
    notice_date: str | None = None,
) -> dict[str, Any]:
    meta = _EVENT_META[event_type]
    return {
        "code": code,
        "name": _instrument_name(inst) or code,
        "stock_code": str((inst or {}).get("stock_code") or ""),
        "event_type": event_type,
        "event_label": meta["label"],
        "tier": tier,
        "tier_label": {"risk": "风险提示", "watch": "观察项", "opportunity": "机会卡"}[tier],
        "event_date": event_date,
        "notice_date": notice_date or event_date,
        "status": status,
        "title": title,
        "summary": summary,
        "action": meta["action"],
        "evidence": meta["evidence"],
        "metric_label": metric_label,
        "metric_value": metric_value,
        "change_pct": change_pct,
        "announcement_id": announcement_id,
        "source_url": source_url,
    }


def _downward_actual_events(
    conn: sqlite3.Connection,
    start: str,
    end: str,
    by_code: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    # 生效日可能比今天晚 1~2 天（盘后公告、次日生效），事件中心应把它作为“待生效”展示。
    extended_end = (date.fromisoformat(end) + timedelta(days=7)).isoformat()
    rows = conn.execute(
        """
        SELECT h.bond_code, h.effective_date, h.price_before, h.price_after,
               h.source_announcement_id, h.source_url,
               a.title, a.publish_time, a.pdf_url
        FROM cb_conv_price_history h
        LEFT JOIN cb_announcement_raw a
          ON a.announcement_id = h.source_announcement_id
        WHERE h.event_type = 'downward_revision'
          AND h.effective_date >= ?
          AND h.effective_date <= ?
        ORDER BY h.effective_date DESC
        """,
        (start, extended_end),
    ).fetchall()
    today = str(cn_today())
    items: list[dict[str, Any]] = []
    for row in rows:
        r = dict(row)
        code = str(r.get("bond_code") or "")
        inst = by_code.get(code)
        before = _as_float(r.get("price_before"))
        after = _as_float(r.get("price_after"))
        change = (after / before - 1.0) * 100.0 if before and after else None
        eff = _clean_date(r.get("effective_date"))
        title = _clean_title(r.get("title")) or (
            f"{_instrument_name(inst) or code}转股价格由 {before:g} 元调整为 {after:g} 元"
            if before is not None and after is not None else "下修转股价实施"
        )
        summary = "转股价已下修；P3-1d-1 显示下修后 10/20 日跑输。"
        items.append(_make_item(
            event_type="downward_actual",
            tier="risk",
            code=code,
            inst=inst,
            event_date=eff,
            title=title,
            status="待生效" if eff > today else "已实施",
            summary=summary,
            metric_label="转股价",
            metric_value=(f"{before:g} → {after:g} 元" if before is not None and after is not None else None),
            change_pct=round(change, 2) if change is not None else None,
            announcement_id=str(r.get("source_announcement_id") or "") or None,
            source_url=str(r.get("pdf_url") or r.get("source_url") or "") or None,
            notice_date=_clean_date(r.get("publish_time")),
        ))
    return items


def _announcement_events(
    conn: sqlite3.Connection,
    start: str,
    end: str,
    by_code: dict[str, dict[str, Any]],
    by_stock: dict[str, list[dict[str, Any]]],
    by_name: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT announcement_id, bond_code, bond_name, stock_code, stock_name,
               title, publish_time, pdf_url
        FROM cb_announcement_raw
        WHERE publish_time >= ?
          AND publish_time <= ?
          AND (
            title LIKE '%向下修正%'
            OR title LIKE '%提前赎回%'
            OR title LIKE '%回售%'
          )
        ORDER BY publish_time DESC
        """,
        (start, f"{end} 23:59:59"),
    ).fetchall()

    # 一券一条“当前状态”：事件日取窗口内首次提示，标题/公告/状态取最新提示。
    # rows 已按 publish_time 倒序，先写入 latest，再用更早的公告更新 first_date。
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        r = dict(row)
        cat = _category(r.get("title"))
        if cat not in ("redeem", "put", "downward_proposal"):
            continue
        code = _resolve_code(r, by_code, by_stock, by_name)
        if not code:
            continue
        key = (code, cat)
        day = _clean_date(r.get("publish_time"))
        if key not in groups:
            groups[key] = {
                "latest": {**r, "_code": code, "_category": cat},
                "first_date": day,
                "latest_date": day,
            }
        else:
            if day < groups[key]["first_date"]:
                groups[key]["first_date"] = day
            if day > groups[key]["latest_date"]:
                groups[key]["latest_date"] = day
                groups[key]["latest"] = {**r, "_code": code, "_category": cat}

    items: list[dict[str, Any]] = []
    today = str(cn_today())
    for (code, cat), group in groups.items():
        r = group["latest"]
        inst = by_code.get(code)
        first_date = group["first_date"]
        latest_date = group["latest_date"]
        if cat == "redeem":
            delist = _clean_date((inst or {}).get("delist_date"))
            status = "已退市" if delist and delist <= today else "强赎中"
            metric_label = "摘牌日"
            metric_value = delist or None
            summary = "强赎公告已出，进入最后交易/转股窗口。"
        elif cat == "downward_proposal":
            status = "提议"
            metric_label = None
            metric_value = None
            summary = "下修提议已公告；是否实施看后续决议。"
        else:
            status = "回售公告"
            metric_label = None
            metric_value = None
            summary = "回售公告已出；申报期与折价需查公告。"
        items.append(_make_item(
            event_type=cat,
            tier=_EVENT_META[cat]["tier"],
            code=code,
            inst=inst,
            event_date=first_date,
            title=_clean_title(r.get("title")) or _EVENT_META[cat]["label"],
            status=status,
            summary=summary,
            metric_label=metric_label,
            metric_value=metric_value,
            announcement_id=str(r.get("announcement_id") or "") or None,
            source_url=_source_url(r),
            notice_date=latest_date,
        ))
    return items


def _stats(items: list[dict[str, Any]]) -> dict[str, Any]:
    by_tier = {k: 0 for k in _TIER_ORDER}
    by_type = {k: 0 for k in _EVENT_META}
    for item in items:
        by_tier[item["tier"]] = by_tier.get(item["tier"], 0) + 1
        by_type[item["event_type"]] = by_type.get(item["event_type"], 0) + 1
    return {
        "total": len(items),
        "risk": by_tier.get("risk", 0),
        "watch": by_tier.get("watch", 0),
        "opportunity": by_tier.get("opportunity", 0),
        "by_type": by_type,
    }


def list_events(
    *,
    days: int = 180,
    tier: str = "all",
    event_type: str = "all",
) -> dict[str, Any]:
    """返回事件中心数据；所有筛选只影响 items，stats 始终是全窗口口径。"""
    if tier not in ("all", *_TIER_ORDER):
        raise ValueError("invalid tier")
    if event_type not in ("all", *_EVENT_META):
        raise ValueError("invalid event_type")

    end = str(cn_today())
    start = (date.fromisoformat(end) - timedelta(days=max(1, min(days, 3650)))).isoformat()

    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        instruments = _load_instruments(conn)
        by_code = {str(x["code"]): x for x in instruments}
        by_stock: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_name["__all__"] = instruments
        for x in instruments:
            stock = str(x.get("stock_code") or "").strip()
            if stock:
                by_stock[stock].append(x)
            name = str(x.get("name") or "").strip()
            if name:
                by_name[name].append(x)

        items = _downward_actual_events(conn, start, end, by_code)
        items.extend(_announcement_events(conn, start, end, by_code, by_stock, by_name))
    finally:
        conn.close()

    # 未来生效的下修实际放最前；其余按事件日倒序，同一天按风险优先。
    items.sort(
        key=lambda x: (x["event_date"], -_TIER_ORDER.get(x["tier"], 9)),
        reverse=True,
    )
    all_stats = _stats(items)
    filtered = [
        x for x in items
        if (tier == "all" or x["tier"] == tier)
        and (event_type == "all" or x["event_type"] == event_type)
    ]
    return {
        "generated_at": datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "window": {"start": start, "end": end, "days": days},
        "count": len(filtered),
        "stats": all_stats,
        "tier": tier,
        "event_type": event_type,
        "items": filtered,
    }
