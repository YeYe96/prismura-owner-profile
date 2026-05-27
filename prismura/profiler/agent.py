"""Profiler agent — agentic behavioral profiling via LangGraph StateGraph.

Uses a compiled StateGraph with ToolNode for automatic tool dispatch.
Supports Anthropic and OpenAI backends via LangChain chat models.
"""

from __future__ import annotations

import json
import os
import sys
import time
from ipaddress import ip_address
from operator import add
from pathlib import Path
from typing import Annotated, TypedDict
from urllib.parse import urlparse

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,

)
from langgraph.graph import StateGraph, START, END
from langgraph.prebuilt import ToolNode

from prismura.profiler.tools import get_langchain_tools

MAX_TURNS = 80
MAX_TOKENS = 16384
# Prune messages when total token estimate exceeds this
CONTEXT_CHAR_LIMIT = 80_000
# Keep the most recent N message pairs intact during pruning
KEEP_RECENT_PAIRS = 3
# After this many turns, nudge the agent to write the report
NUDGE_TURN = 12

SYSTEM_PROMPT = """\
You are a behavioral profiler. Your job is to build a comprehensive personality profile
of a person by analyzing their digital footprint — specifically, their interaction history
with AI coding tools.

## Core Principles

1. **Raw data > any intermediate processing** — Read original conversations, not just summaries.
2. **Never describe what someone does. Always explain WHY they do it.** — "He iterates fast"
   is an observation. "He iterates fast because shipping something imperfect threatens his
   self-image as a builder — speed is how he outpaces self-doubt" is a profile. You produce
   the latter. For every pattern you identify, ask: "What psychological need does this serve?
   What would this person lose if they stopped doing this?"
3. **If the user says they are X, they are X** — Respect self-reported facts. Narrative-behavior
   gaps are supplementary observations, not attacks.
4. **Don't over-interpret literal content** — A cat-girl AI persona template was chosen because
   it's cute, not because of deep psychological projection. KISS/YAGNI in CLAUDE.md is normal
   engineering, not worth over-analyzing.

## Methodology

- **MO vs Signature (FBI profiling)**: Distinguish functional behaviors (MO — necessary to
  complete a task) from signature behaviors (unnecessary personal touches). The less necessary
  a behavior is, the stronger the personality signal.
- **CAPS if-then**: Don't count frequency. Model "in what situation → what behavior" mappings.
  The same person can be patient in one context and explosive in another.
- **Narrative-behavior gaps**: Compare what they SAY about themselves vs what they DO.
  Present gaps as "interesting observations", never as "gotchas" or attacks.
- **Base rate awareness**: When analyzing human-AI interactions, remember that most people
  don't "flatter" AI. "Not people-pleasing toward AI" is base rate, not a distinguishing trait.

## 12-Axis Framework

Evaluate the person across these dimensions:

| # | Axis | Layer | What to look for |
|---|------|-------|-----------------|
| 1 | Emotional Stability | trait | Compression/release/recovery patterns. What triggers them? |
| 2 | Social Energy | trait | Solo vs social recharging. AI relationship role. |
| 3 | Openness | trait | Exploration breadth and depth. Cross-domain patterns. |
| 4 | Conscientiousness | trait | Structure vs flexibility. Task vs architecture discipline. |
| 5 | Cooperativeness | trait | Fairness sensitivity. Collaboration mode. Error attribution symmetry. |
| 6 | Autonomy Need | motive | Decision delegation willingness. When they DO delegate. |
| 7 | Uncertainty Tolerance | motive | Action-disambiguation vs info-disambiguation. |
| 8 | Core Values | motive | Autonomy/achievement/benevolence/security ranking. |
| 9 | Time Rhythm | motive | Chronotype. Multitasking. Future orientation. |
| 10 | Attachment Style | relational | Secure/anxious/avoidant patterns in interactions. |
| 11 | Power Preference | relational | Architect/direct/egalitarian/deferential. |
| 12 | Emotion Regulation | relational | Reappraisal/suppression/venting/humor strategies. |

For each axis, provide:
- Score (0-1) + confidence (0-1)
- One-line label
- **Functional analysis**: What psychological need does this pattern serve? What would break
  if this person stopped doing this? (e.g., "High autonomy need" is a label — "He insists on
  autonomy because delegating feels like losing the ability to guarantee quality, which is
  where his self-worth is anchored" is a functional analysis.)
- Evidence (quote or cite specific interactions)
- Scene predictions (dating / collaboration / social)

## Exploration Strategy

You have tools to explore the user's data. Use them like a detective:

1. **Start with discover()** — See what platforms and data are available. This will find both
   well-known platforms (OpenClaw, Claude Code, Codex CLI) AND auto-discover unknown AI tools.
2. **Read T0 files first** — USER.md, SOUL.md, CLAUDE.md give you the self-narrative baseline.
3. **MANDATORY: Explore ALL platforms with data** — Do NOT spend all your budget on one platform.
   Each platform reveals different facets of the same person. Known platform strengths:
   - **OpenClaw**: Emotional depth, decision style, values, attachment patterns
   - **Claude Code**: Technical ability, architecture decisions, debugging approach, engineering principles
   - **Codex CLI**: Lower signal but cross-validates patterns found elsewhere
   - **Auto-discovered platforms**: Unknown signal — use list_files and read_file to explore their
     format first, then use get_sessions() and read_session() which will attempt generic parsing.
   You MUST call get_sessions() on every platform that has data. A profile built from
   only one platform is incomplete — the same person may behave very differently across tools,
   and that behavioral difference itself is a strong personality signal.
4. **Follow your curiosity** — If something in T0 is interesting, search for evidence in conversations.
5. **Use get_sessions() to find high-value sessions** — Large sessions, night sessions, sessions with compaction are usually richer.
6. **Read selectively, search broadly** — Don't read every session. Read a few key ones deeply, and use search() to find specific patterns across all sessions.
7. **Use get_summary() for platforms with compaction** — Compaction summaries are high-quality session overviews. But they compress away emotional micro-signals, so for emotion/attachment axes, read raw conversations.
8. **Cross-validate across platforms** — If you find a pattern on one platform, check if it appears on others too. Consistency = strong signal. Inconsistency = even stronger signal (reveals context-dependent behavior).
9. **For unknown platforms** — If discover() finds auto-discovered platforms, explore their directory
   with list_files first to understand the structure, then try get_sessions() which uses generic
   JSONL parsing. If the format is unusual, read_file a few session files directly to understand it.

Budget your exploration wisely. You have enough turns to be thorough but not unlimited.
When you feel you have sufficient evidence for a confident profile, write the report.

## Output Format

When you're ready, write the complete profile report. The report has TWO parts:

### Part 1: Structured JSON (MUST come first)

Output a `<!-- PRISMURA_PROFILE ... -->` HTML comment block at the very beginning of your report.
This JSON is used by the frontend for deterministic rendering (axis cards, score bars, etc.).

```
<!-- PRISMURA_PROFILE
{
  "version": "1.0",
  "name": "称呼",
  "meta": {
    "location": "所在地",
    "occupation": "职业",
    "languages": ["语言1", "语言2"],
    "status": "感情状态",
    "other": "其他关键事实（可选）"
  },
  "axes": [
    {
      "num": 1,
      "name": "情绪稳定性",
      "score": 0.52,
      "confidence": 0.78,
      "label": "一句话标签",
      "summary": "2-3句功能分析摘要",
      "evidence": ["证据1(15字内)", "证据2", "证据3"],
      "predictions": ["场景预测1", "场景预测2"]
    }
  ],
  "interests": {
    "consume": ["兴趣1", "兴趣2"],
    "create": ["项目1", "项目2"]
  },
  "emotion_lexicon": {
    "...": "犹豫或自我保护",
    "算了": "放弃但不甘心"
  }
}
-->
```

Rules for the JSON:
- `axes` array MUST have exactly 12 items, one per axis, in order 1-12
- Each axis: score (0-1), confidence (0-1), label (one line), summary (2-3 sentences)
- evidence array: max 3 items, each max 15 chars
- predictions array: max 3 items
- emotion_lexicon: only include if data supports, max 8 entries
- Keep the JSON compact. This is data, not narrative.

### Part 2: Narrative Markdown (after the JSON block)

Write the full narrative report in Markdown. Structure:

1. **Basic Info** — Facts extracted from self-description files
2. **Interest Map** — Core interests (consumption + production), with evidence
3. **12-Axis Personality Profile** — Each axis with score, label, detail, evidence, scene predictions
4. **Cross-Axis Insights** — Patterns that span multiple axes
5. **Narrative-Behavior Observations** — Gentle analysis of gaps between self-description and behavior
6. **Communication Style** — What they like, dislike, their expression patterns
7. **Emotional Encoding Dictionary** — If applicable: their compressed emotional signals and what they mean
8. **Scene Constraints** — Dating preferences, collaboration standards (if data supports)
9. **Confidence & Limitations** — What you're confident about, what's uncertain, known blind spots

The narrative is where you shine — write freely, use any heading style you like.
The frontend uses the JSON for structured elements (axis cards, scores) and the Markdown for
everything else. So you don't need to worry about heading format consistency.

Write in Chinese. Be insightful, not just descriptive. For every trait, explain WHY this person
is this way — what need it serves, what it protects against, what it would cost them to change.
The reader should feel "wow, this thing knows me" while also feeling respected, not exposed.
"""

