"""P0-1.4 权限矩阵自查的回归测试。

覆盖三处结论:
1. API Token 对高危管理/写接口默认拒绝 (required_scope 返回 None);
2. 扩展数据配置读取对非管理员/Token 脱敏;
3. 端点测速接口拒绝内网/保留地址 (SSRF), 且手动刷新全市场行情有节流。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import ext_data as ext_api
from app.api import intraday as intraday_api
from app.api import settings as settings_api
from app.services.api_gateway import required_scope


# ── 1. Token 默认拒绝 ──────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/api/admin/users"),
        ("PATCH", "/api/admin/users/1"),
        ("POST", "/api/data-sources"),
        ("DELETE", "/api/data-sources/custom_x"),
        ("PUT", "/api/settings/preferences"),
        ("POST", "/api/api-tokens"),
        ("DELETE", "/api/ext-data/ext_hy_em"),
        ("POST", "/api/kline/sync"),
        ("POST", "/api/switch_endpoint"),
        ("POST", "/api/settings/test_endpoint"),
    ],
)
def test_token_cannot_reach_admin_or_unlisted_writes(method: str, path: str):
    """未列入开放规则表的写接口, Token 一律拿不到 scope = 403。"""
    assert required_scope(method, path) is None


def test_token_ext_writes_still_scoped():
    """开放面内仍按最小 scope 授权, 且 api-key 管理子路径永不对外开放。"""
    assert required_scope("POST", "/api/ext-data/ext_hy_em/ingest") == "write:ext"
    assert required_scope("GET", "/api/ext-data") == "read:ext"
    assert required_scope("GET", "/api/ext-data/ext_hy_em/api-key") is None


# ── 2. 扩展配置脱敏 ────────────────────────────────────────────────────────

def _pull() -> dict:
    return {
        "url": "https://push2.eastmoney.com/api/qt/clist/get?fields=f12,f14&token=secret",
        "method": "GET",
        "headers": {"Authorization": "Bearer real-key", "User-Agent": "Mozilla/5.0"},
        "body": '{"key": "real-key"}',
        "auth": {"type": "bearer", "token": "real-key"},
        "response_path": "data.diff",
        "schedule_minutes": 60,
        "enabled": True,
    }


def test_mask_pull_config_hides_credentials():
    masked = ext_api._mask_pull_config(_pull())

    assert masked["headers"] == {"Authorization": "***", "User-Agent": "***"}
    assert masked["body"] == "***"
    assert masked["auth"] == "***"
    assert "token=secret" not in masked["url"]
    assert masked["url"].startswith("https://push2.eastmoney.com/api/qt/clist/get?***")
    # 非敏感字段保留, 供前端展示与调度判断
    assert masked["schedule_minutes"] == 60
    assert masked["response_path"] == "data.diff"


def test_mask_keeps_empty_fields_empty():
    masked = ext_api._mask_pull_config({"url": "https://a.com/x", "headers": {}, "body": None, "auth": None})
    assert masked["headers"] == {}
    assert masked["body"] is None
    assert masked["auth"] is None
    assert masked["url"] == "https://a.com/x"


def _req(authorization: str = "", user=None) -> SimpleNamespace:
    return SimpleNamespace(
        headers={"authorization": authorization} if authorization else {},
        state=SimpleNamespace(user=user),
    )


def test_viewer_is_admin_rules():
    admin = {"id": 1, "role": "admin"}
    free = {"id": 2, "role": "free"}

    assert ext_api._viewer_is_admin(_req(user=admin)) is True
    assert ext_api._viewer_is_admin(_req(user=free)) is False
    # 单用户密码模式: 无会话用户 = 面板主人
    assert ext_api._viewer_is_admin(_req()) is True
    # Bearer 通道永远按非管理员处理, 即使同时带了会话
    assert ext_api._viewer_is_admin(_req("Bearer abc", user=admin)) is False


# ── 3. 端点测速 SSRF 防护 ──────────────────────────────────────────────────

def _resolver(ip: str):
    def _r(host: str, port: int) -> list[str]:
        return [ip]

    return _r


@pytest.mark.parametrize(
    "url,ip",
    [
        ("http://127.0.0.1:3018", "127.0.0.1"),
        ("http://localhost:3018", "127.0.0.1"),
        ("http://169.254.169.254/latest/meta-data", "169.254.169.254"),
        ("http://10.0.0.5:3000", "10.0.0.5"),
        ("http://172.17.0.1:3018", "172.17.0.1"),
        ("http://192.168.1.10", "192.168.1.10"),
        ("http://[::1]:3018", "::1"),
        ("http://100.64.0.1", "100.64.0.1"),
    ],
)
def test_endpoint_url_rejects_internal_targets(url: str, ip: str):
    with pytest.raises(HTTPException) as exc:
        settings_api.assert_safe_endpoint_url(url, resolver=_resolver(ip))
    assert exc.value.status_code == 400


def test_endpoint_url_rejects_non_http_scheme():
    for bad in ("file:///etc/passwd", "ftp://example.com", "javascript:alert(1)", "//example.com"):
        with pytest.raises(HTTPException):
            settings_api.assert_safe_endpoint_url(bad, resolver=_resolver("93.184.216.34"))


def test_endpoint_url_allows_public_target():
    ok = settings_api.assert_safe_endpoint_url(
        "https://api.tickflow.org/", resolver=_resolver("93.184.216.34")
    )
    assert ok == "https://api.tickflow.org/"


# ── 4. 行情手动刷新节流 ────────────────────────────────────────────────────

class _FakeQS:
    def __init__(self) -> None:
        self.calls = 0

    def refresh(self) -> dict:
        self.calls += 1
        return {"status": "ok", "calls": self.calls}


def _refresh_req(qs: _FakeQS) -> SimpleNamespace:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(quote_service=qs)))


def test_intraday_refresh_is_throttled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(intraday_api, "_LAST_REFRESH_TS", 0.0)
    qs = _FakeQS()
    req = _refresh_req(qs)

    first = intraday_api.refresh_quotes(req)
    assert first["status"] == "ok"
    with pytest.raises(HTTPException) as exc:
        intraday_api.refresh_quotes(req)
    assert exc.value.status_code == 429
    assert qs.calls == 1
