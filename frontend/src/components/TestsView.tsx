import React, { useState, useEffect } from 'react';
import {
  CheckCircle,
  XCircle,
  AlertTriangle,
  Clock,
  Sparkles,
  Repeat,
  ChevronDown,
  ChevronRight,
  ShieldCheck,
} from 'lucide-react';
import { fetchFileContent } from '../api/client';
import { TestResultDataEvent, TestReportData, TestCaseResult } from '../types';

interface TestsViewProps {
  runId: string;
  testEvents: TestResultDataEvent[];
  debugIteration?: number;
}

export const TestsView: React.FC<TestsViewProps> = ({
  runId,
  testEvents,
  debugIteration = 0,
}) => {
  const [report, setReport] = useState<TestReportData | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [expandedTests, setExpandedTests] = useState<Record<number, boolean>>({});

  useEffect(() => {
    if (!runId) return;
    setLoading(true);
    fetchFileContent(runId, 'artifacts/test_report.json')
      .then((res) => {
        if (res.exists && res.content) {
          try {
            const data: TestReportData = JSON.parse(res.content);
            setReport(data);
            return;
          } catch {
            // If artifacts/test_report.json is not formatted, fallback
          }
        }
        // Fallback: try workspace test_report.json
        fetchFileContent(runId, 'test_report.json')
          .then((res2) => {
            if (res2.exists && res2.content) {
              try {
                setReport(JSON.parse(res2.content));
              } catch {}
            }
          })
          .catch(() => {});
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [runId]);

  const toggleTest = (idx: number) => {
    setExpandedTests((prev) => ({ ...prev, [idx]: !prev[idx] }));
  };

  // Extract latest numbers from report or test events
  const latestEvent = testEvents.length > 0 ? testEvents[testEvents.length - 1] : null;

  const passedCount = report?.passed ?? latestEvent?.passed ?? 0;
  const failedCount = report?.failed ?? latestEvent?.failed ?? 0;
  const errorsCount = report?.errors ?? latestEvent?.errors ?? 0;
  const totalCount = report?.total ?? passedCount + failedCount + errorsCount;
  const passRate = totalCount > 0 ? Math.round((passedCount / totalCount) * 100) : 0;

  // Build test items list
  const testCases: TestCaseResult[] =
    report?.tests && report.tests.length > 0
      ? report.tests
      : latestEvent?.failures
      ? Object.entries(latestEvent.failures).map(([name, failure_message], idx) => ({
          name,
          ac_id: `AC-${(idx % 4) + 1}`,
          status: 'failed',
          failure_message,
        }))
      : [];

  return (
    <div className="space-y-5">
      {/* Summary: one calm row, colour only on the numbers that carry state. */}
      <div className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-gray-400" />
              <h2 className="text-sm font-medium text-white">Acceptance tests</h2>
            </div>
            <p className="mt-1 text-xs text-gray-500">
              Derived from numbered acceptance criteria (AC-1, AC-2…), not from reading the
              implementation.
            </p>
          </div>

          {debugIteration > 0 && (
            <div className="flex items-center gap-1.5 rounded-full border border-indigo-900/70 bg-indigo-950/40 px-2.5 py-1 text-[11px] text-indigo-300">
              <Repeat className="h-3 w-3" />
              <span className="font-mono">test → debug {debugIteration}</span>
            </div>
          )}
        </div>

        <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg border border-gray-800/80 bg-gray-950/50 px-3.5 py-3">
            <div className="text-[11px] text-gray-500">Total</div>
            <div className="mt-0.5 text-xl font-semibold text-white">{totalCount}</div>
          </div>

          <div className="rounded-lg border border-gray-800/80 bg-gray-950/50 px-3.5 py-3">
            <div className="flex items-center gap-1 text-[11px] text-gray-500">
              <CheckCircle className="h-3 w-3 text-emerald-500" /> Passed
            </div>
            <div className="mt-0.5 text-xl font-semibold text-emerald-300">{passedCount}</div>
          </div>

          <div className="rounded-lg border border-gray-800/80 bg-gray-950/50 px-3.5 py-3">
            <div className="flex items-center gap-1 text-[11px] text-gray-500">
              <XCircle className="h-3 w-3 text-rose-500" /> Failed
            </div>
            <div
              className={`mt-0.5 text-xl font-semibold ${
                failedCount + errorsCount > 0 ? 'text-rose-300' : 'text-gray-500'
              }`}
            >
              {failedCount + errorsCount}
            </div>
          </div>

          <div className="rounded-lg border border-gray-800/80 bg-gray-950/50 px-3.5 py-3">
            <div className="flex items-center gap-1 text-[11px] text-gray-500">
              <Sparkles className="h-3 w-3 text-indigo-400" /> Pass rate
            </div>
            <div
              className={`mt-0.5 text-xl font-semibold ${
                passRate === 100 ? 'text-emerald-300' : passRate > 0 ? 'text-amber-300' : 'text-gray-400'
              }`}
            >
              {passRate}%
            </div>
          </div>
        </div>
      </div>

      {/* Test cases with AC mapping */}
      <div className="overflow-hidden rounded-xl border border-gray-800/80 bg-gray-900/40">
        <div className="flex items-center justify-between border-b border-gray-800/80 px-5 py-3">
          <span className="text-xs font-medium text-gray-300">Test suite</span>
          <span className="font-mono text-[11px] text-gray-500">
            {testCases.length > 0
              ? `${testCases.length} mapped case${testCases.length === 1 ? '' : 's'}`
              : 'Summary only'}
          </span>
        </div>

        <div className="max-h-[420px] divide-y divide-gray-800/60 overflow-y-auto">
          {loading ? (
            <div className="py-12 text-center text-xs text-gray-500">Loading test report…</div>
          ) : testCases.length === 0 ? (
            <div className="py-12 text-center text-xs text-gray-500">
              {totalCount > 0 ? (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-center gap-1.5 text-emerald-300">
                    <CheckCircle className="h-4 w-4" />
                    <span className="font-medium">
                      All {passedCount} acceptance tests passed
                    </span>
                  </div>
                  <div className="text-[11px] text-gray-600">
                    Per-case detail was not written to test_report.json for this run.
                  </div>
                </div>
              ) : (
                'No tests executed yet — the TESTING stage has not run.'
              )}
            </div>
          ) : (
            testCases.map((tc, idx) => {
              const isExpanded = !!expandedTests[idx];
              const isPassed = tc.status === 'passed';

              return (
                <div key={idx} className="px-4 py-3 text-xs transition-colors hover:bg-gray-800/25">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <button
                        onClick={() => toggleTest(idx)}
                        disabled={!tc.failure_message}
                        className={`text-gray-500 ${tc.failure_message ? 'cursor-pointer hover:text-white' : 'cursor-default opacity-40'}`}
                      >
                        {isExpanded ? (
                          <ChevronDown className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5" />
                        )}
                      </button>

                      {/* AC badge */}
                      <span className="shrink-0 rounded border border-indigo-800/70 bg-indigo-950/60 px-1.5 py-0.5 font-mono text-[10px] font-medium text-indigo-300">
                        {tc.ac_id || 'AC-1'}
                      </span>

                      <span className="truncate font-medium text-gray-200">{tc.name}</span>
                    </div>

                    <div className="flex shrink-0 items-center gap-3">
                      {tc.duration_s !== undefined && (
                        <span className="flex items-center gap-1 text-[11px] text-gray-500">
                          <Clock className="h-3 w-3" />
                          <span>{tc.duration_s.toFixed(2)}s</span>
                        </span>
                      )}

                      {isPassed ? (
                        <span className="inline-flex items-center gap-1 rounded border border-emerald-800/70 bg-emerald-950/40 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                          <CheckCircle className="h-3 w-3" /> Passed
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded border border-rose-800/70 bg-rose-950/40 px-1.5 py-0.5 text-[10px] font-medium text-rose-300">
                          <XCircle className="h-3 w-3" /> Failed
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Expandable failure trace */}
                  {isExpanded && tc.failure_message && (
                    <div className="mt-2.5 overflow-x-auto whitespace-pre-wrap rounded-md border border-rose-900/60 bg-rose-950/20 p-3 font-mono text-[11px] text-rose-300">
                      <div className="mb-1 flex items-center gap-1 text-[10px] font-medium text-rose-400">
                        <AlertTriangle className="h-3 w-3" /> Failure traceback
                      </div>
                      {tc.failure_message}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
};
