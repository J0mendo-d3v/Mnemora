import { looksLikeSecret, sanitizePath } from '../redact';

export class InputError extends Error {}

export const MAX_QUERY_CHARS = 500;
export const MAX_CONTENT_CHARS = 2000;
export const MAX_ID_CHARS = 128;
export const MAX_EVIDENCE_REF_CHARS = 256;
export const LIMIT_MIN = 1;
export const LIMIT_MAX = 20;
export const LIMIT_DEFAULT = 5;
export const MAX_QUESTION_CHARS = 4000;
export const MAX_ALTERNATIVES = 10;
export const MAX_ALTERNATIVE_TITLE_CHARS = 200;
export const MAX_ALTERNATIVE_DESCRIPTION_CHARS = 2000;
export const MAX_SYMBOL_CHARS = 512;
export const MAX_PATHS = 20;
export const MAX_REASON_CHARS = 1000;

export const ID_PATTERN_SOURCE = '^[A-Za-z0-9][A-Za-z0-9._:-]*$';
const ID_PATTERN = new RegExp(ID_PATTERN_SOURCE);
// Control characters except tab, newline and carriage return.
const CONTROL_CHARS = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/;

export type Params = Readonly<Record<string, unknown>>;

export function asParams(raw: unknown): Params {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    throw new InputError('parameters must be an object');
  }
  return raw as Record<string, unknown>;
}

export function rejectUnknown(params: Params, allowed: readonly string[]): void {
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined) continue;
    if (!allowed.includes(key)) throw new InputError(`unexpected field "${key}"`);
  }
}

export function readAction(params: Params, actions: readonly string[]): string {
  const raw = params.action;
  if (typeof raw !== 'string' || !actions.includes(raw)) {
    throw new InputError(`action must be one of ${actions.join(', ')}`);
  }
  return raw;
}

export function readRequiredString(params: Params, field: string, maxLength: number): string {
  const raw = params[field];
  if (typeof raw !== 'string') throw new InputError(`${field} is required and must be a string`);
  const trimmed = raw.trim();
  if (trimmed.length === 0) throw new InputError(`${field} must not be empty`);
  if (trimmed.length > maxLength) {
    throw new InputError(`${field} must be at most ${maxLength} characters`);
  }
  if (CONTROL_CHARS.test(trimmed)) {
    throw new InputError(`${field} must not contain control characters`);
  }
  return trimmed;
}

export function readOptionalString(
  params: Params,
  field: string,
  maxLength: number,
): string | undefined {
  const raw = params[field];
  if (raw === undefined) return undefined;
  if (typeof raw !== 'string') throw new InputError(`${field} must be a string`);
  const trimmed = raw.trim();
  if (trimmed.length > maxLength) {
    throw new InputError(`${field} must be at most ${maxLength} characters`);
  }
  if (CONTROL_CHARS.test(trimmed)) {
    throw new InputError(`${field} must not contain control characters`);
  }
  return trimmed;
}

export function rejectSecret(field: string, value: string): void {
  if (looksLikeSecret(value)) throw new InputError(`${field} looks like a secret`);
}

export function readQuery(params: Params, field = 'query'): string {
  const value = readRequiredString(params, field, MAX_QUERY_CHARS);
  rejectSecret(field, value);
  return value;
}

export function readSymbol(params: Params, field = 'symbol'): string {
  const value = readRequiredString(params, field, MAX_SYMBOL_CHARS);
  rejectSecret(field, value);
  return value;
}

export function readId(params: Params, field: string): string {
  const value = readRequiredString(params, field, MAX_ID_CHARS);
  if (!ID_PATTERN.test(value)) throw new InputError(`${field} has an invalid format`);
  rejectSecret(field, value);
  return value;
}

export function isValidId(value: string): boolean {
  return value.length <= MAX_ID_CHARS && ID_PATTERN.test(value) && !looksLikeSecret(value);
}

export function readLimit(params: Params): number {
  const raw = params.limit;
  if (raw === undefined) return LIMIT_DEFAULT;
  if (typeof raw !== 'number' || !Number.isInteger(raw) || raw < LIMIT_MIN || raw > LIMIT_MAX) {
    throw new InputError(`limit must be an integer between ${LIMIT_MIN} and ${LIMIT_MAX}`);
  }
  return raw;
}

export function readEnum<T extends string>(
  params: Params,
  field: string,
  allowed: readonly T[],
  fallback?: T,
): T {
  const raw = params[field];
  if (raw === undefined) {
    if (fallback !== undefined) return fallback;
    throw new InputError(`${field} is required and must be one of ${allowed.join(', ')}`);
  }
  if (typeof raw !== 'string' || !(allowed as readonly string[]).includes(raw)) {
    throw new InputError(`${field} must be one of ${allowed.join(', ')}`);
  }
  return raw as T;
}

export function readPaths(params: Params, field = 'paths'): readonly string[] {
  const raw = params[field];
  if (raw === undefined) return [];
  if (!Array.isArray(raw)) throw new InputError(`${field} must be an array of relative paths`);
  if (raw.length > MAX_PATHS) {
    throw new InputError(`${field} must have at most ${MAX_PATHS} entries`);
  }
  const paths: string[] = [];
  for (const item of raw) {
    if (typeof item !== 'string') throw new InputError(`${field} entries must be strings`);
    const sanitized = sanitizePath(item.trim());
    if (sanitized === null) {
      throw new InputError(`${field} entries must be relative paths without ".." segments`);
    }
    if (looksLikeSecret(sanitized)) throw new InputError(`${field} entry looks like a secret`);
    paths.push(sanitized);
  }
  return paths;
}

export function readObservationContent(params: Params): string {
  const value = readRequiredString(params, 'content', MAX_CONTENT_CHARS);
  if (looksLikeSecret(value)) {
    throw new InputError('content looks like a secret and cannot be ingested');
  }
  return value;
}

export function readEvidenceRef(params: Params): string {
  const value = readRequiredString(params, 'evidence_ref', MAX_EVIDENCE_REF_CHARS);
  if (looksLikeSecret(value)) {
    throw new InputError('evidence_ref looks like a secret and cannot be ingested');
  }
  return value;
}

export function readAlternatives(
  params: Params,
): readonly { readonly id: string; readonly title: string; readonly description: string }[] {
  const raw = params.alternatives;
  if (raw === undefined) return [];
  if (!Array.isArray(raw)) throw new InputError('alternatives must be an array');
  if (raw.length > MAX_ALTERNATIVES) {
    throw new InputError(`alternatives must have at most ${MAX_ALTERNATIVES} entries`);
  }
  const result: { id: string; title: string; description: string }[] = [];
  raw.forEach((item, index) => {
    if (typeof item !== 'object' || item === null || Array.isArray(item)) {
      throw new InputError('alternatives entries must be objects');
    }
    const entry = item as Record<string, unknown>;
    for (const key of Object.keys(entry)) {
      if (key !== 'title' && key !== 'description' && entry[key] !== undefined) {
        throw new InputError(`alternatives entry has unexpected field "${key}"`);
      }
    }
    const title = readRequiredString(entry, 'title', MAX_ALTERNATIVE_TITLE_CHARS);
    rejectSecret(`alternatives[${index}].title`, title);
    const description = readOptionalString(entry, 'description', MAX_ALTERNATIVE_DESCRIPTION_CHARS);
    if (description !== undefined) {
      rejectSecret(`alternatives[${index}].description`, description);
    }
    result.push({ id: `alt-${index + 1}`, title, description: description ?? '' });
  });
  return result;
}
