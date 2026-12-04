# ADR-005: Bounded Turn Budgets Instead of Open-Ended ReAct Loops

## Status
Accepted — implemented in `shadow/core/agent.py`, `pipeline/orchestrator.py`,
`pipeline/estimator.py`.

## Context
A full factory run (Analyst → Documenter) originally allowed up to 15–20 ReAct turns per
stage, each turn a separate non-streaming Gemini round trip, with model-default thinking
enabled and no completion cap. A medium task measured 6–8 minutes end to end, and a
stalled stage could burn 60 serial LLM calls before anything intervened: `_check_budget()`
was only consulted between stages, so the wall-clock limit was advisory.

Latency decomposes as `calls × (prefill + generated tokens / throughput)` plus fixed
tool/subprocess overhead. The dominant term was the call count and the reasoning tokens
per call, not the size of the workspace.

## Decision
1. **Two-to-four turns per stage, batched tool calls.** `AgentSpec.max_turns` caps a
   stage, and every role prompt now requires all `write_file`/`edit_file` calls for a
   stage in a single reply. Six writes cost one round trip instead of six.
2. **Thinking off for documentation roles, small budget for code roles.** Reasoning
   tokens are billed in latency even when nobody reads them; code synthesis still
   benefits measurably, so Developer/Debugger keep a 256-token budget.
3. **Output caps per role** (`doc_max_output_tokens`, `code_max_output_tokens`).
4. **The budget is enforced, not described.** A `should_stop` callback is checked between
   agent turns, combining user cancellation, the run wall-clock ceiling, and a per-stage
   deadline. `BudgetConfig.max_stage_tokens` is now actually passed to the agent as its
   context-trimming budget.
5. **Fail fast on a blown deadline.** A stage that exceeds its deadline ends with a
   clear reason, rather than silently consuming the run budget.

## Consequences
- Happy-path wall clock drops to ~2–3 minutes (medium preset) with the same artifacts;
  a hard 180/240/300 second ceiling per complexity preset is now real.
- Quality risk from fewer self-correction turns is offset by batching (the model still
  sees every tool result within a turn) and one surgical repair retry that carries only
  the validation error instead of replaying the full history.
- A genuinely stuck model now fails at a stage boundary instead of grinding; the run is
  resumable from the last checkpoint.
- Presets must stay honest: `test_performance_contract.py` asserts every preset stays
  within its advertised window and that no single stage may claim the whole budget.
