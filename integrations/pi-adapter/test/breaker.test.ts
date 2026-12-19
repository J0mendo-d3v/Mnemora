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

describe('CircuitBreaker', () => {
  it('opens after consecutive failures and resets on success', () => {
    const clock = new StepClock();
    const breaker = new CircuitBreaker({ failureThreshold: 2, cooldownMs: 100, clock });

    expect(breaker.getState()).toBe('closed');
    expect(breaker.allowRequest()).toBe(true);
    breaker.recordFailure();
    expect(breaker.getState()).toBe('closed');
    breaker.recordSuccess();
    breaker.recordFailure();
    expect(breaker.getState()).toBe('closed');
    breaker.recordFailure();
    expect(breaker.getState()).toBe('open');
    expect(breaker.allowRequest()).toBe(false);
  });

  it('moves to half-open after cooldown and allows one probe', () => {
    const clock = new StepClock();
    const breaker = new CircuitBreaker({ failureThreshold: 1, cooldownMs: 100, clock });
    breaker.recordFailure();
    expect(breaker.getState()).toBe('open');

    clock.advance(99);
    expect(breaker.allowRequest()).toBe(false);
    clock.advance(1);
    expect(breaker.getState()).toBe('half-open');
    expect(breaker.allowRequest()).toBe(true);
    expect(breaker.allowRequest()).toBe(false);
  });

  it('closes on half-open success and reopens on half-open failure', () => {
    const clock = new StepClock();
    const breaker = new CircuitBreaker({ failureThreshold: 1, cooldownMs: 100, clock });
    breaker.recordFailure();
    clock.advance(100);
    expect(breaker.allowRequest()).toBe(true);
    breaker.recordFailure();
    expect(breaker.getState()).toBe('open');
    expect(breaker.allowRequest()).toBe(false);

    clock.advance(100);
    expect(breaker.allowRequest()).toBe(true);
    breaker.recordSuccess();
    expect(breaker.getState()).toBe('closed');
    expect(breaker.snapshot()).toEqual({ state: 'closed', failures: 0 });
    expect(breaker.allowRequest()).toBe(true);
  });
});
