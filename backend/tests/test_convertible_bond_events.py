"""P3-2 条款事件中心：分类、映射、三档过滤与空机会卡。"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from app.config import settings
from app.market_time import cn_today
from app.services import convertible_bond_announcements as ann
from app.services import convertible_bond_events as events


@pytest.fixture()
def tmp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    conn = ann._conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cb_instruments (
          code TEXT PRIMARY KEY,
          name TEXT,
          stock_code TEXT,
          stock_name TEXT,
          list_date TEXT,
          delist_date TEXT,
          convert_price REAL,
          redeem_dt TEXT,
          maturity_dt TEXT
        );
        """
    )
    conn.close()
    return tmp_path


def test_category_edges() -> None:
    assert events._category("关于不向下修正“京源转债”转股价格的公告") == "downward_no"
    assert events._category("关于“龙建转债”预计触发转股价格向下修正的提示性公告") == "downward_trigger"
    assert events._category("关于董事会提议向下修正“某转债”转股价格的公告") == "downward_proposal"
    assert events._category("关于“某转债”可选择回售的第六次提示性公告") == "put"
    assert events._category("关于“某转债”回售结果的公告") == "put_noise"
    assert events._category("关于“某转债”不提前赎回的公告") == "redeem_no"
    assert events._category("关于提前赎回“某转债”的第十次提示性公告") == "redeem"
    assert events._category("关于提前赎回“某转债”暨即将停止交易的重要提示性公告") == "redeem"
    assert events._category("关于预计触及“某转债”转股价格向下修正条件的提示性公告") == "downward_trigger"
    assert events._category("关于“某转债”预计满足转股价格修正条件的提示性公告") == "downward_trigger"
    assert events._category("关于拟向下修正“某转债”转股价格的公告") == "downward_proposal"
    assert events._category("关于董事会提出“某转债”转股价格向下修正方案的公告") == "downward_proposal"
    assert events._clean_title("关于拟关于向下修正“某转债”转股价格的公告") == "关于拟向下修正“某转债”转股价格的公告"


def test_event_payload_tiers_and_filters(tmp_db: Path) -> None:
    today = str(cn_today())
    conn = ann._conn()
    try:
        conn.executemany(
            "INSERT INTO cb_instruments (code,name,stock_code,stock_name,list_date,delist_date) VALUES (?,?,?,?,?,?)",
            [
                ("113649", "丰山转债", "603810", "丰山集团", "2022-07-21", None),
                ("127110", "广核转债", "003816", "中国广核", "2025-07-25", None),
                ("110086", "精工转债", "600496", "精工钢构", "2022-05-23", None),
            ],
        )
        conn.executemany(
            """
            INSERT INTO cb_announcement_raw
              (announcement_id,bond_code,stock_code,stock_name,title,publish_time,pdf_url)
            VALUES (?,?,?,?,?,?,?)
            """,
            [
                ("a0", None, "003816", "中国广核", "关于提前赎回“广核转债”的首次提示性公告", f"{date.fromisoformat(today) - timedelta(days=1)} 00:00:00", "https://example.com/a0.pdf"),
                ("a1", None, "003816", "中国广核", "关于提前赎回“广核转债”的第十次提示性公告", f"{today} 00:00:00", "https://example.com/a1.pdf"),
                ("a2", None, "600496", "精工钢构", "关于“精工转债”可选择回售的第六次提示性公告", f"{today} 00:00:00", "https://example.com/a2.pdf"),
                ("a3", None, "603810", "丰山集团", "关于董事会提议向下修正“丰山转债”转股价格的公告", f"{today} 00:00:00", "https://example.com/a3.pdf"),
            ],
        )
        conn.execute(
            """
            INSERT INTO cb_conv_price_history
              (bond_code,effective_date,price_before,price_after,event_type,source_announcement_id,source_url)
            VALUES (?,?,?,?,?,?,?)
            """,
            ("113649", today, 13.55, 13.50, "downward_revision", "a4", "https://example.com/a4.pdf"),
        )
        conn.execute(
            """
            INSERT INTO cb_announcement_raw
              (announcement_id,bond_code,stock_code,stock_name,title,publish_time,pdf_url)
            VALUES (?,?,?,?,?,?,?)
            """,
            ("a4", None, "603810", "丰山集团", "关于向下修正“丰山转债”转股价格暨转股停复牌的公告", f"{today} 00:00:00", "https://example.com/a4.pdf"),
        )
        conn.commit()
    finally:
        conn.close()

    payload = events.list_events(days=2)
    assert payload["stats"] == {
        "total": 4,
        "risk": 2,
        "watch": 2,
        "opportunity": 0,
        "by_type": {"redeem": 1, "downward_actual": 1, "downward_proposal": 1, "put": 1},
    }
    by_type = {x["event_type"]: x for x in payload["items"]}
    assert by_type["redeem"]["name"] == "广核转债"
    assert by_type["redeem"]["event_date"] == (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    assert by_type["redeem"]["notice_date"] == today
    assert by_type["redeem"]["title"].endswith("第十次提示性公告")
    assert by_type["downward_actual"]["name"] == "丰山转债"
    assert by_type["downward_actual"]["change_pct"] == -0.37
    assert by_type["put"]["name"] == "精工转债"
    assert all(x["tier"] != "opportunity" for x in payload["items"])

    assert events.list_events(days=2, tier="risk")["count"] == 2
    assert events.list_events(days=2, tier="opportunity")["count"] == 0
    assert events.list_events(days=2, event_type="put")["count"] == 1

    with pytest.raises(ValueError):
        events.list_events(days=2, tier="bad")
