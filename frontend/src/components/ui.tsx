/**
 * ui.tsx — the small set of primitives every screen shares.
 *
 * Panels, page headers, empty states and skeletons all live here so the five
 * screens cannot drift into five slightly different looks.
 */

import React from 'react';
import { AlertTriangle, Inbox, Loader2 } from 'lucide-react';
import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

// ---------------------------------------------------------------------------
// Layout
// ---------------------------------------------------------------------------

/** A bordered surface. Use sparingly: not every block needs to be a card. */
export const Panel: React.FC<{
  className?: string;
  children: React.ReactNode;
  padded?: boolean;
}> = ({ className, children, padded = true }) => (
  <section
    className={cn(
      'surface rounded-xl shadow-panel',
      padded && 'p-5',
      className
    )}
  >
    {children}
  </section>
);

/** Title row used at the top of every screen: heading left, actions right. */
export const PageHeader: React.FC<{
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}> = ({ title, description, actions, className }) => (
  <div
    className={cn(
      'flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between',
      'pb-5 mb-6 border-b border-gray-800/70',
      className
    )}
  >
    <div className="min-w-0">
      <h1 className="text-xl font-semibold tracking-tight text-white">{title}</h1>
      {description && (
        <p className="mt-1 text-sm text-gray-400 max-w-2xl">{description}</p>
      )}
    </div>
    {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
  </div>
);

/** Small caps section label. Used for grouping, not decoration. */
export const SectionLabel: React.FC<{ children: React.ReactNode; className?: string }> = ({
  children,
  className,
}) => (
  <p className={cn('text-[11px] font-medium uppercase tracking-[0.08em] text-gray-500', className)}>
    {children}
  </p>
);

// ---------------------------------------------------------------------------
// States
// ---------------------------------------------------------------------------

export const Skeleton: React.FC<{ className?: string }> = ({ className }) => (
  <div
    className={cn(
      'rounded-lg bg-gradient-to-r from-gray-900 via-gray-800/80 to-gray-900',
      'bg-[length:400px_100%] animate-shimmer',
      className
    )}
  />
);

export const EmptyState: React.FC<{
  icon?: React.ElementType;
  title: string;
  description?: string;
  action?: React.ReactNode;
  className?: string;
}> = ({ icon: Icon = Inbox, title, description, action, className }) => (
  <div
    className={cn(
      'flex flex-col items-center justify-center text-center px-6 py-14',
      'rounded-xl border border-dashed border-gray-800 bg-gray-900/20',
      className
    )}
  >
    <div className="mb-4 flex h-11 w-11 items-center justify-center rounded-xl border border-gray-800 bg-gray-900 text-gray-500">
      <Icon className="h-5 w-5" />
    </div>
    <p className="text-sm font-medium text-gray-200">{title}</p>
    {description && <p className="mt-1 max-w-sm text-xs text-gray-500">{description}</p>}
    {action && <div className="mt-5">{action}</div>}
  </div>
);

export const ErrorBanner: React.FC<{
  title?: string;
  children: React.ReactNode;
  action?: React.ReactNode;
}> = ({ title = 'Something went wrong', children, action }) => (
  <div className="flex items-start gap-3 rounded-xl border border-rose-900/70 bg-rose-950/30 p-4">
    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
    <div className="min-w-0 flex-1">
      <p className="text-sm font-medium text-rose-200">{title}</p>
      <p className="mt-0.5 break-words text-xs text-rose-300/80">{children}</p>
    </div>
    {action}
  </div>
);

export const Spinner: React.FC<{ className?: string; label?: string }> = ({
  className,
  label,
}) => (
  <div className={cn('flex items-center gap-2 text-xs text-gray-500', className)}>
    <Loader2 className="h-3.5 w-3.5 animate-spin" />
    {label && <span>{label}</span>}
  </div>
);

// ---------------------------------------------------------------------------
// Status
// ---------------------------------------------------------------------------

export type RunStatus = 'running' | 'done' | 'failed' | 'cancelled' | 'pending';

const STATUS: Record<RunStatus, { label: string; dot: string; text: string; ring: string }> = {
  running: {
    label: 'Running',
    dot: 'bg-indigo-400 animate-pulse-fast',
    text: 'text-indigo-300',
    ring: 'border-indigo-800/70 bg-indigo-950/40',
  },
  done: {
    label: 'Completed',
    dot: 'bg-emerald-400',
    text: 'text-emerald-300',
    ring: 'border-emerald-800/70 bg-emerald-950/30',
  },
  failed: {
    label: 'Failed',
    dot: 'bg-rose-400',
    text: 'text-rose-300',
    ring: 'border-rose-800/70 bg-rose-950/30',
  },
  cancelled: {
    label: 'Cancelled',
    dot: 'bg-amber-400',
    text: 'text-amber-300',
    ring: 'border-amber-800/70 bg-amber-950/30',
  },
  pending: {
    label: 'Pending',
    dot: 'bg-gray-500',
    text: 'text-gray-300',
    ring: 'border-gray-700 bg-gray-900',
  },
};

export const StatusPill: React.FC<{ status?: string; className?: string; compact?: boolean }> = ({
  status,
  className,
  compact = false,
}) => {
  const key = String(status ?? 'pending').toLowerCase();
  const normalized = key === 'success' || key === 'completed' ? 'done' : key;
  const meta = STATUS[(normalized as RunStatus) ?? 'pending'] ?? STATUS.pending;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border font-medium',
        compact ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs',
        meta.ring,
        meta.text,
        className
      )}
    >
      <span className={cn('h-1.5 w-1.5 rounded-full', meta.dot)} />
      {meta.label}
    </span>
  );
};

// ---------------------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------------------

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';

const BUTTON: Record<ButtonVariant, string> = {
  primary:
    'bg-indigo-600 text-white hover:bg-indigo-500 border border-indigo-500/60 shadow-sm shadow-indigo-950/40',
  secondary:
    'bg-gray-800/80 text-gray-200 hover:bg-gray-800 border border-gray-700/80',
  ghost: 'text-gray-400 hover:text-white hover:bg-gray-800/70 border border-transparent',
  danger:
    'bg-rose-950/50 text-rose-300 hover:bg-rose-900/50 border border-rose-800/70',
};

export const Button: React.FC<
  React.ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: ButtonVariant;
    size?: 'sm' | 'md';
  }
> = ({ variant = 'secondary', size = 'sm', className, children, ...props }) => (
  <button
    {...props}
    className={cn(
      'inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors',
      'disabled:cursor-not-allowed disabled:opacity-40',
      size === 'sm' ? 'px-3 py-1.5 text-xs' : 'px-4 py-2 text-sm',
      BUTTON[variant],
      className
    )}
  >
    {children}
  </button>
);
