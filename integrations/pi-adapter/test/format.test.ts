import { describe, expect, it } from 'vitest';
import type { Verdict } from '../src/contracts';
import {
  clipProposalText,
  clipText,
  errorKindFromReason,
  formatSnapshotSummary,
  formatVerdictLine,
  sanitizeTerminalText,
  TRUNCATION_LIMIT_BYTES,
  truncateText,
  utf8ByteLength,
} from '../src/format';
import { sampleSnapshot, sampleTimestamp, sampleVerdict } from './samples';

describe('truncateText', () => {
  it('returns text at or below the byte limit unchanged', () => {
    const exact = 'a'.repeat(TRUNCATION_LIMIT_BYTES);
    expect(utf8ByteLength(exact)).toBe(TRUNCATION_LIMIT_BYTES);
    expect(truncateText(exact)).toBe(exact);

    const shorter = 'hello world';
    expect(truncateText(shorter)).toBe(shorter);
  });

  it('cuts over-limit ASCII on a byte boundary and reports the omitted bytes', () => {
    const input = 'a'.repeat(TRUNCATION_LIMIT_BYTES + 1);
    const output = truncateText(input);
    const lines = output.split('\n');
    const marker = lines[lines.length - 1] ?? '';
    const kept = output.slice(0, output.length - marker.length - 1);

    expect(marker).toBe('[truncated: 1 bytes omitted; narrow the request]');
    expect(utf8ByteLength(kept)).toBe(TRUNCATION_LIMIT_BYTES);
    expect(lines.length).toBe(2);
  });

  it('never splits a multi-byte character and counts omitted bytes correctly', () => {
    // Each 'é' is two UTF-8 bytes and one UTF-16 code unit: the limit lands mid-pair.
    const input = 'é'.repeat(TRUNCATION_LIMIT_BYTES / 2 + 1);
    const output = truncateText(input);
    const marker = '[truncated: 2 bytes omitted; narrow the request]';
    const kept = output.slice(0, output.length - marker.length - 1);

    expect(output.endsWith(`\n${marker}`)).toBe(true);
    expect(utf8ByteLength(kept)).toBe(TRUNCATION_LIMIT_BYTES);
    expect(kept).not.toContain('\uFFFD');

    const emojiInput = 'a'.repeat(TRUNCATION_LIMIT_BYTES - 1) + '😀';
    const emojiOutput = truncateText(emojiInput);
    const emojiMarker = '[truncated: 4 bytes omitted; narrow the request]';
    const emojiKept = emojiOutput.slice(0, emojiOutput.length - emojiMarker.length - 1);
    expect(emojiOutput.endsWith(`\n${emojiMarker}`)).toBe(true);
    expect(utf8ByteLength(emojiKept)).toBe(TRUNCATION_LIMIT_BYTES - 1);
    expect(emojiKept).not.toContain('\uFFFD');
  });
});

describe('clipText', () => {
  it('collapses whitespace and caps length with an ellipsis', () => {
    expect(clipText('  a \n  b\tc  ', 20)).toBe('a b c');
    const long = 'x'.repeat(250);
    const clipped = clipText(long, 200);
    expect(clipped.length).toBe(200);
    expect(clipped.endsWith('…')).toBe(true);
    expect(clipText(long, 200).startsWith('x'.repeat(199))).toBe(true);
  });

  it('strips terminal escape sequences and neutralizes control characters', () => {
    const raw = '\u001b[31mred\u001b[0m\u001b]0;title\u0007\u0001ok';
    expect(clipText(raw, 100)).not.toContain('\u001b');
    expect(clipText(raw, 100)).not.toContain('\x07');
    expect(clipText(raw, 100)).toContain('red');
    expect(clipText(raw, 100)).toContain('ok');
    expect(truncateText(`\u001b[32mfine\u001b[0m\nnext`)).toBe('fine\nnext');
  });
});

describe('clipProposalText', () => {
  it('redacts credentials before clipping', () => {
    const secret = `${'s'}${'k-'}${'a'.repeat(20)}`;
    expect(clipProposalText(`note ${secret} tail`, 200)).toBe('note [REDACTED] tail');
    expect(clipProposalText(`config password=${'p'.repeat(12)}`, 200)).toBe(
      'config [REDACTED]',
    );
  });

  it('leaves ordinary ids, long words and prose with numbers unchanged', () => {
    const ordinary = [
      '123e4567-e89b-12d3-a456-426614174000',
      'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
      'supercalifragilisticexpialidocious',
      'The service retries 3 times over 12 minutes and uses 2 workers.',
    ];
    for (const text of ordinary) {
      expect(clipProposalText(text, 200)).toBe(text);
    }
  });
});

