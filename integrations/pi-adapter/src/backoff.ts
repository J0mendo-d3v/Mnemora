export interface BackoffOptions {
  readonly baseMs: number;
  readonly maxMs: number;
  readonly jitterFraction: number;
  readonly random: () => number;
}

export const DEFAULT_BACKOFF_OPTIONS: BackoffOptions = Object.freeze({
  baseMs: 250,
  maxMs: 10000,
  jitterFraction: 0.2,
  random: Math.random,
});

function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

export function backoffDelay(attempt: number, options: Partial<BackoffOptions> = {}): number {
  const baseMs = clamp(
    options.baseMs ?? DEFAULT_BACKOFF_OPTIONS.baseMs,
    0,
    Number.MAX_SAFE_INTEGER,
  );
  const maxMs = clamp(options.maxMs ?? DEFAULT_BACKOFF_OPTIONS.maxMs, 0, Number.MAX_SAFE_INTEGER);
  const jitterFraction = clamp(
    options.jitterFraction ?? DEFAULT_BACKOFF_OPTIONS.jitterFraction,
    0,
    1,
  );
  const random = options.random ?? DEFAULT_BACKOFF_OPTIONS.random;
  const exponent = Math.max(0, Math.floor(Number.isFinite(attempt) ? attempt : 0));
  const raw = Math.min(maxMs, baseMs * 2 ** exponent);
  const randomValue = clamp(random(), 0, 1);
  return clamp(Math.floor(raw * (1 - jitterFraction * randomValue)), 0, maxMs);
}
