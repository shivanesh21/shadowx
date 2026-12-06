"""
test_exporter.py — Unit tests for post-run workspace export and launch.bat generation.
"""

from pathlib import Path
import json
import pytest

from backend.exporter import (
    slugify_idea,
    detect_entry_command,
    export_run_workspace,
)


def test_slugify_idea():
    assert slugify_idea("Build a Calculator App!") == "build_a_calculator_app"
    assert slugify_idea("   ") == "shadowx_app"
    assert len(slugify_idea("a" * 80)) <= 36


def test_detect_entry_command_prefers_design_and_finds_calculator(tmp_path: Path):
    ws = tmp_path / "workspace"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "calculator.py").write_text(
        'def main():\n    print("calc")\n\nif __name__ == "__main__":\n    main()\n',
        encoding="utf-8",
    )
    assert detect_entry_command(ws) == 'python "src\\calculator.py"'

    (ws / "src" / "__main__.py").write_text("print('pkg')\n", encoding="utf-8")
    assert detect_entry_command(ws) == "python -m src"

    (ws / "docs").mkdir()
    (ws / "src" / "cli.py").write_text("print('cli')\n", encoding="utf-8")
    (ws / "docs" / "design.json").write_text(
        json.dumps({"modules": [{"file_path": "src/cli.py"}]}),
        encoding="utf-8",
    )
    assert detect_entry_command(ws) == 'python "src\\cli.py"'


def test_export_run_workspace_copies_clean_files_and_writes_launch_bat(tmp_path: Path):
    ws = tmp_path / "workspace"
    (ws / "src" / "__pycache__").mkdir(parents=True)
    (ws / ".git").mkdir()
    (ws / "docs").mkdir()
    (ws / "tests").mkdir()

    (ws / "src" / "calculator.py").write_text(
        'if __name__ == "__main__":\n    print("ready")\n',
        encoding="utf-8",
    )
    (ws / "src" / "__pycache__" / "calculator.cpython-314.pyc").write_bytes(b"\x00")
    (ws / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (ws / "docs" / "design.md").write_text("# Design\n", encoding="utf-8")
    (ws / "tests" / "test_calc.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    (ws / "README.md").write_text("# Calculator\n", encoding="utf-8")

    out_root = tmp_path / "desktop_apps"
    result = export_run_workspace(
        workspace=ws,
        output_dir=out_root,
        idea="calculator app on desktop",
        run_id="run_abc123",
    )

    dest = Path(result["exported_path"])
    assert dest == (out_root / "calculator_app_on_desktop_run_abc123").resolve()
    assert (dest / "src" / "calculator.py").is_file()
    assert (dest / "docs" / "design.md").is_file()
    assert (dest / "tests" / "test_calc.py").is_file()
    assert (dest / "README.md").is_file()
    assert not (dest / ".git").exists()
    assert not (dest / "src" / "__pycache__").exists()

    launch = Path(result["launch_script"])
    assert launch.is_file()
    bat_text = launch.read_text(encoding="utf-8")
    assert 'python "src\\calculator.py"' in bat_text
    assert 'cd /d "%~dp0"' in bat_text


def test_export_missing_workspace_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        export_run_workspace(tmp_path / "missing", tmp_path / "out", "demo", "run_x")
