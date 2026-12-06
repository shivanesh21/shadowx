"""
exporter.py — Export a completed run workspace to a user-specified directory.

Why this lives outside the agent tool sandbox:
AGENTS.md requires every AI agent tool call to resolve strictly inside
runs/<run_id>/workspace/. Exporting happens only *after* a run completes (or
on explicit user request) so users get a clean, runnable app folder plus a
double-clickable launch.bat at their chosen destination without weakening sandbox
boundaries during execution.
"""

from __future__ import annotations
import json
import re
import shutil
from pathlib import Path
from typing import Optional

DEFAULT_EXPORT_DIR = Path.home() / "Desktop" / "shadowx-apps"

_SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules"}


def slugify_idea(idea: str, max_len: int = 36) -> str:
    """Turn a free-form product idea into a safe directory name prefix."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (idea or "").strip().lower()).strip("_")
    if not cleaned:
        return "shadowx_app"
    return cleaned[:max_len].strip("_") or "shadowx_app"


def detect_entry_command(workspace: Path) -> str:
    """
    Determine the Python command that launches the built application.

    Checks Architect-declared entry modules first, then standard entry filenames,
    and finally scans src/*.py for an executable __main__ block or main().
    """
    candidates = [
        "src/__main__.py",
        "src/main.py",
        "main.py",
        "src/cli.py",
        "cli.py",
        "src/app.py",
        "app.py",
    ]

    declared: list[str] = []
    design_file = workspace / "docs" / "design.json"
    if design_file.is_file():
        try:
            design = json.loads(design_file.read_text(encoding="utf-8"))
            declared = [
                str(m.get("file_path", "")).replace("\\", "/")
                for m in design.get("modules", [])
            ]
        except Exception:
            pass

    ordered = [p for p in candidates if p in declared] + candidates
    for rel in ordered:
        if not (workspace / rel).is_file():
            continue
        if rel.endswith("__main__.py"):
            package = rel.rsplit("/", 1)[0].replace("/", ".")
            return f"python -m {package}"
        win_rel = rel.replace("/", "\\")
        return f'python "{win_rel}"'

    # Fall back to any non-package Python file under src/ with a main entry point.
    src_dir = workspace / "src"
    if src_dir.is_dir():
        py_files = sorted(
            p for p in src_dir.glob("*.py")
            if p.name != "__init__.py" and p.is_file()
        )
        for p in py_files:
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            if '__name__ == "__main__"' in text or "__name__ == '__main__'" in text or "def main(" in text:
                rel = str(p.relative_to(workspace)).replace("/", "\\")
                return f'python "{rel}"'
        if py_files:
            rel = str(py_files[0].relative_to(workspace)).replace("/", "\\")
            return f'python "{rel}"'

    return ""


def _ignore_filter(_src: str, names: list[str]) -> set[str]:
    """Exclude VCS, bytecode cache, and environment directories when copying."""
    return {n for n in names if n in _SKIP_DIRS or n.endswith(".pyc")}


def export_run_workspace(
    workspace: Path,
    output_dir: Optional[str | Path],
    idea: str,
    run_id: str,
) -> dict[str, str]:
    """
    Copy clean project files from a run workspace to `<output_dir>/<slug>_<run_id>`
    and write a double-clickable Windows `launch.bat`.
    """
    if not workspace.is_dir():
        raise FileNotFoundError(f"Workspace directory not found: {workspace}")

    raw_dir = str(output_dir).strip() if output_dir is not None else ""
    base_dir = Path(raw_dir).expanduser() if raw_dir else DEFAULT_EXPORT_DIR
    base_dir.mkdir(parents=True, exist_ok=True)

    folder_name = f"{slugify_idea(idea)}_{run_id}"
    dest = (base_dir / folder_name).resolve()

    shutil.copytree(workspace, dest, ignore=_ignore_filter, dirs_exist_ok=True)

    entry_cmd = detect_entry_command(dest)
    launch_path = dest / "launch.bat"
    if entry_cmd:
        bat_lines = [
            "@echo off",
            "setlocal",
            'cd /d "%~dp0"',
            'set "PYTHONPATH=%~dp0"',
            f"echo Launching {idea or run_id}...",
            entry_cmd,
            "if errorlevel 1 (",
            "    echo.",
            "    echo Application exited with an error.",
            "    pause",
            ")",
        ]
    else:
        bat_lines = [
            "@echo off",
            'cd /d "%~dp0"',
            "echo No runnable Python entry point was detected in this workspace.",
            "echo Check README.md for usage instructions.",
            "pause",
        ]
    launch_path.write_text("\r\n".join(bat_lines) + "\r\n", encoding="utf-8")

    return {
        "exported_path": str(dest),
        "launch_script": str(launch_path),
        "entry_command": entry_cmd,
    }
