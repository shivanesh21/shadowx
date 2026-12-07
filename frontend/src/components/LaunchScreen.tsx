import React, { useState, useEffect, useRef } from 'react';
import {
  Rocket,
  Sparkles,
  Shield,
  Cpu,
  RefreshCw,
  Terminal,
  Layers,
  Film,
  Play,
  Clock,
  Gauge,
  FolderOutput,
} from 'lucide-react';
import { StartRunParams, ComplexityLevel, EstimateResponse } from '../types';
import { estimateTask, fetchDefaultExportDir } from '../api/client';

interface LaunchScreenProps {
  onStart: (params: StartRunParams) => void;
  onLoadDemo?: (runId: string, autoplay?: boolean) => void;
  isStarting: boolean;
  error: string | null;
}

const PRESET_IDEAS = [
  {
    title: 'CLI todo app with SQLite',
    desc: 'Task tracker with persistence, tagging and priority filtering.',
    icon: Terminal,
  },
  {
    title: 'Markdown to HTML site generator',
    desc: 'Nested folders in, styled static pages out.',
    icon: Layers,
  },
  {
    title: 'Distributed rate limiter',
    desc: 'Token bucket and sliding window, thread safe.',
    icon: Shield,
  },
  {
    title: 'Bank account ledger API',
    desc: 'Double-entry ledger with balance verification.',
    icon: Cpu,
  },
  {
    title: 'Expense tracker with budget alerts',
    desc: 'Monthly caps and tabular spend reports.',
    icon: Sparkles,
  },
];

const COMPLEXITY: {
  id: ComplexityLevel;
  label: string;
  time: string;
  note: string;
  tokens: string;
}[] = [
  {
    id: 'easy',
    label: 'Easy',
    time: '~2–3 min',
    note: 'Minimal single-file scope',
    tokens: '120k',
  },
  {
    id: 'medium',
    label: 'Medium',
    time: '~3–4 min',
    note: 'Standard modular architecture',
    tokens: '260k',
  },
  {
    id: 'hard',
    label: 'Hard',
    time: '~4–5 min',
    note: 'Production-grade, edge cases',
    tokens: '400k',
  },
];

