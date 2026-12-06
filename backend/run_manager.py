"""
run_manager.py — Background run lifecycle manager for ShadowX Factory.

Manages at most one active pipeline run at a time (the AGENTS.md spec allows
this). The orchestrator runs in a daemon thread; this module coordinates:
  - Launching and tracking threads
  - Approval gate signalling (threading.Event) so the HTTP handler can unblock
    the orchestrator's approval_handler callback
  - Syncing run results to SQLite after every stage change
"""

from __future__ import annotations
import threading
import time
import json
import uuid
from pathlib import Path
from typing import Optional

from pipeline.orchestrator import Orchestrator, BudgetConfig, Stage
from pipeline.estimator import COMPLEXITY_PRESETS
from shadow.core.llm import configured_model, model_time_scale
from backend.database import init_db, upsert_run, get_run
from backend.exporter import export_run_workspace, DEFAULT_EXPORT_DIR

# -----------------------------------------------------------------
# Global singleton state — intentionally simple (one active run max)
# -----------------------------------------------------------------
_lock = threading.Lock()
_active_run_id: Optional[str] = None

# Per-run approval events: run_id -> (threading.Event, result_dict)
# The orchestrator's approval_handler blocks on the Event; the API handler
# resolves it by writing decision+feedback into the dict then setting the Event.
_approval_events: dict[str, tuple[threading.Event, dict]] = {}

# Per-run cancellation flags
_cancel_flags: dict[str, threading.Event] = {}

# Directory where run workspaces live
RUNS_DIR = Path(__file__).parent / "runs"


def _build_approval_handler(run_id: str):
    """
    Return a callback compatible with Orchestrator.approval_handler.
    Blocks until the /approve endpoint resolves it (5-minute timeout).
    """
    evt = threading.Event()
    result: dict = {}
    with _lock:
        _approval_events[run_id] = (evt, result)

    def handler(stage: str, artifact_path: str, preview: str) -> tuple[str, str]:
        # Overwrite in case a previous gate was resolved (re-use same slot).
        evt.clear()
        result.clear()
        # Wait up to 5 minutes for the HTTP /approve call.
        resolved = evt.wait(timeout=300)
        if not resolved:
            # Auto-approve on timeout so the run doesn't hang forever.
            return "approved", "auto-approved after timeout"
        return result.get("decision", "approved"), result.get("feedback", "")

    return handler


def _sync_to_db(run_id: str, idea: str, start_time: float) -> None:
    """
    Read state.json for a run and upsert its summary row into SQLite.
    Called after every stage so the DB stays up to date.
    """
    state_file = RUNS_DIR / run_id / "state.json"
    if not state_file.exists():
        return
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except Exception:
        return

    # Derive test counts from last test_report.json if present
    tests_passed = 0
    total_tests = 0
    report_file = RUNS_DIR / run_id / "artifacts" / "test_report.json"
    if report_file.exists():
        try:
            report = json.loads(report_file.read_text(encoding="utf-8"))
            tests_passed = report.get("passed", 0)
            total_tests = report.get("total", 0)
        except Exception:
            pass

    upsert_run(
        run_id=run_id,
        idea=idea,
        status=state.get("status", "pending"),
        current_stage=state.get("current_stage", "IDLE"),
        created_at=state.get("created_at", start_time),
        updated_at=time.time(),
        duration_seconds=time.time() - start_time,
        total_tokens=state.get("tokens", 0),
        cost_usd=round(state.get("cost_usd", 0.0), 6),
        debug_iterations=0,
        tests_passed=tests_passed,
        total_tests=total_tests,
        error=state.get("error"),
        output_dir=state.get("output_dir"),
        exported_path=state.get("exported_path"),
    )


