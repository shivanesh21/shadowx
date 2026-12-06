"""
llm.py — LLM Provider abstraction for ShadowX Factory.

Provides:
  - LLMProvider (Abstract Base Class)
  - LLMResponse & TokenUsage data models
  - GeminiProvider (google-genai with exponential backoff on 429/5xx and thought_signature handling)
  - FakeLLMProvider (scripted responses for 100% offline, deterministic unit tests)
"""

from __future__ import annotations
import os
import re
import time
import random
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)


# Model pricing table per 1,000,000 tokens (USD)
MODEL_PRICING: dict[str, dict[str, float]] = {
    "gemini-3.8-flash": {"prompt_per_m": 0.15, "completion_per_m": 0.60},
    "gemini-2.5-pro": {"prompt_per_m": 1.25, "completion_per_m": 5.00},
    "gemini-1.5-pro": {"prompt_per_m": 1.25, "completion_per_m": 5.00},
    "gemini-2.5-flash": {"prompt_per_m": 0.15, "completion_per_m": 0.60},
    "gemini-1.5-flash": {"prompt_per_m": 0.15, "completion_per_m": 0.60},
    "gemini-2.5-flash-lite": {"prompt_per_m": 0.075, "completion_per_m": 0.30},
    "gemini-3.5-flash-lite": {"prompt_per_m": 0.075, "completion_per_m": 0.30},
    # Current default model (Gemini 3.5 flash-lite tier). Priced at the lite rate.
    "gemini-3.5-flash": {"prompt_per_m": 0.15, "completion_per_m": 0.60},
    "gemini-4-hydrogen": {"prompt_per_m": 0.15, "completion_per_m": 0.60},
}


def calculate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """
    Compute estimated cost in USD based on prompt and completion token counts.
    Defaults to flash pricing tier if the model name is unknown.
    """
    matched = None
    model_lower = (model or "").lower()
    # Sort by key length descending so longer/more specific names match first (e.g. flash-lite before flash)
    for key in sorted(MODEL_PRICING.keys(), key=len, reverse=True):
        if key in model_lower:
            matched = MODEL_PRICING[key]
            break
    if not matched:
        if "pro" in model_lower:
            matched = MODEL_PRICING["gemini-2.5-pro"]
        elif "lite" in model_lower:
            matched = MODEL_PRICING["gemini-2.5-flash-lite"]
        else:
            matched = MODEL_PRICING["gemini-2.5-flash"]

    cost = (prompt_tokens / 1_000_000.0) * matched["prompt_per_m"] + (
        completion_tokens / 1_000_000.0
    ) * matched["completion_per_m"]
    return round(cost, 6)


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class FunctionCallData:
    name: str
    args: dict[str, Any]


@dataclass
class LLMResponse:
    text: Optional[str] = None
    function_calls: list[FunctionCallData] = field(default_factory=list)
    raw_content: Any = None  # Native SDK Content object (preserves thought_signature)
    token_usage: TokenUsage = field(default_factory=TokenUsage)
    latency_ms: float = 0.0
    cost_usd: float = 0.0


class LLMProvider(ABC):
    """Abstract interface for model inference providers."""

    @abstractmethod
    def generate(
        self,
        contents: list[Any],
        tools: Optional[list[Any]] = None,
        system_instruction: Optional[str] = None,
        temperature: float = 0.2,
        model: Optional[str] = None,
        thinking_budget: Optional[int] = None,
        max_output_tokens: Optional[int] = None,
    ) -> LLMResponse:
        """
        Generate a response from the LLM.

        thinking_budget: reasoning-token cap. 0 disables visible thinking, which is
        the single biggest latency lever on 2.5/3-family models (a factory stage
        spends most of its wall clock generating reasoning tokens nobody reads).
        max_output_tokens: hard cap on completion length so one verbose turn cannot
        eat the whole stage budget.
        """
        pass


class LLMTransientError(RuntimeError):
    """
    Raised when the model endpoint is overloaded/rate-limited and bounded retries
    were exhausted.

    Why a dedicated type: a 503 capacity spike is not a defect in the run. The
    orchestrator can retry the stage or let the user resume, whereas a genuine error
    (bad schema, auth failure) should fail immediately.
    """

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        attempts: int = 0,
        retried_for_s: float = 0.0,
        reset_in_s: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.attempts = attempts
        self.retried_for_s = retried_for_s
        # How long the server said the limit needs before it clears. Hours means a
        # daily quota, in which case retrying the stage now cannot possibly help.
        self.reset_in_s = reset_in_s


_TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504}

# Thinking models count hidden reasoning against max_output_tokens. When a reply is
# cut off with nothing visible we double the cap (twice) before giving up.
_MAX_GROWTH_RETRIES = 2
_OUTPUT_TOKEN_CEILING = 16384

# A per-day quota exhaustion resets in hours, not seconds. Sleeping that out inside a
# stage would hold the whole run hostage, so anything longer than this is reported to
# the caller as a resumable failure instead of being retried in-process.
_MAX_INLINE_WAIT_S = 120.0

_TRANSIENT_TOKENS = (
    "429",
    "resource_exhausted",
    "500",
    "502",
    "503",
    "504",
    "unavailable",
    "server error",
    "internal error",
    "overloaded",
    "deadline_exceeded",
    "timeout",
    "timed out",
    "bad gateway",
    "high demand",
    "try again later",
    "connection reset",
    "connection aborted",
    "forcibly closed",
    "remotedisconnected",
    "read error",
)

# httpx/httpcore raise plain transport errors with no HTTP status at all. They are
# almost always a dropped socket rather than a bad request, so they belong in the
# retry bucket too.
_TRANSIENT_EXC_NAMES = {
    "readerror",
    "readtimeout",
    "connecterror",
    "connecttimeout",
    "connectionerror",
    "remoteprotocolerror",
    "networkerror",
    "protocolerror",
    "timeouterror",
    "timeout",
}

# Windows socket codes worth retrying: dropped/reset/refused connections.
_TRANSIENT_WINERRORS = {10053, 10054, 10060, 10061}


