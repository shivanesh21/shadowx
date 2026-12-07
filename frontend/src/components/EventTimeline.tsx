import React, { useState } from 'react';
import {
  Activity,
  Layers,
  Terminal,
  FileCode,
  CheckCircle,
  AlertTriangle,
} from 'lucide-react';
import { FactoryEvent, EventType } from '../types';
import { fmtClock, fmtCost, fmtCount, fmtMs } from '../lib/format';

interface EventTimelineProps {
  events: FactoryEvent[];
}

type FilterCategory = 'ALL' | 'STAGE' | 'AGENT' | 'TOOL' | 'FILE' | 'TEST';

export const EventTimeline: React.FC<EventTimelineProps> = ({ events }) => {
  const [filter, setFilter] = useState<FilterCategory>('ALL');

  const filteredEvents = events.filter((ev) => {
    if (filter === 'ALL') return true;
    if (filter === 'STAGE') {
      return ev.event_type === 'stage_started' || ev.event_type === 'stage_finished' || ev.event_type === 'run_started' || ev.event_type === 'run_finished';
    }
    if (filter === 'AGENT') return ev.event_type === 'agent_message' || ev.event_type === 'llm_call';
    if (filter === 'TOOL') return ev.event_type === 'tool_call' || ev.event_type === 'tool_result';
    if (filter === 'FILE') return ev.event_type === 'file_changed';
    if (filter === 'TEST') return ev.event_type === 'test_result';
    return true;
  });

  const getEventBadge = (type: EventType) => {
    switch (type) {
      case 'stage_started':
      case 'stage_finished':
      case 'run_started':
      case 'run_finished':
        return {
          icon: Layers,
          color: 'text-indigo-400 bg-indigo-950/60 border-indigo-700/40',
        };
      case 'tool_call':
      case 'tool_result':
        return {
          icon: Terminal,
          color: 'text-cyan-400 bg-cyan-950/60 border-cyan-700/40',
        };
      case 'file_changed':
        return {
          icon: FileCode,
          color: 'text-amber-400 bg-amber-950/60 border-amber-700/40',
        };
      case 'test_result':
        return {
          icon: CheckCircle,
          color: 'text-emerald-400 bg-emerald-950/60 border-emerald-700/40',
        };
      case 'error':
      case 'loop_detected':
        return {
          icon: AlertTriangle,
          color: 'text-rose-400 bg-rose-950/60 border-rose-700/40',
        };
      default:
        return {
          icon: Activity,
          color: 'text-gray-400 bg-gray-900 border-gray-800',
        };
    }
  };

  const renderEventDetails = (ev: FactoryEvent) => {
    switch (ev.event_type) {
      case 'stage_started':
        return (
          <span>
            Stage started: <strong className="text-white">{ev.stage}</strong> by <span className="text-indigo-400">{ev.agent_name}</span>
          </span>
        );
      case 'stage_finished':
        return (
          <span>
            Stage completed: <strong className="text-white">{ev.stage}</strong>
          </span>
        );
      case 'run_started':
        return <span>Run started for idea: <em className="text-gray-300">"{ev.idea}"</em></span>;
      case 'run_finished':
        return (
          <span>
            Run finished with status: <strong className="text-emerald-400 uppercase">{ev.status}</strong> ({fmtCount(ev.total_tokens || 0)} tokens)
          </span>
        );
      case 'agent_message':
        return (
          <span>
            <span className="text-indigo-400 font-semibold">{ev.agent_name}:</span> {ev.content.slice(0, 100)}...
          </span>
        );
      case 'tool_call':
        return (
          <span>
            Tool call: <code className="text-cyan-300 font-mono">{ev.tool_name}()</code>
          </span>
        );
      case 'tool_result':
        return (
          <span>
            Tool result for <code className="text-cyan-300 font-mono">{ev.tool_name}()</code>
            {ev.error && <span className="text-rose-400 ml-1">({ev.error})</span>}
          </span>
        );
      case 'file_changed':
        return (
          <span>
            File modified: <code className="text-amber-300 font-mono">{ev.path}</code>
          </span>
        );
      case 'test_result':
        return (
          <span>
            Pytest run: <span className="text-emerald-400 font-bold">{ev.passed} passed</span>,{' '}
            <span className="text-rose-400 font-bold">{ev.failed} failed</span>
          </span>
        );
      case 'approval_requested':
        return (
          <span>
            Approval requested for: <strong className="text-amber-300">{ev.stage}</strong> ({ev.artifact_name})
          </span>
        );
      case 'approval_resolved':
        return (
          <span>
            Approval resolved: <strong className="text-emerald-300 uppercase">{ev.decision}</strong>
          </span>
        );
      case 'llm_call':
        return (
          <span>
            LLM call <span className="text-indigo-400 font-mono text-xs">({ev.model || 'model'})</span>: {fmtCount(ev.total_tokens || 0)} tokens in {fmtMs(ev.latency_ms)}
            {ev.cost_usd !== undefined && ev.cost_usd > 0 && (
              <span className="text-emerald-400 ml-1 font-mono text-xs">({fmtCost(ev.cost_usd)})</span>
            )}
          </span>
        );
      case 'error':
        return <span className="text-rose-300">Error: {ev.message}</span>;
      default:
        return <span>Event: {ev.event_type}</span>;
    }
  };

  return (
    <div className="flex h-[560px] flex-col rounded-xl border border-gray-800/80 bg-gray-900/40">
      {/* Header and Filter pills */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-800/80 px-5 py-3.5">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-indigo-400" />
          <h3 className="text-sm font-medium text-white">Event stream</h3>
          <span className="rounded border border-gray-800 bg-gray-950 px-1.5 py-0.5 font-mono text-[10px] text-gray-500">
            {events.length}
          </span>
        </div>

        {/* Filter pills */}
        <div className="flex items-center gap-0.5 rounded-md border border-gray-800/80 bg-gray-950/60 p-0.5">
          {(['ALL', 'STAGE', 'AGENT', 'TOOL', 'FILE', 'TEST'] as FilterCategory[]).map((cat) => (
            <button
              key={cat}
              onClick={() => setFilter(cat)}
              className={`rounded px-1.5 py-1 text-[10px] font-medium transition-colors ${
                filter === cat
                  ? 'bg-gray-800 text-white'
                  : 'text-gray-500 hover:text-gray-300'
              }`}
            >
              {cat}
            </button>
          ))}
        </div>
      </div>

      {/* Events List */}
      <div className="flex-1 space-y-1.5 overflow-y-auto p-3 font-mono text-xs">
        {filteredEvents.length === 0 ? (
          <div className="py-14 text-center text-gray-600">
            No events of this kind yet.
          </div>
        ) : (
          filteredEvents.map((ev, idx) => {
            const badge = getEventBadge(ev.event_type);
            const Icon = badge.icon;
            const timeStr = fmtClock(ev.timestamp);

            return (
              <div
                key={idx}
                className="flex items-start gap-2.5 rounded-lg border border-transparent px-2.5 py-2 transition-colors hover:border-gray-800/80 hover:bg-gray-950/50"
              >
                <div
                  className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded border ${badge.color}`}
                >
                  <Icon className="h-3.5 w-3.5" />
                </div>

                <div className="min-w-0 flex-1">
                  <div className="mb-0.5 flex items-baseline justify-between gap-2">
                    <span className="text-[10px] font-medium uppercase tracking-wide text-gray-500">
                      {ev.event_type.replace(/_/g, ' ')}
                    </span>
                    {timeStr && (
                      <span className="shrink-0 text-[10px] text-gray-600">{timeStr}</span>
                    )}
                  </div>
                  <div className="break-words leading-snug text-gray-300">
                    {renderEventDetails(ev)}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
