"""Profiles-only Flask app for the public owner profile runtime."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from prismura.data import get_profile_history_dir, get_profiles_dir
from prismura.llm import scan_providers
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
        return jsonify({"task_id": task_id})

    @app.route("/api/analysis/status/<task_id>")
    def analysis_status(task_id: str):
        task = _analysis_tasks.get(task_id)
        if not task:
            return jsonify({"error": "task not found"}), 404
        return jsonify(task)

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
