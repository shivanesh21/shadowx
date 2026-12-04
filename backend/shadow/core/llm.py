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
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.attempts = attempts
        self.retried_for_s = retried_for_s


_TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504}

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
)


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
    text = str(exc).lower()
    return any(token in text for token in _TRANSIENT_TOKENS)


def parse_retry_delay_s(text: str) -> Optional[float]:
    """
    Read the server's own suggested delay, e.g. "Please retry in 12.5s" or
    "'retryDelay': '8s'". Honouring it beats guessing with our own backoff.
    """
    match = re.search(r"retry(?:_after|delay)?[^0-9]{0,24}(\d+(?:\.\d+)?)\s*s", text, re.IGNORECASE)
    if not match:
        return None
    try:
        return max(0.0, min(float(match.group(1)), 30.0))
    except ValueError:
        return None


class GeminiProvider(LLMProvider):
    """
    Production Gemini provider using google-genai SDK v2.
    Implements exponential backoff on rate-limits (429) and server errors (5xx).
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        default_model: str = "gemini-3.8-flash",
        max_retries: int = 3,
        initial_backoff: float = 1.0,
        max_backoff_s: float = 12.0,
        retry_budget_s: float = 30.0,
        request_timeout_s: float = 45.0,
    ) -> None:
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not self.api_key:
            raise EnvironmentError("GEMINI_API_KEY environment variable is not set.")
        self.default_model = os.environ.get("MODEL_NAME", default_model)
        self.max_retries = max_retries
        self.initial_backoff = initial_backoff
        self.max_backoff_s = max_backoff_s
        # Total time we are willing to spend waiting out a capacity spike before
        # giving the stage back to the orchestrator. Keeps a 503 from eating the
        # whole 3-5 minute run budget.
        self.retry_budget_s = retry_budget_s
        self.request_timeout_s = request_timeout_s
        # Flipped off permanently if the endpoint rejects thinking_config for this
        # model, so we never pay a failed round trip for it twice.
        self._thinking_supported = True

        from google import genai

        http_options = self._make_http_options()
        if http_options is not None:
            self.client = genai.Client(api_key=self.api_key, http_options=http_options)
        else:
            self.client = genai.Client(api_key=self.api_key)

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

        if thinking_budget is not None and self._thinking_supported:
            try:
                kwargs["thinking_config"] = types.ThinkingConfig(
                    thinking_budget=int(thinking_budget)
                )
            except Exception:
                # SDK without ThinkingConfig support — ignore the knob.
                self._thinking_supported = False

        try:
            return types.GenerateContentConfig(**kwargs)
        except TypeError:
            kwargs.pop("thinking_config", None)
            self._thinking_supported = False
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

        backoff = self.initial_backoff
        last_exception: Optional[BaseException] = None
        retried_for_s = 0.0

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
                response = self.client.models.generate_content(
                    model=target_model,
                    contents=contents,
                    config=config,
                )
                latency_ms = (time.perf_counter() - start_time) * 1000.0

                candidate = response.candidates[0] if response.candidates else None
                if not candidate or not candidate.content:
                    return LLMResponse(
                        text="",
                        raw_content=getattr(candidate, "content", None),
                        latency_ms=latency_ms,
                    )

                raw_content = candidate.content
                text_parts = [p.text for p in raw_content.parts if p.text]
                combined_text = "\n".join(text_parts) if text_parts else None

                function_calls: list[FunctionCallData] = []
                for p in raw_content.parts:
                    if p.function_call and p.function_call.name:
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

                # If the endpoint rejects thinking_config for this model, drop the
                # knob and retry immediately instead of failing the whole stage.
                if self._thinking_supported and (
                    "thinking" in err_str or "thought" in err_str
                ):
                    self._thinking_supported = False
                    last_exception = e
                    logger.warning(
                        f"Model rejected thinking_config ({e}). Retrying with model defaults."
                    )
                    continue

                if not classify_retryable(e):
                    raise

                # Prefer the server's own retry hint over our guessed backoff.
                hinted_delay = parse_retry_delay_s(str(e))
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
