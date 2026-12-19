import { systemClock, type Clock } from './time';

export type BreakerState = 'closed' | 'open' | 'half-open';

export interface CircuitBreakerOptions {
  readonly failureThreshold: number;
  readonly cooldownMs: number;
  readonly probeTimeoutMs?: number;
  readonly clock?: Clock;
}

export interface BreakerSnapshot {
  readonly state: BreakerState;
  readonly failures: number;
}

const DEFAULT_PROBE_TIMEOUT_MS = 10000;

export class CircuitBreaker {
  private state: BreakerState = 'closed';
  private failures = 0;
  private openedAt = 0;
  private halfOpenProbeInFlight = false;
  private probeStartedAt = 0;
  private readonly failureThreshold: number;
  private readonly cooldownMs: number;
  private readonly probeTimeoutMs: number;
  private readonly clock: Clock;

  constructor(options: CircuitBreakerOptions) {
    if (!Number.isInteger(options.failureThreshold) || options.failureThreshold < 1) {
      throw new RangeError('failureThreshold must be a positive integer');
    }
    if (!Number.isFinite(options.cooldownMs) || options.cooldownMs < 0) {
      throw new RangeError('cooldownMs must be non-negative');
    }
    const probeTimeoutMs = options.probeTimeoutMs ?? DEFAULT_PROBE_TIMEOUT_MS;
    if (!Number.isFinite(probeTimeoutMs) || probeTimeoutMs < 1) {
      throw new RangeError('probeTimeoutMs must be a positive number');
    }
    this.failureThreshold = options.failureThreshold;
    this.cooldownMs = options.cooldownMs;
    this.probeTimeoutMs = probeTimeoutMs;
    this.clock = options.clock ?? systemClock;
  }

  getState(): BreakerState {
    this.refresh();
    return this.state;
  }

  allowRequest(): boolean {
    this.refresh();
    if (this.state === 'closed') return true;
    if (this.state === 'open') return false;
    if (this.halfOpenProbeInFlight) return false;
    this.halfOpenProbeInFlight = true;
    this.probeStartedAt = this.clock.now();
    return true;
  }

  recordSuccess(): void {
    this.refresh();
    if (this.state === 'open') return;
    if (this.state === 'half-open' && !this.halfOpenProbeInFlight) return;
    this.state = 'closed';
    this.failures = 0;
    this.halfOpenProbeInFlight = false;
  }

  recordFailure(): void {
    this.refresh();
    if (this.state === 'open') return;
    if (this.state === 'half-open') {
      this.open();
      return;
    }
    this.failures += 1;
    if (this.failures >= this.failureThreshold) this.open();
  }

  releaseProbe(): void {
    this.refresh();
    if (this.state !== 'half-open' || !this.halfOpenProbeInFlight) return;
    this.open();
  }

  snapshot(): BreakerSnapshot {
    return { state: this.getState(), failures: this.failures };
  }

  private open(): void {
    this.state = 'open';
    this.openedAt = this.clock.now();
    this.halfOpenProbeInFlight = false;
  }

  private refresh(): void {
    const now = this.clock.now();
    if (this.state === 'open' && now - this.openedAt >= this.cooldownMs) {
      this.state = 'half-open';
      this.halfOpenProbeInFlight = false;
    } else if (
      this.state === 'half-open' &&
      this.halfOpenProbeInFlight &&
      now - this.probeStartedAt >= this.probeTimeoutMs
    ) {
      this.open();
    }
  }
}