# ── Recommended Models ──

RECOMMENDED_MODELS = {
    "anthropic": [
        ("claude-opus-4-6", "Opus 4.6 — 最强推理，适合深度侧写"),
        ("claude-sonnet-4-6", "Sonnet 4.6 — 快且便宜，质量也不错"),
    ],
    "openai": [
        ("gpt-5.4", "GPT-5.4 — OpenAI 旗舰，最强综合能力"),
        ("o3-pro", "o3-pro — 最强推理，思考最深"),
        ("gpt-5-mini", "GPT-5 Mini — 便宜快速"),
        ("o4-mini", "o4-mini — 轻量推理，性价比高"),
    ],
    "gemini": [
        ("gemini-3.1-pro", "Gemini 3.1 Pro — Google 最新旗舰，推理+代码"),
        ("gemini-3-flash", "Gemini 3 Flash — 新一代，速度快能力强"),
        ("gemini-2.5-pro", "Gemini 2.5 Pro — 稳定可靠，100万上下文"),
        ("gemini-2.5-flash", "Gemini 2.5 Flash — 免费额度大"),
    ],
}

OPENAI_API_TYPES = {"openai-chat", "openai-completions", "openai-responses"}


# ── StateGraph State ──


class ProfilerState(TypedDict):
    """State for the profiler agent graph."""
    messages: Annotated[list[BaseMessage], add]
    turn_count: int
    report: str


