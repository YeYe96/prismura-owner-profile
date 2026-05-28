"""Flask app for the public local Prismura runtime."""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from prismura import engine
from prismura.data import (
    get_profile_history_dir,
    get_profiles_dir,
    get_reports_dir,
    get_targets_dir,
)
from prismura.llm import scan_providers
from prismura.quick_match import QuickMatchError, run_quick_match
from prismura.settings import get_default_provider

_analysis_tasks: dict[str, dict] = {}


def create_app() -> Flask:
    pkg_dir = Path(__file__).parent
    app = Flask(
        __name__,
        template_folder=str(pkg_dir / "templates"),
        static_folder=str(pkg_dir / "static"),
    )

    @app.route("/")
    @app.route("/profiles")
    def profiles():
        return render_template("profile_view.html")

    @app.route("/match")
    def match():
        return render_template("match.html")

    @app.route("/reports")
    def reports():
        return render_template("reports_immersive.html")

    @app.route("/api/scenes")
    def get_scenes():
        scenes = [scene for scene in engine.list_scenes() if scene.get("id") != "b2a"]
        return jsonify(scenes)

    @app.route("/api/profiles")
    def get_profiles():
        result = {"personal": [], "history": [], "brand": []}
        profile_dir = get_profiles_dir()
        history_dir = get_profile_history_dir()

        profile_dir.mkdir(parents=True, exist_ok=True)
        history_dir.mkdir(parents=True, exist_ok=True)

        for path in sorted(profile_dir.glob("*.md")):
            if path.name == "template.md":
                continue
            result["personal"].append(_profile_item(path, "personal"))

        history_files = sorted(
            history_dir.glob("*.md"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for path in history_files:
            result["history"].append(_profile_item(path, "history"))

        return jsonify(result)

    @app.route("/api/profiles/<name>")
    def get_profile(name: str):
        profile_type = request.args.get("type", "personal")
        base = get_profile_history_dir() if profile_type == "history" else get_profiles_dir()
        path = _profile_path(base, name)
        if not path.exists():
            return jsonify({"error": f"profile not found: {Path(name).name}"}), 404
        return jsonify({
            "name": path.stem,
            "filename": path.name,
            "type": profile_type,
            "content": path.read_text(encoding="utf-8"),
            "modified": datetime.fromtimestamp(path.stat().st_mtime).isoformat(),
        })

    @app.route("/api/upload/target", methods=["POST"])
    def upload_target():
        files = request.files.getlist("files")
        if not files:
            return jsonify({"ok": False, "error": "没有文件"}), 400

        folder_name = request.form.get("name") or f"upload_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        safe_folder = _safe_name(folder_name) or "upload"
        target_dir = get_targets_dir() / safe_folder
        target_dir.mkdir(parents=True, exist_ok=True)

        saved = []
        for file_item in files:
            if not file_item.filename:
                continue
            safe_file = _safe_name(file_item.filename)
            if not safe_file:
                continue
            file_item.save(str(target_dir / safe_file))
            saved.append(safe_file)

        if not saved:
            return jsonify({"ok": False, "error": "没有可保存的文件"}), 400
        return jsonify({"ok": True, "folder": safe_folder, "files": saved, "path": str(target_dir)})

    @app.route("/api/analysis/run", methods=["POST"])
    def run_analysis():
        data = request.get_json(silent=True) or {}
        scene = str(data.get("scene", "")).strip()
        target = str(data.get("target", "")).strip()
        profile_name = str(data.get("profile_a", "")).strip()
        goal = str(data.get("goal", "")).strip()
        target_name = str(data.get("target_name", "")).strip()
        provider_id = str(data.get("provider", "")).strip() or get_default_provider(scene)

        if not scene or not target:
            return jsonify({"ok": False, "error": "场景和目标不能为空"}), 400

        try:
            target_path = _resolve_target_path(target, goal)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

        task_id = str(uuid.uuid4())[:8]
        _analysis_tasks[task_id] = {
            "id": task_id,
            "type": "quick_match",
            "status": "queued",
            "phase": "等待开始...",
            "scene": scene,
            "target": str(target_path),
            "provider": provider_id or "auto",
            "created_at": datetime.now().isoformat(),
        }

        thread = threading.Thread(
            target=_run_quick_match_task,
            args=(task_id, scene, target_path, profile_name, goal, provider_id, target_name),
            daemon=True,
        )
        thread.start()
        return jsonify({"ok": True, "task_id": task_id})

    @app.route("/api/profiles/analyze", methods=["POST"])
    def analyze_profile():
        data = request.get_json(silent=True) or {}
        model = str(data.get("model", "")).strip() or None
        provider_id = str(data.get("provider", "")).strip() or get_default_provider()
        provider_config = None
        if provider_id:
            provider_config = next(
                (item for item in scan_providers() if item["id"] == provider_id),
                None,
            )
            if provider_config and not model:
                model = provider_config.get("model_id") or None

        task_id = str(uuid.uuid4())[:8]
        _analysis_tasks[task_id] = {
            "id": task_id,
            "type": "profiler",
            "status": "running",
            "model": model or "auto",
            "provider": provider_config["id"] if provider_config else "auto",
            "created_at": datetime.now().isoformat(),
        }

        thread = threading.Thread(
            target=_run_profiler,
            args=(task_id, provider_config, model),
            daemon=True,
        )
        thread.start()
        return jsonify({"ok": True, "task_id": task_id})

    @app.route("/api/analysis/status/<task_id>")
    def analysis_status(task_id: str):
        task = _analysis_tasks.get(task_id)
        if not task:
            return jsonify({"error": "task not found"}), 404
        return jsonify(task)

    @app.route("/api/reports")
    def get_reports():
        reports_dir = get_reports_dir()
        reports_dir.mkdir(parents=True, exist_ok=True)
        reports = []
        for path in sorted(reports_dir.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            analysis = data.get("analysis", "")
            metrics = data.get("metrics") or engine.extract_metrics(analysis)
            preview = re.sub(r"<!--\s*PRISMURA_METRICS[\s\S]*?-->\s*", "", analysis).strip()
            title = data.get("title") or engine.extract_anchor(preview)
            if not title:
                config = data.get("config") or {}
                target_label = config.get("target", "")
                if target_label and target_label.startswith("upload_"):
                    target_label = ""
                verdict = (metrics or {}).get("verdict", "")
                score = (metrics or {}).get("match_score")
                parts = [item for item in (target_label, verdict, f"{score}/10" if score else "") if item]
                title = " · ".join(parts) if parts else path.stem
            reports.append({
                "name": path.stem,
                "filename": path.name,
                "timestamp": data.get("timestamp", ""),
                "title": title,
                "metrics": metrics,
                "config": data.get("config", {}),
                "preview": (preview[:200] + "...") if len(preview) > 200 else preview,
            })
        return jsonify(reports)

    @app.route("/api/reports/<name>")
    def get_report(name: str):
        safe = _safe_name(name)
        path = get_reports_dir() / safe
        if not path.name.endswith(".json"):
            path = path.with_suffix(".json")
        if not path.exists():
            return jsonify({"error": f"报告不存在: {safe}"}), 404
        return jsonify(json.loads(path.read_text(encoding="utf-8")))

    return app


def _run_profiler(task_id: str, provider_config: dict | None, model: str | None) -> None:
    task = _analysis_tasks[task_id]
    try:
        from prismura.profiler.agent import run_profiler

        report = run_profiler(
            provider_config=provider_config,
            model=model,
            verbose=False,
        )
        task["status"] = "completed"
        task["result"] = report[:500]
        task["completed_at"] = datetime.now().isoformat()
    except Exception as exc:  # pragma: no cover - background task surface
        task["status"] = "error"
        task["error"] = str(exc)[:500]


def _run_quick_match_task(
    task_id: str,
    scene: str,
    target_path: Path,
    profile_name: str,
    goal: str,
    provider_id: str | None,
    target_name: str,
) -> None:
    task = _analysis_tasks[task_id]
    task["status"] = "running"
    task["phase"] = "生成对方侧写..."
    task["started_at"] = datetime.now().isoformat()
    try:
        result = run_quick_match(
            scene_name=scene,
            target_path=target_path,
            profile_name=profile_name,
            goal=goal or None,
            provider_id=provider_id,
            target_name=target_name or None,
            progress=lambda phase: task.update({"phase": phase}),
        )
        task["status"] = "completed"
        task["phase"] = "完成"
        task.update(result)
        task["completed_at"] = datetime.now().isoformat()
    except (QuickMatchError, engine.EngineError) as exc:
        task["status"] = "error"
        task["error"] = str(exc)[:500]
    except Exception as exc:  # pragma: no cover - background task surface
        task["status"] = "error"
        task["error"] = str(exc)[:500]


def _resolve_target_path(target: str, goal: str) -> Path:
    targets_dir = get_targets_dir()
    targets_dir.mkdir(parents=True, exist_ok=True)
    if target == "__text__":
        if not goal:
            raise ValueError("请上传资料或填写描述")
        folder = targets_dir / f"text_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "description.md").write_text(goal, encoding="utf-8")
        return folder

    safe = _safe_name(target)
    if not safe:
        raise ValueError("目标路径无效")
    path = targets_dir / safe
    if not path.exists():
        raise ValueError(f"目标资料不存在: {safe}")
    return path


def _profile_item(path: Path, profile_type: str) -> dict:
    stat = path.stat()
    return {
        "name": path.stem,
        "filename": path.name,
        "type": profile_type,
        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
        "size": stat.st_size,
        "preview": path.read_text(encoding="utf-8")[:200],
    }


def _profile_path(base: Path, name: str) -> Path:
    safe = Path(name or "").name
    if not safe:
        safe = "self"
    return base / safe if safe.endswith(".md") else base / f"{safe}.md"


def _safe_name(name: str) -> str:
    value = Path(name or "").name.strip()
    value = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+", "_", value)
    return value.strip("._")
