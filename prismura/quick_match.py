"""Local quick-match pipeline for the public Prismura runtime."""

from __future__ import annotations

import json
import re
from pathlib import Path

from prismura import engine
from prismura.data import get_profiles_dir
from prismura.llm import call_llm

_ARGUE_CHECK_LIMIT = 4
_CONSTRAINT_WEIGHT_ORDER = {"high": 0, "medium": 1, "low": 2}
_CONSTRAINT_SECTION_ORDER = {
    "hard_red_flags": 0,
    "negative_preferences": 1,
    "positive_preferences": 2,
}


class QuickMatchError(Exception):
    """Raised when quick-match analysis cannot proceed."""


def run_quick_match(
    *,
    scene_name: str,
    target_path: Path,
    profile_name: str = "",
    goal: str | None = None,
    provider_id: str | None = None,
    target_name: str | None = None,
    progress=None,
) -> dict:
    scene = engine.load_scene(scene_name)
    final_goal = goal or scene.get("goal", "")

    profile_path = _resolve_profile_path(profile_name)
    if not profile_path:
        raise QuickMatchError("未找到画像，请先运行 prismura analyze 生成 self.md")

    profile_content = engine.load_file(profile_path)
    target_dir_str = str(target_path)
    display_name = target_name or target_path.name

    _progress(progress, "生成对方侧写...")
    target_profile_template = engine.load_prompt_template("prompts/target_profile_system.md")
    target_profile_prompt = engine.render_prompt(
        target_profile_template,
        {
            "scene_name": scene.get("name", scene_name),
            "goal": scene.get("goal", ""),
            "owner_context": goal or "（用户未提供额外背景信息）",
        },
    )
    target_content = engine.load_target(target_path)
    target_content.insert(
        0,
        {
            "type": "text",
            "text": "以下是对方的公开截图/资料，请进行深度行为侧写分析。",
        },
    )
    target_profile, used_provider = call_llm(
        system_prompt=target_profile_prompt,
        user_content=target_content,
        provider_id=provider_id,
        max_tokens=1800,
        target_dir=target_dir_str,
    )

    if not target_name:
        target_name = _extract_target_name(target_profile)
    display_name = target_name or display_name

    _progress(progress, "抽取我的匹配约束...")
    owner_constraints, used_provider = _extract_owner_constraints(
        profile_content=profile_content,
        scene=scene,
        scene_name=scene_name,
        final_goal=final_goal,
        provider_id=provider_id,
    )
    selected_constraints = _select_argue_constraints(owner_constraints)
    if not selected_constraints:
        raise QuickMatchError("owner constraints 为空，无法进行逐条匹配检查")

    constraint_checks = []
    for index, constraint in enumerate(selected_constraints, start=1):
        _progress(progress, f"逐条交叉检查 {index}/{len(selected_constraints)}...")
        check, used_provider = _run_constraint_check(
            constraint=constraint,
            target_profile=target_profile,
            scene=scene,
            provider_id=provider_id,
        )
        constraint_checks.append(check)

    _progress(progress, "聚合最终报告...")
    result, used_provider = _aggregate_argue_report(
        owner_constraints=owner_constraints,
        constraint_checks=constraint_checks,
        target_profile=target_profile,
        scene=scene,
        final_goal=final_goal,
        provider_id=provider_id,
    )

    config = {
        "provider": used_provider,
        "scene": scene_name,
        "scene_name": scene.get("name", scene_name),
        "goal": final_goal,
        "target": display_name,
        "pipeline": "argue_report_v1",
        "owner_constraints_count": len(_flatten_owner_constraints(owner_constraints)),
        "checked_constraints": [item.get("id") for item in selected_constraints],
    }
    report_path = engine.save_report(
        scene_name=scene_name,
        target_name=display_name,
        config=config,
        analysis=result,
        target_source=str(target_path),
    )

    return {
        "result": result,
        "target_profile": target_profile,
        "report_name": report_path.stem,
        "report": json.loads(report_path.read_text(encoding="utf-8")),
        "provider": used_provider,
    }