def _build_fake_provider_for_idea(idea: str):
    """Queue scripted responses for all 6 stages so Demo Mode runs deterministically for any idea."""
    from shadow.core.llm import FakeLLMProvider, LLMResponse, FunctionCallData, TokenUsage
    provider = FakeLLMProvider()
    clean_title = (idea[:30].strip().title() or "Project")

    # 1. Analyst
    req_json = json.dumps({
        "project_name": clean_title,
        "summary": f"Specification for {idea}",
        "user_stories": [
            {"id": "US-1", "role": "User", "action": f"Execute {idea}", "benefit": "Deliver target behavior"}
        ],
        "functional_requirements": [idea],
        "non_functional_requirements": ["Fast execution", "Robust error handling"],
        "acceptance_criteria": {
            "AC-1": "Module initializes and executes without error",
            "AC-2": "Core operations satisfy specified input/output contracts",
        },
        "out_of_scope": ["Cloud deployments", "Hardware drivers"],
        "assumptions": ["Python 3.10+ runtime"],
    })
    provider.queue_response(LLMResponse(
        token_usage=TokenUsage(prompt_tokens=500, completion_tokens=500, total_tokens=1000),
        function_calls=[
            FunctionCallData(name="write_file", args={"path": "docs/requirements.md", "content": f"# Requirements: {clean_title}\n\n{idea}"}),
            FunctionCallData(name="write_file", args={"path": "docs/requirements.json", "content": req_json}),
            FunctionCallData(name="finish", args={"summary": "Requirements defined with AC-1 and AC-2"}),
        ]
    ))

    # 2. Architect
    design_json = json.dumps({
        "project_name": clean_title,
        "tech_stack": ["Python", "pytest"],
        "modules": [
            {"file_path": "src/app.py", "description": "Core implementation module", "interfaces": ["run"]}
        ],
        "data_models": ["ConfigModel"],
        "mermaid_diagram": "flowchart TD\n  Client-->App",
        "ac_mapping": {
            "AC-1": ["src/app.py"],
            "AC-2": ["src/app.py"],
        },
    })
    provider.queue_response(LLMResponse(
        token_usage=TokenUsage(prompt_tokens=500, completion_tokens=500, total_tokens=1000),
        function_calls=[
            FunctionCallData(name="write_file", args={"path": "docs/design.md", "content": f"# Design: {clean_title}\n\n```mermaid\nflowchart TD\n  Client-->App\n```"}),
            FunctionCallData(name="write_file", args={"path": "docs/design.json", "content": design_json}),
            FunctionCallData(name="finish", args={"summary": "Architecture design completed"}),
        ]
    ))

    # 3. Developer
    code_content = f"# {clean_title}\n\ndef run():\n    return '{idea}'\n\nif __name__ == '__main__':\n    print(run())\n"
    provider.queue_response(LLMResponse(
        token_usage=TokenUsage(prompt_tokens=1500, completion_tokens=1500, total_tokens=3000),
        function_calls=[
            FunctionCallData(name="write_file", args={"path": "src/app.py", "content": code_content}),
            FunctionCallData(name="run_command", args={"command": "python src/app.py"}),
            FunctionCallData(name="finish", args={"summary": "Implemented src/app.py and verified execution"}),
        ]
    ))

    # 4. Tester
    test_content = (
        "import sys\nfrom pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))\n"
        "from app import run\n\n"
        "def test_ac1():\n    assert run() is not None\n\n"
        "def test_ac2():\n    assert len(run()) > 0\n"
    )
    test_report = json.dumps({
        "passed": 2,
        "failed": 0,
        "errors": 0,
        "ac_coverage": {
            "AC-1": "test_ac1",
            "AC-2": "test_ac2",
        },
        "failures": {},
    })
    provider.queue_response(LLMResponse(
        token_usage=TokenUsage(prompt_tokens=1000, completion_tokens=1000, total_tokens=2000),
        function_calls=[
            FunctionCallData(name="write_file", args={"path": "tests/test_app.py", "content": test_content}),
            FunctionCallData(name="run_tests", args={"test_path": "tests"}),
            FunctionCallData(name="write_file", args={"path": "test_report.json", "content": test_report}),
            FunctionCallData(name="finish", args={"summary": "All acceptance criteria verified passing"}),
        ]
    ))

    # 5. Reviewer
    review_content = f"# Code Review for {clean_title}\n\n## Traceability Matrix\n| AC ID | Test | Status |\n|---|---|---|\n| AC-1 | test_ac1 | PASS |\n| AC-2 | test_ac2 | PASS |\n\nAll quality gates passed.\n"
    provider.queue_response(LLMResponse(
        token_usage=TokenUsage(prompt_tokens=800, completion_tokens=800, total_tokens=1600),
        function_calls=[
            FunctionCallData(name="write_file", args={"path": "docs/review.md", "content": review_content}),
            FunctionCallData(name="finish", args={"summary": "Review complete: 100% AC traceability verified"}),
        ]
    ))

    # 6. Documenter
    readme_content = f"# {clean_title}\n\n> {idea}\n\n## Installation & Usage\n```bash\npython src/app.py\n```\n"
    provider.queue_response(LLMResponse(
        token_usage=TokenUsage(prompt_tokens=800, completion_tokens=800, total_tokens=1600),
        function_calls=[
            FunctionCallData(name="write_file", args={"path": "README.md", "content": readme_content}),
            FunctionCallData(name="write_file", args={"path": "docs/changelog.md", "content": "# Changelog\n- Initial factory release"}),
            FunctionCallData(name="run_command", args={"command": "python src/app.py"}),
            FunctionCallData(name="finish", args={"summary": "Documentation generated and verified"}),
        ]
    ))

    return provider


