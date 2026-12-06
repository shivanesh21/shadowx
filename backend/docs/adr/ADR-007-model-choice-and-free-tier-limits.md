# ADR-007: Model Choice, Thinking Control, and Per-Model Timing

**Status:** Accepted
**Date:** 2026-12-06

## Context

The factory runs six stages and makes roughly 14–20 model calls per run, so the selected
model decides whether a run fits the advertised 3–5 minutes. Every candidate was measured
on the actual API key with comparable prompts:

| Model | Measured | Notes |
|---|---|---|
| **`gemini-3.5-flash-lite`** | **0.7 s** one-word reply; **2.5 s** for a 400-word doc (560 tokens); **0.7 s** tool call | Rejects `thinkingConfig` with HTTP 400 |
| `gemini-3.1-flash-lite` | 1.8 s for 224 tokens (~123 tok/s) | Older but reliable fast baseline |
| `gemini-3.5-flash` | 17 s, 44 s, >150 s timeout (one-word replies); 66 s for 200 words | Correct but highly variable |
| `gemini-4-hydrogen` | 20–85 s, plus ~900 **hidden thinking** tokens per call | Ignores `thinkingBudget: 0`; free tier is **20 requests/day** |

Two traps surfaced during measurement:

1. **Lite models reject `thinkingConfig` entirely.** `gemini-3.5-flash-lite` answered
   HTTP 400 "Request contains an invalid argument" to `{"thinkingConfig":
   {"thinkingBudget": 0}}`, while the identical request without it succeeded in 0.7 s.
2. **Thinking models bill hidden reasoning against `max_output_tokens`.** A 900-token cap
   produced `finishReason: MAX_TOKENS`, ~903 thinking tokens and **zero visible output**.

A third limit only appears under load. A burst test on the lite model returned:

```
quotaId: GenerateRequestsPerMinutePerProjectPerModel-FreeTier
quotaValue: 15
retryDelay: 46s
```

That is **15 requests per minute**, while one pipeline run makes 14–20 calls. Without
care, the second half of every run is throttled.

## Decision

Use **`gemini-3.5-flash-lite`** as the default model, and make the provider model-aware
instead of assuming one behaviour:

1. **Never send `thinkingConfig` to a lite model.** `supported_thinking(model)` returns
   False for anything containing `-lite`. As a safety net, a 400 raised while a thinking
   config *was* sent is treated as a thinking rejection: the model is recorded in
   `_thinking_unsupported`, the knob is dropped, and the call retried once. This is
   per-model, because roles may be configured with different models.
2. **Output-cap growth.** A reply that is cut off with no text and no tool call grows the
   cap (doubled, twice max) and retries. Default caps are 3072 (docs) and 8192 (code); a
   cap is a ceiling, not a target, so generous values cost nothing.
3. **`model_time_scale(model)`** returns a measured multiplier — 1.0 for `-lite` models,
   4.0 for `gemini-3.5-flash`, 3.0 for `gemini-4-*` — and drives:
   - `BudgetConfig.time_scale` → every per-stage deadline
   - the run wall clock, only when the caller did not pass an explicit `max_time`
   - the HTTP transport timeout (45 s × scale), so a healthy slow call is not aborted and
     mistaken for an outage
4. **Fail fast on long quota resets.** A retry hint longer than 120 s is not slept out: the
   provider raises `LLMTransientError` with `reset_in_s`, and the orchestrator does not
   retry the stage when the reset lies beyond the remaining run budget. The duration
   parser understands `2h39m6.9s`; a seconds-only parser would have read that as 6.9 s and
   retried a daily quota every few seconds.
5. **Pace requests under the per-minute limit, and rotate keys.** `MODEL_REQUESTS_PER_MINUTE`
   records the measured free-tier limit (15 for the 3.5 models) and `_pace()` spaces calls to
   `60 / rpm + 0.2` seconds *per key*. Additional keys from separate Google projects each
   carry their own quota, so `_acquire_key()` rotates round-robin across them; a key that
   answers 429 is parked in `_key_cooldown` until its own retry hint elapses, and a key on a
   daily limit is skipped entirely while another still has quota. Measured: 12 calls in
   14.4 s across 3 keys (~50/min) with no 429.
6. **Honest estimates.** `/estimate` scales the preset `target_seconds` by the same
   multiplier, so the launch screen shows the real expected duration for the configured
   model rather than a fixed "2–3 min".

## Consequences

- With the default lite model the scale is 1.0, so the stock presets apply and a run fits
  the 3–5 minute budget.
- One key is enough to finish a run; extra keys only shorten the pauses. Three keys from
  separate projects measured **12 calls in 14.4 s (~50/min)** with zero 429s, versus
  ~4.2 s per call on a single key.
- Choosing `gemini-3.5-flash` or `gemini-4-hydrogen` stretches the clock automatically
  instead of failing at the stock 40 s stage deadline.
- The lite tier lacks the reasoning depth of the larger models; the trade-off is explicit
  and one environment variable wide.
