# ADR-006: Treat Upstream Capacity Errors as Recoverable, Not Fatal

## Status
Accepted — implemented in `shadow/core/llm.py`, `pipeline/orchestrator.py`,
`run_manager.py`, `main.py`.

## Context
A real run died with:

```
Fatal pipeline error: 503 UNAVAILABLE. {'error': {'code': 503, 'message':
'This model is currently experiencing high demand. Spikes in demand are usually
temporary. Please try again later.', 'status': 'UNAVAILABLE'}}
```

Two things were wrong with that outcome. First, a 503 is a property of the provider at
that moment, not of the run, yet the pipeline reported it as a fatal pipeline error.
Second, the only recovery was to start over: checkpoints existed on disk, but nothing in
the API or the UI could resume from them, so all completed stages were paid for twice.

There is also a latency tension. Retrying aggressively is what makes a spike survivable,
but the whole run has a 3–5 minute budget (ADR-005); retrying forever would turn a
provider hiccup into a hung demo.

## Decision
Three bounded layers, each with an explicit stop condition:

1. **Per-call retry** (`GeminiProvider.generate`). Up to 4 attempts with jittered
   exponential backoff (cap 12 s), preferring the server's own `retryDelay` hint when it
   appears in the error text. A `retry_budget_s` (30 s) caps the total time spent waiting
   on one call. When the budget or the attempts run out the provider raises
   `LLMTransientError`, a distinct type, so callers can tell "endpoint busy" from "this
   request is wrong". Non-retryable statuses (400/401/403/404) still fail immediately.
2. **Per-stage retry** (`Orchestrator._run_stage_with_recovery`). On `LLMTransientError`,
   the stage is attempted once more after 5 s — but only if at least 45 s of run budget
   remains. Otherwise the run stops with `retryable: true` and a reason the user can act on.
3. **Resume** (`POST /runs/{id}/resume`, `run_manager.resume_run`). Rebuilds the budget
   from the complexity and limits recorded in `state.json`, finds the first stage without
   a git checkpoint, and re-enters the state machine there. The web UI exposes this as a
   **Resume Run** button plus a banner showing the failure reason.

The failure reason is also promoted to a top-level `state.error` field so the API, the
SQLite index, and the UI do not have to parse the transition history.

## Consequences
- A typical capacity spike (seconds) is invisible: the run continues and the user only
  sees a warning in the event stream.
- Worst case before a stage gives up is roughly 20–25 s of waiting, which fits inside the
  per-stage deadlines from ADR-005 instead of consuming the run budget.
- A sustained outage ends in a *resumable* failure, not a lost run, which matters for a
  live demo where re-running six stages is not an option.
- The retry logic is deliberately dumb (bounded, deterministic) rather than adaptive: it
  must be explainable, and a smarter policy would be unverifiable without real quota.
- Resume assumes stages are idempotent with respect to their artifacts. They are: each
  stage overwrites its own outputs and re-runs its own validation.
- Tests: `test_transient_recovery.py` covers classification, call-level retry,
  stage-level retry, budget-aware refusal to retry, and the resume endpoint contract.
