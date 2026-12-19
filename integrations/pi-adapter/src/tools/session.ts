import { MAX_SESSION_ID_LENGTH } from '../events';
import type { PiContext } from '../host';
import type { IdSource } from '../ids';
import { looksLikeSecret } from '../redact';

export function readSessionId(ctx: PiContext): string | null {
  try {
    const raw: unknown = ctx.sessionManager.getSessionId();
    if (
      typeof raw === 'string' &&
      raw !== '' &&
      raw.length <= MAX_SESSION_ID_LENGTH &&
      !looksLikeSecret(raw)
    ) {
      return raw;
    }
  } catch {
    // Session manager unavailable: fall back to a generated id.
  }
  return null;
}

export function resolveToolSessionId(ctx: PiContext, idSource: IdSource): string {
  const existing = readSessionId(ctx);
  if (existing !== null) return existing;
  return idSource.nextSessionId();
}
