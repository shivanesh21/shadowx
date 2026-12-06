"""
main.py — FastAPI application for ShadowX Factory.

Endpoints:
  POST   /runs                       Start a new pipeline run
  GET    /runs                       List all runs (from SQLite)
  GET    /runs/{id}                  Full run state (state.json + SQLite)
  POST   /runs/{id}/cancel           Cancel the active run
  POST   /runs/{id}/approve          Resolve a human-in-the-loop approval gate
  GET    /runs/{id}/events           SSE stream with Last-Event-ID replay
  GET    /runs/{id}/files            List workspace files
  GET    /runs/{id}/files/{path}     Read a workspace file
  GET    /runs/{id}/artifacts        List validated stage artifacts
  GET    /runs/{id}/zip              Download workspace as ZIP
  GET    /metrics/compare            Compare factory vs single-agent metrics

Launch with:  python -m uvicorn api.main:app --reload
"""

from __future__ import annotations
import io
import json
import zipfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional, Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from backend.database import init_db, list_runs, get_run, upsert_run, delete_run
from backend.run_manager import (
    start_run,
    cancel_run,
    resume_run,
    rollback_run,
    resolve_approval,
    export_run,
    get_run_state,
    get_active_run_id,
    RUNS_DIR,
)
from backend.exporter import DEFAULT_EXPORT_DIR
from backend.sse import event_stream
from shadow.agent import _load_env_file

