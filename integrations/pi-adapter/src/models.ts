import { createHash, randomUUID } from 'node:crypto';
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
import type { HarnessModel, HarnessScopedModel, PiContext, ThinkingLevel } from './host';
import { looksLikeSecret } from './redact';

// Adapter-side model selection: role -> {model, thinking}. It lives in adapter
// configuration outside the memory database and never carries provider keys.
export type ModelRole = 'curator' | 'consultant';

export const MODEL_ROLES: readonly ModelRole[] = ['curator', 'consultant'];

export const MODEL_PROFILE_FILENAME = 'models.json';
export const MODEL_CONSENT_FILENAME = 'model-consent.json';

// Every level Pi defines, in ascending order (docs/models.md "Map thinking levels").
export const THINKING_LEVELS: readonly ThinkingLevel[] = [
  'off',
  'minimal',
  'low',
  'medium',
  'high',
  'xhigh',
  'max',
];

export interface ModelSelection {
  readonly model: string;
  readonly thinking: ThinkingLevel;
}

export type ModelProfiles = Partial<Record<ModelRole, ModelSelection>>;

// A corrupt adapter config file is reported instead of silently reset to empty:
// the loader returns what it could read plus the file it could not trust.
export interface LoadedModelProfiles {
  readonly profiles: ModelProfiles;
  readonly corrupt: boolean;
}

// Atomic config write: a unique temp file in the same directory, flushed, then
// renamed over the target so a crash never leaves a truncated config behind.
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

export interface ModelCatalogueEntry {
  readonly provider: string;
  readonly id: string;
  readonly reference: string;
  readonly model: HarnessModel;
  readonly pinnedThinking: ThinkingLevel | undefined;
}

export function modelReference(model: HarnessModel): string {
  return `${model.provider}/${model.id}`;
}

export function configHome(env: Record<string, string | undefined>): string {
  const xdg = env.XDG_CONFIG_HOME?.trim();
  if (xdg !== undefined && xdg !== '') return xdg;
  const home = env.HOME?.trim();
  return join(home === undefined || home === '' ? homedir() : home, '.config');
}

export function modelProfilesPath(env: Record<string, string | undefined>): string {
  return join(configHome(env), 'mnemora', MODEL_PROFILE_FILENAME);
}

export function modelConsentPath(env: Record<string, string | undefined>): string {
  return join(configHome(env), 'mnemora', MODEL_CONSENT_FILENAME);
}

// Mirrors Pi's supported-level rules: a non-reasoning model only offers "off";
// a null mapping hides a level and xhigh/max are opt-in.
export function supportedThinkingLevels(model: HarnessModel): readonly ThinkingLevel[] {
  if (model.reasoning !== true) return ['off'];
  return THINKING_LEVELS.filter((level) => {
    const mapped = model.thinkingLevelMap?.[level];
    if (mapped === null) return false;
    if (level === 'xhigh' || level === 'max') return mapped !== undefined;
    return true;
  });
}

export function clampThinkingLevel(model: HarnessModel, level: string): ThinkingLevel {
  const available = supportedThinkingLevels(model);
  if ((available as readonly string[]).includes(level)) return level as ThinkingLevel;
  const requestedIndex = THINKING_LEVELS.indexOf(level as ThinkingLevel);
  if (requestedIndex === -1) return available[0] ?? 'off';
  for (let index = requestedIndex; index < THINKING_LEVELS.length; index += 1) {
    const candidate = THINKING_LEVELS[index];
    if (candidate !== undefined && available.includes(candidate)) return candidate;
  }
  for (let index = requestedIndex - 1; index >= 0; index -= 1) {
    const candidate = THINKING_LEVELS[index];
    if (candidate !== undefined && available.includes(candidate)) return candidate;
  }
  return available[0] ?? 'off';
}

export function isThinkingLevel(value: unknown): value is ThinkingLevel {
  return typeof value === 'string' && (THINKING_LEVELS as readonly string[]).includes(value);
}

export function catalogueFromContext(ctx: PiContext): readonly ModelCatalogueEntry[] {
  const registry = ctx.modelRegistry;
  const scoped: readonly HarnessScopedModel[] = ctx.scopedModels ?? [];
  const entries: ModelCatalogueEntry[] = [];
  const seen = new Set<string>();
  const push = (model: HarnessModel, pinned: ThinkingLevel | undefined): void => {
    if (typeof model.provider !== 'string' || typeof model.id !== 'string') return;
    const reference = modelReference(model);
    if (reference.trim() === '' || looksLikeSecret(reference)) return;
    if (seen.has(reference)) return;
    seen.add(reference);
    entries.push({
      provider: model.provider,
      id: model.id,
      reference,
      model,
      pinnedThinking:
        pinned !== undefined && supportedThinkingLevels(model).includes(pinned)
          ? pinned
          : undefined,
    });
  };
  if (scoped.length > 0) {
    for (const entry of scoped) push(entry.model, entry.thinkingLevel);
    return entries;
  }
  if (registry?.getAvailable === undefined) return entries;
  for (const model of registry.getAvailable()) push(model, undefined);
  return entries;
}

