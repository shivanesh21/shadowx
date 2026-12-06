# ADR-008: The Tester's Entry-Point Contract

**Status:** Accepted
**Date:** 2026-12-06

## Context

The Tester derives tests from `docs/requirements.json` only. It is deliberately denied the
implementation so that tests describe the specification rather than mirror the code. That
isolation has one cost: the requirements never name a runnable module, so the Tester has to
guess how to launch the app.

In a live run it guessed `python -m todo`. The Architect had designed `src/__main__.py`
(runnable as `python -m src`) and the Developer implemented exactly that. Nothing named
`todo` existed at any point, so five acceptance tests failed with `ModuleNotFoundError`.

The failure was also **unfixable by design**. The Debugger works under `src/` only and is
forbidden from editing `tests/`, so no debug iteration could ever make `python -m todo`
resolve. The run burned both its iterations and failed with all the work actually present.

## Decision

1. **Derive the entry command in the orchestrator**, not in the Tester's head.
   `_derive_entry_command()` inspects the files on disk, preferring a module path the
   Architect declared in `docs/design.json`:
   - `src/__main__.py` → `python -m src`
   - `src/main.py` or `main.py` → `python src/main.py`
   - `src/cli.py` → `python src/cli.py`
   - none → no entry command, and the Tester imports the `src/` modules directly.
   The command is inlined into the Tester's task prompt as authoritative, together with the
   real list of source files (`_source_files()`).

2. **Never invent a module name.** The Tester prompt requires exactly the supplied command
   in `subprocess.run([sys.executable, ...])` and says plainly that nothing else exists.

3. **Classify test-side failures instead of debugging them.** If every missing module in a
   failure report exists nowhere in the workspace, `_failure_is_tester_defect()` returns
   True. The loop then re-prompts the Tester with the authoritative command instead of
   handing the report to the Debugger, because only the Tester can legally fix it.

## Consequences

- The Tester keeps its anti-bias isolation: it still never reads `src/` to derive
  expectations, but it no longer has to guess the invocation.
- Integration failures between the test harness and the app disappear from the debug loop.
- A genuinely missing third-party dependency is also treated as a test defect, which is the
  correct call: the sandbox has no installer, so the test must not rely on it.
