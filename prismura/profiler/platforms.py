"""Platform profiles — the 'field manual' for the profiler agent.

Each platform profile tells the agent:
- What this platform IS (who uses it, for what)
- What the directory structure means
- What data structures and noise patterns to expect
- What pitfalls to avoid

Supports dynamic platform discovery: built-in profiles + auto-scan for unknown AI tools.
"""

from __future__ import annotations

import json
from pathlib import Path

# ── Built-in Platform Profiles ──

BUILTIN_PROFILES = {
    "openclaw": {
        "name": "OpenClaw",
        "base_path": str(Path.home() / ".openclaw"),
        "description": (
            "AI agent orchestration platform. Stores agent personas, sessions, workspace files, "
            "automation config, and multi-channel routing data (Feishu, WeChat, etc)."
        ),
        "typical_user": (
            "AI power users who build agent workflows. They invest in AI persona design, "
            "configure automation (cron/heartbeat), and maintain long-running sessions."
        ),
        "directory_guide": {
            "~/.openclaw/workspace/USER.md": "User self-description, preferences, and workspace instructions.",
            "~/.openclaw/agents/{name}/SOUL.md": "Agent persona definition.",
            "~/.openclaw/agents/{name}/config.json": "Agent config — model, temperature, tools enabled.",
            "~/.openclaw/agents/{name}/sessions/*.jsonl": "Conversation history — long-running sessions, agent replies, user turns, and automation output.",
            "~/.openclaw/workspace/SESSION-STATE.md": "Decision log — metacognitive annotations of direction changes.",
            "~/.openclaw/workspace/MEMORY.md": "Cross-session memory entries.",
            "~/.openclaw/workspace/memory/": "Topic-specific memory files — operational context, daily notes.",
            "~/.openclaw/cron/jobs.json": "Scheduled automation definitions.",
            "~/.openclaw/hooks/": "Hook definitions.",
            "~/.openclaw/exec-approvals.json": "Command approval settings.",
            "~/.openclaw/.learnings/": "Agent-accumulated notes and self-corrections.",
        },
        "data_traits": [
            "Has COMPACTION mechanism — automatic session summaries generated from session context.",
            "WARNING: ~80% of sessions are cron/heartbeat automated messages, NOT human interaction. Check for '[cron:' or 'HEARTBEAT' markers.",
            "User messages may preserve profanity, pet names, mood words, and external-channel wrappers.",
            "External channel messages (Feishu/WeChat) may appear wrapped in 'Conversation info' format.",
        ],
        "pitfalls": [
            "Cron/heartbeat sessions look like user activity but are automated — always check.",
            "Compaction summaries compress away emotional micro-signals (ellipsis patterns, profanity).",
            "teammate-message and task-notification tags are system-injected, not user input.",
        ],
        "session_glob": "agents/*/sessions/*.jsonl",
        "session_filter": lambda p: ".deleted." not in p.name and ".bak-" not in p.name,
        "msg_type_marker": '"type":"message"',
        "has_compaction": True,
    },
    "claude_code": {
        "name": "Claude Code",
        "base_path": str(Path.home() / ".claude"),
        "description": (
            "Anthropic's CLI coding assistant. Stores project JSONL conversations, global config, "
            "settings, and project memory files."
        ),
        "typical_user": (
            "Users may use it for coding tasks, architecture discussion, debugging, planning, "
            "and project maintenance."
        ),
        "directory_guide": {
            "~/.claude/CLAUDE.md": "User instructions and preferences for Claude.",
            "~/.claude/projects/{project}/*.jsonl": "Conversation history — task-driven commands, longer discussions, tool outputs, and assistant replies.",
            "~/.claude/projects/{project}/memory/*.md": "Project-level persistent memory files.",
            "~/.claude/settings.json": "Model preferences, language, safety config, and tool settings.",
        },
        "data_traits": [
            "NO compaction mechanism — no automatic summaries available.",
            "Some user messages are short confirmations like 'y', 'ok', or 'continue'.",
            "Longer substantive messages may include direction changes, architecture decisions, or project context.",
            "Profanity and casual language may appear in user-authored turns.",
            "commit messages are AI-generated — do NOT treat as user voice.",
        ],
        "pitfalls": [
            "tool_use blocks, file-history snapshots, and system-reminder tags are 95%+ of raw data — pure noise.",
            "<system-reminder>, <available-deferred-tools>, <task-notification> tags in user messages are system-injected, not real user input.",
            "Short confirmations ('y', 'ok', 'continue') are interaction artifacts; don't over-read them.",
        ],
        "session_glob": "projects/**/*.jsonl",
        "msg_type_marker": '"type":"user"',
        "has_compaction": False,
    },
    "codex_cli": {
        "name": "Codex CLI",
        "base_path": str(Path.home() / ".codex"),
        "description": (
            "OpenAI CLI/Desktop coding assistant. Stores rollout JSONL conversations, archived sessions, "
            "config files, and SQLite thread metadata."
        ),
        "typical_user": (
            "Users may use it for coding workflows, desktop agent sessions, automation, or exploratory tasks."
        ),
        "directory_guide": {
            "~/.codex/config.toml": "User instructions, model preferences, and local config.",
            "~/.codex/AGENTS.md": "Agent behavior instructions.",
            "~/.codex/sessions/": "Rollout JSONL files — conversation history.",
            "~/.codex/archived_sessions/": "Archived Codex Desktop rollout JSONL files.",
            "~/.codex/state_5.sqlite": "Thread metadata and auto-extracted memories.",
            "~/.codex/rules/default.rules": "Command whitelist.",
        },
        "data_traits": [
            "Sessions may include single-turn tasks, automation dispatches, and long interactive desktop threads.",
            "Includes active and archived rollout JSONL files.",
            "May include auto-memory extraction (stage1_outputs in SQLite) and thread metadata.",
            "config.toml and AGENTS.md can describe operating preferences and agent behavior instructions.",
        ],
        "pitfalls": [
            "Some sessions are bridge-dispatched automation — check whether the content is user-authored.",
            "developer role messages are system-injected instructions, not user input.",
        ],
        "session_glob": "sessions/**/rollout-*.jsonl",
        "session_globs": [
            "sessions/**/rollout-*.jsonl",
            "archived_sessions/rollout-*.jsonl",
        ],
        "msg_type_marker": '"type":"response_item"',
        "has_compaction": False,
    },
}


