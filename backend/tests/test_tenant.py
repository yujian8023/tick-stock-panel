"""租户隔离测试: 用户私有数据按 user_id 分区, 互不可见。

覆盖: tenant 上下文切换、JSON 报告隔离、偏好设置隔离。
（watchlist/监控规则的隔离依赖 polars 等重型依赖, 由容器内运行验证）
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import tenant
from app.services.json_report_store import JsonReportStore
from app.services import preferences


def _reset():
    tenant.set_current_user(None)


def test_no_tenant_uses_global_dir():
    _reset()
    base = tenant.priv_base()
    assert base.name == "user_data"
    assert tenant.user_priv_dir() is None
    assert tenant.is_tenant() is False


def test_tenant_dir_scoped_by_user():
    _reset()
    tenant.set_current_user(42)
    d = tenant.user_priv_dir()
    assert d is not None and d.name == "42"
    assert tenant.is_tenant() is True
    # 切换用户目录不同
    tenant.set_current_user(99)
    d2 = tenant.user_priv_dir()
    assert d2 is not None and d2.name == "99"
    assert d != d2
    _reset()


def test_json_report_store_isolated():
    _reset()
    # 用户 A 写入报告
    tenant.set_current_user(7)
    store_a = JsonReportStore("tenant_test_reports.json", 20, id_prefix="t")
    store_a.save_report({"symbol": "AAA", "uid": 7})
    pa = tenant.priv_base() / "tenant_test_reports.json"
    assert pa.exists()
    # 用户 B 看不到 A 的报告
    tenant.set_current_user(8)
    store_b = JsonReportStore("tenant_test_reports.json", 20, id_prefix="t")
    assert store_b.list_reports() == []
    pb = tenant.priv_base() / "tenant_test_reports.json"
    assert pb != pa and not pb.exists()
    # 全局模式也看不到（各用户数据落各自目录）
    _reset()
    store_g = JsonReportStore("tenant_test_reports.json", 20, id_prefix="t")
    assert store_g.list_reports() == []
    # 清理测试文件
    for u in (7, 8):
        tenant.set_current_user(u)
        p = tenant.priv_base() / "tenant_test_reports.json"
        if p.exists():
            p.unlink()
    _reset()


def test_preferences_isolated():
    _reset()
    tenant.set_current_user(7)
    preferences.save({"theme": "dark", "uid": 7})
    p7 = tenant.priv_base() / "preferences.json"
    assert p7.exists()
    tenant.set_current_user(8)
    p8 = tenant.priv_base() / "preferences.json"
    assert not p8.exists()
    prefs = preferences.load()
    assert prefs.get("uid", None) != 7
    # 清理
    for u in (7, 8):
        tenant.set_current_user(u)
        p = tenant.priv_base() / "preferences.json"
        if p.exists():
            p.unlink()
    _reset()
