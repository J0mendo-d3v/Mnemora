import { describe, expect, it } from 'vitest';
import { createFetch, jsonResponse } from './fake-http';
import { endpointRequests, makeClient, withHealth } from './client-helpers';

const token = ['error', 'header', 'test', 'key'].join('-').padEnd(24, 'z');

describe('client error mapping', () => {
  it('maps HTTP statuses to typed error kinds', async () => {
    const cases = [
      [401, 'unauthorized'],
      [403, 'forbidden'],
      [404, 'not_found'],
      [409, 'conflict'],
      [413, 'too_large'],
      [422, 'invalid'],
      [500, 'unavailable'],
      [503, 'unavailable'],
      [418, 'protocol'],
    ] as const;
    for (const [status, kind] of cases) {
      const harness = createFetch(
        withHealth(() => jsonResponse({ detail: 'server detail' }, status)),
      );
      const client = makeClient(harness.fetchImpl);
      const result = await client.ready();
      expect(result.ok, String(status)).toBe(false);
      if (!result.ok) {
        expect(result.error.kind, String(status)).toBe(kind);
        expect(result.error.status).toBe(status);
        expect(result.error.message).not.toContain(token);
      }
    }
  });

  it('honors bounded Retry-After on 503', async () => {
    for (const [header, expected] of [
      ['2', 2000],
      ['99999', 30000],
      ['nonsense', null],
    ] as const) {
      const harness = createFetch(
        withHealth(() => jsonResponse({ detail: 'busy' }, 503, { 'Retry-After': header })),
      );
      const client = makeClient(harness.fetchImpl);
      const result = await client.ready();
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.error.kind).toBe('unavailable');
        expect(result.error.retryAfterMs).toBe(expected);
      }
    }
  });

  it('sanitizes invalid detail and rejects malformed responses', async () => {
    const detailHarness = createFetch(
      withHealth(() => jsonResponse({ detail: 'bad\n field: ' + token }, 422)),
    );
    const detailClient = makeClient(detailHarness.fetchImpl, { token });
    const detailResult = await detailClient.ready();
    expect(detailResult.ok).toBe(false);
    if (!detailResult.ok) {
      expect(detailResult.error.kind).toBe('invalid');
      expect(detailResult.error.message).not.toContain(token);
      expect(detailResult.error.message).toContain('[REDACTED]');
      expect(detailResult.error.message).not.toContain('\n');
    }

    const badJson = createFetch(withHealth(() => new Response('not json', { status: 200 })));
    expect((await makeClient(badJson.fetchImpl).ready()).ok).toBe(false);
    const badJsonResult = await makeClient(badJson.fetchImpl).ready();
    expect(badJsonResult.ok ? null : badJsonResult.error.kind).toBe('protocol');

    const badShape = createFetch(withHealth(() => jsonResponse({ status: 'ready' })));
    const shapeResult = await makeClient(badShape.fetchImpl).ready();
    expect(shapeResult.ok ? null : shapeResult.error.kind).toBe('protocol');
  });

  it('keeps the token only in the Authorization header', async () => {
    const harness = createFetch(withHealth(() => jsonResponse({ detail: 'echo ' + token }, 422)));
    const client = makeClient(harness.fetchImpl, { token });
    const result = await client.memoryIngest({
      project_id: 'proj',
      memory_type: 'PROJECT_MEMORY',
      content: 'note',
      actor: 'developer',
      session_id: 'sess-1',
      harness: 'pi',
      timestamp: '2026-02-03T12:00:05+00:00',
      event_type: 'LEARNED',
      idempotency_key: 'idem-1',
    });
    expect(result.ok).toBe(false);
    const healthRequest = harness.requests.find((entry) => entry.url.pathname === '/health');
    expect(healthRequest?.headers.Authorization).toBeUndefined();
    const request = endpointRequests(harness)[0];
    expect(request?.headers.Authorization).toBe(`Bearer ${token}`);
    for (const [name, value] of Object.entries(request?.headers ?? {})) {
      if (name !== 'Authorization') expect(value).not.toContain(token);
    }
    expect(request?.url.toString()).not.toContain(token);
    expect(request?.body ?? '').not.toContain(token);
    if (!result.ok) expect(result.error.message).not.toContain(token);
    expect(JSON.stringify(result)).not.toContain(token);
  });
});
