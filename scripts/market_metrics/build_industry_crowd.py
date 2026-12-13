"""行业拥挤度：逐日按同花顺行业聚合成交额与涨跌幅，算集中度/离散度/领涨行业切换。

产物：/app/data/market_metrics/industry_crowd.parquet
列：date, ind_conc5, ind_dispersion, ind_top1, ind_top1_switch, ind_top5_names
"""
import glob
from pathlib import Path

import polars as pl

OUT = Path("/app/data/market_metrics")
OUT.mkdir(parents=True, exist_ok=True)

hy = (
    pl.read_parquet("/app/data/ext_data/ext_hy_ths/part.parquet")
    .select(["symbol", "所属同花顺行业"])
    .rename({"所属同花顺行业": "industry"})
    .drop_nulls()
    .unique(subset=["symbol"])
)
print(f"[hy] 映射 {hy.height} 只")

files = sorted(glob.glob("/app/data/kline_daily_enriched/**/*.parquet", recursive=True))
files.sort(key=lambda p: p.split("date=")[1][:10])

prev: dict[str, float] = {}
prev_top1: str | None = None
rows: list[dict] = []

for i, f in enumerate(files):
    d = pl.read_parquet(f, columns=["symbol", "date", "close", "amount"]).join(hy, on="symbol", how="left")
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
        disp = float(agg["pct"].drop_nulls().std()) if agg["pct"].drop_nulls().len() > 1 else None
        top1 = agg["industry"][0]
        switch = 0 if prev_top1 is None else int(top1 != prev_top1)
        prev_top1 = top1
        rows.append({"date": date, "ind_conc5": conc5, "ind_dispersion": disp,
                     "ind_top1": top1, "ind_top1_switch": switch,
                     "ind_top5_names": "、".join(agg.head(5)["industry"].to_list())})
    prev.update(dict(zip(d["symbol"].to_list(), d["close"].to_list())))
    if (i + 1) % 500 == 0:
        print(f"[progress] {i + 1}/{len(files)} last={date}", flush=True)

df = pl.DataFrame(rows, schema={
    "date": pl.Date, "ind_conc5": pl.Float64, "ind_dispersion": pl.Float64,
    "ind_top1": pl.String, "ind_top1_switch": pl.Int8, "ind_top5_names": pl.String,
}).sort("date")
df.write_parquet(OUT / "industry_crowd.parquet")
print(f"INDUSTRY DONE rows={df.height} {df['date'].min()} -> {df['date'].max()}")
