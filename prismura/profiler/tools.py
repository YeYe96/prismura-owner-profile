"""Profiler agent tools — the agent's hands and eyes.

Each tool is a function that returns a string result.
Decorated with @tool for LangChain/LangGraph compatibility.
Also usable directly via execute_tool() for legacy agent loop.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

from langchain_core.tools import tool

from prismura.profiler.platforms import (
    get_all_profiles,
    get_platform_profile,
    scan_for_unknown_platforms,
    auto_register_discovered,
    load_custom_platforms_from_settings,
)

# Lazy-init extractors (avoid import cost until needed)
_extractors = {}
_session_cache: dict[str, list] = {}

JST = timedelta(hours=8)

# ── Tool Implementations ──


@tool
def discover() -> str:
    """Discover what AI tool platforms have data on this machine.

    Scans built-in platforms (OpenClaw, Claude Code, Codex CLI),
    user-configured data sources, and auto-discovers unknown AI tools
    in ~/ hidden directories. CALL THIS FIRST.
    """
    # Load user-configured custom sources
    load_custom_platforms_from_settings()

    # Auto-discover unknown platforms
    unknown = scan_for_unknown_platforms()
    if unknown:
        auto_register_discovered(unknown)

    all_profiles = get_all_profiles()
    results = []

    for plat_id, profile in all_profiles.items():
        base = Path(profile["base_path"]).expanduser()
        if not base.is_dir():
            continue

        info = {
            "platform": plat_id,
            "name": profile["name"],
            "path": str(base),
            "description": profile["description"],
        }

        # Count sessions via glob pattern
        try:
            session_files = _collect_session_files(base, profile)
            info["session_count"] = len(session_files)
        except Exception:
            info["session_count"] = "?"

        # Platform-specific enrichment for builtins
        if plat_id == "openclaw":
            agents_dir = base / "agents"
            if agents_dir.is_dir():
                agents = []
                for agent_dir in sorted(agents_dir.iterdir()):
                    if not agent_dir.is_dir():
                        continue
                    sd = agent_dir / "sessions"
                    if sd.is_dir():
                        n = len(list(sd.glob("*.jsonl")))
                        agents.append(f"{agent_dir.name} ({n} sessions)")
                info["agents"] = agents

            t0_files = []
            ws = base / "workspace"
            if ws.is_dir():
                for fname in ("USER.md", "SESSION-STATE.md", "MEMORY.md"):
                    if (ws / fname).is_file():
                        t0_files.append(f"workspace/{fname}")
            if agents_dir.is_dir():
                for agent_dir in sorted(agents_dir.iterdir()):
                    if (agent_dir / "SOUL.md").is_file():
                        t0_files.append(f"agents/{agent_dir.name}/SOUL.md")
            info["t0_files"] = t0_files

        elif plat_id == "claude_code":
            projects_dir = base / "projects"
            if projects_dir.is_dir():
                projects = []
                for proj_dir in sorted(projects_dir.iterdir()):
                    if not proj_dir.is_dir():
                        continue
                    n = len(list(proj_dir.glob("*.jsonl")))
                    if n > 0:
                        projects.append(f"{proj_dir.name} ({n} sessions)")
                info["projects"] = projects

            t0_files = []
            if (base / "CLAUDE.md").is_file():
                t0_files.append("CLAUDE.md")
            if (base / "settings.json").is_file():
                t0_files.append("settings.json")
            info["t0_files"] = t0_files

        elif plat_id == "codex_cli":
            t0_files = []
            for fname in ("config.toml", "AGENTS.md"):
                if (base / fname).is_file():
                    t0_files.append(fname)
            if (base / "state_5.sqlite").is_file():
                t0_files.append("state_5.sqlite")
            info["t0_files"] = t0_files

        else:
            # Generic: list notable files in root
            t0_files = []
            notable_exts = {".md", ".toml", ".json", ".yaml", ".yml", ".txt"}
            try:
                for f in sorted(base.iterdir()):
                    if f.is_file() and f.suffix in notable_exts and f.stat().st_size > 50:
                        t0_files.append(f.name)
                    if len(t0_files) >= 10:
                        break
            except PermissionError:
                pass
            info["t0_files"] = t0_files

        # Attach platform metadata without pre-ranking source quality.
        info["pitfalls"] = profile.get("pitfalls", [])
        info["data_traits"] = profile.get("data_traits", [])
        info["directory_guide"] = profile.get("directory_guide", {})

        if profile.get("is_auto_discovered"):
            info["auto_discovered"] = True

        results.append(info)

    if not results:
        return (
            "No AI tool platforms found on this machine. "
            "This person may not have any AI coding tools installed, "
            "or the data is stored in a non-standard location. "
            "Try using list_files('~') to check home directory manually."
        )

    # Format as readable text
    lines = [f"Found {len(results)} platform(s) with data:\n"]
    for info in results:
        tag = " [AUTO-DISCOVERED]" if info.get("auto_discovered") else ""
        lines.append(f"## {info['name']} ({info['platform']}){tag}")
        lines.append(f"Path: {info['path']}")
        lines.append(f"Description: {info['description']}")
        lines.append(f"Sessions: {info.get('session_count', '?')}")

        if info.get("agents"):
            lines.append(f"Agents: {', '.join(info['agents'])}")
        if info.get("projects"):
            lines.append(f"Projects: {', '.join(info['projects'])}")
        if info.get("t0_files"):
            lines.append(f"Config/T0 files: {', '.join(info['t0_files'])}")

        if info["data_traits"]:
            lines.append("\nData traits:")
            for trait in info["data_traits"]:
                lines.append(f"  - {trait}")

        if info["pitfalls"]:
            lines.append("\nPitfalls (avoid these mistakes):")
            for pitfall in info["pitfalls"]:
                lines.append(f"  - {pitfall}")

        if info["directory_guide"]:
            lines.append("\nDirectory guide:")
            for path, desc in info["directory_guide"].items():
                lines.append(f"  {path}")
                lines.append(f"    → {desc}")
        lines.append("")

    return "\n".join(lines)


@tool
def list_files(path: str) -> str:
    """List files in a directory. Use to explore platform directories, project structure, config files, memory files, etc.

    Args:
        path: Directory path to list (supports ~ expansion)
    """
    target = Path(path).expanduser()
    if not target.is_dir():
        return f"Error: '{path}' is not a directory or doesn't exist."

    entries = []
    try:
        for entry in sorted(target.iterdir()):
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                # Count children
                try:
                    n = len(list(entry.iterdir()))
                except PermissionError:
                    n = "?"
                entries.append(f"  [DIR]  {entry.name}/ ({n} items)")
            else:
                size_kb = entry.stat().st_size / 1024
                entries.append(f"  [FILE] {entry.name} ({size_kb:.1f} KB)")
    except PermissionError:
        return f"Error: Permission denied for '{path}'."

    if not entries:
        return f"Directory '{path}' is empty."

    # Cap at 100 entries
    total = len(entries)
    if total > 100:
        entries = entries[:100]
        entries.append(f"\n... and {total - 100} more entries")

    return f"Contents of {path} ({total} items):\n" + "\n".join(entries)


@tool
def read_file(path: str, max_chars: int = 15000) -> str:
    """Read a file's content. Use for config files (USER.md, SOUL.md, CLAUDE.md, config.toml, etc).

    Args:
        path: File path to read (supports ~ expansion)
        max_chars: Max characters to return. Default 15000.
    """
    target = Path(path).expanduser()
    if not target.is_file():
        return f"Error: '{path}' does not exist or is not a file."

    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except PermissionError:
        return f"Error: Permission denied for '{path}'."
    except Exception as e:
        return f"Error reading '{path}': {e}"

    if len(text) > max_chars:
        return text[:max_chars] + f"\n\n... [TRUNCATED — showing {max_chars}/{len(text)} chars. Call with larger max_chars to see more.]"

    return text


@tool
def get_sessions(platform: str, sort_by: str = "size") -> str:
    """Get session index with metadata for a platform. Returns session list with size, message count, flags, and timestamps. No content — use read_session() to read specific sessions. Use any platform ID returned by discover().

    Args:
        platform: Platform ID from discover() (e.g. 'openclaw', 'claude_code', or any discovered platform)
        sort_by: Sort order: 'size' (default), 'messages', or 'time'
    """
    sessions = _scan_sessions(platform)
    if isinstance(sessions, str):
        return sessions  # Error message

    if not sessions:
        return f"No sessions found for platform '{platform}'."

    # Sort
    if sort_by == "size":
        sessions.sort(key=lambda s: s["size_kb"], reverse=True)
    elif sort_by == "messages":
        sessions.sort(key=lambda s: s["msg_count"], reverse=True)
    elif sort_by == "time":
        sessions.sort(key=lambda s: s.get("last_ts", ""), reverse=True)

    # Format
    lines = [f"Sessions for {platform} ({len(sessions)} total, sorted by {sort_by}):\n"]
    lines.append(f"{'#':>3} | {'Session ID':<44} | {'KB':>6} | {'Msgs':>5} | {'Flags':<20} | Last Activity")
    lines.append("-" * 110)

    for i, s in enumerate(sessions[:80]):  # Cap at 80
        flags = []
        if s.get("is_cron"):
            flags.append("CRON")
        if s.get("has_compaction"):
            flags.append("COMPACT")
        if s.get("deep_night"):
            flags.append("NIGHT")
        flag_str = ",".join(flags) if flags else "-"

        last_ts = s.get("last_ts", "?")
        last_ts = str(last_ts)[:19] if last_ts else "?"
        lines.append(
            f"{i+1:>3} | {s['session_id']:<44} | {s['size_kb']:>6.1f} | {s['msg_count']:>5} | {flag_str:<20} | {last_ts}"
        )

    if len(sessions) > 80:
        lines.append(f"\n... {len(sessions) - 80} more sessions not shown")

    return "\n".join(lines)


@tool
def read_session(platform: str, session_id: str, max_chars: int = 30000) -> str:
    """Read a session's conversation messages. Returns timestamped user/assistant messages. Use session IDs from get_sessions(). Works with any platform ID.

    Args:
        platform: Platform ID from discover()
        session_id: Session ID (filename stem, can be partial match)
        max_chars: Max characters to return. Default 30000.
    """
    path = _resolve_session_path(platform, session_id)
    if isinstance(path, str):
        return path  # Error message

    messages = _parse_session_messages(platform, path)
    if not messages:
        return f"No messages found in session '{session_id}'."

    # Format messages
    lines = [f"Session: {platform}/{session_id} ({len(messages)} messages)\n"]
    total_chars = 0

    for msg in messages:
        ts = msg.get("timestamp", "?")
        if isinstance(ts, datetime):
            ts = (ts + JST).strftime("%Y-%m-%d %H:%M")
        role = msg["role"].upper()
        text = msg["content"]

        line = f"[{ts}] {role}: {text}\n"
        total_chars += len(line)

        if total_chars > max_chars:
            remaining = len(messages) - len(lines) + 1
            lines.append(f"\n... [TRUNCATED — {remaining} more messages. Call with larger max_chars or search for specific content.]")
            break

        lines.append(line)

    return "\n".join(lines)


@tool
def get_summary(platform: str, session_id: str) -> str:
    """Get compaction summary for a session. Only available for platforms with compaction (currently OpenClaw). Returns the last compaction — a high-quality session summary.

    Args:
        platform: Platform ID (compaction currently only for 'openclaw')
        session_id: Session ID
    """
    profile = get_platform_profile(platform)
    if not profile:
        return f"Unknown platform: '{platform}'. Run discover() first."
    if not profile.get("has_compaction"):
        return f"Platform '{platform}' does not have compaction summaries."

    path = _resolve_session_path(platform, session_id)
    if isinstance(path, str):
        return path

    compactions = []
    try:
        for line in open(path, encoding="utf-8", errors="replace"):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("type") == "compaction":
                summary = record.get("summary", "")
                if len(summary) > 100:
                    compactions.append(summary)
    except Exception as e:
        return f"Error reading session: {e}"

    if not compactions:
        return f"No compaction summaries found for session '{session_id}'."

    # Return the last (most complete) compaction
    last = compactions[-1]
    result = f"Session: {session_id}\nCompaction count: {len(compactions)}\nLast compaction ({len(last)} chars):\n\n{last}"

    if len(compactions) > 1:
        result += f"\n\n[Note: {len(compactions)} compactions exist. The last one is shown as it's the most complete. Earlier ones may have different coverage.]"

    return result


@tool
def search(query: str, platform: str | None = None, max_results: int = 20) -> str:
    """Search across conversation history for a keyword or phrase. Returns matching messages with surrounding context. Searches all discovered platforms by default, or specify one.

    Args:
        query: Search keyword or phrase (case-insensitive)
        platform: Optional: limit search to one platform ID
        max_results: Max results to return. Default 20.
    """
    # Support multi-word queries: split by spaces, match ANY word
    keywords = [w.strip().lower() for w in query.split() if w.strip()]
    if not keywords:
        return "Error: empty query."
    results = []

    platforms_to_search = [platform] if platform else list(get_all_profiles().keys())

    for plat_id in platforms_to_search:
        session_files = _get_session_files(plat_id)
        if not session_files:
            continue

        for sf in session_files:
            # Quick scan: check if ANY keyword appears in raw file
            try:
                raw = sf.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue

            raw_lower = raw.lower()
            if not any(kw in raw_lower for kw in keywords):
                continue

            # Parse messages and find matches
            messages = _parse_session_messages(plat_id, sf)
            for i, msg in enumerate(messages):
                content_lower = msg["content"].lower()
                matched_kw = [kw for kw in keywords if kw in content_lower]
                if matched_kw:
                    # Get surrounding context (1 message before, 1 after)
                    context_before = messages[i - 1]["content"][:200] if i > 0 else ""
                    context_after = messages[i + 1]["content"][:200] if i < len(messages) - 1 else ""

                    ts = msg.get("timestamp", "?")
                    if isinstance(ts, datetime):
                        ts = (ts + JST).strftime("%Y-%m-%d %H:%M")

                    match_text = msg["content"]
                    if len(match_text) > 500:
                        # Find first matched keyword position and show surrounding text
                        first_kw = matched_kw[0]
                        pos = match_text.lower().find(first_kw)
                        if pos < 0:
                            pos = 0
                        start = max(0, pos - 150)
                        end = min(len(match_text), pos + len(first_kw) + 150)
                        match_text = ("..." if start > 0 else "") + match_text[start:end] + ("..." if end < len(match_text) else "")

                    result = {
                        "platform": plat_id,
                        "session": sf.stem[:40],
                        "timestamp": ts,
                        "role": msg["role"],
                        "match": match_text,
                        "context_before": context_before,
                        "context_after": context_after,
                    }
                    results.append(result)

                    if len(results) >= max_results:
                        break

            if len(results) >= max_results:
                break

        if len(results) >= max_results:
            break

    if not results:
        scope = f"in {platform}" if platform else "across all platforms"
        return f"No matches found for '{query}' {scope}."

    # Format
    lines = [f"Search results for '{query}' ({len(results)} matches):\n"]
    for r in results:
        lines.append(f"--- [{r['platform']}] {r['session']} @ {r['timestamp']} ({r['role']}) ---")
        if r["context_before"]:
            lines.append(f"  [before] {r['context_before']}")
        lines.append(f"  >>> {r['match']}")
        if r["context_after"]:
            lines.append(f"  [after] {r['context_after']}")
        lines.append("")

    total_scope = f"in {platform}" if platform else "across all platforms"
    if len(results) >= max_results:
        lines.append(f"[Showing first {max_results} results {total_scope}. Refine your query for more specific results.]")

    return "\n".join(lines)


# ── Internal Helpers ──


def _scan_sessions(platform: str) -> list[dict] | str:
    """Scan session files for a platform and return metadata (no content)."""
    files = _get_session_files(platform)
    if files is None:
        known = get_all_profiles()
        available = ", ".join(known.keys()) if known else "(none)"
        return (
            f"Unknown platform: '{platform}'. "
            f"Known platforms: {available}. "
            f"Run discover() first to detect available platforms."
        )

    sessions = []
    for f in files:
        meta = _quick_scan_file(platform, f)
        if meta:
            sessions.append(meta)

    return sessions


def _get_session_files(platform: str) -> list[Path] | None:
    """Get all session file paths for a platform."""
    profile = get_platform_profile(platform)
    if not profile:
        return None

    base = Path(profile["base_path"]).expanduser()
    if not base.is_dir():
        return []

    return _collect_session_files(base, profile)


def _collect_session_files(base: Path, profile: dict) -> list[Path]:
    """Collect session files from one or more glob patterns."""
    session_globs = profile.get("session_globs")
    if not session_globs:
        session_globs = [profile.get("session_glob", "**/*.jsonl")]

    files_by_path = {}
    for session_glob in session_globs:
        for file_path in base.glob(session_glob):
            files_by_path[file_path] = file_path
    files = sorted(files_by_path.values())

    # Apply filter if present
    filt = profile.get("session_filter")
    if filt and callable(filt):
        files = [f for f in files if filt(f)]

    return files


def _quick_scan_file(platform: str, path: Path) -> dict | None:
    """Quick metadata scan without full parsing."""
    try:
        size = path.stat().st_size
    except OSError:
        return None

    if size < 50:
        return None

    meta = {
        "session_id": path.stem,
        "size_kb": size / 1024,
        "msg_count": 0,
        "is_cron": False,
        "has_compaction": False,
        "deep_night": False,
        "first_ts": None,
        "last_ts": None,
    }

    # Add agent name for openclaw
    if platform == "openclaw":
        parts = str(path).split("/agents/")
        if len(parts) > 1:
            meta["agent"] = parts[1].split("/")[0]

    # Determine message marker for counting
    profile = get_platform_profile(platform)
    msg_marker = profile.get("msg_type_marker") if profile else None

    # Quick scan: read first and last lines for timestamps, check markers
    try:
        lines = []
        with open(path, encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                line = line.strip()
                if not line:
                    continue

                # Count message lines
                if msg_marker:
                    if msg_marker in line:
                        meta["msg_count"] += 1
                else:
                    # Generic: count lines with role field
                    if '"role"' in line and ('"user"' in line or '"assistant"' in line):
                        meta["msg_count"] += 1

                # Check cron markers (openclaw)
                if platform == "openclaw" and i < 20:
                    if "[cron:" in line or "HEARTBEAT" in line:
                        meta["is_cron"] = True

                # Check compaction
                if '"type":"compaction"' in line:
                    meta["has_compaction"] = True

                # Grab timestamps
                if '"timestamp"' in line or '"created_at"' in line or '"time"' in line:
                    lines.append(line)

    except Exception:
        return meta

    # Extract first/last timestamps
    for scan_line in [lines[0] if lines else None, lines[-1] if lines else None]:
        if not scan_line:
            continue
        try:
            record = json.loads(scan_line)
            ts = record.get("timestamp", "")
            if ts:
                if meta["first_ts"] is None:
                    meta["first_ts"] = ts
                meta["last_ts"] = ts

                # Check deep night (0-6h local time)
                try:
                    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    hour = (dt + JST).hour
                    if 0 <= hour < 6:
                        meta["deep_night"] = True
                except Exception:
                    pass
        except json.JSONDecodeError:
            pass

    return meta


def _resolve_session_path(platform: str, session_id: str) -> Path | str:
    """Find the actual file path for a session ID."""
    files = _get_session_files(platform)
    if files is None:
        return f"Unknown platform: '{platform}'."

    # Try exact stem match
    for f in files:
        if f.stem == session_id or f.stem.startswith(session_id):
            return f

    # Try partial match
    for f in files:
        if session_id in f.stem or session_id in str(f):
            return f

    return f"Session '{session_id}' not found for platform '{platform}'. Use get_sessions() to list available sessions."


def _parse_session_messages(platform: str, path: Path) -> list[dict]:
    """Parse a session file into a list of messages."""
    cache_key = f"{platform}/{path.name}"
    if cache_key in _session_cache:
        return _session_cache[cache_key]

    messages = []

    try:
        for line in open(path, encoding="utf-8", errors="replace"):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue

            msg = _extract_message(platform, record)
            if msg:
                messages.append(msg)
    except Exception:
        pass

    _session_cache[cache_key] = messages
    return messages


def _extract_message(platform: str, record: dict) -> dict | None:
    """Extract a normalized message from a platform-specific record."""

    if platform == "openclaw":
        if record.get("type") != "message":
            return None
        msg = record.get("message", {})
        if not isinstance(msg, dict):
            return None
        role = msg.get("role", "")
        if role not in ("user", "assistant"):
            return None
        content = _extract_text_content(msg.get("content", ""))
        if not content or len(content) < 3:
            return None
        # Skip system noise
        if _is_system_noise(content):
            return None
        ts = _parse_ts(record.get("timestamp"))
        return {"role": role, "content": content, "timestamp": ts}

    elif platform == "claude_code":
        rec_type = record.get("type")
        if rec_type not in ("user", "assistant"):
            return None
        msg = record.get("message", {})
        if not isinstance(msg, dict):
            return None
        content = _extract_text_content(msg.get("content", ""))
        if not content or len(content) < 3:
            return None
        if _is_system_noise(content):
            return None
        ts = _parse_ts(record.get("timestamp"))
        return {"role": rec_type, "content": content, "timestamp": ts}

    elif platform == "codex_cli":
        if record.get("type") != "response_item":
            return None
        payload = record.get("payload", {})
        role = payload.get("role", "")
        if role not in ("user", "assistant"):
            return None
        content = _extract_text_content(payload.get("content", ""))
        if not content or len(content) < 3:
            return None
        if _is_system_noise(content):
            return None
        ts = _parse_ts(record.get("timestamp"))
        return {"role": role, "content": content, "timestamp": ts}

    # Generic fallback: try common message formats for unknown platforms
    role = record.get("role", "")
    if role in ("user", "assistant", "human", "ai"):
        role = "user" if role in ("user", "human") else "assistant"
        content = (
            _extract_text_content(record.get("content", ""))
            or _extract_text_content(record.get("text", ""))
            or _extract_text_content(record.get("message", ""))
        )
        if content and len(content) >= 3 and not _is_system_noise(content):
            ts = _parse_ts(record.get("timestamp") or record.get("created_at") or record.get("time"))
            return {"role": role, "content": content, "timestamp": ts}

    # Try nested message object
    msg = record.get("message", {})
    if isinstance(msg, dict):
        role = msg.get("role", "")
        if role in ("user", "assistant", "human", "ai"):
            role = "user" if role in ("user", "human") else "assistant"
            content = _extract_text_content(msg.get("content", ""))
            if content and len(content) >= 3 and not _is_system_noise(content):
                ts = _parse_ts(record.get("timestamp") or msg.get("timestamp"))
                return {"role": role, "content": content, "timestamp": ts}

    return None


def _extract_text_content(content) -> str:
    """Extract plain text from various content formats."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                btype = block.get("type", "")
                if btype in ("text", "input_text", "output_text"):
                    text = block.get("text", "")
                    if text:
                        parts.append(text)
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts).strip()
    return ""


