import React, { useState, useEffect, useRef } from 'react';
import { Header } from './components/Header';
import { LaunchScreen } from './components/LaunchScreen';
import { PipelineGraph } from './components/PipelineGraph';
import { AgentPanel } from './components/AgentPanel';
import { EventTimeline } from './components/EventTimeline';
import { ArtifactsView } from './components/ArtifactsView';
import { CodeView } from './components/CodeView';
import { TestsView } from './components/TestsView';
import { TraceabilityView } from './components/TraceabilityView';
import { ApprovalModal } from './components/ApprovalModal';
import { HistoryView } from './components/HistoryView';
import { MetricsDashboard } from './components/MetricsDashboard';
import { CompareView } from './components/CompareView';
import { ReplayControls } from './components/ReplayControls';
import {
  RunState,
  FactoryEvent,
  AgentMessageEvent,
  ToolCallEvent,
  ToolResultEvent,
  FileChangedEvent,
  TestResultDataEvent,
  ApprovalRequestedEvent,
  StartRunParams,
  StageName,
} from './types';
import {
  startRun,
  cancelRun,
  resumeRun,
  resolveApproval,
  fetchRun,
  subscribeToEvents,
  getZipDownloadUrl,
  fetchRawEvents,
  exportRun,
} from './api/client';
import {
  Octagon,
  Play,
  Activity,
  FileText,
  Code2,
  ShieldCheck,
  FileCheck,
  Download,
  RotateCcw,
  FolderOutput,
  CheckCircle2,
} from 'lucide-react';

export type SubTab = 'overview' | 'artifacts' | 'code' | 'tests' | 'traceability';
export type ActiveView = 'launch' | 'run' | 'history' | 'metrics' | 'compare';

