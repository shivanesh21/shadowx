"""
estimator.py — Complexity presets and pre-run time/scope estimator for ShadowX Factory.

Provides:
- COMPLEXITY_PRESETS: Tuned budget guardrails and agent scope prompts for Easy, Medium, Hard.
- estimate_task(): Lightweight estimator that predicts completion time, complexity score,
  and recommends an optimal tier for a given task idea.
"""

from __future__ import annotations
import json
import re
from typing import Optional, Any
from shadow.core.llm import LLMProvider, configured_model, model_time_scale

COMPLEXITY_PRESETS = {
    "easy": {
        "level": "easy",
        "label": "Easy",
        "target_seconds": 180,
        "time_estimate": "2–3 mins",
        "max_run_tokens": 120_000,
        "max_stage_tokens": 60_000,
        "max_steps_per_stage": 5,
        "max_debug_iterations": 2,
        "scope_desc": "Minimal single-file implementation, fast path, up to 2 debug iterations.",
        "scope_prompt": (
            "CRITICAL SCOPE DIRECTIVE (EASY PRESET): Keep implementation strictly minimal. "
            "Write the simplest working solution in a single source file under src/. "
            "Avoid complex abstractions, unnecessary helpers, or non-essential edge cases. "
            "Keep tests concise (1-2 tests). Target completion within 3 minutes."
        ),
        "stage_deadlines_s": {
            "ANALYSIS": 30.0, "DESIGN": 30.0, "CODING": 60.0, "TESTING": 40.0,
            "DEBUGGING": 40.0, "REVIEW": 25.0, "DOCS": 25.0,
        },
    },
    "medium": {
        "level": "medium",
        "label": "Medium",
        "target_seconds": 240,
        "time_estimate": "3–4 mins",
        "max_run_tokens": 260_000,
        "max_stage_tokens": 120_000,
        "max_steps_per_stage": 5,
        "max_debug_iterations": 2,
        "scope_desc": "Standard modular architecture, happy path + core error handling, up to 2 debug iterations.",
        "scope_prompt": (
            "CRITICAL SCOPE DIRECTIVE (MEDIUM PRESET): Follow standard clean architecture. "
            "Implement primary functional requirements with clean modular separation and basic error handling. "
            "Write comprehensive tests verifying acceptance criteria. Up to 2 debug iterations allowed. "
            "Target completion within 4 minutes."
        ),
        "stage_deadlines_s": {
            "ANALYSIS": 40.0, "DESIGN": 40.0, "CODING": 85.0, "TESTING": 50.0,
            "DEBUGGING": 50.0, "REVIEW": 35.0, "DOCS": 35.0,
        },
    },
    "hard": {
        "level": "hard",
        "label": "Hard",
        "target_seconds": 300,
        "time_estimate": "4–5 mins",
        "max_run_tokens": 400_000,
        "max_stage_tokens": 180_000,
        "max_steps_per_stage": 6,
        "max_debug_iterations": 4,
        "scope_desc": "Full production-grade modular design, edge cases, validation, up to 4 debug iterations.",
        "scope_prompt": (
            "CRITICAL SCOPE DIRECTIVE (HARD PRESET): Produce a production-grade, highly robust implementation. "
            "Cover edge cases, strict input validation, clear domain separation, and comprehensive test suites. "
            "Up to 4 debug iterations allowed. Target completion within 5 minutes."
        ),
        "stage_deadlines_s": {
            "ANALYSIS": 50.0, "DESIGN": 50.0, "CODING": 110.0, "TESTING": 60.0,
            "DEBUGGING": 60.0, "REVIEW": 40.0, "DOCS": 40.0,
        },
    },
}

HEAVY_KEYWORDS = {
    "distributed", "concurrent", "async", "asyncio", "thread", "database",
    "sqlite", "postgres", "auth", "jwt", "oauth", "encryption", "compiler",
    "parser", "interpreter", "ledger", "engine", "full-stack", "cluster",
    "rate limiter", "blockchain", "payment", "stream", "streaming"
}

