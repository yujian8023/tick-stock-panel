"""安全加固回归: 反代 IP 解析、跨站写判定、首次设密门禁、CORS 默认值。

背景见 docs/upstream-review-2026-12.md 一、P0。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api import auth as auth_api
from app.config import Settings


def _request(
    *,
    method: str = "POST",
    path: str = "/api/auth/setup",
    headers: dict[str, str] | None = None,
    client: tuple[str, int] = ("127.0.0.1", 50000),
) -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [
            (k.lower().encode("latin-1"), v.encode("latin-1"))
            for k, v in (headers or {}).items()
        ],
        "client": client,
        "query_string": b"",
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


# ── 1. 反代 IP 解析: 从右向左, 不采信最左伪造值 ──────────────────────────


def test_xff_spoofed_leftmost_is_ignored() -> None:
    req = _request(headers={"x-forwarded-for": "127.0.0.1, 203.0.113.9"})
    assert auth_api._client_ip(req) == "203.0.113.9"


def test_xff_all_internal_prefers_non_loopback() -> None:
    req = _request(headers={"x-forwarded-for": "127.0.0.1, 192.168.1.7"})
    assert auth_api._client_ip(req) == "192.168.1.7"


def test_xff_all_loopback_returns_last_hop() -> None:
    req = _request(headers={"x-forwarded-for": "127.0.0.1, ::1"})
    assert auth_api._client_ip(req) == "::1"


def test_xff_ignored_when_direct_peer_is_public() -> None:
    req = _request(
        headers={"x-forwarded-for": "127.0.0.1"},
        client=("203.0.113.5", 50000),
    )
    assert auth_api._client_ip(req) == "203.0.113.5"


def test_xff_with_port_and_ipv6_mapped() -> None:
    assert auth_api.is_loopback("::ffff:127.0.0.1") is True
    req = _request(headers={"x-forwarded-for": "127.0.0.1:1234, [::1]:5678"})
    assert auth_api._client_ip(req) == "[::1]:5678"


# ── 2. 内网判定: RFC1918 精确到 /12, 不再用 172.* 前缀 ───────────────────


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("10.1.2.3", True),
        ("172.16.0.1", True),
        ("172.31.255.254", True),
        ("172.32.0.1", False),
        ("192.168.3.4", True),
        ("fc00::1", True),
        ("2001:db8::1", False),
        ("not-an-ip", False),
        ("localhost", True),
    ],
)
def test_is_local_network(host: str, expected: bool) -> None:
    assert auth_api._is_local_network(host) is expected


# ── 3. 首次设密: 只允许本机回环 ─────────────────────────────────────────


@pytest.fixture()
def setup_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(auth_api.auth, "is_configured", lambda: False)
    monkeypatch.setattr(auth_api, "_container_gateway", lambda: "172.17.0.1")
    written: list[str] = []
    monkeypatch.setattr(auth_api.auth, "set_password", lambda pw: written.append(pw))
    return written


def test_setup_rejects_lan_client(setup_env) -> None:
    req = _request(client=("192.168.1.20", 50000))
    with pytest.raises(HTTPException) as exc:
        auth_api.setup_password(auth_api.PasswordIn(password="secret123"), req)
    assert exc.value.status_code == 403
    assert setup_env == []


def test_setup_allows_docker_gateway(setup_env) -> None:
    # docker 端口只发布在 127.0.0.1 时, 宿主机访问容器 peer 为网桥网关
    req = _request(client=("172.17.0.1", 50000))
    out = auth_api.setup_password(auth_api.PasswordIn(password="secret123"), req)
    assert out == {"ok": True, "configured": True}
    assert setup_env == ["secret123"]


def test_setup_rejects_spoofed_loopback_behind_proxy(setup_env) -> None:
    # 隧道/反代会把真实客户端追加在右侧; 左侧的 127.0.0.1 是伪造
    req = _request(headers={"x-forwarded-for": "127.0.0.1, 203.0.113.9"})
    with pytest.raises(HTTPException) as exc:
        auth_api.setup_password(auth_api.PasswordIn(password="secret123"), req)
    assert exc.value.status_code == 403


def test_setup_allows_loopback(setup_env) -> None:
    req = _request(client=("127.0.0.1", 50000))
    out = auth_api.setup_password(auth_api.PasswordIn(password="secret123"), req)
    assert out == {"ok": True, "configured": True}
    assert setup_env == ["secret123"]


# ── 4. 跨站写判定 ───────────────────────────────────────────────────────


def test_cross_origin_origin_header() -> None:
    evil = _request(headers={"origin": "https://evil.example", "host": "beta.lazhuzai.com"})
    same = _request(headers={"origin": "https://beta.lazhuzai.com", "host": "beta.lazhuzai.com"})
    assert auth_api.is_cross_origin_request(evil) is True
    assert auth_api.is_cross_origin_request(same) is False


def test_cross_origin_sec_fetch_site() -> None:
    req = _request(headers={"sec-fetch-site": "cross-site", "host": "beta.lazhuzai.com"})
    assert auth_api.is_cross_origin_request(req) is True


def test_cross_origin_allows_configured_origin() -> None:
    req = _request(headers={"origin": "http://localhost:5173", "host": "127.0.0.1:3018"})
    assert auth_api.is_cross_origin_request(req) is True
    assert auth_api.is_cross_origin_request(req, ("http://localhost:5173",)) is False


def test_cross_origin_plain_curl_request_not_flagged() -> None:
    req = _request(headers={"host": "beta.lazhuzai.com"})
    assert auth_api.is_cross_origin_request(req) is False


# ── 5. CORS 默认不再通配 ────────────────────────────────────────────────


def test_cors_allow_origins_defaults_to_empty() -> None:
    assert Settings.model_fields["cors_allow_origins"].default == ""
