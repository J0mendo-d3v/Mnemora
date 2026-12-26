import { isAbsolute, relative, resolve, sep } from 'node:path';
import type { BackendAutostart } from './autostart';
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
import {
  adapterSource,
  createSequence,
  isValidRunNonce,
  normalizeRunNonce,
  type IdSource,
  type SequenceCounter,
} from './ids';
import type { LossLedgerHandle, LossRecorder } from './loss-ledger';
import { footerStatusText, type PendingHandle, type PendingSummary } from './pending';
import { looksLikeSecret, sanitizePath } from './redact';
import { systemTimer, type Clock, type Timer } from './time';

const STATUS_KEY = 'mnemora';
const MAX_TRACKED_CALLS = 10_000;
// Per-session sequence counters survive shutdown so a reload/resume/fork of the
// same host session id never restarts at seq 0 (which would collide with stored
// (session_id, source, seq) keys and be silently dropped as duplicates).
const MAX_TRACKED_SESSIONS = 64;
// Low-frequency readiness re-probe while the footer is degraded.
const REPROBE_INTERVAL_MS = 30_000;
const FILE_WRITE_TOOLS: ReadonlySet<string> = new Set(['write', 'edit']);
// docs/extensions.md documents read.input.path and examples protected-paths.ts reads
// write/edit input.path; only those documented tools contribute path_refs.
const PATH_ARG_TOOLS: ReadonlySet<string> = new Set(['read', 'write', 'edit']);

export type StatusState = 'ok' | 'degraded' | 'off';

export interface CaptureSink {
  enqueue(event: CaptureEvent): boolean;
  flush(deadlineMs: number): Promise<unknown>;
  // Shutdown path: flushes and counts events that could not be delivered. When
  // absent the sink only flushes.
  close?(deadlineMs: number): Promise<unknown>;
  // Cheap, network-free health snapshot used to derive the footer status.
  snapshot?(): { readonly status: StatusState };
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
  readonly reprobeIntervalMs?: number;
  readonly pending?: PendingHandle | undefined;
  // Backend autostart; absent keeps capture-only installs quiet.
  readonly autostart?: BackendAutostart | undefined;
  // Capture loss ledger: counts every dropped or skipped event by reason.
  readonly loss?: LossLedgerHandle | undefined;
  // Wiring enables the periodic flush and a single disabled notice; the
  // defaults keep direct lifecycle installs quiet.
  readonly periodicFlush?: boolean | undefined;
  readonly disabledNotice?: boolean | undefined;
  // Session-start index state is reset on session start and re-armed after compaction.
  readonly sessionIndex?:
    { readonly reset: () => void; readonly markCompacted: () => void } | undefined;
  // First-turn signal state (S7, W6): same reset and re-arm contract as the index.
  readonly firstTurn?:
    { readonly reset: () => void; readonly markCompacted: () => void } | undefined;
  // Spending ledger sink: flushed with the capture sink so a retried spend batch
  // lands within the same bounded deadline; fail-open.
  readonly spend?: { flush(deadlineMs: number): Promise<void> } | undefined;
  // Autonomous code index hooks (S11, W9): session start asks for root
  // confirmation, every FILE_CHANGED arms the debounced background sync, and
  // shutdown clears pending timers. Absent keeps capture-only installs quiet.
  readonly codeIndex?:
    | {
        readonly onSessionStart: (ctx: PiContext) => void;
        readonly onFileChanged: () => void;
        readonly onShutdown: () => void;
      }
    | undefined;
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
  source(): string;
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
  const reprobeIntervalMs = deps.reprobeIntervalMs ?? REPROBE_INTERVAL_MS;
  const enabled = config.mode === 'observer' && config.canSend;

  let errors = 0;
  let dropped = 0;
  let duplicates = 0;
  const loss: LossRecorder = deps.loss ?? { record: () => undefined };

