import { describe, expect, it } from 'vitest';
import { loadConfig } from '../src/config';
import type { CaptureEvent, CaptureEventsRequest, CaptureEventsResponse } from '../src/contracts';
import type { Result } from '../src/client';
import { Flusher } from '../src/sender';
import { FakeTime } from './fake-time';
import { sampleCaptureResponse } from './samples';

interface FakeClient {
  readonly calls: CaptureEventsRequest[];
  postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>>;
}

function fakeClient(
  responses: Result<CaptureEventsResponse>[],
  defaultResponse: Result<CaptureEventsResponse> = { ok: true, value: sampleCaptureResponse },
): FakeClient {
  const calls: CaptureEventsRequest[] = [];
  return {
    calls,
    postCaptureEvents(batch) {
      calls.push(batch);
      return Promise.resolve(responses.shift() ?? defaultResponse);
    },
  };
}

function event(seq: number): CaptureEvent {
  return {
    session_id: 'sess-1',
    source: 'pi',
    seq,
    event_type: 'TOOL_EXECUTED',
    occurred_at: '2026-02-03T12:00:05+00:00',
    harness: 'pi',
    actor: 'developer',
  };
}

describe('Flusher batching and retry', () => {
  it('drains the queue in batches and updates counters', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '2', MNEMORA_PROJECT_ID: 'proj' }, '/tmp/proj');
    const client = fakeClient([]);
    const flusher = new Flusher({ config, client, clock: time, timer: time });

    expect(flusher.enqueue(event(1))).toBe(true);
    expect(flusher.enqueue(event(2))).toBe(true);
    expect(flusher.enqueue(event(3))).toBe(true);
    const snapshot = await flusher.flush(1000);

    expect(client.calls.map((call) => call.events.map((item) => item.seq))).toEqual([[1, 2], [3]]);
    expect(client.calls.every((call) => call.project_id === 'proj')).toBe(true);
    expect(snapshot.status).toBe('ok');
    expect(snapshot.batchesSent).toBe(2);
    expect(snapshot.eventsSent).toBe(3);
    expect(snapshot.queued).toBe(0);
  });

  it('retries the same batch after unavailable and then succeeds', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1', MNEMORA_PROJECT_ID: 'proj' }, '/tmp/proj');
    const unavailable: Result<CaptureEventsResponse> = {
      ok: false,
      error: {
        kind: 'unavailable',
        message: 'service unavailable',
        status: 503,
        retryAfterMs: null,
      },
    };
    const client = fakeClient([unavailable]);
    const flusher = new Flusher({
      config,
      client,
      clock: time,
      timer: time,
      backoff: { baseMs: 25, maxMs: 100, jitterFraction: 0, random: () => 0 },
      breakerOptions: { failureThreshold: 3, cooldownMs: 1000 },
    });

    flusher.enqueue(event(7));
    const pending = flusher.flush(1000);
    await time.flush();
    expect(client.calls).toHaveLength(1);
    await time.advance(25);
    const snapshot = await pending;

    expect(client.calls).toHaveLength(2);
    expect(client.calls[0]).toEqual(client.calls[1]);
    expect(client.calls[0]?.events.map((item) => item.seq)).toEqual([7]);
    expect(snapshot.retries).toBe(1);
    expect(snapshot.failures).toBe(1);
    expect(snapshot.batchesSent).toBe(1);
    expect(snapshot.eventsSent).toBe(1);
    expect(snapshot.status).toBe('ok');
    expect(snapshot.breakerState).toBe('closed');
  });

  it('drops a non-retryable batch with a sanitized reason and continues', async () => {
    const time = new FakeTime();
    const token = ['sender', 'sanitize', 'test', 'key'].join('-').padEnd(24, 's');
    const config = loadConfig(
      { MNEMORA_BATCH_SIZE: '1', MNEMORA_API_TOKEN: token, MNEMORA_PROJECT_ID: 'proj' },
      '/tmp/proj',
    );
    const invalid: Result<CaptureEventsResponse> = {
      ok: false,
      error: {
        kind: 'invalid',
        message: `bad batch ${token}`,
        status: 422,
        retryAfterMs: null,
      },
    };
    const client = fakeClient([invalid]);
    const flusher = new Flusher({ config, client, clock: time, timer: time });

    flusher.enqueue(event(1));
    flusher.enqueue(event(2));
    const snapshot = await flusher.flush(1000);

    expect(client.calls).toHaveLength(2);
    expect(snapshot.batchesDropped).toBe(1);
    expect(snapshot.eventsDropped).toBe(1);
    expect(snapshot.batchesSent).toBe(1);
    expect(snapshot.eventsSent).toBe(1);
    expect(snapshot.lastDropReason).toContain('invalid');
    expect(snapshot.lastDropReason).not.toContain(token);
    expect(snapshot.retries).toBe(0);
    expect(snapshot.queued).toBe(0);
  });
});