function parseSelection(raw: unknown): ModelSelection | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null;
  const record = raw as Record<string, unknown>;
  // Only the exact shape is accepted: any key-carrying or unknown entry is ignored.
  for (const key of Object.keys(record)) {
    if (key !== 'model' && key !== 'thinking') return null;
  }
  const model = record.model;
  const thinking = record.thinking;
  if (typeof model !== 'string' || model.trim() === '') return null;
  if (model.includes('\n') || looksLikeSecret(model)) return null;
  if (!isThinkingLevel(thinking)) return null;
  return { model, thinking };
}

export function loadModelProfiles(env: Record<string, string | undefined>): LoadedModelProfiles {
  let raw: unknown;
  try {
    raw = JSON.parse(readFileSync(modelProfilesPath(env), 'utf8'));
  } catch (error) {
    const code = (error as NodeJS.ErrnoException | null)?.code;
    return { profiles: {}, corrupt: code !== 'ENOENT' };
  }
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return { profiles: {}, corrupt: true };
  }
  const record = raw as Record<string, unknown>;
  const profiles: Partial<Record<ModelRole, ModelSelection>> = {};
  let corrupt = false;
  for (const key of Object.keys(record)) {
    if (!(MODEL_ROLES as readonly string[]).includes(key)) corrupt = true;
  }
  for (const role of MODEL_ROLES) {
    if (record[role] === undefined) continue;
    const parsed = parseSelection(record[role]);
    // A key-carrying or malformed row is reported, never trusted or echoed.
    if (parsed === null) corrupt = true;
    else profiles[role] = parsed;
  }
  return { profiles, corrupt };
}

export function saveModelProfiles(
  env: Record<string, string | undefined>,
  profiles: ModelProfiles,
): void {
  const target = modelProfilesPath(env);
  const payload: Record<string, ModelSelection> = {};
  for (const role of MODEL_ROLES) {
    const selection = profiles[role];
    if (selection === undefined) continue;
    const parsed = parseSelection(selection);
    if (parsed === null) {
      throw new Error('model selection must not contain credential-like text');
    }
    payload[role] = parsed;
  }
  writeFileAtomic(target, `${JSON.stringify(payload, null, 2)}\n`);
}

export function formatModelProfiles(profiles: ModelProfiles): string {
  const lines = ['mnemora models'];
  for (const role of MODEL_ROLES) {
    const selection = profiles[role];
    lines.push(
      selection === undefined
        ? `${role}: off`
        : `${role}: ${selection.model} thinking=${selection.thinking}`,
    );
  }
  return lines.join('\n');
}

// The one-time disclosure: what leaves the machine when a harness model drafts.
export function curatorDisclosureText(provider: string, model: string): string {
  return (
    'Confirm that Mnemora may send the text of the memory under review, a few related ' +
    'candidates and up to 5 evidence excerpts of up to 500 characters each to provider ' +
    `'${provider}' with model '${model}' to draft reviewable memory proposals. ` +
    'Nothing is applied automatically.'
  );
}

function disclosureDigest(): string {
  return createHash('sha256').update(curatorDisclosureText('', ''), 'utf8').digest('hex');
}

interface ConsentEntry {
  readonly provider: string;
  readonly model: string;
}

export function isModelConfirmed(
  env: Record<string, string | undefined>,
  provider: string,
  model: string,
): { readonly confirmed: boolean; readonly corrupt: boolean } {
  let raw: unknown;
  try {
    raw = JSON.parse(readFileSync(modelConsentPath(env), 'utf8'));
  } catch (error) {
    const code = (error as NodeJS.ErrnoException | null)?.code;
    return { confirmed: false, corrupt: code !== 'ENOENT' };
  }
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return { confirmed: false, corrupt: true };
  }
  const entries = (raw as Record<string, unknown>).confirmations;
  if (!Array.isArray(entries)) return { confirmed: false, corrupt: true };
  const digest = disclosureDigest();
  const confirmed = entries.some((entry) => {
    if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) return false;
    const record = entry as Record<string, unknown>;
    return record.disclosure === digest && record.provider === provider && record.model === model;
  });
  return { confirmed, corrupt: false };
}

export function recordModelConfirmation(
  env: Record<string, string | undefined>,
  provider: string,
  model: string,
): void {
  const target = modelConsentPath(env);
  const existing: ConsentEntry[] = [];
  try {
    const raw: unknown = JSON.parse(readFileSync(target, 'utf8'));
    const entries =
      typeof raw === 'object' && raw !== null && !Array.isArray(raw)
        ? (raw as Record<string, unknown>).confirmations
        : undefined;
    if (Array.isArray(entries)) {
      const digest = disclosureDigest();
      for (const entry of entries) {
        if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) continue;
        const record = entry as Record<string, unknown>;
        if (
          record.disclosure === digest &&
          typeof record.provider === 'string' &&
          record.provider !== '' &&
          typeof record.model === 'string' &&
          record.model !== ''
        ) {
          existing.push({ provider: record.provider, model: record.model });
        }
      }
    }
  } catch {
    // An unreadable file means no confirmation existed; the new one replaces it.
  }
  if (!existing.some((item) => item.provider === provider && item.model === model)) {
    existing.push({ provider, model });
  }
  const digest = disclosureDigest();
  writeFileAtomic(
    target,
    `${JSON.stringify(
      {
        confirmations: existing.map((item) => ({
          provider: item.provider,
          model: item.model,
          disclosure: digest,
        })),
      },
      null,
      2,
    )}\n`,
  );
}
