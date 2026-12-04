"""AI 多模型: 存储、切换、迁移与运行时读取优先级。"""
from __future__ import annotations

import copy

import pytest

from app import secrets_store
from app.services import ai_profiles

LEGACY = {
    "ai_provider": "openai_compat",
    "ai_base_url": "https://api.legacy.com/v1",
    "ai_api_key": "sk-legacy",
    "ai_model": "legacy-model",
    "ai_reasoning_effort": "high",
    "ai_user_agent": "legacy-ua",
}


@pytest.fixture()
def store(monkeypatch):
    """内存版 secrets.json, 保留 None 被过滤的语义。"""
    data: dict = {}

    def load():
        return copy.deepcopy(data)

    def save(updates):
        for k, v in updates.items():
            if v is not None:
                data[k] = copy.deepcopy(v)

    def clear(*keys):
        for k in keys:
            data.pop(k, None)

    monkeypatch.setattr(secrets_store, "load", load)
    monkeypatch.setattr(secrets_store, "save", save)
    monkeypatch.setattr(secrets_store, "clear", clear)
    return data


def _mk(name="模型A", key="sk-a", model="gpt-4o-mini", activate=False):
    return ai_profiles.create(
        {
            "name": name,
            "provider": "openai_compat",
            "base_url": "https://api.a.com/v1",
            "api_key": key,
            "model": model,
            "reasoning_effort": "high",
        },
        activate=activate,
    )


def test_create_first_profile_becomes_active_and_key_masked(store):
    out = _mk()
    assert out["active_id"] == out["profile"]["id"]
    assert out["profile"]["active"] is True
    assert "sk-a" not in out["profile"]["api_key_masked"]
    assert store["ai_active_profile_id"] == out["profile"]["id"]


def test_create_second_profile_keeps_current_active(store):
    first = _mk()
    second = _mk("模型B", "sk-b", "deepseek-chat")
    assert second["active_id"] == first["profile"]["id"]
    assert ai_profiles.active_profile()["name"] == "模型A"


def test_activate_switches_immediately(store):
    first = _mk()
    second = _mk("模型B", "sk-b", "deepseek-chat")
    ai_profiles.activate(second["profile"]["id"])
    assert ai_profiles.active_profile()["id"] == second["profile"]["id"]
    # 运行时读取跟着切
    assert secrets_store.get_ai_key() == "sk-b"
    assert secrets_store.get_ai_config("ai_base_url") == "https://api.a.com/v1"
    assert secrets_store.get_ai_config("ai_model") == "deepseek-chat"
    assert first["profile"]["id"] != second["profile"]["id"]


def test_runtime_prefers_profile_and_does_not_mix_legacy(store):
    store.update(copy.deepcopy(LEGACY))
    _mk(activate=True)
    assert secrets_store.get_ai_key() == "sk-a"
    # profile 没有的字段回落到旧配置(如 user_agent), 但 profile 自己的字段不被旧值污染
    assert secrets_store.get_ai_config("ai_user_agent") == "legacy-ua"

    # 把 profile 的模型清空: 应返回空而不是旧模型, 避免混模型
    profiles, active = ai_profiles.load_all()
    profiles[0]["ai_model"] = ""
    store["ai_profiles"] = profiles
    assert secrets_store.get_ai_config("ai_model") == ""


def test_no_active_profile_falls_back_to_legacy(store):
    store.update(copy.deepcopy(LEGACY))
    assert secrets_store.get_ai_key() == "sk-legacy"
    assert secrets_store.get_ai_config("ai_model") == "legacy-model"


def test_migrate_legacy_once(store):
    store.update(copy.deepcopy(LEGACY))
    first = ai_profiles.list_public()
    assert first["migrated_legacy"] is True
    assert len(first["profiles"]) == 1
    assert first["profiles"][0]["active"] is True
    assert first["profiles"][0]["base_url"] == "https://api.legacy.com/v1"

    again = ai_profiles.list_public()
    assert again["migrated_legacy"] is False
    assert len(again["profiles"]) == 1