_NOISE_PREFIXES = (
    "<system-reminder>", "<available-deferred-tools>", "<fast_mode_info>",
    "<task-notification", "<teammate-message", "<user-prompt-submit-hook",
    "Warning: apply_patch", "<environment_context>",
    "<command-name>", "<command-message>", "<command-args>",
    "<local-command-stdout>", "<local-command-caveat>",
    "Implement the following plan:",
    "# AGENTS.md", "<permissions",
)


def _is_system_noise(text: str) -> bool:
    """Check if text is system-injected noise."""
    prefix = text[:200]
    for p in _NOISE_PREFIXES:
        if prefix.startswith(p):
            return True
    if "HEARTBEAT" in prefix or "[cron:" in prefix:
        return True
    return False


def _parse_ts(ts) -> datetime | None:
    """Parse a timestamp string."""
    if not ts or not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


# ── Tool Registry ──

# LangChain @tool decorated tools (StructuredTool objects)
LANGCHAIN_TOOLS = [discover, list_files, read_file, get_sessions, read_session, get_summary, search]

# Name → tool mapping for legacy agent loop
TOOL_FUNCTIONS = {t.name: t for t in LANGCHAIN_TOOLS}


def get_langchain_tools():
    """Get all profiler tools as LangChain StructuredTool objects.

    Use with LangGraph's ToolNode:
        tool_node = ToolNode(get_langchain_tools())
    """
    return list(LANGCHAIN_TOOLS)


def execute_tool(name: str, args: dict) -> str:
    """Execute a tool by name with given arguments (legacy interface)."""
    t = TOOL_FUNCTIONS.get(name)
    if not t:
        return f"Unknown tool: '{name}'"

    try:
        return t.invoke(args)
    except TypeError as e:
        return f"Tool '{name}' argument error: {e}"
    except Exception as e:
        return f"Tool '{name}' execution error: {e}"