export const App: React.FC = () => {
  const [activeView, setActiveView] = useState<ActiveView>('launch');
  const [activeTab, setActiveTab] = useState<SubTab>('overview');
  const [runState, setRunState] = useState<RunState | null>(null);
  const [events, setEvents] = useState<FactoryEvent[]>([]);
  const [agentMessages, setAgentMessages] = useState<AgentMessageEvent[]>([]);
  const [tools, setTools] = useState<Array<{ call: ToolCallEvent; result?: ToolResultEvent }>>([]);
  const [diffEvents, setDiffEvents] = useState<FileChangedEvent[]>([]);
  const [testEvents, setTestEvents] = useState<TestResultDataEvent[]>([]);
  const [pendingApproval, setPendingApproval] = useState<ApprovalRequestedEvent | null>(null);
  const [currentRole, setCurrentRole] = useState<string>('Analyst');
  const [debugIteration, setDebugIteration] = useState<number>(0);
  const [elapsedSeconds, setElapsedSeconds] = useState<number>(0);
  const [isStarting, setIsStarting] = useState<boolean>(false);
  const [isCancelling, setIsCancelling] = useState<boolean>(false);
  const [isResuming, setIsResuming] = useState<boolean>(false);
  const [isExporting, setIsExporting] = useState<boolean>(false);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const [startError, setStartError] = useState<string | null>(null);

  const timerRef = useRef<number | null>(null);
  const unsubscribeRef = useRef<(() => void) | null>(null);

  // Replay mode state
  const [isReplaying, setIsReplaying] = useState<boolean>(false);
  const [replayEvents, setReplayEvents] = useState<FactoryEvent[]>([]);
  const [replayIndex, setReplayIndex] = useState<number>(0);
  const [isReplayPlaying, setIsReplayPlaying] = useState<boolean>(false);
  const [replaySpeed, setReplaySpeed] = useState<number>(1);
  const fullReplayRunRef = useRef<RunState | null>(null);
  const replayIntervalRef = useRef<number | null>(null);

  const applyReplaySlice = (slice: FactoryEvent[], baseRun?: RunState) => {
    const rRun = baseRun || fullReplayRunRef.current || {
      run_id: 'replay',
      idea: 'Replay Mode',
      current_stage: 'ANALYSIS' as StageName,
      status: 'running' as const,
      tokens: 0,
      cost_usd: 0,
      created_at: Date.now() / 1000,
      updated_at: Date.now() / 1000,
    };

    const st = { ...rRun };
    let role = 'Analyst';
    let dbg = 0;
    const msgs: AgentMessageEvent[] = [];
    const tls: Array<{ call: ToolCallEvent; result?: ToolResultEvent }> = [];
    const diffs: FileChangedEvent[] = [];
    const tests: TestResultDataEvent[] = [];
    let appr: ApprovalRequestedEvent | null = null;

    for (const ev of slice) {
      if (ev.event_type === 'run_started') {
        st.idea = (ev as any).idea || st.idea;
      } else if (ev.event_type === 'stage_started') {
        role = (ev as any).agent_name || role;
        st.current_stage = (ev as any).stage;
        st.status = 'running';
        if ((ev as any).stage === 'DEBUGGING') {
          dbg += 1;
        }
      } else if (ev.event_type === 'stage_finished') {
        st.current_stage = (ev as any).stage;
      } else if (ev.event_type === 'run_finished') {
        st.status = ((ev as any).status || 'done').toLowerCase() as any;
        if ((ev as any).total_tokens) st.tokens = (ev as any).total_tokens;
        if ((ev as any).total_cost_usd !== undefined) st.cost_usd = (ev as any).total_cost_usd;
      } else if (ev.event_type === 'agent_message') {
        msgs.push(ev as AgentMessageEvent);
      } else if (ev.event_type === 'tool_call') {
        tls.push({ call: ev as ToolCallEvent });
      } else if (ev.event_type === 'tool_result') {
        if (tls.length > 0) {
          tls[tls.length - 1].result = ev as ToolResultEvent;
        }
      } else if (ev.event_type === 'file_changed') {
        diffs.push(ev as FileChangedEvent);
      } else if (ev.event_type === 'test_result') {
        tests.push(ev as TestResultDataEvent);
      } else if (ev.event_type === 'llm_call') {
        st.tokens += (ev as any).total_tokens || 0;
        st.cost_usd = (st.cost_usd || 0) + ((ev as any).cost_usd || 0);
      } else if (ev.event_type === 'approval_requested') {
        appr = ev as ApprovalRequestedEvent;
      } else if (ev.event_type === 'approval_resolved') {
        appr = null;
      }
    }

    setRunState(st);
    setCurrentRole(role);
    setDebugIteration(dbg);
    setEvents(slice);
    setAgentMessages(msgs);
    setTools(tls);
    setDiffEvents(diffs);
    setTestEvents(tests);
    setPendingApproval(appr);
  };

  // Replay playback timer loop
  useEffect(() => {
    if (isReplaying && isReplayPlaying) {
      if (replayIndex >= replayEvents.length) {
        setIsReplayPlaying(false);
        return;
      }
      const delay = replaySpeed >= 999 ? 1 : Math.max(10, Math.round(150 / replaySpeed));
      replayIntervalRef.current = window.setTimeout(() => {
        const nextIdx = replaySpeed >= 999 ? replayEvents.length : replayIndex + 1;
        setReplayIndex(nextIdx);
        applyReplaySlice(replayEvents.slice(0, nextIdx));
        if (nextIdx >= replayEvents.length) {
          setIsReplayPlaying(false);
        }
      }, delay);
    }
    return () => {
      if (replayIntervalRef.current) {
        clearTimeout(replayIntervalRef.current);
      }
    };
  }, [isReplaying, isReplayPlaying, replayIndex, replayEvents, replaySpeed]);

  const handleStartReplay = async (targetRun: RunState, autoplay: boolean = true) => {
    try {
      if (unsubscribeRef.current) {
        unsubscribeRef.current();
        unsubscribeRef.current = null;
      }
      fullReplayRunRef.current = targetRun;
      const raw = await fetchRawEvents(targetRun.run_id);
      setReplayEvents(raw);
      setIsReplaying(true);
      setActiveView('run');
      setActiveTab('overview');

      if (autoplay) {
        setReplayIndex(0);
        applyReplaySlice([], targetRun);
        setIsReplayPlaying(true);
      } else {
        setReplayIndex(raw.length);
        applyReplaySlice(raw, targetRun);
        setIsReplayPlaying(false);
      }
    } catch (err: any) {
      alert(`Could not load replay events: ${err.message}`);
    }
  };

  const handleExitReplay = () => {
    setIsReplaying(false);
    setIsReplayPlaying(false);
    setReplayEvents([]);
    setReplayIndex(0);
  };

  const handleLoadDemo = async (demoId: string = 'demo_bank_account_lib', autoplay: boolean = false) => {
    try {
      let r: RunState;
      try {
        r = await fetchRun(demoId);
      } catch {
        r = {
          run_id: demoId,
          idea: 'Double-entry bank account ledger library with transactions and audit logs',
          current_stage: 'DONE',
          status: 'done',
          tokens: 48000,
          cost_usd: 0.018,
          created_at: Date.now() / 1000,
          updated_at: Date.now() / 1000,
        };
      }
      await handleStartReplay(r, autoplay);
    } catch (err: any) {
      alert(`Could not load demo run: ${err.message}`);
    }
  };

  // Stopwatch timer when run is active
  useEffect(() => {
    if (runState?.status === 'running') {
      if (!timerRef.current) {
        timerRef.current = window.setInterval(() => {
          setElapsedSeconds((prev) => prev + 1);
        }, 1000);
      }
    } else {
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [runState?.status]);

  /**
   * Attach the live SSE stream for a run.
   *
   * Extracted from handleStartRun so a resumed run can reconnect: the server
   * replays events.jsonl from the beginning, so callers reset their local stream
   * state first and let the replay rebuild it.
   */
  const attachStream = (runId: string) => {
    if (unsubscribeRef.current) {
      unsubscribeRef.current();
      unsubscribeRef.current = null;
    }

    unsubscribeRef.current = subscribeToEvents(
      runId,
      (event) => {
        setEvents((prev) => [...prev, event]);

        // Handle state updates based on event type
        if (event.event_type === 'stage_started') {
          setCurrentRole(event.agent_name);
          setRunState((prev) =>
            prev ? { ...prev, current_stage: event.stage, status: 'running' } : null
          );
          if (event.stage === 'DEBUGGING') {
            setDebugIteration((i) => i + 1);
          }
        } else if (event.event_type === 'stage_finished') {
          setRunState((prev) => (prev ? { ...prev, current_stage: event.stage } : null));
        } else if (event.event_type === 'run_finished') {
          setRunState((prev) =>
            prev
              ? {
                ...prev,
                status: event.status.toLowerCase() as any,
                tokens: event.total_tokens || prev.tokens,
                cost_usd: event.total_cost_usd !== undefined ? event.total_cost_usd : prev.cost_usd,
              }
              : null
          );
        } else if (event.event_type === 'agent_message') {
          setAgentMessages((prev) => [...prev, event]);
        } else if (event.event_type === 'tool_call') {
          setTools((prev) => [...prev, { call: event }]);
        } else if (event.event_type === 'tool_result') {
          setTools((prev) => {
            if (prev.length === 0) return prev;
            const last = prev[prev.length - 1];
            const updated = { ...last, result: event };
            return [...prev.slice(0, prev.length - 1), updated];
          });
        } else if (event.event_type === 'file_changed') {
          setDiffEvents((prev) => [...prev, event]);
        } else if (event.event_type === 'test_result') {
          setTestEvents((prev) => [...prev, event]);
        } else if (event.event_type === 'llm_call') {
          setRunState((prev) =>
            prev
              ? {
                ...prev,
                tokens: prev.tokens + (event.total_tokens || 0),
                cost_usd: (prev.cost_usd || 0) + (event.cost_usd || 0),
              }
              : null
          );
        } else if (event.event_type === 'approval_requested') {
          setPendingApproval(event);
        } else if (event.event_type === 'approval_resolved') {
          setPendingApproval(null);
        } else if (event.event_type === 'error') {
          if (event.message.includes('Loop') || event.message.includes('budget')) {
            setRunState((prev) => (prev ? { ...prev, status: 'failed' } : null));
          }
        }
      },
      (err) => {
        console.warn('SSE stream notice:', err);
      },
      () => {
        // Stream completed; refresh state once from API
        fetchRun(runId).then(setRunState).catch(() => { });
      }
    );
  };

  const handleStartRun = async (params: StartRunParams) => {
    setIsStarting(true);
    setStartError(null);
    setEvents([]);
    setAgentMessages([]);
    setTools([]);
    setDiffEvents([]);
    setTestEvents([]);
    setPendingApproval(null);
    setElapsedSeconds(0);
    setDebugIteration(0);
    setActiveTab('overview');

    try {
      const res = await startRun(params);
      const initialRun: RunState = {
        run_id: res.run_id,
        idea: params.idea,
        current_stage: 'ANALYSIS',
        status: 'running',
        tokens: 0,
        cost_usd: 0,
        output_dir: params.output_dir,
        created_at: Date.now() / 1000,
        updated_at: Date.now() / 1000,
      };
      setRunState(initialRun);
      setActiveView('run');

      // Start streaming SSE events
      attachStream(res.run_id);
    } catch (err: any) {
      setStartError(err.message || 'Failed to start run');
    } finally {
      setIsStarting(false);
    }
  };

  const handleCancelRun = async () => {
    if (!runState || isCancelling) return;
    setIsCancelling(true);
    try {
      await cancelRun(runState.run_id);
      setRunState((prev) => (prev ? { ...prev, status: 'cancelled' } : null));
    } catch (err) {
      console.error(err);
    } finally {
      setIsCancelling(false);
    }
  };

  const handleResumeRun = async () => {
    if (!runState || isResuming) return;
    setIsResuming(true);
    setResumeError(null);
    try {
      await resumeRun(runState.run_id);
      // The server replays events.jsonl on connect, so clear the local stream
      // state and let the replay rebuild it instead of double-appending.
      setEvents([]);
      setAgentMessages([]);
      setTools([]);
      setDiffEvents([]);
      setTestEvents([]);
      setPendingApproval(null);
      setDebugIteration(0);
      setRunState((prev) =>
        prev ? { ...prev, status: 'running', error: undefined } : null
      );
      attachStream(runState.run_id);
    } catch (err: any) {
      setResumeError(err.message || 'Failed to resume run');
    } finally {
      setIsResuming(false);
    }
  };

  const handleExportRun = async () => {
    if (!runState || isExporting) return;
    setIsExporting(true);
    setResumeError(null);
    try {
      const info = await exportRun(runState.run_id, runState.output_dir);
      setRunState((prev) =>
        prev
          ? {
              ...prev,
              exported_path: info.exported_path,
              launch_script: info.launch_script,
              entry_command: info.entry_command,
            }
          : null
      );
    } catch (err: any) {
      setResumeError(err.message || 'Failed to export run');
    } finally {
      setIsExporting(false);
    }
  };

  const handleResolveApproval = async (
    decision: 'approved' | 'rejected' | 'edited',
    feedback?: string
  ) => {
    if (!runState) return;
    try {
      await resolveApproval(runState.run_id, decision, feedback);
      setPendingApproval(null);
    } catch (err) {
      console.error('Failed to resolve approval:', err);
    }
  };

  return (
    <div className="min-h-screen bg-gray-950 text-gray-100 flex flex-col font-sans">
      <Header
        activeView={activeView}
        onNavigate={setActiveView}
        runState={runState}
        elapsedSeconds={elapsedSeconds}
        onCancel={handleCancelRun}
      />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-6">
        {activeView === 'launch' && (
          <LaunchScreen
            onStart={handleStartRun}
            onLoadDemo={handleLoadDemo}
            isStarting={isStarting}
            error={startError}
          />
        )}

        {activeView === 'run' && runState && (
          <div className="space-y-6">
            {/* Replay Controls (Visible in Replay Mode) */}
            {isReplaying && (
              <ReplayControls
                events={replayEvents}
                currentIndex={replayIndex}
                isPlaying={isReplayPlaying}
                speed={replaySpeed}
                onPlay={() => setIsReplayPlaying(true)}
                onPause={() => setIsReplayPlaying(false)}
                onStepForward={() => {
                  const nextIdx = Math.min(replayEvents.length, replayIndex + 1);
                  setReplayIndex(nextIdx);
                  applyReplaySlice(replayEvents.slice(0, nextIdx));
                }}
                onSeek={(idx) => {
                  setReplayIndex(idx);
                  applyReplaySlice(replayEvents.slice(0, idx));
                }}
                onSpeedChange={(spd) => setReplaySpeed(spd)}
                onReset={() => {
                  setReplayIndex(0);
                  applyReplaySlice([]);
                  setIsReplayPlaying(false);
                }}
                onExitReplay={handleExitReplay}
              />
            )}

            {/* Run Overview Bar */}
            <div className="bg-gray-900/60 border border-gray-800 rounded-xl p-4 flex items-center justify-between flex-wrap gap-4">
              <div>
                <span className="text-[11px] font-semibold uppercase tracking-wider text-gray-400 block mb-0.5">
                  Product Goal
                </span>
                <p className="text-sm font-semibold text-white">
                  "{runState.idea}"
                </p>
                {runState.exported_path && (
                  <p className="text-[11px] text-emerald-400 font-mono mt-1 flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                    <span>Exported to: {runState.exported_path} (run launch.bat)</span>
                  </p>
                )}
              </div>

              <div className="flex items-center gap-3">
                <button
                  onClick={handleExportRun}
                  disabled={isExporting || runState.status === 'running'}
                  className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-cyan-950/60 hover:bg-cyan-900/50 text-cyan-300 border border-cyan-700/60 flex items-center gap-1.5 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                  title="Export app folder and launch.bat to Desktop/shadowx-apps (or configured folder)"
                >
                  <FolderOutput className="w-3.5 h-3.5" />
                  <span>{isExporting ? 'Exporting...' : runState.exported_path ? 'Re-export App' : 'Export to Folder'}</span>
                </button>

                <a
                  href={getZipDownloadUrl(runState.run_id)}
                  download
                  className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700 flex items-center gap-1.5 transition-colors"
                >
                  <Download className="w-3.5 h-3.5 text-cyan-400" />
                  <span>Download ZIP</span>
                </a>

                {runState.status === 'running' && (
                  <button
                    onClick={handleCancelRun}
                    disabled={isCancelling}
                    className="px-3.5 py-1.5 rounded-lg text-xs font-semibold text-rose-300 bg-rose-950/60 border border-rose-800/60 hover:bg-rose-900/40 flex items-center gap-1.5 transition-colors"
                  >
                    <Octagon className="w-3.5 h-3.5" />
                    <span>{isCancelling ? 'Cancelling...' : 'Cancel Run'}</span>
                  </button>
                )}

                {(runState.status === 'failed' || runState.status === 'cancelled') && (
                  <button
                    onClick={handleResumeRun}
                    disabled={isResuming}
                    className="px-3.5 py-1.5 rounded-lg text-xs font-semibold text-emerald-300 bg-emerald-950/60 border border-emerald-800/60 hover:bg-emerald-900/40 flex items-center gap-1.5 transition-colors"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    <span>{isResuming ? 'Resuming...' : 'Resume Run'}</span>
                  </button>
                )}

                <button
                  onClick={() => setActiveView('launch')}
                  className="px-3.5 py-1.5 rounded-lg text-xs font-semibold text-indigo-300 bg-indigo-950/60 border border-indigo-800/60 hover:bg-indigo-900/40 flex items-center gap-1.5 transition-colors"
                >
                  <Play className="w-3.5 h-3.5" />
                  <span>New Run</span>
                </button>
              </div>
            </div>

            {/* Failure banner: say why the run stopped and that it is resumable. */}
            {runState.status === 'failed' && (resumeError || runState.error) && (
              <div className="bg-rose-950/50 border border-rose-800/60 rounded-xl p-4">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-rose-300 block mb-1">
                  Run stopped
                </span>
                <p className="text-sm text-rose-100 break-words">
                  {resumeError || runState.error}
                </p>
                <p className="text-xs text-rose-300/70 mt-1.5">
                  Capacity errors are retried automatically. "Resume Run" continues from the last
                  completed stage, so finished work is not repeated.
                </p>
              </div>
            )}

            {/* Pipeline Graph (Always pinned at top of Run View) */}
            <PipelineGraph
              currentStage={runState.current_stage as StageName}
              status={runState.status}
              debugIteration={debugIteration}
              maxIterations={4}
            />

            {/* Sub-tab Navigation */}
            <div className="flex items-center gap-2 border-b border-gray-800 pb-2">
              <button
                onClick={() => setActiveTab('overview')}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-colors ${activeTab === 'overview'
                    ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-600/20'
                    : 'bg-gray-900 text-gray-400 hover:text-white'
                  }`}
              >
                <Activity className="w-3.5 h-3.5" />
                <span>Overview & Stream</span>
              </button>

              <button
                onClick={() => setActiveTab('artifacts')}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-colors ${activeTab === 'artifacts'
                    ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-600/20'
                    : 'bg-gray-900 text-gray-400 hover:text-white'
                  }`}
              >
                <FileText className="w-3.5 h-3.5" />
                <span>Rendered Artifacts</span>
              </button>

              <button
                onClick={() => setActiveTab('code')}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-colors ${activeTab === 'code'
                    ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-600/20'
                    : 'bg-gray-900 text-gray-400 hover:text-white'
                  }`}
              >
                <Code2 className="w-3.5 h-3.5" />
                <span>Code & Diffs</span>
              </button>

              <button
                onClick={() => setActiveTab('tests')}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-colors ${activeTab === 'tests'
                    ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-600/20'
                    : 'bg-gray-900 text-gray-400 hover:text-white'
                  }`}
              >
                <ShieldCheck className="w-3.5 h-3.5" />
                <span>Acceptance Tests</span>
              </button>

              <button
                onClick={() => setActiveTab('traceability')}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-colors ${activeTab === 'traceability'
                    ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-600/20'
                    : 'bg-gray-900 text-gray-400 hover:text-white'
                  }`}
              >
                <FileCheck className="w-3.5 h-3.5" />
                <span>Traceability Matrix</span>
              </button>
            </div>

            {/* Tab Panes */}
            {activeTab === 'overview' && (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <AgentPanel
                  currentRole={currentRole}
                  messages={agentMessages}
                  tools={tools}
                />
                <EventTimeline events={events} />
              </div>
            )}

            {activeTab === 'artifacts' && (
              <ArtifactsView runId={runState.run_id} />
            )}

            {activeTab === 'code' && (
              <CodeView runId={runState.run_id} diffEvents={diffEvents} />
            )}

            {activeTab === 'tests' && (
              <TestsView
                runId={runState.run_id}
                testEvents={testEvents}
                debugIteration={debugIteration}
              />
            )}

            {activeTab === 'traceability' && (
              <TraceabilityView runId={runState.run_id} />
            )}
          </div>
        )}

        {activeView === 'run' && !runState && (
          <div className="rounded-xl border border-dashed border-gray-800 p-12 text-center text-gray-500 max-w-md mx-auto my-12">
            <Activity className="w-10 h-10 mx-auto mb-3 opacity-30 text-indigo-400" />
            <h3 className="text-base font-semibold text-gray-300">No Active Run Selected</h3>
            <p className="text-xs text-gray-500 mt-1 mb-4">
              Select a previous run from History to inspect its artifacts, or start a new run from Launch.
            </p>
            <div className="flex items-center justify-center gap-2">
              <button
                onClick={() => setActiveView('launch')}
                className="px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-indigo-600 hover:bg-indigo-500 text-white transition-colors"
              >
                Launch New Run
              </button>
              <button
                onClick={() => setActiveView('history')}
                className="px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 hover:bg-gray-700 text-gray-300 transition-colors"
              >
                View History
              </button>
            </div>
          </div>
        )}

        {activeView === 'history' && (
          <HistoryView
            onViewRun={async (selectedRun) => {
              try {
                const fullRun = await fetchRun(selectedRun.run_id);
                setRunState(fullRun);
              } catch {
                setRunState(selectedRun);
              }
              setIsReplaying(false);
              setActiveView('run');
              setActiveTab('artifacts');
            }}
            onReplayRun={(selectedRun) => {
              handleStartReplay(selectedRun, true);
            }}
            onRerun={() => {
              setActiveView('launch');
            }}
          />
        )}

        {activeView === 'metrics' && (
          <MetricsDashboard />
        )}

        {activeView === 'compare' && (
          <CompareView />
        )}
      </main>

      {/* Human-in-the-loop approval modal */}
      {pendingApproval && (
        <ApprovalModal
          request={pendingApproval}
          onResolve={handleResolveApproval}
          isResolving={false}
        />
      )}
    </div>
  );
};
