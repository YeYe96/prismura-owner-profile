"""Prismura local quick-match engine."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import yaml

from prismura.data import (
    get_bundled_dir,
    get_scenes_dir,
    get_prompts_dir,
    get_reports_dir,
)
from prismura.ingestion import load_target_blocks


_ANCHOR_RE = re.compile(r"<Target Anchor:\s*(.+?)>", re.IGNORECASE)
_METRICS_RE = re.compile(r"<!--\s*PRISMURA_METRICS\s*\n(.*?)\n\s*-->", re.DOTALL)


def extract_anchor(analysis: str) -> str:
    """从分析文本中提取 <Target Anchor: xxx> 标签作为报告标题。"""
    m = _ANCHOR_RE.search(analysis or "")
    return m.group(1).strip() if m else ""


def extract_metrics(analysis: str) -> dict | None:
    """从分析文本中提取 <!-- PRISMURA_METRICS ... --> JSON 块。"""
    m = _METRICS_RE.search(analysis or "")
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    return None


class EngineError(Exception):
    """引擎错误（替代原来的 sys.exit）。"""


def load_scene(scene_name: str) -> dict:
    """加载场景配置（YAML）。"""
    scene_path = get_scenes_dir() / f"{scene_name}.yaml"
    if not scene_path.exists():
        available = [f.stem for f in get_scenes_dir().glob("*.yaml")]
        raise EngineError(
            f"找不到场景 '{scene_name}'，可用场景：{', '.join(available)}")
    with open(scene_path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def list_scenes() -> list[dict]:
    """列出所有可用场景。"""
    scenes = []
    scenes_dir = get_scenes_dir()
    if not scenes_dir.exists():
        return scenes
    for f in sorted(scenes_dir.glob("*.yaml")):
        with open(f, encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh)
            scenes.append({"id": f.stem, **cfg})
    return scenes


def load_prompt_template(template_path: str) -> str:
    """加载 prompt 模板（MD）。template_path 相对于内置资源根目录。"""
    full_path = get_bundled_dir() / template_path
    if not full_path.exists():
        raise EngineError(f"找不到 prompt 模板 {full_path}")
    return full_path.read_text(encoding="utf-8")


def render_prompt(template: str, variables: dict) -> str:
    """渲染 prompt 模板，替换 {{变量名}} 占位符。"""
    result = template
    for key, value in variables.items():
        result = result.replace(f"{{{{{key}}}}}", str(value))
    return result


def load_target(target_path: Path) -> list:
    """加载目标信息，返回 Anthropic message content 列表。
    支持：文本、图片、PDF、Word、PowerPoint、Excel 及 Office 内嵌图片。"""
    try:
        return load_target_blocks(target_path)
    except FileNotFoundError as exc:
        raise EngineError(str(exc)) from exc


def load_file(path: Path) -> str:
    """加载文本文件。"""
    if not path.exists():
        raise EngineError(f"找不到文件 {path}")
    return path.read_text(encoding="utf-8")


def save_report(scene_name: str, target_name: str, config: dict,
                analysis: str, target_source: str) -> Path:
    """保存分析报告到 reports 目录，返回报告路径。"""
    reports_dir = get_reports_dir()
    reports_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_target = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+", "_", target_name or "target").strip("._")
    report_name = f"{scene_name}_{safe_target or 'target'}_{ts}"
    report_path = reports_dir / f"{report_name}.json"

    title = extract_anchor(analysis)
    metrics = extract_metrics(analysis)

    output = {
        "timestamp": datetime.now().isoformat(),
        "title": title,
        "metrics": metrics,
        "config": config,
        "target_info_source": target_source,
        "analysis": analysis,
    }
    report_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    return report_path
