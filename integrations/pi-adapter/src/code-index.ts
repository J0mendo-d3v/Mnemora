import { randomUUID } from 'node:crypto';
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
import type { ActivityHandle } from './activity';
import type { RequestOptions, Result } from './client';
import type { AdapterConfig } from './config';
import type { CodeProjectStatus, CodeSyncResult } from './contracts';
import type { PiContext } from './host';
import type { Clock, Timer } from './time';

// Autonomous code index (S11, W9). Two independent jobs:
//
// 1. Registration: in the first session inside a Git repository whose root is
//    not registered, the adapter shows the absolute root path and asks once,
//    using the host confirmation. No answer (a dismissed or failed dialog)
//    registers nothing and remembers nothing; a refusal is remembered for that
//    root and never asked again. Only a successful registration is the
//    registered state: a failed or timed-out registration stays `pending` and
//    is retried without asking the person again. The decision lives in adapter
//    configuration, never with credentials. The model/agent can never register
//    a root: no agent tool reaches this path.
// 2. Refresh: after a burst of FILE_CHANGED events the adapter requests an
//    incremental sync with a debounce (default 20 s quiet, at most one sync per
//    60 s) in the background, bounded in time, never on a turn's critical path.
//    A first index of a newly registered root also runs in the background.
//
// Everything is fail-open: a failure never blocks a turn and never reaches Pi.

export const CODE_ROOT_STATE_FILENAME = 'code-roots.json';
// Bounded CPU/time: the background sync request never waits longer than this
// even when the configured request timeout is larger.
export const CODE_SYNC_TIMEOUT_CAP_MS = 30_000;

export interface CodeIndexClient {
  codeRegisterProject(
    args: { readonly root: string },
    options?: RequestOptions,
  ): Promise<Result<{ readonly project_id: string; readonly canonical_root: string }>>;
  codeStatus(options?: RequestOptions): Promise<Result<CodeProjectStatus>>;
  codeSync(options?: RequestOptions): Promise<Result<CodeSyncResult>>;
}

export interface CodeIndexDeps {
  readonly config: AdapterConfig;
  readonly client: CodeIndexClient;
  readonly clock: Clock;
  readonly timer: Timer;
  readonly env: Record<string, string | undefined>;
  // Resolves the absolute Git repository root of a session cwd, or null
  // outside a repository. Called lazily on session start so an install with the
  // feature off pays no git subprocess and a cwd change is honoured.
  readonly resolveRepoRoot: (cwd: string) => string | null;
  readonly cwd: string;
  readonly activity?: ActivityHandle | undefined;
  // Test seam; production resolves `<XDG_CONFIG_HOME>/mnemora/code-roots.json`.
  readonly statePath?: string | undefined;
}

export interface CodeIndexHandle {
  // Called once per session start: asks for root confirmation when needed and
  // checks the freshness state in the background.
  onSessionStart(ctx: PiContext): void;
  // Called on every FILE_CHANGED capture event: arms the debounce only for a
  // registered root (and retries a pending registration).
  onFileChanged(): void;
  onShutdown(): void;
  // Visible for tests and diagnostics.
  pendingSync(): boolean;
}

// `pending` records that the person accepted the root but the backend
// registration has not succeeded yet: only `allowed` (a successful PUT) is the
// registered state, and `pending` is retried without asking again.
type RootDecision = 'allowed' | 'refused' | 'pending';

interface RootState {
  readonly version: 1;
  readonly roots: Readonly<Record<string, RootDecision>>;
}

function stateFilePath(env: Record<string, string | undefined>): string {
  const xdg = env.XDG_CONFIG_HOME?.trim();
  const base =
    xdg !== undefined && xdg !== ''
      ? xdg
      : join(env.HOME?.trim() ? env.HOME.trim() : homedir(), '.config');
  return join(base, 'mnemora', CODE_ROOT_STATE_FILENAME);
}

function readRootState(path: string): RootState {
  let raw: unknown;
  try {
    raw = JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return { version: 1, roots: {} };
  }
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return { version: 1, roots: {} };
  }
  const record = raw as Record<string, unknown>;
  // An unrecognized version is unreadable: never trusted as an acceptance.
  if (record.version !== 1) {
    return { version: 1, roots: {} };
  }
  const rootsRaw = record.roots;
  if (typeof rootsRaw !== 'object' || rootsRaw === null || Array.isArray(rootsRaw)) {
    return { version: 1, roots: {} };
  }
  const roots: Record<string, RootDecision> = {};
  for (const [root, decision] of Object.entries(rootsRaw as Record<string, unknown>)) {
    if (root === '' || root.length > 4096) continue;
    if (decision === 'allowed' || decision === 'refused' || decision === 'pending') {
      roots[root] = decision;
    }
  }
  return { version: 1, roots };
}

