/**
 * MetricsDashboard.tsx — aggregate statistics across every factory run.
 *
 * Eight equal cards read as noise, so the four numbers a reviewer checks first
 * (runs, success rate, duration, cost) get the top row and the rest sit in a
 * compact strip underneath.
 */

import React, { useEffect, useState } from 'react';
import { fetchMetrics } from '../api/client';
import { MetricsResponse } from '../types';
import {
  RefreshCw,
  TrendingUp,
  CheckCircle2,
  Zap,
  Clock,
  DollarSign,
  Bug,
  Ban,
  ListChecks,
  BarChart2,
} from 'lucide-react';
import { Button, EmptyState, ErrorBanner, PageHeader, Skeleton, StatusPill } from './ui';
import { fmtCost, fmtCount, fmtDuration } from '../lib/format';

// ---------------------------------------------------------------------------
// KPI cards
// ---------------------------------------------------------------------------

interface KpiProps {
  label: string;
  value: string;
  sub?: string;
  tone?: string;
  icon: React.ReactNode;
}

const Kpi: React.FC<KpiProps> = ({ label, value, sub, tone = 'text-white', icon }) => (
  <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-4">
    <div className="flex items-center justify-between">
      <p className="text-xs font-medium text-gray-400">{label}</p>
      <span className="text-gray-500">{icon}</span>
    </div>
    <p className={`mt-2 text-2xl font-semibold tracking-tight ${tone}`}>{value}</p>
    <p className="mt-1 h-4 text-[11px] text-gray-500">{sub ?? ''}</p>
  </div>
);

const MiniStat: React.FC<{ label: string; value: string; icon: React.ReactNode }> = ({
  label,
  value,
  icon,
}) => (
  <div className="flex items-center gap-2.5 px-4 py-3">
    <span className="text-gray-500">{icon}</span>
    <div className="min-w-0">
      <p className="truncate text-[11px] text-gray-500">{label}</p>
      <p className="text-sm font-medium text-gray-200">{value}</p>
    </div>
  </div>
);

// ---------------------------------------------------------------------------
// Bar chart (native SVG, no chart dependency)
// ---------------------------------------------------------------------------

interface BarDatum {
  label: string;
  value: number;
  color: string;
}

