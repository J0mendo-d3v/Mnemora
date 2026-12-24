import { spawn as nodeSpawn } from 'node:child_process';
import { closeSync, mkdirSync, openSync, statSync, truncateSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { MISSING_BACKEND_MESSAGE, resolveBackendCommand, type CommandFs } from './backend-command';
import { isMnemoraHealth, type FetchLike } from './client';
import type { AdapterConfig } from './config';
import type { Clock, Timer } from './time';
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1']);
const DEFAULT_BACKEND_DIR = fileURLToPath(new URL('../../../backend', import.meta.url));
const HEALTH_TIMEOUT = 10_000;
const POLL_MS = 250;
const COOLDOWN_MS = 30_000;
const MAX_ATTEMPTS = 3;
const MAX_LOG_BYTES = 1024 * 1024;
export interface AutostartFs {
  mkdirSync(path: string, options: { recursive: true }): void;
  statSync(path: string): { readonly size: number };
  truncateSync(path: string, len: number): void;
  openSync(path: string, flags: string): number;
  closeSync(fd: number): void;
}
export type SpawnLike = (
  command: string,
  args: readonly string[],
  options: {
    detached: boolean;
    stdio: (number | 'ignore')[];
    cwd: string;
    env: Record<string, string | undefined>;
  },
) => { readonly pid?: number | undefined; unref(): void } | null;
export interface BackendAutostart {
  start(): Promise<void>;
  stop(): void;
  notifyUnavailable?(): void;
  degraded?(): boolean;
  logPath?(): string | null;
  unavailableMessage?(): string | null;
}
const defaultFs: AutostartFs = {
  mkdirSync: (path, options) => mkdirSync(path, options),
  statSync: (path) => statSync(path),
  truncateSync: (path, len) => truncateSync(path, len),
  openSync: (path, flags) => openSync(path, flags),
  closeSync: (fd) => closeSync(fd),
};
const defaultSpawn: SpawnLike = (command, args, options) => {
  const child = nodeSpawn(command, [...args], options);
  child.on('error', () => {});
  return { pid: child.pid, unref: () => child.unref() };
};
function resolveTarget(config: AdapterConfig) {
  if (config.mode !== 'observer' || !config.canSend || !config.autostart.enabled) return null;
  if (config.url === null) return null;
  const parsed = new URL(config.url);
  const host = parsed.hostname.replace(/^\[|\]$/g, '').toLowerCase();
  if (!LOOPBACK_HOSTS.has(host)) return null;
  const port = parsed.port !== '' ? Number(parsed.port) : parsed.protocol === 'https:' ? 443 : 80;
  if (!Number.isInteger(port) || port <= 0) return null;
  return {
    healthUrl: `${config.url.replace(/\/+$/, '')}/health`,
    port,
    host: host === 'localhost' ? '127.0.0.1' : host,
  };
}
function resolveLogPath(env: Record<string, string | undefined>): string {
  const xdg = env.XDG_STATE_HOME?.trim();
  const home = env.HOME?.trim() || homedir();
  return join(xdg || join(home, '.local', 'state'), 'mnemora', 'mnemora-backend.log');
}
const noop = (): void => {};
export function createAutostart(deps: {
  readonly config: AdapterConfig;
  readonly env: Record<string, string | undefined>;
  readonly clock: Clock;
  readonly timer: Timer;
  readonly fetch: FetchLike;
  readonly spawn?: SpawnLike | undefined;
  readonly fs?: AutostartFs | undefined;
  readonly commandFs?: CommandFs | undefined;
}): BackendAutostart {
  const target = resolveTarget(deps.config);
  if (target === null) {
    return {
      start: async () => {},
      stop: noop,
      notifyUnavailable: noop,
      degraded: () => false,
      logPath: () => null,
      unavailableMessage: () => null,
    };
  }
  const { healthUrl, host, port } = target;
  const { clock, timer } = deps;
  const spawn = deps.spawn ?? defaultSpawn;
  const fs = deps.fs ?? defaultFs;
  const commandFs = deps.commandFs;
  const logPath = resolveLogPath(deps.env);
  const requestTimeoutMs = deps.config.limits.requestTimeoutMs;
  const idleSeconds = deps.config.autostart.idleSeconds;
  const heartbeatMs = Math.max(1000, Math.ceil((idleSeconds * 1000) / 3));
  let active = false;
  let degraded = false;
  let logAvailable = false;
  let unavailableMessage: string | null = null;
  let heartbeatHandle: unknown = null;
  let attempts = 0;
  let lastAttemptAt = -Infinity;
  let recovering: Promise<void> | null = null;
  let probing = false;
  let lastDownProbeAt = -Infinity;
  const healthOk = (): Promise<boolean> => {
    const init: RequestInit = {
      method: 'GET',
      headers: { Accept: 'application/json' },
      signal: AbortSignal.timeout(requestTimeoutMs),
    };
    return Promise.resolve()
      .then(() => deps.fetch(healthUrl, init))
      .then(
        async (response) => {
          if (response.status !== 200) return false;
          try {
            return isMnemoraHealth(await response.json());
          } catch {
            return false;
          }
        },
        () => false,
      );
  };
  function openLog(): number | null {
    try {
      fs.mkdirSync(dirname(logPath), { recursive: true });
    } catch {
      return null;
    }
    try {
      let size = 0;
      try {
        size = fs.statSync(logPath).size;
      } catch {
        // Missing or unreadable stat: append to a fresh log.
      }
      if (size > MAX_LOG_BYTES) {
        try {
          fs.truncateSync(logPath, 0);
        } catch {
          // Truncation is best-effort; append instead of blocking the spawn.
        }
      }
      return fs.openSync(logPath, 'a');
    } catch {
      return null;
    }
  }
  function launchBackend(): boolean {
    const resolved = resolveBackendCommand({
      env: deps.env,
      host,
      port,
      backendDir: DEFAULT_BACKEND_DIR,
      ...(commandFs === undefined ? {} : { fs: commandFs }),
    });
    if (resolved === null) {
      unavailableMessage = MISSING_BACKEND_MESSAGE;
      return false;
    }
    unavailableMessage = null;
    const env = { ...process.env, ...deps.env, MNEMORA_IDLE_SHUTDOWN_SECONDS: String(idleSeconds) };
    const fd = openLog();
    logAvailable = fd !== null;
    const stdio: (number | 'ignore')[] =
      fd === null ? ['ignore', 'ignore', 'ignore'] : ['ignore', fd, fd];
    try {
      const child = spawn(resolved.command, resolved.args, {
        detached: true,
        stdio,
        cwd: DEFAULT_BACKEND_DIR,
        env,
      });
      if (child === null || !Number.isInteger(child.pid) || (child.pid ?? 0) <= 0) return false;
      child.unref();
      return true;
    } catch {
      return false;
    } finally {
      if (fd !== null) {
        try {
          fs.closeSync(fd);
        } catch {
          // Closing the parent's copy must never fail the spawn path.
        }
      }
    }
  }
  async function waitForHealth(): Promise<boolean> {
    const deadline = clock.now() + HEALTH_TIMEOUT;
    while (active) {
      if (await healthOk()) return true;
      const remaining = deadline - clock.now();
      if (remaining <= 0) return false;
      await new Promise<void>((resolve) => timer.setTimeout(resolve, Math.min(POLL_MS, remaining)));
    }
    return false;
  }
  function scheduleHeartbeat(): void {
    if (!active || heartbeatHandle !== null) return;
    heartbeatHandle = timer.setTimeout(() => {
      heartbeatHandle = null;
      if (!active) return;
      scheduleHeartbeat();
      void healthOk().then(onHealth);
    }, heartbeatMs);
  }
  function markHealthy(): void {
    degraded = false;
    attempts = 0;
    lastDownProbeAt = -Infinity;
  }
  function onHealth(ok: boolean): void {
    if (!active) return;
    if (ok) markHealthy();
    else void recover();
  }
  function recover(): Promise<void> {
    if (!active || recovering !== null) return recovering ?? Promise.resolve();
    if (attempts >= MAX_ATTEMPTS || clock.now() - lastAttemptAt < COOLDOWN_MS) {
      degraded = true;
      return Promise.resolve();
    }
    attempts += 1;
    lastAttemptAt = clock.now();
    if (!launchBackend()) {
      degraded = true;
      return Promise.resolve();
    }
    recovering = waitForHealth()
      .then((healthy) => {
        if (!active) return;
        if (healthy) markHealthy();
        else degraded = true;
      })
      .finally(() => {
        recovering = null;
      });
    return recovering;
  }
  function notifyUnavailable(): void {
    if (!active || probing || recovering !== null) return;
    if (clock.now() - lastDownProbeAt < COOLDOWN_MS) return;
    probing = true;
    const at = clock.now();
    void healthOk().then((ok) => {
      probing = false;
      if (!ok) lastDownProbeAt = at;
      onHealth(ok);
    });
  }
  async function start(): Promise<void> {
    if (active) return;
    active = true;
    degraded = false;
    unavailableMessage = null;
    attempts = 0;
    lastAttemptAt = -Infinity;
    lastDownProbeAt = -Infinity;
    scheduleHeartbeat();
    if (!(await healthOk()) && active) await recover();
  }
  function stop(): void {
    active = false;
    if (heartbeatHandle !== null) timer.clearTimeout(heartbeatHandle);
    heartbeatHandle = null;
  }
  return {
    start,
    stop,
    notifyUnavailable,
    degraded: () => degraded,
    logPath: () => (logAvailable ? logPath : null),
    unavailableMessage: () => unavailableMessage,
  };
}
