"""构建市场指标宽表：把 regime 情绪序列、指数比价、趋势波动、行业拥挤度合成日频表。

产物：/app/data/market_metrics/market_metrics.parquet
"""
from pathlib import Path

import polars as pl

EXT = Path("/app/data/market_metrics/ext")
OUT = Path("/app/data/market_metrics/market_metrics.parquet")

REGIME_COLS = [
    "date", "score", "limit_up", "limit_down", "up_ratio", "above_ma20_pct",
    "seal_rate", "max_consecutive", "total_amount", "avg_turnover",
    "broken_limit", "promo_rate",
]


def _pick(name: str, mapping: dict[str, str]) -> pl.DataFrame:
    d = pl.read_parquet(EXT / f"{name}.parquet")
    return d.select([pl.col(k).alias(v) for k, v in mapping.items()])


def main() -> None:
    reg = (
        pl.read_parquet("/app/data/regime_history/part.parquet")
        .select([c for c in REGIME_COLS if c in pl.read_parquet_schema("/app/data/regime_history/part.parquet")])
        .sort("date")
    )

    base = reg
    for name, mapping in [
        ("csi_div", {"date": "date", "close": "csi_div_close"}),
        ("hs300", {"date": "date", "close": "hs300_close"}),
        ("csi1000", {"date": "date", "close": "csi1000_close"}),
        ("allshare_value", {"date": "date", "close": "value_close"}),
        ("allshare_growth", {"date": "date", "close": "growth_close"}),
        ("sh", {"date": "date", "close": "sh_close"}),
        ("cyb", {"date": "date", "close": "cyb_close"}),
        ("cn10y", {"date": "date", "cn10y": "cn10y"}),
        ("hs300_pe", {"date": "date", "pe_ttm": "hs300_pe"}),
    ]:
        base = base.join(_pick(name, mapping), on="date", how="left")

    base = base.sort("date").with_columns([
        pl.col("hs300_pe").forward_fill(),   # 月频 PE 前向填充到日频
        pl.col("cn10y").forward_fill(),
    ])

    base = base.with_columns([
        # 股债性价比：沪深300 盈利收益率(%) - 10Y 国债收益率(%)
        ((1.0 / pl.col("hs300_pe")) * 100.0 - pl.col("cn10y")).alias("erp"),
        # 风格轮动比值
        (pl.col("csi_div_close") / pl.col("cyb_close")).alias("div_growth"),      # 中证红利 / 创业板指
        (pl.col("hs300_close") / pl.col("csi1000_close")).alias("large_small"),   # 沪深300 / 中证1000
        (pl.col("value_close") / pl.col("growth_close")).alias("value_growth"),   # 全指价值 / 全指成长
        (pl.col("total_amount") / 1e8).alias("amount_yi"),                        # 成交额（亿元）
        (pl.col("sh_close") / pl.col("sh_close").shift(1) - 1).alias("sh_ret"),
    ])

    base = base.with_columns([
        (pl.col("sh_ret").rolling_std(20) * (252 ** 0.5) * 100).alias("vol20"),
        (pl.col("sh_ret").rolling_std(60) * (252 ** 0.5) * 100).alias("vol60"),
        (pl.col("sh_close") / pl.col("sh_close").rolling_mean(60) - 1).alias("ma60_dev"),
        (pl.col("sh_close") / pl.col("sh_close").rolling_mean(250) - 1).alias("ma250_dev"),
        (pl.col("sh_close") / pl.col("sh_close").rolling_max(250) - 1).alias("dd250"),
        (pl.col("amount_yi") / pl.col("amount_yi").rolling_mean(20)).alias("amount_ma20_ratio"),
    ]).drop("sh_ret")

    ind = pl.read_parquet("/app/data/market_metrics/industry_crowd.parquet")
    base = base.join(ind, on="date", how="left")

    base = base.with_columns(pl.col("date").cast(pl.Date)).sort("date")
    base.write_parquet(OUT)
    print(f"METRICS DONE rows={base.height} cols={base.width} "
          f"{base['date'].min()} -> {base['date'].max()}")
    print("columns:", base.columns)


if __name__ == "__main__":
    main()
