"""股权关联数据层：实控人快照 + 股东图谱。

两层数据：
1. `data/equity/controllers/part.parquet` — 全市场实际控制人（东财 F10 `sjkzr`）
2. `data/equity/graph.sqlite` — 由 `financials/holders` 的最新报告期 + 实控人 + 行业分类生成：
   - holder_node      股东/实控人节点（规范化名称、分类、覆盖股票数）
   - stock_controller 股票 → 实控人
   - stock_holder     股票 → 十大股东（仅最新期，带节点分类）
   - stock_peer       股票两两关系（controller / controller_gov / holder 三层）

口径约定（与 docs/equity-linkage-plan.md 一致）：
- 通道类（香港中央结算等）、QFII、基金/信托/资管产品不参与「共同股东」层，只保留在明细里。
- 个人同名不做跨股票关联（重名噪音，实测「陈峰」出现在 29 只）。
- 同实控人分两层：企业型（weight 1.0）、国资/政府型（weight 0.5），后者只作信息提示。
- 同行业加成：两层都 +0.3 —— 实测同集团+同行业收益相关性比同行业随机高 0.14，
  同集团跨行业只有 0.06。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from itertools import combinations
from pathlib import Path

import httpx
import polars as pl

from app.services.fs_utils import atomic_write_parquet, atomic_write_text
from app.services.holder_taxonomy import (
    IDENTITY_LABELS,
    OWNERSHIP_LABELS,
    SUBTYPE_LABELS,
    classify_holder as classify_holder_taxonomy,
)

logger = logging.getLogger(__name__)

EM_CTRL_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/ShareholderResearch/PageAjax"
EM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Referer": "https://emweb.securities.eastmoney.com/",
}
_CTRL_CONCURRENCY = 12
_CTRL_TIMEOUT = 12.0

# ---- 股东分类 -------------------------------------------------------------

# 托管/结算通道：持仓是代客持有，不代表任何观点
_CHANNEL_TOKENS = (
    "香港中央结算",
    "中央结算",
    "中国证券登记结算",
    "证券登记结算",
    "托管",
    "客户资金",
    "客户信用交易担保证券账户",
    "信用交易担保证券账户",
    "回购专用证券账户",
    "回购专用账户",
    "分行",
    "支行",
    "NOMINEES",
    "HKSCC",
    "代理人",
    "(HONGKONG)",
    "证券(香港)",
    "香港资产管理",
)
_QFII_TOKENS = (
    "GOLDMAN",
    "MORGAN",
    "UBS",
    "BARCLAYS",
    "JPMORGAN",
    "J.P.",
    "CITIGROUP",
    "CITIBANK",
    "MERRILL",
    "CREDIT SUISSE",
    "DEUTSCHE",
    "HSBC",
    "NOMURA",
    "STANDARD CHARTERED",
    "高盛",
    "摩根",
    "瑞银",
    "巴克莱",
    "花旗",
    "汇丰",
    "渣打",
    "野村",
    "德意志",
    "QFII",
    "投资局",
    "淡马锡",
    "TEMASEK",
    "GIC",
    "NORGES",
    "主权基金",
    "VANGUARD",
    "BLACKROCK",
    "FIDELITY",
    "INVESCO",
    "SCHRODER",
    "ABERDEEN",
    "STATE STREET",
    "INDEX FUND",
)
_PRODUCT_TOKENS = (
    "证券投资基金",
    "基金",
    "信托",
    "证券",
    "银行",
    "保险",
    "人寿",
    "财险",
    "养老险",
    "期货",
    "资管",
    "金融资产管理",
    "信达资产",
    "长城资产",
    "东方资产",
    "华融资产",
    "中信金融资产",
    "资产管理",
    "资本管理",
    "股权投资",
    "创业投资",
    "投资合伙企业",
    "资产管理计划",
    "资管计划",
    "私募",
    "理财产品",
    "养老保险",
    "年金",
    "社保基金",
    "全国社会保障基金",
    "集合资产管理",
    "单一资产管理",
    "专户",
    "组合",
    "保险产品",
    "保险资金",
    "养老金产品",
    "企业年金",
    "投连险",
    "-传统-",
    "-分红-",
    "-万能-",
)
_GOV_TOKENS = (
    "国有资产监督管理",
    "国资委",
    "财政局",
    "财政厅",
    "人民政府",
    "管理委员会",
    "国务院",
    "国有资产经营",
    "国有资本",
    "国家开发投资",
    "全国社会保障基金",
    "中央汇金",
    "汇金",
    "中国证券金融",
    "证金公司",
)


def _norm(name: str) -> str:
    """名称规范化：全角转半角、去空白、统一括号。只用于比对，不改展示名。"""
    s = unicodedata.normalize("NFKC", name or "")
    s = re.sub(r"\s+", "", s)
    s = s.replace("（", "(").replace("）", ")")
    return s


def classify_holder(name: str, holder_type: str | None = None) -> str:
    """返回 person / channel / qfii / product / gov / industrial 六类之一。"""
    if (holder_type or "").startswith("个人"):
        return "person"
    up = _norm(name).upper()
    if any(t.upper() in up for t in _CHANNEL_TOKENS):
        return "channel"
    if any(t.upper() in up for t in _QFII_TOKENS):
        return "qfii"
    # 保险「-自有资金」是保险公司的自有投资账户，按产品对待；
    # 高盛国际-自有资金等外资自有资金仍走 qfii（上面已命中）。
    if "自有资金" in up and any(k in up for k in ("保险", "人寿", "财险", "养老险")):
        return "product"
    if any(t in up for t in _GOV_TOKENS):
        return "gov"
    # 国资投资/经营平台名字里常带「资产管理」，但它是产业控股平台，不是资管产品
    if "国有资产" in up:
        return "industrial"
    if any(t in up for t in _PRODUCT_TOKENS):
        return "product"
    return "industrial"


# 资管/创投/PE 类股东：默认不进「共同产业股东」层（它们是产品，不是产业方），
# 但用户明确要求「宁愿留干扰项也别丢」，所以单独建一个低置信层保留它们。
_FIN_HOLDER_TOKENS = (
    "资产管理",
    "资本管理",
    "股权投资",
    "创业投资",
    "投资合伙企业",
    "私募",
    "资管",
    "信托",
    "投资管理",
    "投资控股",
)
# 公募基金 / ETF / 保险产品 / 社保 / 年金 是指数化持仓，纳入只会制造团块，仍排除
# 只排除「产品化」的宽口径持仓：公募基金、ETF、保险产品、社保/年金组合。
# 不能按「基金」「银行」「证券」整词排除，否则会把「XX股权投资基金合伙企业」
# 「XX资产管理」这类真正的资管/创投主体一起误杀。
_BROAD_FUND_TOKENS = (
    "证券投资基金",
    "交易型开放式",
    "ETF",
    "指数基金",
    "货币基金",
    "保险产品",
    "保险资金",
    "养老金",
    "企业年金",
    "社保基金",
    "社会保障基金",
    "理财产品",
    "组合",
    "-自有资金",
)
# 主动型资管：可成低置信边。公募/ETF/保险/社保/年金/QFII/通道不成边。
_FIN_SUBTYPES = ("pe_vc", "amc", "broker_am", "trust", "bank")
_FIN_NODE_CAP = 30

# 实控人参股补齐（P6.14）：实控人以小比例参股、但不控股的标的，group 层只认第一大股东会漏
_STAKE_RATIO_FLOOR = 3.0
_STAKE_MAX_RANK = 5
_STAKE_WEIGHT = 0.45


def _is_fin_holder(name: str) -> bool:
    up = _norm(name).upper()
    if any(t.upper() in up for t in _BROAD_FUND_TOKENS):
        return False
    return any(t.upper() in up for t in _FIN_HOLDER_TOKENS)


def _exchange_prefix(symbol: str) -> str:
    """600519.SH → SH600519（东财 F10 的 code 参数格式）。"""
    code, _, ex = symbol.partition(".")
    return f"{ex.upper()}{code}"


# ---- 实控人快照 -----------------------------------------------------------


def _fetch_one_controller(client: httpx.Client, symbol: str) -> dict:
    params = {"code": _exchange_prefix(symbol)}
    for attempt in range(3):
        try:
            resp = client.get(EM_CTRL_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()
            rows = payload.get("sjkzr") or []
            if rows:
                top = rows[0]
                name = (top.get("HOLDER_NAME") or "").strip()
                if name:
                    return {
                        "symbol": symbol,
                        "controller_name": name,
                        "controller_ratio": _opt_float(top.get("HOLD_RATIO")),
                        "controller_type": classify_holder(name),
                        "fetched_at": datetime.now(UTC).replace(tzinfo=None),
                        "source": "eastmoney",
                    }
            # 无实控人（如中信证券）是正常结果，不是失败
            return {
                "symbol": symbol,
                "controller_name": None,
                "controller_ratio": None,
                "controller_type": None,
                "fetched_at": datetime.now(UTC).replace(tzinfo=None),
                "source": "eastmoney",
            }
        except Exception:  # noqa: BLE001 - 退避后仍失败交给上层统计
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"{symbol} 实控人抓取失败")


def _opt_float(v) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def sync_controllers(data_dir: Path, symbols: list[str] | None = None) -> dict:
    """全市场实控人快照。symbols 为空时取 instruments 全量。"""
    started = datetime.now(UTC)
    if symbols is None:
        inst = data_dir / "instruments" / "instruments.parquet"
        df = pl.read_parquet(inst).select(["symbol"]).unique()
        symbols = df["symbol"].to_list()

    rows: list[dict] = []
    failed: list[str] = []
    with httpx.Client(
        timeout=_CTRL_TIMEOUT,
        headers=EM_HEADERS,
        follow_redirects=True,
        limits=httpx.Limits(max_connections=_CTRL_CONCURRENCY + 2),
    ) as client:

        def _one(sym: str) -> dict | None:
            try:
                return _fetch_one_controller(client, sym)
            except Exception:  # noqa: BLE001
                return None

        with ThreadPoolExecutor(max_workers=_CTRL_CONCURRENCY) as pool:
            for sym, row in zip(symbols, pool.map(_one, symbols), strict=False):
                if row is None:
                    failed.append(sym)
                else:
                    rows.append(row)

    if not rows:
        return {"ok": False, "reason": "全部抓取失败", "symbols": len(symbols)}

    df = pl.DataFrame(rows).sort("symbol")
    out = data_dir / "equity" / "controllers"
    out.mkdir(parents=True, exist_ok=True)
    atomic_write_parquet(df, out / "part.parquet")

    named = df.filter(pl.col("controller_name").is_not_null()).height
    elapsed = (datetime.now(UTC) - started).total_seconds()
    meta = {
        "updated_at": datetime.now(UTC).isoformat(),
        "symbols": df.height,
        "named": named,
        "failed": failed[:50],
        "failed_count": len(failed),
        "elapsed_seconds": round(elapsed, 1),
    }
    atomic_write_text(
        data_dir / "equity" / "meta.json",
        json.dumps(meta, ensure_ascii=False, indent=2),
    )
    logger.info("实控人快照完成: %d 只 / 有名 %d / 失败 %d / %.0fs",
                df.height, named, len(failed), elapsed)
    return {"ok": True, **meta, "rows": df.height}


# ---- 图谱构建 -------------------------------------------------------------


def _industry_map(data_dir: Path) -> dict[str, str]:
    path = data_dir / "ext_data" / "ext_hy_em" / "part.parquet"
    if not path.exists():
        return {}
    try:
        df = pl.read_parquet(path).select(["symbol", "所属行业"]).unique(subset=["symbol"])
        return dict(zip(df["symbol"].to_list(), df["所属行业"].to_list(), strict=False))
    except Exception:  # noqa: BLE001
        return {}


def _name_map(data_dir: Path) -> dict[str, str]:
    path = data_dir / "instruments" / "instruments.parquet"
    if not path.exists():
        return {}
    try:
        df = pl.read_parquet(path).select(["symbol", "name"]).unique(subset=["symbol"])
        return dict(zip(df["symbol"].to_list(), df["name"].to_list(), strict=False))
    except Exception:  # noqa: BLE001
        return {}


def _controller_layer(ctrl: pl.DataFrame, industry: dict[str, str]) -> list[tuple]:
    """同实控人配对。返回 (a, b, layer, evidence, weight)。"""
    rows: list[tuple] = []
    df = ctrl.filter(pl.col("controller_name").is_not_null())
    grouped = df.group_by("controller_name").agg(
        pl.col("symbol").alias("syms"),
        pl.col("controller_type").first().alias("ctype"),
        pl.col("controller_ratio").mean().alias("avg_ratio"),
    )
    for rec in grouped.iter_rows(named=True):
        syms = sorted(set(rec["syms"]))
        if len(syms) < 2:
            continue
        ctype = rec["ctype"] or "industrial"
        layer = "controller_gov" if ctype == "gov" else "controller"
        # 集团越大，「同实控人」单独越不足以说明联动：按成员数分档衰减。
        # 国资/政府型再打五折，只作信息提示（实测同集团跨行业相关仅 +0.06）。
        n = len(syms)
        # 国资型实控人超过 60 只基本等于「央企集合」，跨行业两两配对没有信息量。
        # 但 P5 复测显示同行业内仍有弱增量（残差 +0.13），所以巨型国资组只保留同行业边。
        mega_gov = layer == "controller_gov" and n > 60
        tier = 1.0 if n <= 10 else (0.75 if n <= 30 else 0.4)
        base = tier * (0.5 if ctype == "gov" else 1.0)
        for a, b in combinations(syms, 2):
            same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
            if mega_gov and not same_ind:
                continue
            weight = round(min(1.0, base + (0.2 if same_ind else 0.0)), 3)
            if mega_gov:
                weight = min(weight, 0.3)
            evidence = f"同一实控人：{rec['controller_name']}（集团 {n} 只）" + (
                f"·同行业 {industry.get(a)}" + ("（巨型国资组，仅同行业）" if mega_gov else "")
                if same_ind else ""
            )
            rows.append((a, b, layer, evidence, weight))
    return rows


def _with_node_type(holders: pl.DataFrame) -> pl.DataFrame:
    h = holders.with_columns(
        pl.struct(["holder_name", "holder_type"])
        .map_elements(
            lambda s: classify_holder(s["holder_name"], s["holder_type"]),
            return_dtype=pl.String,
        )
        .alias("node_type")
    )
    return h.with_columns(
        (pl.col("node_type") + ":" + pl.col("holder_name").map_elements(_norm, return_dtype=pl.String))
        .alias("node_key")
    )


def _with_identity(holders: pl.DataFrame) -> pl.DataFrame:
    """给每行股东挂 identity / subtype / ownership / confidence（按唯一股东去重后 join）。"""
    keys = holders.select(["holder_name", "holder_type"]).unique()
    recs = [
        {
            "holder_name": n,
            "holder_type": ht,
            "identity": r["identity"],
            "subtype": r["subtype"],
            "ownership": r["ownership"],
            "confidence": r["confidence"],
        }
        for n, ht in keys.iter_rows()
        for r in [classify_holder_taxonomy(n, ht)]
    ]
    tax = pl.DataFrame(
        recs,
        schema={
            "holder_name": pl.String,
            "holder_type": pl.String,
            "identity": pl.String,
            "subtype": pl.String,
            "ownership": pl.String,
            "confidence": pl.String,
        },
    )
    return holders.join(tax, on=["holder_name", "holder_type"], how="left").with_columns(
        pl.col("identity").fill_null("unknown"),
        pl.col("subtype").fill_null("unknown"),
        pl.col("ownership").fill_null("unknown"),
        pl.col("confidence").fill_null("C"),
    )


# ---- 集团层（P6）----------------------------------------------------------

_GROUP_RATIO_FLOOR = 3.0      # 第一大产业股东最低持股：低于此不足以代表集团归属
_GROUP_SECOND_FLOOR = 30.0    # 已被产业实控人覆盖时，再补一个控股型股东锚点所需持股


def group_anchors(ctrl: pl.DataFrame, holders: pl.DataFrame) -> list[dict]:
    """为每只股票解析「集团锚点」，只用源表事实，不做名称模糊匹配。

    动机：实控人披露口径不一致会让同一集团被拆成三段。以中广核为例——
    003816 披露实控人为国务院国资委（186 只巨型组被抑制），但第一大股东是中国广核集团
    58.9%；000881 披露实控人直接是中国广核集团。两条记录本身都对，却拼不到一起。
    集团层用「第一大产业股东」补这个缺口：
      - 实控人为空或为政府/国资委：取持股 ≥3% 的第一大产业股东；
      - 实控人为产业集团：再补一个持股 ≥30% 的控股型产业股东（如上市平台）；
      - 锚点与实控人同名时不重复记账，去重交给边级处理。
    """
    h = _with_node_type(holders)
    ind = (
        h.filter(pl.col("node_type") == "industrial")
        .group_by(["symbol", "holder_name"])
        .agg(
            pl.col("ratio").max().alias("ratio"),
            pl.col("rank").min().alias("rank"),
        )
        # 持股比例并列时按股东名排序，保证同一份源数据每次选出同一个锚点
        .sort(["symbol", "rank", "ratio", "holder_name"], descending=[False, False, True, False])
        .unique(subset=["symbol"], keep="first", maintain_order=True)
    )
    top = {r["symbol"]: (r["holder_name"], float(r["ratio"] or 0.0)) for r in ind.iter_rows(named=True)}

    out: list[dict] = []
    for rec in ctrl.iter_rows(named=True):
        sym = rec["symbol"]
        name = rec["controller_name"]
        layer = rec["layer"]
        ratio = float(rec["controller_ratio"] or 0.0)
        anchor = top.get(sym)
        if name and layer == "controller":
            # 实控人本身就是产业集团：直接作为集团锚点，与国资口径的股票合并
            out.append({"symbol": sym, "group": name, "ratio": ratio, "source": "controller"})
            if anchor and anchor[1] >= _GROUP_SECOND_FLOOR and anchor[0] != name:
                out.append({"symbol": sym, "group": anchor[0], "ratio": anchor[1],
                            "source": "controlling_holder"})
        elif anchor and anchor[1] >= _GROUP_RATIO_FLOOR:
            out.append({"symbol": sym, "group": anchor[0], "ratio": anchor[1],
                        "source": "top_holder"})
    # 没有实控人记录的股票也尝试用第一大产业股东兜底
    known = {r["symbol"] for r in ctrl.iter_rows(named=True)}
    for sym, (gname, ratio) in top.items():
        if sym not in known and ratio >= _GROUP_RATIO_FLOOR:
            out.append({"symbol": sym, "group": gname, "ratio": ratio, "source": "top_holder"})
    return out


def _group_layer(
    anchors: list[dict],
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> tuple[list[tuple], list[dict]]:
    """把同一集团锚点下的股票两两配对。taken 里已有的股票对不再重复出边。"""
    by_group: dict[str, list[dict]] = {}
    for rec in anchors:
        by_group.setdefault(rec["group"], []).append(rec)
    rows: list[tuple] = []
    for gname, recs in by_group.items():
        syms = sorted({r["symbol"] for r in recs})
        if len(syms) < 2:
            continue
        n = len(syms)
        # 权重按 P6 复测压档：集团层跨行业残差约 +0.07，弱于 controller 层（+0.22），
        # 原先 0.8 顶档没有相关性支撑，且 0.8/0.6 两档实测中位数无单调差异。
        tier = 0.6 if n <= 10 else (0.5 if n <= 30 else 0.35)
        ratio = max(r["ratio"] for r in recs)
        sources = {r["source"] for r in recs}
        if "controller" in sources and sources <= {"controller"}:
            source, tag, ratio = "controller", "实控人", 0.0
        elif "top_holder" in sources:
            source, tag = "top_holder", "第一大股东"
        else:
            source, tag = "controlling_holder", "控股型股东"
        for i, a in enumerate(syms):
            for b in syms[i + 1:]:
                if (a, b) in taken:
                    continue
                same_ind = industry.get(a) and industry.get(a) == industry.get(b)
                weight = round(min(0.7, tier + (0.1 if same_ind else 0.0)), 3)
                detail = f"{tag}持股 {ratio:.1f}%" if tag != "实控人" else "实控人"
                evidence = f"同一集团：{gname}（集团 {n} 只，{detail}）" + (
                    f"·同行业 {industry.get(a)}" if same_ind else ""
                )
                rows.append((a, b, "group", evidence, weight))
    return rows, anchors


def _holder_persistence(
    history: pl.DataFrame,
    key_by_norm: dict[str, str],
) -> dict[tuple[str, str], int]:
    """统计每个 (股东节点, 股票) 在近几期十大股东里出现的期数。

    history 为 total 榜、近 4 期；key_by_norm 用名称归一到最新期的 node_key，
    历史期名称对不上的行直接跳过（当作「无法判定」，不惩罚）。
    """
    counts: dict[tuple[str, str], set[str]] = {}
    rows = history.select(["holder_name", "symbol", "period_end"]).unique().rows()
    for name, symbol, period in rows:
        key = key_by_norm.get(_norm(name))
        if not key:
            continue
        counts.setdefault((key, symbol), set()).add(str(period))
    return {k: len(v) for k, v in counts.items()}


def _holder_tenure(history: pl.DataFrame, key_by_norm: dict[str, str]) -> pl.DataFrame:
    """股东 × 股票的全历史持有区间（只用于展示与证据，不进边集）。

    返回 node_key / symbol / periods（出现的报告期数）/ first_period / last_period。
    历史期名称按名称归一映射到最新期的 node_key，改名对不上的行跳过。
    """
    names = history["holder_name"].unique().to_list()
    name_to_norm = {n: _norm(n) for n in names}
    hist = (
        history.select(["holder_name", "symbol", "period_end"])
        .unique()
        .with_columns(pl.col("holder_name").replace(name_to_norm).alias("_norm"))
        .with_columns(pl.col("_norm").replace(key_by_norm, default=None).alias("node_key"))
        .filter(pl.col("node_key").is_not_null())
    )
    ten = hist.group_by(["node_key", "symbol"]).agg(
        pl.col("period_end").n_unique().alias("periods"),
        pl.col("period_end").min().alias("first_period"),
        pl.col("period_end").max().alias("last_period"),
        pl.col("period_end").sort().alias("_plist"),
    )
    # 压缩成 "2022Q4|2023Q1|…"，前端画季度时间轴用；一行 ~120 字节
    return ten.with_columns(
        pl.Series(
            "periods_csv",
            ["|".join(_quarter_label(d) for d in row) for row in ten["_plist"].to_list()],
            dtype=pl.String,
        )
    ).drop("_plist")


def _quarter_label(d) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}" if d else ""


def _q_ord(label: str) -> int:
    """'2024Q3' → 2024*4+2，用于判断两个季度是否相邻。"""
    try:
        y, q = label.split("Q")
        return int(y) * 4 + int(q) - 1
    except (ValueError, AttributeError):
        return -10**6


def _longest_run(labels: list[str]) -> tuple[int, str | None, str | None]:
    """按季度序找最长连续段，返回 (期数, 起, 止)；断档会切开。"""
    if not labels:
        return 0, None, None
    best = (1, labels[0], labels[0])
    cur_n, cur_start, prev = 1, labels[0], labels[0]
    for lab in labels[1:]:
        if _q_ord(lab) - _q_ord(prev) == 1:
            cur_n += 1
        else:
            cur_n, cur_start = 1, lab
        # 等长时取更近的一段：页面上的「最长连续」更该指向最近的持仓状态
        if cur_n >= best[0]:
            best = (cur_n, cur_start, lab)
        prev = lab
    return best


def _runs(labels: list[str]) -> list[dict]:
    """把有序季度列表切成连续段：[{start, end, len}, …]，用于画同持区间条。"""
    if not labels:
        return []
    out = [{"start": labels[0], "end": labels[0], "len": 1}]
    for lab in labels[1:]:
        if _q_ord(lab) - _q_ord(out[-1]["end"]) == 1:
            out[-1]["end"] = lab
            out[-1]["len"] += 1
        else:
            out.append({"start": lab, "end": lab, "len": 1})
    return out


def _top_up_latest(
    tenure: dict[tuple[str, str], tuple[int, object, object, str]],
    holders: pl.DataFrame,
    latest: object,
) -> dict[tuple[str, str], tuple[int, object, object, str]]:
    """最新快照在册、历史表缺这一期的股东，在内存里补上最新一期。

    改名（深圳安鹏→北京安鹏）、北交所、只在流通榜披露，都会让
    holder_tenure 缺最新期，进而让共同股东边算不出交集。
    """
    lab = _quarter_label(latest)
    for key, sym in holders.select(["node_key", "symbol"]).unique().rows():
        row = tenure.get((key, sym))
        if row is None:
            tenure[(key, sym)] = (1, latest, latest, lab)
            continue
        periods_n, first_p, _last_p, csv_p = row
        labels = (csv_p or "").split("|") if csv_p else []
        if lab not in labels:
            labels = sorted([*labels, lab], key=_q_ord)
            tenure[(key, sym)] = (periods_n + 1, first_p or latest, latest, "|".join(labels))
    return tenure


def _holder_layer(
    holders: pl.DataFrame,
    industry: dict[str, str],
    persistence: dict[tuple[str, str], int] | None = None,
    tenure: dict[tuple[str, str], tuple[int, object, object]] | None = None,
    period_index: dict[object, int] | None = None,
    latest: object | None = None,
    meta: dict[tuple[str, str], tuple[int, int]] | None = None,
    meta_list: list[tuple[str, str, int, int, object]] | None = None,
) -> tuple[list[tuple], pl.DataFrame]:
    """共同产业股东配对 + 节点聚合。通道/QFII/产品/个人/国资不进这一层。"""
    h = holders if "node_type" in holders.columns else _with_node_type(holders)
    # 同一节点在同一股票同一 board 只算一次（并列名次可能出现多行同名）
    per_stock = h.group_by(["node_key", "symbol", "board"]).agg(
        pl.col("ratio").sum().alias("ratio"),
    )
    nodes = (
        per_stock.group_by("node_key")
        .agg(
            pl.col("symbol").n_unique().alias("stocks"),
            pl.col("ratio").sum().alias("total_ratio"),
        )
    )
    nodes = nodes.with_columns(
        pl.col("node_key").str.split(":").list.get(0).alias("node_type"),
        pl.col("node_key").str.split(":").list.slice(1, 100).list.join(":").alias("display_name"),
    )
    industry_pairs: dict[str, list[str]] = {}
    for sym, ind in industry.items():
        industry_pairs.setdefault(ind, []).append(sym)

    rows: list[tuple] = []
    industrial = per_stock.join(
        nodes.filter(pl.col("node_type") == "industrial").select(["node_key"]),
        on="node_key",
        how="semi",
    )
    by_node = industrial.group_by("node_key").agg(
        pl.col("symbol").unique().alias("syms"),
        pl.col("ratio").sum().alias("total_ratio"),
    )
    for rec in by_node.iter_rows(named=True):
        syms = sorted(set(rec["syms"]))
        if len(syms) < 2:
            continue
        # 节点越大、合计持股越高，单条边的信息越弱（指数化持仓），按覆盖数衰减
        decay = 1.0 / max(1.0, (len(syms) - 1) ** 0.5)
        name = rec["node_key"].split(":", 1)[1]
        key = rec["node_key"]
        for a, b in combinations(syms, 2):
            same_ind = industry.get(a) and industry.get(a) == industry.get(b)
            weight = round(min(1.0, 0.6 * decay + (0.2 if same_ind else 0.0)), 3)
            evidence = f"共同股东：{name}（共持 {len(syms)} 只）" + (
                f"·同行业 {industry.get(a)}" if same_ind else ""
            )
            held = 0
            run = 0
            sync = 0
            since = None
            if persistence:
                pa = persistence.get((key, a))
                pb = persistence.get((key, b))
                ta = (tenure or {}).get((key, a))
                tb = (tenure or {}).get((key, b))
                recent = min(pa, pb) if pa and pb else 0
                if ta and tb:
                    # 展示用全历史期数，起点取两侧较晚者（共同持有从那时开始）
                    since = max(ta[1], tb[1])
                    csv_a = ta[3] if len(ta) > 3 else None
                    csv_b = tb[3] if len(tb) > 3 else None
                    if csv_a and csv_b:
                        # 真同持 = 两侧都上榜的季度交集；断档不计入「连续」
                        qa = set(csv_a.split("|"))
                        qb = set(csv_b.split("|"))
                        overlap = sorted(qa & qb, key=_q_ord)
                        held = len(overlap)
                        run, run_start, run_end = _longest_run(overlap)
                        if held and run < held:
                            evidence += f"·同持 {held} 期，最长连续 {run} 期（{run_start}–{run_end}）"
                        elif held:
                            evidence += f"·连续同持 {held} 期（{run_start} 起）"
                        else:
                            evidence += "·本期共持"
                    else:
                        # 旧调用方（无 periods_csv）退回两侧历史期数较小者
                        held = min(ta[0], tb[0])
                        run = held
                        evidence += f"·连续同持 {held} 期（{_quarter_label(since)} 起）"
                    idx = period_index or {}
                    # 边只从最新期股东生成，两侧必然都还在；
                    # 同步建仓 = 首次进入相差 ≤1 个报告期
                    if recent >= 2 and abs(idx.get(ta[1], -99) - idx.get(tb[1], 99)) <= 1:
                        sync = 1
                    if meta is not None:
                        meta[(a, b)] = (held, sync)
                elif recent >= 2:
                    held = recent
                    run = recent
                    evidence += f"·连续同持 {recent} 期"
                elif recent:
                    # 只出现过一期：打新配售/纾困专户/过桥资金居多，降到强关联线以下
                    weight = round(weight * 0.8, 3)
                    evidence += "·仅本期共持"
            rows.append((a, b, "holder", evidence, weight, key))
            if meta_list is not None:
                meta_list.append((a, b, held, sync, since, run))
    return rows, nodes


_SOE_GROUP_CAP = 25


def _live_symbol_map(
    data_dir: Path, holder_counts: dict[str, int] | None = None
) -> dict[str, str]:
    """同全称旧代码 → 现用代码（如 000022 深赤湾A → 001872 招商港口）。

    更名/重组后数据源仍会保留旧代码，且旧代码在实控人快照里也占一行，
    会和现用代码产生「自己关联自己」的冗余边。按股东表行数取披露更全的代码。
    """
    path = data_dir / "equity" / "company_names" / "part.parquet"
    if not path.exists():
        return {}
    try:
        df = pl.read_parquet(path).select(["symbol", "full_name"])
    except Exception:  # noqa: BLE001
        return {}
    counts = holder_counts or {}
    best: dict[str, tuple[int, str]] = {}
    rows = [(sym, _norm(full)) for sym, full in df.iter_rows() if full]
    for sym, key in rows:
        n = counts.get(sym, 0)
        cur = best.get(key)
        if cur is None or n > cur[0]:
            best[key] = (n, sym)
    return {sym: best[key][1] for sym, key in rows if best[key][1] != sym}


def _company_names(
    data_dir: Path, holder_counts: dict[str, int] | None = None
) -> dict[str, tuple[str, str]]:
    """上市公司全称（归一后）→ (symbol, 简称)。数据由 scripts/sync_company_names.py 抓取。

    更名/重组会留下同全称的旧代码（如 600849 上药转换 vs 601607 上海医药、
    000022 深赤湾A vs 001872 招商港口）。按股东表行数取「仍在正常披露」的代码，
    旧代码在最新报告期通常没有或只有很少股东记录。
    """
    path = data_dir / "equity" / "company_names" / "part.parquet"
    if not path.exists():
        return {}
    try:
        df = pl.read_parquet(path).select(["symbol", "full_name", "short_name"])
    except Exception:  # noqa: BLE001
        return {}
    counts = holder_counts or {}
    best: dict[str, tuple[int, str, str]] = {}
    for sym, full, short in df.iter_rows():
        if not full:
            continue
        key = _norm(full)
        n = counts.get(sym, 0)
        cur = best.get(key)
        if cur is None or n > cur[0]:
            best[key] = (n, sym, short or full)
    return {k: (sym, short) for k, (_, sym, short) in best.items()}


def _shareholder_listed_layer(
    holders: pl.DataFrame,
    names: dict[str, tuple[str, str]],
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> list[tuple]:
    """股东本身就是另一家上市公司：直接持股关系。

    holder 层要求「同一股东名共持多只」，这里是一对一控股（如 上汽集团 持 601963），
    旧层结构上覆盖不到。名称用东财 F10 公司全称精确匹配，不做模糊推断。
    """
    if not names:
        return []
    h = holders if "node_type" in holders.columns else _with_node_type(holders)
    per = (
        h.filter(pl.col("node_type") == "industrial")
        .with_columns(pl.col("holder_name").map_elements(_norm, return_dtype=pl.String).alias("nm"))
        .with_columns(
            pl.col("nm").replace_strict(
                {k: v[0] for k, v in names.items()}, default=None, return_dtype=pl.String
            ).alias("holder_sym")
        )
        .drop_nulls("holder_sym")
        # 十大股东与十大流通股东重复披露：同一(股东,股票)取 max
        .group_by(["holder_sym", "nm", "symbol"])
        .agg(pl.col("ratio").max().alias("ratio"))
        .filter(pl.col("holder_sym") != pl.col("symbol"))
    )
    rows: list[tuple] = []
    for rec in per.iter_rows(named=True):
        a, b = rec["holder_sym"], rec["symbol"]
        key = (a, b) if a < b else (b, a)
        if key in taken:
            continue
        ratio = float(rec["ratio"] or 0.0)
        if ratio < 1.0:
            continue
        if ratio >= 50:
            base = 0.75
        elif ratio >= 20:
            base = 0.65
        elif ratio >= 5:
            base = 0.5
        else:
            base = 0.35
        same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
        weight = round(min(0.8, base + (0.05 if same_ind else 0.0)), 3)
        short = names.get(rec["nm"], (a, a))[1]
        evidence = f"上市公司持股：{short}({a}) 持有 {ratio:.1f}%" + (
            f"·同行业 {industry.get(a)}" if same_ind else ""
        )
        rows.append((a, b, "shareholder_listed", evidence, weight))
    return rows



def _soe_group_layer(
    holders: pl.DataFrame,
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> list[tuple]:
    """同一国企集团（国资委名录口径）旗下的不同上市公司配对。

    与 holder 层的区别：holder 要求**同一个股东名称**共持，这里用名录归并
    「浙江省能源集团物资公司」「浙江省能源集团电力开发」等不同子公司到同一集团。
    """
    from .soe_registry import lookup as _soe_lookup

    h = holders if "node_type" in holders.columns else _with_node_type(holders)
    # 十大股东与十大流通股东会重复披露同一笔持股：同一股东在同一股票只取 max，
    # 否则集团合计持股会被放大近一倍（曾出现上汽口径 601963 = 6.65+6.63 = 13.3%）
    per_stock = h.filter(pl.col("node_type") == "industrial").group_by(
        ["node_key", "symbol"]
    ).agg(pl.col("ratio").max().alias("ratio"))
    names = sorted(
        {k.split(":", 1)[1] for k in per_stock["node_key"].unique().to_list() if ":" in k}
    )
    mapping = {}
    for n in names:
        e = _soe_lookup(n)
        if e is not None:
            mapping[n] = e
    if not mapping:
        return []
    with_grp = per_stock.with_columns(
        pl.col("node_key").str.split(":").list.slice(1, 100).list.join(":").alias("nm")
    ).with_columns(
        pl.col("nm").replace_strict(
            {k: v.name for k, v in mapping.items()}, default=None, return_dtype=pl.String
        ).alias("grp"),
        pl.col("nm").replace_strict(
            {k: v.level for k, v in mapping.items()}, default=None, return_dtype=pl.String
        ).alias("lvl"),
        pl.col("nm").replace_strict(
            {k: v.province for k, v in mapping.items()}, default=None, return_dtype=pl.String
        ).alias("prov"),
    ).drop_nulls("grp")
    if with_grp.is_empty():
        return []
    by_sym = with_grp.group_by(["grp", "lvl", "prov", "symbol"]).agg(
        pl.col("ratio").sum().alias("ratio")
    )
    by_grp = by_sym.group_by(["grp", "lvl", "prov"]).agg(
        pl.col("symbol").unique().alias("syms"),
        pl.struct(["symbol", "ratio"]).alias("items"),
    )
    rows: list[tuple] = []
    for rec in by_grp.iter_rows(named=True):
        # 同一股票可能同时出现在十大股东与十大流通股东，合计会超 100%，按 100 截断
        ratio_of = {it["symbol"]: min(100.0, it["ratio"] or 0.0) for it in rec["items"]}
        syms = sorted(set(rec["syms"]))
        if len(syms) < 2:
            continue
        if len(syms) > _SOE_GROUP_CAP:
            # 巨型集团（上海国盛、四川发展这类）不整组丢弃，只保留集团持股最重的前 N 只，
            # 否则一旦名录补全新子公司、标的数超过上限，整组关联会全部消失
            syms = sorted(syms, key=lambda s: -ratio_of[s])[:_SOE_GROUP_CAP]
        tag = "央企" if rec["lvl"] == "central" else f"{rec['prov']}国企"
        for a, b in combinations(syms, 2):
            if (a, b) in taken:
                continue
            # 集团合计持股取两侧较弱的一边定档：控盘 20%+ 强，1% 以下不算关联
            stake = min(float(ratio_of.get(a, 0.0)), float(ratio_of.get(b, 0.0)))
            if stake < 1.0:
                continue
            if stake >= 20.0:
                base = 0.6 if rec["lvl"] == "central" else 0.55
            elif stake >= 5.0:
                base = 0.4
            else:
                base = 0.25
            same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
            weight = round(min(0.65, base + (0.05 if same_ind else 0.0)), 3)
            evidence = (
                f"同一国企集团：{rec['grp']}（{tag}，集团口径共持 {len(syms)} 只，"
                f"两侧合计持股 {a} {ratio_of.get(a, 0):.1f}% / {b} {ratio_of.get(b, 0):.1f}%）"
            ) + (f"·同行业 {industry.get(a)}" if same_ind else "")
            rows.append((a, b, "soe_group", evidence, weight))
    return rows


def _controller_stake_layer(
    ctrl: pl.DataFrame,
    holders: pl.DataFrame,
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> list[tuple]:
    """实控人参股补齐（1.5 跳）：A 的产业实控人 X 同时持有 B（≥3%、前 5 大股东）。

    现有 group 层只用「第一大产业股东」当锚点，X 以 3%–20% 参股 B 时拼不上同一体系；
    这里按「X 既控制 A、又参股 B」补一条弱边，权重 ≤0.5，不进强关联。
    证据是硬的（两条披露事实），不做名称模糊匹配。
    """
    c = ctrl.filter(pl.col("layer") == "controller").select(["symbol", "controller_name"])
    h = holders if "node_type" in holders.columns else _with_node_type(holders)
    h = (
        h.filter(
            (pl.col("board") == "total")
            & (pl.col("node_type") == "industrial")
            & (pl.col("ratio") >= _STAKE_RATIO_FLOOR)
            & (pl.col("rank") <= _STAKE_MAX_RANK)
        )
        .group_by(["symbol", "holder_name"])
        .agg(pl.col("ratio").max(), pl.col("rank").min())
    )
    by_holder: dict[str, list[dict]] = {}
    for rec in h.iter_rows(named=True):
        by_holder.setdefault(rec["holder_name"], []).append(rec)

    rows: list[tuple] = []
    seen: set[tuple[str, str]] = set()
    for rec in c.iter_rows(named=True):
        a, x = rec["symbol"], rec["controller_name"]
        if not x:
            continue
        for s in by_holder.get(x, ()):
            b = s["symbol"]
            if not b or b == a:
                continue
            key = (a, b) if a < b else (b, a)
            if key in taken or key in seen:
                continue
            seen.add(key)
            same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
            weight = round(min(0.5, _STAKE_WEIGHT + (0.05 if same_ind else 0.0)), 3)
            evidence = (
                f"实控人参股：{x} 控制 {a}，同时持有 {b} "
                f"{s['ratio']:.1f}%（第 {s['rank']} 大股东）"
            ) + (f"·同行业 {industry.get(a)}" if same_ind else "")
            rows.append((a, b, "controller_stake", evidence, weight))
    return rows


def _finance_layer(
    holders: pl.DataFrame,
    industry: dict[str, str],
    taken: set[tuple[str, str]],
) -> list[tuple]:
    """资管/创投/PE 共同持仓（低置信层）。只与已有边去重，不参与强度排序。"""
    h = holders if "node_type" in holders.columns else _with_node_type(holders)
    if "subtype" not in h.columns:
        h = _with_identity(h) if "holder_type" in h.columns else h
    per_stock = h.group_by(["node_key", "symbol", "board"]).agg(pl.col("ratio").sum().alias("ratio"))
    # 有身份列时按 subtype 判定（更稳），没有时退回名称 token
    fin_keys: set[str] | None = None
    if "subtype" in h.columns:
        fin_keys = set(
            h.filter(pl.col("subtype").is_in(list(_FIN_SUBTYPES)))
            .select("node_key").unique().to_series().to_list()
        )
    rows: list[tuple] = []
    nodes = per_stock.filter(pl.col("node_key").str.starts_with("product:")).group_by("node_key").agg(
        pl.col("symbol").unique().alias("syms")
    )
    for rec in nodes.iter_rows(named=True):
        name = rec["node_key"].split(":", 1)[1]
        keep = rec["node_key"] in fin_keys if fin_keys is not None else _is_fin_holder(name)
        if not keep:
            continue
        syms = sorted(set(rec["syms"]))
        n = len(syms)
        if not 2 <= n <= _FIN_NODE_CAP:
            continue
        base = 0.3 if n <= 5 else (0.2 if n <= 15 else 0.1)
        for a, b in combinations(syms, 2):
            if (a, b) in taken:
                continue
            same_ind = bool(industry.get(a)) and industry.get(a) == industry.get(b)
            weight = round(min(0.35, base + (0.05 if same_ind else 0.0)), 3)
            evidence = f"资管/创投共同持仓：{name}（共持 {n} 只，低置信）" + (
                f"·同行业 {industry.get(a)}" if same_ind else ""
            )
            rows.append((a, b, "holder_fin", evidence, weight, rec["node_key"]))
    return rows


def _write_sqlite(path: Path, tables: dict[str, pl.DataFrame]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    try:
        for name, df in tables.items():
            if df is None or df.is_empty():
                con.execute(f"CREATE TABLE {name} (placeholder INTEGER)")
                continue
            cols = ", ".join(f'"{c}" {_sql_type(df.schema[c])}' for c in df.columns)
            con.execute(f"CREATE TABLE {name} ({cols})")
            placeholders = ", ".join("?" for _ in df.columns)
            con.executemany(
                f"INSERT INTO {name} VALUES ({placeholders})",
                [tuple(r) for r in df.iter_rows()],
            )
        con.execute("CREATE INDEX IF NOT EXISTS idx_peer_a ON stock_peer(symbol_a)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_peer_b ON stock_peer(symbol_b)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_holder_sym ON stock_holder(symbol)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_ctrl_sym ON stock_controller(symbol)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_tenure_key ON holder_tenure(node_key)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_tenure_sym ON holder_tenure(symbol)")
        con.commit()
    finally:
        con.close()
    tmp.replace(path)


def _sql_type(dtype: pl.DataType) -> str:
    if dtype == pl.String:
        return "TEXT"
    if dtype in (pl.Float32, pl.Float64):
        return "REAL"
    return "INTEGER"


def build_graph(data_dir: Path, *, period: str | None = None) -> dict:
    """用最新报告期股东 + 实控人快照生成 graph.sqlite。"""
    started = datetime.now(UTC)
    holders_path = data_dir / "financials" / "holders" / "part.parquet"
    ctrl_path = data_dir / "equity" / "controllers" / "part.parquet"
    if not holders_path.exists():
        return {"ok": False, "reason": "缺少 financials/holders"}
    if not ctrl_path.exists():
        return {"ok": False, "reason": "缺少 equity/controllers，请先 sync_controllers"}

    holders = pl.read_parquet(holders_path)
    # 全量行数用于消歧同全称的旧代码（不能被下面的报告期过滤截断）
    holder_counts = dict(holders.group_by("symbol").len().iter_rows())
    ctrl = pl.read_parquet(ctrl_path)
    # 更名留下的旧代码不是独立标的：整行剔除，避免同实控人层出现「自己连自己」
    stale = _live_symbol_map(data_dir, holder_counts)
    if stale:
        holders = holders.filter(~pl.col("symbol").is_in(list(stale)))
        ctrl = ctrl.filter(~pl.col("symbol").is_in(list(stale)))
    # 只保留 A 股域：东财十大股东整表含 B 股/三板，B 股与 A 股同属一家发行人，
    # 共享控股股东 → 必然生成一条「自己关联自己」的高权重边，且没有简称可展示。
    holders = holders.filter(
        pl.col("symbol").map_elements(_is_a_share, return_dtype=pl.Boolean)
    )
    ctrl = ctrl.filter(
        pl.col("symbol").map_elements(_is_a_share, return_dtype=pl.Boolean)
    )
    history_all = holders  # 两榜全量历史：变动对比要用
    history = holders.filter(pl.col("board") == "total")  # 持续期数只看总股本榜
    if period:
        holders = holders.filter(pl.col("period_end") == pl.lit(period).str.strptime(pl.Date, "%Y-%m-%d"))
    if holders.is_empty():
        return {"ok": False, "reason": f"报告期 {period} 无股东数据"}
    latest = holders["period_end"].max()
    holders = holders.filter(pl.col("period_end") == latest)

    industry = _industry_map(data_dir)
    holders = _with_node_type(holders)
    holders = _with_identity(holders)
    ctrl = ctrl.with_columns(
        pl.when(pl.col("controller_type") == "gov")
        .then(pl.lit("controller_gov"))
        .otherwise(pl.lit("controller"))
        .alias("layer")
    )

    # 股东变动：近 4 期持续期数 + 与上一期的持股变化（只做展示与降权，不新增边）
    periods_hist = sorted(history["period_end"].unique().to_list())[-4:]
    key_by_norm = {
        _norm(name): key
        for name, key in holders.select(["holder_name", "node_key"]).unique().rows()
    }
    persistence = _holder_persistence(
        history.filter(pl.col("period_end").is_in(periods_hist)),
        key_by_norm,
    )
    if len(periods_hist) < 2:
        persistence = None  # 只有一期时「持续 1 期」没有信息量，不降权
    tenure_df = _holder_tenure(history, key_by_norm)
    tenure = {
        (r["node_key"], r["symbol"]): (
            r["periods"], r["first_period"], r["last_period"], r["periods_csv"]
        )
        for r in tenure_df.iter_rows(named=True)
    }
    tenure = _top_up_latest(tenure, holders, latest)
    all_periods = sorted(history["period_end"].unique().to_list())
    period_index = {d: i for i, d in enumerate(all_periods)}
    prev_period = periods_hist[-2] if len(periods_hist) >= 2 else None
    if prev_period is not None:
        prev = (
            history_all.filter(pl.col("period_end") == prev_period)
            .with_columns(
                pl.col("holder_name").map_elements(_norm, return_dtype=pl.String).alias("_norm")
            )
            .with_columns(pl.col("_norm").replace(key_by_norm, default=None).alias("node_key"))
            .group_by(["symbol", "board", "node_key"])
            .agg(pl.col("ratio").sum().alias("prev_ratio"))
        )
        holders = holders.join(prev, on=["symbol", "board", "node_key"], how="left")
        holders = holders.with_columns(
            pl.when(pl.col("prev_ratio").is_null())
            .then(pl.lit("新进"))
            .when(pl.col("ratio") - pl.col("prev_ratio") > 0.05)
            .then(pl.lit("增持"))
            .when(pl.col("prev_ratio") - pl.col("ratio") > 0.05)
            .then(pl.lit("减持"))
            .otherwise(pl.lit("持平"))
            .alias("chg_status")
        )
    else:
        holders = holders.with_columns(
            pl.lit(None, dtype=pl.Float64).alias("prev_ratio"),
            pl.lit(None, dtype=pl.String).alias("chg_status"),
        )

    controller_pairs = _controller_layer(ctrl, industry)
    holder_meta_list: list[tuple[str, str, int, int, object]] = []
    holder_pairs, nodes = _holder_layer(
        holders, industry, persistence, tenure, period_index, latest,
        meta_list=holder_meta_list,
    )
    # 同一股票对可能被多个共同股东命中：保留关联度最高的一条（与查询层取 max 一致），
    # 同持期数/同步标记跟着存活的那条走，避免证据与徽标来自不同股东
    best_pair: dict[tuple[str, str], tuple[tuple, tuple[str, str, int, int, object]]] = {}
    # 权重相同的多条边按（同持期数、股东 key）定序，避免 group_by 输出顺序变化
    # 让「同步建仓」这类随存活边走的徽标在两次重建之间漂移
    ranked = sorted(
        zip(holder_pairs, holder_meta_list),
        key=lambda x: (-x[0][4], -x[1][2], x[0][5]),
    )
    for row, m in ranked:
        k = (row[0], row[1])
        cur = best_pair.get(k)
        if cur is None or row[4] > cur[0][4]:
            best_pair[k] = (row, m)
    holder_pairs = [r for r, _ in best_pair.values()]
    holder_meta = {(r[0], r[1]): (m[2], m[3], m[4], m[5]) for r, m in best_pair.values()}
    nodes = nodes.join(
        holders.select(["node_key", "identity", "subtype", "ownership", "confidence"])
        .unique(subset=["node_key"]),
        on="node_key",
        how="left",
    )
    # group 只做「补断裂」：同实控人、共同产业股东已有的股票对不再重复出边
    taken = {(a, b) if a < b else (b, a) for a, b, *_ in controller_pairs + holder_pairs}
    # 上市公司直接持股：一对一控股，holder 层（同名共持多只）覆盖不到，
    # 证据最硬，排在 group/soe_group 之前优先成边
    listed_pairs = _shareholder_listed_layer(
        holders, _company_names(data_dir, holder_counts), industry, taken
    )
    taken |= {(a, b) if a < b else (b, a) for a, b, *_ in listed_pairs}
    anchors = group_anchors(ctrl, holders)
    group_pairs, _ = _group_layer(anchors, industry, taken)
    taken |= {(a, b) if a < b else (b, a) for a, b, *_ in group_pairs}
    soe_pairs = _soe_group_layer(holders, industry, taken)
    taken |= {(a, b) if a < b else (b, a) for a, b, *_ in soe_pairs}
    # 实控人参股补齐：group 只认第一大股东，X 参股 3%–20% 的标的在这里补一条弱边
    stake_pairs = _controller_stake_layer(ctrl, holders, industry, taken)
    taken |= {(a, b) if a < b else (b, a) for a, b, *_ in stake_pairs}
    fin_pairs = _finance_layer(holders, industry, taken)

    # holder / holder_fin 的边带股东 node_key（via_key），抽屉据此直连，不再靠股东名反查；
    # 其余层本来就有明确的实控人/集团锚点，via_key 留空
    def _pad(rows: list[tuple]) -> list[tuple]:
        return [tuple(r) + (None,) if len(r) == 5 else tuple(r) for r in rows]

    all_pairs = (
        _pad(controller_pairs) + _pad(holder_pairs) + _pad(listed_pairs)
        + _pad(group_pairs) + _pad(soe_pairs) + _pad(stake_pairs) + _pad(fin_pairs)
    )
    pairs = pl.DataFrame(
        all_pairs,
        schema={
            "symbol_a": pl.String,
            "symbol_b": pl.String,
            "layer": pl.String,
            "evidence": pl.String,
            "weight": pl.Float64,
            "via_key": pl.String,
        },
        orient="row",
    ) if all_pairs else pl.DataFrame(
        schema={"symbol_a": pl.String, "symbol_b": pl.String, "layer": pl.String,
                "evidence": pl.String, "weight": pl.Float64, "via_key": pl.String}
    )

    if pairs.is_empty():
        pairs = pairs.with_columns(
            pl.Series("hold_periods", [], dtype=pl.Int64),
            pl.Series("sync_flag", [], dtype=pl.Int64),
            pl.Series("since_period", [], dtype=pl.Date),
            pl.Series("run_periods", [], dtype=pl.Int64),
        )
    else:
        # 同持期数/同步标记只属于共同产业股东层；别的层同 pair 不能借用
        _hp = [
            holder_meta.get((r[0], r[1]), (0, 0, None, 0)) if r[2] == "holder" else (0, 0, None, 0)
            for r in pairs.iter_rows()
        ]
        pairs = pairs.with_columns(
            pl.Series("hold_periods", [x[0] for x in _hp], dtype=pl.Int64),
            pl.Series("sync_flag", [x[1] for x in _hp], dtype=pl.Int64),
            pl.Series("since_period", [x[2] for x in _hp], dtype=pl.Date),
            pl.Series("run_periods", [x[3] for x in _hp], dtype=pl.Int64),
        )

    stock_controller = ctrl.filter(pl.col("controller_name").is_not_null()).select(
        [
            "symbol",
            "controller_name",
            "controller_ratio",
            pl.col("layer"),
            (pl.col("controller_type") + ":" + pl.col("controller_name").map_elements(
                _norm, return_dtype=pl.String)).alias("node_key"),
        ]
    )

    stock_holder = holders.select(
        ["symbol", "board", "period_end", "rank", "holder_name", "node_key",
         "node_type", "identity", "subtype", "ownership", "shares", "ratio",
         "prev_ratio", "chg_status", "holder_code"]
    )

    _write_sqlite(
        data_dir / "equity" / "graph.sqlite",
        {
            "stock_peer": pairs,
            "stock_controller": stock_controller,
            "stock_holder": stock_holder,
            "holder_node": nodes.select([
                "node_key", "display_name", "node_type", "identity", "subtype",
                "ownership", "confidence", "stocks", "total_ratio",
            ]),
            "holder_tenure": tenure_df,
            "stock_group": pl.DataFrame(
                [
                    {"symbol": r["symbol"], "group_name": r["group"],
                     "group_ratio": r["ratio"], "source": r["source"]}
                    for r in anchors
                ],
                schema={"symbol": pl.String, "group_name": pl.String,
                        "group_ratio": pl.Float64, "source": pl.String},
                orient="row",
            ),
        },
    )

    by_layer = pairs.group_by("layer").len().sort("layer").to_dicts() if not pairs.is_empty() else []
    stats = {
        "ok": True,
        "built_at": datetime.now(UTC).isoformat(),
        "period_end": str(latest),
        "pairs": pairs.height,
        "by_layer": by_layer,
        "stocks_with_controller": stock_controller.height,
        "holder_rows": stock_holder.height,
        "nodes": nodes.height,
        "identity_counts": {
            r["identity"]: r["len"]
            for r in nodes.group_by("identity").len().sort("len", descending=True).to_dicts()
        },
        "subtype_counts": {
            r["subtype"]: r["len"]
            for r in nodes.group_by("subtype").len().sort("len", descending=True).to_dicts()
        },
        "holder_tenure_rows": tenure_df.height,
        "sync_pairs": int((pairs["sync_flag"] > 0).sum()) if not pairs.is_empty() else 0,
        "holder_persistence": {
            "periods": [str(p) for p in periods_hist],
            "single_period_edges": sum(1 for r in holder_pairs if "仅本期共持" in r[3]),
            "multi_period_edges": sum(1 for r in holder_pairs if "连续同持" in r[3]),
        },
        "elapsed_seconds": round((datetime.now(UTC) - started).total_seconds(), 1),
    }
    atomic_write_text(
        data_dir / "equity" / "meta.json",
        json.dumps({**stats, "controller_sync": _read_ctrl_meta(data_dir)}, ensure_ascii=False, indent=2),
    )
    logger.info("股权图谱构建完成: %s", stats)
    return stats


def _read_ctrl_meta(data_dir: Path) -> dict:
    p = data_dir / "equity" / "meta.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text())
        return {k: data.get(k) for k in ("symbols", "named", "failed_count", "elapsed_seconds")}
    except Exception:  # noqa: BLE001
        return {}


def explain(data_dir: Path, symbol: str, *, limit: int = 15) -> dict:
    """查一只股票的关联（读 graph.sqlite），用于人工抽查。"""
    path = data_dir / "equity" / "graph.sqlite"
    if not path.exists():
        return {"ok": False, "reason": "graph.sqlite 不存在"}
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    try:
        peers = [dict(r) for r in con.execute(
            """
            SELECT symbol_b AS peer, layer, evidence, weight, hold_periods, sync_flag, since_period FROM stock_peer WHERE symbol_a = ?
            UNION
            SELECT symbol_a AS peer, layer, evidence, weight, hold_periods, sync_flag, since_period FROM stock_peer WHERE symbol_b = ?
            ORDER BY weight DESC LIMIT ?
            """,
            (symbol, symbol, limit),
        )]
        ctrl = [dict(r) for r in con.execute(
            "SELECT controller_name, controller_ratio, layer FROM stock_controller WHERE symbol = ?",
            (symbol,),
        )]
        holders = [dict(r) for r in con.execute(
            "SELECT holder_name, node_type, ratio, node_key FROM stock_holder "
            "WHERE symbol = ? ORDER BY ratio DESC LIMIT 12",
            (symbol,),
        )]
    finally:
        con.close()
    return {"ok": True, "symbol": symbol, "controller": ctrl, "peers": peers, "holders": holders}


# ---- 查询层（API 用）------------------------------------------------------

_NODE_TYPE_LABEL = {
    "person": "个人",
    "channel": "通道",
    "qfii": "外资",
    "product": "产品/机构",
    "gov": "国资",
    "industrial": "产业",
}
_LAYER_LABEL = {
    "controller": "同实控人",
    "controller_gov": "同国资实控人",
    "group": "同集团",
    "soe_group": "同国企集团",
    "controller_stake": "实控人参股",
    "holder": "共同股东",
    "shareholder_listed": "上市公司持股",
    "holder_fin": "资管/创投持仓",
}


def _recent_quarters(latest, n: int = 8) -> list[str]:
    """从最新报告期往前推 n 个自然季度，返回 ["2025Q4", …, "2026Q3"]。"""
    if not latest:
        return []
    if isinstance(latest, str):  # 测试库把日期存成 TEXT
        try:
            latest = datetime.strptime(latest[:10], "%Y-%m-%d").date()
        except ValueError:
            return []
    y, q = latest.year, (latest.month - 1) // 3 + 1
    out = []
    for _ in range(n):
        out.append(f"{y}Q{q}")
        q -= 1
        if q == 0:
            y, q = y - 1, 4
    return list(reversed(out))


def _clean_name(name: str | None) -> str | None:
    """去掉除权除息前缀（XD/XR/DR），行情表的简称会被这些前缀挤占长度。"""
    if not name:
        return None
    return re.sub(r"^(XD|XR|DR)(?=[^A-Za-z])", "", name.strip()) or None


# A 股代码域：沪深主板/创业板/科创板 + 北交所。
# 排除 B 股（200/900/201）、老三板（400）与各种非股票代码——它们会作为
# 独立节点混进共同股东层，且 instruments 里没有名称，页面上就是「—」。
_A_SHARE_PREFIXES = {
    "SH": ("600", "601", "603", "605", "688", "689"),
    "SZ": ("000", "001", "002", "003", "300", "301", "302"),
    "BJ": ("43", "83", "87", "88", "92"),
}


def _is_a_share(symbol: str | None) -> bool:
    """是否 A 股/北交所标的（带交易所后缀）。B 股、三板、指数一律 False。"""
    s = str(symbol or "").strip().upper()
    code, _, exchange = s.partition(".")
    if len(code) != 6 or not exchange:
        return False
    prefixes = _A_SHARE_PREFIXES.get(exchange)
    return bool(prefixes) and code.startswith(prefixes)


def _db(data_dir: Path) -> sqlite3.Connection | None:
    path = data_dir / "equity" / "graph.sqlite"
    if not path.exists():
        return None
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


LAYER_KEYS = tuple(_LAYER_LABEL)


def _apply_weight_filter(
    merged: dict[tuple[str, str], dict],
    min_weight: float,
    include_fin: bool,
) -> dict[tuple[str, str], dict]:
    """按关联度裁剪；include_fin 时保留资管/创投低置信线索。

    资管/创投层权重上限 0.35，永远够不到强关联阈值；它们仍要能出现在
    「只看强关联」视图里（灰显置底），所以单独豁免，不改权重口径。
    """
    if min_weight <= 0:
        return merged
    return {
        k: v
        for k, v in merged.items()
        if v["weight"] >= min_weight or (include_fin and v["layer"] == "holder_fin")
    }


def query_symbol(
    data_dir: Path,
    symbol: str,
    *,
    limit: int = 30,
    layers: set[str] | None = None,
    min_weight: float = 0.0,
    include_fin: bool = False,
) -> dict:
    """个股关联视图：实控人 + 关联股票 + 十大股东。

    layers / min_weight 在截断到 limit 之前生效，保证「只看某层」「只看强关联」
    时拿到的是该条件下的完整结果，而不是前 N 条里再筛。
    peer_layers / peer_total_all 始终按未筛选全集统计，用于筛选条的计数。
    """
    con = _db(data_dir)
    if con is None:
        return {"ok": False, "reason": "graph.sqlite 不存在，请先构建图谱"}
    try:
        try:
            ctrl = [dict(r) for r in con.execute(
                "SELECT controller_name, controller_ratio, layer, node_key "
                "FROM stock_controller WHERE symbol = ?",
                (symbol,),
            )]
        except sqlite3.OperationalError:
            return {"ok": False, "reason": "图谱表缺失，请重建"}
        try:
            holder_rows = con.execute(
                "SELECT holder_name, node_type, identity, subtype, ownership, ratio, shares, "
                "rank, board, node_key, prev_ratio, chg_status FROM stock_holder WHERE symbol = ? "
                "ORDER BY CASE board WHEN 'total' THEN 0 ELSE 1 END, rank LIMIT 40",
                (symbol,),
            )
        except sqlite3.OperationalError:
            # 旧库没有身份列时退化为原查询，避免整页 500
            holder_rows = con.execute(
                "SELECT holder_name, node_type, ratio, shares, rank, board, node_key, "
                "NULL AS prev_ratio, NULL AS chg_status "
                "FROM stock_holder WHERE symbol = ? "
                "ORDER BY CASE board WHEN 'total' THEN 0 ELSE 1 END, rank LIMIT 40",
                (symbol,),
            )
        holders = [dict(r) for r in holder_rows]
        # via_key（holder/holder_fin 的股东 node_key）是后加的列，旧库没有时退化为 NULL
        peer_cols = {r[1] for r in con.execute("PRAGMA table_info(stock_peer)")}
        via_col = "via_key" if "via_key" in peer_cols else "NULL AS via_key"
        run_col = "run_periods" if "run_periods" in peer_cols else "NULL AS run_periods"
        try:
            raw = [dict(r) for r in con.execute(
                f"""
                SELECT symbol_b AS peer, layer, evidence, weight, hold_periods, sync_flag, since_period, {via_col}, {run_col} FROM stock_peer WHERE symbol_a = ?
                UNION ALL
                SELECT symbol_a AS peer, layer, evidence, weight, hold_periods, sync_flag, since_period, {via_col}, {run_col} FROM stock_peer WHERE symbol_b = ?
                ORDER BY weight DESC
                """,
                (symbol, symbol),
            )]
        except sqlite3.OperationalError:
            # 旧库没有 hold_periods / sync_flag：口径退化为「无期数、无同步标记」
            raw = [dict(r) for r in con.execute(
                """
                SELECT symbol_b AS peer, layer, evidence, weight,
                       NULL AS hold_periods, NULL AS sync_flag, NULL AS since_period,
                       NULL AS via_key, NULL AS run_periods FROM stock_peer WHERE symbol_a = ?
                UNION ALL
                SELECT symbol_a AS peer, layer, evidence, weight,
                       NULL AS hold_periods, NULL AS sync_flag, NULL AS since_period,
                       NULL AS via_key, NULL AS run_periods FROM stock_peer WHERE symbol_b = ?
                ORDER BY weight DESC
                """,
                (symbol, symbol),
            )]
        # 同一只标的可能既有「同实控人」又有「共同股东」，只保留最强的一条
        merged: dict[str, dict] = {}
        for r in raw:
            if not _is_a_share(r["peer"]):
                continue  # 旧库兜底：B 股/三板边即使还在库里也不返回
            cur = merged.get(r["peer"])
            if cur is None or r["weight"] > cur["weight"]:
                merged[r["peer"]] = r
        # 分层计数、全集总数、强关联数都按未筛选全集统计（筛选条与概览卡要稳定）
        peer_total_all = len(merged)
        strong_peers = sum(1 for r in merged.values() if r["weight"] >= 0.6)
        peer_layers: dict[str, int] = {}
        for r in merged.values():
            peer_layers[r["layer"]] = peer_layers.get(r["layer"], 0) + 1
        if layers:
            merged = {k: v for k, v in merged.items() if v["layer"] in layers}
        if min_weight > 0:
            merged = _apply_weight_filter(merged, min_weight, include_fin)
        peers = sorted(merged.values(), key=lambda r: r["weight"], reverse=True)[:limit]
        total_peers = len(merged)
        period = con.execute("SELECT MAX(period_end) FROM stock_holder").fetchone()[0]
        # 共同股东行的迷你时间轴：与该行抽屉同一口径（这名股东在两边的 periods_csv 求交），
        # 列表页不点开也能看出这条边是「一直同持」还是「中间断过」
        recent = _recent_quarters(period, 8) if period else []
        if recent:
            keys = {
                p["via_key"]
                for p in peers
                if p.get("via_key") and p["layer"] in ("holder", "holder_fin")
            }
            # 本股这一侧的 tenure 也要取出来，才能算交集（只查对端会永远拿不到 symbol 行）
            pairs = [(k, p["peer"]) for k in keys for p in peers if p.get("via_key") == k]
            pairs += [(k, symbol) for k in keys]
            tenure: dict[tuple[str, str], set[str]] = {}
            if pairs:
                try:
                    marks = ",".join(["(?,?)"] * len(pairs))
                    args = [x for pair in pairs for x in pair]
                    for r in con.execute(
                        "SELECT node_key, symbol, periods_csv FROM holder_tenure "
                        f"WHERE (node_key, symbol) IN ({marks})",
                        args,
                    ):
                        tenure[(r[0], r[1])] = {q for q in (r[2] or "").split("|") if q}
                except sqlite3.OperationalError:
                    # 旧库没有 holder_tenure：不给时间轴，前端自动退回纯文字
                    tenure = {}
            for p in peers:
                key = p.get("via_key")
                if not key:
                    continue
                if (key, symbol) not in tenure or (key, p["peer"]) not in tenure:
                    continue
                sub_csv = tenure[(key, symbol)]
                peer_csv = tenure[(key, p["peer"])]
                p["timeline"] = [q for q in recent if q in peer_csv]
                p["co_timeline"] = [q for q in recent if q in sub_csv and q in peer_csv]
                # 全历史区间：与抽屉同一套 _runs，own=这名股东在该股票上的在册段，
                # co=两边的交集段（列表行内条与抽屉条因此可以直接对账）
                own_runs = _runs(sorted(peer_csv, key=_q_ord))
                co_runs = _runs(sorted(sub_csv & peer_csv, key=_q_ord))
                p["own_runs"] = own_runs
                p["own_span"] = (
                    {"start": own_runs[0]["start"], "end": own_runs[-1]["end"]}
                    if own_runs
                    else None
                )
                p["co_runs"] = co_runs
                p["co_span"] = (
                    {"start": co_runs[0]["start"], "end": co_runs[-1]["end"]}
                    if co_runs
                    else None
                )

        group_size = None
        if ctrl:
            ctrl_size = con.execute(
                "SELECT COUNT(*) FROM stock_controller WHERE controller_name = ?",
                (ctrl[0]["controller_name"],),
            ).fetchone()[0]
            # 集团层用第一大产业股东补齐披露口径差异，集团规模以 stock_group 为准
            grp_size = con.execute(
                "SELECT COUNT(*) FROM stock_group WHERE group_name = ?",
                (ctrl[0]["controller_name"],),
            ).fetchone()[0]
            group_size = max(ctrl_size, grp_size)
            ctrl[0]["layer_label"] = _LAYER_LABEL.get(ctrl[0]["layer"], ctrl[0]["layer"])
            ctrl[0]["group_size"] = group_size
    finally:
        con.close()

    names = _name_map(data_dir)
    industry = _industry_map(data_dir)
    for p in peers:
        p["name"] = _clean_name(names.get(p["peer"]))
        p["industry"] = industry.get(p["peer"])
        p["layer_label"] = _LAYER_LABEL.get(p["layer"], p["layer"])
    for h in holders:
        h["node_type_label"] = _NODE_TYPE_LABEL.get(h["node_type"], h["node_type"])
        h["subtype_label"] = SUBTYPE_LABELS.get(h.get("subtype") or "", h["node_type_label"])
        h["identity_label"] = IDENTITY_LABELS.get(h.get("identity") or "", "")
        h["ownership_label"] = OWNERSHIP_LABELS.get(h.get("ownership") or "", "")

    return {
        "ok": True,
        "symbol": symbol,
        "name": _clean_name(names.get(symbol)),
        "industry": industry.get(symbol),
        "period_end": period,
        "recent_periods": recent,
        "controller": ctrl,
        "peers": peers,
        "peer_total": total_peers,
        "peer_total_all": peer_total_all,
        "strong_total": strong_peers,
        "peer_layers": peer_layers,
        "filters": {
            "layers": sorted(layers) if layers else [],
            "min_weight": min_weight,
            "include_fin": include_fin,
        },
        "holders": holders,
    }


def query_groups(data_dir: Path, *, min_members: int = 2, limit: int = 50, q: str = "") -> dict:
    """实控人集团列表：按成员数倒序，带成员代码/名称。"""
    con = _db(data_dir)
    if con is None:
        return {"ok": False, "reason": "graph.sqlite 不存在"}
    where = "controller_name LIKE ?" if q else "1=1"
    args: list = [f"%{q}%"] if q else []
    try:
        rows = con.execute(
            f"""
            SELECT controller_name, layer, COUNT(*) AS members, GROUP_CONCAT(symbol) AS syms
            FROM stock_controller
            WHERE {where}
            GROUP BY controller_name, layer
            HAVING COUNT(*) >= ?
            ORDER BY members DESC
            LIMIT ?
            """,
            [*args, min_members, limit],
        ).fetchall()
        total = con.execute(
            f"""
            SELECT COUNT(*) FROM (
                SELECT controller_name FROM stock_controller WHERE {where}
                GROUP BY controller_name HAVING COUNT(*) >= ?
            )
            """,
            [*args, min_members],
        ).fetchone()[0]
    finally:
        con.close()

    names = _name_map(data_dir)
    industry = _industry_map(data_dir)
    groups = []
    for r in rows:
        syms = (r["syms"] or "").split(",")
        groups.append({
            "controller_name": r["controller_name"],
            "layer": r["layer"],
            "layer_label": _LAYER_LABEL.get(r["layer"], r["layer"]),
            "members": r["members"],
            "stocks": [
                {"symbol": s, "name": _clean_name(names.get(s)), "industry": industry.get(s)}
                for s in syms[:20]
            ],
        })
    return {"ok": True, "total": total, "groups": groups}


def _holder_row_to_dict(r: sqlite3.Row | dict) -> dict:
    d = dict(r)
    d["node_type_label"] = _NODE_TYPE_LABEL.get(d.get("node_type") or "", d.get("node_type") or "")
    d["subtype_label"] = SUBTYPE_LABELS.get(d.get("subtype") or "", d["node_type_label"])
    d["identity_label"] = IDENTITY_LABELS.get(d.get("identity") or "", "")
    d["ownership_label"] = OWNERSHIP_LABELS.get(d.get("ownership") or "", "")
    return d


def search_holders(data_dir: Path, *, q: str, limit: int = 20) -> dict:
    """按股东名搜节点（十大股东口径），按覆盖股票数倒序。"""
    q = (q or "").strip()
    if not q:
        return {"ok": True, "total": 0, "holders": []}
    con = _db(data_dir)
    if con is None:
        return {"ok": False, "reason": "graph.sqlite 不存在"}
    try:
        rows = con.execute(
            "SELECT node_key, display_name, node_type, identity, subtype, ownership, "
            "confidence, stocks, total_ratio FROM holder_node "
            "WHERE display_name LIKE ? ORDER BY stocks DESC, total_ratio DESC LIMIT ?",
            (f"%{q}%", limit),
        ).fetchall()
    except sqlite3.OperationalError:
        return {"ok": False, "reason": "图谱表缺失，请重建"}
    finally:
        con.close()
    return {"ok": True, "total": len(rows), "holders": [_holder_row_to_dict(r) for r in rows]}


def query_holder(
    data_dir: Path, *, key: str | None = None, name: str | None = None, limit: int = 200
) -> dict:
    """股东板块：节点画像 + 名下 A 股持仓（双榜按每只取最高比例去重）。

    优先用 node_key（同名不同写法会在建图时归一到同一 key），没有 key 时按展示名精确匹配。
    """
    con = _db(data_dir)
    if con is None:
        return {"ok": False, "reason": "graph.sqlite 不存在"}
    key = (key or "").strip()
    name = (name or "").strip()
    if not key and not name:
        return {"ok": False, "reason": "需要 key 或 name"}
    try:
        if key:
            node = con.execute(
                "SELECT node_key, display_name, node_type, identity, subtype, ownership, "
                "confidence, stocks, total_ratio FROM holder_node WHERE node_key = ?",
                (key,),
            ).fetchone()
            if node is None:
                # key 可能来自旧库/别处，回退按名字找
                node = con.execute(
                    "SELECT node_key, display_name, node_type, identity, subtype, ownership, "
                    "confidence, stocks, total_ratio FROM holder_node "
                    "WHERE display_name = ? ORDER BY stocks DESC LIMIT 1",
                    (name,),
                ).fetchone()
        else:
            node = con.execute(
                "SELECT node_key, display_name, node_type, identity, subtype, ownership, "
                "confidence, stocks, total_ratio FROM holder_node "
                "WHERE display_name = ? ORDER BY stocks DESC LIMIT 1",
                (name,),
            ).fetchone()
        if node is None:
            return {"ok": False, "reason": "未找到该股东"}
        node_key = node["node_key"]
        rows = con.execute(
            """
            SELECT symbol,
                   MAX(ratio) AS ratio,
                   MAX(shares) AS shares,
                   MIN(rank) AS rank,
                   MAX(period_end) AS period_end,
                   GROUP_CONCAT(DISTINCT board) AS boards
            FROM stock_holder WHERE node_key = ?
            GROUP BY symbol
            ORDER BY ratio DESC, symbol
            LIMIT ?
            """,
            (node_key, limit),
        ).fetchall()
        latest = con.execute("SELECT MAX(period_end) FROM stock_holder").fetchone()[0]
        try:
            tenure = {
                r["symbol"]: dict(r)
                for r in con.execute(
                    "SELECT symbol, periods, first_period, last_period, periods_csv FROM holder_tenure "
                    "WHERE node_key = ?",
                    (node_key,),
                )
            }
            exit_total = con.execute(
                "SELECT COUNT(*) FROM holder_tenure WHERE node_key = ? AND last_period < ?",
                (node_key, latest),
            ).fetchone()[0]
            exited = [
                dict(r)
                for r in con.execute(
                    "SELECT symbol, periods, last_period, periods_csv FROM holder_tenure "
                    "WHERE node_key = ? AND last_period < ? "
                    "ORDER BY last_period DESC, periods DESC LIMIT 20",
                    (node_key, latest),
                )
            ]
        except sqlite3.OperationalError:
            tenure, exited, exit_total = {}, [], 0
    except sqlite3.OperationalError:
        return {"ok": False, "reason": "图谱表缺失，请重建"}
    finally:
        con.close()

    names = _name_map(data_dir)
    industry = _industry_map(data_dir)
    rows = [r for r in rows if _is_a_share(r["symbol"])]
    exited = [e for e in exited if _is_a_share(e["symbol"])]
    exit_total = len(exited)
    holdings = []

    def _own_runs(sym: str) -> tuple[list[dict], dict | None]:
        """该股东在某只股票上的全历史持有区间（连续段），供页面画区间条。"""
        csv = (tenure.get(sym) or {}).get("periods_csv") or ""
        runs = _runs([q for q in csv.split("|") if q])
        span = {"start": runs[0]["start"], "end": runs[-1]["end"]} if runs else None
        return runs, span

    for r in rows:
        boards = (r["boards"] or "").split(",")
        runs, span = _own_runs(r["symbol"])
        holdings.append({
            "symbol": r["symbol"],
            "name": _clean_name(names.get(r["symbol"])),
            "industry": industry.get(r["symbol"]),
            "ratio": r["ratio"],
            "shares": r["shares"],
            "rank": r["rank"],
            "period_end": r["period_end"],
            "boards": [b for b in ("total", "float") if b in boards],
            "periods": (tenure.get(r["symbol"]) or {}).get("periods"),
            "first_period": (tenure.get(r["symbol"]) or {}).get("first_period"),
            "timeline": ((tenure.get(r["symbol"]) or {}).get("periods_csv") or "").split("|") if (tenure.get(r["symbol"]) or {}).get("periods_csv") else [],
            "runs": runs,
            "span": span,
        })
    exits = []
    for e in exited:
        runs, span = _own_runs(e["symbol"])
        exits.append({
            "symbol": e["symbol"],
            "name": _clean_name(names.get(e["symbol"])),
            "industry": industry.get(e["symbol"]),
            "periods": e["periods"],
            "last_period": e["last_period"],
            "timeline": (e["periods_csv"] or "").split("|") if e["periods_csv"] else [],
            "runs": runs,
            "span": span,
        })
    prof = _holder_row_to_dict(node)
    return {
        "ok": True,
        "holder": prof,
        "holdings": holdings,
        "holding_total": len(holdings),
        "sum_ratio": round(sum((h["ratio"] or 0) for h in holdings), 2),
        "max_ratio": max((h["ratio"] or 0) for h in holdings) if holdings else None,
        "exits": exits,
        "exit_total": exit_total,
        "recent_periods": _recent_quarters(latest, 8),
    }


def _quarter_axis(lo: str, hi: str) -> list[str]:
    """报告期轴：从 lo 到 hi 的季末日期序列。

    `stock_holder` 只保留最新一期，不能拿它 DISTINCT 当轴（会只剩一格），
    所以按自然季度铺满；报告期固定为 3/6/9/12 月末，索引差即「相差几期」。
    """
    y, m = int(lo[:4]), int(lo[5:7])
    end_m = ((m - 1) // 3 + 1) * 3
    out: list[str] = []
    while True:
        nxt = date(y + 1, 1, 1) if end_m == 12 else date(y, end_m + 1, 1)
        s = (nxt - timedelta(days=1)).isoformat()
        if s > hi:
            break
        out.append(s)
        if end_m == 12:
            y, end_m = y + 1, 3
        else:
            end_m += 3
    return out


def query_holder_path(
    data_dir: Path,
    symbol: str,
    *,
    key: str | None = None,
    name: str | None = None,
    limit: int = 80,
) -> dict:
    """一条共同股东关系的可读路径：本股 ← 股东 → 名下其他股票（含同期进出）。

    与 `query_holder` 的区别：这里以「某只股票 + 某个股东」为起点，
    每条腿带 first_period / last_period，并标出与起点是否同步进出，
    供关联页的「路径」抽屉直接渲染；已退出的腿也带上（说明这个股东以前还拿过谁）。
    """
    con = _db(data_dir)
    if con is None:
        return {"ok": False, "reason": "graph.sqlite 不存在"}
    key = (key or "").strip()
    name = (name or "").strip()
    if not key and not name:
        return {"ok": False, "reason": "需要 key 或 name"}
    try:
        node = None
        if key:
            node = con.execute(
                "SELECT node_key, display_name, node_type, identity, subtype, ownership, "
                "confidence, stocks, total_ratio FROM holder_node WHERE node_key = ?",
                (key,),
            ).fetchone()
        if node is None and name:
            node = con.execute(
                "SELECT node_key, display_name, node_type, identity, subtype, ownership, "
                "confidence, stocks, total_ratio FROM holder_node "
                "WHERE display_name = ? ORDER BY stocks DESC LIMIT 1",
                (name,),
            ).fetchone()
        if node is None:
            return {"ok": False, "reason": "未找到该股东"}
        node_key = node["node_key"]
        latest = con.execute("SELECT MAX(period_end) FROM stock_holder").fetchone()[0]
        lo = con.execute("SELECT MIN(first_period) FROM holder_tenure").fetchone()[0]
        hi = con.execute("SELECT MAX(last_period) FROM holder_tenure").fetchone()[0]
        periods = _quarter_axis(str(lo)[:10], str(hi)[:10]) if lo and hi else []
        # holder_tenure 的 period 列与 stock_holder.period_end 可能一个是 TEXT、一个是 DATE，
        # 统一截成 YYYY-MM-DD 再比对，否则成员判断恒为 False，路径里的「同期」全变成 null
        idx = {str(p)[:10]: i for i, p in enumerate(periods)}
        last_idx = len(periods) - 1
        tenure = {
            r["symbol"]: dict(r)
            for r in con.execute(
                "SELECT symbol, periods, first_period, last_period, periods_csv FROM holder_tenure "
                "WHERE node_key = ?",
                (node_key,),
            )
        }
        live = {
            r["symbol"]: dict(r)
            for r in con.execute(
                "SELECT symbol, MAX(ratio) AS ratio, MIN(rank) AS rank, MAX(period_end) AS period_end "
                "FROM stock_holder WHERE node_key = ? GROUP BY symbol",
                (node_key,),
            )
        }
    except sqlite3.OperationalError:
        return {"ok": False, "reason": "图谱表缺失，请重建"}
    finally:
        con.close()

    names = _name_map(data_dir)
    industry = _industry_map(data_dir)
    # 近 8 期（自然季度，含当期）：路径腿用和股东页同一套迷你时间轴，
    # 亮格 = 该股东在该期出现在前十大；periods_csv 是建图时写入的 2024Q1 形式标签
    recent = _recent_quarters(str(latest)[:10], 8) if latest else []
    sub = tenure.get(symbol) or {}
    sub_first = sub.get("first_period")
    sub_idx = idx.get(str(sub_first)[:10]) if sub_first is not None else None
    sub_last_idx = idx.get(str(sub["last_period"])[:10]) if sub.get("last_period") is not None else None
    sub_csv = set(str(sub.get("periods_csv") or "").split("|")) if sub.get("periods_csv") else set()

    legs = []
    for sym, t in tenure.items():
        if not _is_a_share(sym):
            continue
        first, last = t.get("first_period"), t.get("last_period")
        held = t.get("periods") or 0
        delta = None
        first_idx = idx.get(str(first)[:10]) if first is not None else None
        last_i = idx.get(str(last)[:10]) if last is not None else None
        if sub_idx is not None and first_idx is not None:
            delta = abs(first_idx - sub_idx)
        lv = live.get(sym) or {}
        held_set = set(str(t.get("periods_csv") or "").split("|")) if t.get("periods_csv") else set()
        # 「同持」= 与本股同时上榜的季度交集，和关联表徽标同口径；
        # periods 仍是该股东自己的持有期数，两者在腿上手写区分
        co = sorted(set(sub_csv) & held_set, key=_q_ord)
        co_run, _co_start, _co_end = _longest_run(co)
        co_runs = _runs(co)
        # 单方在册区间：这名股东自己在这只股票上的连续持有段（不要求本股同期在册）
        own_runs = _runs(sorted(held_set, key=_q_ord))
        legs.append({
            "symbol": sym,
            "name": _clean_name(names.get(sym)),
            "industry": industry.get(sym),
            "ratio": lv.get("ratio"),
            "rank": lv.get("rank"),
            "periods": held,
            "co_periods": len(co),
            "co_run": co_run,
            # 全历史同持区间：抽屉里画成一条带缺口的长条，「连续 M 期」不必再靠文字想象
            "co_runs": co_runs,
            "co_span": (
                {"start": co[0], "end": co[-1]} if co else None
            ),
            "own_runs": own_runs,
            "own_span": (
                {"start": own_runs[0]["start"], "end": own_runs[-1]["end"]} if own_runs else None
            ),
            "first_period": first,
            "last_period": last,
            "still_held": (last_i is not None and last_i == last_idx),
            "is_subject": sym == symbol,
            # 同步 = 与本股首次进入相差 ≤1 个报告期；exited_soon 表示同季/邻季一起退出
            "sync": (delta is not None and delta <= 1),
            "first_delta": delta,
            "exit_sync": bool(
                last_i is not None and last_i < last_idx and sub_last_idx is not None
                and last_i == sub_last_idx
            ),
            "timeline": [q for q in recent if q in held_set],
            # 近 8 期里同时与本股在册的格子：前端用实心/描边区分「自己在册」与「同持」
            "co_timeline": [q for q in recent if q in held_set and q in sub_csv],
        })
    legs.sort(key=lambda r: (
        0 if r["is_subject"] else 1 if r["still_held"] else 2,
        0 if r["sync"] else 1,
        -(r["periods"] or 0),
    ))
    legs = legs[:limit]

    prof = _holder_row_to_dict(node)
    return {
        "ok": True,
        "symbol": symbol,
        "holder": prof,
        "subject": {
            "symbol": symbol,
            "name": _clean_name(names.get(symbol)),
            "industry": industry.get(symbol),
            "ratio": (live.get(symbol) or {}).get("ratio"),
            "rank": (live.get(symbol) or {}).get("rank"),
            "periods": sub.get("periods"),
            "first_period": sub_first,
            "last_period": sub.get("last_period"),
            "still_held": bool(sub_last_idx is not None and sub_last_idx == last_idx),
        },
        "legs": legs,
        "summary": {
            "total": len(legs),
            "still_held": sum(1 for r in legs if r["still_held"]),
            # 同期进入只数不含本股自身
            "sync": sum(1 for r in legs if not r["is_subject"] and r["still_held"] and r["sync"]),
            "exited": sum(1 for r in legs if not r["still_held"]),
        },
        "period_end": latest,
        "recent_periods": recent,
    }


def list_symbols(data_dir: Path) -> dict:
    """图谱中有读口的股票：有实控人或有任意关联边的 symbol 去重列表。

    空态热门卡只展示这份清单里的标的，避免点进去直接 404「无股权关联数据」。
    只读 graph.sqlite，不重算关系。
    """
    con = _db(data_dir)
    if con is None:
        return {"ok": False, "reason": "graph.sqlite 不存在"}
    try:
        rows = con.execute(
            "SELECT symbol FROM ("
            "  SELECT symbol_a AS symbol FROM stock_peer"
            "  UNION SELECT symbol_b FROM stock_peer"
            "  UNION SELECT symbol FROM stock_controller"
            ") ORDER BY symbol"
        ).fetchall()
    except sqlite3.OperationalError:
        return {"ok": False, "reason": "图谱表缺失，请重建"}
    finally:
        con.close()
    symbols = [str(r[0]) for r in rows if r and r[0]]
    return {"ok": True, "total": len(symbols), "symbols": symbols}


def graph_stats(data_dir: Path) -> dict:
    """覆盖统计：meta.json + sqlite 实时计数。"""
    meta = {}
    p = data_dir / "equity" / "meta.json"
    if p.exists():
        try:
            meta = json.loads(p.read_text())
        except Exception:  # noqa: BLE001
            meta = {}
    con = _db(data_dir)
    if con is None:
        return {"ok": False, "reason": "graph.sqlite 不存在", "meta": meta}
    try:
        by_layer = dict(con.execute("SELECT layer, COUNT(*) FROM stock_peer GROUP BY layer").fetchall())
        stats = {
            "ok": True,
            "period_end": meta.get("period_end"),
            "pairs": con.execute("SELECT COUNT(*) FROM stock_peer").fetchone()[0],
            "by_layer": by_layer,
            "strong_pairs": con.execute("SELECT COUNT(*) FROM stock_peer WHERE weight >= 0.6").fetchone()[0],
            "stocks_with_peers": con.execute(
                "SELECT COUNT(*) FROM (SELECT symbol_a s FROM stock_peer "
                "UNION SELECT symbol_b FROM stock_peer)"
            ).fetchone()[0],
            "stocks_with_controller": con.execute("SELECT COUNT(*) FROM stock_controller").fetchone()[0],
            "groups": con.execute(
                "SELECT COUNT(*) FROM (SELECT controller_name FROM stock_controller "
                "GROUP BY controller_name HAVING COUNT(*) >= 2)"
            ).fetchone()[0],
            "nodes": con.execute("SELECT COUNT(*) FROM holder_node").fetchone()[0],
            "built_at": meta.get("built_at"),
            "controllers": meta.get("controller_sync") or {},
        }
    finally:
        con.close()
    return stats
