import { MAX_SESSION_ID_LENGTH } from '../events';
import type { PiContext } from '../host';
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
    // Session manager unavailable: no active session id.
  }
  return null;
}

// Tool actions that address a session never invent one: without a usable host
// session id the caller must report the missing session instead of guessing.
export function resolveToolSessionId(ctx: PiContext): string | null {
  return readSessionId(ctx);
}