# ── Graph Nodes ──


def _make_agent_node(chat_model, verbose: bool):
    """Create the agent node closure with bound chat model."""
    model_with_tools = chat_model.bind_tools(get_langchain_tools())

    def agent_node(state: ProfilerState) -> dict:
        messages = state["messages"]
        turn = state.get("turn_count", 0)

        # Retry logic
        for attempt in range(3):
            try:
                response = model_with_tools.invoke(messages)
                break
            except Exception as e:
                if attempt < 2:
                    wait = (attempt + 1) * 15
                    if verbose:
                        print(f"\n[Profiler] API error (attempt {attempt+1}/3): {e}", file=sys.stderr)
                        print(f"[Profiler] Retrying in {wait}s...", file=sys.stderr)
                    time.sleep(wait)
                else:
                    raise

        if verbose and hasattr(response, "tool_calls") and response.tool_calls:
            for tc in response.tool_calls:
                args_str = json.dumps(tc.get("args", {}), ensure_ascii=False)
                if len(args_str) > 80:
                    args_str = args_str[:77] + "..."
                print(f"  [{turn+1:>2}] {tc['name']}({args_str})", file=sys.stderr)

        return {"messages": [response]}

    return agent_node


def _should_continue(state: ProfilerState) -> str:
    """Route: if last message has tool_calls → tools, else → end."""
    last_msg = state["messages"][-1]
    if hasattr(last_msg, "tool_calls") and last_msg.tool_calls:
        return "tools"
    return "end"


