"""
test_estimator.py — Tests for task complexity presets and time estimation.
"""

import pytest
from pipeline.estimator import (
    COMPLEXITY_PRESETS,
    estimate_task,
    _heuristic_estimate,
)
from pipeline.orchestrator import BudgetConfig, Orchestrator
from backend.run_manager import start_run, reset_state
from shadow.core.llm import FakeLLMProvider, LLMResponse, TokenUsage


def test_complexity_presets_structure():
    """Verify all 3 presets have required fields and sensible limits."""
    assert "easy" in COMPLEXITY_PRESETS
    assert "medium" in COMPLEXITY_PRESETS
    assert "hard" in COMPLEXITY_PRESETS

    easy = COMPLEXITY_PRESETS["easy"]
    medium = COMPLEXITY_PRESETS["medium"]
    hard = COMPLEXITY_PRESETS["hard"]

    # Target times ascending
    assert easy["target_seconds"] <= 300
    assert medium["target_seconds"] <= 450
    assert hard["target_seconds"] <= 600

    # Token budgets ascending
    assert easy["max_run_tokens"] < medium["max_run_tokens"] < hard["max_run_tokens"]

    # Steps & debug iterations budgets
    assert easy["max_steps_per_stage"] == 5
    assert easy["max_debug_iterations"] is None
    assert medium["max_debug_iterations"] is None
    assert hard["max_debug_iterations"] is None

    # Scope directives exist
    assert "EASY" in easy["scope_prompt"]
    assert "MEDIUM" in medium["scope_prompt"]
    assert "HARD" in hard["scope_prompt"]


def test_heuristic_estimation_simple_idea():
    """Simple ideas should get low complexity score and easy/medium recommendation."""
    res = _heuristic_estimate("Simple CLI calculator")
    assert res["task_complexity_score"] <= 4
    assert res["recommended_complexity"] in ("easy", "medium")
    assert res["estimated_files"] <= 2


def test_heuristic_estimation_complex_idea():
    """Complex ideas with distributed/database/auth should score higher."""
    res = _heuristic_estimate("Distributed async rate limiter engine with sqlite persistence and jwt auth")
    assert res["task_complexity_score"] >= 6
    assert res["recommended_complexity"] == "hard"
    assert res["estimated_files"] >= 3


def test_estimate_task_with_fake_llm():
    """Verify estimate_task parses LLM JSON when available."""
    provider = FakeLLMProvider()
    provider.queue_response(LLMResponse(
        text='{"task_complexity_score": 8, "recommended_complexity": "hard", "summary": "High complexity distributed system", "estimated_files": 5}',
        token_usage=TokenUsage(prompt_tokens=50, completion_tokens=30, total_tokens=80),
    ))

    result = estimate_task("Build a distributed key-value store", llm=provider)
    assert result["task_complexity_score"] == 8
    assert result["recommended_complexity"] == "hard"
    assert result["estimated_files"] == 5
    assert "estimates" in result
    assert "easy" in result["estimates"]
    assert "medium" in result["estimates"]
    assert "hard" in result["estimates"]


def test_estimate_task_fallback_on_llm_error():
    """When LLM returns non-JSON or fails, fallback heuristic seamlessly produces estimates."""
    provider = FakeLLMProvider()
    provider.queue_response(LLMResponse(
        text="I am not returning JSON format.",
        token_usage=TokenUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30),
    ))

    result = estimate_task("CLI todo app", llm=provider)
    assert 1 <= result["task_complexity_score"] <= 10
    assert result["recommended_complexity"] in ("easy", "medium", "hard")
    assert "estimates" in result


def test_estimates_reflect_the_configured_model_pace(monkeypatch):
    """A slow model must not advertise the fast model's 3-minute run time."""
    monkeypatch.setenv("MODEL_NAME", "gemini-3.5-flash")
    slow = estimate_task("CLI todo app")

    monkeypatch.setenv("MODEL_NAME", "gemini-3.1-flash-lite")
    fast = estimate_task("CLI todo app")

    slow_medium = slow["estimates"]["medium"]
    fast_medium = fast["estimates"]["medium"]

    assert slow_medium["target_seconds"] > fast_medium["target_seconds"]
    assert slow_medium["time_estimate"] != fast_medium["time_estimate"]
    assert "min" in slow_medium["time_estimate"]
    # Fast models keep the preset's advertised window.
    assert fast_medium["target_seconds"] == COMPLEXITY_PRESETS["medium"]["target_seconds"]


def test_orchestrator_scope_prompt_injection(tmp_path):
    """Verify Orchestrator appends scope prompt to agent prompt when set."""
    budget = BudgetConfig(
        complexity="easy",
        scope_prompt="CUSTOM EASY SCOPE DIRECTIVE",
    )
    orch = Orchestrator(
        idea="Test Idea",
        run_id="test_scope",
        base_dir=tmp_path,
        budget=budget,
        enable_cli_renderer=False,
    )
    prompt = orch._load_prompt("analyst")
    assert "CUSTOM EASY SCOPE DIRECTIVE" in prompt
