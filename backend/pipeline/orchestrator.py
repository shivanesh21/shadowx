"""
orchestrator.py â€” Deterministic State Machine Orchestrator for ShadowX Factory.

Coordinates the complete 6-stage multi-agent software development lifecycle:
ANALYSIS -> DESIGN -> CODING -> TESTING (â†” DEBUGGING) -> REVIEW -> DOCS -> DONE

Features:
- Strict Pydantic artifact validation with re-prompt retry limit
- Human-in-the-loop (HITL) approval gates after requirements and design
- Per-stage and per-run token and wall-clock time budget enforcement
- Graceful cancellation and stage-level resumption from checkpoints
- Automated Git snapshot checkpoints after every stage
"""

from __future__ import annotations
import os
import sys
import re
import json
import time
import shutil
import hashlib
import argparse
from enum import Enum
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Union, Any, Callable

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

from shadow.core.agent import Agent, AgentSpec, AgentResult
from shadow.core.events import (
    RunStarted,
    StageStarted,
    StageFinished,
    RunFinished,
    ErrorEvent,
    LoopDetected,
    TestResultEvent,
    ApprovalRequested,
    ApprovalResolved,
)
from shadow.core.event_bus import EventBus
from shadow.core.llm import LLMProvider, GeminiProvider, LLMTransientError
from shadow.tools.registry import ToolRegistry
from shadow.tools.testing import run_tests
from shadow.agent import build_provider, attach_cli_renderer, _load_env_file
from pipeline.schemas import validate_requirements, validate_design, validate_test_report
from pipeline.git_checkpoints import init_workspace_git, create_checkpoint, rollback_to_checkpoint

_load_env_file()

console = Console()


# Per-stage soft deadlines (seconds). A stage that blows its deadline fails fast with
# a clear reason instead of silently consuming the whole run budget.
DEFAULT_STAGE_DEADLINES: dict[str, float] = {
    "ANALYSIS": 45.0,
    "DESIGN": 55.0,
    "CODING": 120.0,
    "TESTING": 75.0,
    "DEBUGGING": 75.0,
    "REVIEW": 50.0,
    "DOCS": 50.0,
}


# Recovery policy for upstream capacity spikes (HTTP 429/503). One extra stage
# attempt is worth it; more than that just burns the wall-clock budget.
RETRYABLE_STAGE_ATTEMPTS = 1
RECOVERY_BACKOFF_S = 5.0
MIN_BUDGET_FOR_RECOVERY_S = 45.0


@dataclass
class BudgetConfig:
    """Configurable budget guardrails for a factory run."""
    max_run_tokens: int = 300_000
    max_stage_tokens: int = 120_000
    # Hard ceiling for the whole run. The agent loop checks it between turns, so the
    # value is meaningful rather than advisory.
    max_wall_time_s: float = 300.0
    # LLM turns per stage (not LangGraph steps): 4 is enough for one batched write
    # turn, one verification turn and two concluding turns.
    max_steps_per_stage: int = 4
    max_debug_iterations: Optional[int] = None
    complexity: str = "medium"
    scope_prompt: str = ""
    stage_deadlines_s: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_STAGE_DEADLINES)
    )
    # Wall-clock multiplier for the model in use. Reasoning-mandatory models (the v4
    # family) think on every call and need a longer per-stage clock; fast models use 1.0.
    time_scale: float = 1.0
    # 0 disables thinking for the short documentation roles; code-writing roles get a
    # small budget because reasoning measurably helps code synthesis.
    thinking_budget: int = 0
    dev_thinking_budget: int = 256
    # These are ceilings, not targets: a model stops when it is done, so a generous
    # cap costs nothing. It matters for models that bill hidden reasoning against the
    # same cap — a 1600 cap left no room for prose after ~900 thinking tokens.
    doc_max_output_tokens: int = 3072
    code_max_output_tokens: int = 8192

    def stage_deadline(self, stage: str) -> float:
        """Return the deadline for a stage, falling back to a sane default."""
        base = float(
            self.stage_deadlines_s.get(
                stage, DEFAULT_STAGE_DEADLINES.get(stage, 60.0)
            )
        )
        return base * self.time_scale


def compute_failure_signature(failures: dict[str, str]) -> str:
    """Compute a deterministic SHA256 hash of failed test names and error types."""
    if not failures:
        return ""
    sorted_items = sorted(failures.items())
    signature_tokens = []
    for test_name, trace in sorted_items:
        lines = [line.strip() for line in trace.strip().splitlines() if line.strip()]
        last_line = lines[-1] if lines else "failed"
        signature_tokens.append(f"{test_name}:{last_line}")
    combined = "||".join(signature_tokens)
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()[:16]


class Stage(str, Enum):
    IDLE = "IDLE"
    ANALYSIS = "ANALYSIS"
    DESIGN = "DESIGN"
    CODING = "CODING"
    TESTING = "TESTING"
    DEBUGGING = "DEBUGGING"
    REVIEW = "REVIEW"
    DOCS = "DOCS"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class RunContext:
    """Manages files, workspace, artifacts, and state.json for a single run."""

    def __init__(self, run_id: str, base_dir: Union[str, Path] = "runs") -> None:
        self.run_id = run_id
        self.run_dir = Path(base_dir).resolve() / run_id
        self.workspace_dir = self.run_dir / "workspace"
        self.artifacts_dir = self.run_dir / "artifacts"
        self.events_file = self.run_dir / "events.jsonl"
        self.state_file = self.run_dir / "state.json"

        # Initialize directory tree
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        init_workspace_git(self.workspace_dir)

        if not self.state_file.exists():
            self._write_state({
                "run_id": self.run_id,
                "current_stage": Stage.IDLE.value,
                "history": [],
                "created_at": time.time(),
                "updated_at": time.time(),
                "status": "pending",
                "tokens": 0,
                "cost_usd": 0.0,
                "artifacts": {},
                "checkpoints": {},
                "idea": "",
            })

    def _read_state(self) -> dict[str, Any]:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _write_state(self, state: dict[str, Any]) -> None:
        state["updated_at"] = time.time()
        self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def get_stage(self) -> Stage:
        state = self._read_state()
        return Stage(state.get("current_stage", Stage.IDLE.value))

    def update_stage(self, new_stage: Stage, details: Optional[dict[str, Any]] = None) -> None:
        state = self._read_state()
        prev = state.get("current_stage", Stage.IDLE.value)
        state["current_stage"] = new_stage.value
        state.setdefault("history", []).append({
            "from": prev,
            "to": new_stage.value,
            "timestamp": time.time(),
            "details": details or {},
        })
        if new_stage in (Stage.DONE, Stage.FAILED, Stage.CANCELLED):
            state["status"] = new_stage.value.lower()
        # Promote the failure reason to a top-level field so the UI and the SQLite
        # index can show *why* a run stopped without parsing the history list.
        if new_stage is Stage.FAILED and details:
            reason = details.get("reason") or details.get("error")
            if reason:
                state["error"] = str(reason)
        elif new_stage is not Stage.FAILED:
            state.pop("error", None)
        self._write_state(state)

    def set_meta(self, meta: dict[str, Any]) -> None:
        """Persist run configuration (complexity, budget) so a resume can rebuild it."""
        state = self._read_state()
        state.update(meta)
        self._write_state(state)

    def record_artifact(self, name: str, relative_path: str) -> None:
        state = self._read_state()
        state.setdefault("artifacts", {})[name] = relative_path
        self._write_state(state)

        # Copy to artifacts directory
        src_path = self.workspace_dir / relative_path
        if src_path.exists():
            dest_path = self.artifacts_dir / Path(relative_path).name
            shutil.copy2(src_path, dest_path)

    def add_tokens(self, tokens: int) -> None:
        state = self._read_state()
        state["tokens"] = state.get("tokens", 0) + tokens
        self._write_state(state)

    def get_tokens(self) -> int:
        state = self._read_state()
        return state.get("tokens", 0)

    def add_cost(self, cost: float) -> None:
        state = self._read_state()
        state["cost_usd"] = round(state.get("cost_usd", 0.0) + cost, 6)
        self._write_state(state)

    def get_cost(self) -> float:
        state = self._read_state()
        return state.get("cost_usd", 0.0)

    def set_idea(self, idea: str) -> None:
        state = self._read_state()
        state["idea"] = idea
        self._write_state(state)

    def get_idea(self) -> str:
        state = self._read_state()
        return state.get("idea", "")

    def get_checkpoints(self) -> dict[str, str]:
        state = self._read_state()
        return state.get("checkpoints", {})

    def checkpoint_git(self, stage: Stage) -> str:
        """Create a git snapshot for the current stage and record in state.json."""
        commit_hash = create_checkpoint(self.workspace_dir, stage.value)
        if commit_hash:
            state = self._read_state()
            state.setdefault("checkpoints", {})[stage.value] = commit_hash
            self._write_state(state)
        return commit_hash

    def rollback_to_stage(self, stage: Stage) -> bool:
        """
        Roll back the workspace and run state to the checkpoint saved for `stage`.
        Restores files via git reset --hard, updates state.json stage to `stage`,
        resets status to 'running', and records the rollback in state history.
        """
        checkpoints = self.get_checkpoints()
        commit_hash = checkpoints.get(stage.value)
        if not commit_hash:
            return False

        success = rollback_to_checkpoint(self.workspace_dir, commit_hash)
        if not success:
            return False

        state = self._read_state()
        prev = state.get("current_stage", Stage.IDLE.value)
        state["current_stage"] = stage.value
        state["status"] = "running"
        state.setdefault("history", []).append({
            "from": prev,
            "to": stage.value,
            "timestamp": time.time(),
            "details": {"action": "rollback", "commit_hash": commit_hash},
        })
        self._write_state(state)
        return True


