import React, { useState, useEffect, useRef } from 'react';
import { Rocket, Sparkles, Shield, Cpu, RefreshCw, Terminal, Layers, Film, Play, Clock, Gauge, FolderOutput } from 'lucide-react';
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
    title: 'CLI Todo App with SQLite',
    desc: 'Terminal task tracker with SQLite persistence, tagging, priorities, and formatted output.',
    icon: Terminal,
  },
  {
    title: 'Markdown to HTML Static Site Generator',
    desc: 'Static engine converting nested markdown folders into styled HTML pages with syntax highlighting.',
    icon: Layers,
  },
  {
    title: 'Distributed Rate Limiter Library',
    desc: 'Token-bucket and sliding-window rate limiter with thread-safety and configurable quotas.',
    icon: Shield,
  },
  {
    title: 'Bank Account Ledger API',
    desc: 'Clean architecture double-entry ledger with balance verification, transactions, and audit logs.',
    icon: Cpu,
  },
  {
    title: 'Expense Tracker CLI with Budget Alerts',
    desc: 'Personal finance CLI managing categories, monthly budget caps, and tabular spend reports.',
    icon: Sparkles,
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
  const [useFake, setUseFake] = useState(false); // Default to real LLM (Gemini)
  const [complexity, setComplexity] = useState<ComplexityLevel>('medium');
  const [maxIterations, setMaxIterations] = useState(2);
  const [maxTokens, setMaxTokens] = useState(260000);
  const [autoExport, setAutoExport] = useState(true);
  const [outputDir, setOutputDir] = useState('');
  const [estimate, setEstimate] = useState<EstimateResponse | null>(null);
  const [isEstimating, setIsEstimating] = useState(false);
  const debounceRef = useRef<any>(null);

  useEffect(() => {
    fetchDefaultExportDir()
      .then((dir) => {
        if (dir) setOutputDir(dir);
      })
      .catch(() => {});
  }, []);

  // Auto-fetch estimate when idea has sufficient length (> 8 chars)
  useEffect(() => {
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
    }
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
      } catch (err) {
        // Fallback gracefully
      } finally {
        setIsEstimating(false);
      }
    }, 700);

    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [idea]);

  const handleSelectComplexity = (lvl: ComplexityLevel) => {
    setComplexity(lvl);
    if (lvl === 'easy') {
      setMaxTokens(120000);
      setMaxIterations(1);
    } else if (lvl === 'medium') {
      setMaxTokens(260000);
      setMaxIterations(2);
    } else if (lvl === 'hard') {
      setMaxTokens(400000);
      setMaxIterations(4);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!idea.trim() || isStarting) return;
    onStart({
      idea: idea.trim(),
      gates,
      use_fake: useFake,
      max_tokens: maxTokens,
      complexity,
      output_dir: autoExport ? (outputDir.trim() || '~/Desktop/shadowx-apps') : undefined,
    });
  };

  return (
    <div className="max-w-4xl mx-auto px-4 py-8">
      {/* Hero section */}
      <div className="text-center mb-8">
        <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-indigo-950/60 border border-indigo-700/40 text-indigo-300 text-xs font-medium mb-3">
          <Sparkles className="w-3.5 h-3.5 text-indigo-400" />
          Autonomous Multi-Agent Software Factory
        </div>
        <h1 className="text-3xl sm:text-4xl font-extrabold tracking-tight text-white mb-2">
          From one-line product idea to <span className="bg-gradient-to-r from-indigo-400 to-cyan-400 bg-clip-text text-transparent">tested code & docs</span>
        </h1>
        <p className="text-sm sm:text-base text-gray-400 max-w-2xl mx-auto">
          Analyst, Architect, Developer, Tester, Debugger, Reviewer, and Documenter collaborating autonomously in isolated workspaces.
        </p>
      </div>

      {/* Instant Demo Banner */}
      {onLoadDemo && (
        <div className="mb-6 rounded-xl bg-gradient-to-r from-indigo-950/70 via-gray-900 to-gray-900 border border-indigo-800/50 p-4 flex flex-col sm:flex-row items-center justify-between gap-4 shadow-lg">
          <div className="flex items-center gap-3">
            <div className="p-2.5 rounded-lg bg-indigo-900/50 border border-indigo-700/50 text-indigo-300">
              <Film className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-xs font-bold text-white uppercase tracking-wider">
                  Packaged Demo Run Available
                </span>
                <span className="px-1.5 py-0.2 rounded bg-emerald-950 border border-emerald-700/60 text-[10px] text-emerald-400 font-bold">
                  5/5 Tests Passing
                </span>
              </div>
              <p className="text-xs text-gray-400 mt-0.5">
                Bank Account Library: full 6-stage lifecycle, artifacts, code, tests, and event timeline.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 w-full sm:w-auto justify-end">
            <button
              type="button"
              onClick={() => onLoadDemo('demo_bank_account_lib', false)}
              className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700 transition-colors"
            >
              Load Artifacts
            </button>
            <button
              type="button"
              onClick={() => onLoadDemo('demo_bank_account_lib', true)}
              className="px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-indigo-600 hover:bg-indigo-500 text-white flex items-center gap-1.5 transition-colors shadow-md shadow-indigo-600/20"
            >
              <Play className="w-3.5 h-3.5" />
              <span>Interactive Replay</span>
            </button>
          </div>
        </div>
      )}

      {/* Main input card */}
      <div className="bg-gray-900/90 border border-gray-800 rounded-xl p-6 shadow-2xl backdrop-blur-sm mb-6">
        <form onSubmit={handleSubmit} className="space-y-6">
          <div>
            <label className="block text-xs font-semibold uppercase tracking-wider text-gray-300 mb-2">
              What do you want to build?
            </label>
            <div className="relative">
              <textarea
                value={idea}
                onChange={(e) => setIdea(e.target.value)}
                placeholder="e.g. Build a CLI todo app with SQLite persistence, tagging, and priority filtering..."
                rows={3}
                className="w-full bg-gray-950 border border-gray-800 rounded-lg p-3.5 text-sm text-gray-100 placeholder-gray-500 focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-all resize-none font-mono"
              />
              <div className="absolute right-3 bottom-3 text-[11px] text-gray-500">
                {idea.length} chars
              </div>
            </div>
          </div>

          {/* Quick presets */}
          <div>
            <span className="block text-xs font-medium text-gray-400 mb-2">
              Quick presets (click to fill):
            </span>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
              {PRESET_IDEAS.map((preset, idx) => {
                const Icon = preset.icon;
                return (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => setIdea(preset.desc)}
                    className="text-left p-3 rounded-lg bg-gray-950/60 border border-gray-800 hover:border-indigo-500/50 hover:bg-indigo-950/20 transition-all group"
                  >
                    <div className="flex items-center gap-2 mb-1">
                      <Icon className="w-3.5 h-3.5 text-indigo-400 group-hover:text-cyan-400" />
                      <span className="text-xs font-semibold text-gray-200 group-hover:text-white truncate">
                        {preset.title}
                      </span>
                    </div>
                    <p className="text-[11px] text-gray-400 line-clamp-2">
                      {preset.desc}
                    </p>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Target Complexity & Time Budget */}
          <div className="border-t border-gray-800 pt-5">
            <div className="flex items-center justify-between mb-3">
              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-300 flex items-center gap-2">
                  <Gauge className="w-4 h-4 text-indigo-400" />
                  Target Complexity & Time Budget
                </h3>
                <p className="text-[11px] text-gray-400 mt-0.5">
                  Controls agent reasoning depth, token budgets, and max debug iterations.
                </p>
              </div>
              {isEstimating && (
                <div className="flex items-center gap-1.5 text-xs text-indigo-400 font-mono">
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                  <span>Estimating time...</span>
                </div>
              )}
            </div>

            {/* AI Estimation Banner if available */}
            {estimate && (
              <div className="mb-3.5 p-3 rounded-lg bg-indigo-950/40 border border-indigo-800/40 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2.5">
                  <span className="px-2 py-0.5 rounded-full bg-indigo-900/80 border border-indigo-700/60 text-indigo-300 font-bold text-[10px] uppercase tracking-wide flex items-center gap-1">
                    <Sparkles className="w-3 h-3 text-cyan-400" />
                    Scope Score: {estimate.task_complexity_score}/10
                  </span>
                  <span className="text-gray-300">
                    {estimate.summary}
                  </span>
                </div>
                <div className="text-[11px] text-gray-400 font-mono shrink-0">
                  Est. Files: ~{estimate.estimated_files}
                </div>
              </div>
            )}

            {/* Complexity Cards */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              {/* Easy Card */}
              <div
                onClick={() => handleSelectComplexity('easy')}
                className={`p-3.5 rounded-xl border cursor-pointer transition-all relative ${
                  complexity === 'easy'
                    ? 'bg-emerald-950/40 border-emerald-500/80 shadow-md shadow-emerald-950/30 ring-1 ring-emerald-500/50'
                    : 'bg-gray-950/60 border-gray-800 hover:border-gray-700 hover:bg-gray-900/50'
                }`}
              >
                {estimate?.recommended_complexity === 'easy' && (
                  <span className="absolute -top-2.5 right-3 px-2 py-0.5 rounded-full bg-emerald-900 border border-emerald-600 text-[9px] font-bold text-emerald-300 uppercase tracking-wide shadow">
                    AI Suggested
                  </span>
                )}
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-xs font-bold text-emerald-400 uppercase tracking-wider flex items-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-emerald-500" />
                    Easy
                  </span>
                  <span className="text-xs font-mono font-semibold text-gray-200 flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5 text-emerald-400" />
                    {estimate?.estimates?.easy?.time_estimate ?? '~2–3 min'}
                  </span>
                </div>
                <p className="text-[11px] text-gray-400 leading-snug mb-2">
                  Minimal single-file, up to 2 debug iterations. Fastest path.
                </p>
                <div className="flex items-center gap-2 text-[10px] text-gray-500 font-mono">
                  <span>30k tokens</span>
                  <span>•</span>
                  <span>Max 2 repairs</span>
                </div>
              </div>

              {/* Medium Card */}
              <div
                onClick={() => handleSelectComplexity('medium')}
                className={`p-3.5 rounded-xl border cursor-pointer transition-all relative ${
                  complexity === 'medium'
                    ? 'bg-indigo-950/40 border-indigo-500/80 shadow-md shadow-indigo-950/30 ring-1 ring-indigo-500/50'
                    : 'bg-gray-950/60 border-gray-800 hover:border-gray-700 hover:bg-gray-900/50'
                }`}
              >
                {estimate?.recommended_complexity === 'medium' && (
                  <span className="absolute -top-2.5 right-3 px-2 py-0.5 rounded-full bg-indigo-900 border border-indigo-600 text-[9px] font-bold text-indigo-300 uppercase tracking-wide shadow">
                    AI Suggested
                  </span>
                )}
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-xs font-bold text-indigo-400 uppercase tracking-wider flex items-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-indigo-500" />
                    Medium
                  </span>
                  <span className="text-xs font-mono font-semibold text-gray-200 flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5 text-indigo-400" />
                    {estimate?.estimates?.medium?.time_estimate ?? '~3–4 min'}
                  </span>
                </div>
                <p className="text-[11px] text-gray-400 leading-snug mb-2">
                  Standard modular architecture, 2 debug iterations. Recommended.
                </p>
                <div className="flex items-center gap-2 text-[10px] text-gray-500 font-mono">
                  <span>60k tokens</span>
                  <span>•</span>
                  <span>Max 2 repairs</span>
                </div>
              </div>

              {/* Hard Card */}
              <div
                onClick={() => handleSelectComplexity('hard')}
                className={`p-3.5 rounded-xl border cursor-pointer transition-all relative ${
                  complexity === 'hard'
                    ? 'bg-rose-950/40 border-rose-500/80 shadow-md shadow-rose-950/30 ring-1 ring-rose-500/50'
                    : 'bg-gray-950/60 border-gray-800 hover:border-gray-700 hover:bg-gray-900/50'
                }`}
              >
                {estimate?.recommended_complexity === 'hard' && (
                  <span className="absolute -top-2.5 right-3 px-2 py-0.5 rounded-full bg-rose-900 border border-rose-600 text-[9px] font-bold text-rose-300 uppercase tracking-wide shadow">
                    AI Suggested
                  </span>
                )}
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-xs font-bold text-rose-400 uppercase tracking-wider flex items-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-rose-500" />
                    Hard
                  </span>
                  <span className="text-xs font-mono font-semibold text-gray-200 flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5 text-rose-400" />
                    {estimate?.estimates?.hard?.time_estimate ?? '~4–5 min'}
                  </span>
                </div>
                <p className="text-[11px] text-gray-400 leading-snug mb-2">
                  Production-grade modular design, edge cases, up to 4 debug iterations.
                </p>
                <div className="flex items-center gap-2 text-[10px] text-gray-500 font-mono">
                  <span>90k tokens</span>
                  <span>•</span>
                  <span>Max 4 repairs</span>
                </div>
              </div>
            </div>
          </div>

          {/* Configuration options */}
          <div className="border-t border-gray-800 pt-5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-300 mb-3">
              Execution Options
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {/* Approval gates switch */}
              <label className="flex items-start gap-3 p-3 rounded-lg bg-gray-950/60 border border-gray-800 cursor-pointer hover:border-gray-700">
                <input
                  type="checkbox"
                  checked={gates}
                  onChange={(e) => setGates(e.target.checked)}
                  className="mt-0.5 rounded border-gray-700 text-indigo-600 focus:ring-indigo-500"
                />
                <div>
                  <span className="text-xs font-medium text-gray-200 block">
                    Human-in-the-Loop Approval Gates
                  </span>
                  <span className="text-[11px] text-gray-400 block">
                    Pause for user review after Requirements and Design stages.
                  </span>
                </div>
              </label>

              {/* Demo mode / Fake LLM switch */}
              <label className="flex items-start gap-3 p-3 rounded-lg bg-gray-950/60 border border-gray-800 cursor-pointer hover:border-gray-700">
                <input
                  type="checkbox"
                  checked={useFake}
                  onChange={(e) => setUseFake(e.target.checked)}
                  className="mt-0.5 rounded border-gray-700 text-indigo-600 focus:ring-indigo-500"
                />
                <div>
                  <span className="text-xs font-medium text-gray-200 block">
                    Demo Mode (Mock LLM)
                  </span>
                  <span className="text-[11px] text-gray-400 block">
                    Instant, deterministic execution with no Gemini API quota needed.
                  </span>
                </div>
              </label>

              {/* Max Debug Iterations */}
              <div className="p-3 rounded-lg bg-gray-950/60 border border-gray-800">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-xs font-medium text-gray-200">
                    Max Debug Iterations
                  </span>
                  <span className="text-xs font-mono text-indigo-400">{maxIterations}</span>
                </div>
                <input
                  type="range"
                  min={1}
                  max={5}
                  value={maxIterations}
                  onChange={(e) => setMaxIterations(Number(e.target.value))}
                  className="w-full h-1.5 bg-gray-800 rounded-lg appearance-none cursor-pointer accent-indigo-500"
                />
                <span className="text-[10px] text-gray-500 block mt-1">
                  Tester ↔ Debugger repair cycle limit.
                </span>
              </div>

              {/* Token Budget */}
              <div className="p-3 rounded-lg bg-gray-950/60 border border-gray-800">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-xs font-medium text-gray-200">
                    Token Budget
                  </span>
                  <span className="text-xs font-mono text-indigo-400">{maxTokens.toLocaleString()}</span>
                </div>
                <input
                  type="range"
                  min={20000}
                  max={500000}
                  step={10000}
                  value={maxTokens}
                  onChange={(e) => setMaxTokens(Number(e.target.value))}
                  className="w-full h-1.5 bg-gray-800 rounded-lg appearance-none cursor-pointer accent-indigo-500"
                />
                <span className="text-[10px] text-gray-500 block mt-1">
                  Enforces run budget guardrail.
                </span>
              </div>

              {/* Output / Export Location */}
              <div className="sm:col-span-2 p-3 rounded-lg bg-gray-950/60 border border-gray-800 space-y-2.5">
                <label className="flex items-start gap-3 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={autoExport}
                    onChange={(e) => setAutoExport(e.target.checked)}
                    className="mt-0.5 rounded border-gray-700 text-indigo-600 focus:ring-indigo-500"
                  />
                  <div className="flex-1">
                    <span className="text-xs font-medium text-gray-200 flex items-center gap-1.5">
                      <FolderOutput className="w-3.5 h-3.5 text-cyan-400" />
                      Export App to Specified Folder
                    </span>
                    <span className="text-[11px] text-gray-400 block">
                      Copies src/, docs/, tests/, README and generates a double-clickable launch.bat once finished.
                    </span>
                  </div>
                </label>

                {autoExport && (
                  <div className="pl-6">
                    <input
                      type="text"
                      value={outputDir}
                      onChange={(e) => setOutputDir(e.target.value)}
                      placeholder="e.g. C:\Users\SHIVANESH\Desktop\shadowx-apps"
                      className="w-full px-3 py-1.5 rounded-md bg-gray-900 border border-gray-700 text-xs font-mono text-gray-100 placeholder-gray-600 focus:outline-none focus:ring-2 focus:ring-cyan-500/50 focus:border-cyan-500"
                    />
                  </div>
                )}
              </div>
            </div>
          </div>

          {error && (
            <div className="p-3 rounded-lg bg-rose-950/60 border border-rose-700/50 text-rose-300 text-xs">
              {error}
            </div>
          )}

          {/* Submit button */}
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={!idea.trim() || isStarting}
              className={`inline-flex items-center gap-2 px-6 py-2.5 rounded-lg text-sm font-semibold transition-all shadow-lg ${
                !idea.trim() || isStarting
                  ? 'bg-gray-800 text-gray-500 cursor-not-allowed shadow-none'
                  : 'bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 text-white shadow-indigo-600/20 hover:shadow-indigo-600/40 cursor-pointer'
              }`}
            >
              {isStarting ? (
                <>
                  <RefreshCw className="w-4 h-4 animate-spin" />
                  Starting Factory Run...
                </>
              ) : (
                <>
                  <Rocket className="w-4 h-4" />
                  Start Factory Run
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
