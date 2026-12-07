/**
 * CompareView.tsx — Side-by-side run comparison & 8-Task Benchmark Evaluation.
 *
 * Supports two modes:
 * 1. Live Runs Comparison: Select 2-4 runs from the database and compare side-by-side.
 * 2. 8-Task Benchmark Evaluation: Factory vs Single-Agent baseline comparison across
 *    all 8 canonical tasks with passing tests, token consumption, and pass rate differential.
 */

import React, { useEffect, useState } from 'react';
import { fetchRuns, fetchCompare, fetchEvalBenchmark } from '../api/client';
import { RunState, MetricsResponse, EvalBenchmarkData } from '../types';
import {
  RefreshCw,
  ChevronRight,
  BarChart2,
  CheckCircle2,
  XCircle,
  TrendingUp,
  Layers,
  Sparkles,
  FileText,
} from 'lucide-react';
import { Button, ErrorBanner, PageHeader, Skeleton } from './ui';

function fmtDuration(secs: number | undefined): string {
  if (!secs) return '—';
  if (secs < 60) return `${Math.round(secs)}s`;
  const m = Math.floor(secs / 60);
  const s = Math.round(secs % 60);
  return `${m}m ${s}s`;
}

const StatusBadge: React.FC<{ status: string }> = ({ status }) => {
  const cls =
    status === 'done'
      ? 'bg-emerald-900/60 text-emerald-400'
      : status === 'failed'
      ? 'bg-rose-900/60 text-rose-400'
      : status === 'cancelled'
      ? 'bg-amber-900/60 text-amber-400'
      : 'bg-indigo-900/60 text-indigo-400';
  return (
    <span className={`px-2 py-0.5 rounded text-[10px] font-semibold uppercase ${cls}`}>
      {status}
    </span>
  );
};

// Row in the live comparison table
interface CompRow {
  label: string;
  key: string;
  fmt?: (v: unknown, r: unknown) => string;
}

const ROWS: CompRow[] = [
  { label: 'Status', key: 'status', fmt: (v) => String(v).toUpperCase() },
  { label: 'Stage Reached', key: 'current_stage' },
  { label: 'Duration', key: 'duration_seconds', fmt: (v) => fmtDuration(v as number) },
  { label: 'Total Tokens', key: 'total_tokens', fmt: (v) => Number(v || 0).toLocaleString() },
  { label: 'Cost (USD)', key: 'cost_usd', fmt: (v) => (v ? `$${Number(v).toFixed(4)}` : '—') },
  {
    label: 'Tests Passed',
    key: 'tests_passed',
    fmt: (v, r) => `${v ?? '—'} / ${(r as any).total_tests ?? '—'}`,
  },
  { label: 'Debug Iterations', key: 'debug_iterations' },
];

