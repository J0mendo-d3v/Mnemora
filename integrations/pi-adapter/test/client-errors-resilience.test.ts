import { describe, expect, it } from 'vitest';
import { FakeTime } from './fake-time';
import { createFetch, jsonResponse } from './fake-http';
import { endpointRequests, makeClient, withHealth } from './client-helpers';
import { sampleReady } from './samples';

describe('client resilience limits', () => {
  it('times out a slow request through the abort controller', async () => {
    const time = new FakeTime();
    let aborted = false;
    const harness = createFetch(
      withHealth(
        (request) =>
          new Promise<Response>((_resolve, reject) => {
            request.signal?.addEventListener('abort', () => {
              aborted = true;
              const error = new Error('aborted');
              error.name = 'AbortError';
              reject(error);
            });
          }),
      ),
    );
    const client = makeClient(harness.fetchImpl, {
      requestTimeoutMs: 200,
      clock: time,
      timer: time,
    });

    const pending = client.ready();
    await time.flush();
    expect(aborted).toBe(false);
    await time.advance(200);
    const result = await pending;

    expect(aborted).toBe(true);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error.kind).toBe('unavailable');
      expect(result.error.message).toBe('request timed out');
      expect(result.error.status).toBeNull();
    }
  });

  it('reports aborted and skips fetch when the caller signal is already aborted', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleReady)));
    const client = makeClient(harness.fetchImpl);
    const controller = new AbortController();
    controller.abort();

    const result = await client.ready({ signal: controller.signal });

    expect(harness.requests).toEqual([]);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error.kind).toBe('aborted');
      expect(result.error.status).toBeNull();
    }
  });

  it('cancels an in-flight request and reports aborted when the caller signal fires', async () => {
    let aborted = false;
    const harness = createFetch(
      withHealth(
        (request) =>
          new Promise<Response>((_resolve, reject) => {
            request.signal?.addEventListener('abort', () => {
              aborted = true;
              const error = new Error('aborted');
              error.name = 'AbortError';
              reject(error);
            });
          }),
      ),
    );
    const client = makeClient(harness.fetchImpl);
    const controller = new AbortController();

    const pending = client.memorySearch('needle', 5, { signal: controller.signal });
    await new Promise<void>((resolve) => setImmediate(resolve));
    expect(endpointRequests(harness)).toHaveLength(1);
    controller.abort();
    const result = await pending;

    expect(aborted).toBe(true);
    expect(endpointRequests(harness)).toHaveLength(1);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error.kind).toBe('aborted');
      expect(result.error.message).toContain('aborted');
      expect(result.error.status).toBeNull();
    }
  });

  it('aborts responses larger than the body cap', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleReady)));
    const client = makeClient(harness.fetchImpl, { maxResponseBytes: 16 });

    const result = await client.ready();

    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error.kind).toBe('too_large');
      expect(result.error.message).toContain('response');
    }
    expect(endpointRequests(harness)[0]?.signal?.aborted).toBe(true);
  });
});