def _cause_chain(exc: BaseException) -> list[BaseException]:
    """Flatten an exception and its __cause__/__context__ chain, guarding cycles."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        chain.append(cur)
        cur = cur.__cause__ or cur.__context__
    return chain


def _is_transport_error(exc: BaseException) -> bool:
    """True when the failure is a dropped connection rather than a rejected request."""
    for link in _cause_chain(exc):
        if type(link).__name__.lower() in _TRANSIENT_EXC_NAMES:
            return True
        if getattr(link, "winerror", None) in _TRANSIENT_WINERRORS:
            return True
    return False


def _status_code_of(exc: BaseException) -> Optional[int]:
    """Best-effort extraction of an HTTP status code from an SDK exception."""
    for attr in ("code", "status_code", "http_status", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    return None


def classify_retryable(exc: BaseException) -> bool:
    """True when retrying the same request could plausibly succeed."""
    code = _status_code_of(exc)
    if code is not None:
        return code in _TRANSIENT_STATUS_CODES
    if _is_transport_error(exc):
        return True
    text = str(exc).lower()
    return any(token in text for token in _TRANSIENT_TOKENS)


def parse_retry_delay_s(text: str) -> Optional[float]:
    """
    Read the server's own suggested delay, e.g. "Please retry in 12.5s",
    "'retryDelay': '8s'" or a full "retry in 2h39m6.9s" quota wait. Honouring it beats
    guessing with our own backoff, and a multi-hour figure must not be silently
    truncated to its trailing seconds.
    """
    match = re.search(
        r"retry(?:_?after|_?delay)?[^0-9]{0,24}((?:\d+(?:\.\d+)?\s*[hms]\s*)+)",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    units = {"h": 3600.0, "m": 60.0, "s": 1.0}
    total = 0.0
    for value, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([hms])", match.group(1), re.IGNORECASE):
        total += float(value) * units[unit.lower()]
    return total if total > 0 else None


def format_duration(seconds: float) -> str:
    """Human-readable wait for logs and error messages ('2h39m', '45s')."""
    seconds = max(0.0, float(seconds))
    hours, rem = divmod(int(seconds), 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


# Measured on this key (2026-12-06), one call each, same prompt:
#   gemini-3.1-flash-lite  1.8 s for 224 output tokens  (~123 tok/s)
#   gemini-3.5-flash      17-66 s per call, and >150 s timeouts on one-word replies
#   gemini-4-hydrogen     20-85 s per call, plus ~900 hidden thinking tokens every time
# Stage deadlines written for a lite model kill the slow models mid-turn, so each one
# gets a measured multiplier. Exact names are listed first; "-lite" variants always stay
# at 1.0 because they are the fast baseline, whatever their version number.
SLOW_MODEL_TIME_SCALES: dict[str, float] = {
    "gemini-3.5-flash": 4.0,
}
SLOW_MODEL_PREFIX_SCALES: tuple[tuple[str, float], ...] = (
    ("gemini-4-", 3.0),
)

# Free-tier request limits are per model and per minute. One 429 costs a ~46s stall and
# a stage retry, so pacing just under the limit is strictly cheaper than being throttled.
MODEL_REQUESTS_PER_MINUTE: dict[str, int] = {
    "gemini-3.5-flash-lite": 15,
    "gemini-3.5-flash": 15,
}


def model_min_interval_s(model: Optional[str]) -> float:
    """Minimum spacing between calls, with a small margin for clock skew."""
    rpm = MODEL_REQUESTS_PER_MINUTE.get((model or "").lower())
    if not rpm:
        return 0.0
    return 60.0 / rpm + 0.2


def model_time_scale(model: Optional[str]) -> float:
    """Wall-clock multiplier a model needs relative to the flash-lite baseline."""
    name = (model or "").lower()
    if "-lite" in name:
        return 1.0
    if name in SLOW_MODEL_TIME_SCALES:
        return SLOW_MODEL_TIME_SCALES[name]
    for prefix, scale in SLOW_MODEL_PREFIX_SCALES:
        if name.startswith(prefix):
            return scale
    return 1.0


def supported_thinking(model: Optional[str]) -> bool:
    """
    Whether this model tolerates a thinkingConfig.

    The lite tier answers HTTP 400 "Request contains an invalid argument" to *any*
    thinkingConfig, including thinkingBudget=0, so the knob must not be sent at all.
    """
    return "-lite" not in (model or "").lower()


def configured_model(default: str = "gemini-3.5-flash-lite") -> str:
    """The model this process will actually call, read from the same env as the provider."""
    return os.environ.get("MODEL_NAME", default)


# Keys from separate Google projects each get their own free-tier quota, so the run can
# rotate through them instead of waiting out a 15-requests-per-minute window.
API_KEY_ENV_VARS = (
    "GEMINI_API_KEY",
    "GEMINI_API_KEY_2",
    "GEMINI_API_KEY_3",
    "GEMINI_API_KEY_4",
)


def resolve_api_keys(explicit: Optional[str] = None) -> list[str]:
    """
    Collect the API key pool: an explicitly injected key, or every GEMINI_API_KEY* value.

    An explicit key that differs from the environment's primary key (tests, CLI overrides)
    is used alone, so a unit test can never accidentally reach the real network.
    """
    env_primary = os.environ.get("GEMINI_API_KEY")
    if explicit and explicit != env_primary:
        return [explicit]

    primary = explicit or env_primary
    if not primary:
        return []

    keys = [primary]
    for name in API_KEY_ENV_VARS[1:]:
        value = os.environ.get(name)
        if value and value not in keys:
            keys.append(value)
    return keys


class GeminiProvider(LLMProvider):
    """
    Production Gemini provider using google-genai SDK v2.
    Implements exponential backoff on rate-limits (429) and server errors (5xx).
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        default_model: str = "gemini-3.5-flash-lite",
        max_retries: int = 3,
        initial_backoff: float = 1.0,
        max_backoff_s: float = 12.0,
        retry_budget_s: float = 60.0,
        request_timeout_s: float = 45.0,
        api_keys: Optional[list[str]] = None,
    ) -> None:
        self.api_keys = api_keys or resolve_api_keys(api_key)
        if not self.api_keys:
            raise EnvironmentError("GEMINI_API_KEY environment variable is not set.")
        self.api_key = self.api_keys[0]
        self.default_model = os.environ.get("MODEL_NAME", default_model)
        self.max_retries = max_retries
        self.initial_backoff = initial_backoff
        self.max_backoff_s = max_backoff_s
        # Total time we are willing to spend waiting out a capacity spike before
        # giving the stage back to the orchestrator. A per-minute quota hint is ~46s,
        # so the budget must exceed one minute-window or every RPM 429 fails the run.
        self.retry_budget_s = retry_budget_s
        # Wall-clock timestamp of the last request per (key, model), used to stay under
        # each key's own free-tier requests-per-minute limit.
        self._last_request_at: dict[tuple[int, str], float] = {}
        # Keys that answered 429 are parked until their own retry hint elapses.
        self._key_cooldown: dict[int, float] = {}
        self._key_cursor = 0
        # A single reasoning-mandatory turn easily outlives a 45s transport timeout,
        # and a transport timeout looks like an outage to the retry loop. Scale the
        # socket budget with the model so a slow-but-healthy call is not aborted.
        self.request_timeout_s = request_timeout_s * model_time_scale(self.default_model)
        # Models that reject thinking_config: the lite tier answers 400 "invalid
        # argument" to any thinkingConfig, so we remember which models must never be
        # sent one. Per-model, because roles may use different models.
        self._thinking_unsupported: set[str] = set()

        from google import genai

        http_options = self._make_http_options()
        self.clients = [
            genai.Client(api_key=key, http_options=http_options)
            if http_options is not None
            else genai.Client(api_key=key)
            for key in self.api_keys
        ]
        # Backwards-compatible handle; single-key providers keep using this exact client.
        self.client = self.clients[0]

    def _make_http_options(self) -> Any:
        """
        Attach a transport timeout so a hung socket cannot stall a stage forever.
        Defensive: older google-genai builds may not accept HttpOptions here.
        """
        if not self.request_timeout_s:
            return None
        try:
            from google.genai import types

            return types.HttpOptions(timeout=int(self.request_timeout_s * 1000))
        except Exception:
            return None

    def _pace(self, model: str, key_index: int = 0) -> None:
        """
        Space requests per key so each key's own requests-per-minute limit is not tripped.

        Deliberately blocking: a short wait before each call is predictable, while a 429
        costs a ~46 s stall, a retry and often a whole stage.
        """
        interval = model_min_interval_s(model)
        if interval <= 0:
            return
        now = time.monotonic()
        slot = (key_index, model)
        last = self._last_request_at.get(slot)
        if last is not None:
            wait = interval - (now - last)
            if wait > 0:
                time.sleep(wait)
        self._last_request_at[slot] = time.monotonic()

    def _has_fresh_key(self, exclude: int) -> bool:
        """True when another key is not cooling down, i.e. rotation can make progress."""
        now = time.monotonic()
        return any(
            i != exclude and self._key_cooldown.get(i, 0.0) <= now
            for i in range(len(self.clients))
        )

    def _acquire_key(self, model: str, spent_s: float) -> int:
        """
        Pick the next available key and pace that key's own window.

        With one key this is exactly the old behaviour. With several keys from separate
        projects, rotation multiplies throughput and a rate-limited key is skipped instead
        of stalling the whole run.
        """
        count = len(self.clients)
        if count == 1:
            self._pace(model, 0)
            return 0

        now = time.monotonic()
        for offset in range(count):
            idx = (self._key_cursor + offset) % count
            if self._key_cooldown.get(idx, 0.0) <= now:
                self._key_cursor = (idx + 1) % count
                self._pace(model, idx)
                return idx

        # Every key is cooling down. Wait for the earliest one if the retry budget allows.
        idx = min(range(count), key=lambda i: self._key_cooldown.get(i, 0.0))
        wait = max(0.0, self._key_cooldown[idx] - now)
        if spent_s + wait > self.retry_budget_s:
            raise LLMTransientError(
                f"All {count} API keys are rate-limited; the earliest resets in "
                f"about {format_duration(wait)}.",
                attempts=0,
                retried_for_s=spent_s,
                reset_in_s=wait,
            )
        if wait > 0:
            time.sleep(wait)
        self._key_cursor = (idx + 1) % count
        self._pace(model, idx)
        return idx

    def _build_config(
        self,
        system_instruction: Optional[str],
        temperature: float,
        tools: Optional[list[Any]],
        thinking_budget: Optional[int],
        max_output_tokens: Optional[int],
    ) -> Any:
        """Build GenerateContentConfig, degrading gracefully if a knob is unsupported."""
        from google.genai import types

        kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": temperature,
            "tools": tools or None,
        }
        if max_output_tokens:
            kwargs["max_output_tokens"] = int(max_output_tokens)

        if thinking_budget is not None:
            try:
                kwargs["thinking_config"] = types.ThinkingConfig(
                    thinking_budget=int(thinking_budget)
                )
            except Exception:
                # SDK without ThinkingConfig support — ignore the knob.
                kwargs.pop("thinking_config", None)

        try:
            return types.GenerateContentConfig(**kwargs)
        except TypeError:
            kwargs.pop("thinking_config", None)
            return types.GenerateContentConfig(**kwargs)

    def generate(
        self,
        contents: list[Any],
        tools: Optional[list[Any]] = None,
        system_instruction: Optional[str] = None,
        temperature: float = 0.2,
        model: Optional[str] = None,
        thinking_budget: Optional[int] = None,
        max_output_tokens: Optional[int] = None,
    ) -> LLMResponse:
        target_model = model or self.default_model
        # Lite models reject thinkingConfig with a bare 400, so never send one.
        if not supported_thinking(target_model):
            thinking_budget = None

        backoff = self.initial_backoff
        last_exception: Optional[BaseException] = None
        retried_for_s = 0.0
        growth_retries = 0
        key_index = -1

        for attempt in range(self.max_retries + 1):
            try:
                config = self._build_config(
                    system_instruction,
                    temperature,
                    tools,
                    thinking_budget,
                    max_output_tokens,
                )
                start_time = time.perf_counter()
                key_index = self._acquire_key(target_model, retried_for_s)
                client = self.client if len(self.clients) == 1 else self.clients[key_index]
                response = client.models.generate_content(
                    model=target_model,
                    contents=contents,
                    config=config,
                )
                latency_ms = (time.perf_counter() - start_time) * 1000.0

                candidate = response.candidates[0] if response.candidates else None
                raw_content = getattr(candidate, "content", None)
                parts = getattr(raw_content, "parts", None) or []
                text_parts = [p.text for p in parts if getattr(p, "text", None)]
                combined_text = "\n".join(text_parts) if text_parts else None
                finish_reason = str(getattr(candidate, "finish_reason", "") or "").upper()
                has_function_calls = any(
                    getattr(p, "function_call", None) and p.function_call.name for p in parts
                )

                # Thinking models bill hidden reasoning against max_output_tokens. A
                # MAX_TOKENS reply with no text and no tool call means the model spent
                # the whole cap thinking and never answered. Grow the cap and retry
                # instead of handing the agent an empty turn it cannot recover from.
                if (
                    not combined_text
                    and not has_function_calls
                    and "MAX_TOKENS" in finish_reason
                    and growth_retries < _MAX_GROWTH_RETRIES
                    and (max_output_tokens or 0) < _OUTPUT_TOKEN_CEILING
                ):
                    growth_retries += 1
                    max_output_tokens = min(
                        _OUTPUT_TOKEN_CEILING,
                        max(1024, int((max_output_tokens or 1024) * 2)),
                    )
                    logger.warning(
                        f"{target_model} hit MAX_TOKENS with no visible output "
                        f"(thinking consumed the budget). Retrying with "
                        f"max_output_tokens={max_output_tokens}."
                    )
                    continue

                if raw_content is None:
                    return LLMResponse(
                        text="",
                        raw_content=None,
                        latency_ms=latency_ms,
                    )

                function_calls: list[FunctionCallData] = []
                for p in parts:
                    if getattr(p, "function_call", None) and p.function_call.name:
                        raw_args = p.function_call.args
                        if raw_args is None:
                            args_dict = {}
                        elif isinstance(raw_args, dict):
                            args_dict = dict(raw_args)
                        else:
                            try:
                                args_dict = dict(raw_args)
                            except Exception:
                                args_dict = {"input": str(raw_args)}
                        function_calls.append(
                            FunctionCallData(
                                name=p.function_call.name,
                                args=args_dict,
                            )
                        )

                # Extract token usage and compute cost
                prompt_tok = 0
                comp_tok = 0
                if hasattr(response, "usage_metadata") and response.usage_metadata:
                    prompt_tok = getattr(response.usage_metadata, "prompt_token_count", 0) or 0
                    comp_tok = getattr(response.usage_metadata, "candidates_token_count", 0) or 0

                cost_usd = calculate_cost(target_model, prompt_tok, comp_tok)

                return LLMResponse(
                    text=combined_text,
                    function_calls=function_calls,
                    raw_content=raw_content,
                    token_usage=TokenUsage(
                        prompt_tokens=prompt_tok,
                        completion_tokens=comp_tok,
                        total_tokens=prompt_tok + comp_tok,
                    ),
                    latency_ms=latency_ms,
                    cost_usd=cost_usd,
                )

            except Exception as e:
                err_str = str(e).lower()
                status_code = _status_code_of(e)

                # If the endpoint rejects thinking_config for this model, drop the knob
                # and retry immediately instead of failing the whole stage. The lite
                # tier reports this as a generic 400 "invalid argument", so a 400 while
                # we did send a thinking config is treated as a thinking rejection.
                thinking_rejected = (
                    ("thinking" in err_str or "thought" in err_str)
                    or (status_code == 400 and thinking_budget is not None)
                )
                if thinking_rejected and target_model not in self._thinking_unsupported:
                    self._thinking_unsupported.add(target_model)
                    thinking_budget = None
                    last_exception = e
                    logger.warning(
                        f"Model '{target_model}' rejected thinking_config ({e}). "
                        f"Retrying without it."
                    )
                    continue

                if not classify_retryable(e):
                    raise

                # Prefer the server's own retry hint over our guessed backoff.
                hinted_delay = parse_retry_delay_s(str(e))

                # Park the key that just complained, so the next attempt rotates to a
                # different project's quota instead of re-hitting the same throttled key.
                if hinted_delay is not None and key_index >= 0:
                    self._key_cooldown[key_index] = time.monotonic() + hinted_delay

                # A multi-hour hint means a daily quota, not a spike. Retrying the same
                # key only burns the run budget, but another key may still have quota.
                if hinted_delay is not None and hinted_delay > _MAX_INLINE_WAIT_S:
                    if attempt < self.max_retries and self._has_fresh_key(exclude=key_index):
                        last_exception = e
                        logger.warning(
                            f"Key #{key_index + 1} is limited for "
                            f"{format_duration(hinted_delay)}; switching to another key."
                        )
                        continue
                    raise LLMTransientError(
                        f"Model '{target_model}' has reached an upstream limit that "
                        f"resets in about {format_duration(hinted_delay)} "
                        f"(HTTP {status_code or 'n/a'}). Resume this run after that.",
                        status_code=status_code,
                        attempts=attempt + 1,
                        retried_for_s=retried_for_s,
                        reset_in_s=hinted_delay,
                    ) from e

                sleep_time = (
                    hinted_delay
                    if hinted_delay is not None
                    else min(self.max_backoff_s, backoff + random.uniform(0.1, 0.5))
                )
                last_exception = e

                out_of_attempts = attempt >= self.max_retries
                out_of_budget = (retried_for_s + sleep_time) > self.retry_budget_s

                if out_of_attempts or out_of_budget:
                    raise LLMTransientError(
                        f"Model '{target_model}' is temporarily unavailable "
                        f"(HTTP {status_code or 'n/a'}) after {attempt + 1} attempt(s) "
                        f"and {retried_for_s:.1f}s of backoff. {str(e)[:240]}",
                        status_code=status_code,
                        attempts=attempt + 1,
                        retried_for_s=retried_for_s,
                    ) from e

                logger.warning(
                    f"LLM call failed (attempt {attempt + 1}/{self.max_retries + 1}): {e}. Retrying in {sleep_time:.2f}s..."
                )
                time.sleep(sleep_time)
                retried_for_s += sleep_time
                backoff = min(self.max_backoff_s, backoff * 2.0)

        raise last_exception or RuntimeError("LLM generation failed after retries.")


