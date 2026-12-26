import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { resolveProjectIdentity, sanitizeProjectId } from './project-id';

export { sanitizeProjectId };

export const CONFIG_DEFAULTS = {
  url: 'http://127.0.0.1:8000',
  batchSize: 20,
  queueSize: 500,
  flushIntervalMs: 2000,
  requestTimeoutMs: 2000,
  shutdownDeadlineMs: 1500,
  autostartIdleSeconds: 300,
  autoIndexDebounceSeconds: 20,
  autoIndexMinIntervalSeconds: 60,
} as const;

export type AdapterMode = 'observer' | 'off';

export type ConfigDisabledReason =
  | 'invalid-mode'
  | 'mode-off'
  | 'invalid-token'
  | 'invalid-url'
  | 'url-credentials'
  | 'unsupported-scheme'
  | 'remote-host-refused'
  | 'remote-requires-https'
  | 'remote-requires-token';

export interface AdapterLimits {
  readonly batchSize: number;
  readonly queueSize: number;
  readonly flushIntervalMs: number;
  readonly requestTimeoutMs: number;
  readonly shutdownDeadlineMs: number;
}

export interface AutostartConfig {
  readonly enabled: boolean;
  readonly idleSeconds: number;
}

export type ActivityLevel = 'off' | 'quiet' | 'normal' | 'verbose';

// Activity layer switches (S10): `level` is the verbosity and `fragment` turns off
// the saved-content fragment so only the id and the kind are shown.
export interface ActivityConfig {
  readonly level: ActivityLevel;
  readonly fragment: boolean;
}

// Autonomous code index switches (S11, W9): the debounce is the quiet period
// that turns a burst of FILE_CHANGED events into one sync, and the minimum
// interval bounds how often a background sync may run (bounded CPU/time).
export interface AutoIndexConfig {
  readonly enabled: boolean;
  readonly debounceSeconds: number;
  readonly minIntervalSeconds: number;
}

// First-turn signal switch (S7, W6): off by default behind an explicit switch.
export interface FirstTurnConfig {
  readonly enabled: boolean;
}

export interface AdapterConfig {
  readonly url: string | null;
  readonly token: string | null;
  readonly projectId: string;
  readonly projectDisplayName: string;
  readonly mode: AdapterMode;
  readonly canSend: boolean;
  readonly disabledReason: ConfigDisabledReason | null;
  readonly limits: AdapterLimits;
  readonly autostart: AutostartConfig;
  readonly activity: ActivityConfig;
  readonly autoIndex: AutoIndexConfig;
  readonly firstTurn: FirstTurnConfig;
}

const TOKEN_MIN_LENGTH = 16;
const TOKEN_BAD_CHARS = /[\s\x00-\x1f\x7f-\x9f]/;
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1']);
const API_TOKEN_FILENAME = 'api-token';

// Mirrors backend settings: `<data dir>/api-token`, where the data dir is the
// parent of MNEMORA_DATABASE_PATH or `~/.local/share/mnemora` by default.
function localTokenPath(env: Record<string, string | undefined>): string {
  const databasePath = env.MNEMORA_DATABASE_PATH;
  if (databasePath !== undefined) {
    return join(dirname(databasePath), API_TOKEN_FILENAME);
  }
  const home = env.HOME !== undefined && env.HOME.trim() !== '' ? env.HOME : homedir();
  return join(home, '.local', 'share', 'mnemora', API_TOKEN_FILENAME);
}

function readLocalToken(env: Record<string, string | undefined>): string | null {
  let raw: string;
  try {
    raw = readFileSync(localTokenPath(env), 'utf8');
  } catch {
    return null;
  }
  const trimmed = raw.trim();
  return trimmed === '' ? null : trimmed;
}

function boundedInt(raw: string | undefined, fallback: number, min: number, max: number): number {
  if (raw === undefined) return fallback;
  const trimmed = raw.trim();
  if (!/^-?\d+$/.test(trimmed)) return fallback;
  const value = Number(trimmed);
  if (Number.isNaN(value)) return fallback;
  if (value < min) return min;
  if (value > max) return max;
  return value;
}

const ACTIVITY_LEVELS: readonly ActivityLevel[] = ['off', 'quiet', 'normal', 'verbose'];

// An unknown value keeps the conservative default instead of failing the adapter.
function parseActivityLevel(raw: string | undefined): ActivityLevel {
  const value = (raw ?? '').trim();
  return (ACTIVITY_LEVELS as readonly string[]).includes(value)
    ? (value as ActivityLevel)
    : 'normal';
}

function parseUrl(raw: string): { url: string | null; reason: ConfigDisabledReason | null } {
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return { url: null, reason: 'invalid-url' };
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { url: null, reason: 'unsupported-scheme' };
  }
  if (parsed.username !== '' || parsed.password !== '') {
    return { url: null, reason: 'url-credentials' };
  }
  const path = parsed.pathname.replace(/\/+$/, '');
  return { url: `${parsed.origin}${path}`, reason: null };
}