# Stages in execution order, used to find where a resume should continue.
_STAGE_ORDER = ["ANALYSIS", "DESIGN", "CODING", "TESTING", "REVIEW", "DOCS"]


def _run_pipeline(
    run_id: str,
    idea: str,
    gates: bool,
    budget: BudgetConfig,
    start_time: float,
    use_fake: bool,
    resume_from: Optional[str] = None,
    output_dir: Optional[str] = None,
) -> None:
    """
    Thread target: creates Orchestrator, runs the pipeline, syncs to DB.
    Uses FakeLLMProvider when use_fake=True (for tests / demo without API key).
    resume_from re-enters the pipeline at a given stage instead of starting over.
    """
    global _active_run_id

    try:
        from pipeline.orchestrator import Orchestrator, BudgetConfig

        llm = _build_fake_provider_for_idea(idea) if use_fake else None  # None → build_provider()

        approval_handler = _build_approval_handler(run_id) if gates else None

        cancel_evt = _cancel_flags.get(run_id)

        def _is_cancelled() -> bool:
            """Return True when the API /cancel endpoint has signalled this run."""
            return bool(cancel_evt and cancel_evt.is_set())

        orch = Orchestrator(
            idea=idea,
            run_id=run_id,
            llm=llm,
            base_dir=RUNS_DIR,
            enable_cli_renderer=False,   # No Rich output in API mode
            approval_gates=gates,
            budget=budget,
            approval_handler=approval_handler,
            cancel_callback=_is_cancelled,  # checked between every stage
        )

        # Remember how this run was configured so /resume can rebuild the budget.
        meta: dict = {
            "complexity": budget.complexity,
            "max_run_tokens": budget.max_run_tokens,
            "max_wall_time_s": budget.max_wall_time_s,
            "approval_gates": gates,
        }
        if output_dir:
            meta["output_dir"] = output_dir
        orch.context.set_meta(meta)

        if resume_from:
            orch.execute_pipeline(start_from_stage=Stage(resume_from))
        else:
            orch.execute_pipeline()

        # Auto-export finished runs when an output folder was configured.
        state_file = RUNS_DIR / run_id / "state.json"
        if state_file.exists():
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
                target_out = output_dir or state.get("output_dir")
                if state.get("status") == "done" and target_out:
                    export_info = export_run_workspace(
                        workspace=RUNS_DIR / run_id / "workspace",
                        output_dir=target_out,
                        idea=idea,
                        run_id=run_id,
                    )
                    state["exported_path"] = export_info["exported_path"]
                    state["launch_script"] = export_info["launch_script"]
                    state["entry_command"] = export_info["entry_command"]
                    state["updated_at"] = time.time()
                    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
            except Exception as exp_exc:
                try:
                    state = json.loads(state_file.read_text(encoding="utf-8"))
                    state["export_error"] = str(exp_exc)
                    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
                except Exception:
                    pass

        _sync_to_db(run_id, idea, start_time)

    except Exception as exc:
        # Write error into state.json so the SSE stream picks it up.
        state_file = RUNS_DIR / run_id / "state.json"
        try:
            state = json.loads(state_file.read_text("utf-8"))
            state["status"] = "failed"
            state["error"] = str(exc)
            state["updated_at"] = time.time()
            state_file.write_text(json.dumps(state, indent=2), "utf-8")
        except Exception:
            pass
        _sync_to_db(run_id, idea, start_time)

    finally:
        with _lock:
            if _active_run_id == run_id:
                _active_run_id = None
        _cancel_flags.pop(run_id, None)
        _approval_events.pop(run_id, None)


