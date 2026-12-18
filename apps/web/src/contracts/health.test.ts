import { describe, expect, it } from 'vitest';
import { HealthResponseSchema, parseHealthResponse } from './health';

describe('health response contract', () => {
  it('accepts a valid health payload', () => {
    const payload = { status: 'ok', version: '0.1.0', uptime_seconds: 1.25 };

    expect(HealthResponseSchema.parse(payload)).toEqual(payload);
    expect(parseHealthResponse(payload)).toEqual(payload);
  });

  it('rejects invalid external payloads', () => {
    expect(
      HealthResponseSchema.safeParse({
        status: 'degraded',
        version: '0.1.0',
        uptime_seconds: 1,
      }).success,
    ).toBe(false);
    expect(
      HealthResponseSchema.safeParse({
        status: 'ok',
        version: '0.1.0',
        uptime_seconds: -1,
      }).success,
    ).toBe(false);
    expect(() => parseHealthResponse({ status: 'ok' })).toThrow();
  });
});
