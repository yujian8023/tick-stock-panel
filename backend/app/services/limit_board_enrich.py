"""连板梯队 · 封板质量补数 (fuyao 特色数据)。

不落盘、不建表: 请求时按 as_of 拉当日涨停池 + 炸板池各一页 (size=200),
按 symbol 合并为封单额/峰值封单/首封时间/开板次数/涨停原因。

设计约束:
- 60s 进程内 TTL 缓存, 避免页面刷新与多用户并发打满上游;
- 上游超时 3s, 失败返回空 dict, 由 API 侧把字段置 null (页面不降级);
- 只在 direction=up 时调用; 跌停方向暂无对应补数。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone

logger = logging.getLogger(__name__)

_SH_TZ = timezone(timedelta(hours=8))
_TTL_S = 60.0
_TIMEOUT_S = 3.0


def _to_float(v) -> float | None:
    try:
        if v is None:
            return None
        f = float(v)
        return f if f == f else None  # NaN → None
    except (TypeError, ValueError):
        return None


def _to_int(v) -> int | None:
    try:
        if v is None:
            return None
        return int(v)
    except (TypeError, ValueError):
        return None


def _date_ms(as_of: date) -> int:
    """交易日北京时间零点的 epoch ms。"""
    return int(datetime(as_of.year, as_of.month, as_of.day, tzinfo=_SH_TZ).timestamp() * 1000)


class LimitBoardEnrich:
    """涨停/炸板池补数, 进程级 TTL 缓存。线程安全。"""

    def __init__(self, ttl_s: float = _TTL_S, timeout_s: float = _TIMEOUT_S) -> None:
        self._ttl = ttl_s
        self._timeout = timeout_s
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict[str, dict]]] = {}

    def get(self, as_of: date) -> dict[str, dict]:
        """返回 {symbol: 封板字段}。任何失败都返回空 dict, 调用方按 null 处理。"""
        key = as_of.isoformat()
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < self._ttl:
                return hit[1]
            rows = self._fetch(as_of)
            # 失败也写缓存, 避免上游故障时每次刷新都打一遍 (等 TTL 再试)
            self._cache[key] = (now, rows)
            if len(self._cache) > 64:
                oldest = sorted(self._cache.items(), key=lambda kv: kv[1][0])[:32]
                for k, _ in oldest:
                    self._cache.pop(k, None)
            return rows

    def _fetch(self, as_of: date) -> dict[str, dict]:
        from app.plugins.fuyao.client import FuyaoClient, FuyaoError
        from app.plugins.fuyao.provider import get_api_key

        api_key = ""
        try:
            api_key = get_api_key()
        except Exception as e:  # noqa: BLE001
            logger.warning("limit_board_enrich: 读取 fuyao key 失败 %s", e)
        if not api_key:
            return {}

        client = None
        try:
            client = FuyaoClient(api_key=api_key, timeout=self._timeout)
            ms = _date_ms(as_of)
            up = (client.limit_up_pool(ms, size=200).get("item") or [])
            br = (client.limit_break_pool(ms, size=200).get("item") or [])
        except FuyaoError as e:
            logger.warning("limit_board_enrich: %s 拉取失败 %s", as_of, e)
            return {}
        except Exception as e:  # noqa: BLE001
            logger.warning("limit_board_enrich: %s 未预期失败 %s", as_of, e)
            return {}
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:  # noqa: BLE001
                    pass

        out: dict[str, dict] = {}
        for r in up:
            sym = r.get("thscode")
            if not sym:
                continue
            out[sym] = {
                "fuyao_pool": "limit_up",
                "seal_money": _to_float(r.get("seal_money")),
                "max_seal_money": _to_float(r.get("max_seal_money")),
                "first_seal": r.get("limit_up_time") or None,
                "last_seal": None,
                "open_times": _to_int(r.get("open_times")),
                "limit_reason": r.get("limit_up_reason") or None,
            }
        for r in br:
            sym = r.get("thscode")
            if not sym:
                continue
            # 炸板股没有封单额; 只补时点与开板次数
            out[sym] = {
                "fuyao_pool": "limit_break",
                "seal_money": None,
                "max_seal_money": None,
                "first_seal": r.get("first_seal_time") or None,
                "last_seal": r.get("last_seal_time") or None,
                "open_times": _to_int(r.get("open_times")),
                "limit_reason": None,
            }
        return out