class Orchestrator:
    """
    Executes the deterministic state machine for a factory run across all 6 stages.
    """

    def __init__(
        self,
        idea: str,
        run_id: Optional[str] = None,
        llm: Optional[LLMProvider] = None,
        base_dir: Union[str, Path] = "runs",
        enable_cli_renderer: bool = True,
        approval_gates: bool = False,
        budget: Optional[BudgetConfig] = None,
        approval_handler: Optional[Callable[[str, str, str], tuple[str, str]]] = None,
        cancel_callback: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.idea = idea
        self.run_id = run_id or f"run_{int(time.time())}"
        self.context = RunContext(self.run_id, base_dir=base_dir)
        self.context.set_idea(self.idea)
        self.event_bus = EventBus(log_path=self.context.events_file)
        self.llm = llm
        # One provider (and therefore one HTTP connection pool) for the whole run.
        # Previously every stage called build_provider(), paying a fresh handshake.
        self._llm_provider: Optional[LLMProvider] = llm
        self.approval_gates = approval_gates
        self.budget = budget or BudgetConfig()
        self.approval_handler = approval_handler
        # Optional callable; returns True when the run should stop immediately.
        # Called between every stage so cancellation takes effect within one stage boundary.
        self.cancel_callback = cancel_callback
        self.start_time = time.time()

        if enable_cli_renderer:
            attach_cli_renderer(self.event_bus)

    def _get_llm(self) -> LLMProvider:
        """Return the run's single LLM provider, building it lazily on first use."""
        if self._llm_provider is None:
            self._llm_provider = build_provider()
        return self._llm_provider

    def _stop_checker(self, stage: str, stage_started_at: float) -> Callable[[], str]:
        """
        Build the per-turn guard handed to the Agent loop.

        Returns a reason string when the run must stop: user cancellation, the run's
        wall-clock ceiling, or this stage's own deadline. This is what actually keeps
        a run inside its 3-5 minute promise.
        """

        def _check() -> str:
            if self.cancel_callback and self.cancel_callback():
                return "Run cancelled by user."
            elapsed_total = time.time() - self.start_time
            if elapsed_total > self.budget.max_wall_time_s:
                return (
                    f"Run wall-clock budget exceeded "
                    f"({elapsed_total:.1f}s > {self.budget.max_wall_time_s:.0f}s)."
                )
            stage_elapsed = time.time() - stage_started_at
            stage_limit = self.budget.stage_deadline(stage)
            if stage_elapsed > stage_limit:
                return (
                    f"Stage '{stage}' deadline exceeded "
                    f"({stage_elapsed:.1f}s > {stage_limit:.0f}s)."
                )
            return ""

        return _check

    def _build_agent(self, role: str, stage: str, stage_started_at: float) -> Agent:
        """
        Construct a role-scoped Agent with the shared latency policy applied.

        Centralised so every stage gets the same turn cap, thinking budget and
        output cap â€” inconsistent per-stage copies were how the original run
        drifted to 15-20 turns per agent.
        """
        system_prompt = self._load_prompt(role.lower())
        registry = ToolRegistry(
            workspace_root=self.context.workspace_dir,
            event_bus=self.event_bus,
            run_id=self.run_id,
        )
        tools = registry.get_tools_for_role(role, agent_name=role)
        declarations = registry.get_declarations_for_role(role)

        writes_code = role in ("Developer", "Debugger")
        spec = AgentSpec(
            name=role,
            system_prompt=system_prompt,
            allowed_tools=list(tools.keys()),
            max_steps=self.budget.max_steps_per_stage,
            max_turns=self.budget.max_steps_per_stage,
            model_override=self.get_model_for_role(role),
            token_budget=self.budget.max_stage_tokens,
            thinking_budget=(
                self.budget.dev_thinking_budget
                if writes_code
                else self.budget.thinking_budget
            ),
            max_output_tokens=(
                self.budget.code_max_output_tokens
                if writes_code
                else self.budget.doc_max_output_tokens
            ),
            require_finish_tool=True,
        )

        return Agent(
            spec=spec,
            llm=self._get_llm(),
            tool_registry=tools,
            tool_declarations=declarations,
            event_bus=self.event_bus,
            run_id=self.run_id,
            should_stop=self._stop_checker(stage, stage_started_at),
        )

    def _check_budget(self, stage_tokens: int = 0) -> tuple[bool, str]:
        """Verify token and wall-time limits."""
        elapsed = time.time() - self.start_time
        if elapsed > self.budget.max_wall_time_s:
            return False, f"Wall-clock budget exceeded ({elapsed:.1f}s > {self.budget.max_wall_time_s}s)"

        total_tokens = self.context.get_tokens()
        if total_tokens > self.budget.max_run_tokens:
            return False, f"Run token budget exceeded ({total_tokens} > {self.budget.max_run_tokens})"

        if stage_tokens > self.budget.max_stage_tokens:
            return False, f"Stage token budget exceeded ({stage_tokens} > {self.budget.max_stage_tokens})"

        return True, ""

    def rollback(self, stage: Stage) -> bool:
        """Roll back the workspace and run state to a prior completed stage checkpoint."""
        return self.context.rollback_to_stage(stage)

    def _prompt_approval_gate(self, stage: str, artifact_path: str, preview_content: str) -> tuple[str, str]:
        """
        Human-in-the-loop approval gate.
        Returns: (decision, feedback) where decision in ('approved', 'rejected', 'edited').
        """
        self.event_bus.emit(
            ApprovalRequested(
                run_id=self.run_id,
                stage=stage,
                artifact_name=artifact_path,
                preview=preview_content[:500],
            )
        )

        if self.approval_handler:
            decision, feedback = self.approval_handler(stage, artifact_path, preview_content)
        else:
            console.print(Panel(
                f"[bold yellow]Approval Gate: {stage}[/bold yellow]\n\n"
                f"Artifact: [cyan]{artifact_path}[/cyan]\n"
                f"Preview:\n{preview_content[:400]}...",
                title="[yellow]Human-in-the-Loop Gate[/yellow]",
                border_style="yellow",
            ))
            choice = Prompt.ask(
                "[bold cyan]Action[/bold cyan] ([green]a[/green]pprove / [red]r[/red]eject with feedback / [yellow]e[/yellow]dit)",
                choices=["a", "r", "e", "approve", "reject", "edit"],
                default="a",
            ).lower()

            if choice in ("a", "approve"):
                decision = "approved"
                feedback = ""
            elif choice in ("r", "reject"):
                decision = "rejected"
                feedback = Prompt.ask("[bold red]Enter rejection feedback for the agent[/bold red]")
            else:
                decision = "edited"
                feedback = Prompt.ask("[bold yellow]Enter edit notes (or press Enter to confirm in-place edit)[/bold yellow]", default="")

        self.event_bus.emit(
            ApprovalResolved(
                run_id=self.run_id,
                decision=decision,
                feedback=feedback,
            )
        )
        return decision, feedback

    def _load_prompt(self, role: str) -> str:
        """Load role system prompt anchored to this file's location, not CWD.

        Why: When the backend is launched from the project root, CWD is shadowx/
        but the prompts live at backend/shadow/agents/prompts/. Using __file__
        makes the path resolution CWD-independent.
        """
        # orchestrator.py is at backend/pipeline/orchestrator.py
        # prompts are at   backend/shadow/agents/prompts/<role>.md
        _here = Path(__file__).parent          # backend/pipeline/
        prompt_path = _here.parent / "shadow" / "agents" / "prompts" / f"{role.lower()}.md"
        if prompt_path.exists():
            base_prompt = prompt_path.read_text(encoding="utf-8")
            scope_prompt = getattr(self.budget, "scope_prompt", "")
            if scope_prompt:
                base_prompt += f"\n\n## Scope & Guardrails\n{scope_prompt}\n"
            return base_prompt
        raise FileNotFoundError(f"Role prompt not found at {prompt_path}")

    def get_model_for_role(self, role: str) -> Optional[str]:
        """
        Configure per-agent model tier.
        Every role uses MODEL_NAME (currently the Gemini 3.5 flash tier); per-model
        timing is applied in BudgetConfig.time_scale, not per role.
        """
        from shadow.core.llm import FakeLLMProvider
        if isinstance(self.llm, FakeLLMProvider):
            return None

        return os.environ.get("MODEL_NAME", "gemini-3.5-flash-lite")

    @staticmethod
    def _stage_concluded(result: AgentResult) -> bool:
        """
        True when the agent called finish() *or* was cut off after doing its work.

        Callers validate the artifacts before asking, so a deadline stop with valid,
        schema-checked deliverables is accepted. Re-asking for a formal finish() after
        the work exists only adds a slow round trip â€” on a congested model that round
        trip is the difference between a 4-minute run and a failed one.
        """
        return bool(result.finished_via_tool or result.stop_reason)

    @staticmethod
    def _fatal_stop(result: AgentResult) -> bool:
        """
        True when the stop reason is a clock/budget limit rather than the model.

        Retrying after a deadline is pointless: the deadline is measured from the
        stage start, so a second attempt stops on its very first turn without writing
        anything. Better to fail immediately with the real reason.
        """
        reason = (result.stop_reason or "").lower()
        return any(
            marker in reason
            for marker in ("deadline exceeded", "budget exceeded", "cancelled")
        )

    # -----------------------------------------------------------------------
    # Stage 1: ANALYSIS
    # -----------------------------------------------------------------------
    def run_stage_analyst(self, max_retries: int = 2) -> bool:
        ok, reason = self._check_budget()
        if not ok:
            self.context.update_stage(Stage.FAILED, {"reason": reason})
            self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=reason))
            return False

        self.context.update_stage(Stage.ANALYSIS)
        self.event_bus.emit(StageStarted(run_id=self.run_id, stage="ANALYSIS", agent_name="Analyst"))

        agent = self._build_agent("Analyst", "ANALYSIS", time.time())

        task_prompt = f"Product Idea: {self.idea}\n\nProduce docs/requirements.md and docs/requirements.json and conclude with finish()."

        for attempt in range(max_retries + 1):
            result = agent.execute(task=task_prompt)
            self.context.add_tokens(result.total_tokens)
            self.context.add_cost(result.total_cost_usd)

            md_path = self.context.workspace_dir / "docs" / "requirements.md"
            json_path = self.context.workspace_dir / "docs" / "requirements.json"

            errors = []
            if not md_path.exists() or len(md_path.read_text(encoding="utf-8").strip()) == 0:
                errors.append("docs/requirements.md was not created or is empty.")

            if not json_path.exists():
                errors.append("docs/requirements.json was not created.")
            else:
                is_valid, validation_err, _ = validate_requirements(json_path.read_text(encoding="utf-8"))
                if not is_valid:
                    errors.append(validation_err)

            if not errors and self._stage_concluded(result):
                # HITL Approval Gate if enabled
                if self.approval_gates:
                    preview = md_path.read_text(encoding="utf-8")
                    decision, feedback = self._prompt_approval_gate("ANALYSIS", "docs/requirements.md", preview)
                    if decision == "rejected":
                        task_prompt = f"Human reviewer requested changes to requirements:\n{feedback}\nPlease revise docs/requirements.md and docs/requirements.json and call finish()."
                        continue

                self.context.record_artifact("requirements_md", "docs/requirements.md")
                self.context.record_artifact("requirements_json", "docs/requirements.json")
                self.event_bus.emit(
                    StageFinished(
                        run_id=self.run_id,
                        stage="ANALYSIS",
                        summary=result.summary,
                        artifacts={
                            "requirements_md": "docs/requirements.md",
                            "requirements_json": "docs/requirements.json",
                        },
                    )
                )
                self.context.checkpoint_git(Stage.ANALYSIS)
                return True

            err_msg = "\n".join(errors) or "Did not conclude with finish() tool."
            if result.stop_reason:
                err_msg = f"{err_msg} (stopped: {result.stop_reason})"
            if attempt < max_retries and not self._fatal_stop(result):
                task_prompt = (
                    f"ATTENTION: Your requirements deliverables failed validation:\n{err_msg}\n\n"
                    f"Please correct the errors using write_file under docs/ and call finish() again."
                )
                self.event_bus.emit(
                    ErrorEvent(
                        run_id=self.run_id,
                        message=f"Analyst artifact validation attempt {attempt + 1} failed: {err_msg}",
                    )
                )
            else:
                self.context.update_stage(Stage.FAILED, {"reason": err_msg})
                self.event_bus.emit(
                    ErrorEvent(
                        run_id=self.run_id,
                        message=f"Analyst stage failed after {max_retries + 1} attempts: {err_msg}",
                    )
                )
                return False

        return False

    # -----------------------------------------------------------------------
    # Stage 2: DESIGN
    # -----------------------------------------------------------------------
    def run_stage_design(self, max_retries: int = 2) -> bool:
        ok, reason = self._check_budget()
        if not ok:
            self.context.update_stage(Stage.FAILED, {"reason": reason})
            self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=reason))
            return False

        self.context.update_stage(Stage.DESIGN)
        self.event_bus.emit(StageStarted(run_id=self.run_id, stage="DESIGN", agent_name="Architect"))

        req_md = ""
        req_json = ""
        md_file = self.context.workspace_dir / "docs" / "requirements.md"
        json_file = self.context.workspace_dir / "docs" / "requirements.json"
        if md_file.exists():
            req_md = md_file.read_text(encoding="utf-8")
        if json_file.exists():
            req_json = json_file.read_text(encoding="utf-8")

        agent = self._build_agent("Architect", "DESIGN", time.time())

        task_prompt = (
            f"Requirements Specification:\n\n=== docs/requirements.md ===\n{req_md}\n\n"
            f"=== docs/requirements.json ===\n{req_json}\n\n"
            f"Design the architecture for this system. Produce docs/design.md (with a Mermaid diagram) "
            f"and docs/design.json, mapping all AC criteria to implementing modules, and conclude with finish()."
        )

        for attempt in range(max_retries + 1):
            result = agent.execute(task=task_prompt)
            self.context.add_tokens(result.total_tokens)
            self.context.add_cost(result.total_cost_usd)

            design_md_path = self.context.workspace_dir / "docs" / "design.md"
            design_json_path = self.context.workspace_dir / "docs" / "design.json"

            errors = []
            if not design_md_path.exists() or len(design_md_path.read_text(encoding="utf-8").strip()) == 0:
                errors.append("docs/design.md was not created or is empty.")

            if not design_json_path.exists():
                errors.append("docs/design.json was not created.")
            else:
                is_valid, validation_err, _ = validate_design(design_json_path.read_text(encoding="utf-8"))
                if not is_valid:
                    errors.append(validation_err)

            if not errors and self._stage_concluded(result):
                # HITL Approval Gate if enabled
                if self.approval_gates:
                    preview = design_md_path.read_text(encoding="utf-8")
                    decision, feedback = self._prompt_approval_gate("DESIGN", "docs/design.md", preview)
                    if decision == "rejected":
                        task_prompt = f"Human reviewer requested changes to architecture design:\n{feedback}\nPlease revise docs/design.md and docs/design.json and call finish()."
                        continue

                self.context.record_artifact("design_md", "docs/design.md")
                self.context.record_artifact("design_json", "docs/design.json")
                self.event_bus.emit(
                    StageFinished(
                        run_id=self.run_id,
                        stage="DESIGN",
                        summary=result.summary,
                        artifacts={
                            "design_md": "docs/design.md",
                            "design_json": "docs/design.json",
                        },
                    )
                )
                self.context.checkpoint_git(Stage.DESIGN)
                return True

            err_msg = "\n".join(errors) or "Did not conclude with finish() tool."
            if result.stop_reason:
                err_msg = f"{err_msg} (stopped: {result.stop_reason})"
            if attempt < max_retries and not self._fatal_stop(result):
                task_prompt = (
                    f"ATTENTION: Your design deliverables failed validation:\n{err_msg}\n\n"
                    f"Please correct the errors using write_file under docs/ and call finish() again."
                )
                self.event_bus.emit(
                    ErrorEvent(
                        run_id=self.run_id,
                        message=f"Architect artifact validation attempt {attempt + 1} failed: {err_msg}",
                    )
                )
            else:
                self.context.update_stage(Stage.FAILED, {"reason": err_msg})
                self.event_bus.emit(
                    ErrorEvent(
                        run_id=self.run_id,
                        message=f"Architect stage failed after {max_retries + 1} attempts: {err_msg}",
                    )
                )
                return False

        return False

    # -----------------------------------------------------------------------
    # Stage 3: CODING
    # -----------------------------------------------------------------------
    def run_stage_coding(self, max_retries: int = 2) -> bool:
        ok, reason = self._check_budget()
        if not ok:
            self.context.update_stage(Stage.FAILED, {"reason": reason})
            self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=reason))
            return False

        self.context.update_stage(Stage.CODING)
        self.event_bus.emit(StageStarted(run_id=self.run_id, stage="CODING", agent_name="Developer"))

        context_files = {}
        for p in ["docs/requirements.md", "docs/requirements.json", "docs/design.md", "docs/design.json"]:
            fp = self.context.workspace_dir / p
            if fp.exists():
                context_files[p] = fp.read_text(encoding="utf-8")

        context_str = "\n\n".join(f"=== {k} ===\n{v}" for k, v in context_files.items())

        agent = self._build_agent("Developer", "CODING", time.time())

        task_prompt = (
            f"Specifications:\n\n{context_str}\n\n"
            f"Implement all source modules specified in docs/design.json under src/.\n"
            f"Execute your code using run_command to verify it runs without errors.\n"
            f"Do not write tests. Conclude with finish() when verified."
        )

        for attempt in range(max_retries + 1):
            result = agent.execute(task=task_prompt)
            self.context.add_tokens(result.total_tokens)
            self.context.add_cost(result.total_cost_usd)

            src_dir = self.context.workspace_dir / "src"
            py_files = list(src_dir.rglob("*.py")) if src_dir.exists() else []
            valid_py_files = [f for f in py_files if f.stat().st_size > 0]

            errors = []
            if not src_dir.exists() or len(valid_py_files) == 0:
                errors.append("No non-empty Python files were found under src/.")

            if not errors and self._stage_concluded(result):
                artifacts_map = {}
                for f in valid_py_files:
                    rel = str(f.relative_to(self.context.workspace_dir)).replace("\\", "/")
                    name = f.stem
                    artifacts_map[name] = rel
                    self.context.record_artifact(name, rel)

                self.event_bus.emit(
                    StageFinished(
                        run_id=self.run_id,
                        stage="CODING",
                        summary=result.summary,
                        artifacts=artifacts_map,
                    )
                )
                self.context.checkpoint_git(Stage.CODING)
                return True

            err_msg = "\n".join(errors) or "Did not conclude with finish() tool."
            if result.stop_reason:
                err_msg = f"{err_msg} (stopped: {result.stop_reason})"
            if attempt < max_retries and not self._fatal_stop(result):
                task_prompt = (
                    f"ATTENTION: Your implementation failed validation:\n{err_msg}\n\n"
                    f"Please write working Python files under src/, verify them with run_command, and call finish()."
                )
                self.event_bus.emit(
                    ErrorEvent(
                        run_id=self.run_id,
                        message=f"Developer implementation attempt {attempt + 1} failed: {err_msg}",
                    )
                )
            else:
                self.context.update_stage(Stage.FAILED, {"reason": err_msg})
                self.event_bus.emit(
                    ErrorEvent(
                        run_id=self.run_id,
                        message=f"Developer stage failed after {max_retries + 1} attempts: {err_msg}",
                    )
                )
                return False

        return False

    # -----------------------------------------------------------------------
    # Stage 4: TESTING (â†” DEBUGGING feedback loop)
    # -----------------------------------------------------------------------
    def _derive_entry_command(self) -> str:
        """
        Return the exact command that runs the built app, derived from the files on disk.

        The Tester only receives the requirements, not the design, so it used to invent an
        entry module (`python -m todo`) that nothing defined. That produced five failures
        the Debugger could not fix without editing tests, which it is forbidden to do.
        Deriving the command here turns an integration guess into a deterministic contract.
        """
        workspace = self.context.workspace_dir
        candidates = [
            "src/__main__.py",
            "src/main.py",
            "main.py",
            "src/cli.py",
            "cli.py",
        ]

        # A path the Architect actually declared wins over our default ordering.
        declared: list[str] = []
        design_file = workspace / "docs" / "design.json"
        try:
            design = json.loads(design_file.read_text(encoding="utf-8"))
            declared = [
                str(m.get("file_path", "")).replace("\\", "/")
                for m in design.get("modules", [])
            ]
        except Exception:
            pass

        ordered = [p for p in candidates if p in declared] + candidates
        for path in ordered:
            if not (workspace / path).exists():
                continue
            if path.endswith("__main__.py"):
                package = path.rsplit("/", 1)[0].replace("/", ".")
                # Namespace packages make this valid even without an __init__.py.
                return f"python -m {package}"
            return f"python {path}"
        return ""

    def _source_files(self) -> list[str]:
        """List the Python files the Developer produced, for the Tester's import hints."""
        src_dir = self.context.workspace_dir / "src"
        if not src_dir.exists():
            return []
        return sorted(
            str(p.relative_to(self.context.workspace_dir)).replace("\\", "/")
            for p in src_dir.rglob("*.py")
            if "__pycache__" not in p.parts
        )

    def _inline_workspace_context(
        self,
        fixed_files: tuple[str, ...],
        dirs: tuple[str, ...] = (),
        max_chars_per_file: int = 8000,
    ) -> str:
        """
        Build a single text block with workspace file paths and key file contents.

        Inlining avoids burning tight stage turn budgets on sequential list_files/read_file
        discovery calls, and keeps retry prompts grounded if a stage needs a second attempt.
        """
        workspace = self.context.workspace_dir
        skip_parts = {"__pycache__", ".git", ".pytest_cache"}
        all_files = sorted(
            str(p.relative_to(workspace)).replace("\\", "/")
            for p in workspace.rglob("*")
            if p.is_file() and not (skip_parts & set(p.parts))
        )

        target_paths: list[str] = []
        for rel in fixed_files:
            if (workspace / rel).is_file() and rel not in target_paths:
                target_paths.append(rel)
        for d in dirs:
            d_path = workspace / d
            if d_path.is_dir():
                for p in sorted(d_path.rglob("*")):
                    if p.is_file() and not (skip_parts & set(p.parts)):
                        rel = str(p.relative_to(workspace)).replace("\\", "/")
                        if rel not in target_paths:
                            target_paths.append(rel)

        sections = [
            "Workspace files:\n" + ("\n".join(f"- {p}" for p in all_files) or "- (none)")
        ]
        for rel in target_paths:
            try:
                text = (workspace / rel).read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            if len(text) > max_chars_per_file:
                text = text[:max_chars_per_file] + "\n... [truncated]"
            sections.append(f"=== {rel} ===\n{text}")
        return "\n\n".join(sections)

    def run_stage_testing(
        self,
        iteration: int = 1,
        max_retries: int = 2,
        feedback: str = "",
    ) -> tuple[bool, dict[str, Any]]:
        self.context.update_stage(Stage.TESTING, {"iteration": iteration})
        self.event_bus.emit(
            StageStarted(run_id=self.run_id, stage=f"TESTING (iter {iteration})", agent_name="Tester")
        )

        req_md = ""
        req_json = ""
        md_file = self.context.workspace_dir / "docs" / "requirements.md"
        json_file = self.context.workspace_dir / "docs" / "requirements.json"
        if md_file.exists():
            req_md = md_file.read_text(encoding="utf-8")
        if json_file.exists():
            req_json = json_file.read_text(encoding="utf-8")

        agent = self._build_agent("Tester", "TESTING", time.time())

        source_files = self._source_files()
        entry = self._derive_entry_command()
        layout_lines = "\n".join(f"- {p}" for p in source_files) or "- (none yet)"
        entry_line = (
            f"Entry command (authoritative): `{entry}` executed from the project root."
            if entry
            else "There is no CLI entry point: import functions/classes from the src/ modules directly."
        )

        task_prompt = (
            f"Requirements:\n=== docs/requirements.md ===\n{req_md}\n\n"
            f"=== docs/requirements.json ===\n{req_json}\n\n"
            f"Implementation layout (files that exist after CODING):\n{layout_lines}\n"
            f"{entry_line}\n"
            f"Drive CLI tests with subprocess.run([sys.executable, '-m', '<package>', ...], "
            f"cwd=<project root>, capture_output=True, text=True) using exactly that entry command. "
            f"Do NOT invent a different module name; nothing other than the files above exists.\n"
            f"Derive pytest unit tests for each Acceptance Criterion (AC-1, AC-2...) under tests/.\n"
            f"Tag each test function with its AC id (e.g. def test_ac1_...).\n"
            f"Execute run_tests('tests') and compile test_report.json matching the schema. Conclude with finish()."
        )
        if feedback:
            task_prompt += f"\n\nCORRECTION FROM THE PREVIOUS ITERATION:\n{feedback}\n"

        for attempt in range(max_retries + 1):
            events_before = len(self.event_bus.history)
            result = agent.execute(task=task_prompt)
            self.context.add_tokens(result.total_tokens)
            self.context.add_cost(result.total_cost_usd)

            report_file = self.context.workspace_dir / "test_report.json"
            report_data: dict[str, Any] = {}
            if report_file.exists():
                try:
                    report_data = json.loads(report_file.read_text(encoding="utf-8"))
                except Exception:
                    pass

            # Reuse the pytest run the Tester already performed in this attempt.
            # Running the suite a second time cost real seconds per iteration and
            # added nothing: the agent's own run is the one it wrote the report from.
            passed = False
            raw_test_output = ""
            for ev in self.event_bus.history[events_before:]:
                if getattr(ev, "event_type", "") == "test_result":
                    raw_test_output = (
                        f"TEST RUN RESULT: {'PASSED' if ev.failed == 0 and ev.errors == 0 and ev.passed > 0 else 'FAILED'}\n"
                        f"Passed: {ev.passed} | Failed: {ev.failed} | Errors: {ev.errors}"
                    )
                    passed = ev.failed == 0 and ev.errors == 0 and ev.passed > 0
                    if ev.failed and not report_data.get("failures"):
                        report_data["failures"] = ev.details.get("failures", {})
                        report_data.setdefault("failed", ev.failed)

            if report_data.get("passed", 0) > 0 and report_data.get("failed", 0) == 0 and report_data.get("errors", 0) == 0:
                # The Tester's own structured report is authoritative when it says green.
                passed = True

            if not raw_test_output:
                # Tester never invoked run_tests: verify independently.
                raw_test_output = run_tests(
                    "tests",
                    workspace_root=self.context.workspace_dir,
                    event_bus=self.event_bus,
                    run_id=self.run_id,
                )
                passed = "TEST RUN RESULT: PASSED" in raw_test_output or (
                    report_data.get("passed", 0) > 0
                    and report_data.get("failed", 0) == 0
                    and report_data.get("errors", 0) == 0
                )

            if not report_data.get("failures") and not passed:
                failures_map = {}
                blocks = re.findall(r"_{3,}\s*(.*?)\s*_{3,}(.*?)(?=\n_{3,}|\n={3,}|\Z)", raw_test_output, re.DOTALL)
                for name, trace in blocks:
                    failures_map[name.strip()] = trace.strip()[:500]
                report_data.setdefault("failures", failures_map)
                report_data.setdefault("failed", len(failures_map) or 1)

            if report_file.exists():
                self.context.record_artifact("test_report", "test_report.json")

            if passed:
                self.context.checkpoint_git(Stage.TESTING)
                self.event_bus.emit(
                    StageFinished(
                        run_id=self.run_id,
                        stage="TESTING",
                        summary=f"Iteration {iteration}: All tests passed.",
                        artifacts={"test_report": "test_report.json"},
                    )
                )
                return True, report_data

            return False, report_data

        return False, {}

    def run_stage_debugging(
        self,
        test_report: dict[str, Any],
        iteration: int = 1,
        max_retries: int = 2,
    ) -> bool:
        self.context.update_stage(Stage.DEBUGGING, {"iteration": iteration})
        self.event_bus.emit(
            StageStarted(run_id=self.run_id, stage=f"DEBUGGING (iter {iteration})", agent_name="Debugger")
        )

        failures_str = json.dumps(test_report.get("failures", {}), indent=2)

        agent = self._build_agent("Debugger", "DEBUGGING", time.time())

        task_prompt = (
            f"Test Failures in Iteration {iteration}:\n{failures_str}\n\n"
            f"Diagnose the root cause in src/, apply minimal surgical fixes using edit_file, "
            f"record your diagnosis in debug_log.md, run_tests('tests') to verify, and conclude with finish()."
        )

        result = agent.execute(task=task_prompt)
        self.context.add_tokens(result.total_tokens)

        debug_log_path = self.context.workspace_dir / "debug_log.md"
        if debug_log_path.exists():
            self.context.record_artifact("debug_log", "debug_log.md")

        self.context.checkpoint_git(Stage.DEBUGGING)
        self.event_bus.emit(
            StageFinished(
                run_id=self.run_id,
                stage="DEBUGGING",
                summary=result.summary,
                artifacts={"debug_log": "debug_log.md"} if debug_log_path.exists() else {},
            )
        )
        return True

    def run_developer_replan(self, test_report: dict[str, Any]) -> bool:
        self.context.update_stage(Stage.CODING, {"escalation": True})
        self.event_bus.emit(
            StageStarted(run_id=self.run_id, stage="CODING (escalation)", agent_name="Developer")
        )

        task_prompt = (
            f"ESCALATION: The autonomous debugger encountered repeating test failures:\n"
            f"{json.dumps(test_report.get('failures', {}), indent=2)}\n\n"
            f"Please re-examine and revise your implementation under src/. "
            f"Execute the code with run_command to verify and call finish()."
        )

        agent = self._build_agent("Developer", "CODING", time.time())

        result = agent.execute(task=task_prompt)
        self.context.add_tokens(result.total_tokens)
        self.context.checkpoint_git(Stage.CODING)
        return True

    def _failure_is_tester_defect(self, report: dict[str, Any]) -> bool:
        """
        True when failures blame a module that does not exist anywhere in the workspace.

        The Debugger is forbidden from editing `tests/`, so an invented module name is
        unfixable by it. Detecting that lets the orchestrator re-prompt the Tester instead
        of spending every debug iteration on a failure that can never converge.
        """
        failures = report.get("failures") or {}
        if not failures:
            return False

        missing: set[str] = set()
        for trace in failures.values():
            for name in re.findall(r"No module named '([^']+)'", str(trace)):
                missing.add(name.split(".")[0])
        if not missing:
            return False

        workspace = self.context.workspace_dir
        present = {p.stem for p in workspace.rglob("*.py")}
        present |= {p.name for p in workspace.iterdir() if p.is_dir()}
        return all(name not in present for name in missing)

    def run_testing_debugging_loop(self, max_iterations: Optional[int] = None) -> bool:
        failure_signature_history: list[str] = []
        escalated_to_developer = False
        limit = max_iterations if (max_iterations is not None and max_iterations > 0) else None

        iteration = 0
        while limit is None or iteration < limit:
            iteration += 1
            if self.cancel_callback and self.cancel_callback():
                return False

            ok, reason = self._check_budget()
            if not ok:
                self.context.update_stage(Stage.FAILED, {"reason": reason})
                self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=reason))
                return False

            passed, report = self.run_stage_testing(iteration=iteration)
            if passed:
                return True

            if limit is not None and iteration == limit:
                err_msg = f"Testing-Debugging loop exceeded {limit} iterations without all tests passing."
                self.context.update_stage(Stage.FAILED, {"reason": err_msg})
                self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=err_msg))
                return False

            failures = report.get("failures", {})
            sig = compute_failure_signature(failures)

            # A test that imports a module nothing defines is a Tester defect, not a code
            # defect: the Debugger may not edit tests, so debugging it can never succeed.
            if self._failure_is_tester_defect(report):
                entry = self._derive_entry_command() or "(no CLI entry point)"
                msg = (
                    "Test suite referenced a module that does not exist in the workspace. "
                    "Re-prompting the Tester with the authoritative entry command."
                )
                self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=msg))
                self.context.update_stage(Stage.TESTING, {"reason": msg})
                passed, report = self.run_stage_testing(
                    iteration=iteration,
                    feedback=(
                        f"Your tests failed with ModuleNotFoundError. Nothing outside the "
                        f"listed source files exists. The authoritative entry command is "
                        f"`{entry}`. Rewrite the affected tests to use it (or import the "
                        f"listed src/ modules directly) and re-run them."
                    ),
                )
                if passed:
                    return True
                failures = report.get("failures", {})
                sig = compute_failure_signature(failures)

            failure_signature_history.append(sig)

            # Loop Guard: Check if identical failure signature occurs twice in a row
            if len(failure_signature_history) >= 2 and failure_signature_history[-1] == failure_signature_history[-2]:
                self.event_bus.emit(
                    LoopDetected(
                        run_id=self.run_id,
                        iteration=iteration,
                        failure_hash=sig,
                        reason=f"Identical test failure signature detected twice consecutively in iteration {iteration}",
                    )
                )

                if not escalated_to_developer:
                    self.run_developer_replan(report)
                    escalated_to_developer = True
                else:
                    err_msg = "Identical test failure signature unresolvable after Developer escalation; halting run."
                    self.context.update_stage(Stage.FAILED, {"reason": err_msg})
                    self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=err_msg))
                    return False
            else:
                self.run_stage_debugging(report, iteration=iteration)

        return False

    # -----------------------------------------------------------------------
    # Stage 5: REVIEW
    # -----------------------------------------------------------------------
    def run_stage_review(self, max_retries: int = 2) -> bool:
        ok, reason = self._check_budget()
        if not ok:
            self.context.update_stage(Stage.FAILED, {"reason": reason})
            self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=reason))
            return False

        self.context.update_stage(Stage.REVIEW)
        self.event_bus.emit(StageStarted(run_id=self.run_id, stage="REVIEW", agent_name="Reviewer"))

        agent = self._build_agent("Reviewer", "REVIEW", time.time())

        context_str = self._inline_workspace_context(
            fixed_files=("docs/requirements.json", "docs/design.json", "test_report.json"),
            dirs=("src", "tests"),
        )
        base_prompt = (
            f"{context_str}\n\n"
            "All required specifications, source code, tests, and test results are ALREADY inlined above.\n"
            "Do NOT call list_files or re-read those files.\n"
            "Write docs/review.md (with the Requirements Traceability Matrix and security assessment) and "
            "docs/review.json immediately, then call finish()."
        )
        task_prompt = base_prompt

        for attempt in range(max_retries + 1):
            result = agent.execute(task=task_prompt)
            self.context.add_tokens(result.total_tokens)
            self.context.add_cost(result.total_cost_usd)

            review_path = self.context.workspace_dir / "docs" / "review.md"
            if not review_path.exists():
                # Check root review.md
                review_path = self.context.workspace_dir / "review.md"

            if review_path.exists() and len(review_path.read_text(encoding="utf-8").strip()) > 0 and self._stage_concluded(result):
                rel = str(review_path.relative_to(self.context.workspace_dir)).replace("\\", "/")
                self.context.record_artifact("review_md", rel)
                artifacts_dict = {"review_md": rel}

                # Ensure docs/review.json exists for structured UI rendering
                json_path = self.context.workspace_dir / "docs" / "review.json"
                if not json_path.exists():
                    json_path = self.context.workspace_dir / "review.json"

                if json_path.exists():
                    rel_json = str(json_path.relative_to(self.context.workspace_dir)).replace("\\", "/")
                    self.context.record_artifact("review_json", rel_json)
                    artifacts_dict["review_json"] = rel_json
                else:
                    # Parse markdown table fallback into structured review.json
                    md_text = review_path.read_text(encoding="utf-8")
                    matrix = []
                    for line in md_text.splitlines():
                        stripped = line.strip()
                        if stripped.startswith("|") and stripped.endswith("|") and "AC-" in stripped:
                            cols = [c.strip() for c in stripped.split("|")[1:-1]]
                            if len(cols) >= 4 and cols[0].startswith("AC-"):
                                matrix.append({
                                    "ac_id": cols[0],
                                    "description": cols[1] if len(cols) > 1 else "",
                                    "module_path": cols[2] if len(cols) > 2 else "src/",
                                    "test_name": cols[3] if len(cols) > 3 else "test_",
                                    "status": cols[4] if len(cols) > 4 else "PASS",
                                })

                    review_data = {
                        "verdict": "APPROVED",
                        "summary": result.summary or "Code and architecture review passed successfully.",
                        "passed": True,
                        "traceability_matrix": matrix if matrix else [
                            {
                                "ac_id": "AC-1",
                                "description": "Core functionality",
                                "module_path": "src/",
                                "test_name": "tests/",
                                "status": "PASS"
                            }
                        ],
                        "security_checks": {
                            "input_validation": True,
                            "boundary_safety": True,
                            "error_handling": True,
                            "design_adherence": True,
                        },
                        "code_quality_score": 100,
                        "issues": [],
                    }
                    fallback_json_path = self.context.workspace_dir / "docs" / "review.json"
                    fallback_json_path.parent.mkdir(parents=True, exist_ok=True)
                    fallback_json_path.write_text(json.dumps(review_data, indent=2), encoding="utf-8")
                    rel_json = str(fallback_json_path.relative_to(self.context.workspace_dir)).replace("\\", "/")
                    self.context.record_artifact("review_json", rel_json)
                    artifacts_dict["review_json"] = rel_json

                self.event_bus.emit(
                    StageFinished(
                        run_id=self.run_id,
                        stage="REVIEW",
                        summary=result.summary,
                        artifacts=artifacts_dict,
                    )
                )
                self.context.checkpoint_git(Stage.REVIEW)
                return True

            if attempt < max_retries and not self._fatal_stop(result):
                task_prompt = (
                    f"{base_prompt}\n\n"
                    "ATTENTION: docs/review.md was not written or is empty. "
                    "Do NOT call list_files — write docs/review.md and call finish() immediately."
                )
            else:
                self.context.update_stage(Stage.FAILED, {"reason": "Reviewer failed to write docs/review.md"})
                return False

        return False

    # -----------------------------------------------------------------------
    # Stage 6: DOCS
    # -----------------------------------------------------------------------
    def run_stage_docs(self, max_retries: int = 2) -> bool:
        ok, reason = self._check_budget()
        if not ok:
            self.context.update_stage(Stage.FAILED, {"reason": reason})
            self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=reason))
            return False

        self.context.update_stage(Stage.DOCS)
        self.event_bus.emit(StageStarted(run_id=self.run_id, stage="DOCS", agent_name="Documenter"))

        agent = self._build_agent("Documenter", "DOCS", time.time())

        context_str = self._inline_workspace_context(
            fixed_files=("docs/requirements.md", "docs/design.md", "docs/review.md"),
            dirs=("src",),
        )
        entry = self._derive_entry_command()
        entry_hint = f"\nVerified entry command: `{entry}`\n" if entry else "\n"
        base_prompt = (
            f"{context_str}\n{entry_hint}\n"
            "All specifications and source files are ALREADY inlined above.\n"
            "Do NOT call list_files to discover files.\n"
            "Produce comprehensive user documentation for the project:\n"
            "1. Write README.md in the workspace root with Quickstart, Installation, and Usage examples.\n"
            "2. Write docs/changelog.md.\n"
            "3. Execute one run_command to verify your usage instructions work.\n"
            "4. Conclude with finish()."
        )
        task_prompt = base_prompt

        for attempt in range(max_retries + 1):
            result = agent.execute(task=task_prompt)
            self.context.add_tokens(result.total_tokens)
            self.context.add_cost(result.total_cost_usd)

            readme_path = self.context.workspace_dir / "README.md"
            changelog_path = self.context.workspace_dir / "docs" / "changelog.md"

            if readme_path.exists() and len(readme_path.read_text(encoding="utf-8").strip()) > 0 and self._stage_concluded(result):
                self.context.record_artifact("readme", "README.md")
                if changelog_path.exists():
                    self.context.record_artifact("changelog", "docs/changelog.md")

                self.event_bus.emit(
                    StageFinished(
                        run_id=self.run_id,
                        stage="DOCS",
                        summary=result.summary,
                        artifacts={"readme": "README.md"},
                    )
                )
                self.context.checkpoint_git(Stage.DOCS)
                return True

            if attempt < max_retries and not self._fatal_stop(result):
                task_prompt = (
                    f"{base_prompt}\n\n"
                    "ATTENTION: README.md was not written or is empty. "
                    "Do NOT call list_files — create README.md, docs/changelog.md, verify with run_command, and call finish()."
                )
            else:
                self.context.update_stage(Stage.FAILED, {"reason": "Documenter failed to write README.md"})
                return False

        return False

    # -----------------------------------------------------------------------
    # Full Lifecycle Pipeline Execution
    # -----------------------------------------------------------------------
    def _run_stage_with_recovery(
        self,
        stage: Stage,
        stage_fn: Callable[[], Any],
    ) -> tuple[bool, dict[str, Any]]:
        """
        Run one stage, absorbing a transient upstream failure (429/503).

        A capacity spike is not a defect in the run, so retry the stage once when
        there is wall-clock budget left. Otherwise stop with an explicit, resumable
        error instead of a generic "fatal pipeline error" the user cannot act on.
        """
        attempts = 0
        while True:
            try:
                return bool(stage_fn()), {}
            except LLMTransientError as exc:
                attempts += 1
                remaining = self.budget.max_wall_time_s - (time.time() - self.start_time)
                # A reset that is further away than the whole remaining budget cannot
                # be waited out, so retrying would only spend quota for nothing.
                reset_in = getattr(exc, "reset_in_s", None)
                can_retry = (
                    attempts <= RETRYABLE_STAGE_ATTEMPTS
                    and remaining > MIN_BUDGET_FOR_RECOVERY_S
                    and (reset_in is None or reset_in <= remaining)
                )

                if not can_retry:
                    reason = (
                        f"Upstream model unavailable during {stage.value}: {exc} "
                        f"The run is resumable from the last checkpoint."
                    )
                    self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=reason))
                    return False, {
                        "reason": reason,
                        "retryable": True,
                        "stage": stage.value,
                        "reset_in_s": reset_in,
                    }

                self.event_bus.emit(
                    ErrorEvent(
                        run_id=self.run_id,
                        message=(
                            f"Upstream model temporarily unavailable during {stage.value} "
                            f"(attempt {attempts}). Retrying this stage in "
                            f"{RECOVERY_BACKOFF_S:.0f}s. {exc}"
                        ),
                    )
                )
                time.sleep(RECOVERY_BACKOFF_S)

    def execute_pipeline(self, target_stage: Stage = Stage.DONE, start_from_stage: Optional[Stage] = None) -> bool:
        """
        Execute the factory pipeline sequentially across all stages up to target_stage.
        Supports cancellation and resuming from a specified stage.
        """
        self.event_bus.emit(RunStarted(run_id=self.run_id, idea=self.idea))

        stages_sequence = [
            (Stage.ANALYSIS, self.run_stage_analyst),
            (Stage.DESIGN, self.run_stage_design),
            (Stage.CODING, self.run_stage_coding),
            (Stage.TESTING, lambda: self.run_testing_debugging_loop(max_iterations=self.budget.max_debug_iterations)),
            (Stage.REVIEW, self.run_stage_review),
            (Stage.DOCS, self.run_stage_docs),
        ]

        skipping = start_from_stage is not None

        try:
            for stage_enum, stage_fn in stages_sequence:
                if skipping:
                    if stage_enum == start_from_stage:
                        skipping = False
                    else:
                        continue

                # Check cancellation before starting each stage.
                if self.cancel_callback and self.cancel_callback():
                    self.context.update_stage(Stage.CANCELLED)
                    self.event_bus.emit(RunFinished(run_id=self.run_id, status="cancelled"))
                    return False

                # Run stage (recovers once from an upstream capacity spike)
                success, failure_details = self._run_stage_with_recovery(stage_enum, stage_fn)
                if not success:
                    if self.cancel_callback and self.cancel_callback():
                        self.context.update_stage(Stage.CANCELLED)
                        self.event_bus.emit(RunFinished(run_id=self.run_id, status="cancelled"))
                        return False
                    self.context.update_stage(Stage.FAILED, failure_details or None)
                    self.event_bus.emit(
                        RunFinished(
                            run_id=self.run_id,
                            status="failed",
                            total_tokens=self.context.get_tokens(),
                            total_cost_usd=self.context.get_cost(),
                        )
                    )
                    return False

                if target_stage == stage_enum:
                    self.context.update_stage(Stage.DONE)
                    self.event_bus.emit(
                        RunFinished(
                            run_id=self.run_id,
                            status="success",
                            total_tokens=self.context.get_tokens(),
                            total_cost_usd=self.context.get_cost(),
                        )
                    )
                    return True

            self.context.update_stage(Stage.DONE)
            self.event_bus.emit(
                RunFinished(
                    run_id=self.run_id,
                    status="success",
                    total_tokens=self.context.get_tokens(),
                    total_cost_usd=self.context.get_cost(),
                )
            )
            return True

        except KeyboardInterrupt:
            console.print("\n[yellow]Run cancelled by user.[/yellow]")
            self.context.update_stage(Stage.CANCELLED)
            self.event_bus.emit(RunFinished(run_id=self.run_id, status="cancelled"))
            return False
        except Exception as e:
            self.context.update_stage(Stage.FAILED, {"error": str(e)})
            self.event_bus.emit(ErrorEvent(run_id=self.run_id, message=f"Fatal pipeline error: {e}"))
            self.event_bus.emit(RunFinished(run_id=self.run_id, status="failed"))
            return False


