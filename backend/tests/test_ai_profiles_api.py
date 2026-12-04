"""AI 模型库 HTTP 层: 路由接线、参数校验与旧入口写回。"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app import secrets_store
from app.api import settings as settings_api
from app.config import settings
from app.services import ai_profiles, user_store


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(secrets_store, "_cache", None)
    monkeypatch.setattr(secrets_store, "_cache_sig", None)

    app = FastAPI()
    app.include_router(settings_api.router)

    @app.middleware("http")
    async def inject_user(request: Request, call_next):
        request.state.user = {"id": "u_admin", "role": user_store.ROLE_ADMIN, "email": "a@b.c"}
        return await call_next(request)

    return TestClient(app)


def _create(client, name="模型A", key="sk-a", model="m-a", activate=True):
    r = client.post("/api/settings/ai/profiles", json={
        "name": name,
        "provider": "openai_compat",
        "base_url": "https://api.a.com/v1",
        "api_key": key,
        "model": model,
        "activate": activate,
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_crud_and_switch_over_http(client):
    assert client.get("/api/settings/ai/profiles").json()["profiles"] == []
    a = _create(client)
    b = _create(client, "模型B", "sk-b", "m-b", activate=False)
    assert a["active_id"] == a["profile"]["id"]
    assert b["active_id"] == a["profile"]["id"]

    r = client.post(f"/api/settings/ai/profiles/{b['profile']['id']}/activate")
    assert r.status_code == 200
    assert ai_profiles.active_profile()["name"] == "模型B"

    # 列表脱敏, 不含明文 Key
    body = client.get("/api/settings/ai/profiles").json()
    assert body["active_id"] == b["profile"]["id"]
    assert "sk-b" not in str(body)

    # 编辑: 留空 Key 沿用
    r = client.put(f"/api/settings/ai/profiles/{b['profile']['id']}", json={
        "name": "模型B2", "provider": "openai_compat",
        "base_url": "https://api.a.com/v1", "model": "m-b2", "api_key": "",
    })
    assert r.status_code == 200, r.text
    assert ai_profiles.active_profile()["name"] == "模型B2"
    assert ai_profiles.active_profile()["ai_api_key"] == "sk-b"

    # 删除启用项 → 顺位启用另一个
    r = client.delete(f"/api/settings/ai/profiles/{b['profile']['id']}")
    assert r.status_code == 200
    assert r.json()["active_id"] == a["profile"]["id"]


def test_validation_and_missing_profile(client):
    r = client.post("/api/settings/ai/profiles", json={"name": "", "provider": "openai_compat"})
    assert r.status_code == 400
    r = client.post("/api/settings/ai/profiles", json={
        "name": "x", "provider": "nope", "base_url": "https://a.com/v1", "model": "m", "api_key": "k",
    })
    assert r.status_code == 400
    assert client.put("/api/settings/ai/profiles/p_missing", json={
        "name": "x", "provider": "openai_compat", "base_url": "https://a.com/v1", "model": "m",
    }).status_code == 404
    assert client.post("/api/settings/ai/profiles/p_missing/activate").status_code == 404
    assert client.delete("/api/settings/ai/profiles/p_missing").status_code == 404


def test_legacy_save_writes_back_to_active_profile(client):
    created = _create(client)
    pid = created["profile"]["id"]
    r = client.post("/api/settings/ai", json={
        "provider": "openai_compat",
        "base_url": "https://api.new.com/v1",
        "model": "m-new",
        "reasoning_effort": "medium",
        "user_agent": "ua-x",
    })
    assert r.status_code == 200, r.text
    prof = ai_profiles.active_profile()
    assert prof["id"] == pid
    assert prof["ai_base_url"] == "https://api.new.com/v1"
    assert prof["ai_model"] == "m-new"
    assert prof["ai_api_key"] == "sk-a"          # 未传 key, 保留
    assert secrets_store.get_ai_config("ai_user_agent") == "ua-x"  # 全局项


def test_clear_removes_profiles(client):
    _create(client)
    assert client.delete("/api/settings/ai").status_code == 200
    assert ai_profiles.load_all() == ([], None)
