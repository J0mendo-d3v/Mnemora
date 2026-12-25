import { backoffDelay, DEFAULT_BACKOFF_OPTIONS, type BackoffOptions } from './backoff';
import { CircuitBreaker, type BreakerState, type CircuitBreakerOptions } from './breaker';
import type { Result } from './client';
import type { AdapterConfig } from './config';
import type { CaptureEvent, CaptureEventsRequest, CaptureEventsResponse } from './contracts';
import type { LossRecorder, LossReason } from './loss-ledger';
import { BoundedQueue } from './queue';
import { REDACTION_MARKER, redactText } from './redact';
import { systemClock, systemTimer, type Clock, type Timer } from './time';

export type FlusherStatus = 'ok' | 'degraded' | 'off';

export interface FlusherSnapshot {
  readonly status: FlusherStatus;
  readonly queued: number;
  readonly inflight: number;
  readonly queueDropped: number;
  readonly batchesSent: number;
  readonly eventsSent: number;
  readonly batchesDropped: number;
  readonly eventsDropped: number;
  readonly retries: number;
  readonly failures: number;
  readonly consecutiveFailures: number;
  readonly lastError: string | null;
  readonly lastDropReason: string | null;
  readonly breakerState: BreakerState;
}

export interface CaptureSender {
  postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>>;
}

export interface FlusherOptions {
  readonly config: AdapterConfig;
  readonly client: CaptureSender;
  readonly clock?: Clock;
  readonly timer?: Timer;
  readonly breaker?: CircuitBreaker;
  readonly breakerOptions?: Omit<CircuitBreakerOptions, 'clock'>;
  readonly backoff?: Partial<BackoffOptions>;
  readonly ledger?: LossRecorder;
}

const DEFAULT_BREAKER = { failureThreshold: 3, cooldownMs: 10000 } as const;

export class Flusher {
  private readonly config: AdapterConfig;
  private readonly client: CaptureSender;
  private readonly clock: Clock;
  private readonly timer: Timer;
  private readonly breaker: CircuitBreaker;
  private readonly backoffOptions: BackoffOptions;
  private readonly ledger: LossRecorder | undefined;
  private readonly queue: BoundedQueue<CaptureEvent>;
  private inflight: CaptureEvent[] | null = null;
  private activeFlush: Promise<FlusherSnapshot> | null = null;
  private closed = false;
  private retryAttempt = 0;
  private batchesSent = 0;
  private eventsSent = 0;
  private batchesDropped = 0;
  private eventsDropped = 0;
  private retries = 0;
  private failures = 0;
  private consecutiveFailures = 0;
  private lastError: string | null = null;
  private lastDropReason: string | null = null;

  constructor(options: FlusherOptions) {
    this.config = options.config;
    this.client = options.client;
    this.clock = options.clock ?? systemClock;
    this.timer = options.timer ?? systemTimer;
    const breakerOptions = options.breakerOptions ?? DEFAULT_BREAKER;
    this.breaker =
      options.breaker ??
      new CircuitBreaker({
        failureThreshold: breakerOptions.failureThreshold,
        cooldownMs: breakerOptions.cooldownMs,
        clock: this.clock,
      });
    this.backoffOptions = {
      baseMs: options.backoff?.baseMs ?? DEFAULT_BACKOFF_OPTIONS.baseMs,
      maxMs: options.backoff?.maxMs ?? DEFAULT_BACKOFF_OPTIONS.maxMs,
      jitterFraction: options.backoff?.jitterFraction ?? DEFAULT_BACKOFF_OPTIONS.jitterFraction,
      random: options.backoff?.random ?? DEFAULT_BACKOFF_OPTIONS.random,
    };
    this.ledger = options.ledger;
    this.queue = new BoundedQueue<CaptureEvent>(options.config.limits.queueSize);
  }

  get status(): FlusherStatus {
    return this.snapshot().status;
  }

  enqueue(event: CaptureEvent): boolean {
    if (!this.config.canSend) {
      this.noteLoss('mode_off');
      return false;
    }
    const evicted = this.queue.enqueue(event);
    if (evicted > 0) this.noteLoss('queue_full', evicted);
    return true;
  }

  // Shutdown entry point: flushes within the deadline, then counts every event
  // still queued or in flight as lost so a capture gap stays visible.
  async close(
    deadlineMs: number = this.config.limits.shutdownDeadlineMs,
  ): Promise<FlusherSnapshot> {
    await this.flush(deadlineMs);
    this.closed = true;
    this.abandon();
    return this.snapshot();
  }

  snapshot(): FlusherSnapshot {
    const breakerState = this.breaker.getState();
    let status: FlusherStatus = 'ok';
    if (!this.config.canSend) {
      status = 'off';
    } else if (breakerState !== 'closed' || this.consecutiveFailures > 0) {
      status = 'degraded';
    }
    return {
      status,
      queued: this.queue.size,
      inflight: this.inflight?.length ?? 0,
      queueDropped: this.queue.dropped,
      batchesSent: this.batchesSent,
      eventsSent: this.eventsSent,
      batchesDropped: this.batchesDropped,
      eventsDropped: this.eventsDropped,
      retries: this.retries,
      failures: this.failures,
      consecutiveFailures: this.consecutiveFailures,
      lastError: this.lastError,
      lastDropReason: this.lastDropReason,
      breakerState,
    };
  }

