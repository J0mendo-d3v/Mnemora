import { describe, expect, it } from 'vitest';
import { backoffDelay } from '../src/backoff';

describe('backoffDelay', () => {
  it('grows exponentially and stays bounded', () => {
    const options = {
      baseMs: 100,
      maxMs: 1000,
      jitterFraction: 0,
      random: () => 0,
    };
    expect(backoffDelay(0, options)).toBe(100);
    expect(backoffDelay(1, options)).toBe(200);
    expect(backoffDelay(2, options)).toBe(400);
    expect(backoffDelay(3, options)).toBe(800);
    expect(backoffDelay(4, options)).toBe(1000);
    expect(backoffDelay(100, options)).toBe(1000);
    expect(backoffDelay(-5, options)).toBe(100);
  });

  it('applies deterministic injected jitter', () => {
    const options = {
      baseMs: 100,
      maxMs: 1000,
      jitterFraction: 0.5,
      random: () => 0.5,
    };
    expect(backoffDelay(0, options)).toBe(75);
    expect(backoffDelay(1, options)).toBe(150);
    expect(backoffDelay(4, options)).toBe(750);

    const upper = { baseMs: 100, maxMs: 1000, jitterFraction: 0.5, random: () => 0 };
    expect(backoffDelay(2, upper)).toBe(400);
  });

  it('clamps invalid attempt and jitter ranges', () => {
    const low = { baseMs: 50, maxMs: 200, jitterFraction: 1, random: () => -5 };
    expect(backoffDelay(10, low)).toBe(200);
    const high = { baseMs: 50, maxMs: 200, jitterFraction: 1, random: () => 5 };
    expect(backoffDelay(10, high)).toBe(0);
  });
});
