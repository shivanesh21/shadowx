/**
 * format.ts — one place for the number and date formatting the UI shows.
 *
 * The event stream used to print raw floats ("1066.6613000066718ms"), which
 * reads as debug output. Everything user-facing goes through here instead.
 */

/** Seconds -> "43s", "1m 02s", "12m", "—" when unknown. */
export function fmtDuration(seconds?: number | null): string {
  if (seconds === undefined || seconds === null || Number.isNaN(seconds)) return '—';
  if (seconds < 1) return '<1s';
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  if (m < 60) return `${m}m ${String(s).padStart(2, '0')}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${String(m % 60).padStart(2, '0')}m`;
}

/** Latency in milliseconds -> "820ms", "1.07s". */
export function fmtMs(ms?: number | null): string {
  if (ms === undefined || ms === null || Number.isNaN(ms)) return '—';
  if (ms < 1) return '<1ms';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

/** 124818 -> "124.8k", 999 -> "999". */
export function fmtCompact(n?: number | null): string {
  if (n === undefined || n === null || Number.isNaN(n)) return '—';
  if (Math.abs(n) < 1000) return `${n}`;
  if (Math.abs(n) < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 2 : 1)}k`;
  return `${(n / 1_000_000).toFixed(1)}M`;
}

/** Exact counts keep their separators: 124,818. */
export function fmtCount(n?: number | null): string {
  if (n === undefined || n === null || Number.isNaN(n)) return '—';
  return n.toLocaleString();
}

/** 0.011236 -> "$0.0112"; tiny amounts never render as "$0.0000". */
export function fmtCost(usd?: number | null): string {
  if (usd === undefined || usd === null || Number.isNaN(usd)) return '—';
  if (usd === 0) return '$0';
  if (usd < 0.0001) return '<$0.0001';
  return `$${usd.toFixed(4)}`;
}

/** Unix seconds -> "6 Dec, 13:26". */
export function fmtDateTime(ts?: number | null): string {
  if (!ts) return '—';
  return new Date(ts * 1000).toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** Unix seconds -> "13:26:45". */
export function fmtClock(ts?: number | null): string {
  if (!ts) return '';
  return new Date(ts * 1000).toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

/** Turn STAGE names and statuses into sentence case for headings. */
export function titleCase(value?: string | null): string {
  if (!value) return '';
  return value
    .toLowerCase()
    .split(/[\s_]+/)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}