  async flush(
    deadlineMs: number = this.config.limits.shutdownDeadlineMs,
  ): Promise<FlusherSnapshot> {
    if (!this.config.canSend) return this.snapshot();
    const deadlineAt = this.clock.now() + Math.max(0, deadlineMs);
    const active = this.activeFlush ?? this.startDrain(deadlineAt);
    return this.withDeadline(active, deadlineAt);
  }

  private startDrain(deadlineAt: number): Promise<FlusherSnapshot> {
    const promise = this.drain(deadlineAt).finally(() => {
      if (this.activeFlush === promise) this.activeFlush = null;
    });
    this.activeFlush = promise;
    return promise;
  }

  private async drain(deadlineAt: number): Promise<FlusherSnapshot> {
    try {
      for (;;) {
        if (this.closed) break;
        if (this.clock.now() >= deadlineAt) break;
        if (this.inflight === null) {
          const batch = this.queue.take(this.config.limits.batchSize);
          if (batch.length === 0) break;
          this.inflight = batch;
        }
        if (!this.breaker.allowRequest()) break;
        const batch = this.inflight;
        const result = await this.attempt(batch, deadlineAt);
        if (this.closed) break;
        if (result === null) break;
        if (result.ok) {
          this.batchesSent += 1;
          this.eventsSent += batch.length;
          this.consecutiveFailures = 0;
          this.retryAttempt = 0;
          this.inflight = null;
          continue;
        }
        if (result.error.kind === 'unavailable') {
          this.failures += 1;
          this.consecutiveFailures += 1;
          this.lastError = this.sanitizeReason(`${result.error.kind}: ${result.error.message}`);
          if (this.breaker.getState() === 'open') break;
          const delay = Math.max(
            backoffDelay(this.retryAttempt, this.backoffOptions),
            result.error.retryAfterMs ?? 0,
          );
          this.retryAttempt += 1;
          const remaining = deadlineAt - this.clock.now();
          if (delay >= remaining) break;
          if (delay > 0) {
            this.retries += 1;
            await this.wait(delay);
          }
          continue;
        }
        this.inflight = null;
        this.batchesDropped += 1;
        this.eventsDropped += batch.length;
        this.noteLoss('send_failure', batch.length);
        this.lastDropReason = this.sanitizeReason(`${result.error.kind}: ${result.error.message}`);
        this.retryAttempt = 0;
        this.consecutiveFailures = 0;
      }
    } catch {
      this.lastError = 'unexpected sender error';
    }
    return this.snapshot();
  }

  private abandon(): void {
    const inflight = this.inflight?.length ?? 0;
    this.inflight = null;
    const queued = this.queue.take(this.config.limits.queueSize).length;
    const lost = inflight + queued;
    if (lost === 0) return;
    const reason: LossReason =
      this.breaker.getState() === 'closed' ? 'backend_unreachable' : 'circuit_open';
    this.noteLoss(reason, lost);
    if (inflight > 0) {
      this.batchesDropped += 1;
      this.eventsDropped += inflight;
    }
    this.lastDropReason = reason;
  }

  private noteLoss(reason: LossReason, count = 1): void {
    if (this.ledger === undefined) return;
    try {
      this.ledger.record(reason, count);
    } catch {
      // A ledger failure must never block or fail capture.
    }
  }

  private async attempt(
    batch: readonly CaptureEvent[],
    deadlineAt: number,
  ): Promise<Result<CaptureEventsResponse> | null> {
    let recorded = false;
    try {
      const result = await this.sendWithDeadline(batch, deadlineAt);
      if (result === null) return null;
      if (result.ok) {
        this.breaker.recordSuccess();
      } else if (result.error.kind === 'unavailable') {
        this.breaker.recordFailure();
      } else {
        this.breaker.recordSuccess();
      }
      recorded = true;
      return result;
    } finally {
      if (!recorded) this.breaker.releaseProbe();
    }
  }

  private async sendWithDeadline(
    batch: readonly CaptureEvent[],
    deadlineAt: number,
  ): Promise<Result<CaptureEventsResponse> | null> {
    const remaining = deadlineAt - this.clock.now();
    if (remaining <= 0) return null;
    const sendPromise = this.safePost(batch);
    let timerStarted = false;
    let timerHandle: unknown;
    const timeout = new Promise<null>((resolve) => {
      timerHandle = this.timer.setTimeout(() => resolve(null), remaining);
      timerStarted = true;
    });
    try {
      return await Promise.race([sendPromise, timeout]);
    } finally {
      if (timerStarted) this.timer.clearTimeout(timerHandle);
    }
  }

  private async safePost(batch: readonly CaptureEvent[]): Promise<Result<CaptureEventsResponse>> {
    try {
      return await this.client.postCaptureEvents({
        project_id: this.config.projectId,
        events: batch,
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

  private wait(ms: number): Promise<void> {
    return new Promise<void>((resolve) => {
      this.timer.setTimeout(resolve, ms);
    });
  }

  private async withDeadline(
    promise: Promise<FlusherSnapshot>,
    deadlineAt: number,
  ): Promise<FlusherSnapshot> {
    const remaining = deadlineAt - this.clock.now();
    if (remaining <= 0) return this.snapshot();
    let timerStarted = false;
    let timerHandle: unknown;
    const timeout = new Promise<FlusherSnapshot>((resolve) => {
      timerHandle = this.timer.setTimeout(() => resolve(this.snapshot()), remaining);
      timerStarted = true;
    });
    try {
      return await Promise.race([promise, timeout]);
    } finally {
      if (timerStarted) this.timer.clearTimeout(timerHandle);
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