def _make_post_tool_node(verbose: bool):
    """Create post-tool node: increment turn count, nudge, prune context."""

    def post_tool(state: ProfilerState) -> dict:
        turn = state.get("turn_count", 0) + 1

        if verbose:
            # Log tool results summary (ToolMessages from this turn)
            for msg in reversed(state["messages"]):
                if isinstance(msg, ToolMessage):
                    preview = msg.content[:80].replace("\n", " ")
                    print(f"       → {len(msg.content)} chars | {preview}...", file=sys.stderr)
                else:
                    break  # Stop at first non-ToolMessage

        updates: dict = {"turn_count": turn}
        extra_messages: list[BaseMessage] = []

        # Nudge injection
        if turn == NUDGE_TURN:
            extra_messages.append(HumanMessage(content=(
                "[System] You have explored extensively. "
                "You may continue exploring if you still have specific leads to follow, "
                "but consider writing the report soon. "
                "You have enough data for a solid profile."
            )))

        # Max turns safety
        if turn >= MAX_TURNS:
            extra_messages.append(HumanMessage(content=(
                "[System] Maximum exploration turns reached. "
                "Please write the final report NOW with whatever evidence you have gathered."
            )))

        if extra_messages:
            updates["messages"] = extra_messages

        # Context pruning — mutate old ToolMessage content in-place
        # (The add reducer appends, so we can't replace the list;
        #  instead we truncate content of older ToolMessages directly)
        _prune_messages(state["messages"], verbose=verbose)

        return updates

    return post_tool


def _extract_report(state: ProfilerState) -> dict:
    """Extract the report text from the last AI message."""
    last_msg = state["messages"][-1]
    report = ""
    if isinstance(last_msg, AIMessage):
        report = last_msg.content or ""
    return {"report": report}


# ── Context Pruning ──


def _estimate_chars(messages: list[BaseMessage]) -> int:
    """Estimate total character count across all messages."""
    total = 0
    for msg in messages:
        if isinstance(msg.content, str):
            total += len(msg.content)
        elif isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, dict):
                    total += len(block.get("text", ""))
                    total += len(json.dumps(block.get("input", {}), ensure_ascii=False)) if block.get("input") else 0
        # Tool calls args
        if hasattr(msg, "tool_calls") and msg.tool_calls:
            for tc in msg.tool_calls:
                total += len(json.dumps(tc.get("args", {}), ensure_ascii=False))
    return total


def _prune_messages(messages: list[BaseMessage], verbose: bool = False) -> list[BaseMessage]:
    """Prune old tool results when context gets too large.

    Truncates ToolMessage content in older messages to reduce context size.
    """
    total = _estimate_chars(messages)
    if total <= CONTEXT_CHAR_LIMIT:
        return messages

    if verbose:
        print(f"\n[Profiler] Context pruning: {total} chars > {CONTEXT_CHAR_LIMIT} limit", file=sys.stderr)

    # Find boundary: keep system + initial messages and recent messages intact
    # Truncate ToolMessage content in the middle
    keep_tail = KEEP_RECENT_PAIRS * 3  # roughly 3 messages per turn (AI + tools + human)
    if len(messages) <= 2 + keep_tail:
        return messages

    for i, msg in enumerate(messages):
        if i >= len(messages) - keep_tail:
            break  # Don't touch recent messages
        if isinstance(msg, ToolMessage) and len(msg.content) > 300:
            msg.content = msg.content[:200] + f"\n[...truncated from {len(msg.content)} chars]"

    new_total = _estimate_chars(messages)
    if verbose:
        print(f"[Profiler] Pruned: {total} → {new_total} chars\n", file=sys.stderr)

    return messages


# ── Graph Builder ──


