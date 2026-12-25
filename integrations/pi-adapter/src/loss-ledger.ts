import { randomUUID } from 'node:crypto';
import {
  closeSync,
  fsyncSync,
  mkdirSync,
  openSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { systemClock, type Clock } from './time';

// Capture loss ledger: bounded counts by reason and hour window, persisted as
// counts only in the adapter data directory. No event content, path, session id
// or text ever enters this file, and nothing here may throw into the host.
export type LossReason =
  | 'queue_full'
  | 'circuit_open'
  | 'backend_unreachable'
  | 'send_failure'
  | 'redaction_refusal'
  | 'mode_off';

export const LOSS_REASONS: readonly LossReason[] = [
  'queue_full',
  'circuit_open',
  'backend_unreachable',
  'send_failure',
  'redaction_refusal',
  'mode_off',
];

export const LOSS_LEDGER_FILENAME = 'loss-ledger.json';
export const LOSS_WINDOW_HOURS = 24;

const LEDGER_VERSION = 1;
const BUCKET_MS = 3_600_000;
const MAX_BUCKETS = LOSS_WINDOW_HOURS;
const MAX_TOP_REASONS = 3;
const MAX_STATUS_CHARS = 120;
const CORRUPT_SUFFIX = `ledger corrupt (fix or remove ${LOSS_LEDGER_FILENAME})`;

export interface LossReasonCount {
  readonly reason: LossReason;
  readonly count: number;
}

export interface LossSummary {
  readonly total: number;
  readonly reasons: readonly LossReasonCount[];
  readonly corrupt: boolean;
}

export interface LossRecorder {
  record(reason: LossReason, count?: number): void;
}

export interface LossSummarySource {
  summary(): LossSummary;
}

export interface LossLedgerHandle extends LossRecorder, LossSummarySource {
  persist(): void;
}

export interface LossLedgerOptions {
  readonly env?: Record<string, string | undefined>;
  readonly clock?: Clock;
}

type BucketMap = Map<number, number>;
type ReasonBuckets = Map<LossReason, BucketMap>;

// Mirrors the adapter data directory used by the local token file: the parent
// of MNEMORA_DATABASE_PATH or `~/.local/share/mnemora` by default.
function dataDir(env: Record<string, string | undefined>): string {
  const databasePath = env.MNEMORA_DATABASE_PATH;
  if (databasePath !== undefined) return dirname(databasePath);
  const home = env.HOME !== undefined && env.HOME.trim() !== '' ? env.HOME : homedir();
  return join(home, '.local', 'share', 'mnemora');
}

export function lossLedgerPath(env: Record<string, string | undefined>): string {
  return join(dataDir(env), LOSS_LEDGER_FILENAME);
}

function bucketOf(ms: number): number {
  return Math.floor(ms / BUCKET_MS) * BUCKET_MS;
}

function prune(buckets: ReasonBuckets, now: number): void {
  const oldest = bucketOf(now) - (MAX_BUCKETS - 1) * BUCKET_MS;
  for (const [reason, map] of buckets) {
    for (const key of [...map.keys()]) {
      if (!Number.isFinite(key) || key < oldest) map.delete(key);
    }
    while (map.size > MAX_BUCKETS) {
      const oldestKey = Math.min(...map.keys());
      map.delete(oldestKey);
    }
    if (map.size === 0) buckets.delete(reason);
  }
}

function isReason(value: string): value is LossReason {
  return (LOSS_REASONS as readonly string[]).includes(value);
}

function parseCount(value: unknown): number | null {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) return null;
  return value;
}

function parseBuckets(raw: unknown): BucketMap | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null;
  const map: BucketMap = new Map();
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    if (!/^\d+$/.test(key)) return null;
    const bucket = Number(key);
    if (!Number.isSafeInteger(bucket) || bucket < 0 || bucket % BUCKET_MS !== 0) return null;
    const count = parseCount(value);
    if (count === null) return null;
    map.set(bucket, count);
  }
  return map;
}

function parseLedger(raw: unknown): ReasonBuckets | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null;
  const record = raw as Record<string, unknown>;
  for (const key of Object.keys(record)) {
    if (key !== 'version' && key !== 'reasons') return null;
  }
  if (record.version !== LEDGER_VERSION) return null;
  const reasons = record.reasons;
  if (typeof reasons !== 'object' || reasons === null || Array.isArray(reasons)) return null;
  const buckets: ReasonBuckets = new Map();
  for (const [key, value] of Object.entries(reasons as Record<string, unknown>)) {
    if (!isReason(key)) return null;
    const parsed = parseBuckets(value);
    if (parsed === null) return null;
    if (parsed.size > 0) buckets.set(key, parsed);
  }
  return buckets;
}

function serialize(buckets: ReasonBuckets): string {
  const reasons: Record<string, Record<string, number>> = {};
  for (const reason of LOSS_REASONS) {
    const map = buckets.get(reason);
    if (map === undefined || map.size === 0) continue;
    const sorted: Record<string, number> = {};
    for (const key of [...map.keys()].sort((left, right) => left - right)) {
      sorted[String(key)] = map.get(key) ?? 0;
    }
    reasons[reason] = sorted;
  }
  return `${JSON.stringify({ version: LEDGER_VERSION, reasons }, null, 2)}\n`;
}

