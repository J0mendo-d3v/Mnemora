import { describe, expect, it } from 'vitest';
import { CircuitBreaker } from '../src/breaker';
import type { Result } from '../src/client';
import { loadConfig } from '../src/config';
import type { CaptureEvent, CaptureEventsRequest, CaptureEventsResponse } from '../src/contracts';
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

const success: Result<CaptureEventsResponse> = { ok: true, value: sampleCaptureResponse };

function probeBreaker(time: FakeTime): CircuitBreaker {
  return new CircuitBreaker({
    failureThreshold: 1,
    cooldownMs: 100,
    probeTimeoutMs: 5000,
    clock: time,
  });
}

describe('Flusher half-open probe lifecycle', () => {
  it('reopens after a probe hits the flush deadline and probes again after cooldown', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    const breaker = probeBreaker(time);
    const calls: CaptureEventsRequest[] = [];
    let mode: 'fail' | 'hang' | 'ok' = 'fail';
    const client = {
      postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
        calls.push(batch);
        if (mode === 'fail') return Promise.resolve(unavailable);
        if (mode === 'hang') return new Promise<Result<CaptureEventsResponse>>(() => undefined);
        return Promise.resolve(success);
      },
    };
    const flusher = new Flusher({ config, client, clock: time, timer: time, breaker });

    flusher.enqueue(event(1));
    const opened = await flusher.flush(1000);
    expect(opened.breakerState).toBe('open');
    expect(opened.status).toBe('degraded');
    expect(calls).toHaveLength(1);

    await time.advance(100);
    mode = 'hang';
    const hung = flusher.flush(50);
    await time.flush();
    expect(calls).toHaveLength(2);
    await time.advance(50);
    const afterDeadline = await hung;

    expect(afterDeadline.status).toBe('degraded');
    expect(afterDeadline.breakerState).toBe('open');
    expect(afterDeadline.batchesSent).toBe(0);
    expect(afterDeadline.eventsSent).toBe(0);

    const blocked = await flusher.flush(1000);
    expect(calls).toHaveLength(2);
    expect(blocked.breakerState).toBe('open');

    await time.advance(100);
    mode = 'ok';
    const recovered = await flusher.flush(1000);

    expect(calls).toHaveLength(3);
    expect(recovered.status).toBe('ok');
    expect(recovered.breakerState).toBe('closed');
    expect(recovered.batchesSent).toBe(1);
    expect(recovered.eventsSent).toBe(1);
    expect(recovered.queued).toBe(0);
  });

  it('ignores an abandoned request that resolves late', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    const breaker = probeBreaker(time);
    const calls: CaptureEventsRequest[] = [];
    const pendingResolvers: Array<(result: Result<CaptureEventsResponse>) => void> = [];
    let mode: 'fail' | 'hang' | 'ok' = 'fail';
    const client = {
      postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
        calls.push(batch);
        if (mode === 'fail') return Promise.resolve(unavailable);
        if (mode === 'hang') {
          return new Promise<Result<CaptureEventsResponse>>((resolve) => {
            pendingResolvers.push(resolve);
          });
        }
        return Promise.resolve(success);
      },
    };
    const flusher = new Flusher({ config, client, clock: time, timer: time, breaker });

    flusher.enqueue(event(1));
    await flusher.flush(1000);
    await time.advance(100);

    mode = 'hang';
    const hung = flusher.flush(40);
    await time.flush();
    await time.advance(40);
    const aborted = await hung;
    expect(aborted.breakerState).toBe('open');

    pendingResolvers[0]?.(success);
    await time.flush();
    expect(breaker.getState()).toBe('open');
    expect(flusher.snapshot().status).toBe('degraded');

    const blocked = await flusher.flush(1000);
    expect(calls).toHaveLength(2);
    expect(blocked.breakerState).toBe('open');
    expect(blocked.batchesSent).toBe(0);

    await time.advance(100);
    mode = 'ok';
    const recovered = await flusher.flush(1000);

    expect(calls).toHaveLength(3);
    expect(recovered.status).toBe('ok');
    expect(recovered.breakerState).toBe('closed');
    expect(recovered.batchesSent).toBe(1);
    expect(recovered.eventsSent).toBe(1);
    expect(recovered.failures).toBe(1);
  });

  it('never runs two half-open probes from concurrent flushes', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '2' }, '/tmp/proj');
    const breaker = probeBreaker(time);
    const calls: CaptureEventsRequest[] = [];
    const pendingResolvers: Array<(result: Result<CaptureEventsResponse>) => void> = [];
    let mode: 'fail' | 'hang' = 'fail';
    const client = {
      postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
        calls.push(batch);
        if (mode === 'fail') return Promise.resolve(unavailable);
        return new Promise<Result<CaptureEventsResponse>>((resolve) => {
          pendingResolvers.push(resolve);
        });
      },
    };
    const flusher = new Flusher({ config, client, clock: time, timer: time, breaker });

    flusher.enqueue(event(1));
    await flusher.flush(1000);
    await time.advance(100);

    mode = 'hang';
    const first = flusher.flush(1000);
    await time.flush();
    const second = flusher.flush(1000);
    await time.flush();
    expect(calls).toHaveLength(2);
    expect(pendingResolvers).toHaveLength(1);

    pendingResolvers[0]?.(success);
    const [firstSnapshot, secondSnapshot] = await Promise.all([first, second]);

    expect(firstSnapshot.status).toBe('ok');
    expect(secondSnapshot.status).toBe('ok');
    expect(firstSnapshot.batchesSent).toBe(1);
    expect(firstSnapshot.eventsSent).toBe(1);
  });

  it('reopens on a failed probe and on a thrown client error', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    const breaker = probeBreaker(time);
    const calls: CaptureEventsRequest[] = [];
    let mode: 'fail' | 'throw' | 'ok' = 'fail';
    const client = {
      postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
        calls.push(batch);
        if (mode === 'fail') return Promise.resolve(unavailable);
        if (mode === 'throw') return Promise.reject(new Error('socket closed'));
        return Promise.resolve(success);
      },
    };
    const flusher = new Flusher({ config, client, clock: time, timer: time, breaker });

    flusher.enqueue(event(1));
    await flusher.flush(1000);
    await time.advance(100);

    mode = 'throw';
    const failedProbe = await flusher.flush(1000);
    expect(calls).toHaveLength(2);
    expect(failedProbe.breakerState).toBe('open');
    expect(failedProbe.status).toBe('degraded');

    await time.advance(100);
    mode = 'ok';
    const recovered = await flusher.flush(1000);

    expect(calls).toHaveLength(3);
    expect(recovered.breakerState).toBe('closed');
    expect(recovered.status).toBe('ok');
    expect(recovered.batchesSent).toBe(1);
  });
});
