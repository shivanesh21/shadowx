import React from 'react';
import {
  FileText,
  Compass,
  Code2,
  CheckCircle2,
  Bug,
  ShieldCheck,
  BookOpen,
  Loader2,
  Repeat,
  AlertCircle,
  Check,
} from 'lucide-react';
import { StageName, StageStatus } from '../types';

interface PipelineGraphProps {
  currentStage: StageName;
  status: 'pending' | 'running' | 'done' | 'failed' | 'cancelled';
  debugIteration?: number;
  maxIterations?: number;
}

interface StageMeta {
  id: StageName;
  label: string;
  role: string;
  description: string;
  icon: React.ElementType;
}

const STAGES: StageMeta[] = [
  {
    id: 'ANALYSIS',
    label: 'Requirements',
    role: 'Analyst',
    description: 'User stories, acceptance criteria & scope',
    icon: FileText,
  },
  {
    id: 'DESIGN',
    label: 'Architecture',
    role: 'Architect',
    description: 'System design, module specs & Mermaid',
    icon: Compass,
  },
  {
    id: 'CODING',
    label: 'Implementation',
    role: 'Developer',
    description: 'Source code in isolated workspace',
    icon: Code2,
  },
  {
    id: 'TESTING',
    label: 'Verification',
    role: 'Tester',
    description: 'Acceptance tests derived from AC',
    icon: CheckCircle2,
  },
  {
    id: 'DEBUGGING',
    label: 'Root cause fix',
    role: 'Debugger',
    description: 'Minimal surgical fixes to src/',
    icon: Bug,
  },
  {
    id: 'REVIEW',
    label: 'Quality & trace',
    role: 'Reviewer',
    description: 'Security & traceability matrix',
    icon: ShieldCheck,
  },
  {
    id: 'DOCS',
    label: 'Documentation',
    role: 'Documenter',
    description: 'Verified README & changelog',
    icon: BookOpen,
  },
];

const STAGE_ORDER: StageName[] = [
  'ANALYSIS',
  'DESIGN',
  'CODING',
  'TESTING',
  'DEBUGGING',
  'REVIEW',
  'DOCS',
];

export const PipelineGraph: React.FC<PipelineGraphProps> = ({
  currentStage,
  status,
  debugIteration = 0,
  maxIterations,
}) => {
  const getStageStatus = (stageId: StageName): StageStatus => {
    if (status === 'failed' && currentStage === stageId) return 'failed';
    if (status === 'done') return 'done';

    const currentIndex = STAGE_ORDER.indexOf(currentStage);
    const stageIndex = STAGE_ORDER.indexOf(stageId);
    if (stageIndex === -1 || currentIndex === -1) return 'idle';
    if (stageIndex < currentIndex) return 'done';
    if (stageIndex === currentIndex) return status === 'running' ? 'running' : 'idle';
    return 'idle';
  };

  const doneCount = STAGES.filter((s) => getStageStatus(s.id) === 'done').length;

  return (
    <section className="rounded-xl border border-gray-800/80 bg-gray-900/40 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <p className="text-sm font-medium text-white">Pipeline</p>
          <span className="rounded border border-gray-800 bg-gray-950 px-1.5 py-0.5 font-mono text-[10px] text-gray-500">
            {doneCount}/{STAGES.length}
          </span>
        </div>

        {(currentStage === 'TESTING' || currentStage === 'DEBUGGING' || debugIteration > 0) && (
          <div className="flex items-center gap-1.5 rounded-full border border-indigo-900/70 bg-indigo-950/40 px-2.5 py-1 text-[11px] text-indigo-300">
            <Repeat className="h-3 w-3" />
            <span className="font-mono">
              test → debug {debugIteration}
              {maxIterations != null ? `/${maxIterations}` : ''}
            </span>
          </div>
        )}
      </div>

      <div className="mt-5 overflow-x-auto pb-1">
        <div className="flex min-w-[720px] items-start">
          {STAGES.map((stage, idx) => {
            const Icon = stage.icon;
            const stageStatus = getStageStatus(stage.id);
            const isLast = idx === STAGES.length - 1;

            const chip =
              stageStatus === 'running'
                ? 'border-indigo-500 bg-indigo-950/60 text-indigo-300 ring-4 ring-indigo-500/10'
                : stageStatus === 'done'
                ? 'border-emerald-800/70 bg-emerald-950/40 text-emerald-400'
                : stageStatus === 'failed'
                ? 'border-rose-700 bg-rose-950/40 text-rose-300 ring-4 ring-rose-500/10'
                : 'border-gray-800 bg-gray-950 text-gray-600';

            const label =
              stageStatus === 'running'
                ? 'text-white'
                : stageStatus === 'done'
                ? 'text-gray-300'
                : stageStatus === 'failed'
                ? 'text-rose-200'
                : 'text-gray-500';

            return (
              <React.Fragment key={stage.id}>
                <div
                  className="flex min-w-0 flex-1 flex-col items-center px-1 text-center"
                  title={stage.description}
                >
                  <div
                    className={`relative flex h-9 w-9 items-center justify-center rounded-lg border transition-colors ${chip}`}
                  >
                    {stageStatus === 'running' ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <Icon className="h-4 w-4" />
                    )}
                    {stageStatus === 'done' && (
                      <span className="absolute -right-1.5 -top-1.5 flex h-3.5 w-3.5 items-center justify-center rounded-full border border-emerald-700 bg-emerald-950 text-emerald-400">
                        <Check className="h-2 w-2" />
                      </span>
                    )}
                    {stageStatus === 'failed' && (
                      <AlertCircle className="absolute -right-2 -top-1.5 h-3.5 w-3.5 text-rose-400" />
                    )}
                  </div>

                  <p className={`mt-2 max-w-full truncate text-[11px] font-medium ${label}`}>
                    {stage.label}
                  </p>
                  <p className="mt-0.5 max-w-full truncate text-[10px] text-gray-600">
                    {stage.role}
                  </p>
                </div>

                {!isLast && (
                  <div className="mt-[18px] flex w-7 shrink-0 items-center">
                    <span
                      className={`h-px w-full ${
                        stageStatus === 'done' ? 'bg-emerald-800/80' : 'bg-gray-800'
                      }`}
                    />
                  </div>
                )}
              </React.Fragment>
            );
          })}
        </div>
      </div>
    </section>
  );
};