  function noteLoss(reason: Parameters<LossRecorder['record']>[0], count = 1): void {
    try {
      loss.record(reason, count);
    } catch {
      // A ledger failure must never block or fail a hook.
    }
  }
  let status: StatusState | null = null;
  let lastStatusText: string | null = null;
  let lastCtx: PiContext | null = null;
  let probeDegraded = false;
  let sawSession = false;
  let sessionId: string | null = null;
  let sequence: SequenceCounter | null = null;
  let compactionReported = false;
  let generation = 0;
  let reprobeHandle: unknown = null;
  let periodicHandle: unknown = null;
  const periodicFlush = deps.periodicFlush === true;
  const disabledNotice = deps.disabledNotice === true;
  let disabledNotified = false;
  // One run nonce per adapter instance, so a new process or a reload (new
  // instance) never reuses the (session_id, source, seq) keys of an earlier run.
  let epoch = 0;
  const runNonce = initRunNonce();

  const starts = new BoundedTable<string, StartRecord>(MAX_TRACKED_CALLS);
  const seen = new BoundedTable<string, true>(MAX_TRACKED_CALLS);
  const counters = new BoundedTable<string, SequenceCounter>(MAX_TRACKED_SESSIONS);

  function initRunNonce(): string {
    try {
      const raw: unknown = idSource.nextRunNonce();
      if (typeof raw !== 'string' || !isValidRunNonce(raw)) {
        errors += 1;
        return normalizeRunNonce(typeof raw === 'string' ? raw : '');
      }
      return raw;
    } catch {
      errors += 1;
      return normalizeRunNonce('');
    }
  }

  function currentSource(): string {
    return adapterSource(runNonce, epoch);
  }

  // (session_id, source, seq) is the backend idempotency key and a duplicate key
  // means "already stored", so a reused key would silently lose the new event.
  // Counters live per session id and survive shutdown. The table is bounded to
  // 64 sessions; evicting a session increments the instance epoch, which moves
  // every later event to a new source (pi-adapter.<nonce>e<epoch>), so a later
  // session that restarts at seq 0 still has keys never used before.
  function sequenceFor(id: string): SequenceCounter {
    const existing = counters.get(id);
    if (existing !== undefined) {
      counters.set(id, existing);
      return existing;
    }
    if (counters.size >= MAX_TRACKED_SESSIONS) epoch += 1;
    const counter = createSequence(id);
    counters.set(id, counter);
    return counter;
  }

  function safeUi(action: () => void): void {
    try {
      action();
    } catch {
      errors += 1;
    }
  }

  function pendingSummary(): PendingSummary | null {
    if (deps.pending === undefined) return null;
    try {
      return deps.pending.current();
    } catch {
      errors += 1;
      return null;
    }
  }

  function reviewSummary(): PendingSummary | null {
    if (deps.pending === undefined) return null;
    try {
      return deps.pending.reviewSummary();
    } catch {
      errors += 1;
      return null;
    }
  }

  function applyStatus(next: StatusState, ctx: PiContext): void {
    const text = footerStatusText(next, pendingSummary(), reviewSummary());
    const previous = status;
    status = next;
    if (text !== lastStatusText) {
      lastStatusText = text;
      safeUi(() => ctx.ui.setStatus(STATUS_KEY, text));
    }
    if (previous === 'ok' && next === 'degraded') {
      safeUi(() => ctx.ui.notify(unavailableNotice(), 'warning'));
    } else if (previous === 'degraded' && next === 'ok') {
      safeUi(() => ctx.ui.notify('Mnemora backend recovered', 'info'));
    }
  }

  function sinkHealth(): StatusState | null {
    if (sink.snapshot === undefined) return null;
    try {
      return sink.snapshot().status;
    } catch {
      errors += 1;
      return null;
    }
  }

  function autostartDegraded(): boolean {
    const autostart = deps.autostart;
    if (autostart === undefined) return false;
    try {
      return autostart.degraded?.() === true;
    } catch {
      errors += 1;
      return false;
    }
  }

