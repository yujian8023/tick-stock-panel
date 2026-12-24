"""退市监控：全市场风险快照与查询。

设计口径见 ``docs/delist-monitor-plan.md``。这里只做可量化预筛：
交易类（面值/市值/成交量）+ 财务类（年报组合/净资产），不判定规范类、
重大违法类，也不替代交易所公告。

数据全部来自本地 parquet：
- ``instruments/instruments.parquet``
- ``kline_daily/date=*/part.parquet``
- ``financials/income|balance_sheet|shares/part.parquet``
- ``universe_delisted.parquet``
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import polars as pl

from app.services.financial_sync import get_financial_df

logger = logging.getLogger(__name__)

SNAPSHOT_VERSION = "v3"

_REASON_DESC = {
    "face_value": "连续 20 个交易日收盘价低于 1 元",
    "market_cap": "连续 20 个交易日总市值低于交易所红线",
    "financial": "净利润/营收/净资产或审计意见触及财务类退市",
    "major_violation": "欺诈发行或重大信息披露违法强制退市",
    "compliance": "未按期披露年报或规范类整改未完成",
    "merger": "吸收合并、重组或换股导致终止上市",
    "active": "股东大会决议等主动终止上市",
    "other": "公告未给出可识别原因",
}
SNAPSHOT_FILE = "snapshot.parquet"
META_FILE = "meta.json"

MAIN_SH = ("600", "601", "603", "605")
MAIN_SZ = ("000", "001", "002", "003")
GEM = ("300", "301", "302")
STAR = ("688", "689")
BEIJING = ("43", "83", "87", "88", "92")

RISK_LABELS = {
    "triggered": "已触发",
    "high": "高危",
    "watch": "预警",
    "observe": "观察",
    "none": "正常",
}
RISK_RANK = {"triggered": 4, "high": 3, "watch": 2, "observe": 1, "none": 0}

GLOBAL_GAPS = [
    "扣非净利润未接入，财务组合用利润总额/净利润/归母净利润三者孰低代替",
    "内控审计意见未接入，F05 暂不判定",
    "股东人数未接入，T04 停用",
    "上市标准未接入，科创板第五套/研发型豁免只能按上市年份标“待核”",
    "A+B 公司总市值按 A 股收盘价 × 总股本近似",
    "退市整理期按证券简称末尾“退”识别，未接交易所整理期公告",
]


def _fmt_money(v) -> str:
    if v is None:
        return "—"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return str(v)
    a = abs(n)
    if a >= 1e8:
        return f"{n / 1e8:.2f}亿"
    if a >= 1e4:
        return f"{n / 1e4:.0f}万"
    return f"{n:.0f}"


def _f01_note(row: dict) -> str:
    """F01 说明：只有解析到扣除后营收时才展示，避免出现“扣除后 —”。"""
    parts = [f"营业收入 {_fmt_money(row.get('revenue_fy'))}"]
    deducted = row.get("revenue_fy_deducted")
    if deducted is not None:
        parts.append(f"扣除后 {_fmt_money(deducted)}")
        deduction = row.get("deduction_fy")
        if deduction is not None:
            parts.append(f"扣除项 {_fmt_money(deduction)}")
    parts.append(f"净利润 {_fmt_money(row.get('np_fy'))}")
    return "，".join(parts)


def _s(v) -> str:
    return "" if v is None else str(v)[:10]


def board_of(symbol: str) -> str:
    """返回 main / gem / star / bj。调用方先用 is_a_share 过滤。"""
    code = symbol.split(".")[0]
    if symbol.endswith(".BJ") or code.startswith(BEIJING):
        return "bj"
    if code.startswith(GEM):
        return "gem"
    if code.startswith(STAR):
        return "star"
    return "main"


def is_a_share(symbol: str) -> bool:
    """只保留 A 股/北交所代码域，剔除 B 股（200/900/201）与老三板（400）。"""
    code = symbol.split(".")[0]
    if len(code) != 6 or not code.isdigit():
        return False
    return code.startswith(MAIN_SH + MAIN_SZ + GEM + STAR + BEIJING)


def price_limit_days(board: str) -> int:
    return 60 if board == "bj" else 20


def price_limit_pct(board: str, st: bool) -> float:
    """当日涨停幅度：主板 ST 5%，主板 10%，创业板/科创板 20%，北交所 30%。"""
    if board == "bj":
        return 0.30
    if board in ("gem", "star"):
        return 0.20
    return 0.05 if st else 0.10


def max_close_after_limit_ups(close: float, days: int, pct: float) -> float:
    """按每日涨停价（分位四舍五入）测算 days 个交易日后的最高收盘价。"""
    price = Decimal(str(close))
    step = Decimal(1) + Decimal(str(pct))
    for _ in range(max(0, days)):
        price = (price * step).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float(price)


def mv_line(board: str) -> float:
    return 3e8 if board in ("bj", "gem", "star") else 5e8


def revenue_line(board: str) -> float | None:
    if board == "bj":
        return None  # 北交所财务类首版不启用
    return 1e8 if board in ("gem", "star") else 3e8


def _num(v) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def _min_num(*vals) -> float | None:
    xs = [x for x in (_num(v) for v in vals) if x is not None]
    return min(xs) if xs else None


def _streak(values: list[float], threshold: float) -> int:
    """从最新往前数连续低于阈值的交易日数。"""
    n = 0
    for v in reversed(values):
        if v is not None and v < threshold:
            n += 1
        else:
            break
    return n


def _veto_exempt(board: str, listing_date: str | None, fy_year: int | None) -> bool:
    """科创板研发型/第五套标准：上市第 4 个完整会计年度起才适用财务组合。

    数据里没有上市标准，先按“科创板 + 上市未满 4 个完整会计年度”保守标待核。
    """
    if board != "star" or not listing_date or not fy_year:
        return False
    try:
        listed = int(str(listing_date)[:4])
    except (TypeError, ValueError):
        return False
    return (fy_year - listed) < 4


def _load_instruments(data_dir: Path) -> pl.DataFrame:
    path = data_dir / "instruments" / "instruments.parquet"
    if not path.exists():
        return pl.DataFrame()
    try:
        df = pl.read_parquet(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 instruments 失败: %s", exc)
        return pl.DataFrame()
    if "type" in df.columns:
        df = df.filter(pl.col("type") == "stock")
    df = df.filter(pl.col("symbol").map_elements(is_a_share, return_dtype=pl.Boolean))
    keep = [c for c in ("symbol", "name", "code", "exchange", "listing_date", "total_shares") if c in df.columns]
    return df.select(keep)


def _load_kline_window(data_dir: Path, days: int = 130) -> tuple[pl.DataFrame, str]:
    files = sorted(
        (data_dir / "kline_daily").glob("date=*/part.parquet"),
        key=lambda p: p.parent.name,
    )
    if not files:
        return pl.DataFrame(), ""
    files = files[-days:]
    frames: list[pl.DataFrame] = []
    for f in files:
        try:
            df = pl.read_parquet(f, columns=["symbol", "date", "close", "volume", "amount"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取日线失败 %s: %s", f, exc)
            continue
        df = df.with_columns(
            pl.col("date").cast(pl.Utf8),
            pl.col("close").cast(pl.Float64),
            pl.col("volume").cast(pl.Float64),
            pl.col("amount").cast(pl.Float64),
        )
        frames.append(df)
    if not frames:
        return pl.DataFrame(), ""
    hist = pl.concat(frames, how="vertical_relaxed")
    latest = hist["date"].max()
    return hist, str(latest)


def _shares_fallback(data_dir: Path) -> dict[str, float]:
    df = get_financial_df(data_dir, "shares")
    if df.is_empty() or "total_shares" not in df.columns:
        return {}
    df = df.with_columns(pl.col("period_end").cast(pl.Utf8).alias("pe"))
    df = df.sort("pe").group_by("symbol").agg(pl.col("total_shares").last())
    out: dict[str, float] = {}
    for sym, shares in df.iter_rows():
        v = _num(shares)
        if v and v > 0:
            out[str(sym)] = v
    return out


def _latest_symbols(data_dir: Path) -> set[str]:
    """最新交易日有行情的代码；用于识别退市清单里的误记（仍在正常交易）。"""
    hist, as_of = _load_kline_window(data_dir, days=5)
    if hist.is_empty() or not as_of:
        return set()
    return set(hist.filter(pl.col("date") == as_of)["symbol"].to_list())


def _delisted_map(data_dir: Path) -> dict[str, str]:
    """symbol -> delist_date（只用于把已退市标的从当前监控里剔除）。"""
    path = data_dir / "universe_delisted.parquet"
    if not path.exists():
        return {}
    try:
        df = pl.read_parquet(path, columns=["symbol", "delist_date"])
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, str] = {}
    for sym, d in df.iter_rows():
        if sym:
            out[str(sym)] = _s(d)
    return out


def delist_status_of(name: str | None, delist_date: str | None, as_of: str) -> str:
    """normal / delisting / delisted。

    退市整理期没有单独的交易所状态字段，先按证券简称末尾“退”识别；
    已到摘牌日的标的仍以 ``universe_delisted`` 为准，由调用方剔除。
    """
    if delist_date and as_of and delist_date <= as_of:
        return "delisted"
    if name and str(name).strip().endswith("退"):
        return "delisting"
    return "normal"


def _rows_by_symbol(data_dir: Path, table: str) -> dict[str, list[dict]]:
    df = get_financial_df(data_dir, table)
    if df.is_empty() or "period_end" not in df.columns:
        return {}
    df = df.with_columns(pl.col("period_end").cast(pl.Utf8).alias("pe"))
    out: dict[str, list[dict]] = {}
    for row in df.sort(["symbol", "pe"]).iter_rows(named=True):
        out.setdefault(str(row["symbol"]), []).append(row)
    return out


def _annual(rows: list[dict]) -> dict | None:
    for row in reversed(rows):
        if str(row.get("pe", "")).endswith("12-31"):
            return row
    return None


def _prev_annual(rows: list[dict]) -> dict | None:
    found = None
    for row in reversed(rows):
        if str(row.get("pe", "")).endswith("12-31"):
            if found is None:
                found = row
            else:
                return row
    return None


def _np_of(row: dict | None) -> float | None:
    if not row:
        return None
    return _min_num(row.get("total_profit"), row.get("net_income"), row.get("net_income_attributable"))


def _ttm_of(rows: list[dict]) -> dict:
    """年报 + 本期累计 - 上年同期累计；最新期就是年报时直接取年报。"""
    if not rows:
        return {}
    rows = sorted(rows, key=lambda r: str(r.get("pe", "")))
    latest = rows[-1]
    latest_pe = str(latest.get("pe", ""))
    if latest_pe.endswith("12-31"):
        return {
            "revenue_ttm": _num(latest.get("revenue")),
            "np_ttm": _np_of(latest),
            "ttm_period": latest_pe,
        }
    fy = _annual(rows)
    if not fy:
        return {}
    try:
        prior_pe = f"{int(latest_pe[:4]) - 1}-{latest_pe[5:]}"
    except (ValueError, IndexError):
        return {}
    prior = next((r for r in rows if str(r.get("pe")) == prior_pe), None)
    if not prior:
        return {}
    rev = _num(fy.get("revenue"))
    rev_now = _num(latest.get("revenue"))
    rev_old = _num(prior.get("revenue"))
    revenue_ttm = rev + rev_now - rev_old if None not in (rev, rev_now, rev_old) else None
    np_parts = []
    for key in ("total_profit", "net_income", "net_income_attributable"):
        a, b, c = _num(fy.get(key)), _num(latest.get(key)), _num(prior.get(key))
        if None not in (a, b, c):
            np_parts.append(a + b - c)
    return {
        "revenue_ttm": revenue_ttm,
        "np_ttm": min(np_parts) if np_parts else None,
        "ttm_period": latest_pe,
    }


def _series(hist: pl.DataFrame) -> dict[str, dict]:
    out: dict[str, dict] = {}
    df = hist.sort(["symbol", "date"])
    for row in df.iter_rows(named=True):
        sym = str(row["symbol"])
        item = out.setdefault(sym, {"dates": [], "close": [], "volume": [], "amount": []})
        item["dates"].append(str(row["date"]))
        item["close"].append(_num(row["close"]))
        item["volume"].append(_num(row["volume"]))
        item["amount"].append(_num(row["amount"]))
    return out


def classify(m: dict) -> tuple[str, list[str], list[str]]:
    """返回 (风险等级, 规则命中, 标签)。硬规则，不做黑箱评分。"""
    price_limit = m["price_limit"]
    mv_limit = m["mv_limit"]
    price_streak = m.get("price_streak") or 0
    price_locked = bool(m.get("price_locked"))
    mv_streak = m.get("mv_streak") or 0
    halted = bool(m.get("halted"))
    st = bool(m.get("st"))
    delist_status = str(m.get("delist_status") or "normal")
    combo_fy = bool(m.get("combo_fy"))
    combo_ttm = bool(m.get("combo_ttm"))
    combo_fy_prev = bool(m.get("combo_fy_prev"))
    audit_bad = bool(m.get("audit_bad"))
    audit_bad_prev = bool(m.get("audit_bad_prev"))
    fin_ok = bool(m.get("fin_applicable"))
    equity_fy = m.get("equity_fy")
    equity_fy_prev = m.get("equity_fy_prev")
    equity_latest = m.get("equity_latest")
    rev_ttm = m.get("revenue_ttm")
    rev_line = m.get("revenue_line")

    price_remaining = max(0, price_limit - price_streak)
    mv_remaining = max(0, mv_limit - mv_streak)
    remaining = min(price_remaining, mv_remaining)

    hits: list[str] = []
    tags: list[str] = []
    if st:
        tags.append("ST")
        if "*ST" in str(m.get("name", "")):
            tags.append("*ST")
    if price_streak:
        hits.append("T01")
        tags.append("面值")
    if price_locked:
        tags.append("面值锁定")
    if mv_streak:
        hits.append("T02")
        tags.append("市值")
    if fin_ok and combo_fy:
        hits.append("F01")
        tags.append("财务组合")
    if fin_ok and combo_ttm:
        hits.append("F02")
        tags.append("TTM预警")
    if fin_ok and ((equity_fy is not None and equity_fy < 0) or (equity_latest is not None and equity_latest < 0)):
        hits.append("F03")
        tags.append("净资产为负")
    if fin_ok and audit_bad:
        hits.append("F04")
        tags.append("审计非标")
    if m.get("exempt"):
        tags.append("科创板豁免待核")
    if (
        fin_ok and equity_fy is not None and equity_fy < 0
        and equity_fy_prev is not None and equity_fy_prev < 0
        and equity_latest is not None and equity_latest >= 0
    ):
        tags.append("净资产转正待核")
    if m.get("board") == "bj":
        tags.append("北交所口径")
    if halted:
        tags.append("停牌")
    if delist_status == "delisting":
        tags.append("退市整理期")

    gaps = [g for g in (m.get("price_gap"), m.get("mv_gap")) if g is not None]
    min_gap = min(gaps) if gaps else None

    triggered = False
    if price_streak >= price_limit or mv_streak >= mv_limit:
        triggered = True
    if price_locked:
        triggered = True
    if fin_ok and combo_fy and combo_fy_prev:
        triggered = True
    if (
        fin_ok and equity_fy is not None and equity_fy < 0
        and equity_fy_prev is not None and equity_fy_prev < 0
        and (equity_latest is None or equity_latest < 0)
    ):
        triggered = True
    if fin_ok and audit_bad and audit_bad_prev:
        triggered = True

    high = False
    if halted and (price_streak >= price_limit or mv_streak >= mv_limit):
        high = True
    if 0 < remaining <= 5:
        high = True
    if fin_ok and combo_fy:
        high = True
    if fin_ok and equity_fy is not None and equity_fy < 0:
        high = True
    if fin_ok and equity_latest is not None and equity_latest < 0:
        high = True
    if fin_ok and audit_bad:
        high = True
    if combo_ttm and st:
        high = True
    near_line = min_gap is not None and min_gap < 0.05
    streak_any = price_streak > 0 or mv_streak > 0
    if near_line and (streak_any or remaining <= 5):
        high = True

    watch = False
    if 0 < remaining <= 10:
        watch = True
    if fin_ok and combo_ttm:
        watch = True
    if min_gap is not None and min_gap < 0.20 and (streak_any or near_line):
        watch = True
    if st and rev_ttm is not None and rev_line and rev_ttm < 1.5 * rev_line:
        watch = True

    observe = False
    if 0 < remaining <= 15:
        observe = True
    if min_gap is not None and min_gap < 0.30:
        observe = True

    if triggered:
        level = "triggered"
    elif high:
        level = "high"
    elif watch:
        level = "watch"
    elif observe:
        level = "observe"
    else:
        level = "none"

    # 整理期标的已进入摘牌流程，不再作为“前瞻性高风险”展示；
    # 仍保留在观察层，便于按状态单独筛选。
    if delist_status == "delisting":
        level = "observe"

    return level, hits, tags


def _snapshot_path(data_dir: Path) -> Path:
    return data_dir / "delist" / SNAPSHOT_FILE


def _meta_path(data_dir: Path) -> Path:
    return data_dir / "delist" / META_FILE


def build_snapshot(data_dir: Path | str) -> dict:
    from app.services.delist_audit import load_market_audit
    from app.services.delist_deducted_revenue import load_deducted_revenue

    data_dir = Path(data_dir)
    hist, as_of = _load_kline_window(data_dir)
    if hist.is_empty() or not as_of:
        return {"ok": False, "reason": "没有日线数据"}
    instruments = _load_instruments(data_dir)
    if instruments.is_empty():
        return {"ok": False, "reason": "没有 instruments 数据"}

    hist = hist.filter(pl.col("symbol").is_in(instruments["symbol"].to_list()))
    series = _series(hist)
    if not series:
        return {"ok": False, "reason": "可监控标的为空"}

    shares_fb = _shares_fallback(data_dir)
    income = _rows_by_symbol(data_dir, "income")
    balance = _rows_by_symbol(data_dir, "balance_sheet")
    delisted = _delisted_map(data_dir)
    audit = load_market_audit(data_dir)
    audit_map: dict[tuple[str, str], dict] = {}
    if isinstance(audit.get("data"), pl.DataFrame) and not audit["data"].is_empty():
        for r in audit["data"].iter_rows(named=True):
            audit_map[(str(r.get("symbol")), str(r.get("period_end") or "")[:10])] = r
    deducted = load_deducted_revenue(data_dir)
    deducted_map: dict[tuple[str, str], dict] = {}
    if isinstance(deducted.get("data"), pl.DataFrame) and not deducted["data"].is_empty():
        for r in deducted["data"].iter_rows(named=True):
            if r.get("deducted_revenue") is None:
                continue
            deducted_map[(str(r.get("symbol")), str(r.get("period_end") or "")[:10])] = r

    inst_map = {str(r["symbol"]): r for r in instruments.iter_rows(named=True)}
    latest_syms = set(hist.filter(pl.col("date") == as_of)["symbol"].to_list())

    rows: list[dict] = []
    for sym, s in series.items():
        inst = inst_map.get(sym)
        if not inst:
            continue
        ddate = delisted.get(sym)
        if ddate and ddate <= as_of:
            continue
        name = inst.get("name")
        status = delist_status_of(name, ddate, as_of)
        closes = [x for x in s["close"] if x is not None]
        if not closes:
            continue
        board = board_of(sym)
        p_limit = price_limit_days(board)
        m_line = mv_line(board)
        r_line = revenue_line(board)
        close = closes[-1]
        prev_close = closes[-2] if len(closes) >= 2 else None
        shares = _num(inst.get("total_shares")) or shares_fb.get(sym)
        mv = close * shares if shares else None
        mv_series = [c * shares for c in closes if c is not None and shares] if shares else []
        price_streak = _streak(closes, 1.0)
        mv_streak = _streak(mv_series, m_line) if mv_series else 0
        halted = sym not in latest_syms
        lock_pct = price_limit_pct(board, "ST" in str(inst.get("name") or "").upper())
        lock_days = max(0, p_limit - price_streak)
        price_lock_max = (
            max_close_after_limit_ups(close, lock_days, lock_pct)
            if close is not None and 0 < price_streak < p_limit
            else None
        )
        price_locked = price_lock_max is not None and price_lock_max < 1.0

        vols = [v for v in s["volume"] if v is not None]
        vol_120 = sum(vols[-120:]) if vols else None
        vol_120_complete = len(vols) >= 120

        irows = income.get(sym, [])
        fy = _annual(irows)
        fy_prev = _prev_annual(irows)
        ttm = _ttm_of(irows)
        rev_fy = _num(fy.get("revenue")) if fy else None
        np_fy = _np_of(fy)
        np_fy_prev = _np_of(fy_prev)
        fy_period = str(fy.get("pe"))[:10] if fy and fy.get("pe") else ""
        fy_prev_period = str(fy_prev.get("pe"))[:10] if fy_prev and fy_prev.get("pe") else ""
        ded_fy = deducted_map.get((sym, fy_period)) if fy_period else None
        ded_prev = deducted_map.get((sym, fy_prev_period)) if fy_prev_period else None
        rev_fy_deducted = _num(ded_fy.get("deducted_revenue")) if ded_fy else None
        rev_fy_prev_deducted = _num(ded_prev.get("deducted_revenue")) if ded_prev else None
        eff_rev_fy = rev_fy_deducted if rev_fy_deducted is not None else rev_fy
        eff_rev_fy_prev = (
            rev_fy_prev_deducted
            if rev_fy_prev_deducted is not None
            else (_num(fy_prev.get("revenue")) if fy_prev else None)
        )
        combo_fy = bool(
            r_line and eff_rev_fy is not None and np_fy is not None
            and eff_rev_fy < r_line and np_fy < 0
        )
        combo_fy_prev = bool(
            r_line and eff_rev_fy_prev is not None and np_fy_prev is not None
            and eff_rev_fy_prev < r_line and np_fy_prev < 0
        )
        rev_ttm = _num(ttm.get("revenue_ttm"))
        np_ttm = _num(ttm.get("np_ttm"))
        combo_ttm = bool(r_line and rev_ttm is not None and np_ttm is not None and rev_ttm < r_line and np_ttm < 0)

        audit_fy = audit_map.get((sym, fy_period)) if fy_period else None
        audit_prev = audit_map.get((sym, fy_prev_period)) if fy_prev_period else None
        audit_bad = bool(audit_fy and audit_fy.get("is_bad"))
        audit_bad_prev = bool(audit_prev and audit_prev.get("is_bad"))

        brows = balance.get(sym, [])
        bfy = _annual(brows)
        bfy_prev = _prev_annual(brows)
        equity_fy = _num(bfy.get("total_equity")) if bfy else None
        equity_fy_prev = _num(bfy_prev.get("total_equity")) if bfy_prev else None
        equity_latest = _num(brows[-1].get("total_equity")) if brows else None

        listing_date = _s(inst.get("listing_date"))
        fy_year = int(str(fy.get("pe"))[:4]) if fy and fy.get("pe") else None
        exempt = _veto_exempt(board, listing_date, fy_year)
        fin_applicable = board != "bj" and not exempt
        if exempt:
            combo_fy = False
            combo_fy_prev = False
            combo_ttm = False
        if board == "bj":
            combo_fy = combo_fy_prev = combo_ttm = False

        st = "ST" in str(inst.get("name") or "").upper()
        price_gap = (close - 1.0) if close is not None else None
        mv_gap = ((mv - m_line) / m_line) if mv is not None else None

        metrics = {
            "name": inst.get("name"),
            "board": board,
            "halted": halted,
            "price_limit": p_limit,
            "mv_limit": m_line,
            "revenue_line": r_line,
            "price_streak": price_streak,
            "price_locked": price_locked,
            "price_lock_max": price_lock_max,
            "mv_streak": mv_streak,
            "combo_fy": combo_fy,
            "combo_fy_prev": combo_fy_prev,
            "combo_ttm": combo_ttm,
            "audit_bad": audit_bad,
            "audit_bad_prev": audit_bad_prev,
            "equity_fy": equity_fy,
            "equity_fy_prev": equity_fy_prev,
            "equity_latest": equity_latest,
            "st": st,
            "revenue_ttm": rev_ttm,
            "price_gap": price_gap,
            "mv_gap": mv_gap,
            "fin_applicable": fin_applicable,
            "exempt": exempt,
            "delist_status": status,
        }
        level, hits, tags = classify(metrics)

        data_gaps = []
        if not irows:
            data_gaps.append("利润表缺失")
        if not brows:
            data_gaps.append("资产负债表缺失")
        if not shares:
            data_gaps.append("总股本缺失")
        if exempt:
            data_gaps.append("上市标准未接入，豁免待核")
        if fin_applicable and fy_period and not audit_fy:
            data_gaps.append("当年审计意见未覆盖")
        if r_line and rev_fy is not None and eff_rev_fy == rev_fy and rev_fy >= r_line:
            data_gaps.append("扣除后营收未解析，按营业收入原值判断")

        rows.append({
            "symbol": sym,
            "name": inst.get("name"),
            "board": board,
            "listing_date": listing_date,
            "delist_status": status,
            "close": close,
            "prev_close": prev_close,
            "pct_chg": (close / prev_close - 1) if prev_close else None,
            "volume": _num(s["volume"][-1]) if s["volume"] else None,
            "amount": _num(s["amount"][-1]) if s["amount"] else None,
            "total_shares": shares,
            "total_mv": mv,
            "mv_line": m_line,
            "revenue_line": r_line,
            "price_line": 1.0,
            "price_days_below_1": price_streak,
            "price_locked": price_locked,
            "price_lock_max": price_lock_max,
            "price_limit_pct": lock_pct,
            "mv_days_below_line": mv_streak,
            "price_days_remaining": max(0, p_limit - price_streak),
            "mv_days_remaining": max(0, p_limit - mv_streak),
            "price_gap_pct": (price_gap * 100) if price_gap is not None else None,
            "mv_gap_pct": (mv_gap * 100) if mv_gap is not None else None,
            "volume_120d": vol_120,
            "volume_120d_complete": vol_120_complete,
            "fy_period": str(fy.get("pe")) if fy else None,
            "revenue_fy": rev_fy,
            "revenue_fy_deducted": rev_fy_deducted,
            "deduction_fy": _num(ded_fy.get("deduction_amount")) if ded_fy else None,
            "np_fy": np_fy,
            "combo_fy": combo_fy,
            "combo_fy_prev": combo_fy_prev,
            "audit_period": fy_period or None,
            "audit_opinion": audit_fy.get("opinion_type") if audit_fy else None,
            "audit_label": audit_fy.get("opinion_label") if audit_fy else None,
            "audit_bad": audit_bad,
            "audit_bad_prev": audit_bad_prev,
            "ttm_period": ttm.get("ttm_period"),
            "revenue_ttm": rev_ttm,
            "np_ttm": np_ttm,
            "combo_ttm": combo_ttm,
            "equity_fy": equity_fy,
            "equity_fy_prev": equity_fy_prev,
            "equity_latest": equity_latest,
            "equity_period": str(brows[-1].get("pe")) if brows else None,
            "st": st,
            "st_type": "*ST" if "*ST" in str(inst.get("name") or "") else ("ST" if st else ""),
            "exempt_financial": exempt,
            "halted": halted,
            "risk_level": level,
            "risk_label": "退市整理" if status == "delisting" else RISK_LABELS[level],
            "risk_rank": RISK_RANK[level],
            "rule_hits": hits,
            "risk_tags": tags,
            "data_gaps": data_gaps,
            "as_of": as_of,
        })

    df = pl.DataFrame(rows)
    # 金额用元，前端自己格式化；空值保持 null，不用 0 冒充。
    out_dir = data_dir / "delist"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / (SNAPSHOT_FILE + ".tmp")
    df.write_parquet(tmp)
    tmp.replace(_snapshot_path(data_dir))

    normal_df = df.filter(pl.col("delist_status") == "normal")
    counts = Counter(normal_df["risk_level"].to_list())
    delisting_count = int((df["delist_status"] == "delisting").sum())
    meta = {
        "version": SNAPSHOT_VERSION,
        "as_of": as_of,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "universe": len(rows),
        "counts": {k: int(counts.get(k, 0)) for k in ("triggered", "high", "watch", "observe", "none")},
        "flagged": int(len(normal_df) - counts.get("none", 0)),
        "price_locked": int(normal_df["price_locked"].sum()),
        "delisting": delisting_count,
        "audit": {
            "covered": int((normal_df["audit_opinion"].is_not_null()).sum()),
            "bad": int(normal_df["audit_bad"].sum()),
        },
        "deducted_revenue": {
            "covered": int((normal_df["revenue_fy_deducted"].is_not_null()).sum()),
        },
        "gaps": GLOBAL_GAPS,
    }
    _meta_path(data_dir).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, **meta, "snapshot": str(_snapshot_path(data_dir))}


def load_snapshot(data_dir: Path | str) -> tuple[pl.DataFrame, dict]:
    data_dir = Path(data_dir)
    path = _snapshot_path(data_dir)
    if not path.exists():
        return pl.DataFrame(), {}
    try:
        df = pl.read_parquet(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取退市快照失败: %s", exc)
        return pl.DataFrame(), {}
    # v1 快照没有整理期字段；旧文件按正常交易读取，重建后升级为 v2。
    if not df.is_empty() and "delist_status" not in df.columns:
        df = df.with_columns(pl.lit("normal").alias("delist_status"))
    # v3 之前没有面值锁定字段；旧快照按未锁定读取，避免页面报错。
    if not df.is_empty() and "price_locked" not in df.columns:
        df = df.with_columns(
            pl.lit(False).alias("price_locked"),
            pl.lit(None, dtype=pl.Float64).alias("price_lock_max"),
            pl.lit(None, dtype=pl.Float64).alias("price_limit_pct"),
        )
    meta: dict = {}
    mp = _meta_path(data_dir)
    if mp.exists():
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            meta = {}
    return df, meta


def _counts(df: pl.DataFrame) -> dict:
    c = Counter(df["risk_level"].to_list()) if not df.is_empty() else Counter()
    return {k: int(c.get(k, 0)) for k in ("triggered", "high", "watch", "observe", "none")}


def summary(data_dir: Path | str) -> dict:
    df, meta = load_snapshot(data_dir)
    if df.is_empty():
        return {"ok": False, "reason": "退市快照未生成，请先重建"}
    normal = df.filter(pl.col("delist_status") == "normal")
    counts = _counts(normal)
    near_price = normal.filter(pl.col("close") < 1.2).height
    near_mv = normal.filter(pl.col("total_mv") < pl.col("mv_line") * 1.2).height
    return {
        "ok": True,
        "as_of": meta.get("as_of"),
        "built_at": meta.get("built_at"),
        "universe": len(df),
        "counts": counts,
        "flagged": int(len(normal) - counts["none"]),
        "price_locked": int(normal["price_locked"].sum()) if not normal.is_empty() else 0,
        "delisting": int(len(df) - len(normal)),
        "near_price": int(near_price),
        "near_mv": int(near_mv),
        "gaps": meta.get("gaps", GLOBAL_GAPS),
    }


def query(
    data_dir: Path | str,
    *,
    level: str = "flagged",
    status: str = "normal",
    near: str = "",
    board: str = "",
    rule: str = "",
    st: bool | None = None,
    q: str = "",
    sort: str = "risk",
    order: str = "",
    page: int = 1,
    page_size: int = 50,
) -> dict:
    df, meta = load_snapshot(data_dir)
    if df.is_empty():
        return {"ok": False, "reason": "退市快照未生成，请先重建"}
    normal = df.filter(pl.col("delist_status") == "normal")
    counts = _counts(normal)
    rows = df.to_dicts()

    if status and status != "all":
        rows = [r for r in rows if (r.get("delist_status") or "normal") == status]
        if status == "delisting" and level == "flagged":
            # 整理期统一落在 observe；默认的 flagged 会把它们全部过滤掉。
            level = "all"

    if level and level != "all":
        if level == "flagged":
            rows = [r for r in rows if r["risk_level"] != "none"]
        else:
            rows = [r for r in rows if r["risk_level"] == level]
    if near == "price":
        rows = [r for r in rows if r.get("close") is not None and r["close"] < 1.2]
    elif near == "mv":
        rows = [
            r for r in rows
            if r.get("total_mv") is not None and r.get("mv_line") and r["total_mv"] < r["mv_line"] * 1.2
        ]
    if board:
        rows = [r for r in rows if r["board"] == board]
    if rule:
        rows = [
            r for r in rows
            if any(str(h).upper().startswith(rule) for h in (r.get("rule_hits") or []))
        ]
    if st is not None:
        rows = [r for r in rows if bool(r.get("st")) is bool(st)]
    if q:
        kw = q.strip().upper()
        rows = [r for r in rows if kw in str(r.get("symbol", "")).upper() or kw in str(r.get("name", "")).upper()]

    # 未显式传方向时，按字段语义给默认：距离/名称升序，其余降序。
    if order not in ("asc", "desc"):
        order = "asc" if sort in ("price_gap", "mv_gap", "name") else "desc"
    reverse = order != "asc"
    if sort == "risk":
        rows.sort(key=lambda r: (r.get("risk_rank") or 0, -(r.get("mv_gap_pct") or 0)), reverse=reverse)
    elif sort == "price_gap":
        rows.sort(
            key=lambda r: (r.get("price_gap_pct") is None, abs(r.get("price_gap_pct") or 0)),
            reverse=reverse,
        )
    elif sort == "mv_gap":
        rows.sort(
            key=lambda r: (r.get("mv_gap_pct") is None, abs(r.get("mv_gap_pct") or 0)),
            reverse=reverse,
        )
    elif sort == "price_days":
        rows.sort(key=lambda r: r.get("price_days_below_1") or 0, reverse=reverse)
    elif sort == "mv_days":
        rows.sort(key=lambda r: r.get("mv_days_below_line") or 0, reverse=reverse)
    elif sort == "mv":
        rows.sort(key=lambda r: (r.get("total_mv") is None, r.get("total_mv") or 0), reverse=reverse)
    elif sort == "revenue":
        rows.sort(key=lambda r: (r.get("revenue_ttm") is None, r.get("revenue_ttm") or 0), reverse=reverse)
    elif sort == "name":
        rows.sort(key=lambda r: str(r.get("name") or ""), reverse=reverse)

    total = len(rows)
    ps = max(1, min(int(page_size or 50), 200))
    p = max(1, int(page or 1))
    start = (p - 1) * ps
    return {
        "ok": True,
        "as_of": meta.get("as_of"),
        "built_at": meta.get("built_at"),
        "counts": counts,
        "total": total,
        "page": p,
        "page_size": ps,
        "items": rows[start:start + ps],
        "gaps": meta.get("gaps", GLOBAL_GAPS),
    }


def _snapshot_row(data_dir: Path | str, symbol: str) -> dict | None:
    df, _ = load_snapshot(data_dir)
    if df.is_empty():
        return None
    hit = df.filter(pl.col("symbol") == symbol)
    return hit.to_dicts()[0] if not hit.is_empty() else None


def history(data_dir: Path | str, symbol: str, days: int = 120) -> dict:
    row = _snapshot_row(data_dir, symbol)
    if not row:
        return {"ok": False, "reason": "未找到该标的快照"}
    hist, _ = _load_kline_window(data_dir, max(60, days + 10))
    df = hist.filter(pl.col("symbol") == symbol).sort("date").tail(days)
    shares = _num(row.get("total_shares"))
    line = _num(row.get("mv_line"))
    items = []
    for r in df.iter_rows(named=True):
        close = _num(r.get("close"))
        mv = close * shares if close is not None and shares else None
        items.append({
            "date": str(r.get("date")),
            "close": close,
            "volume": _num(r.get("volume")),
            "total_mv": mv,
            "mv_line": line,
        })
    return {"ok": True, "symbol": symbol, "items": items}


def _finance_rows(data_dir: Path, table: str, symbol: str, limit: int = 8) -> list[dict]:
    df = get_financial_df(data_dir, table)
    if df.is_empty():
        return []
    df = df.with_columns(pl.col("period_end").cast(pl.Utf8).alias("pe"))
    df = df.filter(pl.col("symbol") == symbol).sort("pe").tail(limit)
    keep = {
        "income": ["pe", "announce_date", "revenue", "total_profit", "net_income", "net_income_attributable"],
        "balance_sheet": ["pe", "announce_date", "total_equity", "total_assets", "total_liabilities"],
    }[table]
    return df.select([c for c in keep if c in df.columns]).to_dicts()


def detail(data_dir: Path | str, symbol: str) -> dict:
    row = _snapshot_row(data_dir, symbol)
    if not row:
        return {"ok": False, "reason": "未找到该标的快照"}
    data_dir = Path(data_dir)
    rules = []

    def add(rid: str, name: str, status: str, actual, threshold, gap, period, note: str):
        rules.append({
            "id": rid, "name": name, "status": status, "actual": actual,
            "threshold": threshold, "gap": gap, "period": period, "note": note,
        })

    price_streak = row.get("price_days_below_1") or 0
    price_locked = bool(row.get("price_locked"))
    mv_streak = row.get("mv_days_below_line") or 0
    price_days = 60 if row.get("board") == "bj" else 20
    t01_status = "已触及" if (price_streak >= price_days or price_locked) else ("临界" if price_streak else "未触及")
    t01_note = f"连续 {price_streak} 个交易日低于 1 元"
    if price_locked:
        pct = row.get("price_limit_pct")
        pct_text = f"{pct * 100:.0f}%" if pct is not None else "涨停"
        t01_note += (
            f"；剩余 {row.get('price_days_remaining') or 0} 日按每日 {pct_text} 涨停测算，"
            f"最高 {row.get('price_lock_max'):.2f} 元，仍低于 1 元，面值退市已锁定"
        )
    add(
        "T01", "面值退市", t01_status,
        row.get("close"), row.get("price_line"), row.get("price_gap_pct"),
        row.get("as_of"), t01_note,
    )
    add(
        "T02", "市值退市", "已触及" if mv_streak >= (20 if row.get("board") != "bj" else 60) else ("临界" if mv_streak else "未触及"),
        row.get("total_mv"), row.get("mv_line"), row.get("mv_gap_pct"),
        row.get("as_of"), f"连续 {mv_streak} 个交易日低于市值红线",
    )
    add(
        "T03", "成交量退市", "仅展示", row.get("volume_120d"), None, None,
        row.get("as_of"), "120 个交易日累计成交量；首版不参与等级",
    )
    add(
        "F01", "财务组合（年报）", "已触及" if row.get("combo_fy") else "未触及",
        {"revenue": row.get("revenue_fy_deducted") or row.get("revenue_fy"), "net_profit": row.get("np_fy")},
        {"revenue_max": row.get("revenue_line"), "net_profit_max": 0}, None, row.get("fy_period"),
        _f01_note(row),
    )
    add(
        "F02", "财务组合（TTM）", "预警" if row.get("combo_ttm") else "未触及",
        {"revenue": row.get("revenue_ttm"), "net_profit": row.get("np_ttm")},
        {"revenue_max": row.get("revenue_line"), "net_profit_max": 0}, None, row.get("ttm_period"),
        "TTM 只做预警，不当作已触发",
    )
    eq_fy = row.get("equity_fy")
    eq_prev = row.get("equity_fy_prev")
    eq_latest = row.get("equity_latest")
    if eq_fy is not None and eq_fy < 0 and eq_prev is not None and eq_prev < 0:
        if eq_latest is not None and eq_latest >= 0:
            eq_status = "待核"
        else:
            eq_status = "已触及"
    elif (eq_fy is not None and eq_fy < 0) or (eq_latest is not None and eq_latest < 0):
        eq_status = "预警"
    else:
        eq_status = "未触及"
    add(
        "F03", "净资产为负", eq_status,
        {"equity_fy": eq_fy, "equity_fy_prev": eq_prev, "equity_latest": eq_latest},
        {"equity_min": 0, "years": 2}, None, row.get("equity_period"),
        "连续两年年报净资产为负才终止上市；单年只触发 *ST 预警",
    )
    opinion = row.get("audit_opinion")
    audit_bad = bool(row.get("audit_bad"))
    if opinion is None:
        f04_status = "数据缺失"
    elif audit_bad:
        f04_status = "已触及" if row.get("audit_bad_prev") else "预警"
    else:
        f04_status = "未触及"
    add(
        "F04", "审计意见", f04_status,
        {"opinion": row.get("audit_label"), "opinion_type": opinion},
        {"bad": "保留/无法表示/否定"}, None, row.get("audit_period"),
        (
            "年报被出具保留、无法表示或否定意见；连续两年非标按已触及，"
            "单年非标只触发 *ST 预警；强调事项段单列但不计非标"
        ),
    )
    return {
        "ok": True,
        "item": row,
        "history": history(data_dir, symbol, 120).get("items", []),
        "income": _finance_rows(data_dir, "income", symbol),
        "balance_sheet": _finance_rows(data_dir, "balance_sheet", symbol),
        "rules": rules,
        "gaps": GLOBAL_GAPS,
    }


def _reason_rows(data_dir: Path) -> dict[str, dict]:
    """已退市原因回补表；缺失时返回空字典，页面按“未收录”展示。"""
    path = data_dir / "delist" / "reasons.parquet"
    if not path.exists():
        return {}
    cols = [
        "symbol", "reason_code", "reason_label", "reason_type", "reason_tags",
        "reason_source", "announcement_title", "announcement_url", "notice_date",
    ]
    df = pl.read_parquet(path)
    cols = [c for c in cols if c in df.columns]
    return {str(r["symbol"]): r for r in df.select(cols).iter_rows(named=True)}


def cases(data_dir: Path | str, *, year: int | None = None, board: str = "") -> dict:
    data_dir = Path(data_dir)
    path = data_dir / "universe_delisted.parquet"
    if not path.exists():
        return {"ok": True, "items": [], "total": 0}
    df = pl.read_parquet(path)
    if "symbol" in df.columns:
        df = df.filter(pl.col("symbol").map_elements(is_a_share, return_dtype=pl.Boolean))
    if year:
        df = df.filter(pl.col("delist_date").cast(pl.Utf8).str.slice(0, 4) == str(year))
    if board:
        df = df.filter(pl.col("symbol").map_elements(lambda s: board_of(str(s)) == board, return_dtype=pl.Boolean))
    df = df.sort("delist_date", descending=True)
    active = _latest_symbols(data_dir) if not df.is_empty() else set()
    reasons = _reason_rows(data_dir)
    items = []
    for r in df.iter_rows(named=True):
        sym = str(r.get("symbol"))
        # 退市清单有误记（如 601059 信达证券仍正常交易），以最新行情为准。
        if sym in active:
            continue
        ddate = _s(r.get("delist_date"))
        why = reasons.get(sym) or {}
        code = why.get("reason_code")
        items.append({
            "symbol": sym,
            "name": r.get("name"),
            "board": board_of(sym),
            "listing_date": _s(r.get("listing_date")),
            "delist_date": ddate,
            "reason_code": code,
            "reason_label": why.get("reason_label") or "未收录",
            "reason_desc": _REASON_DESC.get(code or "", "未匹配到终止上市公告"),
            "reason_type": why.get("reason_type"),
            "reason_tags": why.get("reason_tags") or [],
            "reason_source": why.get("reason_source"),
            "announcement_title": why.get("announcement_title"),
            "announcement_url": why.get("announcement_url"),
            "notice_date": why.get("notice_date"),
        })
    return {"ok": True, "total": len(items), "items": items}