# ── AI Tool Fingerprints for Auto-Discovery ──

# Patterns that indicate a directory belongs to an AI tool
_AI_TOOL_FINGERPRINTS = [
    # Config files that scream "AI tool"
    "CLAUDE.md", "SOUL.md", "AGENTS.md", "USER.md",
    "config.toml", "config.json", "settings.json",
    # Session/conversation directories
    "sessions", "conversations", "history", "chats",
    # Common AI tool artifacts
    "prompts", "agents", "models", "completions",
]

# Known non-AI hidden directories to skip
_SKIP_DIRS = {
    ".Trash", ".cache", ".npm", ".cargo", ".rustup", ".gradle",
    ".m2", ".gem", ".bundle", ".docker", ".kube", ".ssh",
    ".gnupg", ".local", ".config", ".vscode", ".idea",
    ".git", ".hg", ".svn", ".DS_Store", ".Spotlight-V100",
    ".fseventsd", ".vol", ".zsh_sessions", ".zsh_history",
    ".bash_history", ".python_history", ".node_repl_history",
    ".pyenv", ".nvm", ".rbenv", ".sdkman", ".asdf",
    ".oh-my-zsh", ".zplug", ".zinit", ".tmux",
    ".cups", ".dropbox", ".oracle", ".mysql",
    ".vim", ".emacs.d", ".nano",
    ".CFUserTextEncoding", ".Xauthority",
}


# ── Dynamic Platform Registry ──

# Runtime registry: starts with builtins, can be extended
_platform_registry: dict[str, dict] = {}


def _init_registry():
    """Initialize platform registry with builtins (lazy, once)."""
    global _platform_registry
    if not _platform_registry:
        _platform_registry = {k: dict(v) for k, v in BUILTIN_PROFILES.items()}


def register_platform(platform_id: str, profile: dict):
    """Register a new platform at runtime."""
    _init_registry()
    _platform_registry[platform_id] = profile


def get_platform_profile(platform_id: str) -> dict | None:
    """Get a platform profile by ID."""
    _init_registry()
    return _platform_registry.get(platform_id)


def get_all_profiles() -> dict:
    """Get all registered platform profiles."""
    _init_registry()
    return _platform_registry


def get_known_platform_ids() -> list[str]:
    """Get list of all known platform IDs (builtin + registered)."""
    _init_registry()
    return list(_platform_registry.keys())


# ── Auto-Discovery of Unknown Platforms ──


