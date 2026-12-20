import { describe, expect, it } from 'vitest';
import type { CaptureEvent, CaptureEventsRequest, CaptureEventsResponse } from '../src/contracts';
import type { Result } from '../src/client';
import { loadConfig } from '../src/config';
import { Flusher } from '../src/sender';
import { FakeTime } from './fake-time';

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

describe('Flusher shutdown deadline', () => {
  it('returns at the hard deadline when a send never resolves', async () => {
    const time = new FakeTime();
    const config = loadConfig({ MNEMORA_BATCH_SIZE: '1' }, '/tmp/proj');
    let calls = 0;
    const client = {
      calls: [],
      postCaptureEvents(_batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
        calls += 1;
        return new Promise<Result<CaptureEventsResponse>>(() => undefined);
      },
    };
    const flusher = new Flusher({ config, client, clock: time, timer: time });
    flusher.enqueue(event(1));

    const pending = flusher.flush(50);
    await time.flush();
    expect(calls).toBe(1);
    await time.advance(49);
    await time.flush();
    await time.advance(1);
    const snapshot = await pending;

    expect(time.now()).toBe(50);
    expect(snapshot.batchesSent).toBe(0);
  });
});
