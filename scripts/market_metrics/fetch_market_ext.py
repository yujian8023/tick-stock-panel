"""抓取市场指标所需外部序列：指数日K（东财）、10Y 国债、沪深300 月频 PE。

产物：/app/data/market_metrics/ext/*.parquet
"""
from pathlib import Path

import akshare as ak
import polars as pl
import pandas as pd

OUT = Path("/app/data/market_metrics/ext")
OUT.mkdir(parents=True, exist_ok=True)

INDEX_JOBS = [
    ("000922", "csi_div"),      # 中证红利
    ("000300", "hs300"),        # 沪深300
    ("000852", "csi1000"),      # 中证1000
    ("000058", "allshare_value"),   # 全指价值
    ("000057", "allshare_growth"),  # 全指成长
]


def fetch_index(code: str, name: str) -> None:
    raw = ak.index_zh_a_hist(symbol=code, period="daily", start_date="20050101", end_date="20261231")
    raw = raw.rename(columns={"日期": "date", "收盘": "close", "成交额": "amount", "涨跌幅": "pct"})
    raw["date"] = pd.to_datetime(raw["date"]).dt.date
    df = pl.from_pandas(raw[["date", "close", "amount", "pct"]])
    df = df.with_columns([
        pl.lit(code).alias("code"),
        pl.lit(name).alias("symbol"),
        pl.col("date").cast(pl.Date),
        pl.col("close").cast(pl.Float64),
        pl.col("amount").cast(pl.Float64),
        pl.col("pct").cast(pl.Float64),
    ]).sort("date")
    df.write_parquet(OUT / f"{name}.parquet")
    print(f"[index] {name} {code}: rows={df.height} {df['date'].min()} -> {df['date'].max()}")


def fetch_bond() -> None:
    raw = ak.bond_zh_us_rate(start_date="20050101")
    raw = raw.rename(columns={"日期": "date", "中国国债收益率10年": "cn10y"})
    raw["date"] = pd.to_datetime(raw["date"]).dt.date
    raw["cn10y"] = pd.to_numeric(raw["cn10y"], errors="coerce")
    df = pl.from_pandas(raw[["date", "cn10y"]]).drop_nulls()
    df = df.with_columns(pl.col("date").cast(pl.Date), pl.col("cn10y").cast(pl.Float64)).sort("date")
    df.write_parquet(OUT / "cn10y.parquet")
    print(f"[bond] cn10y: rows={df.height} {df['date'].min()} -> {df['date'].max()} last={df['cn10y'][-1]}")


def fetch_hs300_pe() -> None:
    raw = ak.stock_index_pe_lg(symbol="沪深300")
    raw = raw.rename(columns={"日期": "date", "滚动市盈率": "pe_ttm", "指数": "index_level"})
    raw["date"] = pd.to_datetime(raw["date"]).dt.date
    for c in ("pe_ttm", "index_level"):
        raw[c] = pd.to_numeric(raw[c], errors="coerce")
    df = pl.from_pandas(raw[["date", "pe_ttm", "index_level"]]).drop_nulls(subset=["pe_ttm"])
    df = df.with_columns(pl.col("date").cast(pl.Date),
                         pl.col("pe_ttm").cast(pl.Float64),
                         pl.col("index_level").cast(pl.Float64)).sort("date")
    df.write_parquet(OUT / "hs300_pe.parquet")
    print(f"[pe] hs300: rows={df.height} {df['date'].min()} -> {df['date'].max()} last_pe={df['pe_ttm'][-1]}")


if __name__ == "__main__":
    for code, nm in INDEX_JOBS:
        try:
            fetch_index(code, nm)
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] index {nm}: {type(exc).__name__}: {str(exc)[:160]}")
    try:
        fetch_bond()
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] bond: {type(exc).__name__}: {str(exc)[:160]}")
    try:
        fetch_hs300_pe()
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] pe: {type(exc).__name__}: {str(exc)[:160]}")
    print("FETCH DONE")
