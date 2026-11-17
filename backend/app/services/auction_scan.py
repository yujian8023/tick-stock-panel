"""全市场竞价扫描 — 9:25 竞价终态后自动采集, 按日落盘。

口径（可计算可验证）:
- 高开% = (open_price - prev_close) / prev_close * 100
- 竞价强度% = 竞价成交量(快照 volume, 股) / 昨日全天成交量(kline_daily 上一交易日 volume, 手*100) * 100
  含义: 集合竞价撮合量已达昨日全天成交的多少, 视为竞价爆量。
- 排除 ST / *ST / 退市警示; 其余条件由「竞价异动策略」决定(见 auction_strategy)。

策略化(2026-11 新增):
- 落盘时同时保存当日全市场竞价快照池(pool), 读取时可按任意策略重算,
  用户切换策略不必等下一个交易日重新采集。
- pool 缺失的历史日(策略上线前落盘)只能返回当时的默认策略结果, 标记 recomputed=false。

数据源: fuyao 全市场快照（snapshot_all, 实测 ~5580 只约 2 秒）。
落盘: data/auction_scan/YYYY-MM-DD.json（共享市场数据, 非租户私有, 从采集启用日起积累）。
调度: daily_pipeline 工作日 09:26, misfire 180s（超窗自动跳过本日, 避免分子混入连续竞价量）。
"""

from __future__ import annotations

import json
import logging
import math
from datetime import date as date_cls
from datetime import datetime
from pathlib import Path

from app.services import auction_strategy

logger = logging.getLogger(__name__)

_SCAN_DIRNAME = "auction_scan"

# 口径阈值(仅作为策略默认值的兜底, 实际以 rules 为准)
GAP_PCT_MIN = 5.0        # 高开 ≥ 5%
INTENSITY_PCT_MIN = 15.0  # 竞价强度 ≥ 15% (竞价量占昨日全天量)
TOP_N = 60               # 按竞价强度降序截取

# 窗口: 竞价终态(9:25)后采集, 9:31 前必须完成（之后 volume 混入连续竞价, 口径失效）
_WINDOW_START = "09:25:00"
_WINDOW_END = "09:31:00"


def _scan_dir(data_dir: Path) -> Path:
    return data_dir / _SCAN_DIRNAME


def _scan_path(data_dir: Path, d: date_cls) -> Path:
    return _scan_dir(data_dir) / f"{d.isoformat()}.json"


def _in_window(now: datetime | None = None) -> bool:
    """当前是否处于竞价采集窗口 (交易日 9:25~9:31)。"""
    now = now or datetime.now()
    return _WINDOW_START <= now.strftime("%H:%M:%S") < _WINDOW_END


# ================================================================
# 上下文加载
# ================================================================

def _load_prev_day_volume(repo, today: date_cls) -> dict[str, float]:
    """上一交易日全天成交量(手), 按 symbol 索引。当日数据尚未落盘(盘前), 天然不含当天。"""
    sql = """
        SELECT symbol, volume FROM (
            SELECT symbol, date, volume,
                   row_number() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn
            FROM kline_daily
            WHERE date < ?
        ) WHERE rn = 1
    """
    rows = repo.execute_all(sql, [today.isoformat()])
    return {r[0]: float(r[1]) for r in rows if r[1] is not None and float(r[1]) > 0}


def _load_names(repo, data_dir: Path) -> dict[str, str]:
    """维表 symbol → 名称, 用于排除 ST / 退市警示。"""
    try:
        inst_dir = data_dir / "instruments"
        if not inst_dir.exists():
            return {}
        sql = """
            SELECT symbol, name FROM read_parquet(?, union_by_name=true)
        """
        rows = repo.execute_all(sql, [str(inst_dir / "**" / "*.parquet")])
        return {r[0]: r[1] for r in rows if r[0] and r[1]}
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_scan: 读维表失败, ST 排除降级为跳过: %s", e)
        return {}


# 名称兜底: 本地维表由 TickFlow instruments 生成, 免费版权限只覆盖部分标的(实测 2469/5583),
# 导致扫描结果大量只剩代码。这里用东财免费列表接口补齐全市场名称, 按自然日缓存。
_EM_LIST_URL = (
    "https://push2.eastmoney.com/api/qt/clist/get"
    "?pn={pn}&pz=1000&po=1&np=1&fltt=2&invt=2&fid=f12"
    "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048&fields=f12,f14"
)
_EM_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}


def _em_symbol(code: str) -> str:
    """东财 6 位代码 → symbol(带交易所后缀)。"""
    c = str(code or "").strip()
    if not c:
        return ""
    if c.startswith(("6", "5")):
        return f"{c}.SH"
    if c.startswith(("8", "4", "9")):
        return f"{c}.BJ"
    return f"{c}.SZ"