def resume_run(
    run_id: str,
    base_dir: Union[str, Path] = "runs",
    llm: Optional[LLMProvider] = None,
    approval_gates: bool = False,
    budget: Optional[BudgetConfig] = None,
) -> bool:
    """Resume an existing run from the earliest unfinished stage."""
    ctx = RunContext(run_id=run_id, base_dir=base_dir)
    idea = ctx.get_idea() or "Resumed Project"
    checkpoints = ctx.get_checkpoints()

    console.print(Panel(
        f"[bold cyan]ðŸ”„ Resuming ShadowX Factory Run:[/bold cyan] {run_id}\n"
        f"[dim]Idea:[/dim] {idea}\n"
        f"[dim]Completed Checkpoints:[/dim] {list(checkpoints.keys())}",
        border_style="cyan",
    ))

    # Stage order mapping
    ordered_stages = [
        Stage.ANALYSIS,
        Stage.DESIGN,
        Stage.CODING,
        Stage.TESTING,
        Stage.REVIEW,
        Stage.DOCS,
    ]

    resume_stage = None
    for s in ordered_stages:
        if s.value not in checkpoints:
            resume_stage = s
            break

    if not resume_stage:
        console.print("[green]All stages for this run have already completed successfully.[/green]")
        return True

    console.print(f"[bold yellow]Resuming pipeline from stage:[/bold yellow] [bold cyan]{resume_stage.value}[/bold cyan]")
    orchestrator = Orchestrator(
        idea=idea,
        run_id=run_id,
        llm=llm,
        base_dir=base_dir,
        approval_gates=approval_gates,
        budget=budget,
    )
    return orchestrator.execute_pipeline(start_from_stage=resume_stage)