LIGHT_KEYWORDS = {
    "cli", "simple", "hello", "calculator", "string", "converter", "formatter",
    "todo", "script", "counter", "util", "utility", "helper"
}


def _heuristic_estimate(idea: str) -> dict[str, Any]:
    """Fast deterministic estimation fallback based on text heuristics."""
    clean = idea.lower()
    words = clean.split()
    word_count = len(words)

    score = 4  # Baseline medium
    if word_count < 6:
        score -= 1
    elif word_count > 15:
        score += 1

    matched_heavy = [kw for kw in HEAVY_KEYWORDS if kw in clean]
    matched_light = [kw for kw in LIGHT_KEYWORDS if kw in clean]

    score += len(matched_heavy)
    score -= len(matched_light)
    score = max(1, min(10, score))

    if score <= 3:
        recommended = "easy"
        summary = "Relatively concise and focused task. Suitable for the Easy (~5m) preset."
        est_files = 1
    elif score <= 6:
        recommended = "medium"
        summary = "Standard application scope requiring modular logic and tests. Medium (~7.5m) recommended."
        est_files = 2
    else:
        recommended = "hard"
        summary = "Complex domain with intricate interactions or state handling. Hard (~10m) recommended."
        est_files = 4

    return {
        "task_complexity_score": score,
        "recommended_complexity": recommended,
        "summary": summary,
        "estimated_files": est_files,
    }


def _format_time_estimate(seconds: float) -> str:
    """Turn a scaled target into the short range the launch screen shows."""
    minutes = max(1.0, seconds / 60.0)
    low = int(round(minutes))
    high = max(low + 1, int(round(minutes * 1.2)))
    return f"~{low}–{high} min"


def estimate_task(idea: str, llm: Optional[LLMProvider] = None) -> dict[str, Any]:
    """
    Produce a completion time estimation and complexity breakdown for a project idea.
    Uses LLM for nuanced estimation if available, falling back to heuristics.
    """
    clean_idea = idea.strip()
    result = None

    if llm is not None:
        try:
            prompt = (
                "You are an expert software estimator. Analyze this product idea and return JSON only:\n"
                f"Idea: \"{clean_idea}\"\n\n"
                "Return exact JSON format:\n"
                "{\n"
                '  "task_complexity_score": <int 1 to 10>,\n'
                '  "recommended_complexity": "<easy|medium|hard>",\n'
                '  "summary": "<one concise sentence explaining why>",\n'
                '  "estimated_files": <int count of src files needed>\n'
                "}"
            )
            resp = llm.generate([prompt], system_instruction="You are a JSON-only response engine.")
            text = resp.text.strip()
            # Clean possible markdown fence
            if "```json" in text:
                text = text.split("```json")[1].split("```")[0].strip()
            elif "```" in text:
                text = text.split("```")[1].split("```")[0].strip()

            data = json.loads(text)
            if (
                isinstance(data.get("task_complexity_score"), int)
                and data.get("recommended_complexity") in ("easy", "medium", "hard")
            ):
                result = data
        except Exception:
            result = None

    if not result:
        result = _heuristic_estimate(clean_idea)

    # Attach preset estimates. The preset numbers describe a fast flash-lite model, so
    # they are scaled by the configured model's measured pace before being shown —
    # otherwise the UI promises 3 minutes for a run that needs 12.
    scale = model_time_scale(configured_model())
    estimates = {}
    for level, preset in COMPLEXITY_PRESETS.items():
        scaled_seconds = float(preset["target_seconds"]) * scale
        estimates[level] = {
            "level": level,
            "label": preset["label"],
            "time_estimate": _format_time_estimate(scaled_seconds),
            "target_seconds": scaled_seconds,
            "max_steps": preset["max_steps_per_stage"],
            "max_tokens": preset["max_run_tokens"],
            "scope_desc": preset["scope_desc"],
        }

    return {
        "idea": clean_idea,
        "task_complexity_score": result.get("task_complexity_score", 5),
        "recommended_complexity": result.get("recommended_complexity", "medium"),
        "summary": result.get("summary", "Standard software engineering task."),
        "estimated_files": result.get("estimated_files", 2),
        "estimates": estimates,
    }
