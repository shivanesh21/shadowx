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
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import backend.run_manager as rm_mod
import backend.database as db_mod
import backend.sse as sse_mod
import pipeline.orchestrator as orch_mod
from pipeline.orchestrator import BudgetConfig, Orchestrator, Stage
from shadow.core.agent import AgentResult
from shadow.core.llm import (
    FakeLLMProvider,
    GeminiProvider,
    LLMTransientError,
    classify_retryable,
    format_duration,
    model_min_interval_s,
    parse_retry_delay_s,
    resolve_api_keys,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_gemini_response(text: str = "ok") -> SimpleNamespace:
    """Minimal stand-in for a google-genai GenerateContentResponse."""
    part = SimpleNamespace(text=text, function_call=None)
    content = SimpleNamespace(parts=[part])
    return SimpleNamespace(candidates=[SimpleNamespace(content=content, finish_reason="STOP")])


def _thinking_truncated_response() -> SimpleNamespace:
    """What a thinking model returns when it spent the whole cap on reasoning."""
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=None, finish_reason="MAX_TOKENS")],
        usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=0),
    )


class _FakeModels:
    """Records calls and replays a scripted list of exceptions / responses."""

    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.calls = 0
        self.last_kwargs: dict = {}

    def generate_content(self, **kwargs):
        self.calls += 1
        self.last_kwargs = kwargs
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


def test_daily_quota_hint_keeps_hours_and_minutes():
    """
    The real free-tier 429 says "Please retry in 2h39m6.9s". Reading only the
    trailing seconds would retry a daily quota in six seconds, forever.
    """
    text = (
        "429 RESOURCE_EXHAUSTED. Quota exceeded for metric: "
        "generativelanguage.googleapis.com/generate_content_free_tier_requests, "
        "limit: 20. Please retry in 2h39m6.925147159s."
    )
    assert parse_retry_delay_s(text) == pytest.approx(9546.925, rel=1e-6)


def test_duration_is_human_readable():
    assert format_duration(45) == "45s"
    assert format_duration(125) == "2m05s"
    assert format_duration(9546) == "2h39m"


class _QuotaExhausted(Exception):
    """A 429 whose retry hint is hours away — i.e. a daily quota, not a spike."""

    code = 429


def test_multi_hour_quota_fails_fast_instead_of_sleeping():
    """A daily quota must surface immediately so the run can be resumed later."""
    quota = _QuotaExhausted(
        "429 RESOURCE_EXHAUSTED. Please retry in 2h39m6.925147159s."
    )
    provider, models = _provider_with_script([quota, quota, quota], initial_backoff=0.01)

    started = time.time()
    with pytest.raises(LLMTransientError) as info:
        provider.generate(contents=[])

    assert time.time() - started < 2.0, "must not sleep out a multi-hour quota"
    assert models.calls == 1
    assert "2h39m" in str(info.value)
    assert info.value.status_code == 429
    assert info.value.reset_in_s == pytest.approx(9546.925, rel=1e-6)


def test_stage_is_not_retried_when_the_reset_is_beyond_the_budget(tmp_path: Path):
    """Retrying a stage against a daily quota burns the run budget for nothing."""
    orchestrator = Orchestrator(
        idea="Build an App",
        run_id="run_daily_quota",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
        budget=BudgetConfig(max_wall_time_s=300.0),
    )

    def always_quota() -> bool:
        raise LLMTransientError("limit resets in about 2h39m", reset_in_s=9546.0)

    ok, details = orchestrator._run_stage_with_recovery(Stage.ANALYSIS, always_quota)

    assert ok is False
    assert details["retryable"] is True
    assert details["reset_in_s"] == pytest.approx(9546.0)
    assert details["stage"] == "ANALYSIS"


class _ReadError(Exception):
    """Same class name httpx uses for a dropped socket."""


def test_dropped_connection_is_retryable():
    exc = _ReadError("An existing connection was forcibly closed by the remote host")
    assert classify_retryable(exc) is True


def test_wrapped_winsock_error_is_retryable():
    """httpx wraps WinError 10054 in a plain ReadError; the cause chain matters."""
    try:
        try:
            inner = OSError(10054, "socket reset")
            inner.winerror = 10054  # type: ignore[attr-defined]
            raise inner
        except OSError as os_err:
            raise RuntimeError("send failed") from os_err
    except RuntimeError as wrapped:
        assert classify_retryable(wrapped) is True