// Atomic adapter-config write: a unique temp file in the same directory,
// flushed and renamed over the target, mode 0600 (never carries credentials).
function writeRootState(path: string, state: RootState): void {
  mkdirSync(dirname(path), { recursive: true });
  const temp = `${path}.${process.pid}.${randomUUID()}.tmp`;
  const fd = openSync(temp, 'wx', 0o600);
  try {
    writeFileSync(fd, `${JSON.stringify(state, null, 2)}\n`, { encoding: 'utf8' });
    fsyncSync(fd);
  } finally {
    closeSync(fd);
  }
  renameSync(temp, path);
}

export function createCodeIndexController(deps: CodeIndexDeps): CodeIndexHandle {
  const autoIndex = deps.config.autoIndex;
  // Every part of the autonomous code index hangs off one switch (S11):
  // MNEMORA_AUTO_INDEX=0 disables root confirmation and background sync alike.
  const enabled = deps.config.mode === 'observer' && deps.config.canSend && autoIndex.enabled;
  const statePath = deps.statePath ?? stateFilePath(deps.env);
  const debounceMs = autoIndex.debounceSeconds * 1000;
  const minIntervalMs = autoIndex.minIntervalSeconds * 1000;

  let sessionCtx: PiContext | null = null;
  let generation = 0;
  let debounceHandle: unknown = null;
  let cooldownHandle: unknown = null;
  let registrationHandle: unknown = null;
  let syncing = false;
  let syncQueued = false;
  let registering = false;
  let lastSyncAt: number | null = null;
  let active = false;
  // Per-session authorization state of the repository root: only `registered`
  // (a successful registration) may arm a background sync.
  let rootStatus: 'unknown' | 'refused' | 'pending' | 'registered' = 'unknown';

  function clearTimer(handle: unknown): void {
    if (handle === null) return;
    try {
      deps.timer.clearTimeout(handle);
    } catch {
      // A timer failure must never reach the host.
    }
  }

  function clearDebounce(): void {
    clearTimer(debounceHandle);
    debounceHandle = null;
  }

  function clearCooldown(): void {
    clearTimer(cooldownHandle);
    cooldownHandle = null;
  }

  function clearRegistrationRetry(): void {
    clearTimer(registrationHandle);
    registrationHandle = null;
  }

  function refreshFreshnessLine(status: string, changed: number): void {
    const activity = deps.activity;
    const ctx = sessionCtx;
    if (activity === undefined || ctx === null) return;
    try {
      const line = activity.freshnessLine(status, changed);
      if (line !== null) ctx.ui.notify(line, 'info');
    } catch {
      // Display-only; a UI failure never blocks a turn.
    }
  }

  // Background incremental sync, bounded in time. Never awaited by a hook or a
  // tool, never throws into the host.
  function launchSync(atGeneration: number): void {
    if (!enabled || syncing || sessionCtx === null) return;
    if (generation !== atGeneration) return;
    // Only a root whose registration succeeded is kept fresh.
    if (rootStatus !== 'registered') return;
    syncing = true;
    lastSyncAt = deps.clock.now();
    const timeoutMs = Math.min(deps.config.limits.requestTimeoutMs, CODE_SYNC_TIMEOUT_CAP_MS);
    const controller = new AbortController();
    let timerStarted = false;
    let timerHandle: unknown;
    const deadline = new Promise<void>((resolve) => {
      timerHandle = deps.timer.setTimeout(() => {
        controller.abort();
        resolve();
      }, timeoutMs);
      timerStarted = true;
    });
    void Promise.resolve()
      .then(() =>
        Promise.race([
          deps.client.codeSync({ signal: controller.signal }).then(
            (result) => {
              if (!result.ok) return;
              const freshness = result.value.freshness;
              if (generation === atGeneration) {
                refreshFreshnessLine(freshness.status, 0);
              }
            },
            () => undefined,
          ),
          deadline,
        ]),
      )
      .then(
        () => undefined,
        () => undefined,
      )
      .finally(() => {
        if (timerStarted) clearTimer(timerHandle);
        syncing = false;
        if (syncQueued && generation === atGeneration && enabled) {
          syncQueued = false;
          armSync(atGeneration);
        }
      });
  }

  function armSync(atGeneration: number): void {
    if (!enabled) return;
    if (sessionCtx === null || generation !== atGeneration) return;
    if (rootStatus !== 'registered') return;
    clearDebounce();
    const now = deps.clock.now();
    const wait =
      lastSyncAt === null ? debounceMs : Math.max(debounceMs, lastSyncAt + minIntervalMs - now);
    debounceHandle = deps.timer.setTimeout(
      () => {
        debounceHandle = null;
        if (generation !== atGeneration || !enabled) return;
        if (syncing) {
          // One sync at a time; a change during a sync arms one follow-up after
          // the minimum interval instead of stacking work.
          syncQueued = true;
          return;
        }
        const remaining = lastSyncAt === null ? 0 : lastSyncAt + minIntervalMs - deps.clock.now();
        if (remaining > 0) {
          cooldownHandle = deps.timer.setTimeout(() => {
            cooldownHandle = null;
            if (generation !== atGeneration) return;
            launchSync(atGeneration);
          }, remaining);
          return;
        }
        launchSync(atGeneration);
      },
      Math.max(0, wait),
    );
  }

  function checkFreshness(atGeneration: number): void {
    if (!enabled || sessionCtx === null) return;
    const ctx = sessionCtx;
    const repoRoot = currentRepoRoot();
    if (repoRoot === null) return;
    void Promise.resolve()
      .then(() => deps.client.codeStatus())
      .then(
        (result) => {
          if (generation !== atGeneration || sessionCtx !== ctx) return;
          if (!result.ok) {
            // An unregistered project answers 404: no status line, no sync.
            return;
          }
          const freshness = result.value.freshness;
          refreshFreshnessLine(freshness.status, 0);
          if (freshness.status !== 'SYNCED') {
            // A pending or degraded index refreshes in the background.
            armSync(atGeneration);
          }
        },
        () => undefined,
      );
  }

  let resolvedRoot: string | null | undefined;

  // Resolve the Git repository root of the session cwd once per adapter.
  function currentRepoRoot(): string | null {
    if (resolvedRoot !== undefined) return resolvedRoot;
    try {
      const root = deps.resolveRepoRoot(deps.cwd);
      resolvedRoot = typeof root === 'string' && root !== '' ? root : null;
    } catch {
      resolvedRoot = null;
    }
    return resolvedRoot;
  }

  // Persist one root decision in adapter configuration, never with credentials.
  function persistDecision(repoRoot: string, decision: RootDecision): void {
    try {
      const current = readRootState(statePath);
      writeRootState(statePath, {
        version: 1,
        roots: { ...current.roots, [repoRoot]: decision },
      });
    } catch {
      // A state write failure must never block a turn; the session still works.
    }
  }

  // Registration PUT. Only a successful answer is the registered state: a
  // failure or timeout leaves the root `pending` so a later session or trigger
  // retries without asking the person again.
  async function registerRoot(repoRoot: string): Promise<boolean> {
    if (registering) return false;
    registering = true;
    try {
      const registered = await Promise.resolve()
        .then(() => deps.client.codeRegisterProject({ root: repoRoot }))
        .then(
          (result) => result.ok,
          () => false,
        );
      if (!registered) return false;
      persistDecision(repoRoot, 'allowed');
      return true;
    } finally {
      registering = false;
    }
  }

  async function retryPending(
    ctx: PiContext,
    repoRoot: string,
    atGeneration: number,
  ): Promise<void> {
    const registered = await registerRoot(repoRoot);
    if (generation !== atGeneration || sessionCtx !== ctx) return;
    if (!registered) return;
    rootStatus = 'registered';
    // The first index of a newly registered root runs in the background.
    lastSyncAt = null;
    armSync(atGeneration);
  }

  // Returns nothing; the outcome is recorded in `rootStatus`. Only a root whose
  // registration succeeded (`registered`) is kept fresh afterwards.
  async function askRootConfirmation(
    ctx: PiContext,
    repoRoot: string,
    atGeneration: number,
  ): Promise<void> {
    if (!enabled || sessionCtx !== ctx) return;
    const state = readRootState(statePath);
    const known = state.roots[repoRoot];
    if (known === 'refused') {
      // A refusal is remembered per root and never asked again.
      rootStatus = 'refused';
      return;
    }
    if (known === 'allowed') {
      rootStatus = 'registered';
      checkFreshness(atGeneration);
      return;
    }
    if (known === 'pending') {
      rootStatus = 'pending';
      await retryPending(ctx, repoRoot, atGeneration);
      return;
    }
    if (typeof ctx.ui.confirm !== 'function') return;
    let answer: unknown;
    try {
      answer = await ctx.ui.confirm(
        'Register this project for the Mnemora code index?',
        `Mnemora can index the code under ${repoRoot} to answer code questions. ` +
          'Indexing is local and read-only: it never runs repository code and costs ' +
          'zero model tokens.',
      );
    } catch {
      // A dialog failure is no answer: register nothing and remember nothing.
      return;
    }
    if (sessionCtx !== ctx || generation !== atGeneration) return;
    if (answer === false) {
      // Only an explicit refusal is remembered per root.
      persistDecision(repoRoot, 'refused');
      rootStatus = 'refused';
      return;
    }
    if (answer !== true) return;
    // Consent is recorded as pending until the registration PUT succeeds.
    persistDecision(repoRoot, 'pending');
    rootStatus = 'pending';
    await retryPending(ctx, repoRoot, atGeneration);
  }

  // A later trigger retries a pending registration within the debounce bound;
  // nothing is armed for a refused, unknown or unanswered root.
  function armRegistrationRetry(atGeneration: number): void {
    if (!enabled) return;
    if (sessionCtx === null || generation !== atGeneration) return;
    if (registering || registrationHandle !== null) return;
    registrationHandle = deps.timer.setTimeout(
      () => {
        registrationHandle = null;
        if (generation !== atGeneration || !enabled) return;
        const ctx = sessionCtx;
        if (ctx === null) return;
        const repoRoot = currentRepoRoot();
        if (repoRoot === null) return;
        void retryPending(ctx, repoRoot, atGeneration).catch(() => undefined);
      },
      Math.max(0, debounceMs),
    );
  }

  return {
    onSessionStart(ctx: PiContext): void {
      if (!enabled) return;
      sessionCtx = ctx;
      active = true;
      generation += 1;
      const current = generation;
      clearDebounce();
      clearCooldown();
      clearRegistrationRetry();
      syncing = false;
      syncQueued = false;
      rootStatus = 'unknown';
      lastSyncAt = null;
      const repoRoot = currentRepoRoot();
      if (repoRoot === null) return;
      // Confirmation (or the retry of a pending registration) decides whether
      // the root is authorized at all; a root registered right now already
      // armed its first background index, and only a registered root gets the
      // freshness check.
      void askRootConfirmation(ctx, repoRoot, current).catch(() => undefined);
    },

    onFileChanged(): void {
      if (!enabled || !active) return;
      if (sessionCtx === null) return;
      // Only a registered root is kept fresh; a pending registration retries
      // the registration without asking again. Refused, unanswered or
      // unregistered roots arm nothing.
      if (rootStatus === 'registered') {
        armSync(generation);
      } else if (rootStatus === 'pending') {
        armRegistrationRetry(generation);
      }
    },

    onShutdown(): void {
      clearDebounce();
      clearCooldown();
      clearRegistrationRetry();
      sessionCtx = null;
      active = false;
      generation += 1;
      syncQueued = false;
      rootStatus = 'unknown';
    },

    pendingSync(): boolean {
      return (
        debounceHandle !== null ||
        cooldownHandle !== null ||
        registrationHandle !== null ||
        syncing ||
        syncQueued
      );
    },
  };
}

