"""外部序列（market_metrics/ext/*.parquet）的每日增量同步。

这些文件原先由一次性脚本 scripts/market_metrics/fetch_market_ext.py 生成，
没有任何更新机制，会冻结在最后一次回补日，导致依赖它们的指标在最新交易日
失真（例如 ERP 用到的 cn10y 曾停在 2026-11-06，10 天不动）。

指数类序列不在这里处理，见 market_metrics_sync.LOCAL_INDEX：那几条优先读本地
kline_index_daily。本模块只补两个本地库没有的源：

  - cn10y     中国 10 年期国债收益率（东方财富数据中心 RPTA_WEB_TREASURYYIELD）
  - hs300_pe  沪深 300 TTM 市盈率（乐咕乐股 index-basic-pe，token = md5(当天日期)）

两个接口都与旧文件同源同口径（cn10y 与历史 5461 个交易日零差异），
所以补数据不会改变历史值，只是把尾部接到最新交易日。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
from pathlib import Path

import polars as pl
import requests

logger = logging.getLogger(__name__)

DIRNAME = "market_metrics/ext"

_EM_URL = "https://datacenter.eastmoney.com/api/data/get"
_EM_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
_EM_TOKEN = "894050c76af8597a853f5b408b759f5d"
_LG_URL = "https://legulegu.com/api/stockdata/index-basic-pe"
_LG_REF = "https://legulegu.com/stockdata/sz50-ttm-lyr"
_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _ext_dir(data_dir: Path) -> Path:
    return Path(data_dir) / DIRNAME


def fetch_cn10y(max_pages: int = 2, timeout: int = 20) -> pl.DataFrame:
    """最近的 10Y 国债收益率。接口按日期倒序分页，2 页约覆盖 1000 个交易日。"""
    rows: list[dict] = []
    for page in range(1, max_pages + 1):
        params = {
            "type": "RPTA_WEB_TREASURYYIELD", "sty": "ALL", "st": "SOLAR_DATE", "sr": -1,
            "token": _EM_TOKEN, "p": page, "ps": 500, "pageNo": page, "pageNum": page,
        }
        resp = requests.get(_EM_URL, params=params, timeout=timeout, headers={"User-Agent": _UA})
        resp.raise_for_status()
        payload = resp.json().get("result") or {}
        data = payload.get("data") or []
        if not data:
            break
        rows.extend(
            {"date": str(r.get("SOLAR_DATE") or "")[:10], "cn10y": r.get("EMM00166466")}
            for r in data
        )
        if page >= int(payload.get("pages") or 1):
            break
    if not rows:
        return pl.DataFrame(schema={"date": pl.Date, "cn10y": pl.Float64})
    return (
        pl.DataFrame(rows)
        .with_columns([pl.col("date").str.to_date(), pl.col("cn10y").cast(pl.Float64, strict=False)])
        .drop_nulls()
        .sort("date")
    )


def fetch_hs300_pe(timeout: int = 20) -> pl.DataFrame:
    """沪深 300 估值（月频），取加权滚动市盈率与指数点位。

    注意口径：akshare 里的「滚动市盈率」是 addTtmPe（加权），不是 ttmPe（等权）。
    旧文件 pe_ttm 就是 addTtmPe（约 12.7），取 ttmPe 会得到约 29.6，量级完全不同。
    """
    token = hashlib.md5(dt.date.today().isoformat().encode()).hexdigest()
    sess = requests.Session()
    sess.headers.update({"User-Agent": _UA, "Referer": _LG_REF})
    sess.get(_LG_REF, timeout=timeout)  # 需要会话 cookie
    resp = sess.get(_LG_URL, params={"token": token, "indexCode": "000300.SH"}, timeout=timeout)
    resp.raise_for_status()
    data = (resp.json() or {}).get("data") or []
    if not data:
        return pl.DataFrame(schema={"date": pl.Date, "pe_ttm": pl.Float64, "index_level": pl.Float64})
    return (
        pl.DataFrame([
            {"date": str(r.get("date") or "")[:10], "pe_ttm": r.get("addTtmPe"), "index_level": r.get("close")}
            for r in data
        ])
        .with_columns([
            pl.col("date").str.to_date(),
            pl.col("pe_ttm").cast(pl.Float64, strict=False),
            pl.col("index_level").cast(pl.Float64, strict=False),
        ])
        .drop_nulls(subset=["pe_ttm"])
        .sort("date")
    )


INDEX_JOBS = (
    ("000001", "sh", 1),
    ("000300", "hs300", 1),
    ("000852", "csi1000", 1),
    ("399006", "cyb", 0),
    ("000922", "csi_div", 1),
    ("000058", "allshare_value", 1),
    ("000057", "allshare_growth", 1),
)


def fetch_index_daily(market: int, code: str, symbol: str, beg: str, timeout: int = 20) -> pl.DataFrame:
    """东财指数日 K（收盘/成交额/涨跌幅），用于 ext 兜底。market: 1=沪市, 0=深市。"""
    params = {
        "secid": f"{market}.{code}",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f53,f57,f59",  # 日期, 收盘, 成交额, 涨跌幅
        "klt": 101, "fqt": 1, "beg": beg, "end": "20500101",
    }
    resp = requests.get(_EM_KLINE_URL, params=params, timeout=timeout, headers={"User-Agent": _UA})
    resp.raise_for_status()
    data = (resp.json() or {}).get("data") or {}
    rows: list[dict] = []
    for line in data.get("klines") or []:
        parts = str(line).split(",")
        if len(parts) < 2:
            continue
        rows.append({
            "date": parts[0][:10],
            "close": parts[1],
            "amount": parts[2] if len(parts) > 2 else None,
            "pct": parts[3] if len(parts) > 3 else None,
            "code": code,
            "symbol": symbol,
        })
    if not rows:
        return pl.DataFrame(schema={
            "date": pl.Date, "close": pl.Float64, "amount": pl.Float64,
            "pct": pl.Float64, "code": pl.Utf8, "symbol": pl.Utf8,
        })
    return (
        pl.DataFrame(rows)
        .with_columns([
            pl.col("date").str.to_date(),
            pl.col("close").cast(pl.Float64, strict=False),
            pl.col("amount").cast(pl.Float64, strict=False),
            pl.col("pct").cast(pl.Float64, strict=False),
        ])
        .drop_nulls(subset=["close"])
        .sort("date")
    )


def _upsert(path: Path, new: pl.DataFrame) -> int:
    """新数据按日期并入磁盘历史，同日以新值为准，并保留历史文件的原有列。"""
    if new.is_empty():
        return 0
    old = None
    if path.exists():
        try:
            old = pl.read_parquet(path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("ext_series: 读取 %s 失败，按全量重写 %s", path.name, exc)
    if old is not None and not old.is_empty():
        for col in old.columns:
            if col not in new.columns:
                new = new.with_columns(pl.lit(None, dtype=old.schema[col]).alias(col))
        aligned = new.select([pl.col(c).cast(old.schema[c], strict=False) for c in old.columns])
        merged = (
            pl.concat([old, aligned], how="vertical")
            .unique(subset=["date"], keep="last")
            .sort("date")
        )
    else:
        merged = new.sort("date")
    tmp = path.with_suffix(".parquet.tmp")
    merged.write_parquet(tmp)
    os.replace(tmp, path)
    return merged.height


def sync(data_dir: Path) -> dict:
    """增量同步外部序列。任一失败只记日志，不影响宽表重建。

    指数类序列只是兜底：宽表取值时本地 kline_index_daily 优先，这里保证
    ext 自身不会冻结在旧日期，也能在本地库缺尾部时补上最后几天。
    """
    ext = _ext_dir(data_dir)
    ext.mkdir(parents=True, exist_ok=True)
    beg = (dt.date.today() - dt.timedelta(days=90)).strftime("%Y%m%d")
    jobs: list[tuple[str, object]] = [
        ("cn10y", fetch_cn10y),
        ("hs300_pe", fetch_hs300_pe),
    ]
    for code, symbol, market in INDEX_JOBS:
        jobs.append(
            (symbol, lambda c=code, s=symbol, m=market: fetch_index_daily(m, c, s, beg))
        )
    out: dict = {}
    for name, fetcher in jobs:
        try:
            df = fetcher()
            rows = _upsert(ext / f"{name}.parquet", df)
            out[name] = {"rows": rows, "last": str(df["date"].max()) if not df.is_empty() else None}
        except Exception as exc:  # noqa: BLE001
            logger.warning("ext_series: %s 同步失败 %s", name, exc)
            out[name] = {"error": f"{type(exc).__name__}: {str(exc)[:100]}"}
    logger.info("ext_series synced: %s", out)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(sync(Path("/app/data")))
