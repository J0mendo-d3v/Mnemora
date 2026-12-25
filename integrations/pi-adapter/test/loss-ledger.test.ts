import { chmodSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  formatLossStatus,
  LOSS_LEDGER_FILENAME,
  LOSS_REASONS,
  LossLedger,
  lossLedgerPath,
} from '../src/loss-ledger';
import { FakeTime } from './fake-time';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';

const HOUR = 3_600_000;

let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
});

function ledgerPath(): string {
  return lossLedgerPath({});
}

describe('LossLedger counters', () => {
  it('counts by reason and rolls buckets out of the 24 hour window', async () => {
    const clock = new FakeTime();
    const ledger = new LossLedger({ env: {}, clock });

    ledger.record('queue_full');
    ledger.record('queue_full', 2);
    ledger.record('send_failure');
    expect(ledger.summary()).toEqual({
      total: 4,
      reasons: [
        { reason: 'queue_full', count: 3 },
        { reason: 'send_failure', count: 1 },
      ],
      corrupt: false,
    });

    await clock.advance(23 * HOUR);
    expect(ledger.summary().total).toBe(4);
    ledger.record('circuit_open');

    await clock.advance(HOUR);
    expect(ledger.summary()).toEqual({
      total: 1,
      reasons: [{ reason: 'circuit_open', count: 1 }],
      corrupt: false,
    });
  });

  it('ignores non-positive counts and saturates at a safe integer', () => {
    const clock = new FakeTime();
    const ledger = new LossLedger({ env: {}, clock });
    ledger.record('queue_full', 0);
    ledger.record('queue_full', -5);
    ledger.record('queue_full', Number.NaN);
    expect(ledger.summary().total).toBe(0);
    ledger.record('queue_full', Number.MAX_SAFE_INTEGER);
    ledger.record('queue_full', Number.MAX_SAFE_INTEGER);
    expect(ledger.summary().reasons[0]?.count).toBe(Number.MAX_SAFE_INTEGER);
  });

  it('persists counts only with mode 0600 and round-trips', () => {
    const clock = new FakeTime();
    const ledger = new LossLedger({ env: {}, clock });
    ledger.record('queue_full', 2);
    ledger.record('redaction_refusal');
    ledger.persist();

    const path = ledgerPath();
    expect(path).toBe(join(home!.dir, '.local', 'share', 'mnemora', LOSS_LEDGER_FILENAME));
    const raw = readFileSync(path, 'utf8');
    expect(JSON.parse(raw)).toEqual({
      version: 1,
      reasons: { queue_full: { '0': 2 }, redaction_refusal: { '0': 1 } },
    });
    const tokens = raw.match(/[A-Za-z_]+|\d+/g) ?? [];
    const allowed = new Set(['version', 'reasons', ...LOSS_REASONS]);
    for (const token of tokens) {
      expect(/^\d+$/.test(token) || allowed.has(token), token).toBe(true);
    }
    expect(statSync(path).mode & 0o777).toBe(0o600);

    const reloaded = new LossLedger({ env: {}, clock });
    expect(reloaded.summary()).toEqual({
      total: 3,
      reasons: [
        { reason: 'queue_full', count: 2 },
        { reason: 'redaction_refusal', count: 1 },
      ],
      corrupt: false,
    });
  });

  it('reports a corrupt file instead of silently resetting it', () => {
    const clock = new FakeTime();
    const path = ledgerPath();
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, '{not json', 'utf8');

    const ledger = new LossLedger({ env: {}, clock });
    expect(ledger.summary()).toEqual({ total: 0, reasons: [], corrupt: true });
    ledger.record('queue_full');
    ledger.persist();
    expect(readFileSync(path, 'utf8')).toBe('{not json');
    expect(formatLossStatus(ledger.summary())).toBe(
      'capture_loss: 1 lost in 24h (queue_full 1); ledger corrupt (fix or remove loss-ledger.json)',
    );
    expect(formatLossStatus(new LossLedger({ env: {}, clock }).summary())).toBe(
      'capture_loss: ledger corrupt (fix or remove loss-ledger.json)',
    );
  });

  it('treats any malformed shape as corrupt', () => {
    const clock = new FakeTime();
    const path = ledgerPath();
    mkdirSync(dirname(path), { recursive: true });
    const shapes = [
      '[]',
      '{"version":1}',
      '{"version":2,"reasons":{}}',
      '{"version":1,"reasons":{"unknown":{}}}',
      '{"version":1,"reasons":{"queue_full":{"0":-1}}}',
      '{"version":1,"reasons":{"queue_full":{"abc":1}}}',
      '{"version":1,"reasons":{"queue_full":{"0":1.5}}}',
      '{"version":1,"reasons":{"queue_full":[]}}',
    ];
    for (const shape of shapes) {
      writeFileSync(path, shape, 'utf8');
      expect(new LossLedger({ env: {}, clock }).summary(), shape).toEqual({
        total: 0,
        reasons: [],
        corrupt: true,
      });
    }
  });

  it('keeps at most 24 hourly buckets per reason when loading a large file', async () => {
    const clock = new FakeTime();
    const buckets: Record<string, number> = {};
    for (let hour = 0; hour < 48; hour += 1) buckets[String(hour * HOUR)] = 1;
    const path = ledgerPath();
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, JSON.stringify({ version: 1, reasons: { queue_full: buckets } }), 'utf8');

    await clock.advance(47 * HOUR);
    const ledger = new LossLedger({ env: {}, clock });
    expect(ledger.summary()).toEqual({
      total: 24,
      reasons: [{ reason: 'queue_full', count: 24 }],
      corrupt: false,
    });
    ledger.record('queue_full');
    ledger.persist();
    const saved = JSON.parse(readFileSync(path, 'utf8')) as {
      reasons: { queue_full: Record<string, number> };
    };
    expect(Object.keys(saved.reasons.queue_full)).toHaveLength(24);
  });

  it('never throws from record, summary or persist when the path is unusable', () => {
    const clock = new FakeTime();
    const dataDir = dirname(ledgerPath());
    mkdirSync(dirname(dataDir), { recursive: true });
    writeFileSync(dataDir, 'not a directory', 'utf8');

    const ledger = new LossLedger({ env: {}, clock });
    expect(() => ledger.record('queue_full')).not.toThrow();
    expect(() => ledger.summary()).not.toThrow();
    expect(() => ledger.persist()).not.toThrow();
    expect(ledger.summary().corrupt).toBe(true);
  });

  it('never throws when persist cannot write the file', () => {
    const clock = new FakeTime();
    const ledger = new LossLedger({ env: {}, clock });
    ledger.record('queue_full');
    const share = join(home!.dir, '.local', 'share');
    mkdirSync(share, { recursive: true });
    chmodSync(share, 0o500);
    try {
      expect(() => ledger.persist()).not.toThrow();
    } finally {
      chmodSync(share, 0o700);
    }
  });
});

