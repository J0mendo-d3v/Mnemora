import { randomUUID } from 'node:crypto';
import { CircuitBreaker, type BreakerState } from './breaker';
import type { Result } from './client';
import type { AdapterConfig } from './config';
import type {
  SpendEntry,
  SpendEntriesRequest,
  SpendEntriesResponse,
  SpendSource,
} from './contracts';
import { BoundedQueue } from './queue';
import { REDACTION_MARKER, redactText } from './redact';
import { systemClock, systemTimer, type Clock, type Timer } from './time';

// Spending ledger reporting (S2, W1b). The adapter tells the backend what it
// spent, never what it said: only sizes, the closed reason code, the source,
// the feature and identifiers leave the process. Reporting is fail-open, so a
// ledger outage can never block or fail a session.

// Documented estimate ratio shared with the backend ledger: characters divided
// by four, rounded up so any non-empty text costs at least one token.
export const SPEND_CHARS_PER_TOKEN = 4;

// Closed reason-code registry, version 1, mirroring the backend list. An entry
// with any other code is refused locally and never sent.
export const SPEND_REASON_CODES = [
  'session_start_index',
  'post_compaction_reshow',
  'first_turn_signal',
  'tool_search',
  'tool_guide',
  'tool_context',
  'curator_draft',
  'explicit_user_request',
] as const;

export type SpendReasonCode = (typeof SPEND_REASON_CODES)[number];

export const SPEND_SOURCES: readonly SpendSource[] = [
  'injection',
  'tool_result',
  'curator_model',
  'consultant',
];

export const MAX_SPEND_BATCH_ENTRIES = 50;
// The backend refuses a spend batch body above 64 KiB; every entry field is
// bounded, so the worst case of a full batch stays inside this budget.
export const MAX_SPEND_BATCH_BYTES = 64 * 1024;
export const MAX_SPEND_CHARACTERS = 10_000_000;
export const MAX_SPEND_ACTUAL_TOKENS = 10_000_000;

const SCOPE_ID_PATTERN = /^[A-Za-z0-9._:-]{1,128}$/;
const FEATURE_PATTERN = /^[A-Za-z0-9._:-]{1,64}$/;

// Why a drain pass stopped, so a joined flush knows whether to keep draining.
type DrainStop = 'empty' | 'deadline' | 'unavailable' | 'breaker';

export interface SpendReport {
  readonly source: SpendSource;
  readonly feature: string;
  readonly reasonCode: SpendReasonCode;
  readonly characters: number;
  readonly sessionId: string | null;
  readonly actualTokens?: number | null;
  readonly used?: boolean | null;
}

export interface SpendRecorder {
  report(entry: SpendReport): boolean;
}

export interface SpendReporterSnapshot {
  readonly queued: number;
  readonly inflight: number;
  readonly sent: number;
  readonly dropped: number;
  readonly failures: number;
  readonly breakerState: BreakerState;
  readonly lastError: string | null;
}

export interface SpendSender {
  postSpend(batch: SpendEntriesRequest): Promise<Result<SpendEntriesResponse>>;
}

export interface SpendReporterOptions {
  readonly config: AdapterConfig;
  readonly client: SpendSender;
  readonly clock?: Clock;
  readonly timer?: Timer;
  readonly breaker?: CircuitBreaker;
  readonly queueSize?: number;
  // Test seam for deterministic entry ids; production uses random UUIDs.
  readonly newEntryId?: () => string;
}

export function estimateSpendTokens(characters: number): number {
  if (!Number.isFinite(characters) || characters <= 0) return 0;
  return Math.ceil(Math.floor(characters) / SPEND_CHARS_PER_TOKEN);
}

function isReasonCode(value: string): value is SpendReasonCode {
  return (SPEND_REASON_CODES as readonly string[]).includes(value);
}

function isSource(value: string): value is SpendSource {
  return (SPEND_SOURCES as readonly string[]).includes(value);
}

function boundedCharacters(value: number): number | null {
  if (!Number.isFinite(value)) return null;
  const floored = Math.floor(value);
  if (floored < 0) return null;
  return Math.min(MAX_SPEND_CHARACTERS, floored);
}

function boundedActualTokens(value: number | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  if (!Number.isFinite(value)) return null;
  const floored = Math.floor(value);
  if (floored < 0) return null;
  return Math.min(MAX_SPEND_ACTUAL_TOKENS, floored);
}