def test_transport_error_is_retried_then_succeeds():
    provider, models = _provider_with_script(
        [_ReadError("connection aborted"), _fake_gemini_response("back online")],
        initial_backoff=0.01,
    )

    resp = provider.generate(contents=[])

    assert resp.text == "back online"
    assert models.calls == 2


def test_thinking_truncation_grows_output_cap():
    """A reply cut off by hidden thinking is retried with a larger output cap."""
    provider, models = _provider_with_script(
        [_thinking_truncated_response(), _fake_gemini_response("the answer")],
        initial_backoff=0.01,
    )

    resp = provider.generate(contents=[], max_output_tokens=900)

    assert resp.text == "the answer"
    assert models.calls == 2
    assert models.last_kwargs["config"].max_output_tokens == 1800


def test_thinking_truncation_is_bounded():
    """Two growth retries, then return the empty reply rather than looping forever."""
    provider, models = _provider_with_script(
        [_thinking_truncated_response() for _ in range(6)],
        initial_backoff=0.01,
    )

    resp = provider.generate(contents=[], max_output_tokens=900)

    assert resp.text == ""
    assert models.calls == 3  # 1 + _MAX_GROWTH_RETRIES


def test_lite_models_never_receive_a_thinking_config():
    """gemini-3.5-flash-lite answers 400 to *any* thinkingConfig, even budget 0."""
    provider, models = _provider_with_script([_fake_gemini_response("ok")])

    resp = provider.generate(contents=[], model="gemini-3.5-flash-lite", thinking_budget=0)

    assert resp.text == "ok"
    assert models.last_kwargs["config"].thinking_config is None


def test_other_models_still_receive_a_thinking_config():
    """The knob must not be globally disabled just because lite models reject it."""
    provider, models = _provider_with_script([_fake_gemini_response("ok")])

    provider.generate(contents=[], model="gemini-3.5-flash", thinking_budget=256)

    assert models.last_kwargs["config"].thinking_config is not None


class _InvalidArgument(Exception):
    """What the lite tier returns for a thinkingConfig: a bare 400."""

    status_code = 400


def test_generic_400_drops_thinking_and_retries():
    """
    The rejection message does not contain 'thinking', so a status-only check is
    needed — otherwise the whole stage dies on a config the model simply ignores.
    """
    provider, models = _provider_with_script(
        [
            _InvalidArgument("400 INVALID_ARGUMENT. Request contains an invalid argument."),
            _fake_gemini_response("recovered"),
        ],
        initial_backoff=0.01,
    )

    resp = provider.generate(contents=[], model="gemini-3.9-flash", thinking_budget=0)

    assert resp.text == "recovered"
    assert models.calls == 2
    assert models.last_kwargs["config"].thinking_config is None


def test_lite_requests_are_paced_under_the_per_minute_limit():
    """
    The free tier allows 15 requests/minute; one run needs ~20, so calls must be spaced.
    A 429 costs ~46s and a stage retry, which is far worse than a 4s pause.
    """
    interval = model_min_interval_s("gemini-3.5-flash-lite")
    assert interval == pytest.approx(60 / 15 + 0.2)
    assert model_min_interval_s("gemini-unknown-model") == 0.0


def test_pacing_waits_between_consecutive_calls(monkeypatch):
    provider, models = _provider_with_script(
        [_fake_gemini_response("one"), _fake_gemini_response("two")]
    )
    clock = {"now": 1000.0}
    slept: list[float] = []

    def fake_monotonic() -> float:
        return clock["now"]

    def fake_sleep(seconds: float) -> None:
        slept.append(seconds)
        clock["now"] += seconds

    monkeypatch.setattr("shadow.core.llm.time.monotonic", fake_monotonic)
    monkeypatch.setattr("shadow.core.llm.time.sleep", fake_sleep)

    provider.generate(contents=[], model="gemini-3.5-flash-lite")
    provider.generate(contents=[], model="gemini-3.5-flash-lite")

    assert models.calls == 2
    assert slept == [pytest.approx(model_min_interval_s("gemini-3.5-flash-lite"))]


