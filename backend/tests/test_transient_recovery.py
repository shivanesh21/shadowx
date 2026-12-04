"""
test_transient_recovery.py — Behaviour when the model endpoint is overloaded.

Why these tests exist: a live run died with "503 UNAVAILABLE" from Gemini. That is
a capacity spike, not a defect in the generated code, so the factory must retry a
bounded number of times, then stop with a *resumable* error instead of pretending
the run itself failed.

Coverage:
  - classify_retryable / parse_retry_delay_s helpers
  - GeminiProvider retries a 503 and succeeds on the next attempt
  - GeminiProvider raises LLMTransientError once retries are exhausted
  - Non-transient errors (400) are not retried
  - Orchestrator retries a stage once after LLMTransientError
  - Orchestrator stops cleanly when there is no wall-clock budget to retry
  - POST /runs/{id}/resume re-enters at the first incomplete stage
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import backend.run_manager as rm_mod
import backend.database as db_mod
import backend.sse as sse_mod
import pipeline.orchestrator as orch_mod
from pipeline.orchestrator import BudgetConfig, Orchestrator, Stage
from shadow.core.llm import (
    FakeLLMProvider,
    GeminiProvider,
    LLMTransientError,
    classify_retryable,
    parse_retry_delay_s,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_gemini_response(text: str = "ok") -> SimpleNamespace:
    """Minimal stand-in for a google-genai GenerateContentResponse."""
    part = SimpleNamespace(text=text, function_call=None)
    content = SimpleNamespace(parts=[part])
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)])


class _FakeModels:
    """Records calls and replays a scripted list of exceptions / responses."""

    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.calls = 0

    def generate_content(self, **kwargs):
        self.calls += 1
        item = self.script.pop(0) if self.script else _fake_gemini_response()
        if isinstance(item, Exception):
            raise item
        return item


def _provider_with_script(script: list, **kwargs) -> tuple[GeminiProvider, _FakeModels]:
    provider = GeminiProvider(api_key="test-key", **kwargs)
    models = _FakeModels(script)
    provider.client = SimpleNamespace(models=models)
    return provider, models


# ---------------------------------------------------------------------------
# Retry classification
# ---------------------------------------------------------------------------

def test_503_is_retryable():
    exc = Exception("503 UNAVAILABLE. This model is currently experiencing high demand.")
    assert classify_retryable(exc) is True


def test_bad_request_is_not_retryable():
    assert classify_retryable(Exception("400 INVALID_ARGUMENT: bad schema")) is False


def test_retry_delay_is_parsed_from_server_hint():
    assert parse_retry_delay_s("Please retry in 12.5s.") == 12.5
    assert parse_retry_delay_s("'retryDelay': '8s'") == 8.0
    assert parse_retry_delay_s("no hint here") is None


# ---------------------------------------------------------------------------
# Provider-level retry
# ---------------------------------------------------------------------------

def test_provider_recovers_after_one_503():
    provider, models = _provider_with_script(
        [Exception("503 UNAVAILABLE: high demand"), _fake_gemini_response("recovered")],
        initial_backoff=0.01,
    )

    resp = provider.generate(contents=[])

    assert resp.text == "recovered"
    assert models.calls == 2


def test_provider_raises_transient_error_when_retries_exhausted():
    provider, models = _provider_with_script(
        [Exception("503 UNAVAILABLE") for _ in range(5)],
        max_retries=1,
        initial_backoff=0.01,
    )

    with pytest.raises(LLMTransientError) as info:
        provider.generate(contents=[])

    assert info.value.status_code == 503 or "503" in str(info.value)
    assert models.calls == 2  # 1 attempt + 1 retry


def test_provider_does_not_retry_client_errors():
    provider, models = _provider_with_script([Exception("400 INVALID_ARGUMENT")])

    with pytest.raises(Exception, match="400"):
        provider.generate(contents=[])

    assert models.calls == 1


# ---------------------------------------------------------------------------
# Stage-level recovery
# ---------------------------------------------------------------------------

def test_stage_is_retried_once_after_transient_error(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(orch_mod, "RECOVERY_BACKOFF_S", 0.0)

    orchestrator = Orchestrator(
        idea="Build an App",
        run_id="run_stage_recovery",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
        budget=BudgetConfig(max_wall_time_s=300.0),
    )

    calls = {"n": 0}

    def flaky_stage() -> bool:
        calls["n"] += 1
        if calls["n"] == 1:
            raise LLMTransientError("503 UNAVAILABLE", status_code=503, attempts=4)
        return True

    ok, details = orchestrator._run_stage_with_recovery(Stage.ANALYSIS, flaky_stage)

    assert ok is True
    assert details == {}
    assert calls["n"] == 2


def test_stage_stops_resumably_without_budget(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(orch_mod, "RECOVERY_BACKOFF_S", 0.0)

    orchestrator = Orchestrator(
        idea="Build an App",
        run_id="run_stage_no_budget",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
        budget=BudgetConfig(max_wall_time_s=1.0),
    )

    def always_unavailable() -> bool:
        raise LLMTransientError("503 UNAVAILABLE", status_code=503, attempts=4)

    ok, details = orchestrator._run_stage_with_recovery(Stage.ANALYSIS, always_unavailable)

    assert ok is False
    assert details["retryable"] is True
    assert details["stage"] == "ANALYSIS"


def test_failed_stage_writes_error_into_state(tmp_path: Path):
    orchestrator = Orchestrator(
        idea="Build an App",
        run_id="run_state_error",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
    )
    orchestrator.context.update_stage(Stage.FAILED, {"reason": "model unavailable"})

    state = json.loads(orchestrator.context.state_file.read_text(encoding="utf-8"))
    assert state["status"] == "failed"
    assert state["error"] == "model unavailable"

    # Starting a new stage clears the stale error so a resume looks healthy again.
    orchestrator.context.update_stage(Stage.CODING)
    state = json.loads(orchestrator.context.state_file.read_text(encoding="utf-8"))
    assert "error" not in state


# ---------------------------------------------------------------------------
# Resume endpoint
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(rm_mod, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(sse_mod, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "test.db")
    import backend.main as main_mod
    monkeypatch.setattr(main_mod, "RUNS_DIR", tmp_path / "runs")
    db_mod.init_db()
    rm_mod.reset_state()
    yield
    rm_mod.reset_state()


@pytest.fixture()
def client():
    from backend.main import app
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def _write_state(run_id: str, checkpoints: dict[str, str]) -> Path:
    run_dir = rm_mod.RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "state.json").write_text(json.dumps({
        "run_id": run_id,
        "idea": "Build a CLI todo app",
        "current_stage": "FAILED",
        "status": "failed",
        "error": "503 UNAVAILABLE",
        "complexity": "easy",
        "checkpoints": checkpoints,
        "created_at": 1.0,
    }), encoding="utf-8")
    return run_dir


def test_resume_continues_at_first_incomplete_stage(client, monkeypatch):
    _write_state("run_resume_me", {"ANALYSIS": "abc123"})

    started = threading.Event()
    captured: dict = {}

    def _stub_pipeline(run_id, idea, gates, budget, start_time, use_fake, resume_from=None):
        captured.update(run_id=run_id, resume_from=resume_from, complexity=budget.complexity)
        started.set()

    monkeypatch.setattr(rm_mod, "_run_pipeline", _stub_pipeline)

    resp = client.post("/runs/run_resume_me/resume")

    assert resp.status_code == 200
    assert resp.json()["status"] == "resuming"
    assert started.wait(timeout=2.0)
    assert captured["run_id"] == "run_resume_me"
    assert captured["resume_from"] == "DESIGN"
    assert captured["complexity"] == "easy"


def test_resume_flips_state_back_to_running(client, monkeypatch):
    """The SSE stream closes on a terminal status, so resume must clear it first."""
    _write_state("run_flip", {"ANALYSIS": "abc123"})
    monkeypatch.setattr(rm_mod, "_run_pipeline", lambda *a, **k: None)

    resp = client.post("/runs/run_flip/resume")
    assert resp.status_code == 200

    state = json.loads((rm_mod.RUNS_DIR / "run_flip" / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "running"
    assert state["current_stage"] == "DESIGN"
    assert "error" not in state


def test_resume_unknown_run_returns_404(client):
    resp = client.post("/runs/ghost-run/resume")
    assert resp.status_code == 404


def test_resume_completed_run_returns_409(client):
    _write_state(
        "run_complete",
        {stage: "sha" for stage in ["ANALYSIS", "DESIGN", "CODING", "TESTING", "REVIEW", "DOCS"]},
    )

    resp = client.post("/runs/run_complete/resume")

    assert resp.status_code == 409
    assert "nothing to resume" in resp.json()["detail"]