export class SpendReporter implements SpendRecorder {
  private readonly config: AdapterConfig;
  private readonly client: SpendSender;
  private readonly clock: Clock;
  private readonly timer: Timer;
  private readonly breaker: CircuitBreaker;
  private readonly newEntryId: () => string;
  private readonly queue: BoundedQueue<SpendEntry>;
  private inflight: SpendEntry[] | null = null;
  private activeDrain: Promise<DrainStop> | null = null;
  private scheduled = false;
  private sent = 0;
  private dropped = 0;
  private failures = 0;
  private lastError: string | null = null;

  constructor(options: SpendReporterOptions) {
    this.config = options.config;
    this.client = options.client;
    this.clock = options.clock ?? systemClock;
    this.timer = options.timer ?? systemTimer;
    this.breaker =
      options.breaker ??
      new CircuitBreaker({ failureThreshold: 3, cooldownMs: 10_000, clock: this.clock });
    this.newEntryId = options.newEntryId ?? (() => randomUUID());
    const capacity = options.queueSize ?? options.config.limits.queueSize;
    this.queue = new BoundedQueue<SpendEntry>(
      Number.isInteger(capacity) && capacity > 0 ? capacity : 50,
    );
  }

  // Accepts one spend record. Returns false when the entry cannot be reported
  // (adapter off, invalid metadata, unknown reason code) without throwing and
  // without contacting the backend.
  report(entry: SpendReport): boolean {
    try {
      if (!(this.config.mode === 'observer' && this.config.canSend)) return false;
      if (!isReasonCode(entry.reasonCode)) return false;
      if (!isSource(entry.source)) return false;
      if (!FEATURE_PATTERN.test(entry.feature)) return false;
      const sessionId = entry.sessionId;
      if (sessionId === null || !SCOPE_ID_PATTERN.test(sessionId)) return false;
      const characters = boundedCharacters(entry.characters);
      if (characters === null) return false;
      const actualTokens = boundedActualTokens(entry.actualTokens);
      let entryId: string;
      try {
        entryId = this.newEntryId();
      } catch {
        return false;
      }
      if (entryId === '' || entryId.length > 128) return false;
      const record: SpendEntry = {
        entry_id: entryId,
        session_id: sessionId,
        source: entry.source,
        feature: entry.feature,
        reason_code: entry.reasonCode,
        characters,
        created_at: new Date(this.clock.now()).toISOString(),
        ...(actualTokens === null ? {} : { actual_tokens: actualTokens }),
        ...(typeof entry.used === 'boolean' ? { used: entry.used } : {}),
      };
      const evicted = this.queue.enqueue(record);
      if (evicted > 0) this.dropped += evicted;
      this.schedule();
      return true;
    } catch {
      // A ledger failure must never disturb a hook or a command.
      return false;
    }
  }

  snapshot(): SpendReporterSnapshot {
    return {
      queued: this.queue.size,
      inflight: this.inflight?.length ?? 0,
      sent: this.sent,
      dropped: this.dropped,
      failures: this.failures,
      breakerState: this.breaker.getState(),
      lastError: this.lastError,
    };
  }

  // Bounded drain: used by the periodic flush and at shutdown. Never throws.
  // A flush owns its deadline: it keeps draining until every queued entry is
  // sent or retained, a retryable failure stops the drain, or its own deadline
  // expires, even when it starts by joining a drain bounded by a shorter one.
  async flush(deadlineMs: number): Promise<void> {
    const deadlineAt = this.clock.now() + Math.max(0, deadlineMs);
    for (;;) {
      if (this.clock.now() >= deadlineAt) return;
      if (!this.hasPending()) return;
      const active = this.activeDrain;
      if (active === null) {
        // Nothing is draining: this flush drains on its own deadline.
        await this.settleWithinDeadline(this.startDrain(deadlineAt), deadlineAt);
        return;
      }
      const stop = await this.settleWithinDeadline(active, deadlineAt);
      // Our own deadline expired, or the joined drain stopped on a retryable
      // failure (its batch is kept for a later retry) or on an open breaker.
      if (stop === null || stop === 'unavailable' || stop === 'breaker') return;
      // The joined drain ended on its own (its shorter deadline or an empty
      // queue): loop to re-check, draining entries added mid-drain.
    }
  }