// Atomic write: a unique temp file in the same directory, flushed, then renamed
// over the target so a crash never leaves a truncated ledger behind.
function writeFileAtomic(target: string, contents: string): void {
  mkdirSync(dirname(target), { recursive: true });
  const temp = `${target}.${process.pid}.${randomUUID()}.tmp`;
  const fd = openSync(temp, 'wx', 0o600);
  try {
    writeFileSync(fd, contents, { encoding: 'utf8' });
    fsyncSync(fd);
  } finally {
    closeSync(fd);
  }
  renameSync(temp, target);
}

export class LossLedger implements LossLedgerHandle {
  private readonly clock: Clock;
  private readonly path: string;
  private readonly buckets: ReasonBuckets = new Map();
  private corrupt = false;

  constructor(options: LossLedgerOptions = {}) {
    this.clock = options.clock ?? systemClock;
    this.path = lossLedgerPath(options.env ?? process.env);
    this.load();
  }

  private load(): void {
    let raw: unknown;
    try {
      raw = JSON.parse(readFileSync(this.path, 'utf8'));
    } catch (error) {
      const code = (error as NodeJS.ErrnoException | null)?.code;
      if (code !== 'ENOENT') this.corrupt = true;
      return;
    }
    const parsed = parseLedger(raw);
    if (parsed === null) {
      this.corrupt = true;
      return;
    }
    for (const [reason, map] of parsed) this.buckets.set(reason, map);
  }

  // Counts one or more lost capture events. Never throws and never touches disk.
  record(reason: LossReason, count = 1): void {
    try {
      if (!Number.isFinite(count)) return;
      const amount = Math.floor(count);
      if (!Number.isSafeInteger(amount) || amount <= 0) return;
      if (!isReason(reason)) return;
      const bucket = bucketOf(this.clock.now());
      let map = this.buckets.get(reason);
      if (map === undefined) {
        map = new Map();
        this.buckets.set(reason, map);
      }
      const current = map.get(bucket) ?? 0;
      map.set(bucket, Math.min(Number.MAX_SAFE_INTEGER, current + amount));
    } catch {
      // A ledger failure must never disturb capture.
    }
  }

  summary(): LossSummary {
    try {
      prune(this.buckets, this.clock.now());
      let total = 0;
      const reasons: LossReasonCount[] = [];
      for (const [reason, map] of this.buckets) {
        let count = 0;
        for (const value of map.values()) count += value;
        if (count <= 0) continue;
        total += count;
        reasons.push({ reason, count: Math.min(Number.MAX_SAFE_INTEGER, count) });
      }
      reasons.sort((left, right) =>
        right.count !== left.count
          ? right.count - left.count
          : left.reason < right.reason
            ? -1
            : left.reason > right.reason
              ? 1
              : 0,
      );
      return { total: Math.min(Number.MAX_SAFE_INTEGER, total), reasons, corrupt: this.corrupt };
    } catch {
      return { total: 0, reasons: [], corrupt: true };
    }
  }

  // Writes the counts only when something was lost. A corrupt file is reported,
  // never silently replaced, so nothing is written over it.
  persist(): void {
    try {
      if (this.corrupt) return;
      prune(this.buckets, this.clock.now());
      const summary = this.summary();
      if (summary.total === 0) return;
      writeFileAtomic(this.path, serialize(this.buckets));
    } catch {
      // A ledger write failure must never disturb shutdown or a hook.
    }
  }
}

function reasonText(counts: readonly LossReasonCount[]): string {
  return counts.map((entry) => `${entry.reason} ${entry.count}`).join(', ');
}

// Operator-visible line for /mnemora:status; null when nothing was lost and the
// file is sound. Bounded to MAX_STATUS_CHARS by trimming the shown reasons.
export function formatLossStatus(summary: LossSummary): string | null {
  if (summary.total <= 0 && !summary.corrupt) return null;
  const suffix = summary.corrupt ? `; ${CORRUPT_SUFFIX}` : '';
  if (summary.total <= 0) return `capture_loss: ${CORRUPT_SUFFIX}`;
  const build = (shown: readonly LossReasonCount[], more: number): string => {
    const parts = [reasonText(shown)];
    if (more > 0) parts.push(`+${more} more`);
    return `capture_loss: ${summary.total} lost in ${LOSS_WINDOW_HOURS}h (${parts.join(', ')})${suffix}`;
  };
  let shownCount = Math.min(MAX_TOP_REASONS, summary.reasons.length);
  for (;;) {
    const shown = summary.reasons.slice(0, shownCount);
    const more = summary.reasons.length - shown.length;
    const line = build(shown, more);
    if (line.length <= MAX_STATUS_CHARS) return line;
    if (shownCount === 0) {
      return `capture_loss: ${summary.total} lost in ${LOSS_WINDOW_HOURS}h${suffix}`;
    }
    shownCount -= 1;
  }
}