  function unavailableNotice(): string {
    const autostart = deps.autostart;
    if (autostart === undefined) return 'Mnemora backend unavailable';
    try {
      const custom = autostart.unavailableMessage?.() ?? null;
      if (custom !== null) return custom;
      const logPath = autostart.logPath?.() ?? null;
      return logPath === null
        ? 'Mnemora backend unavailable'
        : `Mnemora backend unavailable (backend log: ${logPath})`;
    } catch {
      errors += 1;
      return 'Mnemora backend unavailable';
    }
  }

  function derivedStatus(): StatusState {
    const health = sinkHealth();
    if (health === 'off') return 'off';
    if (health === 'degraded' || probeDegraded || autostartDegraded()) return 'degraded';
    return 'ok';
  }

  function clearReprobe(): void {
    if (reprobeHandle === null) return;
    timer.clearTimeout(reprobeHandle);
    reprobeHandle = null;
  }

  function clearPeriodicFlush(): void {
    if (periodicHandle === null) return;
    timer.clearTimeout(periodicHandle);
    periodicHandle = null;
  }

  function flushSpend(deadlineMs: number): Promise<void> {
    const spend = deps.spend;
    if (spend === undefined) return Promise.resolve();
    try {
      return Promise.resolve(spend.flush(deadlineMs)).then(
        () => undefined,
        () => undefined,
      );
    } catch {
      // Spending reporting is fail-open everywhere.
      return Promise.resolve();
    }
  }

  function schedulePeriodicFlush(ctx: PiContext): void {
    if (!periodicFlush || !enabled || periodicHandle !== null || sessionId === null) return;
    const atGeneration = generation;
    const intervalMs = config.limits.flushIntervalMs;
    periodicHandle = timer.setTimeout(() => {
      periodicHandle = null;
      if (!enabled || generation !== atGeneration || sessionId === null) return;
      void (async () => {
        try {
          try {
            await sink.flush(config.limits.requestTimeoutMs);
          } catch {
            errors += 1;
          }
          await flushSpend(config.limits.requestTimeoutMs);
          if (enabled && generation === atGeneration && sessionId !== null) {
            refreshStatus(ctx);
            schedulePeriodicFlush(ctx);
          }
        } catch {
          errors += 1;
        }
      })();
    }, intervalMs);
  }

  function scheduleReprobe(ctx: PiContext): void {
    if (reprobeHandle !== null) return;
    const atGeneration = generation;
    reprobeHandle = timer.setTimeout(() => {
      reprobeHandle = null;
      if (!enabled || generation !== atGeneration || status !== 'degraded') return;
      launchProbe(ctx, atGeneration);
      scheduleReprobe(ctx);
    }, reprobeIntervalMs);
  }

  // Truthful footer status: derived from the sink health snapshot after every
  // enqueue/flush outcome and from the readiness probe, never guessed once.
  function refreshStatus(ctx: PiContext): void {
    const next = derivedStatus();
    applyStatus(next, ctx);
    if (next === 'degraded') scheduleReprobe(ctx);
    else clearReprobe();
  }

  // Fallback session ids are generated per session_start (never memoized across
  // starts): each one gets its own session id and its own sequence counter.
  function resolveSessionId(ctx: PiContext): string {
    let raw: unknown;
    try {
      raw = ctx.sessionManager.getSessionId();
    } catch {
      errors += 1;
      return idSource.nextSessionId();
    }
    if (
      typeof raw === 'string' &&
      raw !== '' &&
      raw.length <= MAX_SESSION_ID_LENGTH &&
      !looksLikeSecret(raw)
    ) {
      return raw;
    }
    return idSource.nextSessionId();
  }

