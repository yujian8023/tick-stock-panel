"""产业链服务测试：主数据口径、行情摘要、筛选排序、看板结构。

不依赖 DuckDB/分区文件：用假 repo（execute_all 返回空）验证降级与纯计算逻辑，
真实行情聚合在容器内冒烟（见 configs/industry_chains/embodied.notes.md）。
"""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app.services import industry_chain as svc


class _FakeStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir


class _FakeRepo:
    """本地分区不存在，SQL 回退按 bars 造数：{symbol: 首日收盘} 每只给 61 根。"""

    def __init__(self, data_dir: Path, bars: dict[str, float] | None = None):
        self.store = _FakeStore(data_dir)
        self.bars = bars or {}

    def execute_all(self, sql, params=None):
        rows = []
        last = date(2026, 12, 16)
        for sym, first_close in self.bars.items():
            # rn 越大日期越早、收盘越低 -> 上涨 60 日
            for rn in range(1, 62):
                rows.append((sym, last - timedelta(days=rn - 1), first_close + (60 - rn), 1e8, rn))
        return rows


@pytest.fixture()
def empty_repo(tmp_path):
    return _FakeRepo(tmp_path)


def test_load_chain_basics():
    chain = svc.load_chain()
    assert chain["chain_id"] == "embodied"
    assert len(chain["nodes"]) == 14
    assert len(chain["companies"]) >= 80
    tiers = {n["tier"] for n in chain["nodes"]}
    assert tiers == {"up", "mid", "down"}


def test_quote_stats_windows():
    bars = [(None, float(100 - i), 1000.0) for i in range(61)]
    stats = svc._quote_stats(bars)
    assert stats["close"] == 100.0
    assert stats["pct_chg"] == pytest.approx(1.01, abs=0.02)  # 100/99-1
    assert stats["pct_20d"] is not None
    assert stats["amount_avg20"] == 1000.0


def test_quote_stats_empty():
    stats = svc._quote_stats([])
    assert stats["close"] is None and stats["pct_chg"] is None


def test_board_structure_without_quotes(empty_repo, tmp_path):
    board = svc.build_board(empty_repo, tmp_path, use_cache=False)
    assert board["as_of"] is None
    assert board["summary"]["node_count"] == 14
    assert board["summary"]["solid_count"] > 0
    assert len(board["edges"]) >= 15
    assert board["warning"]  # 无行情必须显式提示，不能给出 0% 的假信号
    node = next(n for n in board["nodes"] if n["node_id"] == "up/reducer")
    assert node["stats"]["pct_chg_median"] is None
    assert node["stats"]["quoted_count"] == 0


def test_list_filters_and_paging(empty_repo, tmp_path):
    page = svc.list_companies(empty_repo, tmp_path, node_id="up/reducer", size=3)
    assert page["total"] >= 3
    assert all(item["node_id"] == "up/reducer" for item in page["items"])
    assert len(page["items"]) == 3

    solid = svc.list_companies(empty_repo, tmp_path, evidence="solid", size=200)
    assert solid["total"] > 0
    assert all(item["evidence"] == "solid" for item in solid["items"])

    hit = svc.list_companies(empty_repo, tmp_path, q="绿的")
    assert hit["total"] == 1
    assert hit["items"][0]["symbol"] == "688017.SH"


def test_list_sort_puts_blank_quotes_last(tmp_path):
    repo = _FakeRepo(tmp_path, bars={"688017.SH": 100.0, "002472.SZ": 50.0})
    desc = svc.list_companies(repo, tmp_path, sort="pct_chg", order="desc", size=200)["items"]
    asc = svc.list_companies(repo, tmp_path, sort="pct_chg", order="asc", size=200)["items"]
    # 有行情的两只必须占据两端，无行情记录始终在尾部。
    # 造数：70 元起涨到 109 的 002472 日涨幅高于 100 元起涨到 159 的 688017
    assert desc[0]["symbol"] == "002472.SZ"
    assert desc[-1]["pct_chg"] is None
    assert asc[0]["symbol"] == "688017.SH"
    assert asc[-1]["pct_chg"] is None
    assert len([r for r in desc if r["pct_chg"] is not None]) == 2


def test_company_memberships_keeps_primary_and_related(empty_repo, tmp_path):
    payload = svc.get_company(empty_repo, "002050.SZ", tmp_path)
    assert payload["name"] == "三花智控"
    roles = {m["node_id"]: m["role"] for m in payload["memberships"]}
    assert roles["up/joint_module"] == "leader"
    assert roles["up/dexterous_hand"] == "related"
    assert svc.get_company(empty_repo, "000000.SZ", tmp_path) is None


def test_chain_path_falls_back_to_builtin(tmp_path):
    # 数据卷没有覆盖文件时必须回退到镜像内配置，而不是直接报错
    assert svc.chain_path(tmp_path) == svc.BUILTIN_CONFIG
    assert svc.chain_path(None) == svc.BUILTIN_CONFIG