def _progress(callback, phase: str) -> None:
    if callback:
        callback(phase)


def _resolve_profile_path(profile_name: str) -> Path | None:
    safe = Path(profile_name or "self.md").name
    profiles_dir = get_profiles_dir()
    for candidate in (profiles_dir / safe, profiles_dir / f"{safe}.md"):
        if candidate.exists() and candidate.name != "template.md":
            return candidate
    fallback = profiles_dir / "self.md"
    if fallback.exists():
        return fallback
    profiles = [item for item in sorted(profiles_dir.glob("*.md")) if item.name != "template.md"]
    return profiles[0] if profiles else None


def _extract_target_name(profile_text: str) -> str:
    for line in (profile_text or "").split("\n")[:15]:
        line = line.strip()
        if not line.startswith("#"):
            continue
        clean = re.sub(r"^#+\s*", "", line)
        match = re.search(r"(?:行为)?侧写(?:报告)?[：:]\s*(.{1,10})", clean)
        if match:
            return match.group(1).strip()
        match = re.match(r"(.{1,10}?)(?:行为侧写|侧写)(?:报告)?", clean)
        if match and match.group(1).strip():
            return match.group(1).strip()
    return ""


def _extract_owner_constraints(
    *,
    profile_content: str,
    scene: dict,
    scene_name: str,
    final_goal: str,
    provider_id: str | None,
) -> tuple[dict, str]:
    template = engine.load_prompt_template("prompts/owner_constraints_system.md")
    prompt = engine.render_prompt(
        template,
        {
            "scene_name": scene.get("name", scene_name),
            "goal": final_goal,
            "owner_profile": profile_content,
        },
    )
    raw, used_provider = call_llm(
        system_prompt=prompt,
        user_content=(
            "请只基于主人画像抽取 owner constraints，严格输出合法 JSON。"
            f"当前 scene_id={scene_name}。"
        ),
        provider_id=provider_id,
        max_tokens=2200,
    )
    data = _extract_json_from_llm(raw)
    if not isinstance(data, dict):
        raise QuickMatchError("owner constraints 生成失败：模型未返回合法 JSON")
    return data, used_provider


def _flatten_owner_constraints(owner_constraints: dict) -> list[dict]:
    items = []
    for section in ("hard_red_flags", "negative_preferences", "positive_preferences"):
        for index, item in enumerate(owner_constraints.get(section, []) or []):
            if not isinstance(item, dict):
                continue
            constraint_id = str(item.get("id", "")).strip()
            if not constraint_id:
                continue
            normalized = dict(item)
            normalized["_section"] = section
            normalized["_index"] = index
            items.append(normalized)
    return items


def _select_argue_constraints(owner_constraints: dict, limit: int = _ARGUE_CHECK_LIMIT) -> list[dict]:
    items = _flatten_owner_constraints(owner_constraints)
    by_id = {str(item.get("id")): item for item in items}
    selected = []
    seen = set()

    for constraint_id in owner_constraints.get("top_constraint_ids", []) or []:
        constraint_id = str(constraint_id).strip()
        if constraint_id in by_id and constraint_id not in seen:
            selected.append(by_id[constraint_id])
            seen.add(constraint_id)
        if len(selected) >= limit:
            return selected

    remaining = [item for item in items if item.get("id") not in seen]
    remaining.sort(
        key=lambda item: (
            _CONSTRAINT_WEIGHT_ORDER.get(str(item.get("decision_weight", "")).lower(), 9),
            _CONSTRAINT_SECTION_ORDER.get(item.get("_section"), 9),
            item.get("_index", 999),
        )
    )
    selected.extend(remaining[:max(0, limit - len(selected))])
    return selected