  function record(ctx: PiContext, build: (stamp: EventStamp) => CaptureEvent | null): boolean {
    if (sessionId === null || sequence === null) return false;
    const stamp: EventStamp = {
      sessionId,
      source: currentSource(),
      seq: sequence.current(),
      occurredAt: formatUtcTimestamp(clock.now()),
    };
    const event = build(stamp);
    if (event === null) {
      dropped += 1;
      noteLoss('redaction_refusal');
      return false;
    }
    if (!sink.enqueue(event)) {
      dropped += 1;
      noteLoss('queue_full');
      refreshStatus(ctx);
      return false;
    }
    sequence.advance();
    refreshStatus(ctx);
    return true;
  }

  function launchAutostart(ctx: PiContext, atGeneration: number): void {
    const autostart = deps.autostart;
    if (autostart === undefined) return;
    Promise.resolve()
      .then(() => autostart.start())
      .then(
        () => {
          if (!enabled || generation !== atGeneration || sessionId === null) return;
          refreshStatus(ctx);
        },
        () => {
          errors += 1;
        },
      );
  }

  function stopAutostart(): void {
    const autostart = deps.autostart;
    if (autostart === undefined) return;
    try {
      autostart.stop();
    } catch {
      errors += 1;
    }
  }

  function launchProbe(ctx: PiContext, atGeneration: number): void {
    const isCurrent = (): boolean => generation === atGeneration && enabled;
    Promise.resolve()
      .then(() => client.ready())
      .then(
        (result) => {
          if (!isCurrent()) return;
          probeDegraded = !result.ok;
          refreshStatus(ctx);
        },
        () => {
          errors += 1;
          if (!isCurrent()) return;
          probeDegraded = true;
          refreshStatus(ctx);
        },
      );
  }

  function launchPendingRefresh(ctx: PiContext, atGeneration: number): void {
    const pending = deps.pending;
    if (pending === undefined) return;
    Promise.resolve()
      .then(() => pending.refresh())
      .then(
        (summary) => {
          if (generation !== atGeneration) return;
          if (summary === null || summary.count <= 0) return;
          if (lastCtx !== null && status !== null) refreshStatus(lastCtx);
          safeUi(() =>
            ctx.ui.notify(`${summary.count} pending verdict(s): /mnemora:pending`, 'info'),
          );
        },
        () => {
          errors += 1;
        },
      );
  }

  function resetSessionIndex(): void {
    if (deps.sessionIndex === undefined) return;
    try {
      deps.sessionIndex.reset();
    } catch {
      errors += 1;
    }
  }

  function markSessionIndexCompacted(): void {
    if (deps.sessionIndex === undefined) return;
    try {
      deps.sessionIndex.markCompacted();
    } catch {
      errors += 1;
    }
  }

  function resetFirstTurn(): void {
    if (deps.firstTurn === undefined) return;
    try {
      deps.firstTurn.reset();
    } catch {
      errors += 1;
    }
  }

  function markFirstTurnCompacted(): void {
    if (deps.firstTurn === undefined) return;
    try {
      deps.firstTurn.markCompacted();
    } catch {
      errors += 1;
    }
  }

