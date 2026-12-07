import React, { useState } from 'react';
import {
  Terminal,
  ChevronDown,
  ChevronRight,
  Sparkles,
  Bot,
  CheckCircle,
  XCircle,
} from 'lucide-react';
import { AgentMessageEvent, ToolCallEvent, ToolResultEvent } from '../types';

interface AgentPanelProps {
  currentRole: string;
  messages: AgentMessageEvent[];
  tools: Array<{
    call: ToolCallEvent;
    result?: ToolResultEvent;
  }>;
}

export const AgentPanel: React.FC<AgentPanelProps> = ({
  currentRole,
  messages,
  tools,
}) => {
  const [expandedTools, setExpandedTools] = useState<Record<number, boolean>>({});

  const toggleTool = (idx: number) => {
    setExpandedTools((prev) => ({ ...prev, [idx]: !prev[idx] }));
  };

  const latestMessage = messages.length > 0 ? messages[messages.length - 1] : null;

  return (
    <div className="flex h-[560px] flex-col rounded-xl border border-gray-800/80 bg-gray-900/40">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-gray-800/80 px-5 py-3.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-indigo-800/60 bg-indigo-950/50 text-indigo-300">
            <Bot className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <p className="text-[11px] text-gray-500">Active agent</p>
            <div className="flex items-center gap-1.5 text-sm font-medium text-white">
              <span className="truncate">{currentRole || 'Orchestrator'}</span>
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-400" />
            </div>
          </div>
        </div>

        <span className="shrink-0 font-mono text-[11px] text-gray-500">
          {tools.length} tool calls
        </span>
      </div>

      {/* Stream & History */}
      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        {/* Current / Latest Agent Thought Bubble */}
        {latestMessage && (
          <div className="rounded-lg border border-indigo-900/60 bg-indigo-950/30 p-3.5">
            <div className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-indigo-300">
              <Sparkles className="h-3.5 w-3.5" />
              <span>{latestMessage.agent_name}</span>
            </div>
            <p className="whitespace-pre-wrap text-xs leading-relaxed text-gray-200">
              {latestMessage.content}
            </p>
          </div>
        )}

        {/* Collapsible Tool Call Log */}
        <div>
          <div className="mb-2 flex items-center gap-1.5 px-2 text-[11px] font-medium text-gray-500">
            <Terminal className="h-3.5 w-3.5 text-cyan-400/80" />
            <span>Tool executions</span>
          </div>

          {tools.length === 0 ? (
            <div className="py-10 text-center text-xs text-gray-600">
              No tool calls recorded for this run yet.
            </div>
          ) : (
            <div className="space-y-2">
              {tools.map((item, idx) => {
                const isExpanded = !!expandedTools[idx];
                const hasResult = !!item.result;
                const isError = item.result?.error;

                return (
                  <div
                    key={idx}
                    className="overflow-hidden rounded-lg border border-gray-800/80 bg-gray-950/50 text-xs"
                  >
                    {/* Tool Bar Header */}
                    <button
                      onClick={() => toggleTool(idx)}
                      className="flex w-full items-center justify-between px-3 py-2 text-left transition-colors hover:bg-gray-900/60"
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        {isExpanded ? (
                          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-gray-500" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5 shrink-0 text-gray-500" />
                        )}
                        <span className="truncate font-mono text-cyan-300">
                          {item.call.tool_name}()
                        </span>
                        {item.call.agent_name && (
                          <span className="shrink-0 rounded border border-gray-800 bg-gray-900 px-1.5 py-0.5 text-[10px] text-gray-500">
                            {item.call.agent_name}
                          </span>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        {hasResult ? (
                          isError ? (
                            <span className="flex items-center gap-1 text-[11px] text-rose-400">
                              <XCircle className="h-3.5 w-3.5" /> Error
                            </span>
                          ) : (
                            <span className="flex items-center gap-1 text-[11px] text-emerald-400">
                              <CheckCircle className="h-3.5 w-3.5" /> OK
                            </span>
                          )
                        ) : (
                          <span className="text-[11px] text-amber-400">Running…</span>
                        )}
                      </div>
                    </button>

                    {/* Expanded details */}
                    {isExpanded && (
                      <div className="space-y-2 border-t border-gray-800/80 bg-black/30 p-3 font-mono text-[11px]">
                        <div>
                          <div className="mb-1 text-[10px] text-gray-500">Arguments</div>
                          <pre className="p-2 rounded bg-gray-950 text-gray-300 overflow-x-auto whitespace-pre-wrap">
                            {JSON.stringify(item.call.arguments, null, 2)}
                          </pre>
                        </div>

                        {item.result && (
                          <div>
                            <div className="mb-1 text-[10px] text-gray-500">Result</div>
                            <pre className="p-2 rounded bg-gray-950 text-emerald-300 overflow-x-auto max-h-40 whitespace-pre-wrap">
                              {typeof item.result.result === 'string'
                                ? item.result.result
                                : JSON.stringify(item.result.result, null, 2)}
                            </pre>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
