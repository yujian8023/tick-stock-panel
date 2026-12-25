"""标的维表同步服务。

盘前 9:10 调用 tf.exchanges.get_instruments("SH"/"SZ"/"BJ", type="stock")
获取全量标的元数据，flatten ext 字段，写入 instruments.parquet。

Starter+ 盘后可用 quotes.get(universes) 顺便补充 name。
"""
from __future__ import annotations

import logging
import math
from datetime import date
from pathlib import Path

import polars as pl

from app.price_limits import (
    is_no_limit_day,
    is_risk_warning_name,
    limit_price,
    parse_listing_date,
    price_limit_pct,
)
from app.services.fs_utils import atomic_write_parquet
from app.tickflow.client import get_client

logger = logging.getLogger(__name__)

_EXCHANGES = ["SH", "SZ", "BJ"]


def _flatten_instruments(items: list[dict]) -> list[dict]:
    """把 SDK 返回的 Instrument 列表 flatten 成扁平行。"""
    rows = []
    for item in items:
        row = {
            "symbol": item.get("symbol"),
            "name": item.get("name"),
            "code": item.get("code"),
            "exchange": item.get("exchange"),
            "region": item.get("region"),
            "type": item.get("type"),
        }
        ext = item.get("ext") or {}
        row["listing_date"] = ext.get("listing_date")
        row["total_shares"] = ext.get("total_shares")
        row["float_shares"] = ext.get("float_shares")
        row["tick_size"] = ext.get("tick_size")
        row["limit_up"] = ext.get("limit_up")
        row["limit_down"] = ext.get("limit_down")
        rows.append(row)
    return rows


def _previous_close_map(data_dir: Path, as_of: date) -> dict[str, float]:
    """读取 as_of 之前最近一个交易日分区的收盘价。

    只读一个单日分区, 避免扫描全历史。as_of 当天若已有日K(盘后重跑),
    必须排除, 否则会用当日收盘算当日涨跌停, 把当天涨停价算成下一日。
    """
    root = data_dir / "kline_daily"
    candidates: list[tuple[date, Path]] = []
    for part in root.glob("date=*"):
        try:
            day = date.fromisoformat(part.name[5:])
        except ValueError:
            continue
        if day < as_of:
            candidates.append((day, part / "part.parquet"))
    if not candidates:
        return {}
    latest = max(candidates, key=lambda item: item[0])[1]
    try:
        df = pl.read_parquet(latest, columns=["symbol", "close"])
    except Exception as e:  # noqa: BLE001
        logger.warning("读取前一交易日收盘价失败(%s): %s", latest, e)
        return {}
    result: dict[str, float] = {}
    for symbol, close in df.iter_rows():
        try:
            value = float(close)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value > 0:
            result[str(symbol)] = value
    return result


def _apply_derived_price_limits(
    df: pl.DataFrame,
    prev_closes: dict[str, float],
    as_of: date,
) -> pl.DataFrame:
    """按前一交易日收盘价 + 板块涨跌幅重算涨跌停价。

    上游 ext.limit_up/limit_down 在盘前可能仍是上一交易日的价格, 但 as_of 会被
    写成当天。这里不再信任有限值, 统一用本地日K重算; 仅保留「无涨跌幅限制」
    哨兵值 >=10000 的语义 (注册制新股上市初期)。
    """
    if df.is_empty() or "symbol" not in df.columns:
        return df

    symbols = df["symbol"].to_list()
    names = df["name"].to_list() if "name" in df.columns else [None] * df.height
    listings = (
        df["listing_date"].to_list()
        if "listing_date" in df.columns
        else [None] * df.height
    )
    existing_up = (
        df["limit_up"].to_list()
        if "limit_up" in df.columns
        else [None] * df.height
    )

    limit_ups: list[float | None] = []
    limit_downs: list[float | None] = []
    no_limit_count = 0
    missing_prev = 0
    for symbol, name, listing_raw, current_up in zip(
        symbols, names, listings, existing_up, strict=True
    ):
        symbol = str(symbol)
        sentinel = False
        if current_up is not None:
            try:
                sentinel = float(current_up) >= 10000.0
            except (TypeError, ValueError):
                sentinel = False
        listing = parse_listing_date(listing_raw)
        if sentinel or is_no_limit_day(symbol, listing, as_of):
            no_limit_count += 1
            limit_ups.append(100000.0)
            limit_downs.append(None)
            continue

        prev = prev_closes.get(symbol)
        if prev is None:
            missing_prev += 1
            limit_ups.append(None)
            limit_downs.append(None)
            continue

        pct = price_limit_pct(
            symbol,
            as_of,
            is_risk_warning=is_risk_warning_name(name),
        )
        limit_ups.append(limit_price(prev, pct, up=True))
        limit_downs.append(limit_price(prev, pct, up=False))

    logger.info(
        "instruments 涨跌停价自算: %d 行, 前一收盘 %d, 无涨跌幅 %d, 缺昨收 %d",
        df.height, len(prev_closes), no_limit_count, missing_prev,
    )
    return df.with_columns([
        pl.Series("limit_up", limit_ups, dtype=pl.Float64),
        pl.Series("limit_down", limit_downs, dtype=pl.Float64),
    ])