describe('sanitizeTerminalText', () => {
  it('normalizes CRLF to LF and neutralizes bare CR and other controls', () => {
    expect(sanitizeTerminalText('first\r\nsecond')).toBe('first\nsecond');
    expect(sanitizeTerminalText('a\u001b[31mb\u001b[0m\r\nc')).toBe('ab\nc');
    expect(sanitizeTerminalText('safe\rEVIL')).toBe('safe?EVIL');
    expect(sanitizeTerminalText('safe\rEVIL')).not.toContain('\r');
    expect(sanitizeTerminalText('a\x0bb\x0cc\x08d\x0ae\tf\x7fg')).toBe(
      'a?b?c?d\ne\tf?g',
    );
    expect(truncateText('win\r\nline')).toBe('win\nline');
    expect(truncateText('safe\rEVIL')).toBe('safe?EVIL');
    expect(clipText('win\r\nline', 100)).toBe('win line');
    expect(clipText('safe\rEVIL', 100)).toBe('safe?EVIL');
  });
});

describe('formatSnapshotSummary', () => {
  it('renders counts, bounded modified files, failures, compactions and pending verdicts', () => {
    const snapshot = {
      ...sampleSnapshot,
      event_counts: { TOOL_EXECUTED: 2, SESSION_STARTED: 1 },
      tool_counts: { read: 2 },
      tool_failure_counts: { write: 1 },
      modified_files: ['a.ts', 'b.ts'],
      modified_files_total: 12,
      compaction_count: 1,
      pending_verdicts: 3,
    };
    const text = formatSnapshotSummary(snapshot);
    expect(text).toContain('capture snapshot sess-1');
    expect(text).toContain('events: 3 (SESSION_STARTED=1, TOOL_EXECUTED=2)');
    expect(text).toContain('tools: read=2');
    expect(text).toContain('tool failures: write=1');
    expect(text).toContain('modified files: 12 total (showing 2)');
    expect(text).toContain('- a.ts');
    expect(text).toContain('compactions: 1');
    expect(text).toContain('pending verdicts: 3');
  });

  it('caps the modified file list at ten entries and prints none for empty maps', () => {
    const files = Array.from({ length: 15 }, (_, index) => `src/f${index}.ts`);
    const text = formatSnapshotSummary({
      ...sampleSnapshot,
      tool_counts: {},
      tool_failure_counts: {},
      modified_files: files,
      modified_files_total: 15,
    });
    expect(text.match(/^- /gm)?.length).toBe(10);
    expect(text).not.toContain('- src/f10.ts');
    expect(text).toContain('tools: none');
    expect(text).toContain('tool failures: none');
    expect(text).toContain('modified files: 15 total (showing 10)');
  });
});

describe('errorKindFromReason', () => {
  it('extracts the kind prefix and falls back to none', () => {
    expect(errorKindFromReason('unavailable: service unavailable')).toBe('unavailable');
    expect(errorKindFromReason('conflict')).toBe('conflict');
    expect(errorKindFromReason('   ')).toBe('none');
    expect(errorKindFromReason(null)).toBe('none');
    expect(errorKindFromReason(undefined)).toBe('none');
  });
});

describe('formatVerdictLine', () => {
  it('lists id, impact, intervention, created time and a 200-char recommendation', () => {
    const verdict = {
      ...sampleVerdict,
      impact: 'LOW',
      intervention_level: 'OBSERVATION',
      dictamen: {
        ...sampleVerdict.dictamen,
        recommendation: `  warn\n${'r'.repeat(260)}  `,
      },
    } as Verdict;
    const line = formatVerdictLine(verdict);
    expect(line).toContain('- ver-1');
    expect(line).toContain('[LOW/OBSERVATION]');
    expect(line).toContain(sampleTimestamp);
    const recommendation = line.split(': ').slice(1).join(': ');
    expect(recommendation.length).toBe(200);
    expect(recommendation).not.toContain('\n');
  });
});
