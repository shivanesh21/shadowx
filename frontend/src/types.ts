/**
 * types.ts — Strongly-typed models matching backend schemas and events.
 */

export type StageName =
  | 'IDLE'
  | 'ANALYSIS'
  | 'DESIGN'
  | 'CODING'
  | 'TESTING'
  | 'DEBUGGING'
  | 'REVIEW'
  | 'DOCS'
  | 'DONE'
  | 'FAILED'
  | 'CANCELLED';

export type StageStatus = 'idle' | 'running' | 'done' | 'failed' | 'waiting_approval';

export type ActiveView = 'launch' | 'run' | 'history' | 'metrics' | 'compare';

export interface StageInfo {
  name: StageName;
  label: string;
  role: string;
  status: StageStatus;
  startedAt?: number;
  duration?: number;
}

export interface RunState {
  run_id: string;
  idea: string;
  current_stage: StageName;
  status: 'pending' | 'running' | 'done' | 'failed' | 'cancelled';
  tokens: number;
  cost_usd?: number;
  created_at: number;
  updated_at: number;
  artifacts?: Record<string, string>;
  checkpoints?: Record<string, string>;
  // Set by the orchestrator when a stage fails, so the UI can explain why.
  error?: string;
  output_dir?: string;
  exported_path?: string;
  launch_script?: string;
  entry_command?: string;
  history?: Array<{
    from: string;
    to: string;
    timestamp: number;
    details?: Record<string, unknown>;
  }>;
}

export type EventType =
  | 'run_started'
  | 'stage_started'
  | 'stage_finished'
  | 'run_finished'
  | 'llm_call'
  | 'agent_message'
  | 'tool_call'
  | 'tool_result'
  | 'file_changed'
  | 'test_result'
  | 'approval_requested'
  | 'approval_resolved'
  | 'loop_detected'
  | 'error';

export interface BaseEvent {
  event_type: EventType;
  run_id: string;
  event_id?: string;
  timestamp?: number;
}

export interface RunStartedEvent extends BaseEvent {
  event_type: 'run_started';
  idea: string;
}

export interface StageStartedEvent extends BaseEvent {
  event_type: 'stage_started';
  stage: StageName;
  agent_name: string;
}

export interface StageFinishedEvent extends BaseEvent {
  event_type: 'stage_finished';
  stage: StageName;
  artifacts?: Record<string, string>;
}

export interface RunFinishedEvent extends BaseEvent {
  event_type: 'run_finished';
  status: string;
  total_tokens?: number;
  total_cost_usd?: number;
}

export interface LLMCallEvent extends BaseEvent {
  event_type: 'llm_call';
  model?: string;
  prompt_tokens?: number;
  response_tokens?: number;
  total_tokens?: number;
  cost_usd?: number;
  latency_ms?: number;
}

export interface AgentMessageEvent extends BaseEvent {
  event_type: 'agent_message';
  agent_name: string;
  content: string;
}

export interface ToolCallEvent extends BaseEvent {
  event_type: 'tool_call';
  tool_name: string;
  arguments: Record<string, unknown>;
  agent_name?: string;
}

export interface ToolResultEvent extends BaseEvent {
  event_type: 'tool_result';
  tool_name: string;
  result: unknown;
  duration_ms?: number;
  error?: string;
}

export interface FileChangedEvent extends BaseEvent {
  event_type: 'file_changed';
  path: string;
  diff?: string;
  agent_name?: string;
}

export interface TestResultDataEvent extends BaseEvent {
  event_type: 'test_result';
  passed: number;
  failed: number;
  errors?: number;
  failures?: Record<string, string>;
}

export interface ApprovalRequestedEvent extends BaseEvent {
  event_type: 'approval_requested';
  stage: string;
  artifact_name: string;
  preview: string;
}

export interface ApprovalResolvedEvent extends BaseEvent {
  event_type: 'approval_resolved';
  decision: 'approved' | 'rejected' | 'edited';
  feedback?: string;
}

export interface LoopDetectedEvent extends BaseEvent {
  event_type: 'loop_detected';
  tool_name: string;
  count: number;
}

export interface ErrorEventData extends BaseEvent {
  event_type: 'error';
  message: string;
}

export type FactoryEvent =
  | RunStartedEvent
  | StageStartedEvent
  | StageFinishedEvent
  | RunFinishedEvent
  | LLMCallEvent
  | AgentMessageEvent
  | ToolCallEvent
  | ToolResultEvent
  | FileChangedEvent
  | TestResultDataEvent
  | ApprovalRequestedEvent
  | ApprovalResolvedEvent
  | LoopDetectedEvent
  | ErrorEventData;