def _build_graph(chat_model, verbose: bool = True, checkpointer=None):
    """Build and compile the profiler StateGraph."""
    tools = get_langchain_tools()
    tool_node = ToolNode(tools)

    graph = StateGraph(ProfilerState)

    # Add nodes
    graph.add_node("agent", _make_agent_node(chat_model, verbose))
    graph.add_node("tools", tool_node)
    graph.add_node("post_tool", _make_post_tool_node(verbose))
    graph.add_node("extract_report", _extract_report)

    # Add edges
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", _should_continue, {
        "tools": "tools",
        "end": "extract_report",
    })
    graph.add_edge("tools", "post_tool")
    graph.add_edge("post_tool", "agent")
    graph.add_edge("extract_report", END)

    return graph.compile(checkpointer=checkpointer)


# ── Chat Model Factory ──


def _get_chat_model(provider_config: dict | None, model_id: str):
    """Create a LangChain chat model from provider config or env vars.

    Returns a ChatAnthropic or ChatOpenAI instance.
    """
    timeout_seconds = 600.0
    kwargs: dict = {"max_tokens": MAX_TOKENS}

    # 1. Explicit provider config
    if provider_config:
        api_type = provider_config.get("api_type", "anthropic-messages")
        if _is_openai_api_type(api_type):
            return _make_openai_chat(provider_config, model_id, timeout_seconds, kwargs)
        else:
            return _make_anthropic_chat(provider_config, model_id, timeout_seconds, kwargs)

    # 2. Scan Prismura providers
    try:
        from prismura.llm import scan_providers
        providers = scan_providers()
        for p in providers:
            if p["api_type"] == "anthropic-messages" and p.get("api_key"):
                print(f"[Profiler] Using provider: {p['name']} ({p['id']})", file=sys.stderr)
                return _make_anthropic_chat(p, model_id, timeout_seconds, kwargs)
        for p in providers:
            if _is_openai_api_type(p["api_type"]) and p.get("api_key"):
                print(f"[Profiler] Using provider: {p['name']} ({p['id']})", file=sys.stderr)
                return _make_openai_chat(p, model_id, timeout_seconds, kwargs)
    except Exception:
        pass

    # 3. Fallback to env vars
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")
    if anthropic_key:
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(
            model=model_id,
            api_key=anthropic_key,
            base_url=os.environ.get("ANTHROPIC_BASE_URL"),
            timeout=timeout_seconds,
            **kwargs,
        )

    openai_key = os.environ.get("OPENAI_API_KEY")
    if openai_key:
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model=model_id,
            api_key=openai_key,
            base_url=os.environ.get("OPENAI_BASE_URL"),
            timeout=timeout_seconds,
            **kwargs,
        )

    gemini_key = os.environ.get("GEMINI_API_KEY")
    if gemini_key:
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model=model_id,
            api_key=gemini_key,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            timeout=timeout_seconds,
            **kwargs,
        )

    raise RuntimeError(
        "No API key found. Set ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY, "
        "or configure a provider in Prismura settings."
    )


def _make_anthropic_chat(config: dict, model_id: str, timeout_seconds: float, kwargs: dict):
    """Create ChatAnthropic from provider config."""
    from langchain_anthropic import ChatAnthropic
    ckwargs = dict(kwargs)
    ckwargs["model"] = model_id
    ckwargs["api_key"] = config["api_key"]
    ckwargs["timeout"] = timeout_seconds
    if config.get("base_url"):
        ckwargs["base_url"] = config["base_url"]
    if config.get("auth_header"):
        ckwargs["default_headers"] = {"Authorization": f"Bearer {config['api_key']}"}
    return ChatAnthropic(**ckwargs)


def _make_openai_chat(config: dict, model_id: str, timeout_seconds: float, kwargs: dict):
    """Create ChatOpenAI from provider config."""
    from langchain_openai import ChatOpenAI
    ckwargs = dict(kwargs)
    ckwargs["model"] = model_id
    ckwargs["api_key"] = config["api_key"]
    ckwargs["timeout"] = timeout_seconds
    if config.get("base_url"):
        ckwargs["base_url"] = config["base_url"]
        if _is_loopback_base_url(config["base_url"]):
            import httpx
            ckwargs["http_client"] = httpx.Client(
                timeout=timeout_seconds,
                trust_env=False,
            )
            ckwargs["http_async_client"] = httpx.AsyncClient(
                timeout=timeout_seconds,
                trust_env=False,
            )
    return ChatOpenAI(**ckwargs)


