"""审计意见提取：句子匹配、非标分类、年报选择。"""

from __future__ import annotations

from pathlib import Path

from app.services import delist_audit as da


def test_classify_standard_from_important_notice():
    text = (
        "中审众环会计师事务所（特殊普通合伙）为本公司出具了标准无保留意见的审计报告。"
        "公司对子公司内部控制发表了否定意见。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "standard"
    assert info["is_standard"] is True
    assert info["is_bad"] is False


def test_classify_disclaimer():
    text = "鹏盛会计师事务所对公司2023年度财务报告出具了无法表示意见的审计报告。"
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "disclaimer"
    assert info["is_bad"] is True


def test_classify_qualified():
    text = "中兴华会计师事务所为本公司出具了保留意见的审计报告。"
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "qualified"
    assert info["is_bad"] is True


def test_classify_emphasis_is_nonstandard_but_not_bad():
    text = (
        "中兴财光华会计师事务所为本公司出具了带强调事项段、持续经营重大不确定性"
        "段落的无保留意见的审计报告。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "emphasis"
    assert info["is_nonstandard"] is True
    assert info["is_bad"] is False


def test_classify_adverse():
    text = "XX会计师事务所为本公司出具了否定意见的审计报告。"
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "adverse"
    assert info["is_bad"] is True


def test_classify_ignores_internal_control_negative_before_financial_standard():
    text = (
        "会计师事务所出具了《内部控制审计报告》，对公司内部控制出具了否定意见。"
        "另一段：会计师事务所对公司2022年度财务报告出具了标准无保留意见的审计报告。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "standard"


def test_classify_ignores_internal_control_context_before_issue():
    text = (
        "公司聘请会计师事务所对2025年度内部控制的有效性进行了审计，"
        "并出具了否定意见的审计报告。公司2025年度财务报表被出具了标准无保留意见的审计报告。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "standard"


def test_classify_ignores_internal_control_only_negative():
    text = (
        "会计师事务所出具了否定意见的《2023年度内部控制审计报告》。"
        "公司2023年度财务报表审计报告正文见后。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "unknown"


def test_classify_accepts_de_chu_ju_de_wording():
    text = (
        "监事会认为：会计师事务所出具的带持续经营重大不确定性段落的"
        "无法表示意见的审计报告客观反映了公司情况。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "disclaimer"


def test_classify_prefers_specific_phrase_over_generic_nonstandard():
    text = (
        "会计师事务所出具了非标准审计意见的审计报告。"
        "董事会说明：会计师事务所出具了带持续经营重大不确定性段落的无法表示意见的审计报告。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "disclaimer"


def test_classify_standard_from_audit_section_without_important_notice():
    text = (
        "第九节财务报告审计报告致同审字（2023）第110A014431号"
        "一、审计意见我们审计了公司财务报表。我们认为，后附的财务报表在所有重大方面"
        "按照企业会计准则的规定编制，公允反映了公司2022年12月31日的财务状况。"
        "二、形成审计意见的基础我们按照中国注册会计师审计准则的规定执行了审计工作。"
        "在审计中，我们可能发表非无保留意见。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "standard"


def test_classify_unknown_when_audit_body_missing():
    text = "第十节财务报告一、审计报告审计机构名称某所审计报告正文二、财务报表"
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "unknown"


def test_classify_prefers_audit_type_table_over_board_discussion():
    """董事会说明先写“非标准无保留”，财务报告表里才是真正的保留意见。"""
    text = (
        "董事会对非标准审计报告相关情况的说明：公司2025年年度报告被出具了"
        "非标准无保留意见审计报告。"
        "第八节财务报告一、审计报告审计意见类型保留意见审计报告签署日期2026年04月27日"
        "审计报告正文一、保留意见我们审计了公司财务报表。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "qualified"
    assert info["is_bad"] is True


def test_classify_nonstandard_unqualified_from_table_is_emphasis():
    text = "第八节财务报告审计意见类型非标准无保留意见审计报告正文"
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "emphasis"
    assert info["is_bad"] is False


def test_classify_ignores_internal_control_audit_type_table():
    text = (
        "内部控制审计报告意见类型标准无保留意见。"
        "第八节财务报告审计意见类型无法表示意见审计报告正文。"
    )
    info = da.classify_audit_opinion(text)
    assert info["opinion_type"] == "disclaimer"


def test_list_annual_reports_skips_summary_and_prefers_revision(monkeypatch):
    pages = {
        1: [
            {"title": "2023年年度报告", "notice_date": "2024-04-30", "art_code": "A1"},
            {"title": "2023年年度报告摘要", "notice_date": "2024-04-30", "art_code": "A2"},
            {"title": "2024年年度报告(修订版)", "notice_date": "2025-06-01", "art_code": "A3"},
            {"title": "2024年年度报告", "notice_date": "2025-04-30", "art_code": "A4"},
            {"title": "2024年年度报告全文", "notice_date": "2025-04-30", "art_code": "A7"},
            {"title": "关于2022年年度报告披露提示性公告", "notice_date": "2023-04-30", "art_code": "A5"},
            {"title": "关于举行2022年年度报告网上说明会的公告", "notice_date": "2023-05-01", "art_code": "A6"},
        ]
    }
    monkeypatch.setattr(da, "fetch_announcements_page", lambda code, page: pages.get(page, []))
    out = da.list_annual_reports("000001", [2022, 2023, 2024], pages=1)
    assert 2022 not in out
    assert out[2023]["art_code"] == "A1"
    assert out[2024]["art_code"] == "A3"


def test_build_audit_row_uses_pdf_source(monkeypatch):
    monkeypatch.setattr(
        da.bf,
        "fetch_announcement_text_with_source",
        lambda art_code: (
            "公司聘请的会计师事务所出具了无法表示意见的审计报告。",
            "eastmoney_announcement_pdf",
        ),
    )
    row = da.build_audit_row(
        {"symbol": "000001.SZ", "code": "000001", "name": "测试退"},
        {"title": "2023年年度报告", "notice_date": "2024-04-30", "art_code": "A1"},
        2023,
    )
    assert row["opinion_type"] == "disclaimer"
    assert row["source"] == "eastmoney_announcement_pdf"
    assert row["announcement_url"].endswith("/000001/A1.html")
    assert row["error"] is None


def test_load_audit_opinions_missing(tmp_path: Path):
    out = da.load_audit_opinions(tmp_path)
    assert out["ok"] is False
    assert out["data"].is_empty()
