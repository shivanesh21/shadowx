# ShadowX 🌒

**ShadowX** is a fast, sandboxed, and observable terminal AI coding agent and foundation engine for **ShadowX Factory** — an Agentic Software Factory powered by Google Gemini.

---

## ⚡ What Makes ShadowX Different?

Most terminal AI agents couple LLM generation directly with shell execution and console printing. **ShadowX** decouples execution, tooling, security, and observability into modular layers:

```
┌────────────────────────────────────────────────────────┐
│                   ShadowX ReAct Loop                   │
│         (Spec-Driven, Dual-Track SDK Memory)           │
└──────────────────────────┬─────────────────────────────┘
                           │ Emits Typed Events
                           ▼
┌────────────────────────────────────────────────────────┐
│                   In-Process EventBus                  │
│       (Sync/Async Dispatcher + events.jsonl Log)       │
└────────────┬─────────────────────────────┬─────────────┘
             │                             │
             ▼                             ▼
┌──────────────────────────┐  ┌──────────────────────────┐
│   CLI Event Renderer     │  │  Telemetry & Web UI /    │
│    (Rich Terminal UI)    │  │    SSE Event Streams     │
└──────────────────────────┘  └──────────────────────────┘
```

---

## 🛡️ Key Features & Capabilities

| Capability | Technical Implementation | Benefit |
|---|---|---|
| 🔒 **Workspace Sandbox** | `resolve_workspace_path` with strict confinement | Blocks `../` traversal, drive changes, and symlink escapes |
| 🧹 **Credential Scrubbing** | `scrub_environment` cleans `os.environ` | Strips `GEMINI_API_KEY` and tokens from subprocess execution |
| ✂️ **Surgical Code Editing** | `edit_file` enforces strict 1-occurrence uniqueness | Zero hallucinated multi-edits; returns unified diff on success |
| 🧪 **Structured Test Runner**| `run_tests` parses `pytest` runs | Provides structured pass/fail metrics and test failure traces |
| 👥 **Role-Based Permissions**| `ToolRegistry` with role rules | Least-privilege matrix (`Analyst`, `Architect`, `Dev`, `Tester`, `Debugger`) |
| 📡 **Event-Driven UI** | Typed events (`Event`, `ToolCallEvent`, `FileChanged`) | Terminal UI renders purely from events; decoupled from core logic |
| 📝 **Audit Logging** | In-process `EventBus` auto-streams to `events.jsonl` | Complete audit trail ready for offline replay and web UI |

---

## 🛠️ Tool Registry & Role Permissions

The centralized `ToolRegistry` enforces role-specific capabilities:

- **Analyst & Architect**: Read access and documentation generation (`docs/` only).
- **Developer**: Read, write, edit, search (`glob_files`, `grep_search`), and shell commands (`src/` scoped). Cannot touch tests.
- **Tester**: Derives and writes tests in `tests/`, executes `run_tests`. Cannot edit `src/`.
- **Debugger**: Diagnoses test failures, edits `src/` to fix bugs, executes `run_tests`. Forbidden from modifying `tests/` to prevent weakening assertions.
- **Reviewer**: Read and search only.
- **Documenter**: Read and documentation editing (`README.md`, `docs/`).
- **CLI / Default**: Full access across the workspace root for standalone terminal use.

---

## 🚀 Quickstart

### 1. Installation

```bash
git clone https://github.com/your-username/shadowx.git
cd shadowx
pip install -e .
```

### 2. Configure Environment

Create a `.env` file in the root folder:

```env
GEMINI_API_KEY=your-gemini-api-key-here
MODEL_NAME=gemini-3.5-flash-lite

# Optional: keys from separate Google projects triple the free-tier request quota
# GEMINI_API_KEY_2=your-second-project-key
# GEMINI_API_KEY_3=your-third-project-key
```

*(If not provided, ShadowX will prompt you interactively on first launch).*

### 3. Run the Agent

**Interactive Mode:**
```bash
python -m shadow.cli
# or on Windows with Device Guard:
.\shadowx.bat
```

**One-Shot Mode:**
```bash
python -m shadow.cli "Create a hello.py that prints Hello World and run it"
```

---

## 🩹 When the Model Is Overloaded

Gemini occasionally answers `503 UNAVAILABLE` ("experiencing high demand"). That is a
capacity spike on Google's side, not a defect in the generated code, so ShadowX Factory
treats it as recoverable:

1. Each LLM call is retried up to 4 times with jittered exponential backoff, honouring the
   server's own `retry in Ns` hint when present. Non-transient errors (400/403) fail fast.
2. If a whole stage still cannot get through, the orchestrator retries that stage once
   after a short pause, provided at least 45 s of run budget remain.
3. If the spike outlasts both, the run stops with an explicit reason, keeps every completed
   stage, and is resumable — use **Resume Run** in the web UI or:

```bash
python -m pipeline.orchestrator --resume <run_id>
```

Completed stages are not repeated, so a resume costs only the remaining work.

### Choosing a Model