  private hasPending(): boolean {
    return this.inflight !== null || this.queue.size > 0;
  }

  private schedule(): void {
    if (this.activeDrain !== null || this.scheduled) return;
    // Defer to a microtask so synchronous reports in one turn join the same
    // bounded batch, and a ledger call never runs inside a hook synchronously.
    this.scheduled = true;
    void Promise.resolve().then(() => {
      this.scheduled = false;
      if (this.activeDrain !== null) return;
      const deadlineAt = this.clock.now() + this.config.limits.requestTimeoutMs;
      void this.startDrain(deadlineAt).catch(() => undefined);
    });
  }

  private startDrain(deadlineAt: number): Promise<DrainStop> {
    const promise = this.drain(deadlineAt).finally(() => {
      if (this.activeDrain === promise) this.activeDrain = null;
    });
    this.activeDrain = promise;
    return promise;
  }

  private async drain(deadlineAt: number): Promise<DrainStop> {
    try {
      for (;;) {
        if (this.clock.now() >= deadlineAt) return 'deadline';
        if (this.inflight === null) {
          const batch = this.queue.take(MAX_SPEND_BATCH_ENTRIES);
          if (batch.length === 0) return 'empty';
          this.inflight = batch;
        }
        if (!this.breaker.allowRequest()) return 'breaker';
        const batch = this.inflight;
        const result = await this.attempt(batch);
        if (result === null) return 'deadline';
        if (result.ok) {
          this.sent += batch.length;
          this.inflight = null;
          continue;
        }
        if (result.error.kind === 'unavailable') {
          this.failures += 1;
          this.lastError = this.sanitizeReason(`${result.error.kind}: ${result.error.message}`);
          // Entries stay in flight for a later retry with the same entry ids,
          // so the backend treats a resend as a duplicate and never double counts.
          return 'unavailable';
        }
        this.failures += 1;
        this.dropped += batch.length;
        this.lastError = this.sanitizeReason(`${result.error.kind}: ${result.error.message}`);
        this.inflight = null;
      }
    } catch {
      this.lastError = 'unexpected spend reporter error';
      return 'deadline';
    }
  }

  // Every attempt releases the breaker probe on all exit paths, mirroring the
  // capture sender: success closes it, unavailable opens it, and an abandoned
  // probe is released so a later drain can probe again.
  private async attempt(
    entries: readonly SpendEntry[],
  ): Promise<Result<SpendEntriesResponse> | null> {
    let recorded = false;
    try {
      const result = await this.safePost(entries);
      if (result.ok) {
        this.breaker.recordSuccess();
      } else if (result.error.kind === 'unavailable') {
        this.breaker.recordFailure();
      } else {
        this.breaker.recordSuccess();
      }
      recorded = true;
      return result;
    } catch {
      return null;
    } finally {
      if (!recorded) this.breaker.releaseProbe();
    }
  }

  private async safePost(entries: readonly SpendEntry[]): Promise<Result<SpendEntriesResponse>> {
    try {
      return await this.client.postSpend({
        project_id: this.config.projectId,
        entries,
      });
    } catch {
      return {
        ok: false,
        error: {
          kind: 'unavailable',
          message: 'network error',
          status: null,
          retryAfterMs: null,
        },
      };
    }
  }

  private async settleWithinDeadline(
    promise: Promise<DrainStop>,
    deadlineAt: number,
  ): Promise<DrainStop | null> {
    const remaining = deadlineAt - this.clock.now();
    if (remaining <= 0) return null;
    let timerStarted = false;
    let handle: unknown;
    const timeout = new Promise<null>((resolve) => {
      handle = this.timer.setTimeout(() => resolve(null), remaining);
      timerStarted = true;
    });
    try {
      return await Promise.race([promise, timeout]);
    } catch {
      // Fail open: a ledger flush never surfaces an error.
      return null;
    } finally {
      if (timerStarted) this.timer.clearTimeout(handle);
    }
  }

  private sanitizeReason(reason: string): string {
    let text = reason;
    if (this.config.token !== null) text = text.split(this.config.token).join(REDACTION_MARKER);
    text = redactText(text).text;
    text = text
      .replace(/[\x00-\x1f\x7f]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (text.length > 200) text = text.slice(0, 200).trimEnd();
    return text === '' ? 'error' : text;
  }
}
