import { CircuitBreaker } from './breaker';
import { MnemoraClient, type FetchLike } from './client';
import { registerCommands } from './commands';
import { CONFIG_DEFAULTS, loadConfig, type AdapterConfig } from './config';
import type { PiHost } from './host';
import { systemIdSource, type IdSource } from './ids';
import { installLifecycleCapture, type CaptureSink, type LifecycleCapture } from './lifecycle';
import { PendingTracker } from './pending';
import { Flusher } from './sender';
import { systemClock, systemTimer, type Clock, type Timer } from './time';
import { registerTools } from './tools';

export interface ExtensionOptions {
  readonly env?: Record<string, string | undefined> | undefined;
  readonly cwd?: string | undefined;
  readonly clock?: Clock | undefined;
  readonly timer?: Timer | undefined;
  readonly fetch?: FetchLike | undefined;
  readonly idSource?: IdSource | undefined;
  // Test override for the capture sink; production wiring uses the Flusher.
  readonly sink?: CaptureSink | undefined;
}

export interface ExtensionHandle {
  readonly config: AdapterConfig;
  readonly client: MnemoraClient;
  readonly breaker: CircuitBreaker;
  readonly flusher: Flusher;
  readonly pending: PendingTracker;
  readonly lifecycle: LifecycleCapture;
}

export function installExtension(host: PiHost, options: ExtensionOptions = {}): ExtensionHandle {
  const env = options.env ?? process.env;
  const cwd = options.cwd ?? process.cwd();
  const clock = options.clock ?? systemClock;
  const timer = options.timer ?? systemTimer;
  const idSource = options.idSource ?? systemIdSource;
  const config = loadConfig(env, cwd);

  const client = new MnemoraClient({
    baseUrl: config.url ?? CONFIG_DEFAULTS.url,
    token: config.token,
    projectId: config.projectId,
    requestTimeoutMs: config.limits.requestTimeoutMs,
    clock,
    timer,
    ...(options.fetch === undefined ? {} : { fetch: options.fetch }),
  });
  const breaker = new CircuitBreaker({ failureThreshold: 3, cooldownMs: 10_000, clock });
  const flusher = new Flusher({ config, client, clock, timer, breaker });
  const pending = new PendingTracker({ client, clock });
  const lifecycle = installLifecycleCapture(host, {
    config,
    sink: options.sink ?? flusher,
    client,
    clock,
    timer,
    idSource,
    pending,
    periodicFlush: true,
    disabledNotice: true,
  });
  registerTools(host, { config, client, clock, pending });
  registerCommands(host, {
    config,
    client,
    pending,
    sink: flusher,
    source: lifecycle.source,
  });

  return { config, client, breaker, flusher, pending, lifecycle };
}
