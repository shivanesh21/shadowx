import React, { useState } from 'react';
import {
  Activity,
  BarChart2,
  Clock,
  Cpu,
  GitCompare,
  History,
  Play,
  XCircle,
  Zap,
} from 'lucide-react';
import { RunState, ActiveView } from '../types';
import { cn } from './ui';
import { fmtCount, fmtCost } from '../lib/format';

interface HeaderProps {
  activeView: ActiveView;
  onNavigate: (view: ActiveView) => void;
  runState: RunState | null;
  elapsedSeconds: number;
  onCancel?: () => void;
}

const NAV: { id: ActiveView; label: string; icon: React.ElementType }[] = [
  { id: 'launch', label: 'Launch', icon: Play },
  { id: 'run', label: 'Run', icon: Activity },
  { id: 'history', label: 'History', icon: History },
  { id: 'metrics', label: 'Metrics', icon: BarChart2 },
  { id: 'compare', label: 'Compare', icon: GitCompare },
];

const clock = (secs: number) => {
  const m = Math.floor(secs / 60);
  const s = Math.floor(secs % 60);
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
};

export const Header: React.FC<HeaderProps> = ({
  activeView,
  onNavigate,
  runState,
  elapsedSeconds,
  onCancel,
}) => {
  const [cancelling, setCancelling] = useState(false);
  const rawStatus: string = runState?.status ?? '';
  const runStatus =
    rawStatus === 'success' || rawStatus === 'completed' ? 'done' : rawStatus;

  const statusTone =
    runStatus === 'done'
      ? 'text-emerald-300 border-emerald-800/70 bg-emerald-950/30'
      : runStatus === 'failed'
      ? 'text-rose-300 border-rose-800/70 bg-rose-950/30'
      : runStatus === 'cancelled'
      ? 'text-amber-300 border-amber-800/70 bg-amber-950/30'
      : 'text-indigo-300 border-indigo-800/70 bg-indigo-950/30';

  const statusDot =
    runStatus === 'done'
      ? 'bg-emerald-400'
      : runStatus === 'failed'
      ? 'bg-rose-400'
      : runStatus === 'cancelled'
      ? 'bg-amber-400'
      : 'bg-indigo-400 animate-pulse-fast';

  return (
    <header className="sticky top-0 z-40 border-b border-gray-800/80 bg-gray-950/85 backdrop-blur-xl">
      <div className="mx-auto flex h-14 w-full max-w-[1360px] items-center gap-3 px-4 sm:gap-4 sm:px-6">
        {/* Brand: one line, no stacked subtitle competing with the nav. */}
        <button
          type="button"
          onClick={() => onNavigate('launch')}
          className="group flex shrink-0 items-center gap-2.5"
          title="ShadowX Factory"
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-sm shadow-indigo-950/50 transition-colors group-hover:bg-indigo-500">
            <Cpu className="h-[18px] w-[18px]" />
          </span>
          <span className="flex items-baseline gap-1.5">
            <span className="text-[15px] font-semibold tracking-tight text-white">
              ShadowX
            </span>
            <span className="hidden rounded border border-gray-700/80 bg-gray-900 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-[0.12em] text-gray-400 sm:inline">
              Factory
            </span>
          </span>
        </button>

        {/* Primary navigation — a segmented control, not floating pills. */}
        <nav className="ml-2 hidden min-w-0 items-center gap-0.5 rounded-lg border border-gray-800/80 bg-gray-900/60 p-1 md:flex">
          {NAV.map(({ id, label, icon: Icon }) => {
            const active = activeView === id;
            const disabled = id === 'run' && !runState;
            return (
              <button
                key={id}
                type="button"
                onClick={() => onNavigate(id)}
                disabled={disabled}
                aria-current={active ? 'page' : undefined}
                className={cn(
                  'flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors',
                  active
                    ? 'bg-gray-800 text-white shadow-sm'
                    : 'text-gray-400 hover:bg-gray-800/50 hover:text-gray-200',
                  disabled && 'cursor-not-allowed text-gray-600 hover:bg-transparent hover:text-gray-600'
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{label}</span>
              </button>
            );
          })}
        </nav>

        {/* Live run telemetry. Each piece drops out before it can overflow. */}
        <div className="ml-auto flex min-w-0 items-center gap-2">
          {runState && (
            <>
              <span
                className={cn(
                  'flex items-center gap-1.5 rounded-full border px-2 py-1 text-[11px] font-medium',
                  statusTone
                )}
                title={runState.status === 'running' ? runState.current_stage : undefined}
              >
                <span className={cn('h-1.5 w-1.5 rounded-full', statusDot)} />
                <span className="capitalize">{runStatus}</span>
                {runStatus === 'running' && (
                  <span className="hidden font-mono text-[10px] opacity-70 sm:inline">
                    {runState.current_stage}
                  </span>
                )}
              </span>

              {runStatus === 'running' && (
                <span className="hidden items-center gap-1 rounded-md border border-gray-800 bg-gray-900/60 px-2 py-1 font-mono text-[11px] text-gray-300 sm:flex">
                  <Clock className="h-3 w-3 text-gray-500" />
                  {clock(elapsedSeconds)}
                </span>
              )}

              <span
                className="hidden items-center gap-1 rounded-md border border-gray-800 bg-gray-900/60 px-2 py-1 font-mono text-[11px] text-gray-300 xl:flex"
                title={`${fmtCount(runState.tokens)} tokens${runState.cost_usd ? ` · ${fmtCost(runState.cost_usd)}` : ''}`}
              >
                <Zap className="h-3 w-3 text-indigo-400" />
                {fmtCount(runState.tokens)}
                <span className="text-gray-600">tok</span>
              </span>

              {runStatus === 'running' && onCancel && (
                <button
                  type="button"
                  onClick={async () => {
                    setCancelling(true);
                    try {
                      await onCancel();
                    } finally {
                      setCancelling(false);
                    }
                  }}
                  disabled={cancelling}
                  title="Cancel this run"
                  className="flex items-center gap-1.5 rounded-lg border border-rose-800/70 bg-rose-950/40 px-2 py-1.5 text-[11px] font-medium text-rose-300 transition-colors hover:bg-rose-900/40 disabled:opacity-50"
                >
                  <XCircle className="h-3.5 w-3.5" />
                  <span className="hidden lg:inline">{cancelling ? 'Cancelling…' : 'Cancel'}</span>
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {/* Mobile navigation: its own row so labels never wrap the brand. */}
      <div className="border-t border-gray-800/60 md:hidden">
        <div className="mx-auto flex max-w-[1360px] items-center gap-1 overflow-x-auto px-3 py-2">
          {NAV.map(({ id, label, icon: Icon }) => {
            const active = activeView === id;
            const disabled = id === 'run' && !runState;
            return (
              <button
                key={id}
                type="button"
                onClick={() => onNavigate(id)}
                disabled={disabled}
                className={cn(
                  'flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium',
                  active ? 'bg-gray-800 text-white' : 'text-gray-400',
                  disabled && 'text-gray-600'
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            );
          })}
        </div>
      </div>
    </header>
  );
};
