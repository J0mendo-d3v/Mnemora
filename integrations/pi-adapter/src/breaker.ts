import { systemClock, type Clock } from './time';

export type BreakerState = 'closed' | 'open' | 'half-open';

export interface CircuitBreakerOptions {
  readonly failureThreshold: number;
  readonly cooldownMs: number;
  readonly clock?: Clock;
}

export interface BreakerSnapshot {
  readonly state: BreakerState;
  readonly failures: number;
}

export class CircuitBreaker {
  private state: BreakerState = 'closed';
  private failures = 0;
  private openedAt = 0;
  private halfOpenProbeInFlight = false;
  private readonly failureThreshold: number;
  private readonly cooldownMs: number;
  private readonly clock: Clock;

  constructor(options: CircuitBreakerOptions) {
    if (!Number.isInteger(options.failureThreshold) || options.failureThreshold < 1) {
      throw new RangeError('failureThreshold must be a positive integer');
    }
    if (!Number.isFinite(options.cooldownMs) || options.cooldownMs < 0) {
      throw new RangeError('cooldownMs must be non-negative');
    }
    this.failureThreshold = options.failureThreshold;
    this.cooldownMs = options.cooldownMs;
    this.clock = options.clock ?? systemClock;
  }

  getState(): BreakerState {
    if (this.state === 'open' && this.clock.now() - this.openedAt >= this.cooldownMs) {
      return 'half-open';
    }
    return this.state;
  }

  allowRequest(): boolean {
    const current = this.getState();
    if (current === 'closed') return true;
    if (current === 'open') return false;
    this.state = 'half-open';
    if (this.halfOpenProbeInFlight) return false;
    this.halfOpenProbeInFlight = true;
    return true;
  }

  recordSuccess(): void {
    this.state = 'closed';
    this.failures = 0;
    this.halfOpenProbeInFlight = false;
  }

  recordFailure(): void {
    const current = this.getState();
    if (current === 'open') return;
    if (current === 'half-open') {
      this.state = 'open';
      this.openedAt = this.clock.now();
      this.halfOpenProbeInFlight = false;
      return;
    }
    this.failures += 1;
    if (this.failures >= this.failureThreshold) {
      this.state = 'open';
      this.openedAt = this.clock.now();
      this.halfOpenProbeInFlight = false;
    }
  }

  snapshot(): BreakerSnapshot {
    return { state: this.getState(), failures: this.failures };
  }
}