class FakeLLMProvider(LLMProvider):
    """
    Scriptable mock LLM provider for deterministic offline unit testing.
    Can return queued text responses, function calls, or simulate transient errors.
    """

    def __init__(self, responses: Optional[list[LLMResponse | Exception]] = None) -> None:
        self.responses: list[LLMResponse | Exception] = responses or []
        self.call_history: list[dict[str, Any]] = []

    def queue_response(self, response: LLMResponse | Exception) -> None:
        """Add a scripted response to the front of the queue."""
        self.responses.append(response)

    def generate(
        self,
        contents: list[Any],
        tools: Optional[list[Any]] = None,
        system_instruction: Optional[str] = None,
        temperature: float = 0.2,
        model: Optional[str] = None,
        thinking_budget: Optional[int] = None,
        max_output_tokens: Optional[int] = None,
    ) -> LLMResponse:
        self.call_history.append({
            "contents": contents,
            "tools": tools,
            "system_instruction": system_instruction,
            "temperature": temperature,
            "model": model,
            "thinking_budget": thinking_budget,
            "max_output_tokens": max_output_tokens,
        })

        if not self.responses:
            # Default empty completion if queue is drained
            return LLMResponse(text="Default mock completion.")

        next_item = self.responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item

        if isinstance(next_item, LLMResponse):
            if next_item.token_usage and next_item.token_usage.total_tokens and not next_item.cost_usd:
                target_model = model or "mock"
                next_item.cost_usd = calculate_cost(
                    target_model,
                    next_item.token_usage.prompt_tokens,
                    next_item.token_usage.completion_tokens,
                )

        return next_item