export const LaunchScreen: React.FC<LaunchScreenProps> = ({
  onStart,
  onLoadDemo,
  isStarting,
  error,
}) => {
  const [idea, setIdea] = useState('');
  const [gates, setGates] = useState(false);
  const [useFake, setUseFake] = useState(false);
  const [complexity, setComplexity] = useState<ComplexityLevel>('medium');
  const [maxTokens, setMaxTokens] = useState(260000);
  const [autoExport, setAutoExport] = useState(true);
  const [outputDir, setOutputDir] = useState('');
  const [estimate, setEstimate] = useState<EstimateResponse | null>(null);
  const [isEstimating, setIsEstimating] = useState(false);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    fetchDefaultExportDir()
      .then((dir) => {
        if (dir) setOutputDir(dir);
      })
      .catch(() => {});
  }, []);

  const handleSelectComplexity = (lvl: ComplexityLevel) => {
    setComplexity(lvl);
    if (lvl === 'easy') {
      setMaxTokens(120000);
    } else if (lvl === 'medium') {
      setMaxTokens(260000);
    } else if (lvl === 'hard') {
      setMaxTokens(400000);
    }
  };

  // Auto-fetch an estimate once the idea is long enough to be meaningful.
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    const trimmed = idea.trim();
    if (trimmed.length < 8) {
      setEstimate(null);
      return;
    }

    debounceRef.current = setTimeout(async () => {
      setIsEstimating(true);
      try {
        const est = await estimateTask(trimmed);
        setEstimate(est);
        if (est.recommended_complexity) {
          handleSelectComplexity(est.recommended_complexity);
        }
      } catch {
        // Estimation is a convenience; failure must not block starting a run.
      } finally {
        setIsEstimating(false);
      }
    }, 700);

    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [idea]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!idea.trim() || isStarting) return;
    onStart({
      idea: idea.trim(),
      gates,
      use_fake: useFake,
      max_tokens: maxTokens,
      complexity,
      output_dir: autoExport ? outputDir.trim() || '~/Desktop/shadowx-apps' : undefined,
    });
  };

  return (
    <div>
      {/* Hero: sets the promise, and keeps the demo run one click away. */}
      <div className="mb-8 flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
        <div className="min-w-0">
          <div className="mb-3 inline-flex items-center gap-1.5 rounded-full border border-indigo-900/70 bg-indigo-950/40 px-2.5 py-1 text-[11px] font-medium text-indigo-300">
            <Sparkles className="h-3 w-3" />
            Agentic software factory
          </div>
          <h1 className="max-w-2xl text-2xl font-semibold leading-tight tracking-tight text-white sm:text-[28px]">
            One idea in. Tested code, documentation and a review out.
          </h1>
          <p className="mt-2 max-w-2xl text-sm leading-relaxed text-gray-400">
            Seven specialised agents hand work to each other through files — analyst, architect,
            developer, tester, debugger, reviewer, documenter — with every step logged and
            replayable.
          </p>
        </div>

        {onLoadDemo && (
          <div className="flex shrink-0 flex-col gap-2 rounded-xl border border-gray-800/80 bg-gray-900/40 p-3.5">
            <div className="flex items-center gap-2">
              <Film className="h-3.5 w-3.5 text-indigo-400" />
              <span className="text-xs font-medium text-gray-200">Packaged demo run</span>
              <span className="rounded border border-emerald-800/60 bg-emerald-950/40 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                5/5 tests
              </span>
            </div>
            <p className="max-w-[260px] text-[11px] leading-snug text-gray-500">
              A complete Bank Account library run. No API quota needed.
            </p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => onLoadDemo('demo_bank_account_lib', true)}
                className="flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-indigo-500"
              >
                <Play className="h-3.5 w-3.5" />
                Replay
              </button>
              <button
                type="button"
                onClick={() => onLoadDemo('demo_bank_account_lib', false)}
                className="rounded-lg border border-gray-700/80 bg-gray-800/70 px-3 py-1.5 text-xs font-medium text-gray-200 transition-colors hover:bg-gray-800"
              >
                Open artifacts
              </button>
            </div>
          </div>
        )}
      </div>

      <form
        onSubmit={handleSubmit}
        className="grid grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1.6fr)_minmax(320px,1fr)] xl:items-start"
      >
        {/* Left: the idea and the presets. */}
        <div className="space-y-5">
          <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-5">
            <div className="mb-2.5 flex items-baseline justify-between gap-3">
              <label
                htmlFor="idea"
                className="text-sm font-medium text-gray-200"
              >
                What should the factory build?
              </label>
              <span className="font-mono text-[11px] text-gray-600">{idea.length} chars</span>
            </div>

            <textarea
              id="idea"
              value={idea}
              onChange={(e) => setIdea(e.target.value)}
              placeholder="Build a CLI todo app with SQLite persistence, tagging and priority filtering…"
              rows={4}
              className="w-full resize-none rounded-lg border border-gray-800 bg-gray-950/80 p-3.5 text-sm leading-relaxed text-gray-100 placeholder-gray-600 transition-colors focus:border-indigo-500 focus:outline-none"
            />

            <div className="mt-3.5 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px] text-gray-500">
              {isEstimating ? (
                <span className="flex items-center gap-1.5 text-indigo-300">
                  <RefreshCw className="h-3 w-3 animate-spin" />
                  Estimating scope…
                </span>
              ) : estimate ? (
                <>
                  <span className="flex items-center gap-1.5">
                    <Gauge className="h-3 w-3 text-indigo-400" />
                    Scope {estimate.task_complexity_score}/10
                  </span>
                  <span className="text-gray-600">·</span>
                  <span>~{estimate.estimated_files} files expected</span>
                  <span className="text-gray-600">·</span>
                  <span className="text-gray-400">{estimate.summary}</span>
                </>
              ) : (
                <span>Longer, more specific ideas produce better requirements.</span>
              )}
            </div>
          </div>

          <div>
            <p className="mb-2.5 text-xs font-medium text-gray-400">Start from an example</p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {PRESET_IDEAS.map((preset) => {
                const Icon = preset.icon;
                return (
                  <button
                    key={preset.title}
                    type="button"
                    onClick={() => setIdea(preset.desc)}
                    className="group flex items-start gap-3 rounded-lg border border-gray-800/80 bg-gray-900/30 p-3 text-left transition-colors hover:border-indigo-700/70 hover:bg-indigo-950/20"
                  >
                    <Icon className="mt-0.5 h-4 w-4 shrink-0 text-gray-500 group-hover:text-indigo-300" />
                    <span className="min-w-0">
                      <span className="block truncate text-xs font-medium text-gray-200 group-hover:text-white">
                        {preset.title}
                      </span>
                      <span className="mt-0.5 block truncate text-[11px] text-gray-500">
                        {preset.desc}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Right: budget, options, and the single primary action. */}
        <div className="space-y-4">
          <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-5">
            <div className="mb-3 flex items-center justify-between">
              <p className="text-xs font-medium text-gray-300">Complexity budget</p>
              <span className="font-mono text-[10px] text-gray-600">
                {maxTokens.toLocaleString()} tok
              </span>
            </div>

            <div className="space-y-1.5">
              {COMPLEXITY.map((c) => {
                const active = complexity === c.id;
                const suggested = estimate?.recommended_complexity === c.id;
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => handleSelectComplexity(c.id)}
                    aria-pressed={active}
                    className={`flex w-full items-center gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                      active
                        ? 'border-indigo-600/80 bg-indigo-950/40'
                        : 'border-gray-800/80 bg-gray-950/40 hover:border-gray-700'
                    }`}
                  >
                    <span
                      className={`flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-full border ${
                        active ? 'border-indigo-400' : 'border-gray-600'
                      }`}
                    >
                      {active && <span className="h-1.5 w-1.5 rounded-full bg-indigo-400" />}
                    </span>

                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5">
                        <span
                          className={`text-xs font-medium ${active ? 'text-white' : 'text-gray-200'}`}
                        >
                          {c.label}
                        </span>
                        {suggested && (
                          <span className="rounded border border-indigo-800/70 bg-indigo-950/60 px-1 py-0.5 text-[9px] font-medium text-indigo-300">
                            suggested
                          </span>
                        )}
                      </span>
                      <span className="mt-0.5 block truncate text-[11px] text-gray-500">
                        {c.note} · {c.tokens}
                      </span>
                    </span>

                    <span className="flex shrink-0 items-center gap-1 text-[11px] text-gray-400">
                      <Clock className="h-3 w-3" />
                      {estimate?.estimates?.[c.id]?.time_estimate ?? c.time}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="space-y-2 rounded-xl border border-gray-800/80 bg-gray-900/40 p-5">
            <p className="mb-1 text-xs font-medium text-gray-300">Options</p>

            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg px-1 py-1.5">
              <input
                type="checkbox"
                checked={gates}
                onChange={(e) => setGates(e.target.checked)}
                className="mt-0.5 h-3.5 w-3.5 rounded border-gray-700 bg-gray-950 text-indigo-600 focus:ring-indigo-500"
              />
              <span>
                <span className="block text-xs text-gray-200">Human approval gates</span>
                <span className="block text-[11px] text-gray-500">
                  Pause after requirements and design.
                </span>
              </span>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg px-1 py-1.5">
              <input
                type="checkbox"
                checked={useFake}
                onChange={(e) => setUseFake(e.target.checked)}
                className="mt-0.5 h-3.5 w-3.5 rounded border-gray-700 bg-gray-950 text-indigo-600 focus:ring-indigo-500"
              />
              <span>
                <span className="block text-xs text-gray-200">Demo mode (mock LLM)</span>
                <span className="block text-[11px] text-gray-500">
                  Deterministic run, no API quota used.
                </span>
              </span>
            </label>

            <div className="flex items-start gap-2.5 px-1 py-1.5">
              <FolderOutput className="mt-1 h-3.5 w-3.5 shrink-0 text-gray-500" />
              <div className="min-w-0 flex-1">
                <label className="flex cursor-pointer items-center gap-2">
                  <input
                    type="checkbox"
                    checked={autoExport}
                    onChange={(e) => setAutoExport(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-gray-700 bg-gray-950 text-indigo-600 focus:ring-indigo-500"
                  />
                  <span className="text-xs text-gray-200">Export finished app</span>
                </label>
                {autoExport && (
                  <input
                    type="text"
                    value={outputDir}
                    onChange={(e) => setOutputDir(e.target.value)}
                    placeholder="C:\Users\you\Desktop\shadowx-apps"
                    className="mt-2 w-full rounded-md border border-gray-800 bg-gray-950/80 px-2.5 py-1.5 font-mono text-[11px] text-gray-200 placeholder-gray-600 focus:border-cyan-600 focus:outline-none"
                  />
                )}
                <p className="mt-1 text-[11px] text-gray-500">
                  Copies src, docs, tests and a double-clickable launch.bat.
                </p>
              </div>
            </div>
          </div>

          {error && (
            <div className="rounded-lg border border-rose-800/70 bg-rose-950/30 p-3 text-xs text-rose-300">
              {error}
            </div>
          )}

          <div className="pt-1">
            <button
              type="submit"
              disabled={!idea.trim() || isStarting}
              className={`flex w-full items-center justify-center gap-2 rounded-xl px-5 py-3 text-sm font-medium transition-colors ${
                !idea.trim() || isStarting
                  ? 'cursor-not-allowed bg-gray-800/60 text-gray-500'
                  : 'bg-indigo-600 text-white shadow-lg shadow-indigo-950/50 hover:bg-indigo-500'
              }`}
            >
              {isStarting ? (
                <>
                  <RefreshCw className="h-4 w-4 animate-spin" />
                  Starting run…
                </>
              ) : (
                <>
                  <Rocket className="h-4 w-4" />
                  Start factory run
                </>
              )}
            </button>
            <p className="mt-2 text-center text-[11px] text-gray-600">
              {complexity} budget · adaptive test–debug cycles
            </p>
          </div>
        </div>
      </form>
    </div>
  );
};
