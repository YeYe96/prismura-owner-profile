"""Shared LLM provider discovery and dispatch."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlparse

from prismura.settings import get_default_provider, load_settings

_providers_cache = None
_last_good_provider = None


def scan_providers(force=False):
    """Discover available LLM providers and normalize the result."""
    global _providers_cache
    if _providers_cache is not None and not force:
        return _providers_cache

    settings = load_settings()
    configured_default = get_default_provider()
    providers = []

    for custom in settings.get("custom_providers", []):
        providers.append({
            "id": custom["id"],
            "source": "settings",
            "provider": custom["provider"],
            "model_id": custom["model_id"],
            "name": custom["name"],
            "base_url": custom["base_url"],
            "api_key": custom["api_key"],
            "api_type": custom["api_type"],
            "auth_header": custom.get("auth_header", False),
            "is_default": custom["id"] == configured_default,
            "supports_image": custom.get("supports_image", True),
        })

    oc_path = Path.home() / ".openclaw" / "openclaw.json"
    openclaw_default = ""
    if oc_path.exists():
        try:
            oc = json.loads(oc_path.read_text(encoding="utf-8"))
            oc_providers = oc.get("models", {}).get("providers", {})
            openclaw_default = (
                oc.get("agents", {})
                .get("defaults", {})
                .get("model", {})
                .get("primary", "")
            )

            for name, cfg in oc_providers.items():
                if cfg.get("auth") == "oauth":
                    continue

                base_url = cfg.get("baseUrl", "")
                api_key = cfg.get("apiKey", "")
                if not base_url or not api_key:
                    continue

                api_type = cfg.get("api", "anthropic-messages")
                auth_header = cfg.get("authHeader", False)

                for model in cfg.get("models", []):
                    model_id = model.get("id", "")
                    provider_id = f"{name}/{model_id}"
                    declared_image = "image" in model.get("input", [])
                    inferred_image = any(token in model_id.lower() for token in (
                        "claude-opus",
                        "claude-sonnet",
                        "claude-haiku",
                        "claude-3",
                        "claude-4",
                        "gpt-4",
                        "gpt-5",
                        "gemini",
                    ))

                    providers.append({
                        "id": provider_id,
                        "source": "openclaw",
                        "provider": name,
                        "model_id": model_id,
                        "name": model.get("name", model_id),
                        "base_url": base_url,
                        "api_key": api_key,
                        "api_type": api_type,
                        "auth_header": auth_header,
                        "is_default": provider_id == configured_default
                        or (
                            not configured_default
                            and provider_id == openclaw_default
                        ),
                        "supports_image": declared_image or inferred_image,
                    })
        except Exception as exc:
            print(f"[LLM] failed to read OpenClaw config: {exc}", flush=True)

    if os.environ.get("ANTHROPIC_API_KEY"):
        try:
            import anthropic  # noqa: F401

            providers.append({
                "id": "env/anthropic",
                "source": "env",
                "provider": "anthropic",
                "model_id": os.environ.get("PRISMURA_MODEL", "claude-opus-4-6"),
                "name": "Anthropic (env)",
                "base_url": os.environ.get("ANTHROPIC_BASE_URL", ""),
                "api_key": os.environ["ANTHROPIC_API_KEY"],
                "api_type": "anthropic-messages",
                "auth_header": False,
                "is_default": "env/anthropic" == configured_default,
                "supports_image": True,
            })
        except ImportError:
            pass

    if os.environ.get("OPENAI_API_KEY"):
        try:
            import openai  # noqa: F401

            providers.append({
                "id": "env/openai",
                "source": "env",
                "provider": "openai",
                "model_id": os.environ.get("OPENAI_MODEL", "gpt-4o"),
                "name": "OpenAI (env)",
                "base_url": os.environ.get("OPENAI_BASE_URL", ""),
                "api_key": os.environ["OPENAI_API_KEY"],
                "api_type": "openai-completions",
                "auth_header": False,
                "is_default": "env/openai" == configured_default,
                "supports_image": True,
            })
        except ImportError:
            pass

    if shutil.which("claude"):
        providers.append({
            "id": "claude-cli/default",
            "source": "claude-cli",
            "provider": "claude-cli",
            "model_id": "opus",
            "name": "Claude Code CLI",
            "base_url": "",
            "api_key": "",
            "api_type": "claude-cli",
            "auth_header": False,
            "is_default": "claude-cli/default" == configured_default,
            "supports_image": True,
        })

    try:
        import litellm  # noqa: F401

        providers.append({
            "id": "litellm/auto",
            "source": "litellm",
            "provider": "litellm",
            "model_id": "",
            "name": "LiteLLM (auto)",
            "base_url": "",
            "api_key": "",
            "api_type": "litellm",
            "auth_header": False,
            "is_default": "litellm/auto" == configured_default,
            "supports_image": True,
        })
    except ImportError:
        pass

    _providers_cache = providers
    return providers


def invalidate_provider_cache():
    global _providers_cache
    _providers_cache = None


def get_last_good_provider():
    return _last_good_provider


def call_llm(system_prompt, user_content, provider_id=None, max_tokens=3000, target_dir=None):
    """Call an available LLM provider and return (text, provider_id)."""
    global _last_good_provider

    providers = scan_providers()
    if not providers:
        raise RuntimeError("No available LLM providers were discovered.")

    if provider_id:
        provider = next((item for item in providers if item["id"] == provider_id), None)
        if not provider:
            raise RuntimeError(f"Provider '{provider_id}' does not exist.")
        result = _call_provider(provider, system_prompt, user_content, max_tokens, target_dir)
        _last_good_provider = provider["id"]
        return result, provider["id"]

    needs_image = (
        isinstance(user_content, list)
        and any(block.get("type") == "image" for block in user_content)
    )

    candidates = []
    seen = set()

    if _last_good_provider:
        provider = next((item for item in providers if item["id"] == _last_good_provider), None)
        if provider:
            candidates.append(provider)
            seen.add(provider["id"])

    default_provider = next((item for item in providers if item.get("is_default")), None)
    if default_provider and default_provider["id"] not in seen:
        candidates.append(default_provider)
        seen.add(default_provider["id"])

    cli_provider = next((item for item in providers if item["source"] == "claude-cli"), None)
    if cli_provider and cli_provider["id"] not in seen:
        candidates.append(cli_provider)
        seen.add(cli_provider["id"])

    for provider in providers:
        if provider["source"] == "env" and provider["id"] not in seen:
            candidates.append(provider)
            seen.add(provider["id"])

    for provider in providers:
        if provider["source"] == "settings" and provider["id"] not in seen:
            candidates.append(provider)
            seen.add(provider["id"])

    litellm_provider = next((item for item in providers if item["source"] == "litellm"), None)
    if litellm_provider and litellm_provider["id"] not in seen:
        candidates.append(litellm_provider)
        seen.add(litellm_provider["id"])

    for provider in providers:
        if provider["id"] not in seen:
            candidates.append(provider)
            seen.add(provider["id"])

    if needs_image:
        with_image = [provider for provider in candidates if provider.get("supports_image", False)]
        without_image = [provider for provider in candidates if not provider.get("supports_image", False)]
        if with_image:
            candidates = with_image + without_image
            print(
                "[LLM] input contains images; prioritizing providers with image support "
                f"({len(with_image)}/{len(candidates)})",
                flush=True,
            )

    errors = []
    for provider in candidates:
        try:
            result = _call_provider(
                provider,
                system_prompt,
                user_content,
                max_tokens,
                target_dir,
            )
            _last_good_provider = provider["id"]
            print(f"[LLM] using {provider['name']} ({provider['id']})", flush=True)
            return result, provider["id"]
        except Exception as exc:
            errors.append(f"{provider['id']}: {exc}")
            print(f"[LLM] {provider['id']} failed: {exc}", flush=True)

    raise RuntimeError(
        "All available LLM providers failed:\n" + "\n".join(f"  - {item}" for item in errors)
    )


def _call_provider(provider, system_prompt, user_content, max_tokens, target_dir=None):
    api_type = provider["api_type"]
    if api_type == "anthropic-messages":
        return _call_anthropic(provider, system_prompt, user_content, max_tokens)
    if api_type in ("openai-completions", "openai-responses"):
        return _call_openai(provider, system_prompt, user_content, max_tokens)
    if api_type == "claude-cli":
        return _call_claude_cli(provider, system_prompt, user_content, max_tokens, target_dir)
    if api_type == "litellm":
        return _call_litellm(provider, system_prompt, user_content, max_tokens)
    raise RuntimeError(f"Unsupported API type: {api_type}")


def _call_anthropic(provider, system_prompt, user_content, max_tokens):
    import anthropic
    import httpx

    kwargs = {
        "api_key": provider["api_key"],
        "timeout": httpx.Timeout(180.0, connect=10.0),
        "max_retries": 0,
    }
    if provider["base_url"]:
        kwargs["base_url"] = provider["base_url"]
    if provider.get("auth_header"):
        kwargs["default_headers"] = {
            "Authorization": f"Bearer {provider['api_key']}"
        }

    client = anthropic.Anthropic(**kwargs)
    response = client.messages.create(
        model=provider["model_id"],
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_content}],
    )
    return response.content[0].text


def _call_openai(provider, system_prompt, user_content, max_tokens):
    import openai

    kwargs = {
        "api_key": provider["api_key"],
        "timeout": 240.0,
        "max_retries": 0,
    }
    if provider["base_url"]:
        kwargs["base_url"] = provider["base_url"]
        if _is_loopback_base_url(provider["base_url"]):
            import httpx
            kwargs["http_client"] = httpx.Client(trust_env=False, timeout=180)
    client = openai.OpenAI(**kwargs)

    messages = [{"role": "system", "content": system_prompt}]
    if isinstance(user_content, list):
        parts = []
        for block in user_content:
            if block.get("type") == "text":
                parts.append({"type": "text", "text": block["text"]})
            elif block.get("type") == "image":
                source = block.get("source", {})
                parts.append({
                    "type": "image_url",
                    "image_url": {
                        "url": (
                            f"data:{source.get('media_type', 'image/jpeg')};base64,"
                            f"{source.get('data', '')}"
                        ),
                    },
                })
        messages.append({"role": "user", "content": parts})
    else:
        messages.append({"role": "user", "content": user_content})

    response = client.chat.completions.create(
        model=provider["model_id"],
        max_tokens=max_tokens,
        messages=messages,
    )
    return response.choices[0].message.content


def _is_loopback_base_url(base_url: str) -> bool:
    hostname = urlparse(base_url).hostname
    if not hostname:
        return False
    if hostname == "localhost":
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


def _call_claude_cli(provider, system_prompt, user_content, max_tokens, target_dir=None):
    model = provider.get("model_id") or "opus"
    if isinstance(user_content, list):
        text_parts = []
        for block in user_content:
            if block.get("type") == "text":
                text_parts.append(block["text"])

        if target_dir:
            image_suffixes = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
            target_path = Path(target_dir)
            if target_path.is_dir():
                images = [
                    item for item in sorted(target_path.iterdir())
                    if item.is_file() and item.suffix.lower() in image_suffixes
                ]
                if images:
                    text_parts.append(f"\n({len(images)} screenshots included)")
                    text_parts.append("Read and analyze these image files in order:")
                    for image in images:
                        text_parts.append(f"  - {image}")
        user_text = "\n".join(text_parts)
    else:
        user_text = user_content

    cmd = ["claude", "-p", "--model", model, "--no-session-persistence"]
    if target_dir:
        cmd += ["--allowedTools", "Read", "--add-dir", str(target_dir)]
    else:
        cmd += ["--allowedTools", ""]
    cmd += ["--append-system-prompt", system_prompt, user_text]

    env = os.environ.copy()
    env.pop("CLAUDECODE", None)

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=300,
        env=env,
    )
    if proc.returncode != 0:
        error = proc.stderr.strip() or proc.stdout.strip() or "unknown error"
        raise RuntimeError(f"claude CLI: {error[:500]}")

    result = proc.stdout.strip()
    if not result:
        raise RuntimeError("claude CLI returned an empty result.")
    return result


def _call_litellm(provider, system_prompt, user_content, max_tokens):
    import litellm

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    if isinstance(user_content, list):
        parts = []
        for block in user_content:
            if block.get("type") == "text":
                parts.append({"type": "text", "text": block["text"]})
            elif block.get("type") == "image":
                source = block.get("source", {})
                parts.append({
                    "type": "image_url",
                    "image_url": {
                        "url": (
                            f"data:{source.get('media_type', 'image/jpeg')};base64,"
                            f"{source.get('data', '')}"
                        ),
                    },
                })
        messages.append({"role": "user", "content": parts})
    else:
        messages.append({"role": "user", "content": user_content})

    response = litellm.completion(
        model=provider.get("model_id") or "anthropic/claude-sonnet-4-20250514",
        messages=messages,
        max_tokens=max_tokens,
        timeout=180,
    )
    text = response.choices[0].message.content
    if not text:
        raise RuntimeError("LiteLLM returned an empty result.")
    return text
