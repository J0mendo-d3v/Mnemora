import { randomBytes, randomUUID } from 'node:crypto';

// Capture identity fixed by the adapter (docs/capture.md "Event model" and
// "Identifier rules"). The capture source carries a per-instance run nonce and
// an eviction epoch so (session_id, source, seq) never repeats across adapter
// instances (reload creates a new one) or sequence-counter evictions.
export const ADAPTER_SOURCE_PREFIX = 'pi-adapter';
export const ADAPTER_HARNESS = 'pi';
export const ADAPTER_ACTOR = 'developer';
export const FALLBACK_SESSION_PREFIX = 'pi-';

export const RUN_NONCE_LENGTH = 8;
// "pi-adapter." (11) + nonce (8) + "e" (1) + 12 epoch digits = 32, the backend
// source length limit (docs/capture.md "Limits").
export const MAX_EPOCH_DIGITS = 12;

// Injected source of the run nonce and of fallback session ids when the host
// session manager is unavailable.
export interface IdSource {
  nextSessionId(): string;
  nextRunNonce(): string;
}

export const systemIdSource: IdSource = {
  nextSessionId: () => `${FALLBACK_SESSION_PREFIX}${randomUUID()}`,
  nextRunNonce: () => randomBytes(RUN_NONCE_LENGTH / 2).toString('hex'),
};

// Run nonces are 8 lowercase hex characters: they satisfy the backend
// identifier alphabet and can never match a credential redaction pattern.
export function isValidRunNonce(value: string): boolean {
  return new RegExp(`^[0-9a-f]{${RUN_NONCE_LENGTH}}$`).test(value);
}

export function normalizeRunNonce(raw: string): string {
  const hex = raw.toLowerCase().replace(/[^0-9a-f]/g, '');
  return hex.slice(0, RUN_NONCE_LENGTH).padEnd(RUN_NONCE_LENGTH, '0');
}

// Source = "pi-adapter.<nonce>" plus "e<epoch>" once the per-instance session
// counter table has evicted a session (epoch is per instance, starting at 0).
export function adapterSource(runNonce: string, epoch: number): string {
  const base = `${ADAPTER_SOURCE_PREFIX}.${normalizeRunNonce(runNonce)}`;
  if (!Number.isInteger(epoch) || epoch <= 0) return base;
  const digits = String(epoch).slice(0, MAX_EPOCH_DIGITS);
  return `${base}e${digits}`;
}

// Per-session sequence: monotonically increasing from 0; (session_id, source,
// seq) is the idempotency key of the capture journal.
export interface SequenceCounter {
  readonly sessionId: string;
  current(): number;
  advance(): void;
}

export function createSequence(sessionId: string): SequenceCounter {
  let value = 0;
  return {
    sessionId,
    current: () => value,
    advance: () => {
      value += 1;
    },
  };
}