export function loadConfig(env: Record<string, string | undefined>, cwd: string): AdapterConfig {
  const rawMode = env.MNEMORA_ADAPTER_MODE;
  let mode: AdapterMode = 'observer';
  let modeReason: ConfigDisabledReason | null = null;
  if (rawMode === undefined || rawMode === 'observer') {
    mode = 'observer';
  } else if (rawMode === 'off') {
    mode = 'off';
    modeReason = 'mode-off';
  } else {
    mode = 'off';
    modeReason = 'invalid-mode';
  }

  const rawToken = env.MNEMORA_API_TOKEN;
  let token: string | null = null;
  let tokenInvalid = false;
  if (rawToken !== undefined) {
    if (rawToken.length < TOKEN_MIN_LENGTH || TOKEN_BAD_CHARS.test(rawToken)) {
      tokenInvalid = true;
    } else {
      token = rawToken;
    }
  } else {
    const fileToken = readLocalToken(env);
    if (fileToken !== null) {
      if (fileToken.length < TOKEN_MIN_LENGTH || TOKEN_BAD_CHARS.test(fileToken)) {
        tokenInvalid = true;
      } else {
        token = fileToken;
      }
    }
  }

  const urlInput = env.MNEMORA_URL ?? CONFIG_DEFAULTS.url;
  const parsedUrl = parseUrl(urlInput);
  const allowRemote = env.MNEMORA_ALLOW_REMOTE === '1';

  let urlReason: ConfigDisabledReason | null = parsedUrl.reason;
  if (urlReason === null && parsedUrl.url !== null) {
    const remoteUrl = new URL(parsedUrl.url);
    const host = remoteUrl.hostname.replace(/^\[|\]$/g, '').toLowerCase();
    if (!LOOPBACK_HOSTS.has(host)) {
      if (!allowRemote) {
        urlReason = 'remote-host-refused';
      } else if (remoteUrl.protocol !== 'https:') {
        urlReason = 'remote-requires-https';
      } else if (token === null) {
        urlReason = 'remote-requires-token';
      }
    }
  }

  let disabledReason: ConfigDisabledReason | null = modeReason;
  if (disabledReason === null && tokenInvalid) disabledReason = 'invalid-token';
  if (disabledReason === null) disabledReason = urlReason;

  const project = resolveProjectIdentity(env, cwd);
  const limits: AdapterLimits = Object.freeze({
    batchSize: boundedInt(env.MNEMORA_BATCH_SIZE, CONFIG_DEFAULTS.batchSize, 1, 100),
    queueSize: boundedInt(env.MNEMORA_QUEUE_SIZE, CONFIG_DEFAULTS.queueSize, 50, 5000),
    flushIntervalMs: boundedInt(
      env.MNEMORA_FLUSH_INTERVAL_MS,
      CONFIG_DEFAULTS.flushIntervalMs,
      250,
      30000,
    ),
    requestTimeoutMs: boundedInt(
      env.MNEMORA_REQUEST_TIMEOUT_MS,
      CONFIG_DEFAULTS.requestTimeoutMs,
      200,
      30000,
    ),
    shutdownDeadlineMs: boundedInt(
      env.MNEMORA_SHUTDOWN_DEADLINE_MS,
      CONFIG_DEFAULTS.shutdownDeadlineMs,
      100,
      5000,
    ),
  });

  const autostart: AutostartConfig = Object.freeze({
    enabled: (env.MNEMORA_AUTOSTART ?? '').trim() !== '0',
    idleSeconds: boundedInt(
      env.MNEMORA_AUTOSTART_IDLE_SECONDS,
      CONFIG_DEFAULTS.autostartIdleSeconds,
      10,
      86400,
    ),
  });

  const activity: ActivityConfig = Object.freeze({
    level: parseActivityLevel(env.MNEMORA_ACTIVITY),
    fragment: (env.MNEMORA_ACTIVITY_FRAGMENT ?? '').trim() !== '0',
  });

  const autoIndex: AutoIndexConfig = Object.freeze({
    enabled: (env.MNEMORA_AUTO_INDEX ?? '').trim() !== '0',
    debounceSeconds: boundedInt(
      env.MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS,
      CONFIG_DEFAULTS.autoIndexDebounceSeconds,
      1,
      3600,
    ),
    minIntervalSeconds: boundedInt(
      env.MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS,
      CONFIG_DEFAULTS.autoIndexMinIntervalSeconds,
      1,
      3600,
    ),
  });

  const firstTurn: FirstTurnConfig = Object.freeze({
    enabled: (env.MNEMORA_FIRST_TURN ?? '').trim() === '1',
  });

  return Object.freeze({
    url: parsedUrl.url,
    token,
    projectId: project.projectId,
    projectDisplayName: project.displayName,
    mode,
    canSend: disabledReason === null,
    disabledReason,
    limits,
    autostart,
    activity,
    autoIndex,
    firstTurn,
  });
}

export function describeConfig(config: AdapterConfig): string {
  const send = config.canSend ? 'enabled' : `disabled (${config.disabledReason ?? 'unknown'})`;
  return [
    `url: ${config.url ?? '(invalid)'}`,
    `token: ${config.token === null ? 'unset' : 'set'}`,
    `project_id: ${config.projectId}`,
    `project_name: ${config.projectDisplayName}`,
    `mode: ${config.mode}`,
    `send: ${send}`,
    `batch_size: ${config.limits.batchSize}`,
    `queue_size: ${config.limits.queueSize}`,
    `flush_interval_ms: ${config.limits.flushIntervalMs}`,
    `request_timeout_ms: ${config.limits.requestTimeoutMs}`,
    `shutdown_deadline_ms: ${config.limits.shutdownDeadlineMs}`,
    `autostart: ${config.autostart.enabled ? 'enabled' : 'disabled'}`,
    `autostart_idle_seconds: ${config.autostart.idleSeconds}`,
    `activity: ${config.activity.level}`,
    `activity_fragment: ${config.activity.fragment ? 'enabled' : 'disabled'}`,
    `auto_index: ${config.autoIndex.enabled ? 'enabled' : 'disabled'}`,
    `auto_index_debounce_seconds: ${config.autoIndex.debounceSeconds}`,
    `auto_index_min_interval_seconds: ${config.autoIndex.minIntervalSeconds}`,
    `first_turn: ${config.firstTurn.enabled ? 'enabled' : 'disabled'}`,
  ].join('\n');
}
