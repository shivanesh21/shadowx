/**
 * HistoryView.tsx — run history table.
 *
 * Kept as a table (not cards) because comparing duration, tokens and cost
 * across runs is the actual job of this screen.
 */

import React, { useEffect, useState } from 'react';
import { fetchRuns, deleteRun, exportRun } from '../api/client';
import { RunState } from '../types';
import {
  RefreshCw,
  Download,
  Eye,
  CheckCircle2,
  Play,
  Trash2,
  FolderOutput,
  History as HistoryIcon,
} from 'lucide-react';
import { Button, EmptyState, ErrorBanner, PageHeader, Skeleton, StatusPill } from './ui';
import { fmtCost, fmtCount, fmtDateTime, fmtDuration, titleCase } from '../lib/format';

interface HistoryViewProps {
  /** Called when the user clicks "View Run" for a finished run. */
  onViewRun: (run: RunState) => void;
  /** Called to trigger a new run from an idea in history. */
  onRerun?: (idea: string) => void;
  /** Called to start interactive event replay of a run. */
  onReplayRun?: (run: RunState) => void;
}

/** Older rows carry `total_tokens`; newer ones also fill `tokens`. */
const tokensOf = (run: RunState) =>
  (run as unknown as { total_tokens?: number }).total_tokens ?? run.tokens ?? 0;

const IconButton: React.FC<
  React.ButtonHTMLAttributes<HTMLButtonElement> & { label: string; tone?: string }
> = ({ label, tone = 'text-gray-400 hover:text-white hover:bg-gray-800', className, children, ...props }) => (
  <button
    {...props}
    title={label}
    aria-label={label}
    className={`flex h-7 w-7 items-center justify-center rounded-md border border-transparent transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${tone} ${className ?? ''}`}
  >
    {children}
  </button>
);