def _fetch_instruments_via_provider() -> list[dict] | None:
    """若当前日K数据源不是 tickflow 且该 provider 提供 get_instruments, 用它拉标的维表。

    返回 flatten 行列表; 未命中(仍应走 tickflow)时返回 None。
    标的维表跟随日K数据源(二者天然耦合, 无独立偏好项)。
    """
    from app.services import preferences

    provider_name = preferences.get_daily_data_provider()
    if provider_name == "tickflow":
        return None
    from app.data_providers import custom as custom_sources

    if not custom_sources.is_custom_provider(provider_name):
        return None
    provider = custom_sources.get_provider(provider_name)
    if not hasattr(provider, "get_instruments"):
        return None
    try:
        items = provider.get_instruments("stock") or []
    except Exception as e:  # noqa: BLE001
        logger.warning("provider %s get_instruments 失败: %s", provider_name, e)
        return None
    rows = _flatten_instruments(items)
    logger.info("instruments via %s: %d stocks", provider_name, len(rows))
    return rows


def sync_instruments(data_dir: Path, as_of: date | None = None) -> int:
    """全量同步标的维表 → data/instruments/instruments.parquet。

    返回写入的行数。as_of 仅供测试/补跑指定日期; 默认取本地当天。
    """
    as_of = as_of or date.today()
    all_rows = _fetch_instruments_via_provider()
    failed: list[str] = []
    if all_rows is None:
        # 未命中非 tickflow provider → 走 tickflow 直连
        tf = get_client()
        all_rows = []
        for ex in _EXCHANGES:
            try:
                items = tf.exchanges.get_instruments(ex, instrument_type="stock")
                if items:
                    all_rows.extend(_flatten_instruments(items))
                    logger.info("instruments %s: %d stocks", ex, len(items))
                else:
                    failed.append(ex)
            except Exception as e:
                failed.append(ex)
                logger.warning("get_instruments(%s) failed: %s", ex, e)

    if not all_rows:
        logger.warning("instruments 同步全部失败, 保留现有维表不覆盖")
        return 0

    df = pl.DataFrame(all_rows)
    df = _preserve_instrument_fields(df, data_dir)
    prev_closes = _previous_close_map(data_dir, as_of)
    df = _apply_derived_price_limits(df, prev_closes, as_of)
    df = df.with_columns(pl.lit(as_of).alias("as_of"))
    # 部分交易所拉取失败时沿用旧维表中该交易所的行:
    # 上游偶发 503 曾把沪深北三所维表覆盖成只剩上交所, 深市标的全部从搜索/分析里消失。
    df = _carry_over_missing_exchanges(df, data_dir, failed)

    out = data_dir / "instruments" / "instruments.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_parquet(df, out)

    logger.info("instruments synced: %d rows → %s", df.height, out)
    return df.height


# 股本与静态交易规则字段: 部分行情源的标的维表只有代码/名称/市场/类型。
# 这些字段缺失会让 enriched 的 turnover_rate / 市值为空, 进而使
# 依赖换手率与流通市值的策略筛不出任何标的 —— 因此绝不能用 null 覆盖已有值。
# 涨跌停价随交易日变化，不从历史维表继承。
def _carry_over_missing_exchanges(
    df: pl.DataFrame, data_dir: Path, failed: list[str]
) -> pl.DataFrame:
    """把本次拉取失败的交易所的旧维表行补回, 避免部分失败覆盖成全市场缺失。

    旧行的 as_of 保留原值; 旧维表没有该交易所的行时无从补起(首次同步即失败)。
    """
    if not failed:
        return df
    path = data_dir / "instruments" / "instruments.parquet"
    if not path.exists():
        return df
    try:
        old = pl.read_parquet(path)
    except Exception as e:  # noqa: BLE001
        logger.warning("读取旧维表失败, 跳过交易所回填: %s", e)
        return df
    if "exchange" not in old.columns:
        return df

    keep = old.filter(pl.col("exchange").cast(pl.Utf8).is_in(failed))
    if keep.is_empty():
        return df

    # 与本次结果对齐列: 缺失列补 null, 列序一致
    keep = keep.select(
        [pl.col(c).alias(c) if c in keep.columns else pl.lit(None).alias(c) for c in df.columns]
    )
    if "as_of" in df.columns:
        keep = keep.with_columns(
            pl.col("as_of").cast(df.schema["as_of"]).fill_null(date.today())
        )

    merged = pl.concat([df, keep], how="vertical_relaxed")
    logger.warning(
        "instruments 部分交易所同步失败 %s, 沿用旧维表 %d 行 (合计 %d 行)",
        failed, keep.height, merged.height,
    )
    return merged