  function handleSessionStart(_payload: unknown, ctx: PiContext): void {
    resetSessionIndex();
    resetFirstTurn();
    sawSession = true;
    if (!enabled) {
      noteLoss('mode_off');
      clearReprobe();
      clearPeriodicFlush();
      lastCtx = null;
      applyStatus('off', ctx);
      if (disabledNotice && !disabledNotified) {
        disabledNotified = true;
        const reason = config.disabledReason ?? 'disabled';
        safeUi(() => ctx.ui.notify(`mnemora: off (${reason})`, 'info'));
      }
      return;
    }
    clearReprobe();
    clearPeriodicFlush();
    lastCtx = ctx;
    sessionId = resolveSessionId(ctx);
    sequence = sequenceFor(sessionId);
    compactionReported = false;
    generation += 1;
    const current = generation;
    record(ctx, buildSessionStarted);
    if (status === null) refreshStatus(ctx);
    schedulePeriodicFlush(ctx);
    launchAutostart(ctx, current);
    launchProbe(ctx, current);
    launchPendingRefresh(ctx, current);
    notifyCodeSessionStart(ctx);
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

  function handleToolEnd(payload: unknown, ctx: PiContext): void {
    if (!enabled) {
      noteLoss('mode_off');
      return;
    }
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
    const recorded = record(ctx, (stamp) =>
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
      if (record(ctx, (stamp) => buildFileChanged(stamp, pathRef))) {
        // A recorded file change arms the debounced background code sync
        // (S11, W9). Never awaited: the turn stays on its critical path.
        notifyCodeFileChanged();
      }
    }
  }

  function notifyCodeFileChanged(): void {
    const codeIndex = deps.codeIndex;
    if (codeIndex === undefined) return;
    try {
      codeIndex.onFileChanged();
    } catch {
      // The code index is fail-open and never blocks a turn.
    }
  }

  function notifyCodeSessionStart(ctx: PiContext): void {
    const codeIndex = deps.codeIndex;
    if (codeIndex === undefined) return;
    try {
      codeIndex.onSessionStart(ctx);
    } catch {
      // Fail-open.
    }
  }

  function notifyCodeShutdown(): void {
    const codeIndex = deps.codeIndex;
    if (codeIndex === undefined) return;
    try {
      codeIndex.onShutdown();
    } catch {
      // Fail-open.
    }
  }

  function handleBeforeCompaction(_payload: unknown, _ctx: PiContext): void {
    if (!enabled) return;
    compactionReported = false;
  }

  function handleCompaction(_payload: unknown, ctx: PiContext): void {
    markSessionIndexCompacted();
    markFirstTurnCompacted();
    if (!enabled) {
      noteLoss('mode_off');
      return;
    }
    if (compactionReported) return;
    compactionReported = true;
    record(ctx, buildSessionCompacted);
  }

  async function boundedFlush(ctx: PiContext): Promise<void> {
    const deadlineMs = config.limits.shutdownDeadlineMs;
    let timerStarted = false;
    let handle: unknown;
    try {
      const flushPromise = Promise.resolve()
        .then(() => (sink.close === undefined ? sink.flush(deadlineMs) : sink.close(deadlineMs)))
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
      // Both sinks share the one shutdown deadline, so the ledger never extends
      // the bounded shutdown past it.
      await Promise.race([
        Promise.all([flushPromise, flushSpend(deadlineMs)]).then(() => undefined),
        timeout,
      ]);
    } catch {
      errors += 1;
    } finally {
      if (timerStarted) timer.clearTimeout(handle);
      refreshStatus(ctx);
    }
  }

  async function handleShutdown(_payload: unknown, ctx: PiContext): Promise<void> {
    resetSessionIndex();
    resetFirstTurn();
    notifyCodeShutdown();
    const hadSession = sessionId !== null;
    const skipSessionEnd = !enabled && sawSession;
    sawSession = false;
    if (enabled && hadSession) {
      record(ctx, buildSessionEnded);
    } else if (skipSessionEnd) {
      noteLoss('mode_off');
    }
    // The sequence counters stay in the bounded table: a later resume/fork of
    // the same session id continues its sequence instead of restarting at 0.
    sessionId = null;
    sequence = null;
    compactionReported = false;
    generation += 1;
    lastCtx = null;
    clearReprobe();
    clearPeriodicFlush();
    if (enabled) {
      stopAutostart();
      await boundedFlush(ctx);
    }
    clearReprobe();
    clearPeriodicFlush();
    try {
      deps.loss?.persist();
    } catch {
      // A ledger write failure must never disturb shutdown.
    }
    status = null;
    lastStatusText = null;
    probeDegraded = false;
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

  if (deps.pending !== undefined) {
    try {
      deps.pending.subscribeChange(() => {
        if (lastCtx !== null && status !== null) refreshStatus(lastCtx);
      });
    } catch {
      errors += 1;
    }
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
    source: () => currentSource(),
  };
}
