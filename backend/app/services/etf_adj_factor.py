"""ETF 除权因子 — 天天基金分红送配页 + 本地日K前收盘推导。

背景：TickFlow 免费档没有 adj_factor 权限，自建扶摇源只覆盖 A 股，
ETF 复权因子长期 0/20，ETF 分红/份额折算后复权价与回测会留跳空且不报错。

数据来源：`https://fundf10.eastmoney.com/fhsp_{code}.html` 公开页，包含
  - 分红送配：权益登记日 / 除息日 / 每10份派现金
  - 拆分详情：拆分折算日 / 拆分类型 / 拆分折算比例（如 1:2.0000）

因子口径与 `indicators.pipeline._apply_adj_factor` 一致：ex_factor 是单次
事件的前/后比价，非累积。

  - 分红：除息日价格按 (前收 - 每份现金) 调整 → ex_factor = 前收 / (前收 - 现金)
  - 拆分/折算：份额按比例 n 放大、价格按 1/n 缩小 → ex_factor = n，
    生效日为折算日的下一个交易日（交易所 T 登记、T+1 除权）

把事件转成因子必须知道前收盘，所以只处理落在本地 ETF 日K覆盖范围内的
事件；更早的事件对所有历史价格是同比例缩放，不影响相对涨跌，跳过即可。
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable
from datetime import date

import polars as pl
import requests

logger = logging.getLogger(__name__)

_FHSP_URL = "https://fundf10.eastmoney.com/fhsp_{code}.html"
_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"}
_TIMEOUT = 15.0
_INTERVAL_S = 0.4

# 分红行：年份 / 权益登记日 / 除息日 / 每10份派现金X元 / 分红发放日
_DIV_RE = re.compile(
    r"<tr><td>\d{4}年</td><td>[\d-]+</td><td>([\d-]+)</td>"
    r"<td>每10份派现金([\d.]+)元</td><td>[\d-]+</td></tr>"
)
# 拆分行：年份 / 拆分折算日 / 份额分拆|份额折算 / 1:比例
_SPLIT_RE = re.compile(
    r"<tr><td>\d{4}年</td><td>([\d-]+)</td>"
    r"<td>(?:份额分拆|份额折算)</td><td>1:([\d.]+)</td></tr>"
)


def symbol_to_code(symbol: str) -> str:
    """510300.SH → 510300"""
    return symbol.split(".")[0]


def parse_fhsp(html: str) -> tuple[list[tuple[date, float]], list[tuple[date, float]]]:
    """解析分红送配页 → (分红事件, 拆分事件)。

    分红: [(除息日, 每份现金)]
    拆分: [(折算日, 折算比例)]
    """
    divs = [
        (date.fromisoformat(m.group(1)), float(m.group(2)) / 10.0)
        for m in _DIV_RE.finditer(html)
    ]
    splits = [
        (date.fromisoformat(m.group(1)), float(m.group(2)))
        for m in _SPLIT_RE.finditer(html)
    ]
    return divs, splits


def _load_local_closes(repo, symbols: Iterable[str]) -> dict[str, list[tuple[date, float]]]:
    """读本地 ETF 日K → {symbol: [(date, close), ...] 升序}。"""
    daily_dir = repo.store.data_dir / "kline_etf_daily"
    symbols = sorted(set(symbols))
    if not symbols or not daily_dir.exists() or not any(daily_dir.glob("date=*")):
        return {}
    from app.parquet import scan_daily_parquet

    try:
        df = (
            scan_daily_parquet((daily_dir / "**" / "*.parquet").as_posix())
            .filter(pl.col("symbol").is_in(symbols))
            .select("symbol", "date", "close")
            .collect()
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("ETF 除权因子读取本地日K失败: %s", e)
        return {}
    out: dict[str, list[tuple[date, float]]] = {}
    for sym, sub in df.sort(["symbol", "date"]).group_by("symbol", maintain_order=True):
        s = sym[0] if isinstance(sym, tuple) else sym
        out[str(s)] = [
            (d, float(c))
            for d, c in zip(sub["date"].to_list(), sub["close"].to_list())
            if c is not None
        ]
    return out


def build_factor_rows(
    symbol: str,
    divs: list[tuple[date, float]],
    splits: list[tuple[date, float]],
    series: list[tuple[date, float]],
) -> list[dict]:
    """把分红/拆分事件转成因子行（只保留本地序列可推导的事件）。"""
    if not series:
        return []
    dates = [d for d, _ in series]
    closes = dict(series)
    rows: dict[date, float] = {}

    for ex_date, cash in divs:
        if cash <= 0:
            continue
        # 除息日必须是交易日；非交易日的公告日顺延到下一个交易日
        eff = next((d for d in dates if d >= ex_date), None)
        if eff is None:
            continue
        prev = [d for d in dates if d < eff]
        if not prev:
            continue
        pre_close = closes[prev[-1]]
        if pre_close <= cash:
            logger.warning("ETF 除权因子: %s %s 现金 %.4f ≥ 前收 %.4f, 跳过", symbol, ex_date, cash, pre_close)
            continue
        rows[eff] = pre_close / (pre_close - cash)

    for split_date, ratio in splits:
        if ratio <= 0:
            continue
        # 折算日早于本地序列起点: 序列首日价格已是折算后价格, 不需要因子
        if split_date < dates[0]:
            continue
        # T 日登记、T+1 除权：取折算日之后第一个交易日
        eff = next((d for d in dates if d > split_date), None)
        if eff is None:
            continue
        rows[eff] = ratio

    return [
        {"symbol": symbol, "trade_date": d, "ex_factor": float(f)}
        for d, f in sorted(rows.items())
    ]


def _fetch_html(code: str, session: requests.Session | None = None) -> str:
    getter = session.get if session is not None else requests.get
    resp = getter(_FHSP_URL.format(code=code), headers=_UA, timeout=_TIMEOUT)
    resp.raise_for_status()
    resp.encoding = resp.encoding or "utf-8"
    return resp.text


def sync_from_fund_pages(
    repo,
    symbols: list[str],
    session: requests.Session | None = None,
) -> tuple[int, list[str], bool]:
    """从天天基金分红送配页同步 ETF 除权因子。

    Returns: (新增/更新行数, 受影响 symbol, 数据源是否可用)
    `数据源可用` 为 False 时调用方可以回退到旧通道；页面正常但没有新事件
    时返回 (0, [], True)，避免每天无谓地走 TickFlow。
    """
    if not symbols:
        return 0, [], True

    symbols = sorted({s for s in symbols if s})
    closes = _load_local_closes(repo, symbols)
    session = session or requests.Session()

    collected: list[dict] = []
    fetched = 0
    for i, sym in enumerate(symbols):
        code = symbol_to_code(sym)
        try:
            html = _fetch_html(code, session)
            divs, splits = parse_fhsp(html)
            fetched += 1
        except Exception as e:  # noqa: BLE001
            logger.warning("ETF 除权因子抓取失败 %s: %s", sym, e)
            continue
        if i:
            time.sleep(_INTERVAL_S)
        rows = build_factor_rows(sym, divs, splits, closes.get(sym, []))
        if rows:
            collected.extend(rows)

    # 一个都没抓到才算源不可用（单只失败不影响整体）
    ok = fetched > 0
    if not ok:
        return 0, [], False
    if not collected:
        return 0, [], True

    from app.services.kline_sync import _atomic_write_parquet

    out = repo.store.data_dir / "adj_factor_etf" / "all.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    new_df = pl.DataFrame(
        collected,
        schema={"symbol": pl.String, "trade_date": pl.Date, "ex_factor": pl.Float64},
    )

    existing = pl.read_parquet(out) if out.exists() else new_df.head(0)
    before = existing.height
    merged = (
        pl.concat([existing, new_df], how="diagonal_relaxed")
        .unique(subset=["symbol", "trade_date"], keep="last")
        .sort(["symbol", "trade_date"])
    )
    added = merged.height - before

    # 只有真正新增/改值的事件才算受影响; 否则每天都会触发一次无谓的全量重算
    key = ["symbol", "trade_date", "ex_factor"]
    changed = (
        merged.join(existing, on=key, how="anti")
        if existing.height
        else merged
    )
    affected = sorted(set(changed["symbol"].to_list()))
    if added or affected:
        _atomic_write_parquet(merged, out)

    logger.info(
        "ETF 除权因子: 抓取 %d/%d 只, 事件 %d 条, 新增 %d 行, 受影响 %d 只",
        fetched, len(symbols), len(collected), added, len(affected),
    )
    return added, affected, True
