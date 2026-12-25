import { existsSync } from 'node:fs';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { CircuitBreaker } from '../src/breaker';
import type { Result } from '../src/client';
import { loadConfig } from '../src/config';
import type { CaptureEvent, CaptureEventsResponse } from '../src/contracts';
import { LossLedger, lossLedgerPath } from '../src/loss-ledger';
import { Flusher } from '../src/sender';
import { FakeTime } from './fake-time';
import { sampleCaptureResponse } from './samples';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';

let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
});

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

const ok: Result<CaptureEventsResponse> = { ok: true, value: sampleCaptureResponse };

function alwaysUnavailableClient() {
  return {
    postCaptureEvents(): Promise<Result<CaptureEventsResponse>> {
      return Promise.resolve(unavailable);
    },
  };
}

function okClient() {
  return {
    postCaptureEvents(): Promise<Result<CaptureEventsResponse>> {
      return Promise.resolve(ok);
    },
  };
}

describe('Flusher capture loss ledger', () => {
  it('counts mode_off when sending is disabled', () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_ADAPTER_MODE: 'off' }, '/tmp/proj');
    const ledger = new LossLedger({ env: {}, clock: time });
    const flusher = new Flusher({
      config,
      client: okClient(),
      clock: time,
      timer: time,
      ledger,
    });

    expect(flusher.enqueue(event(1))).toBe(false);
    expect(flusher.enqueue(event(2))).toBe(false);
    expect(ledger.summary()).toEqual({
      total: 2,
      reasons: [{ reason: 'mode_off', count: 2 }],
      corrupt: false,
    });
  });

  it('counts queue_full once per evicted event', () => {
    const time = new FakeTime();
    const config = loadConfig(
      { MNEMORA_QUEUE_SIZE: '50', MNEMORA_PROJECT_ID: 'proj' },
      '/tmp/proj',
    );
    const ledger = new LossLedger({ env: {}, clock: time });
    const flusher = new Flusher({
      config,
      client: okClient(),
      clock: time,
      timer: time,
      ledger,
    });

    for (let seq = 0; seq < 52; seq += 1) expect(flusher.enqueue(event(seq))).toBe(true);
    expect(ledger.summary()).toEqual({
      total: 2,
      reasons: [{ reason: 'queue_full', count: 2 }],
      corrupt: false,
    });
    expect(flusher.snapshot().queueDropped).toBe(2);
  });

  it('counts send_failure for a dropped non-retryable batch', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1', MNEMORA_PROJECT_ID: 'proj' }, '/tmp/proj');
    const ledger = new LossLedger({ env: {}, clock: time });
    const invalid: Result<CaptureEventsResponse> = {
      ok: false,
      error: { kind: 'invalid', message: 'bad batch', status: 422, retryAfterMs: null },
    };
    let calls = 0;
    const client = {
      postCaptureEvents(): Promise<Result<CaptureEventsResponse>> {
        calls += 1;
        return Promise.resolve(calls === 1 ? invalid : ok);
      },
    };
    const flusher = new Flusher({
      config,
      client,
      clock: time,
      timer: time,
      ledger,
    });

    flusher.enqueue(event(1));
    flusher.enqueue(event(2));
    await flusher.flush(1000);
    expect(ledger.summary()).toEqual({
      total: 1,
      reasons: [{ reason: 'send_failure', count: 1 }],
      corrupt: false,
    });
  });

  it('counts backend_unreachable for events abandoned while the backend is unreachable', async () => {
    const time = new FakeTime();
    const config = loadConfig(
      { MNEMORA_BATCH_SIZE: '1', MNEMORA_PROJECT_ID: 'proj', MNEMORA_SHUTDOWN_DEADLINE_MS: '100' },
      '/tmp/proj',
    );
    const ledger = new LossLedger({ env: {}, clock: time });
    const breaker = new CircuitBreaker({ failureThreshold: 10, cooldownMs: 10_000, clock: time });
    const flusher = new Flusher({
      config,
      client: alwaysUnavailableClient(),
      clock: time,
      timer: time,
      breaker,
      ledger,
      backoff: { baseMs: 1000, maxMs: 1000, jitterFraction: 0, random: () => 0 },
    });

    flusher.enqueue(event(1));
    await flusher.flush(100);
    expect(ledger.summary().total).toBe(0);
    const snapshot = await flusher.close(100);
    expect(ledger.summary()).toEqual({
      total: 1,
      reasons: [{ reason: 'backend_unreachable', count: 1 }],
      corrupt: false,
    });
    expect(snapshot.queued).toBe(0);
    expect(snapshot.inflight).toBe(0);
  });

  it('counts circuit_open for events abandoned while the breaker is open', async () => {
    const time = new FakeTime();
    const config = loadConfig(
      { MNEMORA_BATCH_SIZE: '1', MNEMORA_PROJECT_ID: 'proj', MNEMORA_SHUTDOWN_DEADLINE_MS: '100' },
      '/tmp/proj',
    );
    const ledger = new LossLedger({ env: {}, clock: time });
    const breaker = new CircuitBreaker({ failureThreshold: 1, cooldownMs: 10_000, clock: time });
    const flusher = new Flusher({
      config,
      client: alwaysUnavailableClient(),
      clock: time,
      timer: time,
      breaker,
      ledger,
      backoff: { baseMs: 1000, maxMs: 1000, jitterFraction: 0, random: () => 0 },
    });

    flusher.enqueue(event(1));
    flusher.enqueue(event(2));
    await flusher.flush(100);
    expect(breaker.getState()).toBe('open');
    expect(ledger.summary().total).toBe(0);

    await flusher.close(100);
    expect(ledger.summary()).toEqual({
      total: 2,
      reasons: [{ reason: 'circuit_open', count: 2 }],
      corrupt: false,
    });
  });

  it('persists the counts at close and a new ledger reloads them', async () => {
    const time = new FakeTime();
    const config = loadConfig(
      { MNEMORA_QUEUE_SIZE: '50', MNEMORA_PROJECT_ID: 'proj' },
      '/tmp/proj',
    );
    const ledger = new LossLedger({ env: {}, clock: time });
    const flusher = new Flusher({
      config,
      client: okClient(),
      clock: time,
      timer: time,
      ledger,
    });

    for (let seq = 0; seq < 52; seq += 1) flusher.enqueue(event(seq));
    await flusher.close(1000);
    ledger.persist();

    const reloaded = new LossLedger({ env: {}, clock: time });
    expect(reloaded.summary()).toEqual({
      total: 2,
      reasons: [{ reason: 'queue_full', count: 2 }],
      corrupt: false,
    });
  });

  it('writes nothing when no event was lost', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1', MNEMORA_PROJECT_ID: 'proj' }, '/tmp/proj');
    const ledger = new LossLedger({ env: {}, clock: time });
    const flusher = new Flusher({
      config,
      client: okClient(),
      clock: time,
      timer: time,
      ledger,
    });

    flusher.enqueue(event(1));
    const snapshot = await flusher.close(1000);
    expect(snapshot.eventsSent).toBe(1);
    expect(ledger.summary()).toEqual({ total: 0, reasons: [], corrupt: false });
    expect(existsSync(lossLedgerPath({}))).toBe(false);
  });
});
