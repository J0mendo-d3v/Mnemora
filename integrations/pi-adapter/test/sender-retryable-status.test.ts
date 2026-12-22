import { describe, expect, it } from 'vitest';
import { MnemoraClient, type Result } from '../src/client';
import { loadConfig } from '../src/config';
import type { CaptureEvent, CaptureEventsRequest, CaptureEventsResponse } from '../src/contracts';
import { Flusher } from '../src/sender';
import { createFetch, jsonResponse } from './fake-http';
import { withHealth } from './client-helpers';
import { FakeTime } from './fake-time';
import { sampleCaptureResponse } from './samples';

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

const success: Result<CaptureEventsResponse> = { ok: true, value: sampleCaptureResponse };

describe('Flusher retryable status handling', () => {
  it('retries a 429 batch with Retry-After instead of dropping it', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    let calls = 0;
    const harness = createFetch(
      withHealth(() => {
        calls += 1;
        if (calls === 1) return jsonResponse({ detail: 'slow down' }, 429, { 'Retry-After': '1' });
        return jsonResponse(sampleCaptureResponse);
      }),
    );
    const client = new MnemoraClient({
      baseUrl: 'http://127.0.0.1:8000',
      token: null,
      projectId: 'proj',
      clock: time,
      timer: time,
      fetch: harness.fetchImpl,
    });
    const flusher = new Flusher({
      config,
      client,
      clock: time,
      timer: time,
      backoff: { baseMs: 5, maxMs: 50, jitterFraction: 0, random: () => 0 },
      breakerOptions: { failureThreshold: 5, cooldownMs: 1000 },
    });

    flusher.enqueue(event(1));
    const pending = flusher.flush(5000);
    await time.flush();
    expect(calls).toBe(1);
    await time.advance(999);
    await time.flush();
    expect(calls).toBe(1);
    await time.advance(1);
    const snapshot = await pending;

    expect(calls).toBe(2);
    expect(snapshot.batchesDropped).toBe(0);
    expect(snapshot.batchesSent).toBe(1);
    expect(snapshot.eventsSent).toBe(1);
    expect(snapshot.retries).toBe(1);
    expect(snapshot.failures).toBe(1);
    expect(snapshot.status).toBe('ok');
  });

  it('retries 408 and 425 results with backoff', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    const responses: Result<CaptureEventsResponse>[] = [
      {
        ok: false,
        error: { kind: 'unavailable', message: 'request timeout', status: 408, retryAfterMs: null },
      },
      {
        ok: false,
        error: { kind: 'unavailable', message: 'too early', status: 425, retryAfterMs: null },
      },
    ];
    const calls: CaptureEventsRequest[] = [];
    const client = {
      postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
        calls.push(batch);
        return Promise.resolve(responses.shift() ?? success);
      },
    };
    const flusher = new Flusher({
      config,
      client,
      clock: time,
      timer: time,
      backoff: { baseMs: 10, maxMs: 40, jitterFraction: 0, random: () => 0 },
      breakerOptions: { failureThreshold: 5, cooldownMs: 1000 },
    });

    flusher.enqueue(event(1));
    const pending = flusher.flush(5000);
    await time.flush();
    expect(calls).toHaveLength(1);
    await time.advance(10);
    await time.flush();
    expect(calls).toHaveLength(2);
    await time.advance(20);
    const snapshot = await pending;

    expect(calls).toHaveLength(3);
    expect(snapshot.batchesDropped).toBe(0);
    expect(snapshot.batchesSent).toBe(1);
    expect(snapshot.retries).toBe(2);
    expect(snapshot.failures).toBe(2);
  });

  it('still drops a 400 batch without retrying', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    let calls = 0;
    const harness = createFetch(
      withHealth(() => {
        calls += 1;
        if (calls === 1) return jsonResponse({ detail: 'bad request' }, 400);
        return jsonResponse(sampleCaptureResponse);
      }),
    );
    const client = new MnemoraClient({
      baseUrl: 'http://127.0.0.1:8000',
      token: null,
      projectId: 'proj',
      clock: time,
      timer: time,
      fetch: harness.fetchImpl,
    });
    const flusher = new Flusher({ config, client, clock: time, timer: time });

    flusher.enqueue(event(1));
    flusher.enqueue(event(2));
    const snapshot = await flusher.flush(5000);

    expect(calls).toBe(2);
    expect(snapshot.batchesDropped).toBe(1);
    expect(snapshot.eventsDropped).toBe(1);
    expect(snapshot.batchesSent).toBe(1);
    expect(snapshot.eventsSent).toBe(1);
    expect(snapshot.retries).toBe(0);
  });
});
