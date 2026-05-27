"""Public local LLM settings storage."""

from __future__ import annotations

import json
import os
import re
import uuid
from copy import deepcopy

from prismura.data import get_data_dir

DEFAULT_SETTINGS = {
    "agent_id": "",
    "default_provider": "",
    "custom_providers": [],
    "custom_data_sources": [],
}

SUPPORTED_PROVIDER_KINDS = {"anthropic", "openai"}
SUPPORTED_API_TYPES = {
    "anthropic-messages",
    "openai-completions",
    "openai-responses",
}


def get_settings_path():
    return get_data_dir() / "settings.json"


def load_settings():
    path = get_settings_path()
    if not path.exists():
        return deepcopy(DEFAULT_SETTINGS)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return deepcopy(DEFAULT_SETTINGS)
    return _normalize_settings(raw)


def save_settings(data, preserve_existing_keys=False):
    existing = load_settings() if preserve_existing_keys else {}
    merged = {**existing, **(data or {})}
    normalized = _normalize_settings(merged)
    path = get_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return normalized


def get_default_provider(scene_name=""):
    settings = load_settings()
    provider_id = str(settings.get("default_provider", "")).strip()
    return provider_id or None


def _normalize_settings(raw):
    normalized = deepcopy(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        return normalized
    normalized["agent_id"] = str(raw.get("agent_id") or "").strip() or str(uuid.uuid4())
    normalized["default_provider"] = str(raw.get("default_provider") or "").strip()
    normalized["custom_data_sources"] = _normalize_custom_data_sources(
        raw.get("custom_data_sources", [])
    )
    providers = []
    seen_ids = set()
    for item in raw.get("custom_providers", []):
        provider = _normalize_custom_provider(item, seen_ids)
        if provider:
            providers.append(provider)
            seen_ids.add(provider["id"])
    normalized["custom_providers"] = providers
    return normalized


def _normalize_custom_data_sources(raw_sources):
    if not isinstance(raw_sources, list):
        return []
    sources = []
    for item in raw_sources:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        path = str(item.get("path", "")).strip()
        if name and path:
            sources.append({"name": name, "path": path})
    return sources


def _normalize_custom_provider(raw, seen_ids):
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name", "")).strip()
    base_url = str(raw.get("base_url", "")).strip()
    model_id = str(raw.get("model_id", "")).strip()
    api_key = str(raw.get("api_key", "")).strip()
    if not name or not base_url or not model_id or not api_key:
        return None

    provider_kind = str(raw.get("provider", "openai")).strip().lower()
    if provider_kind not in SUPPORTED_PROVIDER_KINDS:
        provider_kind = "openai"
    api_type = str(raw.get("api_type", "")).strip().lower()
    if api_type not in SUPPORTED_API_TYPES:
        api_type = "anthropic-messages" if provider_kind == "anthropic" else "openai-completions"

    provider_id = str(raw.get("id", "")).strip()
    if not provider_id.startswith("settings/"):
        provider_id = f"settings/{_slugify(provider_id or name)}"
    provider_id = _dedupe_provider_id(provider_id, seen_ids)
    return {
        "id": provider_id,
        "name": name,
        "provider": provider_kind,
        "model_id": model_id,
        "base_url": base_url,
        "api_key": api_key,
        "api_type": api_type,
        "auth_header": bool(raw.get("auth_header", False)),
        "supports_image": bool(raw.get("supports_image", True)),
    }


def _slugify(value):
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", str(value).strip().lower()).strip("-")
    return slug or "provider"


def _dedupe_provider_id(provider_id, seen_ids):
    if provider_id not in seen_ids:
        return provider_id
    base = provider_id
    counter = 2
    while f"{base}-{counter}" in seen_ids:
        counter += 1
    return f"{base}-{counter}"
