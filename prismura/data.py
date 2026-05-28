"""Public local owner-profile data directory helpers."""

from __future__ import annotations

import os
from pathlib import Path


def get_data_dir() -> Path:
    custom = os.environ.get("PRISMURA_DATA_DIR")
    if custom:
        return Path(custom).expanduser()
    return Path.home() / ".prismura"


def get_profiles_dir() -> Path:
    return get_data_dir() / "profiles"


def get_profile_history_dir() -> Path:
    return get_profiles_dir() / "history"


def get_targets_dir() -> Path:
    return get_data_dir() / "targets"


def get_reports_dir() -> Path:
    return get_data_dir() / "reports"


def get_bundled_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def get_scenes_dir() -> Path:
    return get_bundled_dir() / "scenes"


def get_prompts_dir() -> Path:
    return get_bundled_dir() / "prompts"