# ---------------------------------------------------------------------------
# Multi-key rotation (separate Google projects = separate quotas)
# ---------------------------------------------------------------------------

class _QuotaExceeded(Exception):
    """A 429 as the SDK surfaces it: an exception with a status attribute."""

    status_code = 429


def _provider_with_keys(scripts: list[list]) -> tuple[GeminiProvider, list[_FakeModels]]:
    provider = GeminiProvider(api_keys=[f"key-{i}" for i in range(len(scripts))])
    models = [_FakeModels(script) for script in scripts]
    provider.clients = [SimpleNamespace(models=m) for m in models]
    return provider, models


def test_resolve_api_keys_reads_extra_projects(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "primary")
    monkeypatch.setenv("GEMINI_API_KEY_2", "second")
    monkeypatch.setenv("GEMINI_API_KEY_3", "third")
    monkeypatch.delenv("GEMINI_API_KEY_4", raising=False)

    assert resolve_api_keys() == ["primary", "second", "third"]


def test_explicit_foreign_key_never_pulls_the_env_pool(monkeypatch):
    """
    Unit tests inject a fake key; it must not inherit the real env pool or the suite
    would silently start calling the network.
    """
    monkeypatch.setenv("GEMINI_API_KEY", "primary")
    monkeypatch.setenv("GEMINI_API_KEY_2", "second")
    monkeypatch.delenv("GEMINI_API_KEY_3", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY_4", raising=False)

    assert resolve_api_keys("test-key") == ["test-key"]
    assert resolve_api_keys("primary") == ["primary", "second"]


def test_rotation_spreads_calls_across_keys(monkeypatch):
    monkeypatch.setattr("shadow.core.llm.model_min_interval_s", lambda model: 0.0)
    provider, models = _provider_with_keys([[], [], []])

    for _ in range(4):
        provider.generate(contents=[], model="gemini-3.5-flash-lite")

    # Round-robin: key 1 takes the wrap-around call.
    assert [m.calls for m in models] == [2, 1, 1]


def test_rate_limited_key_rotates_to_the_next(monkeypatch):
    monkeypatch.setattr("shadow.core.llm.model_min_interval_s", lambda model: 0.0)
    provider, models = _provider_with_keys(
        [[_QuotaExceeded("429 RESOURCE_EXHAUSTED. Please retry in 5s.")], []]
    )

    resp = provider.generate(contents=[], model="gemini-3.5-flash-lite")

    assert resp.text == "ok"
    assert [m.calls for m in models] == [1, 1]


def test_daily_quota_on_one_key_falls_back_to_another(monkeypatch):
    """A daily limit on one project must not fail the run while another key has quota."""
    monkeypatch.setattr("shadow.core.llm.model_min_interval_s", lambda model: 0.0)
    provider, models = _provider_with_keys(
        [[_QuotaExceeded("429 RESOURCE_EXHAUSTED. Please retry in 2h39m6.9s.")], []]
    )

    resp = provider.generate(contents=[], model="gemini-3.5-flash-lite")

    assert resp.text == "ok"
    assert [m.calls for m in models] == [1, 1]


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


def test_deadline_stop_is_not_retried(tmp_path: Path):
    """Retrying after a deadline stop is a no-op: the clock is already past the limit."""
    orchestrator = Orchestrator(
        idea="Build an App",
        run_id="run_fatal_stop",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
    )

    deadline_stop = AgentResult(
        agent_name="Analyst",
        summary="",
        stop_reason="Stage 'ANALYSIS' deadline exceeded (79.3s > 45.0s)",
    )
    clean_stop = AgentResult(agent_name="Analyst", summary="", stop_reason="")

    assert orchestrator._fatal_stop(deadline_stop) is True
    assert orchestrator._fatal_stop(clean_stop) is False


def test_deadline_stop_with_valid_artifacts_is_accepted(tmp_path: Path):
    """A stage that wrote its deliverables but ran out of clock must not fail."""
    orchestrator = Orchestrator(
        idea="Build an App",
        run_id="run_concluded",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
    )
    stopped = AgentResult(
        agent_name="Analyst",
        summary="requirements written",
        stop_reason="Stage 'ANALYSIS' deadline exceeded (79.3s > 45.0s)",
    )
    assert orchestrator._stage_concluded(stopped) is True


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
