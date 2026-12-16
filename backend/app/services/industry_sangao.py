"""公司三高口径：高增长 / 高毛利 / 高净利。

定位（对应 docs/industry-chain-module-ia.md 7.4 P1）：
- 只看本地 ``data/financials/metrics/part.parquet`` 里**最新报告期**的三个事实列，
  不预测、不给估值结论、不产出买卖信号；
- 阈值沿用参考站口径：毛利 ≥ 50%、净利 ≥ 25%、营收同比 ≥ 20%；
- 缺财务的标的一律标 ``none``，绝不填 0 参与统计。

档位：
- ``true3`` 真三高（三项全过）
- ``quasi2`` 准三高（差一项）
- ``single1`` 单项（只过一项）
- ``fail0`` 不及格（三项都不过）
- ``none`` 无财务
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Iterable

import polars as pl

logger = logging.getLogger(__name__)

SANGAO_THRESHOLDS: dict[str, float] = {
    "gross_margin": 50.0,
    "net_margin": 25.0,
    "revenue_yoy": 20.0,
}

_CN = {
    "gross_margin": "毛利",
    "net_margin": "净利",
    "revenue_yoy": "增速",
}

TIER_LABEL = {
    "true3": "真三高",
    "quasi2": "准三高",
    "single1": "单项",
    "fail0": "不及格",
    "none": "无财务",
}


def load_latest_metrics(data_dir: Path | str | None) -> dict[str, dict[str, Any]]:
    """返回 {symbol: {period, gross_margin, net_margin, revenue_yoy}}。

    文件缺失或列不全时返回空字典，调用方据此把全部标的标为 ``none``。
    """
    if data_dir is None:
        return {}
    path = Path(data_dir) / "financials" / "metrics" / "part.parquet"
    if not path.exists():
        return {}
    try:
        frame = pl.read_parquet(path)
    except Exception as exc:  # pragma: no cover - 读取失败只在日志里体现
        logger.warning("读取财务指标快照失败: %s", exc)
        return {}
    needed = {"symbol", "period_end", *SANGAO_THRESHOLDS}
    if not needed.issubset(set(frame.columns)):
        logger.warning("财务指标快照缺列: %s", sorted(needed - set(frame.columns)))
        return {}
    latest = (
        frame.select(["symbol", "period_end", *SANGAO_THRESHOLDS])
        .filter(pl.col("symbol").is_not_null())
        .sort(["symbol", "period_end"])
        .group_by("symbol")
        .agg([pl.col(c).last().alias(c) for c in ("period_end", *SANGAO_THRESHOLDS)])
    )
    out: dict[str, dict[str, Any]] = {}
    for row in latest.iter_rows(named=True):
        out[str(row["symbol"]).upper()] = {
            "period": str(row["period_end"])[:10],
            "gross_margin": _num(row["gross_margin"]),
            "net_margin": _num(row["net_margin"]),
            "revenue_yoy": _num(row["revenue_yoy"]),
        }
    return out


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def grade(metrics: dict[str, Any] | None) -> dict[str, Any]:
    """按三项阈值给一个档位，并说明缺哪一项。"""
    if not metrics:
        return {
            "tier": "none",
            "label": TIER_LABEL["none"],
            "pass_count": 0,
            "passes": {},
            "gaps": [f"{_CN[k]}无数据" for k in SANGAO_THRESHOLDS],
            "period": None,
            "metrics": {k: None for k in SANGAO_THRESHOLDS},
        }
    passes: dict[str, bool] = {}
    for key, threshold in SANGAO_THRESHOLDS.items():
        value = metrics.get(key)
        passes[key] = value is not None and value >= threshold
    count = sum(1 for v in passes.values() if v)
    tier = {3: "true3", 2: "quasi2", 1: "single1", 0: "fail0"}[count]
    gaps = []
    for key, threshold in SANGAO_THRESHOLDS.items():
        value = metrics.get(key)
        if passes[key]:
            continue
        if value is None:
            gaps.append(f"{_CN[key]}无数据")
        else:
            gaps.append(f"{_CN[key]}{value:g}%低于{threshold:g}%")
    return {
        "tier": tier,
        "label": TIER_LABEL[tier],
        "pass_count": count,
        "passes": passes,
        "gaps": gaps,
        "period": metrics.get("period"),
        "metrics": {
            "gross_margin": metrics.get("gross_margin"),
            "net_margin": metrics.get("net_margin"),
            "revenue_yoy": metrics.get("revenue_yoy"),
        },
    }


def attach(rows: Iterable[dict[str, Any]], metrics: dict[str, dict[str, Any]]) -> None:
    """给公司行就地挂上 sangao 字段（symbol 大小写不敏感）。"""
    for row in rows:
        key = str(row.get("symbol", "")).upper()
        row["sangao"] = grade(metrics.get(key))


def summarize(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """环节/整链的三高分布：档位计数 + 三项各自过线家数。"""
    counts = {k: 0 for k in TIER_LABEL}
    pass_counts = {k: 0 for k in SANGAO_THRESHOLDS}
    listed = 0
    for row in rows:
        info = row.get("sangao") or {}
        tier = info.get("tier", "none")
        counts[tier] = counts.get(tier, 0) + 1
        passes = info.get("passes") or {}
        for key in SANGAO_THRESHOLDS:
            if passes.get(key):
                pass_counts[key] += 1
        if tier != "none":
            listed += 1
    return {
        "tiers": counts,
        "pass_counts": pass_counts,
        "with_financials": listed,
    }
