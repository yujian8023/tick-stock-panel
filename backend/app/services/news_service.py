"""消息/新闻聚合服务 — 零新增依赖。

端点的选择复刻自 akshare(akfamily/akshare, MIT) 中对公开站点的调用, 项目只取
自己需要的 HTTP 接口, 不引入 akshare 及其依赖(bs4/lxml/curl_cffi/mini-racer 等)。
这样镜像不增重, 目标站改版时也只需改本文件。

能力:
  flash_news()           市场快讯: 东财 7x24 / 财联社电报 / 新浪 7x24 / 同花顺直播
  stock_news(symbol)     个股新闻: 东财搜索(按代码)
  announcements(symbol)  个股公告: 东财公告

统一返回::

    {"items": [ {id, time, title, content, source, url, kind, level, symbols}, ... ],
     "sources": [ {"name", "ok", "count", "elapsed_ms", "error"}, ... ],
     "fetched_at": "YYYY-MM-DD HH:MM:SS"}

任一源失败只在该源的 sources 条目上记 error, 不影响其它源; 全部失败时 items 为空,
由前端走"暂无数据"提示, 不抛 500。
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)

_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
}
_TIMEOUT = 15.0
_TZ = timezone(timedelta(hours=8))

# 缓存 TTL(秒)。快讯刷新快, 个股新闻/公告变化慢, 分别设 30 / 60 / 300。
_TTL_FLASH = 30.0
_TTL_STOCK = 60.0
_TTL_ANN = 300.0

_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()

_TAG_RE = re.compile(r"<[^>]+>")


# ---------------------------------------------------------------- 工具


def _now_str() -> str:
    return datetime.now(_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _ts_to_str(ts) -> str:
    """秒级时间戳 -> 'YYYY-MM-DD HH:MM:SS' (北京时间)。"""
    try:
        return datetime.fromtimestamp(int(ts), _TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


def _clean(value) -> str:
    if value is None:
        return ""
    return html.unescape(_TAG_RE.sub("", str(value))).strip()


_CODE_RE = re.compile(r"(\d{6})")


def _code6(symbol: str) -> str:
    """从 002121.SZ / 600881.SH 里取 6 位代码。

    东财的个股新闻与公告接口只认 6 位代码: 传完整 symbol 时, 搜索会以
    "002121.SZ" 为关键词返回大量同后缀的其他标的稿件, 公告则直接空结果。
    """
    m = _CODE_RE.search(symbol or "")
    return m.group(1) if m else (symbol or "").strip()


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _item_id(source: str, when: str, title: str) -> str:
    raw = f"{source}|{when}|{title[:40]}".encode("utf-8")
    return hashlib.md5(raw).hexdigest()[:16]


def _cache_get(key: str, ttl: float) -> dict | None:
    with _cache_lock:
        hit = _cache.get(key)
    if not hit:
        return None
    saved_at, payload = hit
    if time.monotonic() - saved_at > ttl:
        return None
    return payload


def _cache_put(key: str, payload: dict) -> None:
    with _cache_lock:
        _cache[key] = (time.monotonic(), payload)
        # 简单防涨: 键值只含少量标的, 超过 200 条时清掉过期的
        if len(_cache) > 200:
            now = time.monotonic()
            for k, (ts, _) in list(_cache.items()):
                if now - ts > _TTL_ANN:
                    _cache.pop(k, None)


def _guard(fn, *args) -> tuple[list[dict], str, int]:
    """单源执行包装: 返回 (items, error, elapsed_ms), 异常不外抛。"""
    t0 = time.monotonic()
    try:
        items = fn(*args)
        return items, "", int((time.monotonic() - t0) * 1000)
    except Exception as exc:  # noqa: BLE001 - 单源失败必须降级
        logger.warning("news source %s failed: %s", getattr(fn, "__name__", "?"), exc)
        return [], f"{type(exc).__name__}: {exc}"[:120], int((time.monotonic() - t0) * 1000)


# ---------------------------------------------------------------- 快讯源


def _fetch_em_flash(limit: int) -> list[dict]:
    """东方财富 7x24 全球财经快讯(akshare: stock_news_global_em)。"""
    resp = requests.get(
        "https://np-weblist.eastmoney.com/comm/web/getFastNewsList",
        params={
            "client": "web",
            "biz": "web_724",
            "fastColumn": "102",
            "sortEnd": "",
            "pageSize": str(max(1, min(limit, 200))),
            "req_trace": str(int(time.time() * 1000)),
        },
        headers=_UA,
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    rows = ((resp.json() or {}).get("data") or {}).get("fastNewsList") or []
    out = []
    for row in rows:
        summary = _clean(row.get("summary"))
        title = _clean(row.get("title")) or _clip(summary, 40)
        if not title:
            continue
        code = _clean(row.get("code"))
        out.append(
            {
                "id": _item_id("东财7x24", _clean(row.get("showTime")), title),
                "time": _clean(row.get("showTime")),
                "title": title,
                "content": summary,
                "source": "东财7x24",
                "kind": "flash",
                "url": f"https://finance.eastmoney.com/a/{code}.html" if code else "",
                "level": "",
                "symbols": [],
            }
        )
    return out


def _fetch_cls_flash(limit: int) -> list[dict]:
    """财联社电报(akshare: stock_news_global_cls)。签名 = md5(sha1(urlencode(params)))。"""
    params = {
        "app": "CailianpressWeb",
        "category": "",
        "last_time": int(time.time()),
        "os": "web",
        "refresh_type": "1",
        "rn": str(max(1, min(limit, 50))),
        "sv": "8.4.6",
    }
    params["sign"] = hashlib.md5(
        hashlib.sha1(urlencode(params).encode("utf-8")).hexdigest().encode("utf-8")
    ).hexdigest()
    resp = requests.get(
        "https://www.cls.cn/v1/roll/get_roll_list",
        params=params,
        headers={**_UA, "Referer": "https://www.cls.cn/telegraph"},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    rows = ((resp.json() or {}).get("data") or {}).get("roll_data") or []
    out = []
    for row in rows:
        content = _clean(row.get("content"))
        # 财联社部分电报 title 为空, 必须用正文兜底, 否则列表出现空行
        title = _clean(row.get("title")) or _clip(content, 40)
        if not title:
            continue
        when = _ts_to_str(row.get("ctime"))
        symbols = []
        for s in row.get("stock_list") or []:
            if not isinstance(s, dict):
                continue
            code = _clean(s.get("stock_code") or s.get("symbol") or s.get("code"))
            name = _clean(s.get("short_name") or s.get("name"))
            symbols.append({"symbol": code, "name": name})
        out.append(
            {
                "id": _item_id("财联社", when, title),
                "time": when,
                "title": title,
                "content": content,
                "source": "财联社",
                "kind": "flash",
                "url": _clean(row.get("shareurl") or row.get("assocArticleUrl")),
                "level": _clean(row.get("level")),
                "symbols": symbols[:5],
            }
        )
    return out


def _fetch_sina_flash(limit: int) -> list[dict]:
    """新浪财经 7x24(akshare: stock_news_global_sina)。"""
    resp = requests.get(
        "https://zhibo.sina.com.cn/api/zhibo/feed",
        params={
            "page": "1",
            "page_size": str(max(1, min(limit, 100))),
            "zhibo_id": "152",
            "tag_id": "0",
            "dire": "f",
            "dpc": "1",
            "pagesize": str(max(1, min(limit, 100))),
            "type": "1",
        },
        headers=_UA,
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    rows = (((resp.json() or {}).get("result") or {}).get("data") or {}).get("feed", {}).get("list") or []
    out = []
    for row in rows:
        content = _clean(row.get("rich_text"))
        title = _clip(content, 40)
        if not title:
            continue
        out.append(
            {
                "id": _item_id("新浪7x24", _clean(row.get("create_time")), title),
                "time": _clean(row.get("create_time")),
                "title": title,
                "content": content,
                "source": "新浪7x24",
                "kind": "flash",
                "url": "https://finance.sina.com.cn/7x24/",
                "level": "",
                "symbols": [],
            }
        )
    return out


def _fetch_ths_flash(limit: int) -> list[dict]:
    """同花顺全球财经直播(akshare: stock_news_global_ths)。"""
    resp = requests.get(
        "https://news.10jqka.com.cn/tapp/news/push/stock",
        params={"page": "1", "tag": "", "track": "website"},
        headers={**_UA, "Referer": "https://news.10jqka.com.cn/realtimenews.html"},
        timeout=_TIMEOUT,
    )
    resp.raise_for_status()
    rows = ((resp.json() or {}).get("data") or {}).get("list") or []
    out = []
    for row in rows[: max(1, min(limit, 50))]:
        title = _clean(row.get("title"))
        if not title:
            continue
        out.append(
            {
                "id": _item_id("同花顺", _ts_to_str(row.get("rtime")), title),
                "time": _ts_to_str(row.get("rtime")),
                "title": title,
                "content": _clean(row.get("digest")),
                "source": "同花顺",
                "kind": "flash",
                "url": _clean(row.get("url")),
                "level": "",
                "symbols": [],
            }
        )
    return out


# ---------------------------------------------------------------- 个股维度


def stock_news(symbol: str, limit: int = 20) -> dict:
    """东财个股新闻(akshare: stock_news_em), 按 6 位代码搜索。"""
    symbol = _code6(symbol)
    key = f"stock:{symbol}:{limit}"
    hit = _cache_get(key, _TTL_STOCK)
    if hit:
        return hit

    def _fetch() -> list[dict]:
        inner = {
            "uid": "",
            "keyword": symbol,
            "type": ["cmsArticleWebOld"],
            "client": "web",
            "clientType": "web",
            "clientVersion": "curr",
            "param": {
                "cmsArticleWebOld": {
                    "searchScope": "default",
                    "sort": "default",
                    "pageIndex": 1,
                    "pageSize": max(1, min(limit, 100)),
                    "preTag": "",
                    "postTag": "",
                }
            },
        }
        cb = f"jQuery{int(time.time() * 1000)}"
        resp = requests.get(
            "https://search-api-web.eastmoney.com/search/jsonp",
            params={
                "cb": cb,
                "param": json.dumps(inner, ensure_ascii=False),
                "_": str(int(time.time() * 1000)),
            },
            headers={**_UA, "Referer": f"https://so.eastmoney.com/news/s?keyword={symbol}"},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        text = resp.text
        body = text[text.find("(") + 1 : text.rfind(")")] if "(" in text else text
        rows = ((json.loads(body) or {}).get("result") or {}).get("cmsArticleWebOld") or []
        out = []
        for row in rows:
            title = _clean(row.get("title"))
            if not title:
                continue
            out.append(
                {
                    "id": _item_id("东财个股", _clean(row.get("date")), title),
                    "time": _clean(row.get("date")),
                    "title": title,
                    "content": _clean(row.get("content")),
                    "source": _clean(row.get("mediaName")) or "东财个股",
                    "kind": "news",
                    "url": _clean(row.get("url")),
                    "level": "",
                    "symbols": [],
                }
            )
        return out

    items, err, ms = _guard(_fetch)
    payload = {
        "items": items,
        "sources": [
            {"name": "东财个股新闻", "ok": not err, "count": len(items), "elapsed_ms": ms, "error": err}
        ],
        "fetched_at": _now_str(),
    }
    if not err:
        _cache_put(key, payload)
    return payload


def announcements(symbol: str, limit: int = 20) -> dict:
    """东财个股公告(akshare: stock_notice_report / 个股公告接口)。"""
    full_symbol = (symbol or "").strip()
    symbol = _code6(full_symbol)
    key = f"ann:{symbol}:{limit}"
    hit = _cache_get(key, _TTL_ANN)
    if hit:
        return hit

    def _fetch() -> list[dict]:
        resp = requests.get(
            "https://np-anotice-stock.eastmoney.com/api/security/ann",
            params={
                "sr": -1,
                "page_size": max(1, min(limit, 100)),
                "page_index": 1,
                "ann_type": "A",
                "client_source": "web",
                "stock_list": symbol,
            },
            headers=_UA,
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        rows = ((resp.json() or {}).get("data") or {}).get("list") or []
        out = []
        for row in rows:
            title = _clean(row.get("title"))
            if not title:
                continue
            art = _clean(row.get("art_code"))
            names = [
                _clean(c.get("short_name"))
                for c in (row.get("codes") or [])
                if isinstance(c, dict)
            ]
            out.append(
                {
                    "id": _item_id("东财公告", _clean(row.get("notice_date")), title),
                    "time": _clean(row.get("notice_date"))[:19] or _clean(row.get("notice_date"))[:10],
                    "title": title,
                    "content": "、".join([n for n in names if n]) or "",
                    "source": "东财公告",
                    "kind": "announcement",
                    "url": (
                        f"https://data.eastmoney.com/notices/detail/{full_symbol or symbol}/{art}.html"
                        if art
                        else ""
                    ),
                    "level": "",
                    "symbols": [{"symbol": full_symbol or symbol, "name": names[0] if names else ""}],
                }
            )
        return out

    items, err, ms = _guard(_fetch)
    payload = {
        "items": items,
        "sources": [
            {"name": "东财公告", "ok": not err, "count": len(items), "elapsed_ms": ms, "error": err}
        ],
        "fetched_at": _now_str(),
    }
    if not err:
        _cache_put(key, payload)
    return payload


# ---------------------------------------------------------------- 快讯聚合

_FLASH_SOURCES = {
    "em": ("东财7x24", _fetch_em_flash),
    "cls": ("财联社", _fetch_cls_flash),
    "sina": ("新浪7x24", _fetch_sina_flash),
    "ths": ("同花顺", _fetch_ths_flash),
}


def flash_news(limit: int = 50, sources: list[str] | None = None) -> dict:
    """多源快讯合并。

    并发抓取(总耗时取最慢一源, 约 1~2s), 再按时间去重排序。跨源同一事件按
    标题前 30 字去重, 保留先遍历到的那条(源顺序 em > cls > sina > ths)。
    """
    limit = max(1, min(limit, 200))
    selected = sources or list(_FLASH_SOURCES)
    cache_key = f"flash:{limit}:{','.join(selected)}"
    hit = _cache_get(cache_key, _TTL_FLASH)
    if hit:
        return hit

    results: dict[str, tuple[list[dict], str, int]] = {}

    def _run(code: str) -> None:
        results[code] = _guard(_FLASH_SOURCES[code][1], limit)

    threads = [
        threading.Thread(target=_run, args=(code,), daemon=True)
        for code in selected
        if code in _FLASH_SOURCES
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=_TIMEOUT + 5)

    merged: list[dict] = []
    status: list[dict] = []
    for code in selected:
        if code not in _FLASH_SOURCES:
            continue
        label = _FLASH_SOURCES[code][0]
        items, err, ms = results.get(code, ([], "timeout", -1))
        status.append(
            {"name": label, "ok": not err, "count": len(items), "elapsed_ms": ms, "error": err}
        )
        merged.extend(items)

    seen: set[str] = set()
    deduped = []
    for it in merged:
        key = re.sub(r"\s+", "", it["title"])[:30] or it["content"][:30]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(it)
    deduped.sort(key=lambda x: x["time"], reverse=True)

    payload = {
        "items": deduped[:limit],
        "sources": status,
        "fetched_at": _now_str(),
    }
    if any(s["ok"] for s in status):
        _cache_put(cache_key, payload)
    return payload
