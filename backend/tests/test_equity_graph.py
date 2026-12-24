"""股权关联数据层单测：股东分类、实控人分层加权、图谱建库（不打网络）。"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path

import polars as pl

from app.services.holder_taxonomy import classify_holder as classify_taxonomy
from app.services.equity_graph import (
    _company_names,
    _live_symbol_map,
    _controller_layer,
    _apply_weight_filter,
    _controller_stake_layer,
    _finance_layer,
    _group_layer,
    _holder_layer,
    _longest_run,
    _norm,
    _top_up_latest,
    _shareholder_listed_layer,
    _soe_group_layer,
    _with_identity,
    _with_node_type,
    build_graph,
    classify_holder,
    explain,
    group_anchors,
    graph_stats,
    list_symbols,
    query_groups,
    query_holder,
    query_holder_path,
    query_symbol,
    search_holders,
)


def test_classify_holder_cases():
    assert classify_holder("香港中央结算有限公司", "机构") == "channel"
    assert classify_holder("HKSCC NOMINEES LIMITED", "机构") == "channel"
    assert classify_holder("华泰证券股份有限公司客户信用交易担保证券账户", "机构") == "channel"
    assert classify_holder("高盛国际-自有资金", "机构") == "qfii"
    assert classify_holder("VANGUARD TOTAL INTERNATIONAL STOCK INDEX FUND", "机构") == "qfii"
    assert classify_holder("中国建设银行股份有限公司-诺安多策略混合型证券投资基金", "机构") == "product"
    assert classify_holder("中国人寿保险股份有限公司-传统-普通保险产品-005L-CT001沪", "机构") == "product"
    assert classify_holder("贵州省人民政府国有资产监督管理委员会", "机构") == "gov"
    assert classify_holder("中央汇金资产管理有限责任公司", "机构") == "gov"
    assert classify_holder("中国贵州茅台酒厂(集团)有限责任公司", "机构") == "industrial"
    assert classify_holder("瑞众人寿保险有限责任公司-自有资金", "机构") == "product"
    assert classify_holder("高盛国际-自有资金", "机构") == "qfii"
    # P5 审计补：券商/银行/保险/AMC 是金融持仓，不是「共同产业股东」
    assert classify_holder("广发证券股份有限公司", "机构") == "product"
    assert classify_holder("国新证券股份有限公司", "机构") == "product"
    assert classify_holder("招商银行股份有限公司深圳分行", "机构") == "channel"
    assert classify_holder("中国信达资产管理股份有限公司", "机构") == "product"
    assert classify_holder("莱赛激光科技股份有限公司回购专用证券账户", "机构") == "channel"
    # 国资平台/产业投资控股不能被「资产管理」「投资」误伤
    assert classify_holder("国新投资有限公司", "机构") == "industrial"
    assert classify_holder("山东省国有资产投资控股有限公司", "机构") == "industrial"
    assert classify_holder("XX市国有资产管理有限公司", "机构") == "industrial"
    # P6：地方 AMC / 私募股权基金不是「共同产业股东」
    assert classify_holder("长沙湘江资产管理有限公司", "机构") == "product"
    assert classify_holder("青岛惠鑫投资合伙企业(有限合伙)", "机构") == "product"
    assert classify_holder("陈峰", "个人") == "person"


def _ctrl(symbol: str, name: str | None, ctype: str | None = "industrial") -> dict:
    return {
        "symbol": symbol,
        "controller_name": name,
        "controller_ratio": 30.0,
        "controller_type": ctype,
        "fetched_at": datetime(2026, 10, 1),
        "source": "eastmoney",
    }


def test_controller_layer_tiers_and_gov_cap():
    rows = [_ctrl(f"00000{i}.SZ", "中国航空工业集团有限公司") for i in range(1, 6)]
    rows += [_ctrl(f"60000{i}.SH", "某省国资委", "gov") for i in range(1, 4)]
    rows += [_ctrl(f"30000{i}.SZ", "国务院国资委", "gov") for i in range(1, 62)]
    df = pl.DataFrame(rows)

    pairs = _controller_layer(df, {"000001.SZ": "军工", "000002.SZ": "军工"})
    ctrl = [p for p in pairs if p[2] == "controller"]
    gov = [p for p in pairs if p[2] == "controller_gov"]

    # 5 只企业集团 → C(5,2)=10 条，base 1.0；同行业 +0.2
    assert len(ctrl) == 10
    same_ind = [p for p in ctrl if p[0] == "000001.SZ" and p[1] == "000002.SZ"][0]
    assert same_ind[4] == 1.0
    cross_ind = [p for p in ctrl if {p[0], p[1]} == {"000001.SZ", "000003.SZ"}][0]
    assert cross_ind[4] == 1.0  # 1.0 已封顶

    # 3 只省级国资 → 3 条，0.5 基准
    assert len(gov) == 3
    assert all(p[4] == 0.5 for p in gov)

    # 61 只巨型国资集团：跨行业不出边；同行业保留弱边（权重 ≤0.3）
    mega = [p for p in pairs if "国务院国资委" in p[3]]
    assert all("同行业" in p[3] for p in mega)
    assert all(p[4] <= 0.3 for p in mega)


def test_holder_layer_excludes_noise_types():
    rows = []
    for sym in ("600519.SH", "600036.SH", "601318.SH"):
        rows.append({
            "symbol": sym, "board": "total", "period_end": date(2026, 9, 30), "rank": 1,
            "holder_name": "香港中央结算有限公司", "holder_type": "机构",
            "shares": 1.0, "ratio": 5.0, "holder_code": None,
        })
        rows.append({
            "symbol": sym, "board": "total", "period_end": date(2026, 9, 30), "rank": 2,
            "holder_name": "贵州金融控股集团有限责任公司", "holder_type": "机构",
            "shares": 1.0, "ratio": 2.0, "holder_code": None,
        })
    df = pl.DataFrame(rows)
    pairs, nodes = _holder_layer(df, {})
    assert all(p[2] == "holder" for p in pairs)
    assert all("香港中央结算" not in p[3] for p in pairs)
    # 3 只共同产业股东 → 3 条边
    assert len(pairs) == 3
    assert nodes.filter(pl.col("node_type") == "channel").height == 1

    # 持续期数：4 期维持原权重并写进证据；仅 1 期打八折、降到强关联线以下
    key = "industrial:贵州金融控股集团有限责任公司"
    long_pers = {(key, s): 4 for s in ("600519.SH", "600036.SH", "601318.SH")}
    pairs_long, _ = _holder_layer(df, {}, long_pers)
    assert all("连续同持 4 期" in p[3] for p in pairs_long)
    assert all(abs(p[4] - 0.424) < 0.01 for p in pairs_long)

    one_pers = {(key, "600519.SH"): 1, (key, "600036.SH"): 1, (key, "601318.SH"): 1}
    pairs_one, _ = _holder_layer(df, {}, one_pers)
    assert all("仅本期共持" in p[3] for p in pairs_one)
    assert all(p[4] < 0.4 for p in pairs_one)


def test_group_layer_bridges_disclosure_gap():
    """中广核：003816 披露国资委、000881 披露集团，应通过第一大股东并到同一集团。"""
    ctrl = pl.DataFrame([
        _ctrl("000881.SZ", "中国广核集团有限公司"),
        _ctrl("003816.SZ", "国务院国有资产监督管理委员会", "gov"),
    ]).with_columns(
        pl.when(pl.col("controller_type") == "gov")
        .then(pl.lit("controller_gov")).otherwise(pl.lit("controller")).alias("layer")
    )
    holders = pl.DataFrame([
        {"symbol": "000881.SZ", "board": "total", "period_end": date(2026, 9, 30), "rank": 1,
         "holder_name": "中广核核技术应用有限公司", "holder_type": "机构",
         "shares": 1.0, "ratio": 26.83, "holder_code": None},
        {"symbol": "003816.SZ", "board": "total", "period_end": date(2026, 9, 30), "rank": 1,
         "holder_name": "中国广核集团有限公司", "holder_type": "机构",
         "shares": 1.0, "ratio": 58.89, "holder_code": None},
    ])
    anchors = group_anchors(ctrl, holders)
    assert {a["symbol"] for a in anchors} == {"000881.SZ", "003816.SZ"}
    assert {a["group"] for a in anchors} == {"中国广核集团有限公司"}

    pairs, _ = _group_layer(anchors, {}, set())
    assert len(pairs) == 1
    a, b, layer, evidence, weight = pairs[0]
    assert layer == "group"
    assert {a, b} == {"000881.SZ", "003816.SZ"}
    assert "中国广核集团有限公司" in evidence and "集团 2 只" in evidence
    assert weight == 0.6


def test_finance_layer_keeps_amc_but_not_broad_funds():
    """资管/创投共同持仓单独成低置信层：AMC/私募保留，公募 ETF/保险产品仍排除。"""
    holders = pl.DataFrame([
        {"symbol": "001390.SZ", "board": "total", "period_end": date(2026, 9, 30), "rank": 2,
         "holder_name": "芜湖京城创业投资有限公司-北京城建一期(芜湖)股权投资基金合伙企业(有限合伙)",
         "holder_type": "机构", "shares": 1.0, "ratio": 6.89, "holder_code": None},
        {"symbol": "001388.SZ", "board": "total", "period_end": date(2026, 9, 30), "rank": 2,
         "holder_name": "芜湖京城创业投资有限公司-北京城建一期(芜湖)股权投资基金合伙企业(有限合伙)",
         "holder_type": "机构", "shares": 1.0, "ratio": 4.1, "holder_code": None},
        {"symbol": "600000.SH", "board": "total", "period_end": date(2026, 9, 30), "rank": 1,
         "holder_name": "中国建设银行股份有限公司-诺安多策略混合型证券投资基金",
         "holder_type": "机构", "shares": 1.0, "ratio": 3.0, "holder_code": None},
        {"symbol": "600036.SH", "board": "total", "period_end": date(2026, 9, 30), "rank": 1,
         "holder_name": "中国建设银行股份有限公司-诺安多策略混合型证券投资基金",
         "holder_type": "机构", "shares": 1.0, "ratio": 2.0, "holder_code": None},
    ])
    pairs = _finance_layer(holders, {"001390.SZ": "饲料", "001388.SZ": "电网设备"}, set())
    assert len(pairs) == 1
    a, b, layer, evidence, weight, via_key = pairs[0]
    assert layer == "holder_fin"
    # 边带股东 node_key，路径抽屉可直接按 key 打开
    assert via_key == (
        "product:芜湖京城创业投资有限公司-北京城建一期(芜湖)股权投资基金合伙企业(有限合伙)"
    )
    assert {a, b} == {"001390.SZ", "001388.SZ"}
    assert "低置信" in evidence
    assert weight < 0.6
    # 同行业加分后仍封顶在 0.35
    assert weight <= 0.35
    # 已有边（taken）不重复出
    assert _finance_layer(holders, {}, {("001388.SZ", "001390.SZ")}) == []


def test_controller_stake_layer_bridges_second_holder():
    """实控人参股补齐：X 控制 A、同时以 ≥3% 进 B 前 5 大股东 → A~B 弱边。"""
    ctrl = pl.DataFrame([
        _ctrl("600001.SH", "中国测试集团有限公司"),
        _ctrl("600002.SH", "其他地方集团有限公司"),
    ]).with_columns(pl.lit("controller").alias("layer"))
    holders = pl.DataFrame([
        {"symbol": "600002.SH", "board": "total", "period_end": date(2026, 9, 30), "rank": 1,
         "holder_name": "某控股集团有限公司", "holder_type": "机构",
         "shares": 10.0, "ratio": 30.0, "holder_code": None},
        {"symbol": "600002.SH", "board": "total", "period_end": date(2026, 9, 30), "rank": 3,
         "holder_name": "中国测试集团有限公司", "holder_type": "机构",
         "shares": 1.0, "ratio": 4.0, "holder_code": None},
        # 双榜重复披露：同股东同股票只取一次
        {"symbol": "600002.SH", "board": "float", "period_end": date(2026, 9, 30), "rank": 3,
         "holder_name": "中国测试集团有限公司", "holder_type": "机构",
         "shares": 1.0, "ratio": 4.0, "holder_code": None},
    ])
    rows = _controller_stake_layer(ctrl, holders, {"600001.SH": "军工", "600002.SH": "军工"}, set())
    assert len(rows) == 1
    a, b, layer, evidence, weight = rows[0]
    assert {a, b} == {"600001.SH", "600002.SH"}
    assert layer == "controller_stake"
    assert "实控人参股" in evidence and "4.0%" in evidence and "第 3 大股东" in evidence
    assert weight == 0.5  # 0.45 + 同行业 0.05，封顶 0.50，不进强关联
    # 已有边不重复出
    assert _controller_stake_layer(ctrl, holders, {}, {("600001.SH", "600002.SH")}) == []

    # 门槛：2.9% 或第 6 大股东都不算
    weak = holders.with_columns(
        pl.when(pl.col("holder_name") == "中国测试集团有限公司")
        .then(pl.lit(2.9)).otherwise(pl.col("ratio")).alias("ratio"),
        pl.when(pl.col("holder_name") == "中国测试集团有限公司")
        .then(pl.lit(6)).otherwise(pl.col("rank")).alias("rank"),
    )
    assert _controller_stake_layer(ctrl, weak, {}, set()) == []


def _build_fixture(tmp: Path) -> Path:
    holders = []
    for i, sym in enumerate(["600519.SH", "600036.SH", "601318.SH"]):
        holders.append({
            "symbol": sym, "board": "total", "period_end": date(2026, 9, 30), "rank": 1,
            "holder_name": "贵州金融控股集团有限责任公司", "holder_type": "机构",
            "shares": 1.0, "ratio": 2.0, "holder_code": "1000",
        })
        holders.append({
            "symbol": sym, "board": "float", "period_end": date(2026, 9, 30), "rank": 1,
            "holder_name": "香港中央结算有限公司", "holder_type": "机构",
            "shares": 1.0, "ratio": 6.0, "holder_code": None,
        })
    (tmp / "financials" / "holders").mkdir(parents=True)
    pl.DataFrame(holders).write_parquet(tmp / "financials" / "holders" / "part.parquet")

    (tmp / "equity" / "controllers").mkdir(parents=True)
    pl.DataFrame([
        _ctrl("600519.SH", "贵州省人民政府国有资产监督管理委员会", "gov"),
        _ctrl("600036.SH", "招商局集团有限公司"),
        _ctrl("601318.SH", None, None),
    ]).write_parquet(tmp / "equity" / "controllers" / "part.parquet")

    (tmp / "instruments").mkdir(parents=True)
    pl.DataFrame({
        "symbol": ["600519.SH", "600036.SH", "601318.SH"],
        "name": ["贵州茅台", "招商银行", "中国平安"],
        "type": ["stock"] * 3,
    }).write_parquet(tmp / "instruments" / "instruments.parquet")
    return tmp


def test_build_graph_end_to_end(tmp_path):
    root = _build_fixture(tmp_path)
    stats = build_graph(root)
    assert stats["ok"] is True
    assert stats["period_end"] == "2026-09-30"
    assert stats["stocks_with_controller"] == 2

    db = root / "equity" / "graph.sqlite"
    con = sqlite3.connect(db)
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        assert {"stock_peer", "stock_controller", "stock_holder", "holder_node",
                "stock_group"} <= tables
        assert con.execute("select count(*) from stock_holder").fetchone()[0] == 6
        layers = dict(con.execute("select layer, count(*) from stock_peer group by 1").fetchall())
        assert layers.get("holder") == 3
    finally:
        con.close()

    out = explain(root, "600519.SH")
    assert out["ok"] is True
    assert out["controller"][0]["controller_name"].startswith("贵州省")
    assert {p["peer"] for p in out["peers"]} == {"600036.SH", "601318.SH"}


def test_query_layer(tmp_path):
    root = _build_fixture(tmp_path)
    build_graph(root)

    one = query_symbol(root, "600519.SH", limit=10)
    assert one["ok"] is True
    assert one["name"] == "贵州茅台"
    assert one["period_end"] == "2026-09-30"
    assert one["controller"][0]["group_size"] >= 1
    # 十大股东：total 在前、float 在后
    boards = [h["board"] for h in one["holders"]]
    assert boards == ["total", "float"]
    assert {h["node_type"] for h in one["holders"]} == {"industrial", "channel"}
    # 样本只有一期：无法对比上期，变动列必须是 null 而不是「新进」
    assert all(h["prev_ratio"] is None and h["chg_status"] is None for h in one["holders"])
    assert one["peer_total"] == len(one["peers"])
    assert {p["peer"] for p in one["peers"]} == {"600036.SH", "601318.SH"}
    assert one["peers"][0]["name"]
    # 分层计数覆盖去重后的全集（助手工具按它报「同实控人/共同股东各多少」）
    assert one["peer_layers"] == {"holder": 2}
    assert sum(one["peer_layers"].values()) == one["peer_total"]
    assert one["peer_total_all"] == one["peer_total"]
    # 共同股东行带近 8 期小时间轴：样本只有一期，对端在册且与本股同持的季度就是最新一期
    assert len(one["recent_periods"]) == 8 and one["recent_periods"][-1] == "2026Q3"
    for p in one["peers"]:
        assert p["timeline"] == ["2026Q3"]
        assert p["co_timeline"] == ["2026Q3"]
        # 行内全历史条：样本一期，单方在册段与同持段重合，跨度都是当期
        assert p["own_runs"] == [{"start": "2026Q3", "end": "2026Q3", "len": 1}]
        assert p["co_runs"] == p["own_runs"]
        assert p["own_span"] == {"start": "2026Q3", "end": "2026Q3"}
        assert p["co_span"] == p["own_span"]

    # 筛选在 limit 之前生效：筛掉整层后为空，但全集计数不变
    none_layer = query_symbol(root, "600519.SH", limit=10, layers={"controller"})
    assert none_layer["ok"] is True
    assert none_layer["peers"] == []
    assert none_layer["peer_total"] == 0
    assert none_layer["peer_total_all"] == 2
    assert none_layer["peer_layers"] == {"holder": 2}

    same_layer = query_symbol(root, "600519.SH", limit=10, layers={"holder"})
    assert {p["peer"] for p in same_layer["peers"]} == {"600036.SH", "601318.SH"}

    # holder 层 3 只共持，权重 0.6/√2≈0.424：阈值 0.42 保留、0.5 清空
    assert query_symbol(root, "600519.SH", limit=10, min_weight=0.42)["peer_total"] == 2
    assert query_symbol(root, "600519.SH", limit=10, min_weight=0.5)["peer_total"] == 0

    # limit 截断仍按关联度降序，且不影响 peer_total
    assert len(query_symbol(root, "600519.SH", limit=1)["peers"]) == 1
    assert query_symbol(root, "600519.SH", limit=1)["peer_total"] == 2

    # 每个实控人在样本里只有 1 只，默认 min_members=2 下没有集团
    assert query_groups(root, limit=5)["total"] == 0
    allc = query_groups(root, min_members=1, limit=5)
    assert allc["ok"] is True
    assert allc["total"] == 2
    assert {g["controller_name"] for g in allc["groups"]} == {
        "贵州省人民政府国有资产监督管理委员会",
        "招商局集团有限公司",
    }
    assert allc["groups"][0]["stocks"][0]["name"]
    assert query_groups(root, min_members=1, q="贵州")["total"] == 1
    assert query_groups(root, min_members=1, q="不存在")["total"] == 0

    st = graph_stats(root)
    assert st["ok"] is True
    assert st["pairs"] == 3
    assert st["by_layer"] == {"holder": 3}
    assert st["nodes"] == 2

    # 空态热门卡：只返回有图谱读口的标的（union peer 两端 + 实控人）
    syms = list_symbols(root)
    assert syms["ok"] is True
    assert syms["total"] == 3
    assert set(syms["symbols"]) == {"600519.SH", "600036.SH", "601318.SH"}

    missing = query_symbol(tmp_path / "nope", "600519.SH")
    assert missing["ok"] is False

    # 股东板块：同一股东名下的股票按每只取最高比例去重（双榜不重复计）
    h = query_holder(root, name="贵州金融控股集团有限责任公司")
    assert h["ok"] is True
    assert h["holder"]["node_key"] == "industrial:贵州金融控股集团有限责任公司"
    assert h["holding_total"] == 3
    assert {x["symbol"] for x in h["holdings"]} == {"600519.SH", "600036.SH", "601318.SH"}
    assert h["max_ratio"] == 2.0
    assert all(x["boards"] == ["total"] for x in h["holdings"])
    # 持有区间条：样本只有一期，每只都是长度 1、跨度等于当期
    assert all(
        x["runs"] == [{"start": "2026Q3", "end": "2026Q3", "len": 1}] for x in h["holdings"]
    )
    assert all(x["span"] == {"start": "2026Q3", "end": "2026Q3"} for x in h["holdings"])

    h2 = query_holder(root, key="industrial:贵州金融控股集团有限责任公司")
    assert h2["holding_total"] == 3
    # key 失效时按名称回退
    h3 = query_holder(root, key="industrial:不存在", name="贵州金融控股集团有限责任公司")
    assert h3["ok"] is True and h3["holding_total"] == 3

    assert search_holders(root, q="贵州金融")["total"] == 1
    assert search_holders(root, q="不存在")["total"] == 0
    assert query_holder(root, name="不存在")["ok"] is False


def test_holder_path_marks_sync_and_subject(tmp_path):
    """路径抽屉：本股单独标记，同期进入只数不含本股，三条腿都在最新期。"""
    root = _build_fixture(tmp_path)
    build_graph(root)
    p = query_holder_path(root, "600519.SH", name="贵州金融控股集团有限责任公司")
    assert p["ok"] is True
    assert p["subject"]["symbol"] == "600519.SH"
    assert p["summary"]["total"] == 3
    assert p["summary"]["sync"] == 2
    sub = [x for x in p["legs"] if x["is_subject"]][0]
    assert sub["first_delta"] == 0
    assert all(x["still_held"] for x in p["legs"])
    # 近 8 期时间轴与股东页同口径：最后一格是当期，本股当期必亮
    assert p["recent_periods"][-1] == "2026Q3"
    assert len(p["recent_periods"]) == 8
    assert sub["timeline"][-1] == "2026Q3"
    # 「同持」按与本股的交集算：只有一期数据时，每条腿都是同持 1 期、连续 1 期
    assert sub["co_periods"] == 1 and sub["co_run"] == 1
    assert all(x["co_periods"] == 1 and x["co_run"] == 1 for x in p["legs"])
    # 时间轴上的「同持」格子是 timeline 的子集
    assert sub["co_timeline"] == sub["timeline"] == ["2026Q3"]
    assert all(x["co_timeline"] == x["timeline"] for x in p["legs"])
    # 同持区间条：样本只有一期，正好是一段长度 1 的区间，跨度为当期
    assert all(
        x["co_runs"] == [{"start": "2026Q3", "end": "2026Q3", "len": 1}] for x in p["legs"]
    )
    assert all(x["co_span"] == {"start": "2026Q3", "end": "2026Q3"} for x in p["legs"])
    # 单方在册：样本只有一期，与同持重合，两套区间条在这里应当完全一致
    assert all(x["own_runs"] == x["co_runs"] for x in p["legs"])
    assert all(x["own_span"] == {"start": "2026Q3", "end": "2026Q3"} for x in p["legs"])
    assert query_holder_path(root, "600519.SH", name="不存在")["ok"] is False


def test_holder_detail_dedups_boards(tmp_path):
    """同一股东在双榜出现时，股东板块按每只股票一行、比例取高、名次取前。"""
    root = _build_fixture(tmp_path)
    path = root / "financials" / "holders" / "part.parquet"
    df = pl.read_parquet(path)
    extra = df.filter(pl.col("symbol") == "600519.SH").head(1).with_columns(
        board=pl.lit("float"),
        holder_name=pl.lit("贵州金融控股集团有限责任公司"),
        ratio=pl.lit(1.5, dtype=pl.Float64),
        shares=pl.lit(0.5, dtype=pl.Float64),
        rank=pl.lit(2, dtype=pl.Int64),
    )
    pl.concat([df, extra]).write_parquet(path)
    build_graph(root)

    h = query_holder(root, name="贵州金融控股集团有限责任公司")
    assert h["holding_total"] == 3
    one = [x for x in h["holdings"] if x["symbol"] == "600519.SH"][0]
    assert one["boards"] == ["total", "float"]
    assert one["ratio"] == 2.0
    assert one["rank"] == 1
    assert h["holder"]["stocks"] == 3


def test_shareholder_listed_layer():
    """上市公司直接持股：全称精确匹配、排除自持与 <1% 财务投资。"""
    names = {_norm("上海汽车集团股份有限公司"): ("600104.SH", "上汽集团")}
    holders = pl.DataFrame(
        {
            "symbol": ["600741.SH", "600741.SH", "601963.SH", "600104.SH", "600104.SH", "600104.SH"],
            "board": ["total", "float", "total", "total", "float", "total"],
            "holder_name": [
                "上海汽车集团股份有限公司", "上海汽车集团股份有限公司",
                "上海汽车集团股份有限公司", "上海汽车集团股份有限公司",
                "上海汽车集团股份有限公司", "上海汽车集团股份有限公司",
            ],
            "holder_type": ["机构"] * 6,
            "ratio": [58.3, 58.3, 6.7, 100.0, 100.0, 0.5],
            "rank": [1, 1, 2, 1, 1, 9],
        }
    )
    # 自持（600104 持有自己）与 <1%（第 6 行）都不应出边；双榜同一笔取 max 后只出 0.75
    rows = _shareholder_listed_layer(holders, names, {}, set())
    assert {(a, b) for a, b, *_ in rows} == {("600104.SH", "600741.SH"), ("600104.SH", "601963.SH")}
    top = max(rows, key=lambda r: r[4])
    assert top[0] == "600104.SH" and top[3].startswith("上市公司持股：上汽集团(600104.SH)")
    assert top[4] == 0.75
    # 已在 controller/holder 层连过的对不再重复出边
    assert _shareholder_listed_layer(holders, names, {}, {("600104.SH", "600741.SH")}) != []
    assert len(_shareholder_listed_layer(holders, names, {}, {("600104.SH", "600741.SH")})) == 1


def test_company_names_prefers_live_code(tmp_path):
    """同全称的旧代码（上药转换 600849）不能抢走 601607 的持股关系。"""
    d = tmp_path / "equity" / "company_names"
    d.mkdir(parents=True)
    pl.DataFrame(
        {
            "symbol": ["600849.SH", "601607.SH"],
            "full_name": ["上海医药集团股份有限公司"] * 2,
            "short_name": ["上药转换", "上海医药"],
            "as_of": ["2026-12-19"] * 2,
        }
    ).write_parquet(d / "part.parquet")
    key = _norm("上海医药集团股份有限公司")
    assert _company_names(tmp_path, {"600849.SH": 0, "601607.SH": 80})[key][0] == "601607.SH"
    assert _company_names(tmp_path, {"600849.SH": 40, "601607.SH": 80})[key][0] == "601607.SH"
    # 旧代码整行剔除：建图前把 600849 映射到 601607，避免「自己连自己」
    stale = _live_symbol_map(tmp_path, {"600849.SH": 0, "601607.SH": 80})
    assert stale == {"600849.SH": "601607.SH"}


def test_holder_taxonomy_two_axes():
    """身份分类：主体性质 × 所有权，覆盖长尾与历史误判。"""
    def c(name, ht=None):
        return classify_taxonomy(name, ht)

    r = c("王均金", "个人")
    assert (r["identity"], r["subtype"], r["ownership"]) == ("person", "natural_person", "na")

    assert c("香港中央结算有限公司", "机构")["subtype"] == "custodian"
    # 去空格后仍要能命中外资 token（历史 bug：STATE STREET 永远匹配不上）
    assert c("STATE STREET CORPORATION", "机构")["subtype"] == "foreign_inst"
    assert c("Cambridge Industries Company Limited", "机构")["subtype"] == "foreign_industrial"

    assert c("华夏成长证券投资基金", "证券投资基金")["subtype"] == "public_fund"
    assert c("中国人寿保险股份有限公司-传统-普通保险产品", "保险产品")["subtype"] == "insurance"
    assert c("全国社会保障基金理事会", "全国社保基金")["subtype"] == "social_security"
    assert c("招商银行股份有限公司", "机构")["subtype"] == "bank"
    assert c("中国信达资产管理股份有限公司", "金融")["subtype"] == "amc"
    assert c("员工持股计划", "员工持股计划")["subtype"] == "esop"
    assert c("中国证券登记结算有限责任公司", "机构")["subtype"] == "custodian"

    # 中广核汇联：资金属性是 PE，所有权是央企——两个维度要同时给出
    r = c("深圳市中广核汇联二号新能源股权投资合伙企业(有限合伙)", "投资公司")
    assert (r["identity"], r["subtype"], r["ownership"]) == ("finance", "pe_vc", "central")

    # 投资中心/投资合伙企业是原来漏掉的长尾
    assert c("上海浦东引领区投资中心(有限合伙)", "其它")["subtype"] == "pe_vc"

    # 名称不可靠时给 C 级，但至少把央企/地方国企分开
    assert c("中信兴业投资集团有限公司", "投资公司")["subtype"] == "central_soe"
    assert c("中国广核集团有限公司", "机构")["subtype"] == "central_soe"
    assert c("廊坊市投资控股集团有限公司", "机构")["subtype"] == "local_soe"
    assert c("宁波顺网强控股有限公司", "其它")["subtype"] == "private_industrial"

    # 私募产品名里也带「证券投资基金」，但不能算公募
    assert c("上海歌汝私募基金管理有限公司-歌汝酋长一号私募证券投资基金", "私募基金")["subtype"] == "pe_vc"
    # 基金产品名里带「国有资本运营」，不能当国资监管机构
    assert c("河南国有资本运营集团私募基金管理有限公司-河南天工至诚产业发展基金合伙企业(有限合伙)", "机构")["subtype"] == "pe_vc"
    assert c("台州市椒江区国有资本运营集团有限公司", "其它")["subtype"] == "local_soe"
    assert c("中央汇金投资有限责任公司", "投资公司")["subtype"] == "gov_agency"

    # 地方资管公司归「资管/AMC」，所有权待核时不能硬写成央企
    r = c("长沙湘江资产管理有限公司", "其它")
    assert (r["identity"], r["subtype"], r["ownership"]) == ("finance", "amc", "unknown")
    # 「总工会劳动服务公司」是集体企业，不能因为带「工会」就算员工持股
    assert c("大连市总工会劳动服务公司", "其它")["subtype"] == "private_industrial"

    # 破产处置账户是特殊账户，不是产业资本
    assert c("江苏舜天船舶股份有限公司破产企业财产处置专用账户", "其它")["subtype"] == "special_account"



def test_soe_registry_and_group_layer():
    from app.services.soe_registry import lookup, stats

    st = stats()
    assert st["central"] >= 90, st
    assert st["local"] >= 650, st
    assert st["provinces"] >= 31, st

    # 名录精确命中 + 简称/字号前缀（子公司）
    assert lookup("中国广核集团有限公司").level == "central"
    assert lookup("中广核核技术应用有限公司").name == "中国广核集团有限公司"
    assert lookup("深圳市核电实业开发有限公司").level == "central"  # 中远通 301516 控股股东
    assert lookup("浙江省能源集团电力开发有限公司").province == "浙江"
    assert lookup("上海建工集团股份有限公司").level == "local"
    # 半角括号要能命中全角名录；账户类主体不能因字号撞车算国企
    assert lookup("天津泰达投资控股(集团)有限公司").province == "天津"
    assert lookup("辽渔集团有限公司").province == "辽宁"
    assert lookup("西宁特殊钢股份有限公司破产企业财产处置专用账户") is None
    # 撞名民企不能被名录吃掉
    assert lookup("中核钛白股份有限公司") is None
    assert lookup("中国建设银行股份有限公司") is None

    c = classify_taxonomy
    assert c("浙江省能源集团有限公司", "机构")["confidence"] == "B"
    assert c("中广核核技术应用有限公司", "机构")["ownership"] == "central"

    # 同国企集团层：两个不同子公司各自持股，也能按集团口径连边
    holders = pl.DataFrame(
        {
            "symbol": ["000881.SZ", "000881.SZ", "301516.SZ", "301516.SZ", "600001.SH"],
            "board": ["十大股东"] * 5,
            "period_end": [date(2026, 9, 30)] * 5,
            "rank": [1, 2, 1, 2, 1],
            "holder_name": [
                "中广核核技术应用有限公司",
                "香港中央结算有限公司",
                "深圳市核电实业开发有限公司",
                "香港中央结算有限公司",
                "张三",
            ],
            "holder_type": ["机构", "机构", "机构", "机构", "个人"],
            "shares": [1, 1, 1, 1, 1],
            "ratio": [58.2, 3.0, 32.0, 2.0, 50.0],
        }
    )
    holders = _with_node_type(holders)
    holders = _with_identity(holders)
    rows = _soe_group_layer(holders, {}, set())
    pairs = {(a, b): w for a, b, _l, _e, w in rows}
    assert pairs.get(("000881.SZ", "301516.SZ")) == 0.6, rows


def test_weight_filter_keeps_fin_when_asked():
    merged = {
        ("600001.SH", "600002.SH"): {"layer": "controller", "weight": 0.95},
        ("600001.SH", "600003.SH"): {"layer": "holder_fin", "weight": 0.35},
    }
    # 只看强关联：资管线索默认被裁掉，打开 include_fin 后保留
    assert set(_apply_weight_filter(merged, 0.6, False)) == {("600001.SH", "600002.SH")}
    assert set(_apply_weight_filter(merged, 0.6, True)) == set(merged)
    # 不设阈值时原样返回（include_fin 不改变全集）
    assert set(_apply_weight_filter(merged, 0.0, False)) == set(merged)


def test_holder_tenure_counts_all_periods():
    import datetime as dt
    from app.services.equity_graph import _holder_tenure, _quarter_label

    hist = pl.DataFrame(
        {
            "holder_name": ["甲公司", "甲公司", "甲公司", "乙公司"],
            "symbol": ["000001.SZ"] * 4,
            "period_end": [
                dt.date(2024, 3, 31),
                dt.date(2024, 6, 30),
                dt.date(2024, 9, 30),
                dt.date(2024, 9, 30),
            ],
        }
    )
    ten = _holder_tenure(hist, {"甲公司": "industrial:甲", "乙公司": "industrial:乙"})
    rows = {(r["node_key"], r["symbol"]): r for r in ten.iter_rows(named=True)}
    a = rows[("industrial:甲", "000001.SZ")]
    assert a["periods"] == 3
    assert a["first_period"] == dt.date(2024, 3, 31)
    assert a["last_period"] == dt.date(2024, 9, 30)
    assert rows[("industrial:乙", "000001.SZ")]["periods"] == 1
    assert _quarter_label(dt.date(2024, 6, 30)) == "2024Q2"
    assert rows[("industrial:甲", "000001.SZ")]["periods_csv"] == "2024Q1|2024Q2|2024Q3"


def _sync_fixture(gap_periods: int = 0):
    import datetime as dt
    from app.services.equity_graph import _holder_layer

    holders = pl.DataFrame(
        {
            "node_key": ["industrial:甲公司"] * 2,
            "symbol": ["000001.SZ", "000002.SZ"],
            "board": ["total", "total"],
            "ratio": [5.0, 4.0],
            "node_type": ["industrial", "industrial"],
        }
    )
    periods = [
        dt.date(2024, 3, 31),
        dt.date(2024, 6, 30),
        dt.date(2024, 9, 30),
        dt.date(2024, 12, 31),
    ]
    first_b = periods[gap_periods]
    tenure = {
        ("industrial:甲公司", "000001.SZ"): (4, periods[0], periods[-1]),
        ("industrial:甲公司", "000002.SZ"): (4 - gap_periods, first_b, periods[-1]),
    }
    meta, meta_list = {}, []
    rows, _ = _holder_layer(
        holders,
        {},
        {("industrial:甲公司", "000001.SZ"): 4, ("industrial:甲公司", "000002.SZ"): 4},
        tenure,
        {d: i for i, d in enumerate(periods)},
        periods[-1],
        meta,
        meta_list=meta_list,
    )
    return rows, meta, meta_list


def test_holder_sync_entry_flag():
    rows, meta, meta_list = _sync_fixture(0)
    assert len(rows) == 1
    assert "连续同持 4 期（2024Q1 起）" in rows[0][3]
    assert meta[("000001.SZ", "000002.SZ")] == (4, 1)
    # 起点取两侧较晚的首次进入（同步时就是同一期），供页面显示「同步建仓·2024」
    assert meta_list[0][2:4] == (4, 1)
    assert meta_list[0][4].year == 2024


def test_longest_run_splits_on_gap():
    """季度序列按自然季判断连续；中间空一格就断开。"""
    assert _longest_run([]) == (0, None, None)
    assert _longest_run(["2024Q1", "2024Q2", "2024Q3"]) == (3, "2024Q1", "2024Q3")
    # 2023Q4 → 2024Q1 也连续；2024Q2 断档后重新起算
    assert _longest_run(["2023Q4", "2024Q1", "2024Q2", "2024Q4", "2025Q1"]) == (
        3, "2023Q4", "2024Q2"
    )


def test_holder_hold_periods_marks_gap():
    """同持期数改为两侧上榜季度的交集；断档时取最长连续段，证据里写明区间。"""
    holders = pl.DataFrame(
        {
            "symbol": ["000001.SZ", "000002.SZ"],
            "board": ["total", "total"],
            "period_end": [date(2024, 12, 31)] * 2,
            "rank": [1, 2],
            "holder_name": ["甲公司", "甲公司"],
            "holder_type": ["机构", "机构"],
            "shares": [1.0, 1.0],
            "ratio": [5.0, 4.0],
            "node_type": ["industrial", "industrial"],
            "node_key": ["industrial:甲公司"] * 2,
        }
    )
    quarter = ["2023Q1", "2023Q2", "2023Q3", "2023Q4", "2024Q1", "2024Q2", "2024Q3", "2024Q4"]
    periods = [
        date(2023, 3, 31), date(2023, 6, 30), date(2023, 9, 30), date(2023, 12, 31),
        date(2024, 3, 31), date(2024, 6, 30), date(2024, 9, 30), date(2024, 12, 31),
    ]
    tenure = {
        ("industrial:甲公司", "000001.SZ"): (8, periods[0], periods[-1], "|".join(quarter)),
        # 少了 2023Q3/Q4、2024Q1/Q2：同持 4 期，但最长只连续 2 期
        ("industrial:甲公司", "000002.SZ"): (
            4, periods[0], periods[-1], "2023Q1|2023Q2|2024Q3|2024Q4"
        ),
    }
    meta, meta_list = {}, []
    rows, _ = _holder_layer(
        holders,
        {},
        {("industrial:甲公司", "000001.SZ"): 8, ("industrial:甲公司", "000002.SZ"): 4},
        tenure,
        {d: i for i, d in enumerate(periods)},
        periods[-1],
        meta,
        meta_list=meta_list,
    )
    assert len(rows) == 1
    assert "同持 4 期，最长连续 2 期（2024Q3–2024Q4）" in rows[0][3]
    assert meta_list[0][2] == 4
    assert meta_list[0][5] == 2
    assert meta[("000001.SZ", "000002.SZ")][0] == 4


def test_holder_sync_entry_needs_close_gap():
    _, meta, meta_list = _sync_fixture(2)
    assert meta[("000001.SZ", "000002.SZ")] == (2, 0)
    assert meta_list[0][3] == 0


def test_top_up_latest_fills_missing_period():
    """最新快照在册、历史表缺这一期时，补最新一期；已有则不动。"""
    holders = pl.DataFrame(
        {
            "symbol": ["600001.SH", "600002.SH"],
            "node_key": ["industrial:甲公司", "industrial:乙公司"],
        }
    )
    tenure = {
        ("industrial:甲公司", "600001.SH"): (
            3, date(2025, 3, 31), date(2025, 9, 30), "2025Q1|2025Q2|2025Q3"
        ),
        ("industrial:乙公司", "600002.SH"): (
            2, date(2026, 3, 31), date(2026, 6, 30), "2026Q1|2026Q2"
        ),
        ("industrial:丙公司", "600003.SH"): (
            1, date(2026, 9, 30), date(2026, 9, 30), "2026Q3"
        ),
    }
    out = _top_up_latest(tenure, holders, date(2026, 9, 30))
    # 甲：历史缺最新期 → 补上，期数 +1，csv 追加在末尾
    assert out[("industrial:甲公司", "600001.SH")] == (
        4, date(2025, 3, 31), date(2026, 9, 30), "2025Q1|2025Q2|2025Q3|2026Q3"
    )
    # 乙：同样补最新期
    assert out[("industrial:乙公司", "600002.SH")][0] == 3
    assert out[("industrial:乙公司", "600002.SH")][3].endswith("2026Q3")
    # 丙不在最新快照里，保持原样
    assert out[("industrial:丙公司", "600003.SH")][0] == 1
    # 甲/乙之外没有凭空多出行
    assert len(out) == 3
