"""市场指标库服务 — 分类元数据、分位/信号计算、序列读取。

数据来源：`<data_dir>/market_metrics/market_metrics.parquet`（日频宽表，2005-01-04 起）。
分位口径：
- 滚动分位（近 1,250 交易日 ≈ 5 年）用于信号，不引入未来信息；
- 全样本分位仅作历史参照（含未来信息，不做信号）。
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from pathlib import Path

import numpy as np
import polars as pl

ROLL_WINDOW = 1250
MIN_SAMPLES = 120
SPARK_POINTS = 60

# 相关性面板：只看 20 日变化，避免两条趋势线制造伪相关
CORR_LAG = 20
CORR_START = "2020-01-01"      # 科创综指起点，六序列共同窗口从这里开始
CORR_PRE_END = "2019-12-31"     # 「2019 年前」参照期
CORR_RECENT = 500               # 近期滚动窗口（约两年）

CATEGORIES: list[dict] = [
    {"key": "trap", "name": "逃顶抄底", "desc": "情绪宽度、估值性价比的共振读数"},
    {"key": "style", "name": "风格轮动", "desc": "红利/成长、大小盘、价值/成长比值"},
    {"key": "trend", "name": "波动率与趋势", "desc": "指数位置与回撤"},
    {"key": "flow", "name": "资金与流动性", "desc": "成交额结构、ETF 净申购"},
    {"key": "crowd", "name": "行业拥挤度", "desc": "行业集中度与分化"},
]

# heat: +1 数值越高越"过热"; -1 数值越高越"偏冷/便宜"; 0 只展示分位不给冷热信号
METRICS: list[dict] = [
    {"key": "above_ma20_pct", "cat": "trap", "name": "站上MA20占比", "unit": "%", "heat": 1, "digits": 1,
     "scale": 100, "desc": "收盘价站上 20 日均线的个股占比", "since": "2005",
     "overlay": "sh_close", "overlay_name": "上证综指"},
    {"key": "erp", "cat": "trap", "name": "股债性价比", "unit": "%", "heat": -1, "digits": 2,
     "desc": "沪深300 盈利收益率 − 10年期国债收益率，越高越便宜", "since": "2005-04",
     "overlay": "sh_close", "overlay_name": "上证综指"},
    {"key": "div_growth", "cat": "style", "name": "红利/成长", "unit": "", "heat": 0, "digits": 3,
     "desc": "中证红利 ÷ 创业板指，上行代表红利占优", "since": "2010-06",
     "overlays": [{"col": "csi_div_close", "name": "中证红利"}, {"col": "cyb_close", "name": "创业板指"}, {"col": "sh_close", "name": "上证综指"}]},
    {"key": "large_small", "cat": "style", "name": "大盘/小盘", "unit": "", "heat": 0, "digits": 3,
     "desc": "沪深300 ÷ 中证1000，上行代表大盘占优", "since": "2005",
     "overlays": [{"col": "hs300_close", "name": "沪深300"}, {"col": "csi1000_close", "name": "中证1000"}]},
    {"key": "value_growth", "cat": "style", "name": "价值/成长", "unit": "", "heat": 0, "digits": 3,
     "desc": "全指价值 ÷ 全指成长", "since": "2010",
     "overlays": [{"col": "value_close", "name": "全指价值"}, {"col": "growth_close", "name": "全指成长"}]},
    {"key": "ma60_dev", "cat": "trend", "name": "距MA60偏离", "unit": "%", "heat": 1, "digits": 1,
     "scale": 100, "desc": "上证收盘相对 60 日均线的偏离度", "since": "2005",
     "overlay": "sh_close", "overlay_name": "上证综指"},
    {"key": "ma250_dev", "cat": "trend", "name": "距MA250偏离", "unit": "%", "heat": 1, "digits": 1,
     "scale": 100, "desc": "上证收盘相对 250 日均线的偏离度", "since": "2006",
     "overlay": "sh_close", "overlay_name": "上证综指",
     # 同量纲对照（共用左轴）：短周期偏离，便于与长周期偏离直接比高低
     "compare": {"col": "ma60_dev", "name": "MA60偏离", "unit": "%", "scale": 100, "digits": 1}},
    {"key": "dd250", "cat": "trend", "name": "距250日高点回撤", "unit": "%", "heat": -1, "digits": 1,
     "scale": 100, "desc": "相对近 250 日最高收盘的回撤，负值越深越冷", "since": "2006",
     "overlay": "sh_close", "overlay_name": "上证综指"},
    {"key": "amount_yi", "cat": "flow", "name": "全A成交额", "unit": "亿", "heat": 1, "digits": 0,
     "desc": "当日全市场成交金额；绝对规模随市场扩容长期增长，跨期冷热看近5年分位",
     "since": "2005",
     "overlay": "sh_close", "overlay_name": "上证综指",
     # 5年分位已由卡片「冷热分位」条展示，这里不再重复，只补卡片缺的年量能
     "extras": [
         {"key": "amount_ratio250", "label": "年量能", "digits": 2, "unit": "x"},
     ],
     # 抽屉内可切换的归一化视图：同一张卡不动绝对口径，另给跨期可比的尺子
     "variants": [
         {"key": "amount_pct5y", "name": "近5年分位", "unit": "%", "digits": 0, "bands": [20, 80]},
         {"key": "amount_ratio250", "name": "年量能倍数", "unit": "x", "digits": 2, "bands": [1.0]},
     ]},
    {"key": "tc_top5_share", "cat": "flow", "name": "前5%成交占比", "unit": "%", "heat": 1, "digits": 1,
     "desc": "成交额排名前 5% 的个股（每日约 250~280 只）成交额合计占全 A 的比重，越高代表资金越向头部集中、越不扩散",
     "since": "2005",
     "overlays": [{"col": "sh_close", "name": "上证综指"},
                  {"col": "hs300_close", "name": "沪深300"},
                  {"col": "csi1000_close", "name": "中证1000"},
                  {"col": "cyb_close", "name": "创业板指"},
                  {"col": "kc_close", "name": "科创综指"}],
     "extras": [
         {"key": "tc_top1_share", "label": "前1%", "digits": 1, "unit": "%"},
         {"key": "tc_top5_n", "label": "家数", "digits": 0, "unit": "只"},
         {"key": "tc_tail50_share", "label": "后50%", "digits": 1, "unit": "%"},
         {"key": "tc_head_mult", "label": "头部/中位", "digits": 1, "unit": "x"},
     ],
     "correlation": True},
    {"key": "etf_net_sub_yi", "cat": "flow", "name": "沪市核心ETF净申购", "unit": "亿", "heat": 0, "digits": 0,
     "desc": "16 只沪市核心 ETF 当日一级市场净申购（份额变化×单位净值），正为净申购、负为净赎回；仅沪市口径。绝对额随 ETF 规模扩张而失真，跨期看净申购率（净申购 ÷ 前一日篮子规模）", "since": "2015",
     "overlay": "sh_close", "overlay_name": "上证综指",
     "extras": [
         {"key": "etf_net_sub_5d", "label": "5日", "digits": 0, "unit": "亿", "signed": True},
         {"key": "etf_net_sub_pct_aum", "label": "占规模", "digits": 2, "unit": "%", "signed": True},
         {"key": "etf_net_sub_pos_pct", "label": "正申购", "digits": 0, "unit": "%"},
         {"key": "etf_aum_yi", "label": "规模", "digits": 0, "unit": "亿"},
     ],
     # 绝对额不可跨期比：抽屉里提供规模归一后的净申购率与正申购广度
     "variants": [
         {"key": "etf_net_sub_pct_aum", "name": "净申购率", "unit": "%", "digits": 2, "bands": [-1.0, 1.0]},
         {"key": "etf_net_sub_pos_pct", "name": "正申购占比", "unit": "%", "digits": 0, "bands": [20, 80]},
     ]},
    {"key": "ind_conc5", "cat": "crowd", "name": "前5行业成交占比", "unit": "%", "heat": 1, "digits": 1,
     "scale": 100, "desc": "成交额前 5 行业占全市场比重，越高越集中", "since": "2005",
     "overlay": "sh_close", "overlay_name": "上证综指",
     # 每日前 5 行业名单，随序列返回供图表 tooltip 展示
     "annotations": "ind_top5_names"},
    {"key": "ind_dispersion", "cat": "crowd", "name": "行业涨跌离散度", "unit": "", "heat": 0, "digits": 2,
     "desc": "各行业平均涨跌幅的截面标准差", "since": "2005"},
]

METRIC_MAP = {m["key"]: m for m in METRICS}
CATEGORY_MAP = {c["key"]: c for c in CATEGORIES}
# 参与"逃顶抄底"共振读数的指标（heat != 0 且属于 trap 类）
READOUT_KEYS = [m["key"] for m in METRICS if m["cat"] == "trap" and m["heat"] != 0]


def file_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "market_metrics" / "market_metrics.parquet"


def load_metrics(data_dir: str | Path) -> pl.DataFrame:
    p = file_path(data_dir)
    if not p.exists():
        return pl.DataFrame()
    df = pl.read_parquet(p).sort("date")
    if "ind_top1_switch" in df.columns:
        df = df.with_columns(
            pl.col("ind_top1_switch").fill_null(0).rolling_sum(20).alias("ind_switch_20")
        )
    return df


def _pctile(vals: list[float], v: float) -> float | None:
    if not vals:
        return None
    return round(100.0 * sum(1 for x in vals if x <= v) / len(vals), 0)


def _quantile(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    idx = int(round(q * (len(s) - 1)))
    idx = max(0, min(len(s) - 1, idx))
    return round(s[idx], 4)


def _signal(heat_pct: float | None) -> tuple[str, str]:
    """返回 (文案, 级别)。级别：hot / warm / neutral / cool / cold。"""
    if heat_pct is None:
        return "—", "neutral"
    if heat_pct >= 90:
        return "过热", "hot"
    if heat_pct >= 80:
        return "偏热", "warm"
    if heat_pct <= 10:
        return "冰点", "cold"
    if heat_pct <= 20:
        return "偏冷", "cool"
    return "中性", "neutral"


def _metric_payload(vals_all: list[float], meta: dict, dates: list | None = None) -> dict | None:
    """dates 与 vals_all 一一对应；用于回传该指标自身最新有效值的日期（各指标尾部日期可能不同）。"""
    if not vals_all:
        return None
    cur = vals_all[-1]
    as_of = str(dates[-1]) if dates else None
    win = vals_all[-ROLL_WINDOW:] if len(vals_all) > ROLL_WINDOW else vals_all
    has_win = len(win) >= MIN_SAMPLES
    pct_roll = _pctile(win, cur) if has_win else None
    pct_all = _pctile(vals_all, cur)
    p10 = _quantile(win if has_win else vals_all, 0.10)
    p50 = _quantile(win if has_win else vals_all, 0.50)
    p90 = _quantile(win if has_win else vals_all, 0.90)
    digits = int(meta.get("digits", 2))
    scale = float(meta.get("scale", 1.0))
    p10 = round(p10 * scale, digits) if p10 is not None else None
    p50 = round(p50 * scale, digits) if p50 is not None else None
    p90 = round(p90 * scale, digits) if p90 is not None else None
    spark = [round(v * scale, digits) for v in vals_all[-SPARK_POINTS:]]
    heat = int(meta.get("heat", 0))
    heat_pct = None
    if pct_roll is not None and heat != 0:
        heat_pct = pct_roll if heat > 0 else round(100 - pct_roll, 0)
    sig, level = _signal(heat_pct)
    return {
        "key": meta["key"],
        "name": meta["name"],
        "desc": meta.get("desc", ""),
        "unit": meta.get("unit", ""),
        "digits": digits,
        "heat": heat,
        "value": round(cur * scale, digits),
        "as_of": as_of,
        "pct_roll": pct_roll,
        "pct_all": pct_all,
        "heat_pct": heat_pct,
        "signal": sig,
        "signal_level": level,
        "p10": p10,
        "p50": p50,
        "p90": p90,
        "samples": len(vals_all),
        "spark": spark,
        "since": meta.get("since", ""),
    }


def _updated_at(data_dir: str | Path) -> str | None:
    """指标宽表的写入时刻(本地时间), 供页面标注「这份读数什么时候算出来的」。"""
    p = file_path(data_dir)
    if not p.exists():
        return None
    return datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")


def _extra_text(rows: list[dict], spec: dict) -> dict | None:
    """副指标取最新有效值，格式化后随主卡返回（不单独占卡）。"""
    for r in reversed(rows):
        v = r.get(spec["key"])
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        digits = int(spec.get("digits", 2))
        unit = str(spec.get("unit", ""))
        text = f"{f:+.{digits}f}" if spec.get("signed") else f"{f:.{digits}f}"
        return {"label": str(spec.get("label", spec["key"])), "text": f"{text}{unit}"}
    return None


# 相关性面板的参与序列：主序列变化 + 五条指数（与 chart overlays 同口径）
CORR_INDICES: list[tuple[str, str, str]] = [
    ("sh_close", "上证综指", "上证"),
    ("hs300_close", "沪深300", "沪深300"),
    ("csi1000_close", "中证1000", "中证1000"),
    ("cyb_close", "创业板指", "创业板"),
    ("kc_close", "科创综指", "科创综指"),
]


def _pair_corr(a: list[float], b: list[float]) -> float | None:
    if len(a) < 60:
        return None
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if x.std() == 0 or y.std() == 0:
        return None
    v = round(float(np.corrcoef(x, y)[0, 1]), 2)
    return 0.0 if abs(v) < 0.005 else v  # 避免前端出现 "-0.00"


def _tc_correlation(df: pl.DataFrame) -> dict | None:
    """前5%成交占比 与 五条指数的 20 日变化相关矩阵（同期，不含前视）。

    分三段：2019 年前（各指数自有历史）、2020 起共同窗口（科创综指加入，主图）、
    近 500 日（约两年）。占比与指数同时取 20 日变化，避免水平值共同趋势造成的伪相关。
    """
    if "tc_top5_share" not in df.columns:
        return None
    if any(c not in df.columns for c, _, _ in CORR_INDICES):
        return None
    d = df.select(
        [pl.col("date"), pl.col("tc_top5_share").cast(pl.Float64, strict=False).alias("tc")]
        + [pl.col(c).cast(pl.Float64, strict=False).alias("x_" + c) for c, _, _ in CORR_INDICES]
    ).with_columns(
        [(pl.col("tc") - pl.col("tc").shift(CORR_LAG)).alias("d20")]
        + [
            ((pl.col("x_" + c) / pl.col("x_" + c).shift(CORR_LAG) - 1) * 100).alias("r_" + c)
            for c, _, _ in CORR_INDICES
        ]
    )
    base = d.select(["date", "d20"] + ["r_" + c for c, _, _ in CORR_INDICES]).drop_nulls(subset=["d20"])
    if base.height < 250:
        return None

    def matrix_of(frame: pl.DataFrame) -> list[list[float]]:
        arr = frame.select(["d20"] + ["r_" + c for c, _, _ in CORR_INDICES]).to_numpy()
        c = np.corrcoef(arr, rowvar=False)
        return [[(0.0 if abs(v) < 0.005 else round(float(v), 2)) for v in row] for row in c]

    win = base.filter(pl.col("date") >= pl.lit(CORR_START).str.to_date()).drop_nulls()
    if win.height < 250:
        return None
    rec = win.tail(CORR_RECENT)
    pre = base.filter(pl.col("date") <= pl.lit(CORR_PRE_END).str.to_date())

    def corr_col(frame: pl.DataFrame, col: str) -> float | None:
        sub = frame.select(["d20", col]).drop_nulls()
        return _pair_corr(sub["d20"].to_list(), sub[col].to_list())

    items = [
        {
            "name": name,
            "short": short,
            "pre2020": corr_col(pre, "r_" + c),
            "window2020": corr_col(win, "r_" + c),
            "recent500": corr_col(rec, "r_" + c),
        }
        for c, name, short in CORR_INDICES
    ]

    return {
        "window": {
            "start": str(win["date"][0]),
            "end": str(win["date"][-1]),
            "n": win.height,
        },
        "recent": {
            "days": CORR_RECENT,
            "start": str(rec["date"][0]),
            "end": str(rec["date"][-1]),
            "n": rec.height,
        },
        "vars": [
            {"key": "d20", "name": "占比Δ20", "short": "占比Δ20"},
            *[{"key": c, "name": name, "short": short} for c, name, short in CORR_INDICES],
        ],
        "matrix": matrix_of(win),
        "items": items,
    }


def build_overview(data_dir: str | Path) -> dict:
    df = load_metrics(data_dir)
    updated_at = _updated_at(data_dir)
    if df.is_empty():
        return {
            "as_of": None, "updated_at": updated_at,
            "categories": [], "readout": None, "coverage": None,
        }

    rows = df.to_dicts()
    as_of = str(rows[-1]["date"])
    cats: list[dict] = []
    by_cat: dict[str, list[dict]] = {c["key"]: [] for c in CATEGORIES}
    for meta in METRICS:
        pairs = [(str(r["date"]), r[meta["key"]]) for r in rows if r.get(meta["key"]) is not None]
        vals = [v for _, v in pairs]
        payload = _metric_payload(vals, meta, [d for d, _ in pairs])
        if payload:
            extras = [e for e in (_extra_text(rows, spec) for spec in meta.get("extras", [])) if e]
            if extras:
                payload["extras"] = extras
            # 归一化分项的最新值：供前端「顶底命中」按原始阈值判定（如年量能≤0.6x）
            for spec in meta.get("variants", []):
                k = spec["key"]
                vs = [r.get(k) for r in rows if r.get(k) is not None]
                if vs:
                    payload.setdefault("variant_values", {})[k] = round(
                        float(vs[-1]), int(spec.get("digits", 2)))
            by_cat[meta["cat"]].append(payload)

    for c in CATEGORIES:
        items = by_cat[c["key"]]
        if items:
            cats.append({**c, "metrics": items})

    trap_items = [m for m in by_cat["trap"] if m["heat_pct"] is not None]
    readout = None
    if trap_items:
        heat_avg = round(sum(m["heat_pct"] for m in trap_items) / len(trap_items), 0)
        cold_avg = round(100 - heat_avg, 0)
        # 冷热对称读数：哪一侧越过 75 分位即取那一侧的方向
        if cold_avg >= 90:
            label, level, dominant = "冰点", "cold", "cold"
        elif cold_avg >= 75:
            label, level, dominant = "偏冷", "cool", "cold"
        elif heat_avg >= 90:
            label, level, dominant = "过热", "hot", "hot"
        elif heat_avg >= 75:
            label, level, dominant = "偏热", "warm", "hot"
        else:
            label, level, dominant = "中性", "neutral", "neutral"
        readout = {
            "heat": heat_avg,
            "cold": cold_avg,
            "level": level,
            "signal": label,
            "dominant": dominant,
            "count": len(trap_items),
        }

    return {
        "as_of": as_of,
        "updated_at": updated_at,
        "categories": cats,
        "readout": readout,
        "coverage": {"rows": df.height, "start": str(rows[0]["date"]), "end": as_of},
    }


def build_topbot_history(data_dir: str | Path, days: int = 250) -> dict:
    """逐日「顶底命中」原料：各指标当日 5 年滚动分位 + 归一化分项原始值。

    只回传最近 N 个交易日，前端用 `marketSignalTriggers.ts` 的同一套档位判定，
    避免后端再维护一份阈值配置。返回的 pcts 与概览里的 `pct_roll` 同口径：
    窗口为截至当日的最近 1,250 个有效值，最少 120 个样本。
    """
    df = load_metrics(data_dir)
    if df.is_empty():
        return {"as_of": None, "days": 0, "rows": []}

    all_dates = [str(v) for v in df["date"].to_list()]
    n = max(1, min(int(days), len(all_dates)))
    targets = all_dates[-n:]
    by_date = {d: {"date": d, "pcts": {}, "variants": {}} for d in targets}

    for meta in METRICS:
        key = meta["key"]
        if key not in df.columns:
            continue
        pairs = [
            (str(r["date"]), float(r[key]))
            for r in df.select(["date", key]).to_dicts()
            if r[key] is not None
        ]
        if not pairs:
            continue
        dates = [p[0] for p in pairs]
        vals = [p[1] for p in pairs]
        for d in targets:
            i = bisect_right(dates, d) - 1
            if i < 0 or dates[i] != d or i + 1 < MIN_SAMPLES:
                by_date[d]["pcts"][key] = None
                continue
            win = vals[max(0, i - ROLL_WINDOW + 1):i + 1]
            by_date[d]["pcts"][key] = int(round(100.0 * sum(1 for v in win if v <= vals[i]) / len(win)))

        for spec in meta.get("variants", []):
            vk = spec["key"]
            if vk not in df.columns:
                continue
            vmap = {
                str(r["date"]): r[vk]
                for r in df.select(["date", vk]).to_dicts()
                if r[vk] is not None
            }
            digits = int(spec.get("digits", 2))
            for d in targets:
                v = vmap.get(d)
                by_date[d]["variants"][vk] = round(float(v), digits) if v is not None else None

    return {"as_of": targets[-1], "days": len(targets), "rows": [by_date[d] for d in targets]}


def build_series(data_dir: str | Path, key: str, start: str | None = None,
                 end: str | None = None) -> dict:
    meta = METRIC_MAP.get(key)
    if meta is None:
        return {"metric": key, "found": False, "rows": []}
    df = load_metrics(data_dir)
    if df.is_empty():
        return {"metric": key, "found": True, "rows": [], "stats": None}
    df = df.with_columns(pl.col(key).cast(pl.Float64, strict=False).alias("_v"))
    full_rows = df.to_dicts()
    full_pairs = [(str(r["date"]), r["_v"]) for r in full_rows if r["_v"] is not None]
    # 分位与极值始终基于全样本（时间窗过滤只影响返回给前端画的点，不影响统计口径）
    payload = _metric_payload([v for _, v in full_pairs], meta, [d for d, _ in full_pairs]) or {}

    sel = df
    if start:
        sel = sel.filter(pl.col("date") >= pl.lit(start).str.to_date(strict=False))
    if end:
        sel = sel.filter(pl.col("date") <= pl.lit(end).str.to_date(strict=False))
    digits = int(meta.get("digits", 2))
    scale = float(meta.get("scale", 1.0))
    sel_rows = sel.to_dicts()
    rows = [
        {"date": str(r["date"]), "value": round(r["_v"] * scale, digits)}
        for r in sel_rows if r["_v"] is not None
    ]
    # 参照序列（如 sh_close）：只做可视化对照，不参与本指标的分位/极值统计。
    ov_key = meta.get("overlay")
    overlay = None
    if ov_key and ov_key in sel.columns:
        overlay = {
            "name": meta.get("overlay_name", ov_key),
            "rows": [
                {"date": str(r["date"]), "value": round(float(r[ov_key]), 2)}
                for r in sel_rows if r.get(ov_key) is not None
            ],
        }
    # 多基准对照（风格比值需要同时看分子/分母两条指数）
    overlays: list[dict] = []
    for item in (meta.get("overlays") or []):
        col = item.get("col")
        if not col or col not in sel.columns:
            continue
        overlays.append({
            "name": item.get("name", col),
            "rows": [
                {"date": str(r["date"]), "value": round(float(r[col]), 2)}
                for r in sel_rows if r.get(col) is not None
            ],
        })
    # 同轴对照（如 MA60 偏离 vs MA250 偏离）：同量纲，共用左轴，可直接比较高低
    compare = None
    cmp = meta.get("compare")
    if cmp and cmp.get("col") in sel.columns:
        ccol = cmp["col"]
        cscale = float(cmp.get("scale", meta.get("scale", 1.0)))
        cdigits = int(cmp.get("digits", digits))
        compare = {
            "name": cmp.get("name", ccol),
            "unit": cmp.get("unit", meta.get("unit", "")),
            "axis": "left",
            "rows": [
                {"date": str(r["date"]), "value": round(float(r[ccol]) * cscale, cdigits)}
                for r in sel_rows if r.get(ccol) is not None
            ],
        }
    # 日期→文字注解（如「前5行业成交占比」当日是哪 5 个行业），供图表 tooltip 追加一行
    annotations = None
    ann_col = meta.get("annotations")
    if ann_col and ann_col in sel.columns:
        annotations = [
            {"date": str(r["date"]), "text": str(r[ann_col])}
            for r in sel_rows if r.get(ann_col)
        ]
    # 相关性面板（仅部分指标）：基于全样本 + 指数列，与前后端展示区间无关
    correlation = _tc_correlation(df) if meta.get("correlation") else None
    # 归一化视图（如全A成交额的近5年分位 / 年量能倍数）：与主序列同日期轴，供抽屉切换
    variants: list[dict] = []
    for spec in (meta.get("variants") or []):
        col = spec.get("key")
        if not col or col not in sel.columns:
            continue
        vdigits = int(spec.get("digits", digits))
        variants.append({
            "key": col,
            "name": spec.get("name", col),
            "unit": spec.get("unit", ""),
            "bands": spec.get("bands") or [],
            "rows": [
                {"date": str(r["date"]), "value": round(float(r[col]), vdigits)}
                for r in sel_rows if r.get(col) is not None
            ],
        })
    return {
        "metric": key,
        "found": True,
        "name": meta["name"],
        "unit": meta.get("unit", ""),
        "desc": meta.get("desc", ""),
        "digits": meta.get("digits", 2),
        "rows": rows,
        "overlay": overlay,
        "overlays": overlays,
        "compare": compare,
        "annotations": annotations,
        "variants": variants,
        "correlation": correlation,
        "as_of": payload.get("as_of"),
        "stats": {k: payload.get(k) for k in ("value", "pct_roll", "pct_all", "p10", "p50", "p90", "signal", "signal_level", "heat")},
    }


def build_catalog() -> dict:
    return {
        "categories": [
            {**c, "metrics": [m for m in METRICS if m["cat"] == c["key"]]}
            for c in CATEGORIES
        ]
    }
