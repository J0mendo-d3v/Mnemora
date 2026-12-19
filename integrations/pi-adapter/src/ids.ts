import { randomUUID } from 'node:crypto';

// Capture identity fixed by the adapter (docs/capture.md "Event model").
export const ADAPTER_SOURCE = 'pi-adapter';
export const ADAPTER_HARNESS = 'pi';
export const ADAPTER_ACTOR = 'developer';
export const FALLBACK_SESSION_PREFIX = 'pi-';

// Source of fallback session ids when the host session manager is unavailable.
export interface IdSource {
  nextSessionId(): string;
}

export const systemIdSource: IdSource = {
  nextSessionId: () => `${FALLBACK_SESSION_PREFIX}${randomUUID()}`,
};

// Per-session sequence: monotonically increasing from 0; (session_id, source, seq)
// is the idempotency key of the capture journal.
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
