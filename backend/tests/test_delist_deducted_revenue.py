"""扣除后营业收入：表格解析、单位换算与营收校验。"""

from __future__ import annotations

from app.services import delist_deducted_revenue as dr


def test_parse_table_in_yuan():
    text = """
    (2).营业收入扣除情况表
                                              单位：元 币种：人民币
    营业收入金额                    144,499,960.99
    营业收入扣除项目合计金额         52,605,214.77
    """
    out = dr.parse_deducted_revenue(text, reported_revenue=144_499_960.99)
    assert out["ok"] is True
    assert round(out["deducted_revenue"], 2) == 91_894_746.22
    assert round(out["deduction_ratio"], 4) == 0.3641


def test_parse_table_in_ten_thousand_yuan():
    text = """
    (2).营业收入扣除情况表
                                              单位：万元 币种：人民币
    营业收入金额                     10,713.440856
    营业收入扣除项目合计金额                1,272.347540
    """
    out = dr.parse_deducted_revenue(text, reported_revenue=107_134_408.56)
    assert out["ok"] is True
    assert round(out["deducted_revenue"], 2) == 94_410_933.16


def test_parse_rejects_revenue_mismatch():
    text = """
    营业收入扣除情况表
    单位：元
    营业收入金额 100.00
    营业收入扣除项目合计金额 10.00
    """
    out = dr.parse_deducted_revenue(text, reported_revenue=500_000.0)
    assert out["ok"] is False
    assert out["error"] == "revenue_mismatch"


def test_parse_direct_deducted_amount_without_deduction():
    text = """
    项目             2025 年            2024 年
    营业收入（元）              310,141,261.81    357,907,444.53
    营业收入扣除金额（元）
    营业收入扣除后金额（元）       310,141,261.81    357,907,444.53
    """
    out = dr.parse_deducted_revenue(text, reported_revenue=310_141_261.81)
    assert out["ok"] is True
    assert round(out["deducted_revenue"], 2) == 310_141_261.81
    assert out["deduction_amount"] == 0.0
    assert out["method"] == "annual_report_deducted_amount"


def test_parse_direct_deducted_amount_with_deduction():
    text = """
    营业收入扣除情况
    单位：人民币万元
    营业收入（万元） 12,000.00
    营业收入扣除金额（万元） 1,500.00
    营业收入扣除后金额（万元） 10,500.00
    """
    out = dr.parse_deducted_revenue(
        text, reported_revenue=120_000_000.0
    )
    assert out["ok"] is True
    assert round(out["deducted_revenue"], 2) == 105_000_000.0
    assert round(out["deduction_amount"], 2) == 15_000_000.0


def test_parse_requires_table():
    out = dr.parse_deducted_revenue("公司营业收入 1 亿元，净利润为负。")
    assert out["ok"] is False
    assert out["error"] == "table_not_found"