export type ComplexityLevel = 'easy' | 'medium' | 'hard';

export interface EstimateInfo {
  level: ComplexityLevel;
  label: string;
  time_estimate: string;
  target_seconds: number;
  max_steps: number;
  max_tokens: number;
  scope_desc: string;
}

export interface EstimateResponse {
  idea: string;
  task_complexity_score: number;
  recommended_complexity: ComplexityLevel;
  summary: string;
  estimated_files: number;
  estimates: Record<ComplexityLevel, EstimateInfo>;
}

export interface StartRunParams {
  idea: string;
  gates?: boolean;
  max_tokens?: number;
  max_time?: number;
  use_fake?: boolean;
  run_id?: string;
  complexity?: ComplexityLevel;
  output_dir?: string;
}

export interface ExportRunResponse {
  run_id: string;
  exported_path: string;
  launch_script: string;
  entry_command: string;
}

export interface ArtifactInfo {
  path: string;
  exists: boolean;
  size_bytes: number;
}

export interface ArtifactsResponse {
  run_id: string;
  artifacts: Record<string, ArtifactInfo>;
}

export interface FileContentResponse {
  run_id: string;
  path: string;
  size_bytes: number;
  content: string;
}

export interface TestCaseResult {
  name: string;
  ac_id: string;
  status: 'passed' | 'failed' | 'error';
  duration_s?: number;
  failure_message?: string;
}

export interface TestReportData {
  total: number;
  passed: number;
  failed: number;
  errors: number;
  tests: TestCaseResult[];
}

export interface TraceabilityEntry {
  ac_id: string;
  description: string;
  module_path: string;
  test_name: string;
  status: string;
}

export interface ReviewReportData {
  verdict: string;
  summary: string;
  passed: boolean;
  traceability_matrix: TraceabilityEntry[];
  security_checks?: Record<string, boolean>;
  code_quality_score?: number;
  issues?: Array<{ title?: string; description?: string; severity?: string }>;
}

// ---------------------------------------------------------------------------
// Metrics / History
// ---------------------------------------------------------------------------

export interface RunSummary {
  run_id: string;
  idea: string;
  status: string;
  current_stage: string;
  created_at: number;
  updated_at: number;
  duration_seconds?: number;
  total_tokens?: number;
  tokens?: number;
  cost_usd?: number;
  debug_iterations?: number;
  tests_passed?: number;
  total_tests?: number;
  error?: string;
}

export interface MetricsAggregates {
  avg_tokens: number;
  avg_duration_seconds: number;
  total_cost_usd: number;
  avg_cost_usd: number;
  success_rate: number;
  total_done: number;
  total_failed: number;
  total_cancelled: number;
  avg_tests_passed?: number;
  avg_debug_iterations?: number;
}

export interface MetricsResponse {
  total_runs: number;
  runs: RunSummary[];
  aggregates: MetricsAggregates;
  selected_runs?: RunSummary[];
  selected_aggregates?: MetricsAggregates | null;
}

export interface PerRunMetrics extends RunSummary {
  stage_durations: Record<string, number>;
  stage_tokens: Record<string, number>;
  history?: Array<{ from: string; to: string; timestamp: number; details?: Record<string, unknown> }>;
  artifacts?: Record<string, string>;
}

// ---------------------------------------------------------------------------
// Benchmark & Demo / Replay
// ---------------------------------------------------------------------------

export interface EvalTaskResult {
  task_id: string;
  task_name: string;
  factory_passed: boolean;
  single_passed: boolean;
  factory_tokens: number;
  single_tokens: number;
  factory_cost_usd: number;
  single_cost_usd: number;
  factory_duration: number;
  single_duration: number;
  debug_iterations: number;
  factory_tests_passed: number;
  factory_tests_total: number;
  single_tests_passed: number;
  single_tests_total: number;
  factory_error: string | null;
  single_error: string | null;
}

export interface EvalBenchmarkData {
  tasks_tested: number;
  factory_success_rate: number;
  single_agent_success_rate: number;
  factory_avg_tokens: number;
  single_agent_avg_tokens: number;
  results: EvalTaskResult[];
  comparison_markdown?: string;
}

export interface DemoRun {
  run_id: string;
  name: string;
  idea: string;
  status: string;
  tokens: number;
  duration_seconds: number;
  tests_passed: number;
  total_tests: number;
  created_at: number;
}