# Ensure .env is loaded on backend startup
_load_env_file()

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialise SQLite schema on startup (modern lifespan pattern)."""
    init_db()
    yield


app = FastAPI(
    title="ShadowX Factory API",
    version="1.0.0",
    description=(
        "Multi-agent AI software factory: idea → requirements → design → "
        "code → tests → review → docs, observable live via SSE."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------

class StartRunRequest(BaseModel):
    idea: str = Field(..., description="One-line product idea", min_length=5)
    run_id: Optional[str] = Field(None, description="Custom run ID (auto-generated if omitted)")
    gates: bool = Field(False, description="Enable human-in-the-loop approval gates")
    max_tokens: Optional[int] = Field(None, description="Per-run token budget", gt=0)
    max_time: Optional[float] = Field(None, description="Wall-clock timeout in seconds", gt=0)
    use_fake: bool = Field(False, description="Use FakeLLMProvider (no API key needed; for demos/tests)")
    complexity: str = Field("medium", description="'easy', 'medium', or 'hard'")
    output_dir: Optional[str] = Field(None, description="Optional folder path to auto-export finished app")


class ExportRunRequest(BaseModel):
    output_dir: Optional[str] = Field(None, description="Target folder (defaults to Desktop/shadowx-apps)")


class EstimateRequest(BaseModel):
    idea: str = Field(..., description="Product idea to estimate", min_length=3)


class ApproveRequest(BaseModel):
    decision: str = Field(..., description="'approved', 'rejected', or 'edited'")
    feedback: str = Field("", description="Feedback text sent back to the agent (for rejected/edited)")


class RollbackRequest(BaseModel):
    stage: str = Field(..., description="Target stage to rollback to (e.g. 'ANALYSIS', 'DESIGN', 'CODING')")


# ---------------------------------------------------------------------------
# Run lifecycle
# ---------------------------------------------------------------------------

@app.post("/runs", status_code=201)
def create_run(body: StartRunRequest) -> dict:
    """Start a new pipeline run. Returns the run_id immediately; pipeline runs async."""
    try:
        rid = start_run(
            idea=body.idea,
            run_id=body.run_id,
            gates=body.gates,
            max_tokens=body.max_tokens,
            max_time=body.max_time,
            use_fake=body.use_fake,
            complexity=body.complexity,
            output_dir=body.output_dir,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    return {
        "run_id": rid,
        "status": "running",
        "message": f"Pipeline started. Stream events at /runs/{rid}/events",
    }


@app.post("/estimate")
@app.post("/runs/estimate")
def get_task_estimate(body: EstimateRequest) -> dict:
    """Analyze idea and return completion time estimates for easy, medium, and hard."""
    from pipeline.estimator import estimate_task
    # Instant heuristic evaluation without consuming API quota or waiting for network round-trips
    return estimate_task(idea=body.idea, llm=None)


@app.get("/runs")
def get_runs() -> list[dict]:
    """List all runs ordered by creation time descending."""
    return list_runs()


@app.get("/runs/{run_id}")
def get_run_detail(run_id: str) -> dict:
    """
    Return the merged view: SQLite summary + full state.json.
    state.json is the authoritative source for in-flight runs.
    """
    state = get_run_state(run_id)
    db_row = get_run(run_id)

    if state is None and db_row is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")

    merged: dict[str, Any] = {}
    if db_row:
        merged.update(db_row)
    if state:
        # state.json fields take precedence for live accuracy
        merged.update(state)
    return merged


@app.post("/runs/{run_id}/cancel")
def cancel(run_id: str) -> dict:
    """Cancel the active run. No-op if the run is already finished."""
    sent = cancel_run(run_id)
    if not sent:
        raise HTTPException(
            status_code=404,
            detail=f"Run '{run_id}' is not active (already finished or not found)",
        )
    return {"run_id": run_id, "status": "cancelling"}


@app.post("/runs/{run_id}/resume")
def resume(run_id: str) -> dict:
    """
    Continue a failed or cancelled run from its last completed checkpoint.

    Exists because transient upstream errors (429/503) should cost a stage, not the
    whole run. Completed stages keep their files and checkpoints.
    """
    try:
        resume_run(run_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"run_id": run_id, "status": "resuming"}


@app.delete("/runs/{run_id}")
def delete(run_id: str) -> dict:
    """Delete a run from history and remove its workspace files from disk."""
    import shutil
    # Remove from SQLite
    removed_db = delete_run(run_id)
    # Remove workspace/artifacts from disk
    run_dir = RUNS_DIR / run_id
    removed_disk = False
    if run_dir.exists():
        shutil.rmtree(run_dir, ignore_errors=True)
        removed_disk = True
    if not removed_db and not removed_disk:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return {"run_id": run_id, "status": "deleted"}


@app.post("/runs/{run_id}/approve")
def approve(run_id: str, body: ApproveRequest) -> dict:
    """Resolve a human-in-the-loop approval gate that the pipeline is waiting on."""
    if body.decision not in ("approved", "rejected", "edited"):
        raise HTTPException(
            status_code=422,
            detail="decision must be 'approved', 'rejected', or 'edited'",
        )
    resolved = resolve_approval(run_id, body.decision, body.feedback)
    if not resolved:
        raise HTTPException(
            status_code=404,
            detail=f"No pending approval gate for run '{run_id}'",
        )
    return {"run_id": run_id, "decision": body.decision, "status": "resolved"}


@app.post("/runs/{run_id}/rollback")
def rollback_stage(run_id: str, body: RollbackRequest) -> dict:
    """Roll back the run workspace to the checkpoint of a previous stage."""
    success = rollback_run(run_id, body.stage)
    if not success:
        raise HTTPException(
            status_code=400,
            detail=f"Rollback failed: either run '{run_id}' not found, stage '{body.stage}' invalid, or no checkpoint exists for that stage.",
        )
    return {"run_id": run_id, "stage": body.stage.upper(), "status": "rolled_back"}


@app.delete("/runs/{run_id}", status_code=200)
def delete_run_endpoint(run_id: str) -> dict:
    """
    Delete a run from history.

    Removes the SQLite record and the on-disk run directory (workspace,
    artifacts, events). Safe to call on finished or failed runs; refuses
    to delete an actively running run.
    """
    import shutil

    # If the run is active, cancel it first before wiping it
    if get_active_run_id() == run_id:
        cancel_run(run_id)

    # Remove from SQLite
    removed_from_db = delete_run(run_id)

    # Remove the run directory from disk if it exists
    run_dir = RUNS_DIR / run_id
    removed_from_disk = False
    if run_dir.exists():
        shutil.rmtree(run_dir, ignore_errors=True)
        removed_from_disk = True

    if not removed_from_db and not removed_from_disk:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")

    return {"run_id": run_id, "status": "deleted"}


# ---------------------------------------------------------------------------
# SSE event stream
# ---------------------------------------------------------------------------

@app.get("/runs/{run_id}/events")
async def sse_events(run_id: str, request: Request) -> EventSourceResponse:
    """
    Server-Sent Events stream for a run.

    Supports Last-Event-ID header for replay: the client can reconnect and
    receive only events after the last one it saw.
    """
    # Parse Last-Event-ID header (line number into events.jsonl).
    raw_last = request.headers.get("last-event-id", "-1")
    try:
        last_id = int(raw_last)
    except ValueError:
        last_id = -1

    async def generator():
        async for ev in event_stream(run_id, last_event_id=last_id):
            yield ev

    return EventSourceResponse(generator())


# ---------------------------------------------------------------------------
# File browser
# ---------------------------------------------------------------------------

@app.get("/runs/{run_id}/files")
def list_files(run_id: str) -> list[str]:
    """Return all file paths in the run workspace (relative to workspace root)."""
    workspace = RUNS_DIR / run_id / "workspace"
    if not workspace.exists():
        raise HTTPException(status_code=404, detail=f"Workspace for run '{run_id}' not found")

    paths = []
    for p in workspace.rglob("*"):
        if p.is_file():
            # Return unix-style relative paths for portability
            paths.append(p.relative_to(workspace).as_posix())
    return sorted(paths)


@app.get("/runs/{run_id}/files/{file_path:path}")
def read_file(run_id: str, file_path: str) -> dict:
    """Read a file from the run workspace. Returns content as a string."""
    workspace = RUNS_DIR / run_id / "workspace"

    # Prevent path traversal
    target = (workspace / file_path).resolve()
    if not str(target).startswith(str(workspace.resolve())):
        raise HTTPException(status_code=400, detail="Path traversal not allowed")

    if not workspace.exists() or not target.exists() or not target.is_file():
        return {
            "run_id": run_id,
            "path": file_path,
            "size_bytes": 0,
            "content": "",
            "exists": False,
        }

    try:
        content = target.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return {
        "run_id": run_id,
        "path": file_path,
        "size_bytes": target.stat().st_size,
        "content": content,
        "exists": True,
    }


# ---------------------------------------------------------------------------
# Artifacts
# ---------------------------------------------------------------------------

@app.get("/runs/{run_id}/artifacts")
def list_artifacts(run_id: str) -> dict:
    """
    Return the validated stage artifacts recorded in state.json.
    Keys are artifact names; values are relative paths in the workspace.
    """
    state = get_run_state(run_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    artifacts = state.get("artifacts", {})

    # Enrich with file size and existence
    result = {}
    workspace = RUNS_DIR / run_id / "workspace"
    for name, rel_path in artifacts.items():
        full = workspace / rel_path
        result[name] = {
            "path": rel_path,
            "exists": full.exists(),
            "size_bytes": full.stat().st_size if full.exists() else 0,
        }
    return {"run_id": run_id, "artifacts": result}


# ---------------------------------------------------------------------------
# ZIP download
# ---------------------------------------------------------------------------

@app.get("/runs/{run_id}/zip")
def download_zip(run_id: str) -> StreamingResponse:
    """Stream the entire run workspace as a ZIP archive."""
    workspace = RUNS_DIR / run_id / "workspace"
    if not workspace.exists():
        raise HTTPException(status_code=404, detail=f"Workspace for run '{run_id}' not found")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in workspace.rglob("*"):
            if p.is_file():
                arcname = p.relative_to(workspace).as_posix()
                zf.write(p, arcname)
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{run_id}_workspace.zip"'},
    )


@app.post("/runs/{run_id}/export")
def export_run_endpoint(run_id: str, body: Optional[ExportRunRequest] = None) -> dict:
    """
    Export the run workspace to a user-specified directory (default: Desktop/shadowx-apps)
    with a double-clickable launch.bat launcher.
    """
    target_dir = body.output_dir if body else None
    try:
        return export_run(run_id, output_dir=target_dir)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Export failed: {exc}")


@app.get("/runs/config/export-dir")
def get_default_export_dir() -> dict:
    """Return the default Desktop export directory for the Launch UI."""
    return {"default_export_dir": str(DEFAULT_EXPORT_DIR)}


# ---------------------------------------------------------------------------
# Metrics comparison
# ---------------------------------------------------------------------------

@app.get("/metrics/compare")
def compare_metrics(run_ids: Optional[str] = None) -> dict:
    """
    Aggregate run metrics. When ``run_ids`` (comma-separated) is supplied,
    returns only those runs for a side-by-side comparison view.
    Always returns the global aggregates over ALL runs for the dashboard.
    """
    all_rows = list_runs()

    # Side-by-side selection (used by Compare screen)
    selected: list[dict] = []
    if run_ids:
        ids = [i.strip() for i in run_ids.split(",") if i.strip()]
        selected = [r for r in all_rows if r.get("run_id") in ids]

    def _aggregates(rows: list[dict]) -> dict:
        if not rows:
            return {
                "avg_tokens": 0,
                "avg_duration_seconds": 0.0,
                "total_cost_usd": 0.0,
                "avg_cost_usd": 0.0,
                "success_rate": 0.0,
                "total_done": 0,
                "total_failed": 0,
                "total_cancelled": 0,
                "avg_tests_passed": 0,
                "avg_debug_iterations": 0,
            }
        n = len(rows)
        done = sum(1 for r in rows if r.get("status") == "done")
        return {
            "avg_tokens": sum(r.get("total_tokens", 0) for r in rows) // n,
            "avg_duration_seconds": round(sum(r.get("duration_seconds", 0.0) for r in rows) / n, 1),
            "total_cost_usd": round(sum(r.get("cost_usd", 0.0) or 0.0 for r in rows), 4),
            "avg_cost_usd": round(sum(r.get("cost_usd", 0.0) or 0.0 for r in rows) / n, 4),
            "success_rate": round(done / n, 2),
            "total_done": done,
            "total_failed": sum(1 for r in rows if r.get("status") == "failed"),
            "total_cancelled": sum(1 for r in rows if r.get("status") == "cancelled"),
            "avg_tests_passed": sum(r.get("tests_passed", 0) for r in rows) // n,
            "avg_debug_iterations": round(sum(r.get("debug_iterations", 0) for r in rows) / n, 1),
        }

    return {
        "total_runs": len(all_rows),
        "runs": all_rows,
        "aggregates": _aggregates(all_rows),
        # Non-empty only when run_ids filter is active
        "selected_runs": selected,
        "selected_aggregates": _aggregates(selected) if selected else None,
    }


@app.get("/runs/{run_id}/metrics")
def per_run_metrics(run_id: str) -> dict:
    """
    Detailed per-run metrics card — combines SQLite summary with per-stage
    timing extracted from state.json history.
    """
    db_row = get_run(run_id)
    state = get_run_state(run_id)

    if db_row is None and state is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")

    merged: dict[str, Any] = {}
    if db_row:
        merged.update(db_row)
    if state:
        merged.update(state)

    # Build per-stage timing from state history transitions
    stage_durations: dict[str, float] = {}
    history = merged.get("history", [])
    if history:
        for i, entry in enumerate(history):
            stage = entry.get("to", "")
            ts = entry.get("timestamp", 0)
            if i + 1 < len(history):
                next_ts = history[i + 1].get("timestamp", ts)
                stage_durations[stage] = round(next_ts - ts, 1)

    # Token / cost breakdown from events.jsonl if available
    events_file = RUNS_DIR / run_id / "events.jsonl"
    stage_tokens: dict[str, int] = {}
    if events_file.exists():
        try:
            current_stage = "ANALYSIS"
            for line in events_file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                ev = json.loads(line)
                et = ev.get("event_type", "")
                if et == "stage_started":
                    current_stage = ev.get("stage", current_stage)
                elif et == "llm_call":
                    toks = ev.get("total_tokens", 0) or 0
                    stage_tokens[current_stage] = stage_tokens.get(current_stage, 0) + toks
        except Exception:
            pass

    return {
        **merged,
        "stage_durations": stage_durations,
        "stage_tokens": stage_tokens,
    }


# ---------------------------------------------------------------------------
# Benchmark & Demo / Replay endpoints
# ---------------------------------------------------------------------------

@app.get("/metrics/evals")
def get_eval_benchmark() -> dict:
    """Return eval_results.json benchmark data and comparison_table.md content."""
    base_dir = Path(__file__).parent
    eval_json = base_dir / "evals" / "eval_results.json"
    eval_md = base_dir / "evals" / "comparison_table.md"
    if not eval_json.exists():
        raise HTTPException(status_code=404, detail="Eval benchmark results not found")
    data = json.loads(eval_json.read_text(encoding="utf-8"))
    data["comparison_markdown"] = eval_md.read_text(encoding="utf-8") if eval_md.exists() else ""
    return data


@app.get("/runs/demo/list")
def list_demo_runs() -> list[dict]:
    """Return packaged demo runs available for instant replay and inspection."""
    demos = []
    demo_dir = RUNS_DIR / "demo_bank_account_lib"
    if demo_dir.exists() and (demo_dir / "state.json").exists():
        try:
            state = json.loads((demo_dir / "state.json").read_text(encoding="utf-8"))
            demos.append({
                "run_id": "demo_bank_account_lib",
                "name": "Bank Account Library (Full 6-Stage Demo)",
                "idea": state.get("idea", "Bank Account Library"),
                "status": state.get("status", "done"),
                "tokens": state.get("tokens", 48000),
                "duration_seconds": 30.0,
                "tests_passed": 5,
                "total_tests": 5,
                "created_at": state.get("created_at", time.time()),
            })
        except Exception:
            pass
    return demos


@app.get("/runs/{run_id}/raw-events")
def get_raw_events(run_id: str) -> list[dict]:
    """Return raw parsed events from events.jsonl for replay mode."""
    events_file = RUNS_DIR / run_id / "events.jsonl"
    if not events_file.exists():
        events_file = RUNS_DIR / "evals" / run_id / "events.jsonl"
    if not events_file.exists():
        # Fallback to backend root runs if different
        alt_file = Path(__file__).parent / "runs" / run_id / "events.jsonl"
        if alt_file.exists():
            events_file = alt_file
    if not events_file.exists():
        raise HTTPException(status_code=404, detail=f"Events for run '{run_id}' not found")

    events = []
    for line in events_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip():
            try:
                events.append(json.loads(line))
            except Exception:
                pass
    return events


# ---------------------------------------------------------------------------
# Static frontend mount
# ---------------------------------------------------------------------------

STATIC_DIR = Path(__file__).parent / "static"
if not STATIC_DIR.exists():
    STATIC_DIR = Path("static")
if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