const BarChart: React.FC<{ data: BarDatum[]; title: string; unit: string }> = ({
  data,
  title,
  unit,
}) => {
  const max = Math.max(...data.map((d) => d.value), 1);
  const W = 320;
  const H = 96;
  const gap = 6;
  const barW = data.length ? Math.max(6, (W - gap * (data.length - 1)) / data.length - 2) : 0;

  return (
    <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-5">
      <div className="mb-4 flex items-baseline justify-between">
        <p className="text-xs font-medium text-gray-300">{title}</p>
        <span className="font-mono text-[10px] text-gray-600">{unit}</span>
      </div>

      {data.length === 0 ? (
        <p className="py-8 text-center text-xs text-gray-600">No runs recorded yet</p>
      ) : (
        <svg width="100%" viewBox={`0 0 ${W} ${H + 20}`} role="img" aria-label={title}>
          <line x1="0" y1={H} x2={W} y2={H} stroke="#232A37" strokeWidth="1" />
          {data.map((d, i) => {
            const h = Math.max(2, (d.value / max) * (H - 8));
            const x = i * ((W - barW) / Math.max(1, data.length - 1 || 1));
            return (
              <g key={i}>
                <rect
                  x={x}
                  y={H - h}
                  width={barW}
                  height={h}
                  rx={3}
                  fill={d.color}
                  opacity={0.85}
                />
                <text
                  x={x + barW / 2}
                  y={H + 14}
                  textAnchor="middle"
                  fontSize="8"
                  fill="#68748A"
                  fontFamily="Fira Code, monospace"
                >
                  {d.label}
                </text>
                <title>{`${d.label}: ${d.value}`}</title>
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Screen
// ---------------------------------------------------------------------------

export const MetricsDashboard: React.FC = () => {
  const [data, setData] = useState<MetricsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    setError(null);
    fetchMetrics()
      .then(setData)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  };

  useEffect(load, []);

  const agg = data?.aggregates;
  const runs = data?.runs ?? [];
  const totalRuns = data?.total_runs ?? 0;

  const tokenBars: BarDatum[] = runs
    .slice(0, 10)
    .reverse()
    .map((r) => ({
      label: r.run_id.slice(-6),
      value: (r as unknown as { total_tokens?: number }).total_tokens ?? r.tokens ?? 0,
      color: r.status === 'done' ? '#6366F1' : r.status === 'failed' ? '#FB7185' : '#FBBF24',
    }));

  const durationBars: BarDatum[] = runs
    .slice(0, 10)
    .reverse()
    .map((r) => ({
      label: r.run_id.slice(-6),
      value: Math.round((r as unknown as { duration_seconds?: number }).duration_seconds ?? 0),
      color: '#22D3EE',
    }));

  return (
    <div>
      <PageHeader
        title="Metrics"
        description="Success rate, spend and time across every factory run."
        actions={
          <Button onClick={load} disabled={loading}>
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        }
      />

      {error && (
        <div className="mb-4">
          <ErrorBanner
            title="Could not load metrics"
            action={
              <Button onClick={load} className="shrink-0">
                Retry
              </Button>
            }
          >
            {error}
          </ErrorBanner>
        </div>
      )}

      {loading && !error && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-[104px]" />
            ))}
          </div>
          <Skeleton className="h-10" />
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <Skeleton className="h-[172px]" />
            <Skeleton className="h-[172px]" />
          </div>
        </div>
      )}

      {!loading && !error && totalRuns === 0 && (
        <EmptyState
          icon={BarChart2}
          title="No metrics yet"
          description="Finish one factory run and this page fills with success rate, spend and timing."
        />
      )}

      {!loading && !error && agg && totalRuns > 0 && (
        <div className="space-y-4">
          {/* The four numbers that answer “is this working?” */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Kpi
              label="Total runs"
              value={fmtCount(totalRuns)}
              sub={`${agg.total_done} completed · ${agg.total_failed} failed`}
              icon={<TrendingUp className="h-4 w-4" />}
            />
            <Kpi
              label="Success rate"
              value={`${Math.round(agg.success_rate * 100)}%`}
              sub={`${agg.total_done} of ${totalRuns} finished clean`}
              tone={
                agg.success_rate >= 0.8
                  ? 'text-emerald-300'
                  : agg.success_rate >= 0.5
                  ? 'text-amber-300'
                  : 'text-rose-300'
              }
              icon={<CheckCircle2 className="h-4 w-4" />}
            />
            <Kpi
              label="Avg duration"
              value={fmtDuration(agg.avg_duration_seconds)}
              sub="Average wall clock per run"
              icon={<Clock className="h-4 w-4" />}
            />
            <Kpi
              label="Total cost"
              value={fmtCost(agg.total_cost_usd)}
              sub={`${fmtCost(agg.avg_cost_usd)} per run`}
              tone="text-emerald-300"
              icon={<DollarSign className="h-4 w-4" />}
            />
          </div>

          {/* Supporting counters, one strip instead of four more cards. */}
          <div className="grid grid-cols-2 divide-gray-800/70 rounded-xl border border-gray-800/80 bg-gray-900/30 sm:grid-cols-3 md:grid-cols-5 md:divide-x">
            <MiniStat
              label="Avg tokens"
              value={fmtCount(agg.avg_tokens)}
              icon={<Zap className="h-4 w-4" />}
            />
            <MiniStat
              label="Avg tests passed"
              value={agg.avg_tests_passed != null ? fmtCount(agg.avg_tests_passed) : '—'}
              icon={<ListChecks className="h-4 w-4" />}
            />
            <MiniStat
              label="Avg debug iterations"
              value={agg.avg_debug_iterations != null ? String(agg.avg_debug_iterations) : '—'}
              icon={<Bug className="h-4 w-4" />}
            />
            <MiniStat
              label="Cancelled"
              value={fmtCount(agg.total_cancelled)}
              icon={<Ban className="h-4 w-4" />}
            />
            <MiniStat
              label="Runs measured"
              value={fmtCount(runs.length)}
              icon={<BarChart2 className="h-4 w-4" />}
            />
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <BarChart data={tokenBars} title="Tokens per run" unit="last 10" />
            <BarChart data={durationBars} title="Duration per run" unit="seconds" />
          </div>

          {runs.length > 0 && (
            <div className="overflow-hidden rounded-xl border border-gray-800/80 bg-gray-900/40">
              <div className="border-b border-gray-800/80 px-4 py-3">
                <p className="text-xs font-medium text-gray-300">Recent runs</p>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-gray-800/80 text-left text-[11px] font-medium text-gray-500">
                      <th className="px-4 py-2.5">Run</th>
                      <th className="hidden px-4 py-2.5 sm:table-cell">Idea</th>
                      <th className="px-4 py-2.5">Status</th>
                      <th className="px-4 py-2.5 text-right">Tokens</th>
                      <th className="hidden px-4 py-2.5 text-right md:table-cell">Duration</th>
                      <th className="hidden px-4 py-2.5 text-right lg:table-cell">Cost</th>
                      <th className="hidden px-4 py-2.5 text-right lg:table-cell">Tests</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-800/60">
                    {runs.slice(0, 12).map((r) => {
                      const rt = r as unknown as {
                        total_tokens?: number;
                        duration_seconds?: number;
                        tests_passed?: number;
                        total_tests?: number;
                      };
                      return (
                        <tr key={r.run_id} className="transition-colors hover:bg-gray-800/25">
                          <td className="whitespace-nowrap px-4 py-2.5 font-mono text-gray-500">
                            #{r.run_id.slice(-8)}
                          </td>
                          <td className="hidden max-w-[280px] truncate px-4 py-2.5 text-gray-300 sm:table-cell">
                            {r.idea}
                          </td>
                          <td className="px-4 py-2.5">
                            <StatusPill status={r.status} compact />
                          </td>
                          <td className="whitespace-nowrap px-4 py-2.5 text-right text-gray-300">
                            {fmtCount(rt.total_tokens ?? r.tokens)}
                          </td>
                          <td className="hidden whitespace-nowrap px-4 py-2.5 text-right text-gray-300 md:table-cell">
                            {fmtDuration(rt.duration_seconds)}
                          </td>
                          <td className="hidden whitespace-nowrap px-4 py-2.5 text-right text-emerald-300/90 lg:table-cell">
                            {fmtCost(r.cost_usd)}
                          </td>
                          <td className="hidden whitespace-nowrap px-4 py-2.5 text-right text-gray-400 lg:table-cell">
                            {rt.tests_passed != null ? `${rt.tests_passed}/${rt.total_tests ?? '?'}` : '—'}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