The default is `gemini-3.5-flash-lite`. It is the only model measured on this key that
combines newest-generation output quality with interactive latency:

| Model | Measured (this key) | Time scale | Notes |
|---|---|---|---|
| **`gemini-3.5-flash-lite`** *(default)* | **0.7 s** one-word reply, **2.5 s** for a 400-word doc, 0.7 s tool call | ×1 | Free tier: 15 requests/min; rejects `thinkingConfig` with a 400, so no config is sent |
| `gemini-3.1-flash-lite` | 1.8 s for 224 tokens (~123 tok/s) | ×1 | Previous fast baseline |
| `gemini-3.5-flash` | 17–66 s per call, occasional >150 s timeout | ×4 | Correct, but slow; a medium run gets a ~16-minute clock |
| `gemini-4-hydrogen` | 20–85 s per call **plus ~900 hidden thinking tokens** | ×3 | Ignores `thinkingBudget: 0`; free tier allows only **20 requests/day** |

How ShadowX adapts to whichever model you configure:

1. **Clock scaling** — per-stage deadlines and the run budget are multiplied by the
   model's measured time scale, and an explicit `max_time` always wins.
2. **Transport timeout** — the HTTP timeout is `45 s × scale`, so a healthy slow call is
   not aborted and retried as if the service were down.
3. **Thinking control** — lite models reject any `thinkingConfig` (400 "invalid
   argument"), so none is sent for them; a rejection from any other model is retried once
   without the knob instead of failing the stage.
4. **Output caps** — hidden thinking tokens count against `max_output_tokens`, so a reply
   cut off with no visible output is retried with a doubled cap (max twice).
5. **Daily-quota 429** — a reset hint longer than 120 s is never slept out. The run stops
   immediately with a resumable error ("resets in about 2h39m") instead of hanging.
6. **Request pacing** — the free tier allows **15 requests per minute** per model, while a
   run makes 14–20 calls. Calls are spaced at `60 / 15 + 0.2 ≈ 4.2 s`, because a 4 s pause
   is far cheaper than a 429 stall plus a stage retry.
7. **Key rotation** — extra keys from *separate Google projects* each get their own quota.
   Put them in `.env` as `GEMINI_API_KEY_2`, `GEMINI_API_KEY_3`, ... and the provider
   rotates round-robin, pacing each key independently (3 keys ≈ 45 requests/minute, measured
   at 50 calls/minute). A key that answers 429 is parked for its own retry window and
   skipped; a key on a daily limit is abandoned in favour of one that still has quota.

```env
GEMINI_API_KEY=first-project-key
GEMINI_API_KEY_2=second-project-key
GEMINI_API_KEY_3=third-project-key
```

Keys from the **same** project share one quota, so they add nothing.

To trade latency for a larger model:

```env
MODEL_NAME=gemini-3.5-flash
```

The launch screen reads the resulting time estimate from `/estimate`, so the cards show
the real expected duration for the configured model instead of a fixed 2–3 minutes.

---

## 🧪 Running Unit Tests

The test suite requires no network or Gemini API keys to run unit tests:

```bash
python -m pytest tests/ -v
```

All 170 tests (2 skipped) validate:
- Path traversal & escape prevention
- Environment scrubbing
- `edit_file` uniqueness and unified diff generation
- Shell command timeout and truncation
- Structured test runner
- Tool Registry permissions per role
- EventBus publication and `events.jsonl` persistence
- ReAct loop execution and finish tool contract

---

## 📂 Project Architecture

```
shadowx/
├── backend/            # Dedicated FastAPI backend service
│   ├── main.py         # REST & SSE API endpoints
│   ├── database.py     # SQLite persistence layer
│   ├── run_manager.py  # Background run executor & lifecycle
│   └── sse.py          # Server-Sent Events stream generator
├── frontend/           # Dedicated React + Vite + TypeScript web application
│   ├── src/            # Visual pipeline DAG, Monaco editor, timeline, artifacts
│   ├── package.json    # Frontend dependencies and build scripts
│   └── vite.config.ts  # Configured to build into static/
├── static/             # Bundled SPA assets served by FastAPI
├── api/                # Backward-compatibility shims forwarding to backend/
├── shadow/             # Core agent framework & CLI
│   ├── core/           # ReAct Agent loop, EventBus, events, LLM providers
│   ├── tools/          # Sandboxing, filesystem, shell, testing, registry
│   ├── cli.py          # Rich terminal REPL and one-shot runner
│   └── agent.py        # Single-agent baseline runner
├── pipeline/           # Multi-agent orchestrator & state machine
│   ├── orchestrator.py # State machine, loop guard, stage execution
│   ├── git_checkpoints.py # Workspace git snapshots & stage rollback
│   └── schemas.py      # Pydantic schemas for requirements, design, reviews
├── evals/              # Benchmark evaluation tasks and comparison runner
├── docs/               # System architecture, ADRs, security specifications
└── tests/              # 97 unit, integration, and security tests
```

---

## 📜 License

MIT License.