def scan_for_unknown_platforms() -> list[dict]:
    """Scan ~/  for hidden directories that look like AI tools but aren't registered.

    Returns a list of discovered platform dicts with basic metadata.
    """
    _init_registry()
    known_paths = {
        Path(p["base_path"]).expanduser()
        for p in _platform_registry.values()
        if "base_path" in p
    }

    home = Path.home()
    discovered = []

    try:
        candidates = sorted(home.iterdir())
    except PermissionError:
        return []

    for entry in candidates:
        if not entry.is_dir() or not entry.name.startswith("."):
            continue
        if entry.name in _SKIP_DIRS:
            continue
        if entry in known_paths:
            continue

        # Score this directory for AI tool likelihood
        score, evidence = _score_ai_likelihood(entry)
        if score >= 2:  # at least 2 fingerprint matches
            # Count JSONL files as potential sessions
            jsonl_count = len(list(entry.rglob("*.jsonl")))
            json_count = len(list(entry.rglob("*.json")))

            discovered.append({
                "platform_id": entry.name.lstrip("."),
                "name": entry.name.lstrip(".").replace("-", " ").replace("_", " ").title(),
                "base_path": str(entry),
                "score": score,
                "evidence": evidence,
                "jsonl_files": jsonl_count,
                "json_files": json_count,
                "is_auto_discovered": True,
            })

    # Sort by score descending
    discovered.sort(key=lambda d: d["score"], reverse=True)
    return discovered


def _score_ai_likelihood(directory: Path) -> tuple[int, list[str]]:
    """Score how likely a directory is to be an AI tool's data directory.

    Returns (score, list_of_evidence).
    """
    score = 0
    evidence = []

    try:
        children = {c.name for c in directory.iterdir()}
    except PermissionError:
        return 0, []

    # Check for AI fingerprint files/dirs
    for fp in _AI_TOOL_FINGERPRINTS:
        if fp in children:
            score += 1
            evidence.append(f"has '{fp}'")

    # Check for JSONL files (conversation format)
    jsonl_in_root = list(directory.glob("*.jsonl"))
    if jsonl_in_root:
        score += 1
        evidence.append(f"{len(jsonl_in_root)} .jsonl files in root")

    # Check subdirectories for session-like patterns
    for subdir_name in ("sessions", "conversations", "history", "chats", "projects"):
        subdir = directory / subdir_name
        if subdir.is_dir():
            try:
                sub_files = list(subdir.rglob("*.jsonl"))
                if sub_files:
                    score += 2
                    evidence.append(f"{subdir_name}/ has {len(sub_files)} .jsonl files")
            except PermissionError:
                pass

    # Check for workspace/agents structure (OpenClaw-like)
    if (directory / "workspace").is_dir() or (directory / "agents").is_dir():
        score += 1
        evidence.append("has workspace/ or agents/ directory")

    return score, evidence


def auto_register_discovered(discovered: list[dict]):
    """Register auto-discovered platforms with generic profiles."""
    _init_registry()
    for d in discovered:
        pid = d["platform_id"]
        if pid in _platform_registry:
            continue

        profile = {
            "name": d["name"],
            "base_path": d["base_path"],
            "description": (
                f"Auto-discovered AI tool at {d['base_path']}. "
                f"Evidence: {', '.join(d['evidence'][:3])}. "
                "This platform was not in the built-in registry — explore with list_files and read_file to understand its data format."
            ),
            "typical_user": "Unknown — auto-discovered platform.",
            "directory_guide": {},
            "data_traits": [
                "Auto-discovered platform — data format unknown, explore carefully.",
                f"Found {d.get('jsonl_files', 0)} JSONL files, {d.get('json_files', 0)} JSON files.",
                "Use list_files to explore the directory structure first.",
                "Use read_file to sample a few files and understand the format.",
            ],
            "pitfalls": [
                "Data format is unknown — parse carefully.",
                "May contain automated/system messages — filter noise.",
            ],
            "is_auto_discovered": True,
            "session_glob": "**/*.jsonl",
            "msg_type_marker": None,
            "has_compaction": False,
        }
        _platform_registry[pid] = profile


def load_custom_platforms_from_settings():
    """Load user-defined custom platform paths from settings.json."""
    try:
        from prismura.settings import load_settings
        settings = load_settings()
        custom_sources = settings.get("custom_data_sources", [])
        for src in custom_sources:
            path = src.get("path", "").strip()
            name = src.get("name", "").strip()
            if not path or not name:
                continue
            pid = name.lower().replace(" ", "_")
            if pid in _platform_registry:
                continue
            expanded = Path(path).expanduser()
            if not expanded.is_dir():
                continue
            register_platform(pid, {
                "name": name,
                "base_path": str(expanded),
                "description": f"User-configured data source: {name} at {path}",
                "typical_user": "User-specified.",
                "directory_guide": {},
                "data_traits": [
                    f"User-configured data source at {path}.",
                    "Use list_files and read_file to explore.",
                ],
                "pitfalls": ["User-configured source — explore format first."],
                "is_user_configured": True,
                "session_glob": "**/*.jsonl",
                "msg_type_marker": None,
                "has_compaction": False,
            })
    except Exception:
        pass
