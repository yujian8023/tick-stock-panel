"""AI 多模型配置: 模型库 + 当前启用模型。

存储仍在 `data/user_data/secrets.json` (0600), 只新增两个键:

    "ai_profiles": [ {"id","name","ai_provider","ai_base_url","ai_api_key", ...} ],
    "ai_active_profile_id": "p_xxx"

运行时语义: 有启用模型时, `secrets_store` 的 AI 读取优先返回该模型的值; 没有启用
模型 (老库 / 首次使用) 时回落到原来的单套配置 —— 因此所有既有调用点
(`current_ai_model()`、`get_ai_key()` 等) 无需改动就能跟着切换。

`user_agent` 与 `round_checkpoint` 是运行行为而非模型属性, 仍保存在全局配置里。
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime

from app import secrets_store

logger = logging.getLogger(__name__)

MAX_PROFILES = 20
PROVIDERS = {"openai_compat", "openai", "codex_cli"}
_NAME_MAX = 40

# profile 内与运行时同名的字段
_FIELDS = (
    "ai_provider", "ai_base_url", "ai_api_key", "ai_model",
    "ai_reasoning_effort", "ai_codex_model", "ai_codex_command",
    "ai_codex_reasoning_effort", "ai_max_output_tokens", "ai_context_window",
)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _new_id() -> str:
    return f"p_{uuid.uuid4().hex[:10]}"


def _clean_name(name: str) -> str:
    value = re.sub(r"\s+", " ", str(name or "")).strip()
    return value[:_NAME_MAX]


def _profiles(data: dict) -> list[dict]:
    raw = data.get("ai_profiles")
    if not isinstance(raw, list):
        return []
    out = [p for p in raw if isinstance(p, dict) and p.get("id")]
    return out


def load_all() -> tuple[list[dict], str | None]:
    """返回 (profiles, active_id); active_id 指向不存在的 profile 时返回 None。"""
    data = secrets_store.load()
    profiles = _profiles(data)
    active = data.get("ai_active_profile_id") or None
    if active and not any(p.get("id") == active for p in profiles):
        active = None
    return profiles, active


def active_profile() -> dict | None:
    profiles, active = load_all()
    if not active:
        return None
    for p in profiles:
        if p.get("id") == active:
            return p
    return None


def _save(profiles: list[dict], active: str | None) -> None:
    secrets_store.save({"ai_profiles": profiles, "ai_active_profile_id": active or ""})


def mask_key(key: str | None) -> str:
    return secrets_store.mask(key or "")


def public(profile: dict, active_id: str | None) -> dict:
    provider = str(profile.get("ai_provider") or "openai_compat")
    is_codex = provider == "codex_cli"
    key = str(profile.get("ai_api_key") or "")
    return {
        "id": profile["id"],
        "name": str(profile.get("name") or "未命名模型"),
        "provider": provider,
        "base_url": str(profile.get("ai_base_url") or ""),
        "model": str(profile.get("ai_codex_model") or "") if is_codex else str(profile.get("ai_model") or ""),
        "api_key_masked": mask_key(key),
        "has_key": bool(key),
        "reasoning_effort": str(profile.get("ai_reasoning_effort") or "high"),
        "codex_model": str(profile.get("ai_codex_model") or ""),
        "codex_command": str(profile.get("ai_codex_command") or "codex"),
        "codex_reasoning_effort": str(profile.get("ai_codex_reasoning_effort") or ""),
        "max_output_tokens": profile.get("ai_max_output_tokens"),
        "context_window": profile.get("ai_context_window"),
        "active": profile["id"] == active_id,
        "updated_at": profile.get("updated_at"),
    }


def ensure_legacy_profile() -> bool:
    """老库首次进入模型库时, 把现有单套配置迁成「默认模型」。幂等。"""
    profiles, _active = load_all()
    if profiles:
        return False
    data = secrets_store.load()
    legacy_key = str(data.get("ai_api_key") or "")
    legacy_model = str(data.get("ai_model") or "")
    legacy_url = str(data.get("ai_base_url") or "")
    legacy_provider = str(data.get("ai_provider") or "")
    if not (legacy_key or legacy_model or legacy_url):
        return False
    profile = {
        "id": _new_id(),
        "name": "默认模型",
        "ai_provider": legacy_provider or "openai_compat",
        "ai_base_url": legacy_url,
        "ai_api_key": legacy_key,
        "ai_model": legacy_model,
        "ai_reasoning_effort": str(data.get("ai_reasoning_effort") or "high"),
        "ai_codex_model": str(data.get("ai_codex_model") or ""),
        "ai_codex_command": str(data.get("ai_codex_command") or "codex"),
        "ai_codex_reasoning_effort": str(data.get("ai_codex_reasoning_effort") or ""),
        "ai_max_output_tokens": data.get("ai_max_output_tokens"),
        "ai_context_window": data.get("ai_context_window"),
        "created_at": _now(),
        "updated_at": _now(),
    }
    _save([profile], profile["id"])
    logger.info("AI 模型库: 已将现有配置迁移为默认模型 %s", profile["id"])
    return True


def list_public() -> dict:
    migrated = ensure_legacy_profile()
    profiles, active = load_all()
    active = active or ""
    return {
        "profiles": [public(p, active) for p in profiles],
        "active_id": active,
        "migrated_legacy": migrated,
        "max_profiles": MAX_PROFILES,
    }


def _codex_command(raw: str, fallback: str = "codex") -> str:
    from app.services.ai_provider import normalize_codex_command

    return normalize_codex_command(raw or fallback)


def _normalize_fields(data: dict, current: dict | None = None) -> dict:
    provider = str(data.get("provider") or "openai_compat").strip()
    if provider not in PROVIDERS:
        raise ValueError(f"不支持的 provider: {provider}")
    base_url = str(data.get("base_url") or "").strip()
    model = str(data.get("model") or "").strip()
    fields: dict = {"ai_provider": provider}
    if provider == "codex_cli":
        fields["ai_codex_model"] = model
        fields["ai_codex_command"] = _codex_command(
            str(data.get("codex_command") or ""), str((current or {}).get("ai_codex_command") or "codex")
        )
        fields["ai_codex_reasoning_effort"] = str(data.get("codex_reasoning_effort") or "").strip()
        fields["ai_model"] = ""
        fields["ai_base_url"] = ""
    else:
        if not base_url:
            raise ValueError("API 地址不能为空")
        if not model:
            raise ValueError("模型不能为空")
        from app.services.ai_provider import normalize_openai_base_url

        fields["ai_base_url"] = normalize_openai_base_url(base_url)
        fields["ai_model"] = model
        fields["ai_reasoning_effort"] = str(data.get("reasoning_effort") or "high").strip()
        fields["ai_codex_model"] = ""
        fields["ai_codex_command"] = "codex"
        fields["ai_codex_reasoning_effort"] = ""
    max_out = data.get("max_output_tokens")
    context = data.get("context_window")
    if max_out is not None:
        if not isinstance(max_out, int) or isinstance(max_out, bool) or max_out <= 0:
            raise ValueError("输出上限必须为正整数")
        fields["ai_max_output_tokens"] = max_out
    if context is not None:
        if not isinstance(context, int) or isinstance(context, bool) or context <= 0:
            raise ValueError("上下文窗口必须为正整数")
        fields["ai_context_window"] = context
    return fields


def create(data: dict, *, activate: bool = False) -> dict:
    name = _clean_name(data.get("name") or "")
    if not name:
        raise ValueError("模型名称不能为空")
    fields = _normalize_fields(data)
    api_key = str(data.get("api_key") or "").strip()
    if fields["ai_provider"] != "codex_cli" and not api_key:
        raise ValueError("API Key 不能为空")
    fields["ai_api_key"] = api_key

    profiles, active = load_all()
    if len(profiles) >= MAX_PROFILES:
        raise ValueError(f"最多保存 {MAX_PROFILES} 个模型")
    profile = {
        "id": _new_id(), "name": name, **fields,
        "created_at": _now(), "updated_at": _now(),
    }
    profiles.append(profile)
    if activate or not active:
        active = profile["id"]
    _save(profiles, active)
    return {"profile": public(profile, active), "active_id": active or ""}


def update(pid: str, data: dict, *, api_key: str | None = None) -> dict:
    profiles, active = load_all()
    index = next((i for i, p in enumerate(profiles) if p.get("id") == pid), None)
    if index is None:
        raise KeyError(pid)
    name = _clean_name(data.get("name") or "") or str(profiles[index].get("name") or "未命名模型")
    current = profiles[index]
    fields = _normalize_fields(data, current)
    # api_key=None / "" 表示沿用原 Key; codex 模式清空
    if fields["ai_provider"] == "codex_cli":
        fields["ai_api_key"] = ""
    elif api_key is None or api_key == "":
        fields["ai_api_key"] = str(current.get("ai_api_key") or "")
    else:
        fields["ai_api_key"] = api_key.strip()
    if fields["ai_provider"] != "codex_cli" and not fields["ai_api_key"]:
        raise ValueError("API Key 不能为空")
    updated = {**current, **fields, "name": name, "updated_at": _now()}
    profiles[index] = updated
    _save(profiles, active)
    return {"profile": public(updated, active), "active_id": active or ""}


def delete(pid: str) -> dict:
    profiles, active = load_all()
    remaining = [p for p in profiles if p.get("id") != pid]
    if len(remaining) == len(profiles):
        raise KeyError(pid)
    if active == pid:
        # 删掉启用中的模型: 顺位启用最近更新的一个, 没有就回落老配置
        remaining.sort(key=lambda p: str(p.get("updated_at") or ""), reverse=True)
        active = remaining[0]["id"] if remaining else None
    _save(remaining, active)
    return {"active_id": active or "", "deleted": pid}


def activate(pid: str) -> dict:
    profiles, _active = load_all()
    target = next((p for p in profiles if p.get("id") == pid), None)
    if target is None:
        raise KeyError(pid)
    _save(profiles, pid)
    return {"active_id": pid, "profile": public(target, pid)}


def clear_all() -> None:
    """清空 AI 配置时一并清掉模型库, 避免启用模型继续盖住空配置。"""
    secrets_store.clear("ai_profiles", "ai_active_profile_id")