export const HistoryView: React.FC<HistoryViewProps> = ({ onViewRun, onRerun, onReplayRun }) => {
  const [runs, setRuns] = useState<RunState[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [exportingId, setExportingId] = useState<string | null>(null);
  const [exportNotice, setExportNotice] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    setError(null);
    fetchRuns()
      .then(setRuns)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  };

  useEffect(load, []);

  const handleExport = async (run: RunState) => {
    setExportingId(run.run_id);
    setError(null);
    setExportNotice(null);
    try {
      const res = await exportRun(run.run_id, run.output_dir);
      setRuns((prev) =>
        prev.map((r) => (r.run_id === run.run_id ? { ...r, exported_path: res.exported_path } : r))
      );
      setExportNotice(`Exported to ${res.exported_path} — launch.bat included`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setExportingId(null);
    }
  };

  const handleDelete = async (runId: string) => {
    setDeletingId(runId);
    setConfirmId(null);
    try {
      await deleteRun(runId);
      setRuns((prev) => prev.filter((r) => r.run_id !== runId));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title="Run history"
        description={
          runs.length === 0
            ? 'Every factory run is checkpointed here, with its artifacts and event log.'
            : `${runs.length} run${runs.length === 1 ? '' : 's'} recorded across the pipeline.`
        }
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
            title="Could not load runs"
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

      {exportNotice && (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-emerald-800/60 bg-emerald-950/25 p-3.5 text-xs text-emerald-300">
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
          <span className="break-all font-mono">{exportNotice}</span>
        </div>
      )}

      {loading && (
        <div className="space-y-2">
          {[0, 1, 2, 3, 4].map((i) => (
            <Skeleton key={i} className="h-[58px] w-full" />
          ))}
        </div>
      )}

      {!loading && !error && runs.length === 0 && (
        <EmptyState
          icon={HistoryIcon}
          title="No runs yet"
          description="Start a factory run and it will appear here with its duration, tokens and cost."
          action={
            onRerun ? (
              <Button variant="primary" size="md" onClick={() => onRerun('')}>
                Start a run
              </Button>
            ) : undefined
          }
        />
      )}

      {!loading && runs.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-gray-800/80 bg-gray-900/40">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="border-b border-gray-800/80 text-left text-[11px] font-medium text-gray-500">
                <th className="w-[108px] px-4 py-3">Status</th>
                <th className="px-4 py-3">Run</th>
                <th className="w-[92px] px-4 py-3 text-right">Duration</th>
                <th className="hidden w-[92px] px-4 py-3 text-right md:table-cell">Tokens</th>
                <th className="hidden w-[96px] px-4 py-3 text-right lg:table-cell">Cost</th>
                <th className="hidden w-[132px] px-4 py-3 xl:table-cell">Started</th>
                <th className="w-[188px] px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-800/60">
              {runs.map((run) => (
                <tr
                  key={run.run_id}
                  onClick={() => onViewRun(run)}
                  className="group cursor-pointer transition-colors hover:bg-gray-800/25"
                >
                  <td className="px-4 py-3">
                    <StatusPill status={run.status} compact />
                  </td>

                  <td className="max-w-0 px-4 py-3">
                    <p className="truncate text-[13px] font-medium text-gray-200" title={run.idea}>
                      {run.idea || 'Untitled run'}
                    </p>
                    <p className="mt-0.5 flex items-center gap-1.5 font-mono text-[10px] text-gray-500">
                      <span>#{run.run_id.slice(-8)}</span>
                      <span className="text-gray-700">·</span>
                      <span>{titleCase(run.current_stage)}</span>
                      {run.exported_path && (
                        <span className="text-cyan-500/80" title={run.exported_path}>
                          exported
                        </span>
                      )}
                    </p>
                  </td>

                  <td className="whitespace-nowrap px-4 py-3 text-right text-xs text-gray-300">
                    {fmtDuration((run as unknown as { duration_seconds?: number }).duration_seconds)}
                  </td>

                  <td className="hidden whitespace-nowrap px-4 py-3 text-right text-xs text-gray-300 md:table-cell">
                    {fmtCount(tokensOf(run))}
                  </td>

                  <td className="hidden whitespace-nowrap px-4 py-3 text-right text-xs text-emerald-300/90 lg:table-cell">
                    {fmtCost(run.cost_usd)}
                  </td>

                  <td className="hidden whitespace-nowrap px-4 py-3 text-xs text-gray-500 xl:table-cell">
                    {fmtDateTime(run.created_at)}
                  </td>

                  <td className="px-4 py-3">
                    <div className="flex items-center justify-end gap-0.5">
                      <IconButton
                        label="Open run"
                        tone="text-indigo-300 hover:bg-indigo-600/20 hover:text-indigo-200"
                        onClick={(e) => {
                          e.stopPropagation();
                          onViewRun(run);
                        }}
                      >
                        <Eye className="h-3.5 w-3.5" />
                      </IconButton>

                      {onReplayRun && (
                        <IconButton
                          label="Replay events"
                          tone="text-purple-300 hover:bg-purple-600/20 hover:text-purple-200"
                          onClick={(e) => {
                            e.stopPropagation();
                            onReplayRun(run);
                          }}
                        >
                          <Play className="h-3.5 w-3.5" />
                        </IconButton>
                      )}

                      <IconButton
                        label="Export app folder"
                        tone="text-cyan-300 hover:bg-cyan-600/20 hover:text-cyan-200"
                        disabled={exportingId === run.run_id || run.status === 'running'}
                        onClick={(e) => {
                          e.stopPropagation();
                          handleExport(run);
                        }}
                      >
                        <FolderOutput
                          className={`h-3.5 w-3.5 ${exportingId === run.run_id ? 'animate-pulse' : ''}`}
                        />
                      </IconButton>

                      <a
                        href={`/runs/${run.run_id}/zip`}
                        download
                        title="Download workspace ZIP"
                        aria-label="Download workspace ZIP"
                        onClick={(e) => e.stopPropagation()}
                        className="flex h-7 w-7 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-800 hover:text-white"
                      >
                        <Download className="h-3.5 w-3.5" />
                      </a>

                      {confirmId === run.run_id ? (
                        <span className="ml-1 flex items-center gap-1">
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              handleDelete(run.run_id);
                            }}
                            disabled={deletingId === run.run_id}
                            className="rounded-md border border-rose-600/70 bg-rose-700 px-2 py-1 text-[10px] font-semibold text-white hover:bg-rose-600 disabled:opacity-50"
                          >
                            {deletingId === run.run_id ? '…' : 'Delete'}
                          </button>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setConfirmId(null);
                            }}
                            className="rounded-md border border-gray-700 bg-gray-800 px-2 py-1 text-[10px] font-semibold text-gray-300 hover:bg-gray-700"
                          >
                            Cancel
                          </button>
                        </span>
                      ) : (
                        <IconButton
                          label="Delete run"
                          tone="text-gray-500 hover:bg-rose-950/60 hover:text-rose-300"
                          onClick={(e) => {
                            e.stopPropagation();
                            setConfirmId(run.run_id);
                          }}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </IconButton>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
