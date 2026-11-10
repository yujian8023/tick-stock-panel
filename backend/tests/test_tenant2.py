"""租户隔离测试（第二批）: 提醒记录 按用户隔离。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings
from app.services import tenant
from app.services import alert_store


def test_alerts_isolated():
    tenant.set_current_user(None)
    p = tenant.priv_base() / "alerts.jsonl"
    if p.exists():
        p.unlink()
    # 用户 A 追加提醒
    tenant.set_current_user(7)
    alert_store.append(settings.data_dir, {"ts": 1, "kind": "price", "symbol": "AAA"})
    pa = tenant.priv_base() / "alerts.jsonl"
    assert pa.exists()
    # 用户 B 看不到
    tenant.set_current_user(8)
    assert not (tenant.priv_base() / "alerts.jsonl").exists()
    assert alert_store.list_recent(settings.data_dir, 10) == []
    # 清理
    for u in (7, 8):
        tenant.set_current_user(u)
        f = tenant.priv_base() / "alerts.jsonl"
        if f.exists():
            f.unlink()
    tenant.set_current_user(None)