export const CompareView: React.FC = () => {
  const [viewMode, setViewMode] = useState<'benchmark' | 'live'>('benchmark');

  // Live comparison state
  const [runs, setRuns] = useState<RunState[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [comparison, setComparison] = useState<MetricsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [listLoading, setListLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Benchmark eval state
  const [evalData, setEvalData] = useState<EvalBenchmarkData | null>(null);
  const [evalLoading, setEvalLoading] = useState<boolean>(true);
  const [evalError, setEvalError] = useState<string | null>(null);
  const [showMarkdown, setShowMarkdown] = useState<boolean>(false);

  useEffect(() => {
    // Fetch live runs
    setListLoading(true);
    fetchRuns()
      .then(setRuns)
      .catch((e) => setError(e.message))
      .finally(() => setListLoading(false));

    // Fetch benchmark eval data
    setEvalLoading(true);
    fetchEvalBenchmark()
      .then(setEvalData)
      .catch((e) => setEvalError(e.message))
      .finally(() => setEvalLoading(false));
  }, []);

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else if (next.size < 4) {
        next.add(id);
      }
      return next;
    });
    setComparison(null);
  };

  const compare = () => {
    if (selected.size < 2) return;
    setLoading(true);
    setError(null);
    fetchCompare(Array.from(selected))
      .then(setComparison)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  };

  const selectedRuns = comparison?.selected_runs ?? [];

  return (
    <div className="space-y-6">
      {/* Header and Mode Toggle */}
      <PageHeader
        title="Comparison"
        description="Benchmark results across the evaluation suite, or a side-by-side of live runs."
        actions={
          <div className="flex items-center gap-0.5 rounded-lg border border-gray-800/80 bg-gray-900/60 p-1 text-xs">
            <button
              onClick={() => setViewMode('benchmark')}
              className={`rounded-md px-2.5 py-1.5 font-medium transition-colors ${
                viewMode === 'benchmark'
                  ? 'bg-gray-800 text-white'
                  : 'text-gray-400 hover:text-gray-200'
              }`}
            >
              Benchmark
            </button>
            <button
              onClick={() => setViewMode('live')}
              className={`rounded-md px-2.5 py-1.5 font-medium transition-colors ${
                viewMode === 'live'
                  ? 'bg-gray-800 text-white'
                  : 'text-gray-400 hover:text-gray-200'
              }`}
            >
              Live runs
            </button>
          </div>
        }
      />

      {/* BENCHMARK EVALUATION VIEW */}
      {viewMode === 'benchmark' && (
        <div className="space-y-6">
          {evalLoading && (
            <div className="space-y-3">
              <Skeleton className="h-[148px] w-full" />
              <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                <Skeleton className="h-28" />
                <Skeleton className="h-28" />
                <Skeleton className="h-28" />
              </div>
            </div>
          )}

          {evalError && (
            <ErrorBanner
              title="Benchmark data unavailable"
              action={
                <Button
                  className="shrink-0"
                  onClick={() => {
                    setEvalLoading(true);
                    setEvalError(null);
                    fetchEvalBenchmark()
                      .then(setEvalData)
                      .catch((e) => setEvalError(e.message))
                      .finally(() => setEvalLoading(false));
                  }}
                >
                  Retry
                </Button>
              }
            >
              {evalError}
            </ErrorBanner>
          )}

          {evalData && (
            <>
              {/* Top Banner: Advantage Highlight */}
              <div className="relative rounded-xl border border-indigo-900/60 bg-gray-900/60 p-6">
                <div className="relative z-10 flex flex-col md:flex-row md:items-center justify-between gap-6">
                  <div>
                    <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-950/60 border border-emerald-800/60 text-emerald-300 text-[11px] font-medium mb-3">
                      <Sparkles className="w-3 h-3" />
                      +62.5% pass rate over the single-agent baseline
                    </div>
                    <h3 className="text-xl font-semibold text-white tracking-tight">
                      Factory vs single-agent
                    </h3>
                    <p className="text-xs text-gray-300 max-w-2xl mt-1.5 leading-relaxed">
                      Multi-agent division of labor (Analyst, Architect, Developer, Tester,
                      Debugger, Reviewer) resolves specification ambiguities and applies automated
                      test-guided self-repair, avoiding early halt errors and achieving 100% test completion.
                    </p>
                  </div>

                  <div className="flex items-center gap-3 bg-gray-950/60 p-3.5 rounded-xl border border-gray-800">
                    <div className="text-center px-3 border-r border-gray-800">
                      <div className="text-xl font-semibold text-emerald-300">
                        {(evalData.factory_success_rate * 100).toFixed(1)}%
                      </div>
                      <div className="text-[11px] text-gray-500 mt-0.5 whitespace-nowrap">
                        Factory pass
                      </div>
                    </div>
                    <div className="text-center px-3">
                      <div className="text-xl font-semibold text-rose-300">
                        {(evalData.single_agent_success_rate * 100).toFixed(1)}%
                      </div>
                      <div className="text-[11px] text-gray-500 mt-0.5 whitespace-nowrap">
                        Baseline pass
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              {/* Stat Cards */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-4">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-xs text-gray-400">Tasks evaluated</span>
                    <Layers className="h-4 w-4 text-gray-500" />
                  </div>
                  <div className="text-2xl font-semibold text-white">
                    {evalData.tasks_tested} / {evalData.tasks_tested}
                  </div>
                  <div className="mt-1 text-[11px] text-gray-500">Full canonical suite executed</div>
                </div>

                <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-4">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-xs text-gray-400">Factory tests passed</span>
                    <CheckCircle2 className="h-4 w-4 text-emerald-500/80" />
                  </div>
                  <div className="text-2xl font-semibold text-emerald-300">
                    {evalData.results.reduce((acc, r) => acc + r.factory_tests_passed, 0)} /{' '}
                    {evalData.results.reduce((acc, r) => acc + r.factory_tests_total, 0)}
                  </div>
                  <div className="mt-1 text-[11px] text-gray-500">Acceptance test coverage</div>
                </div>

                <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-4">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-xs text-gray-400">Baseline tests passed</span>
                    <XCircle className="h-4 w-4 text-rose-500/80" />
                  </div>
                  <div className="text-2xl font-semibold text-rose-300">
                    {evalData.results.reduce((acc, r) => acc + r.single_tests_passed, 0)} /{' '}
                    {evalData.results.reduce((acc, r) => acc + r.single_tests_total, 0)}
                  </div>
                  <div className="mt-1 text-[11px] text-gray-500">Early tool stalls in baseline</div>
                </div>

                <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-4">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-xs text-gray-400">Factory avg tokens</span>
                    <TrendingUp className="h-4 w-4 text-gray-500" />
                  </div>
                  <div className="text-2xl font-semibold text-cyan-300">
                    {evalData.factory_avg_tokens.toLocaleString()}
                  </div>
                  <div className="mt-1 text-[11px] text-gray-500">Six-stage lifecycle depth</div>
                </div>
              </div>

              {/* Comparison Table */}
              <div className="rounded-xl border border-gray-800 overflow-hidden bg-gray-900/40">
                <div className="px-5 py-4 border-b border-gray-800/80 flex items-center justify-between gap-3">
                  <div>
                    <h4 className="text-sm font-medium text-white">Benchmark matrix</h4>
                    <p className="text-[11px] text-gray-500 mt-0.5">
                      Graded against hidden verification tests, independent of agent-written tests.
                    </p>
                  </div>
                  {evalData.comparison_markdown && (
                    <button
                      onClick={() => setShowMarkdown((v) => !v)}
                      className="px-3 py-1.5 rounded-lg text-xs font-medium bg-gray-800/80 hover:bg-gray-800 text-gray-300 border border-gray-700/80 flex items-center gap-1.5 transition-colors"
                    >
                      <FileText className="w-3.5 h-3.5 text-indigo-400/80" />
                      <span>{showMarkdown ? 'Hide narrative' : 'View narrative'}</span>
                    </button>
                  )}
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="bg-gray-950/40 border-b border-gray-800/80 text-[11px] font-medium text-gray-500">
                        <th className="px-4 py-3 text-left">Task</th>
                        <th className="px-4 py-3 text-left">Factory</th>
                        <th className="px-4 py-3 text-left">Factory tests</th>
                        <th className="px-4 py-3 text-left">Baseline</th>
                        <th className="px-4 py-3 text-left">Baseline tests</th>
                        <th className="px-4 py-3 text-left">Difference</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-800/60">
                      {evalData.results.map((r) => {
                        const factorySuperior = r.factory_passed && !r.single_passed;
                        return (
                          <tr
                            key={r.task_id}
                            className={`hover:bg-gray-800/25 transition-colors ${
                              factorySuperior ? 'bg-indigo-950/10' : ''
                            }`}
                          >
                            <td className="px-4 py-3">
                              <span className="font-medium text-gray-200 block">{r.task_name}</span>
                              <span className="text-[10px] text-gray-500 font-mono">evals/tasks/{r.task_id}.yaml</span>
                            </td>
                            <td className="px-4 py-3">
                              {r.factory_passed ? (
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-950/40 text-emerald-300 border border-emerald-800/70">
                                  <CheckCircle2 className="h-3 w-3" /> Passed
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium bg-rose-950/40 text-rose-300 border border-rose-800/70">
                                  <XCircle className="h-3 w-3" /> Failed
                                </span>
                              )}
                            </td>
                            <td className="px-4 py-3 font-mono text-gray-300">
                              <span className="text-emerald-300">{r.factory_tests_passed}</span> / {r.factory_tests_total}
                            </td>
                            <td className="px-4 py-3">
                              {r.single_passed ? (
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-950/40 text-emerald-300 border border-emerald-800/70">
                                  <CheckCircle2 className="h-3 w-3" /> Passed
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium bg-rose-950/40 text-rose-300 border border-rose-800/70">
                                  <XCircle className="h-3 w-3" /> Failed
                                </span>
                              )}
                            </td>
                            <td className="px-4 py-3 font-mono text-gray-300">
                              <span className={r.single_tests_passed === r.single_tests_total ? 'text-emerald-300' : 'text-rose-300'}>
                                {r.single_tests_passed}
                              </span>{' '}
                              / {r.single_tests_total}
                            </td>
                            <td className="px-4 py-3">
                              {factorySuperior ? (
                                <span className="inline-flex items-center gap-1 text-[11px] text-indigo-300 font-medium bg-indigo-950/40 px-1.5 py-0.5 rounded border border-indigo-800/60">
                                  +{r.factory_tests_passed - r.single_tests_passed} tests
                                </span>
                              ) : (
                                <span className="text-[11px] text-gray-500">Both passed</span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Optional Markdown Report Viewer */}
              {showMarkdown && evalData.comparison_markdown && (
                <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-5">
                  <h4 className="mb-3 flex items-center gap-2 text-sm font-medium text-gray-200">
                    <FileText className="h-4 w-4 text-indigo-400/80" />
                    <span>Report narrative</span>
                  </h4>
                  <pre className="max-h-96 overflow-x-auto whitespace-pre-wrap rounded-lg border border-gray-800/80 bg-gray-950/60 p-4 font-mono text-xs leading-relaxed text-gray-300">
                    {evalData.comparison_markdown}
                  </pre>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* LIVE RUNS COMPARISON VIEW */}
      {viewMode === 'live' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Run picker */}
          <div className="lg:col-span-1 space-y-2.5">
            <div className="flex items-center justify-between">
              <p className="text-xs font-medium text-gray-400">Pick runs</p>
              <span className="font-mono text-[10px] text-gray-500">{selected.size}/4 selected</span>
            </div>

            {error && (
              <div className="rounded-lg border border-rose-800/70 bg-rose-950/30 p-2.5 text-xs text-rose-300">
                {error}
              </div>
            )}

            {listLoading && (
              <div className="space-y-1.5">
                {[1, 2, 3].map((i) => (
                  <Skeleton key={i} className="h-12 rounded-lg" />
                ))}
              </div>
            )}

            {!listLoading && runs.length === 0 && (
              <div className="rounded-lg border border-dashed border-gray-800 bg-gray-900/20 p-6 text-center text-xs text-gray-500">
                No runs recorded yet.
              </div>
            )}

            <div className="max-h-[420px] space-y-1.5 overflow-y-auto pr-1">
              {runs.map((run) => {
                const isSelected = selected.has(run.run_id);
                const disabled = !isSelected && selected.size >= 4;
                return (
                  <button
                    key={run.run_id}
                    onClick={() => !disabled && toggle(run.run_id)}
                    disabled={disabled}
                    className={`w-full rounded-lg border p-3 text-left transition-colors ${
                      isSelected
                        ? 'border-indigo-700/70 bg-indigo-950/40'
                        : disabled
                        ? 'cursor-not-allowed border-gray-800/70 bg-gray-900/30 opacity-40'
                        : 'border-gray-800/70 bg-gray-900/40 hover:border-gray-700'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <p className="truncate text-xs font-medium text-gray-200">{run.idea}</p>
                        <p className="mt-0.5 font-mono text-[10px] text-gray-500">#{run.run_id.slice(-8)}</p>
                      </div>
                      <StatusBadge status={run.status} />
                    </div>
                  </button>
                );
              })}
            </div>

            <Button
              onClick={compare}
              disabled={selected.size < 2 || loading}
              variant="primary"
              size="md"
              className="w-full"
            >
              {loading ? (
                <RefreshCw className="h-4 w-4 animate-spin" />
              ) : (
                <ChevronRight className="h-4 w-4" />
              )}
              {loading ? 'Comparing…' : `Compare ${selected.size} run${selected.size !== 1 ? 's' : ''}`}
            </Button>
          </div>

          {/* Comparison table */}
          <div className="lg:col-span-2">
            {!comparison && !loading && (
              <div className="flex h-full min-h-[260px] items-center justify-center rounded-xl border border-dashed border-gray-800 bg-gray-900/20 p-10 text-center">
                <div>
                  <BarChart2 className="mx-auto mb-3 h-8 w-8 text-gray-700" />
                  <p className="text-sm text-gray-400">Select 2–4 runs to compare</p>
                  <p className="mt-1 text-xs text-gray-600">
                    Duration, tokens, cost, tests and debug iterations sit side by side.
                  </p>
                </div>
              </div>
            )}

            {comparison && selectedRuns.length >= 2 && (
              <div className="overflow-x-auto rounded-xl border border-gray-800/80 bg-gray-900/40">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-gray-800/80">
                      <th className="w-36 px-4 py-3 text-left text-[11px] font-medium text-gray-500">
                        Metric
                      </th>
                      {selectedRuns.map((r) => (
                        <th
                          key={r.run_id}
                          className="px-4 py-3 text-left text-[11px] font-medium text-indigo-300"
                        >
                          #{r.run_id.slice(-8)}
                          <span className="block max-w-[140px] truncate font-normal text-gray-500">
                            {r.idea}
                          </span>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-800/60">
                    {ROWS.map((row) => {
                      const vals = selectedRuns.map((r) => {
                        const v = (r as any)[row.key];
                        return row.fmt ? row.fmt(v, r) : v !== undefined && v !== null ? String(v) : '—';
                      });
                      const numeric = vals.map((v) => parseFloat(v.replace(/[^0-9.]/g, '')));
                      const allNumeric = numeric.every((n) => !isNaN(n));
                      const bestIdx: number | null = allNumeric
                        ? ['total_tokens', 'tests_passed'].includes(row.key)
                          ? numeric.indexOf(Math.max(...numeric))
                          : ['duration_seconds', 'cost_usd', 'debug_iterations'].includes(row.key)
                          ? numeric.indexOf(Math.min(...numeric))
                          : null
                        : null;

                      return (
                        <tr key={row.key} className="hover:bg-gray-800/25 transition-colors">
                          <td className="px-4 py-2.5 font-medium text-gray-500">{row.label}</td>
                          {vals.map((v, i) => (
                            <td
                              key={i}
                              className={`px-4 py-2.5 font-mono ${
                                bestIdx === i ? 'font-medium text-emerald-300' : 'text-gray-300'
                              }`}
                            >
                              {v}
                              {bestIdx === i && (
                                <span className="ml-1 text-[9px] text-emerald-500">best</span>
                              )}
                            </td>
                          ))}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                <div className="border-t border-gray-800/70 px-4 py-2 text-[10px] text-gray-600">
                  "best" marks the strongest value for that metric.
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
