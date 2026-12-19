import { isAbsolute, relative, resolve, sep } from 'node:path';
import type { Result } from './client';
import type { AdapterConfig } from './config';
import type { CaptureEvent, ReadyResponse } from './contracts';
import {
  buildFileChanged,
  buildSessionCompacted,
  buildSessionEnded,
  buildSessionStarted,
  buildToolEvent,
  formatUtcTimestamp,
  mapToolOutcome,
  MAX_SESSION_ID_LENGTH,
  type EventStamp,
} from './events';
import type { PiContext, PiHost } from './host';
import { createSequence, type IdSource, type SequenceCounter } from './ids';
import { looksLikeSecret, sanitizePath } from './redact';
import { systemTimer, type Clock, type Timer } from './time';

const STATUS_KEY = 'mnemora';
const MAX_TRACKED_CALLS = 10_000;
const FILE_WRITE_TOOLS: ReadonlySet<string> = new Set(['write', 'edit']);
// docs/extensions.md documents read.input.path and examples protected-paths.ts reads
// write/edit input.path; only those documented tools contribute path_refs.
const PATH_ARG_TOOLS: ReadonlySet<string> = new Set(['read', 'write', 'edit']);

export type StatusState = 'ok' | 'degraded' | 'off';

export interface CaptureSink {
  enqueue(event: CaptureEvent): boolean;
  flush(deadlineMs: number): Promise<unknown>;
}

export interface ReadyProbe {
  ready(): Promise<Result<ReadyResponse>>;
}

export interface LifecycleDeps {
  readonly config: AdapterConfig;
  readonly sink: CaptureSink;
  readonly client: ReadyProbe;
  readonly clock: Clock;
  readonly timer?: Timer;
  readonly idSource: IdSource;
}

export interface LifecycleStats {
  readonly errors: number;
  readonly dropped: number;
  readonly duplicates: number;
  readonly pendingStarts: number;
  readonly seenToolCalls: number;
}

export interface LifecycleCapture {
  stats(): LifecycleStats;
}

interface StartRecord {
  readonly at: number;
  readonly pathRef: string | null;
}

// Insertion-ordered bounded table: when full the oldest entry is evicted.
class BoundedTable<K, V> {
  private readonly entries = new Map<K, V>();

  constructor(private readonly limit: number) {}

  get size(): number {
    return this.entries.size;
  }

  get(key: K): V | undefined {
    return this.entries.get(key);
  }

  has(key: K): boolean {
    return this.entries.has(key);
  }

  set(key: K, value: V): void {
    if (this.entries.has(key)) {
      this.entries.delete(key);
    } else if (this.entries.size >= this.limit) {
      const oldest = this.entries.keys().next().value;
      if (oldest !== undefined) this.entries.delete(oldest);
    }
    this.entries.set(key, value);
  }

