"""行业拥挤度: 逐日按同花顺行业聚合, 计算成交额集中度/离散度/领涨行业切换。

产物: {data_dir}/market_metrics/industry_crowd.parquet
列: date, ind_conc5, ind_dispersion, ind_top1, ind_top1_switch, ind_top5_names

ind_top5_names 是当日成交额前 5 行业的名称，按成交额降序以「、」连接，
供前端在「前5行业成交占比」曲线悬停时显示当时是哪 5 个行业撑起集中度。

原为 scripts/market_metrics/build_industry_crowd.py 手工脚本, 收编为服务层供
market_metrics_sync 每交易日调用。全量重算 5,306 天约 60s。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import polars as pl

logger = logging.getLogger(__name__)


def _load_industry_map(data_dir: Path) -> pl.DataFrame:
    hy_p = data_dir / "ext_data" / "ext_hy_ths" / "part.parquet"
    if not hy_p.exists():
        return pl.DataFrame(schema={"symbol": pl.String, "industry": pl.String})
    return (
        pl.read_parquet(hy_p)
        .select(["symbol", "所属同花顺行业"])
        .rename({"所属同花顺行业": "industry"})
        .drop_nulls()
        .unique(subset=["symbol"])
    )


def build(data_dir: Path) -> pl.DataFrame:
    """纯计算, 不落盘。返回 date/ind_conc5/ind_dispersion/ind_top1/ind_top1_switch/ind_top5_names。"""
    data_dir = Path(data_dir)
    hy = _load_industry_map(data_dir)
    files = sorted(
        (data_dir / "kline_daily_enriched").glob("date=*/part.parquet"),
        key=lambda p: p.parent.name,
    )
    if not files:
        return pl.DataFrame()

    prev: dict[str, float] = {}
    prev_top1: str | None = None
    rows: list[dict] = []

    for f in files:
        d = (
            pl.read_parquet(f, columns=["symbol", "date", "close", "amount"])
            .join(hy, on="symbol", how="left")
        )
        if not prev:
            d = d.with_columns(pl.lit(None, dtype=pl.Float64).alias("prev_close"))
        else:
            prev_df = pl.DataFrame(
                {"symbol": list(prev.keys()), "prev_close": list(prev.values())},
                schema={"symbol": pl.String, "prev_close": pl.Float64},
            )
            d = d.join(prev_df, on="symbol", how="left")
        d = d.with_columns(
            pl.when(pl.col("prev_close").is_not_null() & (pl.col("prev_close") > 0))
            .then((pl.col("close") / pl.col("prev_close") - 1) * 100)
            .otherwise(None)
            .alias("pct")
        )
        agg = (
            d.filter(pl.col("industry").is_not_null())
            .group_by("industry")
            .agg([pl.col("amount").sum().alias("amt"), pl.col("pct").mean().alias("pct")])
            .sort("amt", descending=True)
        )
        date = d["date"][0]
        if agg.height > 0:
            total = float(agg["amt"].sum() or 0.0)
            top5 = float(agg.head(5)["amt"].sum() or 0.0)
            conc5 = top5 / total if total > 0 else None
            pct_valid = agg["pct"].drop_nulls()
            disp = float(pct_valid.std()) if pct_valid.len() > 1 else None
            top1 = agg["industry"][0]
            switch = 0 if prev_top1 is None else int(top1 != prev_top1)
            prev_top1 = top1
            top5_names = "、".join(agg.head(5)["industry"].to_list())
            rows.append(
                {
                    "date": date,
                    "ind_conc5": conc5,
                    "ind_dispersion": disp,
                    "ind_top1": top1,
                    "ind_top1_switch": switch,
                    "ind_top5_names": top5_names,
                }
            )
        prev = {s: float(c) for s, c in zip(d["symbol"].to_list(), d["close"].to_list()) if c}

    return pl.DataFrame(rows)


def rebuild(data_dir: Path) -> dict:
    """全量重算并原子替换产业拥挤度表。"""
    data_dir = Path(data_dir)
    out = data_dir / "market_metrics" / "industry_crowd.parquet"
    df = build(data_dir)
    if df.is_empty():
        logger.warning("industry_crowd: no rows built, keep existing")
        return {"rows": 0, "skipped": "empty"}
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    df.write_parquet(tmp)
    os.replace(tmp, out)
    logger.info("industry_crowd rebuilt: rows=%s end=%s", df.height, df["date"].max())
    return {"rows": df.height, "end": str(df["date"].max())}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    import json

    from app.config import settings

    print(json.dumps(rebuild(Path(settings.data_dir)), ensure_ascii=False))
