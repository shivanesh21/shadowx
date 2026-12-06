"""
test_performance_contract.py — Guards for the 3-5 minute run contract.

These tests pin the latency policy down so it cannot silently regress:
- every stage is bounded to a handful of LLM turns
- a stage/run deadline stops the agent between turns
- the model receives the thinking/output caps instead of model defaults
- tool parameter types reach the SDK faithfully (bad types cost whole turns)
- complexity presets stay inside their advertised time window
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from shadow.core.agent import Agent, AgentSpec, FINAL_TURN_NUDGE
from shadow.core.event_bus import EventBus
from shadow.core.llm import FakeLLMProvider, FunctionCallData, LLMResponse, model_time_scale
from shadow.tools.registry import ALL_TOOL_DECLARATIONS
from pipeline.orchestrator import BudgetConfig, Orchestrator
from pipeline.estimator import COMPLEXITY_PRESETS


def _echo_tool(value: str = "") -> str:
    return f"ok:{value}"


def _decls() -> list[dict]:
    return [
        {
            "name": "echo",
            "description": "echo a value back",
            "parameters": {
                "type": "object",
                "properties": {"value": {"type": "string", "description": "value"}},
                "required": ["value"],
            },
        }
    ]


def test_turn_cap_stops_runaway_agent():
    """An agent that never finishes must stop at max_turns, not max_steps."""
    provider = FakeLLMProvider()
    for i in range(20):
        provider.queue_response(
            LLMResponse(
                function_calls=[
                    FunctionCallData(name="echo", args={"value": f"v{i}"})
                ]
            )
        )

    spec = AgentSpec(
        name="Runaway",
        system_prompt="loop forever",
        allowed_tools=["echo"],
        max_steps=15,
        max_turns=2,
    )
    agent = Agent(
        spec=spec,
        llm=provider,
        tool_registry={"echo": _echo_tool},
        tool_declarations=_decls(),
        event_bus=EventBus(),
    )
    result = agent.execute(task="spin")

    assert result.steps_taken == 2
    assert len(provider.call_history) == 2


def test_final_turn_nudge_is_injected():
    """The last allowed turn carries a nudge to conclude with finish()."""
    provider = FakeLLMProvider()
    for i in range(3):
        provider.queue_response(
            LLMResponse(function_calls=[FunctionCallData(name="echo", args={"value": str(i)})])
        )

    spec = AgentSpec(
        name="Nudged",
        system_prompt="work",
        allowed_tools=["echo"],
        max_steps=10,
        max_turns=2,
    )
    agent = Agent(
        spec=spec,
        llm=provider,
        tool_registry={"echo": _echo_tool},
        tool_declarations=_decls(),
    )
    agent.execute(task="work")

    second_call_contents = provider.call_history[1]["contents"]
    texts: list[str] = []
    for content in second_call_contents:
        parts = getattr(content, "parts", None)
        if parts is None:
            parts = content.get("parts", [])
        for part in parts:
            text = getattr(part, "text", None)
            if text is None and isinstance(part, dict):
                text = part.get("text")
            if text:
                texts.append(text)

    assert any(FINAL_TURN_NUDGE in t for t in texts)


def test_should_stop_guard_halts_before_any_call():
    """A deadline/cancel reason must stop the agent without spending a call."""
    provider = FakeLLMProvider()
    provider.queue_response(LLMResponse(text="should never be used"))

    bus = EventBus()
    errors = []
    bus.subscribe(lambda e: errors.append(e), "error")

    spec = AgentSpec(name="Guarded", system_prompt="work", max_steps=5)
    agent = Agent(
        spec=spec,
        llm=provider,
        tool_registry={},
        tool_declarations=[],
        event_bus=bus,
        should_stop=lambda: "Stage deadline exceeded (test)",
    )
    result = agent.execute(task="work")

    assert result.steps_taken == 0
    assert "deadline" in result.stop_reason.lower()
    assert provider.call_history == []
    assert errors and "stopped early" in errors[0].message


def test_thinking_and_output_caps_reach_the_provider():
    """AgentSpec latency knobs must be forwarded on every call."""
    provider = FakeLLMProvider()
    provider.queue_response(LLMResponse(text="done"))

    spec = AgentSpec(
        name="Capped",
        system_prompt="work",
        max_steps=3,
        thinking_budget=0,
        max_output_tokens=1234,
    )
    agent = Agent(spec=spec, llm=provider, tool_registry={}, tool_declarations=[])
    agent.execute(task="work")

    call = provider.call_history[0]
    assert call["thinking_budget"] == 0
    assert call["max_output_tokens"] == 1234


def test_tool_schema_types_are_faithful():
    """integer/boolean params must not be coerced to OBJECT (that cost extra turns)."""
    types = pytest.importorskip("google.genai.types")

    spec = AgentSpec(name="Schema", system_prompt="x", max_steps=1)
    agent = Agent(spec=spec, llm=FakeLLMProvider(), tool_registry={}, tool_declarations=[])

    sdk_tools = agent._convert_declarations_to_sdk(ALL_TOOL_DECLARATIONS)
    assert sdk_tools and hasattr(sdk_tools[0], "function_declarations")

    by_name = {d.name: d for d in sdk_tools[0].function_declarations}
    run_command_props = by_name["run_command"].parameters.properties
    grep_props = by_name["grep_search"].parameters.properties

    assert run_command_props["timeout"].type == types.Type.INTEGER
    assert grep_props["is_regex"].type == types.Type.BOOLEAN
    assert run_command_props["command"].type == types.Type.STRING


def test_finish_declaration_has_no_artifacts_property():
    """An unconstrained object schema invited hallucinated shapes and re-runs."""
    from shadow.core.agent import FINISH_TOOL_DECLARATION

    props = FINISH_TOOL_DECLARATION["parameters"]["properties"]
    assert "summary" in props
    assert "artifacts" not in props


def test_build_agent_applies_latency_policy(tmp_path: Path):
    """Code roles get a small thinking budget; docs roles get none."""
    orch = Orchestrator(
        idea="Test",
        run_id="perf_build_agent",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
        budget=BudgetConfig(),
    )

    developer = orch._build_agent("Developer", "CODING", time.time())
    reviewer = orch._build_agent("Reviewer", "REVIEW", time.time())

    assert developer.spec.max_turns == orch.budget.max_steps_per_stage
    assert developer.spec.thinking_budget == orch.budget.dev_thinking_budget
    assert developer.spec.max_output_tokens == orch.budget.code_max_output_tokens
    assert developer.spec.token_budget == orch.budget.max_stage_tokens

    assert reviewer.spec.thinking_budget == 0
    assert reviewer.spec.max_output_tokens == orch.budget.doc_max_output_tokens


def test_stop_checker_reports_stage_and_run_deadlines(tmp_path: Path):
    """The guard handed to agents must surface both deadline kinds."""
    orch = Orchestrator(
        idea="Test",
        run_id="perf_stop_checker",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
        budget=BudgetConfig(max_wall_time_s=60.0),
    )

    expired_stage = orch._stop_checker("CODING", time.time() - 10_000)
    assert "Stage 'CODING' deadline exceeded" in expired_stage()

    fresh_stage = orch._stop_checker("CODING", time.time())
    assert fresh_stage() == ""


def test_cancel_callback_short_circuits_the_guard(tmp_path: Path):
    orch = Orchestrator(
        idea="Test",
        run_id="perf_cancel",
        llm=FakeLLMProvider(),
        base_dir=tmp_path,
        enable_cli_renderer=False,
        cancel_callback=lambda: True,
    )
    assert "cancelled" in orch._stop_checker("ANALYSIS", time.time())().lower()


@pytest.mark.parametrize("level", ["easy", "medium", "hard"])
def test_presets_stay_inside_the_time_window(level: str):
    """Every preset must promise (and be able to deliver) 3-5 minutes or less."""
    preset = COMPLEXITY_PRESETS[level]

    assert preset["target_seconds"] <= 300
    assert preset["max_steps_per_stage"] <= 6
    assert preset["stage_deadlines_s"], "presets must declare per-stage deadlines"
    # No single stage may be allowed to consume the entire run budget twice over.
    assert max(preset["stage_deadlines_s"].values()) <= preset["target_seconds"]


def test_fast_models_keep_the_advertised_clock():
    assert model_time_scale("gemini-3.1-flash-lite") == 1.0
    assert model_time_scale("gemini-flash-latest") == 1.0
    # A lite model stays fast whatever its version number.
    assert model_time_scale("gemini-3.5-flash-lite") == 1.0


def test_slow_models_get_a_longer_clock():
    """
    Measured on this key: 3.5-flash answers in 17-66 s and hydrogen takes 20-85 s plus
    hidden thinking. Neither can share a clock written for flash-lite (1.8 s).
    """
    assert model_time_scale("gemini-3.5-flash") > 1.0
    assert model_time_scale("gemini-4-hydrogen") > 1.0
    assert model_time_scale("gemini-4-neon") == model_time_scale("gemini-4-hydrogen")


def test_scaled_deadlines_grow_with_the_model():
    preset = COMPLEXITY_PRESETS["medium"]
    fast = BudgetConfig(stage_deadlines_s=dict(preset["stage_deadlines_s"]))
    slow = BudgetConfig(stage_deadlines_s=dict(preset["stage_deadlines_s"]), time_scale=3.0)

    assert fast.stage_deadline("ANALYSIS") == preset["stage_deadlines_s"]["ANALYSIS"]
    assert slow.stage_deadline("ANALYSIS") == pytest.approx(
        preset["stage_deadlines_s"]["ANALYSIS"] * 3
    )
    # Stretching a clock must not reorder the stages.
    assert list(slow.stage_deadlines_s) == list(fast.stage_deadlines_s)


def test_output_caps_leave_room_for_hidden_reasoning():
    """Thinking tokens come out of the same cap, so the cap must exceed them."""
    budget = BudgetConfig()

    assert budget.doc_max_output_tokens >= 3000
    assert budget.code_max_output_tokens >= 8000