def test_migrate_skipped_when_no_legacy(store):
    out = ai_profiles.list_public()
    assert out == {"profiles": [], "active_id": "", "migrated_legacy": False, "max_profiles": 20}


def test_update_blank_key_keeps_old_key(store):
    created = _mk()
    pid = created["profile"]["id"]
    ai_profiles.update(
        pid,
        {
            "name": "模型A2",
            "provider": "openai_compat",
            "base_url": "https://api.a.com/v1",
            "model": "gpt-4.1",
            "reasoning_effort": "medium",
        },
        api_key="",
    )
    profile = ai_profiles.active_profile()
    assert profile["name"] == "模型A2"
    assert profile["ai_model"] == "gpt-4.1"
    assert profile["ai_api_key"] == "sk-a"


def test_update_new_key_replaces_old(store):
    pid = _mk()["profile"]["id"]
    ai_profiles.update(
        pid,
        {"name": "模型A", "provider": "openai_compat", "base_url": "https://api.a.com/v1", "model": "m"},
        api_key="sk-new",
    )
    assert ai_profiles.active_profile()["ai_api_key"] == "sk-new"


def test_delete_active_promotes_most_recent(store):
    first = _mk("A")["profile"]["id"]
    second = _mk("B", "sk-b", "m-b")["profile"]["id"]
    ai_profiles.activate(second)
    out = ai_profiles.delete(second)
    assert out["active_id"] == first
    assert ai_profiles.active_profile()["id"] == first


def test_delete_last_profile_falls_back_to_legacy(store):
    store.update(copy.deepcopy(LEGACY))
    pid = _mk(activate=True)["profile"]["id"]
    ai_profiles.delete(pid)
    assert ai_profiles.active_profile() is None
    assert secrets_store.get_ai_key() == "sk-legacy"


def test_delete_unknown_raises(store):
    with pytest.raises(KeyError):
        ai_profiles.delete("p_missing")


def test_validation_errors(store):
    base = {"name": "x", "provider": "openai_compat", "base_url": "https://a.com/v1", "model": "m", "api_key": "k"}
    with pytest.raises(ValueError):
        ai_profiles.create({**base, "name": "  "})
    with pytest.raises(ValueError):
        ai_profiles.create({**base, "provider": "unknown"})
    with pytest.raises(ValueError):
        ai_profiles.create({**base, "base_url": ""})
    with pytest.raises(ValueError):
        ai_profiles.create({**base, "model": ""})
    with pytest.raises(ValueError):
        ai_profiles.create({**base, "api_key": ""})
    with pytest.raises(ValueError):
        ai_profiles.create({**base, "max_output_tokens": 0})
    # codex 不需要 key 和地址
    out = ai_profiles.create({"name": "codex", "provider": "codex_cli", "model": "gpt-5-codex"})
    assert out["profile"]["provider"] == "codex_cli"


def test_limit_max_profiles(store):
    for i in range(ai_profiles.MAX_PROFILES):
        _mk(f"m{i}", f"sk-{i}", f"model-{i}")
    with pytest.raises(ValueError):
        _mk("overflow", "sk-x", "model-x")


def test_clear_all_resets(store):
    _mk()
    ai_profiles.clear_all()
    assert ai_profiles.load_all() == ([], None)


def test_dangling_active_id_is_ignored(store):
    _mk()
    store["ai_active_profile_id"] = "p_gone"
    assert ai_profiles.active_profile() is None
    assert ai_profiles.load_all()[1] is None


def test_profile_without_numeric_field_uses_default_not_legacy(store):
    store.update(copy.deepcopy(LEGACY))
    store["ai_max_output_tokens"] = 4096
    _mk(activate=True)  # 新建时未设置输出上限
    assert secrets_store.get_ai_config_int("ai_max_output_tokens", 16384) == 16384


def test_update_cannot_leave_compat_profile_without_key(store):
    codex = ai_profiles.create({"name": "c", "provider": "codex_cli", "model": "gpt-5-codex"})
    with pytest.raises(ValueError):
        ai_profiles.update(
            codex["profile"]["id"],
            {"name": "c", "provider": "openai_compat", "base_url": "https://a.com/v1", "model": "m"},
            api_key="",
        )