describe('formatLossStatus', () => {
  it('returns null when nothing was lost and the ledger is sound', () => {
    expect(formatLossStatus({ total: 0, reasons: [], corrupt: false })).toBeNull();
  });

  it('shows the total and the top three reasons with a pointer for the rest', () => {
    const summary = {
      total: 21,
      reasons: [
        { reason: 'queue_full' as const, count: 6 },
        { reason: 'send_failure' as const, count: 5 },
        { reason: 'circuit_open' as const, count: 4 },
        { reason: 'backend_unreachable' as const, count: 3 },
        { reason: 'mode_off' as const, count: 2 },
        { reason: 'redaction_refusal' as const, count: 1 },
      ],
      corrupt: false,
    };
    const line = formatLossStatus(summary);
    expect(line).toBe(
      'capture_loss: 21 lost in 24h (queue_full 6, send_failure 5, circuit_open 4, +3 more)',
    );
    expect(line!.length).toBeLessThanOrEqual(120);
  });

  it('shows a corrupt ledger on its own when nothing was lost', () => {
    expect(formatLossStatus({ total: 0, reasons: [], corrupt: true })).toBe(
      'capture_loss: ledger corrupt (fix or remove loss-ledger.json)',
    );
  });
});

// S8: the documented budgets are pinned here and fail when exceeded.
const STATUS_LINE_CHAR_BUDGET = 120;
const LEDGER_FILE_BYTE_BUDGET = 4096;

describe('capture loss ledger declared budgets', () => {
  it('keeps the status line within 120 characters for any combination of reasons', () => {
    const all = LOSS_REASONS.map((reason) => ({ reason, count: 1_000_000 }));
    for (let shown = 0; shown <= all.length; shown += 1) {
      if (shown === 0) continue;
      const summary = {
        total: shown * 1_000_000,
        reasons: all.slice(0, shown),
        corrupt: shown % 2 === 1,
      };
      const line = formatLossStatus(summary);
      expect(line).not.toBeNull();
      expect(line!.length, line!).toBeLessThanOrEqual(STATUS_LINE_CHAR_BUDGET);
    }
  });

  it('keeps the persisted counts file within 4096 bytes when every bucket is full', async () => {
    const clock = new FakeTime();
    const ledger = new LossLedger({ env: {}, clock });
    for (let hour = 0; hour < 24; hour += 1) {
      for (const reason of LOSS_REASONS) ledger.record(reason, 999_999);
      await clock.advance(HOUR);
    }
    ledger.record('queue_full', 999_999);
    ledger.persist();
    const bytes = Buffer.byteLength(readFileSync(ledgerPath(), 'utf8'), 'utf8');
    expect(bytes).toBeGreaterThan(0);
    expect(bytes).toBeLessThanOrEqual(LEDGER_FILE_BYTE_BUDGET);
  });
});
