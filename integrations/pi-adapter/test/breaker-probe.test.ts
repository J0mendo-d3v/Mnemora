import { describe, expect, it } from 'vitest';
import { CircuitBreaker } from '../src/breaker';

class StepClock {
  private current = 0;
  now(): number {
    return this.current;
  }
  advance(ms: number): void {
    this.current += ms;
  }
}

function openBreaker(clock: StepClock, probeTimeoutMs = 40): CircuitBreaker {
  const breaker = new CircuitBreaker({
    failureThreshold: 1,
    cooldownMs: 100,
    probeTimeoutMs,
    clock,
  });
  breaker.recordFailure();
  clock.advance(100);
  return breaker;
}

describe('CircuitBreaker half-open probe lifecycle', () => {
  it('auto-expires a lost probe back to open with a fresh cooldown', () => {
    const clock = new StepClock();
    const breaker = openBreaker(clock);
    expect(breaker.allowRequest()).toBe(true);

    clock.advance(39);
    expect(breaker.getState()).toBe('half-open');
    expect(breaker.allowRequest()).toBe(false);

    clock.advance(1);
    expect(breaker.getState()).toBe('open');
    expect(breaker.allowRequest()).toBe(false);

    clock.advance(99);
    expect(breaker.allowRequest()).toBe(false);
    clock.advance(1);
    expect(breaker.allowRequest()).toBe(true);
  });

  it('releases an abandoned probe back to open with a fresh cooldown', () => {
    const clock = new StepClock();
    const breaker = openBreaker(clock, 500);
    expect(breaker.allowRequest()).toBe(true);

    breaker.releaseProbe();
    expect(breaker.getState()).toBe('open');
    expect(breaker.allowRequest()).toBe(false);
    clock.advance(99);
    expect(breaker.allowRequest()).toBe(false);
    clock.advance(1);
    expect(breaker.allowRequest()).toBe(true);
    breaker.recordSuccess();
    expect(breaker.getState()).toBe('closed');
  });

  it('ignores releaseProbe while closed or open', () => {
    const clock = new StepClock();
    const breaker = new CircuitBreaker({ failureThreshold: 2, cooldownMs: 100, clock });
    breaker.releaseProbe();
    expect(breaker.getState()).toBe('closed');
    expect(breaker.allowRequest()).toBe(true);
    breaker.releaseProbe();
    expect(breaker.getState()).toBe('closed');
    breaker.recordFailure();
    breaker.recordFailure();
    expect(breaker.getState()).toBe('open');
    breaker.releaseProbe();
    expect(breaker.getState()).toBe('open');
  });

  it('ignores a late result from an expired probe', () => {
    const clock = new StepClock();
    const breaker = openBreaker(clock);
    expect(breaker.allowRequest()).toBe(true);
    clock.advance(40);
    expect(breaker.getState()).toBe('open');

    breaker.recordSuccess();
    expect(breaker.getState()).toBe('open');

    breaker.recordFailure();
    expect(breaker.snapshot()).toEqual({ state: 'open', failures: 1 });

    clock.advance(100);
    expect(breaker.allowRequest()).toBe(true);
    breaker.recordSuccess();
    expect(breaker.getState()).toBe('closed');
    expect(breaker.snapshot()).toEqual({ state: 'closed', failures: 0 });
  });

  it('rejects a non-positive probeTimeoutMs', () => {
    const clock = new StepClock();
    expect(
      () => new CircuitBreaker({ failureThreshold: 1, cooldownMs: 100, probeTimeoutMs: 0, clock }),
    ).toThrow(RangeError);
  });
});