def start_run(
    idea: str,
    run_id: Optional[str] = None,
    gates: bool = False,
    max_tokens: Optional[int] = None,
    max_time: Optional[float] = None,
    use_fake: bool = False,
    complexity: str = "medium",
    output_dir: Optional[str] = None,
) -> str:
    """
    Launch a pipeline run in a background thread.
    Returns the run_id. Raises RuntimeError if another run is already active.
    Applies COMPLEXITY_PRESETS (easy, medium, hard) to configure budget and scope.
    """
    global _active_run_id

    init_db()

    with _lock:
        if _active_run_id is not None:
            raise RuntimeError(
                f"Run '{_active_run_id}' is already active. "
                "Cancel it first or wait for it to finish."
            )
        run_id = run_id or f"run_{uuid.uuid4().hex[:8]}"
        _active_run_id = run_id
        _cancel_flags[run_id] = threading.Event()

    preset = COMPLEXITY_PRESETS.get(complexity.lower(), COMPLEXITY_PRESETS["medium"])
    resolved_max_tokens = max_tokens if max_tokens is not None else preset["max_run_tokens"]
    # A reasoning-mandatory model gets proportionally more clock. Without this the
    # 40s stage deadlines are unreachable and every stage dies mid-turn even though
    # the model is healthy. An explicit max_time is a deliberate override, so it wins.
    scale = model_time_scale(configured_model())
    resolved_max_time = (
        max_time if max_time is not None else float(preset["target_seconds"]) * scale
    )

    budget = BudgetConfig(
        max_run_tokens=resolved_max_tokens,
        max_stage_tokens=preset["max_stage_tokens"],
        max_wall_time_s=resolved_max_time,
        max_steps_per_stage=preset["max_steps_per_stage"],
        max_debug_iterations=preset["max_debug_iterations"],
        complexity=preset["level"],
        scope_prompt=preset["scope_prompt"],
        stage_deadlines_s=dict(preset.get("stage_deadlines_s", {})),
        time_scale=scale,
    )
    start_time = time.time()
    clean_output_dir = output_dir.strip() if output_dir and output_dir.strip() else None

    # Insert a placeholder row immediately so GET /runs shows it at once.
    upsert_run(
        run_id=run_id,
        idea=idea,
        status="running",
        current_stage="IDLE",
        created_at=start_time,
        updated_at=start_time,
        output_dir=clean_output_dir,
    )

    thread = threading.Thread(
        target=_run_pipeline,
        args=(run_id, idea, gates, budget, start_time, use_fake),
        kwargs={"output_dir": clean_output_dir} if clean_output_dir else {},
        daemon=True,
        name=f"shadowx-run-{run_id}",
    )
    thread.start()
    return run_id


