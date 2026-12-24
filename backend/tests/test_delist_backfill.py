"""退市样本回补：原因分类、日期提取、公告选择。"""

from __future__ import annotations

from pathlib import Path

from app.services import delist_backfill as db


def test_classify_face_value_with_pdf_line_breaks():
    text = (
        "你公司股票在2024年4月3日至2024年5月8日期间，连续二十个交易日的"
        "每日股票收盘价同时均低于1元，触及股票终止上市情形。"
    )
    info = db.classify_reason(text)
    assert info["reason_code"] == "face_value"
    assert info["reason_type"] == "risk"


def test_classify_market_cap_tolerates_page_number():
    # PDF 页码会插在“20”和“个交易日”之间，不能因此漏判市值退市
    text = (
        "2025年10月14日至2025年11月10日，公司连续 20 1 个交易日的每日收盘"
        "总市值均低于5亿元，触及终止上市情形。"
    )
    info = db.classify_reason(text)
    assert info["reason_code"] == "market_cap"


def test_classify_financial_old_rule_and_audit_opinion():
    text = (
        "因2022年度经审计的净利润为负值且营业收入低于1亿元，公司股票被实施"
        "退市风险警示；2023年度财务会计报告被年审机构出具无法表示意见的审计报告。"
    )
    info = db.classify_reason(text)
    assert info["reason_code"] == "financial"
    assert "financial" in info["reason_tags"]


def test_classify_compliance_beats_prior_financial_warning():
    # 最终触发的是未按期披露年报，前面的财务类风险警示只是背景
    text = (
        "因2023年度经审计的净利润为负值且营业收入低于1亿元，公司股票被实施"
        "退市风险警示。截至2025年4月30日，公司未在法定期限内披露2024年年度"
        "报告，触及终止上市情形。"
    )
    info = db.classify_reason(text)
    assert info["reason_code"] == "compliance"
    assert {"financial", "compliance"} <= set(info["reason_tags"])


def test_classify_major_violation_from_penalty_and_rule():
    text = (
        "公司收到中国证监会《行政处罚决定书》；公司触及《创业板股票上市规则》"
        "第10.5.1条第一项、第10.5.2条第一款第六项规定的终止上市情形。"
    )
    info = db.classify_reason(text)
    assert info["reason_code"] == "major_violation"


def test_extract_dates_from_compact_text():
    text = (
        "公司股票于2024年7月8日进入退市整理期，在退市整理期交易十五个交易日，"
        "最后交易日为2024年7月26日。"
    )
    dates = db.extract_dates(text)
    assert dates["delist_arrange_start"] == "2024-07-08"
    assert dates["last_trade_date_notice"] == "2024-07-26"


def test_classify_old_par_value_and_three_year_loss_wording():
    par = (
        "2019年9月26日至2019年10月30日，公司A股、B股连续二十个交易日每日股票收盘价"
        "同时均低于股票面值（1元），触及终止上市情形。"
    )
    assert db.classify_reason(par)["reason_code"] == "face_value"

    loss = (
        "公司因2016年、2017年、2018年连续三个会计年度经审计的归属于"
        "上市公司股东的净利润为负值，股票被暂停上市。"
    )
    assert db.classify_reason(loss)["reason_code"] == "financial"


def test_build_reason_row_falls_back_when_removal_notice_has_no_reason(monkeypatch):
    monkeypatch.setattr(db, "fetch_announcements", lambda code: [
        {"title": "股票终止上市暨摘牌的公告", "notice_date": "2024-06-20", "art_code": "A1"},
        {"title": "关于收到股票终止上市决定的公告", "notice_date": "2024-05-20", "art_code": "A2"},
    ])
    calls: list[str] = []

    def fake_text(art_code: str):
        calls.append(art_code)
        if art_code == "A1":
            return ("公司股票于2024年6月28日摘牌。", "eastmoney_announcement")
        return (
            "2023年度经审计的净利润为负值且营业收入低于1亿元，触及终止上市情形。",
            "eastmoney_announcement_pdf",
        )

    monkeypatch.setattr(db, "fetch_announcement_text_with_source", fake_text)
    row = db.build_reason_row({
        "symbol": "000002.SZ",
        "code": "000002",
        "name": "测试退二",
        "exchange": "SZ",
        "delist_date": "2024-06-28",
    })
    assert calls == ["A1", "A2"]
    assert row["reason_code"] == "financial"
    assert row["announcement_title"] == "关于收到股票终止上市决定的公告"
    assert row["announcement_url"].endswith("/000002/A2.html")


def test_pick_delist_announcement_prefers_removal_notice():
    anns = [
        {
            "title": "关于股票终止上市的风险提示公告",
            "notice_date": "2024-06-01",
            "art_code": "A1",
        },
        {
            "title": "关于股票终止上市暨摘牌的公告",
            "notice_date": "2024-06-20",
            "art_code": "A2",
        },
        {
            "title": "关于收到终止上市事先告知书的公告",
            "notice_date": "2024-05-20",
            "art_code": "A3",
        },
    ]
    picked = db.pick_delist_announcement(anns, delist_date="2024-06-28")
    assert picked is not None
    assert picked["art_code"] == "A2"


def test_build_reason_row_reads_pdf_source(monkeypatch):
    monkeypatch.setattr(db, "fetch_announcements", lambda code: [{
        "title": "股票终止上市暨摘牌的公告",
        "notice_date": "2024-06-20",
        "art_code": "A2",
    }])
    monkeypatch.setattr(
        db,
        "fetch_announcement_text_with_source",
        lambda art_code: ("连续二十个交易日收盘价均低于1元", "eastmoney_announcement_pdf"),
    )
    row = db.build_reason_row({
        "symbol": "000001.SZ",
        "code": "000001",
        "name": "测试退",
        "exchange": "SZ",
        "delist_date": "2024-06-28",
    })
    assert row["reason_code"] == "face_value"
    assert row["reason_source"] == "eastmoney_announcement_pdf"
    assert row["reason_error"] is None
    assert row["announcement_url"].endswith("/000001/A2.html")


def test_load_backfill_missing_tables(tmp_path: Path):
    out = db.load_backfill(tmp_path)
    assert out["ok"] is False
    assert out["reasons"].is_empty()
    assert out["financials"].is_empty()
    assert out["shares"].is_empty()