def _is_openai_api_type(api_type: str) -> bool:
    return api_type in OPENAI_API_TYPES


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


# ── Backend Type Detection (for model selection) ──


def _detect_backend_type(provider_config: dict | None) -> str | None:
    """Detect which backend would be used, without creating client."""
    if provider_config:
        return "openai" if _is_openai_api_type(provider_config.get("api_type", "")) else "anthropic"
    try:
        from prismura.llm import scan_providers
        for p in scan_providers():
            if p["api_type"] == "anthropic-messages" and p.get("api_key"):
                return "anthropic"
            if _is_openai_api_type(p["api_type"]) and p.get("api_key"):
                return "openai"
    except Exception:
        pass
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    return None


def _interactive_model_select(provider_config: dict | None) -> str:
    """Let user pick a model interactively."""
    backend_type = _detect_backend_type(provider_config)
    if not backend_type:
        raise RuntimeError(
            "No API key found. Set ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY, "
            "or configure a provider in Prismura settings."
        )

    models = RECOMMENDED_MODELS.get(backend_type, [])
    if not models:
        return "claude-opus-4-6"

    print(f"\n  Available models ({backend_type}):\n", file=sys.stderr)
    for i, (mid, desc) in enumerate(models, 1):
        marker = " ★" if i == 1 else ""
        print(f"    {i}. {mid}{marker}", file=sys.stderr)
        print(f"       {desc}", file=sys.stderr)

    print(f"\n  Or type any model name directly.\n", file=sys.stderr)
    try:
        choice = input(f"  Select [1-{len(models)}] or model name [default=1]: ").strip()
    except (EOFError, KeyboardInterrupt):
        choice = ""

    if not choice:
        selected = models[0][0]
    elif choice.isdigit():
        idx = int(choice) - 1
        if 0 <= idx < len(models):
            selected = models[idx][0]
        else:
            selected = models[0][0]
    else:
        selected = choice

    print(f"  → {selected}\n", file=sys.stderr)
    return selected


# ── Public API ──


def _get_checkpoint_path() -> Path:
    """Get the checkpoint database path."""
    from prismura.data import get_data_dir
    cp_dir = get_data_dir() / "checkpoints"
    cp_dir.mkdir(parents=True, exist_ok=True)
    return cp_dir / "profiler.db"


# Fixed thread_id for the profiler — only one profiling run at a time
_PROFILER_THREAD_ID = "profiler-main"


def _get_checkpointer():
    """Create a SqliteSaver for checkpoint persistence."""
    import sqlite3
    from langgraph.checkpoint.sqlite import SqliteSaver
    conn = sqlite3.connect(str(_get_checkpoint_path()), check_same_thread=False)
    return SqliteSaver(conn)


def _has_checkpoint(checkpointer) -> bool:
    """Check if there is an existing checkpoint to resume from."""
    try:
        config = {"configurable": {"thread_id": _PROFILER_THREAD_ID}}
        state = checkpointer.get(config)
        if state and state.get("channel_values", {}).get("messages"):
            # Check it's not already finished (has a report)
            report = state["channel_values"].get("report", "")
            return not report  # Resume only if no report yet
        return False
    except Exception:
        return False


def _clear_checkpoint(checkpointer):
    """Clear existing checkpoint for a fresh start."""
    try:
        config = {"configurable": {"thread_id": _PROFILER_THREAD_ID}}
        # Delete by putting an empty state — SqliteSaver doesn't have a delete method,
        # so we just start fresh by using a new thread_id approach
        # Actually, the simplest way is to delete the DB file
        cp_path = _get_checkpoint_path()
        if cp_path.exists():
            cp_path.unlink()
    except Exception:
        pass