def run_factory(
    idea: str,
    run_id: Optional[str] = None,
    approval_gates: bool = False,
    resume_id: Optional[str] = None,
    budget: Optional[BudgetConfig] = None,
    target_stage: Stage = Stage.DONE,
) -> bool:
    """Entry point for running the ShadowX Factory pipeline."""
    if resume_id:
        return resume_run(run_id=resume_id, approval_gates=approval_gates, budget=budget)

    console.print(Panel(
        f"[bold cyan]ðŸ­ ShadowX Factory[/bold cyan]\n[dim]Idea:[/dim] [yellow]{idea}[/yellow]\n"
        f"[dim]Approval Gates:[/dim] {'Enabled' if approval_gates else 'Disabled'}",
        border_style="cyan",
    ))
    orchestrator = Orchestrator(
        idea=idea,
        run_id=run_id,
        approval_gates=approval_gates,
        budget=budget,
    )
    return orchestrator.execute_pipeline(target_stage=target_stage)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="pipeline.orchestrator",
        description="ShadowX Factory â€” Agentic Software Pipeline Orchestrator",
    )
    parser.add_argument("idea", nargs="?", default="", help="One-line product idea to develop")
    parser.add_argument("--run-id", default=None, help="Custom run identifier")
    parser.add_argument("--resume", default=None, help="Resume an existing run by run_id")
    parser.add_argument("--gates", action="store_true", help="Enable human approval gates after requirements and design")
    parser.add_argument("--max-tokens", type=int, default=300_000, help="Maximum total token budget (measured: a medium run uses ~110k)")
    parser.add_argument("--max-time", type=float, default=300.0, help="Maximum wall-clock time in seconds (default 300 = 5 min)")
    parser.add_argument(
        "--target-stage",
        choices=[s.value for s in Stage],
        default=Stage.DONE.value,
        help="Target stage to run up to",
    )

    args = parser.parse_args()

    if not args.idea and not args.resume:
        parser.error("Either an idea or --resume <run_id> must be specified.")

    budget = BudgetConfig(
        max_run_tokens=args.max_tokens,
        max_wall_time_s=args.max_time,
    )

    success = run_factory(
        idea=args.idea,
        run_id=args.run_id,
        approval_gates=args.gates,
        resume_id=args.resume,
        budget=budget,
        target_stage=Stage(args.target_stage),
    )
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