  delete(key: K): void {
    this.entries.delete(key);
  }
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

function sanitizeToolPath(raw: unknown, cwd: string): string | null {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (trimmed === '') return null;
  const base = resolve(cwd);
  const resolved = isAbsolute(trimmed) ? resolve(trimmed) : resolve(base, trimmed);
  const rel = relative(base, resolved);
  if (rel === '' || rel === '..' || rel.startsWith(`..${sep}`) || isAbsolute(rel)) return null;
  return sanitizePath(rel);
}

export function installLifecycleCapture(host: PiHost, deps: LifecycleDeps): LifecycleCapture {
  const { config, sink, client, clock, idSource } = deps;
  const timer = deps.timer ?? systemTimer;
  const enabled = config.mode === 'observer' && config.canSend;

  let errors = 0;
  let dropped = 0;
  let duplicates = 0;
  let status: StatusState | null = null;
  let sessionId: string | null = null;
  let sequence: SequenceCounter | null = null;
  let fallbackSessionId: string | null = null;
  let compactionReported = false;
  let generation = 0;

  const starts = new BoundedTable<string, StartRecord>(MAX_TRACKED_CALLS);
  const seen = new BoundedTable<string, true>(MAX_TRACKED_CALLS);

  function safeUi(action: () => void): void {
    try {
      action();
    } catch {
      errors += 1;
    }
  }

  function applyStatus(next: StatusState, ctx: PiContext): void {
    if (status === next) return;
    const previous = status;
    status = next;
    const ui = ctx.ui;
    safeUi(() => ui.setStatus(STATUS_KEY, `mnemora: ${next}`));
    if (previous === 'ok' && next === 'degraded') {
      safeUi(() => ui.notify('Mnemora backend unavailable', 'warning'));
    } else if (previous === 'degraded' && next === 'ok') {
      safeUi(() => ui.notify('Mnemora backend recovered', 'info'));
    }
  }

  function fallbackId(): string {
    if (fallbackSessionId === null) fallbackSessionId = idSource.nextSessionId();
    return fallbackSessionId;
  }

  function resolveSessionId(ctx: PiContext): string {
    let raw: unknown;
    try {
      raw = ctx.sessionManager.getSessionId();
    } catch {
      errors += 1;
      return fallbackId();
    }
    if (
      typeof raw === 'string' &&
      raw !== '' &&
      raw.length <= MAX_SESSION_ID_LENGTH &&
      !looksLikeSecret(raw)
    ) {
      return raw;
    }
    return fallbackId();
  }

  function record(build: (stamp: EventStamp) => CaptureEvent | null): boolean {
    if (sessionId === null || sequence === null) return false;
    const stamp: EventStamp = {
      sessionId,
      seq: sequence.current(),
      occurredAt: formatUtcTimestamp(clock.now()),
    };
    const event = build(stamp);
    if (event === null) {
      dropped += 1;
      return false;
    }
    if (!sink.enqueue(event)) {
      dropped += 1;
      return false;
    }
    sequence.advance();
    return true;
  }

  function launchProbe(ctx: PiContext, atGeneration: number): void {
    const isCurrent = (): boolean => generation === atGeneration && enabled;
    Promise.resolve()
      .then(() => client.ready())
      .then(
        (result) => {
          if (!isCurrent()) return;
          applyStatus(result.ok ? 'ok' : 'degraded', ctx);
        },
        () => {
          errors += 1;
          if (!isCurrent()) return;
          applyStatus('degraded', ctx);
        },
      );
  }

  function handleSessionStart(_payload: unknown, ctx: PiContext): void {
    if (!enabled) {
      applyStatus('off', ctx);
      return;
    }
    const id = resolveSessionId(ctx);
    if (id !== sessionId) {
      sessionId = id;
      sequence = createSequence(id);
    }
    compactionReported = false;
    generation += 1;
    const current = generation;
    record(buildSessionStarted);
    if (status === null) applyStatus('ok', ctx);
    launchProbe(ctx, current);
  }

  function handleToolStart(payload: unknown, ctx: PiContext): void {
    if (!enabled) return;
    const record_ = asRecord(payload);
    if (record_ === null) {
      dropped += 1;
      return;
    }
    const toolCallId = record_.toolCallId;
    if (typeof toolCallId !== 'string' || toolCallId === '') {
      dropped += 1;
      return;
    }
    const toolName = typeof record_.toolName === 'string' ? record_.toolName : '';
    let pathRef: string | null = null;
    if (PATH_ARG_TOOLS.has(toolName)) {
      const args = asRecord(record_.args);
      pathRef = args === null ? null : sanitizeToolPath(args.path, ctx.cwd);
    }
    starts.set(toolCallId, { at: clock.now(), pathRef });
  }

  function handleToolEnd(payload: unknown, _ctx: PiContext): void {
    if (!enabled) return;
    const record_ = asRecord(payload);
    if (record_ === null) {
      dropped += 1;
      return;
    }
    const toolCallId = record_.toolCallId;
    if (typeof toolCallId !== 'string' || toolCallId === '') {
      dropped += 1;
      return;
    }
    if (seen.has(toolCallId)) {
      duplicates += 1;
      return;
    }
    const toolName = record_.toolName;
    if (typeof toolName !== 'string' || toolName.trim() === '') {
      dropped += 1;
      return;
    }
    const mapping = mapToolOutcome(record_);
    if (mapping === null) {
      dropped += 1;
      return;
    }
    const start = starts.get(toolCallId);
    starts.delete(toolCallId);
    const durationMs = start === undefined ? null : Math.max(0, clock.now() - start.at);
    const pathRef = start === undefined ? null : start.pathRef;
    seen.set(toolCallId, true);
    const recorded = record((stamp) =>
      buildToolEvent(mapping.eventType, {
        stamp,
        toolName,
        outcome: mapping.outcome,
        durationMs,
        pathRefs: pathRef === null ? [] : [pathRef],
      }),
    );
    if (
      recorded &&
      mapping.eventType === 'TOOL_EXECUTED' &&
      FILE_WRITE_TOOLS.has(toolName) &&
      pathRef !== null
    ) {
      record((stamp) => buildFileChanged(stamp, pathRef));
    }
  }

  function handleBeforeCompaction(_payload: unknown, _ctx: PiContext): void {
    if (!enabled) return;
    compactionReported = false;
  }

  function handleCompaction(_payload: unknown, _ctx: PiContext): void {
    if (!enabled) return;
    if (compactionReported) return;
    compactionReported = true;
    record(buildSessionCompacted);
  }

  async function boundedFlush(): Promise<void> {
    const deadlineMs = config.limits.shutdownDeadlineMs;
    let timerStarted = false;
    let handle: unknown;
    try {
      const flushPromise = Promise.resolve()
        .then(() => sink.flush(deadlineMs))
        .then(
          () => undefined,
          () => {
            errors += 1;
          },
        );
      const timeout = new Promise<void>((resolveTimeout) => {
        handle = timer.setTimeout(resolveTimeout, deadlineMs);
        timerStarted = true;
      });
      await Promise.race([flushPromise, timeout]);
    } catch {
      errors += 1;
    } finally {
      if (timerStarted) timer.clearTimeout(handle);
    }
  }

  async function handleShutdown(_payload: unknown, ctx: PiContext): Promise<void> {
    const hadSession = sessionId !== null;
    if (enabled && hadSession) {
      record(buildSessionEnded);
    }
    sessionId = null;
    sequence = null;
    compactionReported = false;
    generation += 1;
    if (enabled) await boundedFlush();
    status = null;
    safeUi(() => ctx.ui.setStatus(STATUS_KEY, undefined));
  }

  function wrap(
    handler: (event: unknown, ctx: PiContext) => void | Promise<void>,
  ): (event: unknown, ctx: PiContext) => Promise<void> {
    return async (event: unknown, ctx: PiContext): Promise<void> => {
      try {
        await handler(event, ctx);
      } catch {
        errors += 1;
      }
    };
  }

  host.on('session_start', wrap(handleSessionStart));
  host.on('tool_execution_start', wrap(handleToolStart));
  host.on('tool_execution_end', wrap(handleToolEnd));
  host.on('session_before_compact', wrap(handleBeforeCompaction));
  host.on('session_compact', wrap(handleCompaction));
  host.on('session_shutdown', wrap(handleShutdown));

  return {
    stats: () => ({
      errors,
      dropped,
      duplicates,
      pendingStarts: starts.size,
      seenToolCalls: seen.size,
    }),
  };
}
