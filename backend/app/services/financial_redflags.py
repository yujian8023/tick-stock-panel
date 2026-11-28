"""财务质量红旗预筛 —— 纯规则计算，不调用 LLM。

依据"可量化"的那部分舞弊识别方法（三表勾稽 + 结构 + 趋势），只输出疑点与证据，
不下"造假"结论。数据全部来自库内 income / balance_sheet / cash_flow / metrics，
缺字段时写入 data_gaps，规则跳过而不是猜值。

口径说明：
- 三大表为"年初至今累计"口径，跨期比较一律取去年同期（同月同日），避免年报/季报混比；
- 应收/营收、实际税率这类时点对累计的比值，营收先按报告期月数年化；
- 结论仅供风险提示，不是认定。
"""
from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import polars as pl

from app.services.financial_sync import get_financial_df

logger = logging.getLogger(__name__)

MAX_PERIODS = 12

# 单条疑点的扣分权重（100 分起扣）
WEIGHTS = {"high": 25, "medium": 12, "low": 5}
LEVEL_CUT = {"low": 85, "medium": 60}  # >=85 低风险, 60~84 中风险, <60 高风险


def _as_date(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except (ValueError, TypeError):
        return None


def _f(v) -> float | None:
    """转 float，NaN/Inf/非数值 → None。"""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def _rows(data_dir: Path, table: str, symbol: str) -> list[dict]:
    df = get_financial_df(data_dir, table)
    if df.is_empty():
        return []
    df = df.filter(pl.col("symbol") == symbol)
    if df.is_empty():
        return []
    if "period_end" in df.columns:
        df = df.sort("period_end", descending=True).head(MAX_PERIODS)
    return df.to_dicts()


def _same_period_last_year(rows: list[dict], p0: date) -> dict | None:
    for r in rows:
        d = _as_date(r.get("period_end"))
        if d and d.year == p0.year - 1 and d.month == p0.month and d.day == p0.day:
            return r
    return None


def _months_of(d: date) -> int:
    """报告期累计月数：3/6/9/12，其它按 12 处理。"""
    return d.month if d.month in (3, 6, 9, 12) else 12


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


# ---------------------------------------------------------------------------
# 同业对比底座: 行业分类来自扩展表 ext_hy_em (东财, 申万二级 129 类)
# ---------------------------------------------------------------------------

INDUSTRY_MIN_SAMPLES = 15  # 行业内样本少于该数时不做分位对比 (否则单只异常直接拉偏"均值")


def _hy_path(data_dir: Path) -> Path:
    return data_dir / "ext_data" / "ext_hy_em" / "part.parquet"


def _hy_stamp(data_dir: Path) -> float:
    p = _hy_path(data_dir)
    return p.stat().st_mtime if p.exists() else 0.0


def _tbl_stamp(data_dir: Path, table: str) -> float:
    p = data_dir / "financials" / table / "part.parquet"
    return p.stat().st_mtime if p.exists() else 0.0


from functools import lru_cache


@lru_cache(maxsize=4)
def _industry_map(data_dir_s: str, stamp: float) -> dict[str, str]:
    """symbol → 行业名。表缺失/为空返回 {}（调用方据此写 data_gaps）。"""
    path = Path(data_dir_s) / "ext_data" / "ext_hy_em" / "part.parquet"
    if stamp <= 0 or not path.exists():
        return {}
    try:
        df = pl.read_parquet(path, columns=["symbol", "所属行业"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取行业分类失败 %s: %s", path, exc)
        return {}
    df = df.filter(
        pl.col("所属行业").is_not_null()
        & (pl.col("所属行业").str.strip_chars() != "")
        & (pl.col("所属行业") != "-")
    )
    return dict(zip(df["symbol"].to_list(), df["所属行业"].to_list()))


@lru_cache(maxsize=8)
def _industry_quantiles(
    data_dir_s: str, as_of: str, inc_stamp: float, bs_stamp: float, hy_stamp: float
) -> dict[str, dict]:
    """按行业聚合应收占比与毛利率的中位数/75 分位。缓存键含各表 mtime, 数据更新即失效。"""
    data_dir = Path(data_dir_s)
    imap = _industry_map(data_dir_s, hy_stamp)
    if not imap:
        return {}

    inc = get_financial_df(data_dir, "income")
    bs = get_financial_df(data_dir, "balance_sheet")
    if inc.is_empty() or bs.is_empty():
        return {}

    inc = inc.filter(pl.col("period_end") == as_of).select(
        "symbol", "revenue", "operating_cost"
    )
    bs = bs.filter(pl.col("period_end") == as_of).select("symbol", "accounts_receivable")
    if inc.is_empty() or bs.is_empty():
        return {}

    months = _months_of(date.fromisoformat(as_of)) or 12
    m = inc.join(bs, on="symbol", how="inner").with_columns(
        (pl.col("revenue") * 12 / months).alias("annual_rev"),
        pl.when((pl.col("revenue") > 0) & pl.col("operating_cost").is_not_null())
        .then((pl.col("revenue") - pl.col("operating_cost")) / pl.col("revenue"))
        .otherwise(None)
        .alias("gm"),
        pl.when((pl.col("revenue") > 0) & pl.col("accounts_receivable").is_not_null())
        .then(pl.col("accounts_receivable") / (pl.col("revenue") * 12 / months))
        .otherwise(None)
        .alias("ar_ratio"),
    )

    hy = pl.DataFrame({"symbol": list(imap.keys()), "industry": list(imap.values())})
    m = m.join(hy, on="symbol", how="inner")

    agg = m.group_by("industry").agg(
        pl.len().alias("n"),
        pl.col("ar_ratio").median().alias("ar_med"),
        pl.col("ar_ratio").quantile(0.75, interpolation="linear").alias("ar_p75"),
        pl.col("gm").median().alias("gm_med"),
        pl.col("gm").quantile(0.90, interpolation="linear").alias("gm_p90"),
    )
    return {r["industry"]: r for r in agg.to_dicts()}


def screen(data_dir: Path | str, symbol: str) -> dict:
    """对单只标的跑红旗规则，返回结构化疑点清单。"""
    data_dir = Path(data_dir)
    inc = _rows(data_dir, "income", symbol)
    bs = _rows(data_dir, "balance_sheet", symbol)
    cf = _rows(data_dir, "cash_flow", symbol)

    if not inc or not bs:
        return {"symbol": symbol, "level": "unknown", "score": None,
                "flags": [], "data_gaps": ["缺少利润表或资产负债表"], "as_of": None}

    p0 = _as_date(inc[0].get("period_end"))
    if p0 is None:
        return {"symbol": symbol, "level": "unknown", "score": None,
                "flags": [], "data_gaps": ["period_end 无法解析"], "as_of": None}

    inc1 = _same_period_last_year(inc, p0)
    bs1 = _same_period_last_year(bs, p0)
    cf1 = _same_period_last_year(cf, p0)

    # 同业底座: 行业分类 (ext_hy_em) + 行业分位。表缺失时为空, 相关规则自动跳过。
    imap = _industry_map(str(data_dir), _hy_stamp(data_dir))
    industry = imap.get(symbol)
    quantiles = _industry_quantiles(
        str(data_dir), p0.isoformat(),
        _tbl_stamp(data_dir, "income"), _tbl_stamp(data_dir, "balance_sheet"),
        _hy_stamp(data_dir),
    )
    ind_stats = quantiles.get(industry) if industry else None
    ind_ok = bool(ind_stats) and ind_stats["n"] >= INDUSTRY_MIN_SAMPLES

    flags: list[dict] = []
    gaps: list[str] = []

    def add(fid, name, level, value, threshold, period, evidence, basis):
        flags.append({
            "id": fid, "name": name, "level": level,
            "value": value, "threshold": threshold, "period": period,
            "evidence": evidence, "basis": basis,
        })

    # 报表期数太少时只做单期规则
    has_yoy = inc1 is not None

    ni = _f(inc[0].get("net_income_attributable")) or _f(inc[0].get("net_income"))
    cfo = _f(cf[0].get("net_operating_cash_flow")) if cf else None
    ni1 = (_f(inc1.get("net_income_attributable")) or _f(inc1.get("net_income"))) if inc1 else None
    cfo1 = _f(cf1.get("net_operating_cash_flow")) if cf1 else None
    ratio1 = (cfo1 / ni1) if (ni1 and ni1 > 0 and cfo1 is not None) else None

    # R1 经营现金流长期弱于净利润（CFO/NI < 0.5）。CFO 已为负时由 R2 覆盖，不在这里重复扣分
    if ni and ni > 0 and cfo is not None and cfo >= 0:
        ratio = cfo / ni
        if ratio < 0.5 and (ratio1 is None or ratio1 < 0.5):
            add("R1", "经营现金流长期弱于净利润", "high", round(ratio, 3),
                "CFO/净利润 < 0.5（连续两期）",
                f"{p0.isoformat()} 与去年同期",
                f"经营现金流净额 {cfo / 1e8:.2f} 亿 / 净利润 {ni / 1e8:.2f} 亿 = {ratio:.2f}"
                + (f"；去年同期 {ratio1:.2f}" if ratio1 is not None else ""),
                "净利润没有同步转化为现金，可能依赖应收或存货沉淀")
        elif ratio < 0.5:
            add("R1", "当期经营现金流弱于净利润", "medium", round(ratio, 3),
                "CFO/净利润 < 0.5（单期）", p0.isoformat(),
                f"经营现金流净额 {cfo / 1e8:.2f} 亿 / 净利润 {ni / 1e8:.2f} 亿 = {ratio:.2f}",
                "单期背离，需看是否季节性，连续两期则升级")

    # R2 净利润为正但经营现金流为负。连续两年同期都为负才升为高风险
    if ni and ni > 0 and cfo is not None and cfo < 0:
        both = cfo1 is not None and cfo1 < 0
        add("R2", "净利润为正、经营现金流为负", "high" if both else "medium",
            round(cfo / 1e8, 2),
            "NI > 0 且 CFO < 0（去年同期同样为负则升级）", p0.isoformat(),
            f"净利润 {ni / 1e8:.2f} 亿，经营现金流 {cfo / 1e8:.2f} 亿"
            + (f"；去年同期现金流 {cfo1 / 1e8:.2f} 亿" if cfo1 is not None else ""),
            "账面盈利未变现，是收入质量最常见的破口")

    # R3 应收增速显著快于营收增速
    ar = _f(bs[0].get("accounts_receivable"))
    rev = _f(inc[0].get("revenue"))
    if ar is not None and rev and rev > 0 and bs1 is not None and inc1 is not None:
        ar1 = _f(bs1.get("accounts_receivable"))
        rev1 = _f(inc1.get("revenue"))
        if ar1 and ar1 > 0 and rev1 and rev1 > 0:
            annual_rev = rev * 12 / _months_of(p0)
            # 应收基数过小（< 5% 年化营收）时增速对比失真，不做判定
            if ar / annual_rev >= 0.05:
                g_ar, g_rev = ar / ar1 - 1, rev / rev1 - 1
                if g_ar - g_rev > 0.3:
                    add("R3", "应收账款增速远超营收", "medium", round(g_ar - g_rev, 3),
                        "应收同比 - 营收同比 > 30pct（且应收/年化营收 ≥ 5%）", f"{p0.isoformat()} 同比",
                        f"应收 {g_ar * 100:.1f}% vs 营收 {g_rev * 100:.1f}%，差 {(g_ar - g_rev) * 100:.1f}pct",
                        "收入可能靠放宽信用政策换来，回款质量下降")
    elif ar is None:
        gaps.append("资产负债表缺应收账款字段")

    # R4 应收/年化营收偏高
    if ar is not None and rev and rev > 0:
        annual_rev = rev * 12 / _months_of(p0)
        r = ar / annual_rev
        if r > 0.5:
            add("R4", "应收账款占营收比重偏高", "medium", round(r, 3),
                "应收/年化营收 > 50%", p0.isoformat(),
                f"应收 {ar / 1e8:.2f} 亿 / 年化营收 {annual_rev / 1e8:.2f} 亿 = {_pct(r)}",
                "营运资金被下游大量占用，坏账与虚增收入风险同时上升")

    # R5 实际税率异常（仅年报判定：季报累计税率受汇算清缴、优惠季度化影响，噪音大）
    tax = _f(inc[0].get("income_tax"))
    pbt = _f(inc[0].get("total_profit"))
    if _months_of(p0) == 12 and tax is not None and pbt and pbt > 0:
        rate = tax / pbt
        rate1 = None
        if inc1 is not None:
            t1, p1 = _f(inc1.get("income_tax")), _f(inc1.get("total_profit"))
            if t1 is not None and p1 and p1 > 0:
                rate1 = t1 / p1
        dev = abs(rate - rate1) if rate1 is not None else None
        if rate < 0.05 or rate > 0.40 or (dev is not None and dev > 0.15):
            add("R5", "实际所得税率异常", "medium", round(rate, 3),
                "<5% 或 >40%，或同比变动 >15pct", p0.isoformat(),
                f"所得税 {tax / 1e8:.2f} 亿 / 利润总额 {pbt / 1e8:.2f} 亿 = {_pct(rate)}"
                + (f"；去年 {_pct(rate1)}" if rate1 is not None else ""),
                "税率与利润不匹配，可能来自税收优惠突变或利润总额不实")

    # R6 毛利率单期跳变（营收本身大幅波动时毛利率天然漂移，不算疑点）
    cost = _f(inc[0].get("operating_cost"))
    gm = (rev - cost) / rev if (rev and rev > 0 and cost is not None) else None
    gm1 = None
    rev_stable = True
    if inc1 is not None:
        rev1, cost1 = _f(inc1.get("revenue")), _f(inc1.get("operating_cost"))
        if rev1 and rev1 > 0 and cost1 is not None:
            gm1 = (rev1 - cost1) / rev1
        if rev and rev > 0 and rev1 and rev1 > 0:
            rev_stable = abs(rev / rev1 - 1) < 0.30
    if gm is not None and gm1 is not None and rev_stable and abs(gm - gm1) > 0.10:
        add("R6", "毛利率单期跳变", "medium", round(gm - gm1, 3),
            "同比变动 > 10pct（营收同比波动 < 30%）", p0.isoformat(),
            f"毛利率 {_pct(gm)} vs 去年 {_pct(gm1)}",
            "成本结构或收入确认口径变化，需核对业务解释")

    # R7 应收占比显著高于同业（收入质量弱于同行）
    annual_rev = rev * 12 / _months_of(p0) if (rev and rev > 0) else None
    ar_ratio = (ar / annual_rev) if (ar is not None and annual_rev and annual_rev > 0) else None
    if ind_ok and ar_ratio is not None and ind_stats.get("ar_med"):
        med, p75 = ind_stats["ar_med"], ind_stats.get("ar_p75")
        if ar_ratio > 0.30 and ar_ratio > (p75 or 0) and ar_ratio > med * 1.5:
            add("R7", "应收占比显著高于同业", "medium",
                round(ar_ratio - med, 3),
                "应收/年化营收 > 行业中位 1.5 倍, 且 > 行业 75 分位与 30% 绝对线",
                p0.isoformat(),
                f"应收/年化营收 {_pct(ar_ratio)} vs {industry} 中位 {_pct(med)}"
                f"（P75 {_pct(p75)}，行业样本 {ind_stats['n']} 只）",
                "回款条件弱于同业, 收入质量与坏账风险高于同行")

    # R8 毛利率显著高于同业且应收同样偏高（高毛利不转化为现金, 是最常见的收入虚增形态）
    if ind_ok and gm is not None and ar_ratio is not None:
        gmed, gp90 = ind_stats.get("gm_med"), ind_stats.get("gm_p90")
        amed = ind_stats.get("ar_med")
        if (
            gmed is not None and gp90 is not None and amed
            and gm - gmed > 0.30
            and gm > gp90
            and ar_ratio > amed * 1.2
        ):
            add("R8", "毛利率显著高于同业且应收偏高", "medium",
                round(gm - gmed, 3),
                "毛利率 > 行业中位 +30pct 且 > P90, 同时应收占比 > 行业中位 1.2 倍",
                p0.isoformat(),
                f"毛利率 {_pct(gm)} vs {industry} 中位 {_pct(gmed)}（P90 {_pct(gp90)}）；"
                f"应收/营收 {_pct(ar_ratio)} vs 中位 {_pct(amed)}",
                "高毛利没有换来现金, 收入确认可能提前或虚增, 需核对验收与结算条款")

    if not imap:
        gaps.append("缺少行业分类表 ext_hy_em, 同业对比规则(R7/R8)未启用")
    elif industry is None:
        gaps.append("该标的未匹配到行业分类, 同业对比规则跳过")

    if not cf:
        gaps.append("缺少现金流量表")
    if not inc1:
        gaps.append("缺少去年同期数据，跨期规则只跑单期口径")

    if ni is not None and ni < 0:
        # 亏损标的不套用"盈利含金量"评分：CFO/NI 等规则在净利为负时没有经济含义，
        # 强行算分只会给出"低风险"的误导结论。仅保留结构性疑点，单独标注 level=loss。
        score, level = None, "loss"
        gaps.append("当期净利润为负，红旗评分不适用，仅列出结构性疑点")
    else:
        score = 100
        for f in flags:
            score -= WEIGHTS.get(f["level"], 0)
        score = max(score, 0)
        level = "low" if score >= LEVEL_CUT["low"] else ("medium" if score >= LEVEL_CUT["medium"] else "high")

    return {
        "symbol": symbol,
        "as_of": p0.isoformat(),
        "score": score,
        "level": level,
        "flags": flags,
        "data_gaps": gaps,
        "disclaimer": "规则预筛仅标记疑点，不构成造假认定，需结合附注与公告核查",
    }
