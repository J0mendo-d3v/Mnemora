import { describe, expect, it } from 'vitest';
import { createFetch, jsonResponse } from './fake-http';
import { makeClient, withHealth } from './client-helpers';
import { FakeTime } from './fake-time';

describe('client retryable status classification', () => {
  it('classifies 429, 408 and 425 as retryable unavailable', async () => {
    for (const status of [429, 408, 425]) {
      const harness = createFetch(
        withHealth(() => jsonResponse({ detail: 'retry later' }, status)),
      );
      const result = await makeClient(harness.fetchImpl).ready();

      expect(result.ok, String(status)).toBe(false);
      if (!result.ok) {
        expect(result.error.kind, String(status)).toBe('unavailable');
        expect(result.error.status, String(status)).toBe(status);
        expect(result.error.retryAfterMs, String(status)).toBeNull();
      }
    }
  });

  it('keeps other 4xx statuses non-retryable', async () => {
    const cases = [
      [400, 'protocol'],
      [404, 'not_found'],
      [409, 'conflict'],
      [413, 'too_large'],
    ] as const;
    for (const [status, kind] of cases) {
      const harness = createFetch(withHealth(() => jsonResponse({ detail: 'no retry' }, status)));
      const result = await makeClient(harness.fetchImpl).ready();

      expect(result.ok, String(status)).toBe(false);
      if (!result.ok) {
        expect(result.error.kind, String(status)).toBe(kind);
        expect(result.error.status, String(status)).toBe(status);
        expect(result.error.retryAfterMs, String(status)).toBeNull();
      }
    }
  });

  it('honors bounded Retry-After seconds on 429', async () => {
    for (const [header, expected] of [
      ['2', 2000],
      ['0', 0],
      ['99999', 30000],
      ['nonsense', null],
    ] as const) {
      const harness = createFetch(
        withHealth(() => jsonResponse({ detail: 'slow down' }, 429, { 'Retry-After': header })),
      );
      const result = await makeClient(harness.fetchImpl).ready();

      expect(result.ok, header).toBe(false);
      if (!result.ok) {
        expect(result.error.kind, header).toBe('unavailable');
        expect(result.error.retryAfterMs, header).toBe(expected);
      }
    }
  });

  it('supports HTTP-date Retry-After on 429 with a fake clock', async () => {
    const time = new FakeTime();
    for (const [header, expected] of [
      [new Date(2000).toUTCString(), 2000],
      [new Date(60000).toUTCString(), 30000],
      [new Date(0).toUTCString(), 0],
    ] as const) {
      const harness = createFetch(
        withHealth(() => jsonResponse({ detail: 'slow down' }, 429, { 'Retry-After': header })),
      );
      const result = await makeClient(harness.fetchImpl, { clock: time }).ready();

      expect(result.ok, header).toBe(false);
      if (!result.ok) {
        expect(result.error.kind, header).toBe('unavailable');
        expect(result.error.retryAfterMs, header).toBe(expected);
      }
    }
  });
});