_SHARE_FIELDS = (
    "listing_date", "total_shares", "float_shares", "tick_size",
)


def _preserve_instrument_fields(df: pl.DataFrame, data_dir: Path) -> pl.DataFrame:
    """用现有维表补全 provider 未提供的名称、股本和交易规则字段。

    新增标的仍保留 null (没有历史值可用, 不伪造); 只在同一 symbol 上把
    provider 的空值替换为既有值, 并在日志里给出补全规模。
    """
    if "name" in df.columns:
        df = df.with_columns(pl.col("name").cast(pl.Utf8).str.strip_chars().replace("", None))
    available = [c for c in ("name", *_SHARE_FIELDS) if c in df.columns]
    if not available:
        return df
    if all(df[c].null_count() == 0 for c in available):
        return df  # provider 已提供全部字段, 无需补全

    path = data_dir / "instruments" / "instruments.parquet"
    if not path.exists():
        logger.warning(
            "instruments provider 缺少标的信息且无历史维表可补全: %s",
            "/".join(c for c in available if df[c].null_count()),
        )
        return df
    try:
        existing = pl.read_parquet(path)
    except Exception as e:  # noqa: BLE001
        logger.warning("instruments 历史维表读取失败, 无法补全股本字段: %s", e)
        return df
    if "symbol" not in existing.columns:
        return df

    keep = ["symbol", *[c for c in available if c in existing.columns]]
    if len(keep) <= 1:
        return df
    merged = df.join(existing.select(keep), on="symbol", how="left", suffix="_prev")
    filled: list[str] = []
    for col in keep[1:]:
        prev = f"{col}_prev"
        if prev not in merged.columns:
            continue
        # 逐行 coalesce: provider 有值用 provider, 为空才回落历史值。这样
        # 「部分标的缺字段」也能补齐, 而不只处理整列为空的源。
        if merged[col].null_count() and merged[prev].is_not_null().any():
            merged = merged.with_columns(
                pl.coalesce(pl.col(col), pl.col(prev)).alias(col)
            )
            filled.append(col)
    merged = merged.drop([f"{c}_prev" for c in keep[1:] if f"{c}_prev" in merged.columns])
    if filled:
        restored = int(merged.select(
            [pl.col(c).is_not_null().sum() for c in filled]
        ).row(0)[0])
        logger.info(
            "instruments provider 缺 %s, 已逐行从历史维表补全 (首列非空 %d/%d)",
            "/".join(filled), restored, merged.height,
        )
    return merged


def enrich_names_from_quotes(
    data_dir: Path,
    quotes_data: list[dict],
) -> int:
    """从 quotes 响应中提取 name，更新 instruments 维表（兜底补充）。

    盘后 quotes.get(universes) 返回的数据中包含 ext.name，
    用来补充 instruments 中可能缺失的 name。
    """
    if not quotes_data:
        return 0

    # 构建 symbol → name 映射
    name_map: dict[str, str] = {}
    for q in quotes_data:
        symbol = q.get("symbol", "")
        ext = q.get("ext") or {}
        name = ext.get("name") or q.get("name", "")
        if symbol and name:
            name_map[symbol] = name

    if not name_map:
        return 0

    inst_path = data_dir / "instruments" / "instruments.parquet"
    if not inst_path.exists():
        return 0

    df = pl.read_parquet(inst_path)

    # 只更新空 name 的行
    updates = pl.DataFrame({
        "symbol": list(name_map.keys()),
        "_new_name": list(name_map.values()),
    })
    df = df.join(updates, on="symbol", how="left")
    df = df.with_columns(
        pl.when(pl.col("name").is_null() | (pl.col("name") == ""))
        .then(pl.col("_new_name"))
        .otherwise(pl.col("name"))
        .alias("name"),
    ).drop("_new_name")

    atomic_write_parquet(df, inst_path)
    logger.info("instruments name enriched from quotes: %d names", len(name_map))
    return len(name_map)