def test_board_exposes_views_and_bom(tmp_path):
    """多视图：views/bom_layers 必须透出，且 BOM 覆盖全部环节（缺一个就是前端漏渲染）。"""
    board = svc.build_board(_FakeRepo(tmp_path), tmp_path, use_cache=False)
    assert {"tier", "bom"} <= set(board["chain"]["views"])
    assert board["chain"]["chain_tier"] == "main"
    assert len(board["bom_layers"]) == 7

    covered = [nid for layer in board["bom_layers"] for nid in layer["node_ids"]]
    assert len(covered) == len(set(covered)) == 14
    assert set(covered) == {n["node_id"] for n in board["nodes"]}

    node = next(n for n in board["nodes"] if n["node_id"] == "up/reducer")
    assert node["moat"] and node["verify"]
    assert node["substitution"]["stage"] in {"done", "partial", "early", "blocked"}
    assert node["bom_layer"] == {"no": 3, "name": "关节核心件"}


def test_bom_without_quote_still_groups(tmp_path):
    """无行情时 BOM 分组不能塌：每个环节都要出现在某一层里。"""
    board = svc.build_board(_FakeRepo(tmp_path), tmp_path, use_cache=False)
    by_id = {n["node_id"]: n for n in board["nodes"]}
    for layer in board["bom_layers"]:
        assert all(by_id[nid]["company_count"] >= 0 for nid in layer["node_ids"])


def test_audit_buckets_are_facts(tmp_path):
    """审计只做事实分类：无行情条目必须同时出现在 no_quote 桶里。"""
    audit = svc.build_audit(tmp_path)
    buckets = {b["key"]: b for b in audit["buckets"]}
    assert set(buckets) == {"pending_no_business", "no_quote", "concept_only", "stale_report"}

    chain = svc.load_chain()
    no_quote = sum(1 for c in chain["companies"] if not c.get("has_quote"))
    concept = sum(1 for c in chain["companies"] if c.get("evidence") == "concept")
    assert buckets["no_quote"]["count"] == no_quote
    assert buckets["concept_only"]["count"] == concept
    # 明细最多 8 条，但计数是全量
    assert len(buckets["no_quote"]["items"]) <= 8
    assert audit["record_count"] == len(chain["companies"])


def test_available_chains_lists_main_data(tmp_path):
    """链库只认 <chain_id>.json：审计/补丁类的辅助文件不能被当成一条链。"""
    cards = svc.available_chains(tmp_path)
    ids = {c["chain_id"] for c in cards}
    # 辅助文件（*.keywords.json / *.main_business.json）不能混进链库
    assert ids == {"embodied", "ai_compute", "power"}
    card = next(c for c in cards if c["chain_id"] == "embodied")
    assert card["node_count"] == 14
    assert card["company_count"] >= 80
    assert card["chain_tier"] == "main"


def test_unknown_chain_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        svc.load_chain(tmp_path, "not_exists")


def test_sangao_grade_thresholds():
    """三高只按三项事实分档，缺数据不填 0。"""
    from app.services import industry_sangao as sg

    assert sg.grade({"gross_margin": 60, "net_margin": 30, "revenue_yoy": 40, "period": "2026-06-30"})["tier"] == "true3"
    assert sg.grade({"gross_margin": 40, "net_margin": 30, "revenue_yoy": 40})["tier"] == "quasi2"
    assert sg.grade({"gross_margin": 40, "net_margin": 10, "revenue_yoy": 40})["tier"] == "single1"
    assert sg.grade({"gross_margin": 40, "net_margin": 10, "revenue_yoy": 5})["tier"] == "fail0"
    assert sg.grade(None)["tier"] == "none"
    # 缺项要能说清缺什么
    gaps = sg.grade({"gross_margin": 60, "net_margin": None, "revenue_yoy": 5})["gaps"]
    assert any("净利无数据" in g for g in gaps)
    assert any("增速5%低于20%" in g for g in gaps)


def test_board_exposes_sangao_and_body_parts(tmp_path):
    """看板要透出三高口径与部位映射；无财务文件时全部落 none，不报错。"""
    board = svc.build_board(_FakeRepo(tmp_path), tmp_path, use_cache=False)
    assert set(board["sangao_thresholds"]) == {"gross_margin", "net_margin", "revenue_yoy"}
    assert len(board["body_parts"]) == 10
    assert all(p["node_ids"] for p in board["body_parts"])
    for node in board["nodes"]:
        assert "sangao" in node
        assert node["sangao"]["with_financials"] <= node["company_count"]
    # 无财务数据时不应产生档位
    assert board["summary"]["sangao"]["with_financials"] == 0

