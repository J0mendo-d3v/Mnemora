import { describe, expect, it } from 'vitest';
import { CircuitBreaker } from '../src/breaker';
import type { CaptureEvent, CaptureEventsRequest, CaptureEventsResponse } from '../src/contracts';
import type { Result } from '../src/client';
import { loadConfig } from '../src/config';
import { Flusher } from '../src/sender';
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

const unavailable: Result<CaptureEventsResponse> = {
  ok: false,
  error: { kind: 'unavailable', message: 'network error', status: null, retryAfterMs: null },
};

describe('Flusher breaker and off mode', () => {
  it('opens the breaker, reports degraded, then probes and recovers', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    const breaker = new CircuitBreaker({ failureThreshold: 2, cooldownMs: 100, clock: time });
    const calls: CaptureEventsRequest[] = [];
    let fail = true;
    const client = {
      calls,
      postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
        calls.push(batch);
        return Promise.resolve(fail ? unavailable : { ok: true, value: sampleCaptureResponse });
      },
    };
    const flusher = new Flusher({
      config,
      client,
      clock: time,
      timer: time,
      breaker,
      backoff: { baseMs: 5, maxMs: 20, jitterFraction: 0, random: () => 0 },
    });

    flusher.enqueue(event(1));
    const first = flusher.flush(1000);
    await time.flush();
    await time.advance(5);
    const degraded = await first;

    expect(calls).toHaveLength(2);
    expect(degraded.status).toBe('degraded');
    expect(degraded.breakerState).toBe('open');
    expect(degraded.batchesSent).toBe(0);

    const blocked = await flusher.flush(1000);
    expect(calls).toHaveLength(2);
    expect(blocked.status).toBe('degraded');

    fail = false;
    await time.advance(100);
    const recovered = await flusher.flush(1000);
    expect(calls).toHaveLength(3);
    expect(calls[2]).toEqual(calls[0]);
    expect(recovered.status).toBe('ok');
    expect(recovered.breakerState).toBe('closed');
    expect(recovered.batchesSent).toBe(1);
  });

  it('neither trips the breaker nor retries when a send returns aborted', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    const breaker = new CircuitBreaker({ failureThreshold: 1, cooldownMs: 100, clock: time });
    let calls = 0;
    const client = {
      postCaptureEvents(): Promise<Result<CaptureEventsResponse>> {
        calls += 1;
        return Promise.resolve({
          ok: false,
          error: { kind: 'aborted', message: 'request aborted', status: null, retryAfterMs: null },
        });
      },
    };
    const flusher = new Flusher({
      config,
      client,
      clock: time,
      timer: time,
      breaker,
      backoff: { baseMs: 5, maxMs: 20, jitterFraction: 0, random: () => 0 },
    });

    flusher.enqueue(event(1));
    const snapshot = await flusher.flush(1000);

    expect(calls).toBe(1);
    expect(snapshot.breakerState).toBe('closed');
    expect(snapshot.failures).toBe(0);
    expect(snapshot.retries).toBe(0);
  });

  it('stays off and does not call the client when config disables sending', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_ADAPTER_MODE: 'off' }, '/tmp/proj');
    let calls = 0;
    const client = {
      calls: [],
      postCaptureEvents(): Promise<Result<CaptureEventsResponse>> {
        calls += 1;
        return Promise.resolve({ ok: true, value: sampleCaptureResponse });
      },
    };
    const flusher = new Flusher({ config, client, clock: time, timer: time });

    expect(flusher.enqueue(event(1))).toBe(false);
    const snapshot = await flusher.flush(1000);

    expect(calls).toBe(0);
    expect(snapshot.status).toBe('off');
    expect(snapshot.queued).toBe(0);
  });
});
