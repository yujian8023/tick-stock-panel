"""P3-1a 免费公告链路：标题分类、字段抽取、入库与覆盖率。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.config import settings
from app.services import convertible_bond_announcements as ann


JINYANG = """
证券代码：301210        证券简称：金杨精密           公告编号：2026-086
转债代码：123269        转债简称：金杨转债
特别提示：
1、债券简称：金杨转债
2、债券代码：123269
3、本次调整前的转股价格：28.24 元/股
4、本次调整后的转股价格：28.09 元/股
5、调整后的转股价格生效日期：2026 年 12 月 22 日
"""

ZHONGKE = """
债券代码：123289      债券简称：中科转债
1.债券简称：中科转债，债券代码：123289；
2.本次调整前的转股价格：5.65 元/股；
3.本次调整后的转股价格：5.63 元/股；
4.转股价格调整生效日期：2026 年 12 月 17 日（本次归属的第二类限制性股
"""

FENGSHAN = """
转债代码：113649          转债简称：丰山转债
重要内容提示：
修正前转股价格：13.55 元/股
修正后转股价格：13.50 元/股
“丰山转债”本次转股价格修正实施日期：2026 年 12 月 17 日
"""

KANGTAI = """
调整前“康泰转 2”转股价格为：33.66 元/股
调整后“康泰转 2”转股价格为：33.48 元/股
转股价格调整生效日期：2023 年 10 月 13 日
"""

JIAMEI = """
1．本次调整前转股价格为 4.85 元/股
2．本次调整后转股价格为 4.62 元/股
3．本次转股价格调整实施日期为 2024 年 1 月 24 日
"""

JIANFAN = """
3、原转股价格：61.72 元/股
4、调整后转股价格：40 元/股
5、新转股价格实行日期：2024 年 1 月 16 日
"""

LEIZHI = """
债券代码：127062        债券简称：垒知转债
3、经计算，“垒知转债”的转股价格调整为 7.68 元/股，本次转股价格调
整生效日期为 2023 年 9 月 15 日。
"""

JINGYUAN = """
转债代码：118016     转债简称：京源转债
经公司第五届董事会第六次会议审议，公司董事会决定本次不向下修正
“京源转债”转股价格，同时在未来六个月内（即本公告披露日至 2027 年 6 月
15 日），如再次触发“京源转债”转股价格向下修正条款，亦不提出向下修正
方案。
"""


@pytest.fixture()
def tmp_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return tmp_path


def test_strip_html_and_classify() -> None:
    assert ann.strip_html("关于<em>转</em>股价格调整") == "关于转股价格调整"
    assert ann.classify_title("关于因权益分派调整金杨转债转股价格的公告") == "actual_adjustment"
    assert ann.classify_title("关于向下修正“丰山转债”转股价格暨转股停复牌的公告") == "actual_adjustment"
    assert ann.classify_title("关于不向下修正“京源转债”转股价格的公告") == "no_adjustment"
    assert ann.classify_title("关于预计触发“龙建转债”转股价格向下修正的提示性公告") == "trigger"
    assert ann.classify_title("关于“明新转债”回售的公告") == "other"


def test_parse_variants() -> None:
    j = ann.parse_adjustment_text(JINYANG, "关于因权益分派调整金杨转债转股价格的公告")
    assert j["bond_code"] == "123269"
    assert j["price_before"] == 28.24
    assert j["price_after"] == 28.09
    assert j["effective_date"] == "2026-12-22"
    assert j["event_type"] == "dividend"

    z = ann.parse_adjustment_text(ZHONGKE, "关于限制性股票归属增发调整中科转债转股价格的公告")
    assert z["bond_code"] == "123289"
    assert (z["price_before"], z["price_after"]) == (5.65, 5.63)
    assert z["effective_date"] == "2026-12-17"
    assert z["event_type"] == "stock_incentive"

    f = ann.parse_adjustment_text(FENGSHAN, "关于向下修正丰山转债转股价格暨转股停复牌的公告")
    assert f["bond_code"] == "113649"
    assert (f["price_before"], f["price_after"]) == (13.55, 13.50)
    assert f["effective_date"] == "2026-12-17"
    assert f["event_type"] == "downward_revision"

    k = ann.parse_adjustment_text(KANGTAI, "关于可转债转股价格调整的公告", "2023-09-15")
    assert (k["price_before"], k["price_after"], k["effective_date"]) == (33.66, 33.48, "2023-10-13")

    jm = ann.parse_adjustment_text(JIAMEI, "关于嘉美转债转股价格调整的公告", "2024-01-18")
    assert (jm["price_before"], jm["price_after"], jm["effective_date"]) == (4.85, 4.62, "2024-01-24")

    jf = ann.parse_adjustment_text(JIANFAN, "关于向下修正可转换公司债券转股价格的公告", "2024-01-15")
    assert (jf["price_before"], jf["price_after"], jf["effective_date"]) == (61.72, 40.0, "2024-01-16")

    lz = ann.parse_adjustment_text(LEIZHI, "关于部分限制性股票回购注销完成暨调整可转债转股价格的公告", "2023-09-15")
    assert lz["price_before"] is None and lz["price_after"] == 7.68
    assert lz["effective_date"] == "2023-09-15"

    g = ann.parse_adjustment_text(JINGYUAN, "关于不向下修正京源转债转股价格的公告")
    assert g["bond_code"] == "118016"
    assert g["price_before"] is None and g["price_after"] is None


def test_validate_fields() -> None:
    ok, reasons = ann.validate_fields(
        {
            "bond_code": "123269",
            "price_before": 28.24,
            "price_after": 28.09,
            "effective_date": "2026-12-22",
        },
        announce_date="2026-12-15",
    )
    assert ok and not reasons

    ok, reasons = ann.validate_fields(
        {"bond_code": "301210", "price_before": 1, "price_after": 2, "effective_date": "2026-12-22"}
    )
    assert not ok and "bad_bond_code" in reasons

    ok, reasons = ann.validate_fields(
        {"bond_code": "127062", "price_before": None, "price_after": 7.68, "effective_date": "2023-09-15"},
        announce_date="2023-09-15",
    )
    assert ok and not reasons

    ok, reasons = ann.validate_fields(
        {"bond_code": "123269", "price_before": 28.24, "price_after": 28.24, "effective_date": "2026-12-22"}
    )
    assert not ok and "price_unchanged" in reasons


def test_handle_adjustment_writes_history(tmp_data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ann._conn().close()
    with ann._conn() as conn:
        aid = ann._upsert_raw(
            conn,
            {
                "announcementId": "1225727911",
                "secCode": "301210",
                "secName": "金杨精密",
                "announcementTitle": "关于因权益分派调整<em>金杨转债</em>转股价格的公告",
                "announcementTime": 1797330867000,
                "adjunctUrl": "finalpage/2026-12-15/1225727911.PDF",
            },
        )
        assert aid == "1225727911"
        row = conn.execute(
            "SELECT doc_type FROM cb_announcement_raw WHERE announcement_id=?", (aid,)
        ).fetchone()
        assert row["doc_type"] == "actual_adjustment"

    monkeypatch.setattr(ann, "_download_pdf", lambda url, aid: tmp_data / "fake.pdf")
    monkeypatch.setattr(ann, "_extract_text", lambda path: JINYANG)
    with ann._conn() as conn:
        result = ann._handle_adjustment(conn, "1225727911")
        assert result["status"] == "parsed"
        h = conn.execute(
            "SELECT * FROM cb_conv_price_history WHERE bond_code='123269'"
        ).fetchone()
        assert h["price_before"] == 28.24 and h["price_after"] == 28.09
        assert h["effective_date"] == "2026-12-22"
        assert h["event_type"] == "dividend"


def test_seed_and_coverage(tmp_data: Path) -> None:
    ann._conn().close()
    with ann._conn() as conn:
        conn.execute(
            "INSERT INTO cb_kline_daily(code, trade_date, close) VALUES ('123269','2026-12-16',100)"
        )
        conn.execute(
            "INSERT INTO cb_kline_daily(code, trade_date, close) VALUES ('123269','2026-12-23',101)"
        )
        conn.execute(
            "INSERT INTO cb_kline_daily(code, trade_date, close) VALUES ('123289','2026-12-16',99)"
        )
        conn.execute(
            """INSERT INTO cb_conv_price_history
               (bond_code, effective_date, price_after, event_type, confidence)
               VALUES ('123269','2026-05-11',39.80,'initial','seed')"""
        )
        conn.execute(
            """INSERT INTO cb_conv_price_history
               (bond_code, effective_date, price_before, price_after, event_type, confidence)
               VALUES ('123269','2026-12-22',28.24,28.09,'dividend','high')"""
        )
        conn.commit()
    c = ann.coverage("2026-12-01", "2026-12-31")
    assert c["bond_days"] == 3
    assert c["covered_bond_days"] == 2
    assert c["uncovered_bonds"] == 1
    assert ann.conversion_price_at("123269", "2026-12-16") == 39.80
    assert ann.conversion_price_at("123269", "2026-12-23") == 28.09