export interface InstallCodeIndexOptions {
  readonly config: AdapterConfig;
  readonly client: CodeIndexClient;
  readonly clock: Clock;
  readonly timer: Timer;
  readonly env: Record<string, string | undefined>;
  readonly cwd: string;
  readonly resolveRepoRoot: (cwd: string) => string | null;
  readonly activity?: ActivityHandle | undefined;
  readonly statePath?: string | undefined;
}

export interface InstalledCodeIndex {
  readonly controller: CodeIndexHandle;
  // Wire the controller into the capture lifecycle hooks.
  notifyFileChanged(): void;
  notifySessionStart(ctx: PiContext): void;
  notifyShutdown(): void;
}

export function installCodeIndex(options: InstallCodeIndexOptions): InstalledCodeIndex {
  const controller = createCodeIndexController({
    config: options.config,
    client: options.client,
    clock: options.clock,
    timer: options.timer,
    env: options.env,
    cwd: options.cwd,
    resolveRepoRoot: options.resolveRepoRoot,
    activity: options.activity,
    statePath: options.statePath,
  });
  return {
    controller,
    notifyFileChanged: () => controller.onFileChanged(),
    notifySessionStart: (ctx) => controller.onSessionStart(ctx),
    notifyShutdown: () => controller.onShutdown(),
  };
}