def _run_constraint_check(
    *,
    constraint: dict,
    target_profile: str,
    scene: dict,
    provider_id: str | None,
) -> tuple[dict, str]:
    public_constraint = {key: value for key, value in constraint.items() if not key.startswith("_")}
    template = engine.load_prompt_template("prompts/constraint_check_system.md")
    prompt = engine.render_prompt(
        template,
        {
            "scene_name": scene.get("name", ""),
            "constraint_json": json.dumps(public_constraint, ensure_ascii=False, indent=2),
            "target_profile": target_profile,
        },
    )
    raw, used_provider = call_llm(
        system_prompt=prompt,
        user_content="请只检查这一个 owner constraint，严格输出合法 JSON。",
        provider_id=provider_id,
        max_tokens=1200,
    )
    data = _extract_json_from_llm(raw)
    if not isinstance(data, dict):
        raise QuickMatchError(
            f"constraint check {public_constraint.get('id', '')} 生成失败：模型未返回合法 JSON"
        )
    return data, used_provider


def _aggregate_argue_report(
    *,
    owner_constraints: dict,
    constraint_checks: list[dict],
    target_profile: str,
    scene: dict,
    final_goal: str,
    provider_id: str | None,
) -> tuple[str, str]:
    template = engine.load_prompt_template("prompts/argue_aggregate_system.md")
    prompt = engine.render_prompt(
        template,
        {
            "scene_name": scene.get("name", ""),
            "goal": final_goal,
            "owner_constraints_json": json.dumps(owner_constraints, ensure_ascii=False, indent=2),
            "constraint_checks_json": json.dumps(constraint_checks, ensure_ascii=False, indent=2),
            "target_profile": target_profile,
        },
    )
    return call_llm(
        system_prompt=prompt,
        user_content="请聚合这些独立检查结果，输出最终 Argue Report。",
        provider_id=provider_id,
        max_tokens=3200,
    )


def _extract_json_from_llm(text: str):
    clean = text.strip()
    if clean.startswith("```"):
        clean = re.sub(r"^```\w*\s*\n?", "", clean)
        clean = re.sub(r"\n?\s*```\s*$", "", clean)

    match = re.search(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    match = re.search(r'\{[\s\S]*"version"[\s\S]*\}', text)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    first = clean.find("{")
    last = clean.rfind("}")
    if first != -1 and last > first:
        try:
            return json.loads(clean[first:last + 1])
        except json.JSONDecodeError:
            pass

    if first != -1:
        repaired = _repair_truncated_json(clean[first:])
        if repaired:
            try:
                return json.loads(repaired)
            except json.JSONDecodeError:
                pass

    return None


def _repair_truncated_json(fragment: str) -> str | None:
    fragment = fragment.rstrip()
    if not fragment:
        return None

    in_string = False
    escape = False
    stack = []
    safe_points = []

    for index, char in enumerate(fragment):
        if escape:
            escape = False
            continue
        if char == "\\" and in_string:
            escape = True
            continue
        if char == '"':
            in_string = not in_string
            if not in_string:
                safe_points.append(index)
            continue
        if in_string:
            continue
        if char in ("{", "["):
            stack.append(char)
        elif char == "}":
            if stack and stack[-1] == "{":
                stack.pop()
            safe_points.append(index)
        elif char == "]":
            if stack and stack[-1] == "[":
                stack.pop()
            safe_points.append(index)
        elif char in (",", ":"):
            safe_points.append(index)
        elif char in (" ", "\n", "\r", "\t"):
            continue
        else:
            safe_points.append(index)

    if not stack and not in_string:
        return fragment

    for attempt in range(min(len(safe_points), 20)):
        index = safe_points[-(attempt + 1)]
        candidate = fragment[:index + 1].rstrip()
        if candidate.endswith(","):
            candidate = candidate[:-1]

        s_in_str = False
        s_esc = False
        s_stack = []
        for char in candidate:
            if s_esc:
                s_esc = False
                continue
            if char == "\\" and s_in_str:
                s_esc = True
                continue
            if char == '"':
                s_in_str = not s_in_str
                continue
            if s_in_str:
                continue
            if char == "{":
                s_stack.append("}")
            elif char == "[":
                s_stack.append("]")
            elif char in ("}", "]") and s_stack:
                s_stack.pop()

        if s_in_str:
            continue

        repaired = candidate + "".join(reversed(s_stack))
        try:
            json.loads(repaired)
            return repaired
        except json.JSONDecodeError:
            continue

    return None
