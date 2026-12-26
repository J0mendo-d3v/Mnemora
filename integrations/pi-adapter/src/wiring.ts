import {
  createAutostart,
  type AutostartFs,
  type BackendAutostart,
  type SpawnLike,
} from './autostart';
import type { CommandFs } from './backend-command';
import { CircuitBreaker } from './breaker';
import { MnemoraClient, type FetchLike } from './client';
import { registerCommands } from './commands';
import { CONFIG_DEFAULTS, loadConfig, type AdapterConfig } from './config';
import { createActivity } from './activity';
import { installFirstTurn } from './first-turn';
import { installCodeIndex } from './code-index';
import { resolveGitRoot } from './project-id';
import type { PiHost } from './host';
import { systemIdSource, type IdSource } from './ids';
import { installLifecycleCapture, type CaptureSink, type LifecycleCapture } from './lifecycle';
import { LossLedger, type LossLedgerHandle } from './loss-ledger';
import { PendingTracker } from './pending';
import { Flusher } from './sender';
import { installSessionIndex, SESSION_INDEX_CUSTOM_TYPE } from './session-index';
import { SpendReporter } from './spend';
import { systemClock, systemTimer, type Clock, type Timer } from './time';
import { registerTools } from './tools';

const defaultFetch: FetchLike = (input, init) => globalThis.fetch(input, init);

export interface ExtensionOptions {
  readonly env?: Record<string, string | undefined> | undefined;
  readonly cwd?: string | undefined;
  readonly clock?: Clock | undefined;
  readonly timer?: Timer | undefined;
  readonly fetch?: FetchLike | undefined;
  readonly idSource?: IdSource | undefined;
  // Test override for the capture sink; production wiring uses the Flusher.
  readonly sink?: CaptureSink | undefined;
  // Test seams for backend autostart; production uses node:child_process and node:fs.
  readonly spawn?: SpawnLike | undefined;
  readonly fs?: AutostartFs | undefined;
  readonly commandFs?: CommandFs | undefined;
  readonly autostart?: BackendAutostart | undefined;
  // Test seam for the capture loss ledger; production uses the local counts file.
  readonly lossLedger?: LossLedgerHandle | undefined;
}

export interface ExtensionHandle {
  readonly config: AdapterConfig;
  readonly client: MnemoraClient;
  readonly breaker: CircuitBreaker;
  readonly flusher: Flusher;
  readonly pending: PendingTracker;
  readonly lifecycle: LifecycleCapture;
  readonly spend: SpendReporter;
  readonly activity: ReturnType<typeof createActivity>;
  readonly codeIndex: import('./code-index').CodeIndexHandle;
}

export function installExtension(host: PiHost, options: ExtensionOptions = {}): ExtensionHandle {
  const env = options.env ?? process.env;
  const cwd = options.cwd ?? process.cwd();
  const clock = options.clock ?? systemClock;
  const timer = options.timer ?? systemTimer;
  const idSource = options.idSource ?? systemIdSource;
  const config = loadConfig(env, cwd);
  const autostart =
    options.autostart ??
    (config.mode === 'observer' && config.canSend && config.autostart.enabled
      ? createAutostart({
          config,
          env,
          clock,
          timer,
          fetch: options.fetch ?? defaultFetch,
          ...(options.spawn === undefined ? {} : { spawn: options.spawn }),
          ...(options.fs === undefined ? {} : { fs: options.fs }),
          ...(options.commandFs === undefined ? {} : { commandFs: options.commandFs }),
        })
      : undefined);

  const client = new MnemoraClient({
    baseUrl: config.url ?? CONFIG_DEFAULTS.url,
    token: config.token,
    projectId: config.projectId,
    requestTimeoutMs: config.limits.requestTimeoutMs,
    clock,
    timer,
    ...(options.fetch === undefined ? {} : { fetch: options.fetch }),
    ...(autostart === undefined ? {} : { onUnavailable: () => autostart.notifyUnavailable?.() }),
  });
  const breaker = new CircuitBreaker({ failureThreshold: 3, cooldownMs: 10_000, clock });
  const lossLedger = options.lossLedger ?? new LossLedger({ env, clock });
  const flusher = new Flusher({ config, client, clock, timer, breaker, ledger: lossLedger });
  const pending = new PendingTracker({ client, clock });
  const spend = new SpendReporter({ config, client, clock, timer });
  // The injected index message is displayed only when its one-line activity renderer
  // was actually registered; otherwise it stays hidden (display: false).
  let activityRef: ReturnType<typeof createActivity> | null = null;
  let rendererRegistered = false;
  if (typeof host.registerMessageRenderer === 'function') {
    try {
      host.registerMessageRenderer(SESSION_INDEX_CUSTOM_TYPE, (message, options) =>
        activityRef?.renderIndexMessage(message, options),
      );
      rendererRegistered = true;
    } catch {
      rendererRegistered = false;
    }
  }
  const activity = createActivity({
    config,
    canRenderMessage: rendererRegistered,
    pending,
  });
  activityRef = activity;
  const sessionIndex = installSessionIndex(host, { config, client, timer, spend, activity });
  // First-turn signal (S7, W6): off by default, so an off switch registers no
  // extra hook and the default session hook list is unchanged.
  const firstTurn = installFirstTurn(host, { config, client, timer, spend, activity });
  const codeIndex = installCodeIndex({
    config,
    client,
    clock,
    timer,
    env,
    cwd,
    resolveRepoRoot: resolveGitRoot,
    activity,
  });
  const lifecycle = installLifecycleCapture(host, {
    config,
    sink: options.sink ?? flusher,
    client,
    clock,
    timer,
    idSource,
    pending,
    ...(autostart === undefined ? {} : { autostart }),
    loss: lossLedger,
    periodicFlush: true,
    disabledNotice: true,
    sessionIndex,
    spend,
    codeIndex: {
      onSessionStart: codeIndex.notifySessionStart,
      onFileChanged: codeIndex.notifyFileChanged,
      onShutdown: codeIndex.notifyShutdown,
    },
    ...(config.firstTurn.enabled ? { firstTurn } : {}),
  });
  registerTools(host, { config, client, clock, pending, activity });
  registerCommands(host, {
    config,
    client,
    pending,
    sink: flusher,
    loss: lossLedger,
    source: lifecycle.source,
    env,
    clock,
    timer,
    spend,
  });

  return {
    config,
    client,
    breaker,
    flusher,
    pending,
    lifecycle,
    spend,
    activity,
    codeIndex: codeIndex.controller,
  };
}