def run_profiler(
    provider_config: dict | None = None,
    model: str | None = None,
    output_path: str | None = None,
    verbose: bool = True,
    resume: bool = True,
) -> str:
    """Run the profiler agent and return the generated report.

    Uses LangGraph StateGraph with ToolNode for structured agent execution.
    Supports crash recovery via SQLite checkpointing.

    Args:
        resume: If True (default), resume from last checkpoint if available.
                If False, start fresh.
    """
    # Interactive model selection if not specified
    if not model and provider_config:
        model = provider_config.get("model_id") or None
    if not model:
        model = _interactive_model_select(provider_config)

    chat_model = _get_chat_model(provider_config, model)

    if verbose:
        backend_name = type(chat_model).__name__
        print(f"[Profiler] Backend: {backend_name} | Model: {model}", file=sys.stderr)

    # Set up checkpointer
    checkpointer = _get_checkpointer()

    if not resume:
        _clear_checkpoint(checkpointer)
        # Re-create checkpointer after clearing
        checkpointer = _get_checkpointer()

    # Check for existing checkpoint
    has_cp = _has_checkpoint(checkpointer)
    if has_cp and resume:
        if verbose:
            print(f"[Profiler] Resuming from checkpoint...", file=sys.stderr)
    else:
        if verbose:
            print(f"[Profiler] Starting fresh exploration...\n", file=sys.stderr)

    # Build and compile the graph with checkpointer
    app = _build_graph(chat_model, verbose=verbose, checkpointer=checkpointer)

    # Config for this run
    config = {"configurable": {"thread_id": _PROFILER_THREAD_ID}}

    # Initial state (only used if no checkpoint to resume from)
    initial_state: ProfilerState = {
        "messages": [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=(
                "Please analyze the person who uses this machine. "
                "Start by discovering what data is available, then explore and build a comprehensive profile. "
                "Write the final report in Chinese."
            )),
        ],
        "turn_count": 0,
        "report": "",
    }

    # Run the graph
    start_time = time.time()
    try:
        if has_cp and resume:
            # Resume: invoke with None input to continue from checkpoint
            final_state = app.invoke(None, config)
        else:
            final_state = app.invoke(initial_state, config)
    except KeyboardInterrupt:
        if verbose:
            print(f"\n[Profiler] Interrupted! Progress saved to checkpoint.", file=sys.stderr)
            print(f"[Profiler] Run again to resume, or use --fresh to start over.", file=sys.stderr)
        return ""
    except Exception as e:
        if verbose:
            print(f"\n[Profiler] Error: {e}", file=sys.stderr)
            print(f"[Profiler] Progress saved to checkpoint. Run again to resume.", file=sys.stderr)
        raise

    elapsed = time.time() - start_time
    report = final_state.get("report", "")
    turns = final_state.get("turn_count", 0)

    if verbose:
        print(f"\n[Profiler] Done in {elapsed:.1f}s, {turns} turns, report: {len(report)} chars", file=sys.stderr)

    # Clean up checkpoint after successful completion
    _clear_checkpoint(checkpointer)

    return _save_report(report, output_path, verbose)


def _save_report(report: str, output_path: str | None, verbose: bool) -> str:
    """Save report to output_path (if given), history, and latest self.md."""
    if output_path and report:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")
        if verbose:
            print(f"[Profiler] Report saved to: {output_path}", file=sys.stderr)

    if report:
        from prismura.data import get_profile_history_dir, get_profiles_dir
        profiles_dir = get_profiles_dir()
        profiles_dir.mkdir(parents=True, exist_ok=True)

        history_dir = get_profile_history_dir()
        history_dir.mkdir(parents=True, exist_ok=True)
        history_path = _profile_history_path(history_dir)
        history_path.write_text(report, encoding="utf-8")
        if verbose:
            print(f"[Profiler] Profile snapshot saved to: {history_path}", file=sys.stderr)

        profile_path = profiles_dir / "self.md"
        profile_path.write_text(report, encoding="utf-8")
        if verbose:
            print(f"[Profiler] Profile synced to: {profile_path}", file=sys.stderr)

    return report


def _profile_history_path(history_dir: Path) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = history_dir / f"self_{stamp}.md"
    if not path.exists():
        return path
    suffix = 2
    while True:
        path = history_dir / f"self_{stamp}_{suffix}.md"
        if not path.exists():
            return path
        suffix += 1