def cancel_run(run_id: str) -> bool:
    """
    Signal the active run to cancel.
    Returns True if the signal was sent, False if run_id is not active.
    """
    with _lock:
        flag = _cancel_flags.get(run_id)
        if flag is None:
            return False
        flag.set()

    # Also write CANCELLED into state.json right now so SSE consumers see it.
    state_file = RUNS_DIR / run_id / "state.json"
    try:
        state = json.loads(state_file.read_text("utf-8"))
        state["status"] = "cancelled"
        state["current_stage"] = Stage.CANCELLED.value
        state["updated_at"] = time.time()
        state_file.write_text(json.dumps(state, indent=2), "utf-8")
    except Exception:
        pass

    return True


def resume_run(run_id: str, gates: Optional[bool] = None, use_fake: bool = False) -> str:
    """
    Continue a failed or cancelled run from its last completed checkpoint.

    Why: an upstream 503 is a capacity spike, not a defect in the run. Restarting
    from scratch would burn the whole token budget again, so re-enter the state
    machine at the first stage that has no checkpoint and keep the existing files.
    """
    global _active_run_id

    run_dir = RUNS_DIR / run_id
    state_file = run_dir / "state.json"
    if not state_file.exists():
        raise FileNotFoundError(f"Run '{run_id}' not found")

    state = json.loads(state_file.read_text(encoding="utf-8"))
    idea = state.get("idea") or ""
    checkpoints = state.get("checkpoints") or {}

    resume_from = next((s for s in _STAGE_ORDER if s not in checkpoints), None)
    if resume_from is None:
        raise RuntimeError(f"Run '{run_id}' already completed every stage; nothing to resume")

    init_db()

    with _lock:
        if _active_run_id is not None:
            raise RuntimeError(
                f"Run '{_active_run_id}' is already active. "
                "Cancel it first or wait for it to finish."
            )
        _active_run_id = run_id
        _cancel_flags[run_id] = threading.Event()

    # Rebuild the budget from what the original run recorded. max_wall_time_s was
    # already model-scaled when the run started, so only the per-stage deadlines get
    # scaled here — scaling both would double-count.
    preset = COMPLEXITY_PRESETS.get(
        str(state.get("complexity", "medium")).lower(), COMPLEXITY_PRESETS["medium"]
    )
    scale = model_time_scale(configured_model())
    budget = BudgetConfig(
        max_run_tokens=state.get("max_run_tokens") or preset["max_run_tokens"],
        max_stage_tokens=preset["max_stage_tokens"],
        max_wall_time_s=state.get("max_wall_time_s") or float(preset["target_seconds"]),
        max_steps_per_stage=preset["max_steps_per_stage"],
        max_debug_iterations=preset["max_debug_iterations"],
        complexity=preset["level"],
        scope_prompt=preset["scope_prompt"],
        stage_deadlines_s=dict(preset.get("stage_deadlines_s", {})),
        time_scale=scale,
    )
    resolved_gates = bool(state.get("approval_gates")) if gates is None else gates

    start_time = time.time()

    # Flip state.json back to "running" before the thread starts: the SSE stream
    # treats a terminal status as "close the connection", so leaving the stale
    # "failed" there would make a resumed run look instantly finished.
    state["status"] = "running"
    state["current_stage"] = resume_from
    state["updated_at"] = start_time
    state.pop("error", None)
    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    upsert_run(
        run_id=run_id,
        idea=idea,
        status="running",
        current_stage=resume_from,
        created_at=state.get("created_at", start_time),
        updated_at=start_time,
    )

    thread = threading.Thread(
        target=_run_pipeline,
        args=(run_id, idea, resolved_gates, budget, start_time, use_fake, resume_from),
        daemon=True,
        name=f"shadowx-resume-{run_id}",
    )
    thread.start()
    return run_id