def test_list_group_by_symbol_merges_memberships(empty_repo, tmp_path):
    by_node = svc.list_companies(empty_repo, tmp_path, size=200)
    by_symbol = svc.list_companies(empty_repo, tmp_path, size=200, group="symbol")

    assert by_symbol["group"] == "symbol"
    assert by_node["group"] == "node"
    # 去重后行数必须少于「标的 × 环节」条数，且等于去重标的数
    assert by_symbol["total"] < by_node["total"]
    symbols = [r["symbol"] for r in by_symbol["items"]]
    assert len(symbols) == len(set(symbols))
    assert by_symbol["total"] == len(set(r["symbol"] for r in by_node["items"]))

    multi = [r for r in by_symbol["items"] if r["node_count"] > 1]
    assert multi, "至少有拓斯达这类多环节标的"
    for row in multi:
        # 主归属跟随最强角色，证据取最弱并标记多档
        assert row["node_id"] in {m["node_id"] for m in row["nodes"]}
        assert row["role"] in {m["role"] for m in row["nodes"]}
        assert row["evidence"] in {m["evidence"] for m in row["nodes"]}
        assert row["evidence_mixed"] == (len({m["evidence"] for m in row["nodes"]}) > 1)


def test_list_group_by_symbol_keeps_filters(empty_repo, tmp_path):
    page = svc.list_companies(empty_repo, tmp_path, node_id="up/reducer", size=200, group="symbol")
    assert all(row["node_id"] == "up/reducer" or any(m["node_id"] == "up/reducer" for m in row["nodes"]) for row in page["items"])

def test_ai_compute_chain_registered(empty_repo, tmp_path):
    """新增一条链 = 一个 json：链库能列出、看板能出、公司池能查。"""
    cards = {c["chain_id"]: c for c in svc.available_chains(tmp_path)}
    assert "ai_compute" in cards
    card = cards["ai_compute"]
    assert card["node_count"] == 13
    assert card["record_count"] > 100
    assert "tier" in card["views"]

    board = svc.build_board(empty_repo, tmp_path, chain_id="ai_compute")
    assert {n["tier"] for n in board["nodes"]} == {"up", "mid", "down"}
    # 这条链没有单机 BOM 与部位图，前端按 views 隐藏入口
    assert board["bom_layers"] == []
    assert board["body_parts"] == []

    page = svc.list_companies(empty_repo, tmp_path, chain_id="ai_compute", size=5)
    assert page["total"] > 100
    assert len(page["items"]) == 5


def test_ai_compute_model_node_groups_and_no_quote(empty_repo, tmp_path):
    """大模型需求侧节点：24 个主体按五组展示，未上市/海外不冒充可交易标的。"""
    board = svc.build_board(empty_repo, tmp_path, chain_id="ai_compute")
    node = next(n for n in board["nodes"] if n["node_id"] == "down/model")
    assert node["sangao_scope"] == "na"
    assert len(node["top_groups"]) == 5
    groups = {g["key"]: g for g in node["top_groups"]}
    assert groups["frontier_cn"]["count"] == 5
    assert groups["listed_hk"]["count"] == 5
    assert groups["frontier_global"]["count"] == 3
    assert groups["listed_platform"]["count"] == 6
    assert sum(g["count"] for g in node["top_groups"]) == 24
    assert all(len(g["items"]) <= 5 for g in node["top_groups"])

    symbols = []
    for group in node["top_groups"]:
        for item in group["items"]:
            assert item["model_group"] == group["key"]
            if item["evidence"] == "reference":
                assert item["has_quote"] is False
            else:
                assert item["has_quote"] is True
            symbols.append(item["symbol"])
    assert len(symbols) == len(set(symbols))

    page = svc.list_companies(empty_repo, tmp_path, chain_id="ai_compute", node_id="down/model", size=200)
    assert page["total"] == 24
    by_symbol = {row["symbol"]: row for row in page["items"]}
    assert by_symbol["002230.SZ"]["has_quote"] is True
    assert by_symbol["DEEPSEEK"]["has_quote"] is False
    assert by_symbol["02513.HK"]["model_group"] == "listed_hk"
    assert by_symbol["00100.HK"]["model_group"] == "listed_hk"
    assert by_symbol["ANT.US"]["model_group"] == "listed_platform"
    assert by_symbol["SPCX.US"]["model_group"] == "listed_platform"
    assert "ZHIPUAI" not in by_symbol and "MINIMAX" not in by_symbol
    assert "ANTHROPIC" not in by_symbol and "XAI" not in by_symbol
    assert "OPENAI" in by_symbol and by_symbol["OPENAI"]["model_group"] == "frontier_global"
    assert by_symbol["MSFT.US"]["node_id"] == "down/model"
    assert by_symbol["AMZN.US"]["node_id"] == "down/model"

    idc = svc.list_companies(empty_repo, tmp_path, chain_id="ai_compute", node_id="down/idc", size=200)
    assert "MSFT.US" not in {row["symbol"] for row in idc["items"]}
    assert "AMZN.US" not in {row["symbol"] for row in idc["items"]}