def _load_names_em(data_dir: Path) -> dict[str, str]:
    """全市场名称 symbol → name, 东财免费接口, 当日缓存(data/cache/em_names.json)。"""
    cache = Path(data_dir) / "cache" / "em_names.json"
    today = datetime.now().date().isoformat()
    try:
        if cache.exists():
            cached = json.loads(cache.read_text(encoding="utf-8"))
            if cached.get("date") == today and cached.get("names"):
                return dict(cached["names"])
    except Exception:  # noqa: BLE001
        pass
    names: dict[str, str] = {}
    try:
        import time as _time
        import urllib.request

        pn = 1
        while pn <= 70:
            req = urllib.request.Request(_EM_LIST_URL.format(pn=pn), headers=_EM_HEADERS)
            raw = urllib.request.urlopen(req, timeout=10).read().decode("utf-8")
            data = json.loads(raw).get("data") or {}
            rows = data.get("diff") or []
            if not rows:
                break
            total = int(data.get("total") or 0)
            for r in rows:
                sym = _em_symbol(r.get("f12"))
                nm = str(r.get("f14") or "").strip()
                if sym and nm and nm != "-":
                    names[sym] = nm
            # 东财每页固定上限 100 条(实测 pz 不生效), 只能按 total 翻页
            if total and len(names) >= total:
                break
            pn += 1
            _time.sleep(0.08)
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_scan: 东财名称列表拉取失败, 仅用本地维表: %s", e)
        return {}
    if names:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(
                json.dumps({"date": today, "names": names}, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("auction_scan: 名称缓存写入失败: %s", e)
    return names


def board_of(symbol: str) -> str:
    """板块: main 主板 / star 科创板 / gem 创业板 / bj 北交所。"""
    code = (symbol or "").split(".")[0]
    if (symbol or "").endswith(".BJ") or code.startswith(("8", "4", "92")):
        return "bj"
    if code.startswith(("300", "301")):
        return "gem"
    if code.startswith(("688", "689")):
        return "star"
    return "main"


def _limit_ratio(symbol: str) -> float:
    """当日涨停幅度(近似; 主板 ST 的 5% 由 exclude_st 预先排除)。"""
    return {"main": 0.10, "gem": 0.20, "star": 0.20, "bj": 0.30}[board_of(symbol)]


def _is_limit_up(symbol: str, prev_close: float, close: float) -> bool:
    """收盘涨停判断: 收盘价达到按板块规则算出的涨停价(四舍五入到分)。"""
    if prev_close <= 0 or close <= 0:
        return False
    limit_price = math.floor(prev_close * (1.0 + _limit_ratio(symbol)) * 100 + 0.5) / 100
    return close >= limit_price - 0.011


def _load_prev_closes(repo, ref_date: date_cls, days: int) -> dict[str, list[float]]:
    """ref_date 之前最近 days 个交易日的收盘价, 按 symbol 索引(0=昨日, 1=前日, ...)。"""
    sql = """
        SELECT symbol, rn, close FROM (
            SELECT symbol, close,
                   row_number() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn
            FROM kline_daily
            WHERE date < ?
        ) WHERE rn <= ?
    """
    rows = repo.execute_all(sql, [ref_date.isoformat(), days])
    out: dict[str, list[float]] = {}
    for sym, rn, close in rows:
        if close is None:
            continue
        bucket = out.setdefault(sym, [])
        idx = int(rn) - 1
        while len(bucket) <= idx:
            bucket.append(float("nan"))
        bucket[idx] = float(close)
    return out


def _load_presence(repo, ref_date: date_cls, days: int) -> dict[str, int]:
    """最近 days 个交易日里每个标的出现的天数, 用于「上市交易日数」近似判断。"""
    day_rows = repo.execute_all(
        "SELECT DISTINCT date FROM kline_daily WHERE date < ? ORDER BY date DESC LIMIT ?",
        [ref_date.isoformat(), days],
    )
    days_list = [str(r[0]) for r in day_rows]
    if not days_list:
        return {}
    marks = ",".join("?" for _ in days_list)
    sql = f"SELECT symbol, COUNT(*) FROM kline_daily WHERE date IN ({marks}) GROUP BY symbol"
    rows = repo.execute_all(sql, days_list)
    return {r[0]: int(r[1]) for r in rows if r[0]}


def _load_instrument_meta(data_dir: Path) -> dict[str, dict]:
    """维表: symbol → {name, listing_date}。"""
    p = Path(data_dir) / "instruments" / "instruments.parquet"
    if not p.exists():
        return {}
    try:
        import polars as pl

        cols = ["symbol", "name"]
        df = pl.read_parquet(p)
        if "listing_date" in df.columns:
            cols.append("listing_date")
        out: dict[str, dict] = {}
        for row in df.select(cols).iter_rows(named=True):
            sym = str(row.get("symbol") or "")
            if not sym:
                continue
            out[sym] = {
                "name": str(row.get("name") or ""),
                "listing_date": str(row.get("listing_date") or ""),
            }
        return out
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_scan: 读维表(名称/上市日)失败: %s", e)
        return {}


def _build_context(repo, data_dir: Path, ref_date: date_cls, rules: dict) -> dict:
    """按规则需要加载上下文(只查用得到的, 避免每次都扫全量日K)。"""
    need_limit = bool(rules.get("prev_day_limit_up") or rules.get("prev_day_first_board"))
    min_days = rules.get("min_listed_days")
    ctx: dict = {
        "meta": _load_instrument_meta(data_dir),
        "names": {},
        "closes": _load_prev_closes(repo, ref_date, 3 if need_limit else 1),
        "presence": _load_presence(repo, ref_date, int(min_days) + 1) if min_days else {},
    }
    # 名称优先取维表; 维表缺失时用旧 SQL 兜底, 仍缺的再用东财全市场列表补
    ctx["names"] = {s: m["name"] for s, m in ctx["meta"].items() if m.get("name")}
    if not ctx["names"]:
        ctx["names"] = _load_names(repo, data_dir)
    for sym, nm in _load_names_em(data_dir).items():
        ctx["names"].setdefault(sym, nm)
    return ctx


# ================================================================
# 策略过滤
# ================================================================

def _apply_rules(pool: list[dict], ctx: dict, rules: dict) -> list[dict]:
    """竞价快照池 → 按策略命中的列表(带 high-open / 强度 / 名称)。"""
    gap_min = float(rules.get("gap_pct_min", GAP_PCT_MIN))
    int_min = float(rules.get("intensity_pct_min", INTENSITY_PCT_MIN))
    int_max = rules.get("intensity_pct_max")
    int_max = float(int_max) if int_max is not None else None
    exclude_st = bool(rules.get("exclude_st", True))
    min_days = rules.get("min_listed_days")
    boards = set(rules.get("boards") or [])
    want_limit_up = bool(rules.get("prev_day_limit_up"))
    want_first_board = bool(rules.get("prev_day_first_board"))
    top_n = int(rules.get("top_n", TOP_N))

    names = ctx.get("names") or {}
    closes = ctx.get("closes") or {}
    presence = ctx.get("presence") or {}

    hits: list[dict] = []
    for p in pool:
        sym = p.get("symbol")
        if not sym:
            continue
        open_px = p.get("open")
        prev_px = p.get("prev_close")
        vol = p.get("volume")
        if open_px is None or prev_px in (None, 0) or vol is None:
            continue

        gap_pct = (float(open_px) - float(prev_px)) / float(prev_px) * 100.0
        if gap_pct < gap_min:
            continue

        y_vol = p.get("prev_volume")
        if not y_vol or float(y_vol) <= 0:
            continue
        intensity_pct = float(vol) / (float(y_vol) * 100.0) * 100.0
        if intensity_pct < int_min or (int_max is not None and intensity_pct > int_max):
            continue

        name = names.get(sym) or ""
        if exclude_st and name and ("ST" in name.upper() or "退" in name):
            continue

        if boards and board_of(sym) not in boards:
            continue

        if min_days:
            if presence.get(sym, 0) < int(min_days) + 1:
                continue

        if want_limit_up or want_first_board:
            seq = closes.get(sym) or []
            if len(seq) < 2:
                continue
            if not _is_limit_up(sym, seq[1], seq[0]):
                continue
            if want_first_board:
                if len(seq) < 3 or not seq[2] or math.isnan(seq[2]):
                    continue
                if _is_limit_up(sym, seq[2], seq[1]):
                    continue  # 前日也涨停 → 不是首板

        hits.append({
            "symbol": sym,
            "name": name or sym,
            "open": round(float(open_px), 3),
            "prev_close": round(float(prev_px), 3),
            "gap_pct": round(gap_pct, 2),
            "intensity_pct": round(intensity_pct, 1),
            "volume_hands": int(float(vol) / 100.0),
            "board": board_of(sym),
        })

    hits.sort(key=lambda x: x["intensity_pct"], reverse=True)
    return hits[:top_n]


def _rules_of(strategy: dict | None) -> tuple[dict, dict]:
    """策略 → (rules, 元信息)。缺省用系统内置。"""
    if strategy:
        return strategy.get("rules") or auction_strategy.BUILTIN_RULES, {
            "id": strategy.get("id"),
            "name": strategy.get("name"),
            "is_system": bool(strategy.get("is_system")),
        }
    builtin = auction_strategy.builtin_strategy()
    return builtin["rules"], {
        "id": builtin.get("id"),
        "name": builtin.get("name"),
        "is_system": True,
    }


# ================================================================
# 采集 / 落盘
# ================================================================

def run_auction_scan(
    repo,
    capset,
    *,
    force: bool = False,
    strategy: dict | None = None,
) -> dict:
    """执行一次全市场竞价扫描并落盘。

    force=True 绕过时间窗（管理员手动补扫 / 测试用）; 仍要求 fuyao 可用。
    落盘同时保存快照池(pool), 之后任何策略都能在读取时重算。
    """
    data_dir = Path(repo.store.data_dir)
    today = date_cls.today()
    rules, meta = _rules_of(strategy)

    if not force and not _in_window():
        return {
            "state": "window_closed",
            "date": today.isoformat(),
            "count": 0,
            "items": [],
            "message": f"不在竞价采集窗口 ({_WINDOW_START}~{_WINDOW_END}), 已跳过本日",
        }

    # 数据源可用性: fuyao 快照 (与短线风向标同源)
    from app.plugins.fuyao.provider import FuyaoProvider

    try:
        provider = FuyaoProvider()
        client = provider._get_client()
        rows, _server_ts = client.snapshot_all()
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_scan: fuyao 全市场快照失败: %s", e)
        return {
            "state": "source_unavailable",
            "date": today.isoformat(),
            "count": 0,
            "items": [],
            "message": "竞价数据源(fuyao)不可用",
        }

    prev_vol = _load_prev_day_volume(repo, today)

    # 快照池: 只要基础字段齐全就留, 供任意策略重算
    pool: list[dict] = []
    for r in rows:
        thscode = r.get("thscode")
        open_px = r.get("open_price")
        prev_px = r.get("prev_price")
        vol = r.get("volume")
        if not thscode or open_px is None or prev_px in (None, 0) or vol is None:
            continue
        pool.append({
            "symbol": thscode,
            "open": round(float(open_px), 3),
            "prev_close": round(float(prev_px), 3),
            "volume": int(float(vol)),
            "prev_volume": int(prev_vol.get(thscode, 0) or 0),
        })

    # 数据源就绪校验: 集合竞价撮合前, 快照 volume 可能仍是昨日成交量(恰好等于昨量×100),
    # 此时算出的强度恒为 100%, 落盘即产出一份"所有高开股都命中"的假数据。
    suspect = sum(
        1
        for p in pool
        if p["prev_volume"] and p["volume"] == p["prev_volume"] * 100
    )
    if pool and suspect / len(pool) > 0.3:
        logger.warning(
            "auction_scan: %s 快照未进入竞价态(%.1f%% 标的 volume=昨量×100), 放弃落盘",
            today,
            suspect / len(pool) * 100,
        )
        return {
            "state": "source_not_ready",
            "date": today.isoformat(),
            "count": 0,
            "items": [],
            "message": "快照未进入竞价态(成交量仍为昨日量), 本日不落盘, 请 9:26 后重试",
        }

    ctx = _build_context(repo, data_dir, today, rules)
    hits = _apply_rules(pool, ctx, rules)

    # 命中集二次校验: 真实竞价强度恰好等于 100.0% 几乎不可能, 若过半命中都是 100%
    # 说明这些标的快照 volume 取的仍是昨日量(未参与撮合), 结果为假命中。
    exact100 = sum(1 for h in hits if abs(float(h["intensity_pct"]) - 100.0) < 0.01)
    if hits and exact100 / len(hits) > 0.5:
        logger.warning(
            "auction_scan: %s 命中集 %d/%d 强度恰为 100%%, 判定快照未就绪, 放弃落盘",
            today,
            exact100,
            len(hits),
        )
        return {
            "state": "source_not_ready",
            "date": today.isoformat(),
            "count": 0,
            "items": [],
            "message": "命中集强度全部为 100%(快照成交量仍为昨日量), 本日不落盘, 请 9:26 后重试",
        }
    missing_names = sum(1 for h in hits if h["name"] == h["symbol"])
    if missing_names:
        logger.warning(
            "auction_scan: %d 只标的维表暂无名称, 落盘以代码占位(展示时会用最新维表回填)",
            missing_names,
        )

    payload = {
        "date": today.isoformat(),
        "state": "ok",
        "count": len(hits),
        "scanned": len(rows),
        "strategy": meta,
        "rules": rules,
        "items": hits,
        "pool": pool,
        # 采集时点与窗口标记: 窗口外(force 重扫)快照 volume 已含连续竞价, 强度口径失效
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "out_of_window": not _in_window(),
    }
    out = _scan_path(data_dir, today)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(out)
    logger.info(
        "auction_scan: %s 命中 %d 只 (扫描 %d, 策略=%s)",
        today, len(hits), len(rows), meta.get("name"),
    )
    return payload


# ================================================================
# 读取 / 按策略重算
# ================================================================

def _instrument_names(data_dir: Path) -> dict[str, str]:
    """当前维表的 symbol -> name, 用于回填历史落盘里缺失的名称。"""
    p = Path(data_dir) / "instruments" / "instruments.parquet"
    if not p.exists():
        return {}
    try:
        import polars as pl

        df = pl.read_parquet(p, columns=["symbol", "name"])
        return {
            str(s): str(n)
            for s, n in zip(df["symbol"].to_list(), df["name"].to_list())
            if s and n
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("auction_scan: 名称回填读维表失败: %s", e)
        return {}


def _with_names(data: dict, data_dir: Path) -> dict:
    """展示前用当前维表回填缺失/占位的名称。

    扫描落盘时维表可能还没收录当日新增或改名的标的, 当时只能把代码写进 name,
    前端就会显示成「代码 代码」。读取时用最新维表补一次, 历史数据也能正确展示。
    """
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return data
    need = [
        it
        for it in items
        if isinstance(it, dict)
        and it.get("symbol")
        and (not it.get("name") or it.get("name") == it.get("symbol"))
    ]
    if not need:
        return data
    names = _instrument_names(data_dir)
    for it in need:
        n = names.get(it["symbol"])
        if n:
            it["name"] = n
    # 维表受数据源权限限制覆盖不全(仅 2469/5583 只), 仍缺名的再走东财全市场兜底;
    # 该兜底按自然日缓存, 已拉过则命中缓存、无网络开销。
    rest = [it for it in need if it.get("name") == it.get("symbol")]
    if rest:
        em = _load_names_em(data_dir)
        for it in rest:
            n = em.get(it["symbol"])
            if n:
                it["name"] = n
    return data


def _read_scan(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def get_scan(data_dir: Path, target: date_cls | None = None) -> dict:
    """读取指定日期（缺省最近一次）的扫描结果（落盘时的策略口径）。"""
    scan_root = _scan_dir(data_dir)
    if target is not None:
        path = _scan_path(data_dir, target)
        data = _read_scan(path)
        if data is None:
            return {"state": "no_data", "date": target.isoformat(), "count": 0, "items": []}
        return _with_names(data, data_dir)
    if not scan_root.exists():
        return {"state": "no_data", "count": 0, "items": []}
    files = sorted(scan_root.glob("*.json"), reverse=True)
    for f in files:
        data = _read_scan(f)
        if data is not None:
            return _with_names(data, data_dir)
    return {"state": "no_data", "count": 0, "items": []}


def get_scan_with_strategy(repo, data_dir: Path, target: date_cls | None, strategy: dict | None) -> dict:
    """按指定策略返回扫描结果: 有快照池则即时重算, 否则退回落盘结果并标记。"""
    data = get_scan(data_dir, target)
    if data.get("state") == "no_data":
        return data

    rules, meta = _rules_of(strategy)
    data["strategy"] = meta
    data["rules"] = rules

    if data.get("out_of_window"):
        data["note"] = (
            f"该日数据为收盘后强制重扫（{data.get('captured_at') or '未知时点'}）："
            "快照成交量为全天累计量，竞价强度口径失效，结果仅作参考，请以 9:26 自动采集为准"
        )

    pool = data.get("pool")
    if not isinstance(pool, list) or not pool:
        data["recomputed"] = False
        data["note"] = "该日未保存竞价快照池(策略功能上线前采集), 仅能展示默认策略结果"
        return _with_names(data, data_dir)

    try:
        ref = date_cls.fromisoformat(str(data.get("date")))
    except ValueError:
        data["recomputed"] = False
        return _with_names(data, data_dir)

    ctx = _build_context(repo, data_dir, ref, rules)
    hits = _apply_rules(pool, ctx, rules)
    missing_names = sum(1 for h in hits if h["name"] == h["symbol"])
    if missing_names:
        logger.warning("auction_scan: 重算后 %d 只标的名称缺失, 展示时会回填", missing_names)

    data["items"] = hits
    data["count"] = len(hits)
    data["recomputed"] = True
    return _with_names(data, data_dir)
