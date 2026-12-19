import { loadConfig, type AdapterConfig } from '../../src/config';
import type { ClientError, Result } from '../../src/client';
import type { CaptureEvent, ReadyResponse } from '../../src/contracts';
import type { IdSource } from '../../src/ids';
import {
  installLifecycleCapture,
  type CaptureSink,
  type LifecycleCapture,
  type ReadyProbe,
} from '../../src/lifecycle';
import { FakeTime } from '../fake-time';
import { FakeContext, FakeHost, type FakeContextOptions } from './fake-host';

export const PROJECT_CWD = '/tmp/proj';

export function observerConfig(env: Record<string, string | undefined> = {}): AdapterConfig {
  return loadConfig(env, PROJECT_CWD);
}

export const readyOk: Result<ReadyResponse> = {
  ok: true,
  value: { status: 'ready', migrations: 11 },
};

export const readyUnavailable: Result<ReadyResponse, ClientError> = {
  ok: false,
  error: { kind: 'unavailable', message: 'service unavailable', status: 503, retryAfterMs: null },
};

export class RecordingSink implements CaptureSink {
  readonly events: CaptureEvent[] = [];
  readonly flushes: number[] = [];
  throwOnEnqueue = false;
  throwOnFlush = false;
  hangOnFlush = false;
  private readonly flushResolvers: (() => void)[] = [];

  enqueue(event: CaptureEvent): boolean {
    if (this.throwOnEnqueue) throw new Error('enqueue failed');
    this.events.push(event);
    return true;
  }

  flush(deadlineMs: number): Promise<unknown> {
    this.flushes.push(deadlineMs);
    if (this.throwOnFlush) return Promise.reject(new Error('flush failed'));
    if (this.hangOnFlush) {
      return new Promise<void>((resolve) => {
        this.flushResolvers.push(resolve);
      });
    }
    return Promise.resolve({ status: 'ok' });
  }

  releaseFlushes(): void {
    for (const resolve of this.flushResolvers) resolve();
    this.flushResolvers.length = 0;
  }

  types(): string[] {
    return this.events.map((event) => event.event_type);
  }

  seqs(): number[] {
    return this.events.map((event) => event.seq);
  }
}

export type ProbeMode = 'ok' | 'fail' | 'reject' | 'pending';

export class FakeProbe implements ReadyProbe {
  mode: ProbeMode = 'ok';
  calls = 0;
  private readonly resolvers: ((result: Result<ReadyResponse>) => void)[] = [];

  ready(): Promise<Result<ReadyResponse>> {
    this.calls += 1;
    if (this.mode === 'ok') return Promise.resolve(readyOk);
    if (this.mode === 'fail') return Promise.resolve(readyUnavailable);
    if (this.mode === 'reject') return Promise.reject(new Error('probe failed'));
    return new Promise((resolve) => {
      this.resolvers.push(resolve);
    });
  }

  resolvePending(result: Result<ReadyResponse>): void {
    const pending = this.resolvers.splice(0, this.resolvers.length);
    for (const resolve of pending) resolve(result);
  }
}

export class CountingIdSource implements IdSource {
  calls = 0;
  constructor(private readonly id: string = 'pi-fallback') {}

  nextSessionId(): string {
    this.calls += 1;
    return this.id;
  }
}

export interface HarnessOptions {
  readonly env?: Record<string, string | undefined>;
  readonly probeMode?: ProbeMode;
  readonly context?: FakeContextOptions;
}

export interface LifecycleHarness {
  readonly host: FakeHost;
  readonly time: FakeTime;
  readonly sink: RecordingSink;
  readonly probe: FakeProbe;
  readonly ids: CountingIdSource;
  readonly config: AdapterConfig;
  readonly lifecycle: LifecycleCapture;
  readonly ctx: FakeContext;
}

export function setupLifecycle(options: HarnessOptions = {}): LifecycleHarness {
  const host = new FakeHost();
  const time = new FakeTime();
  const sink = new RecordingSink();
  const probe = new FakeProbe();
  probe.mode = options.probeMode ?? 'ok';
  const ids = new CountingIdSource('pi-fallback');
  const config = observerConfig(options.env ?? {});
  const lifecycle = installLifecycleCapture(host, {
    config,
    sink,
    client: probe,
    clock: time,
    timer: time,
    idSource: ids,
  });
  const ctx = new FakeContext(options.context);
  return { host, time, sink, probe, ids, config, lifecycle, ctx };
}