def export_run(run_id: str, output_dir: Optional[str] = None) -> dict[str, str]:
    """
    Export a run's workspace to `output_dir` (or DEFAULT_EXPORT_DIR) and record
    the destination in state.json and SQLite.
    """
    run_dir = RUNS_DIR / run_id
    workspace = run_dir / "workspace"
    if not workspace.is_dir():
        raise FileNotFoundError(f"Workspace for run '{run_id}' not found")

    state_file = run_dir / "state.json"
    state: dict = {}
    if state_file.is_file():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    db_row = get_run(run_id) or {}
    idea = state.get("idea") or db_row.get("idea") or run_id
    target_dir = (
        output_dir.strip()
        if output_dir and output_dir.strip()
        else (state.get("output_dir") or str(DEFAULT_EXPORT_DIR))
    )

    info = export_run_workspace(
        workspace=workspace,
        output_dir=target_dir,
        idea=idea,
        run_id=run_id,
    )

    now = time.time()
    if state_file.is_file():
        state["output_dir"] = target_dir
        state["exported_path"] = info["exported_path"]
        state["launch_script"] = info["launch_script"]
        state["entry_command"] = info["entry_command"]
        state.pop("export_error", None)
        state["updated_at"] = now
        state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    init_db()
    upsert_run(
        run_id=run_id,
        idea=idea,
        status=state.get("status") or db_row.get("status") or "done",
        current_stage=state.get("current_stage") or db_row.get("current_stage") or "DONE",
        created_at=state.get("created_at") or db_row.get("created_at") or now,
        updated_at=now,
        duration_seconds=db_row.get("duration_seconds", 0.0) or 0.0,
        total_tokens=state.get("tokens", db_row.get("total_tokens", 0)) or 0,
        cost_usd=round(state.get("cost_usd", db_row.get("cost_usd", 0.0)) or 0.0, 6),
        debug_iterations=db_row.get("debug_iterations", 0) or 0,
        tests_passed=db_row.get("tests_passed", 0) or 0,
        total_tests=db_row.get("total_tests", 0) or 0,
        error=state.get("error"),
        output_dir=target_dir,
        exported_path=info["exported_path"],
    )

    return {"run_id": run_id, **info}


def resolve_approval(run_id: str, decision: str, feedback: str) -> bool:
    """
    Resolve a pending approval gate for run_id.
    Returns True if there was a waiting gate, False otherwise.
    """
    with _lock:
        entry = _approval_events.get(run_id)

    if entry is None:
        return False

    evt, result = entry
    result["decision"] = decision
    result["feedback"] = feedback
    evt.set()
    return True


def rollback_run(run_id: str, stage_name: str) -> bool:
    """
    Roll back an existing run workspace to a previously checkpointed stage.
    """
    run_dir = RUNS_DIR / run_id
    if not run_dir.exists():
        return False

    from pipeline.orchestrator import RunContext, Stage
    try:
        target_stage = Stage(stage_name.upper())
    except ValueError:
        return False

    ctx = RunContext(run_id=run_id, base_dir=RUNS_DIR)
    success = ctx.rollback_to_stage(target_stage)
    if success:
        _sync_to_db(run_id, ctx.get_idea(), time.time())
    return success


def reset_state() -> None:
    """
    Reset all module-level globals to their initial state.
    Only for use in tests — clears the active run, approval events, and cancel flags
    so each test starts with a clean slate without reimporting the module.
    """
    global _active_run_id
    with _lock:
        _active_run_id = None
        _approval_events.clear()
        _cancel_flags.clear()


def get_active_run_id() -> Optional[str]:
    """Return the currently running run_id, or None."""
    with _lock:
        return _active_run_id


def get_run_state(run_id: str) -> Optional[dict]:
    """Read state.json for a run and return as dict, or None if not found."""
    state_file = RUNS_DIR / run_id / "state.json"
    if not state_file.exists():
        return None
    try:
        return json.loads(state_file.read_text(encoding="utf-8"))
    except Exception:
        return None
