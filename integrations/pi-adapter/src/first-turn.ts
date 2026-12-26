import type { ActivityHandle } from './activity';
import type { RequestOptions, Result } from './client';
import type { AdapterConfig } from './config';
import type { FirstTurnSignalResponse } from './contracts';
import type { BeforeAgentStartEvent, BeforeAgentStartResult, PiContext, PiHost } from './host';
import { estimateSpendTokens, type SpendRecorder } from './spend';
import type { Timer } from './time';

// First-turn signal (S7, W6): one bounded line with two counts, injected at
// session start and again after a compaction only when the sum is not zero and
// the line changed. Counts only: no proposal or memory text is ever part of it.
export const FIRST_TURN_CHAR_LIMIT = 160;
// Declared budget (S8): the hard character ceiling above, converted with the
// documented estimate ratio so the ledger figure and this budget never drift.
export const FIRST_TURN_ESTIMATED_TOKEN_BUDGET = estimateSpendTokens(FIRST_TURN_CHAR_LIMIT);
export const FIRST_TURN_MAX_ATTEMPTS = 3;
export const FIRST_TURN_CUSTOM_TYPE = 'mnemora-first-turn';

export interface FirstTurnClient {
  firstTurnSignal(options?: RequestOptions): Promise<Result<FirstTurnSignalResponse>>;
}

export interface FirstTurnDeps {
  readonly config: AdapterConfig;
  readonly client: FirstTurnClient;
  readonly timer: Timer;
  // Optional spending ledger sink; absent keeps the signal free of spend reporting.
  readonly spend?: SpendRecorder | undefined;
  // Optional activity layer (S10): hides the line in off/quiet modes.
  readonly activity?: ActivityHandle | undefined;
}

export interface FirstTurnController {
  beforeAgentStart(
    event: BeforeAgentStartEvent,
    ctx: PiContext,
  ): Promise<BeforeAgentStartResult | undefined>;
  reset(): void;
  markCompacted(): void;
}

export interface FirstTurnCounts {
  readonly pending_proposals: number;
  readonly changed_anchored_memories: number;
}

function boundedCount(value: number): number | null {
  if (!Number.isSafeInteger(value) || value < 0) return null;
  return value;
}

function plural(count: number, singular: string, pluralForm: string): string {
  return `${count} ${count === 1 ? singular : pluralForm}`;
}

// Renders the bounded first-turn line from the two counts, or null when their
// sum is zero (nothing is injected and no tokens are spent). The line carries
// counts only and never exceeds FIRST_TURN_CHAR_LIMIT for any accepted counts.
export function renderFirstTurnSignal(counts: FirstTurnCounts): string | null {
  const pending = boundedCount(counts.pending_proposals);
  const changed = boundedCount(counts.changed_anchored_memories);
  if (pending === null || changed === null) return null;
  if (pending + changed === 0) return null;
  return [
    'Mnemora · primer turno',
    plural(pending, 'propuesta pendiente', 'propuestas pendientes'),
    plural(changed, 'memoria con código cambiado', 'memorias con código cambiado'),
  ].join(' · ');
}

function readSessionId(ctx: PiContext): string | null {
  try {
    const value: unknown = ctx.sessionManager.getSessionId();
    return typeof value === 'string' && value !== '' ? value : null;
  } catch {
    return null;
  }
}

type FetchOutcome =
  | { readonly kind: 'ok'; readonly value: FirstTurnSignalResponse }
  | { readonly kind: 'retryable' }
  | { readonly kind: 'terminal' };

async function fetchCountsWithinBudget(deps: FirstTurnDeps): Promise<FetchOutcome> {
  const controller = new AbortController();
  let started = false;
  let handle: unknown;
  try {
    const timeout = new Promise<FetchOutcome>((resolve) => {
      handle = deps.timer.setTimeout(() => {
        controller.abort();
        resolve({ kind: 'retryable' });
      }, deps.config.limits.requestTimeoutMs);
      started = true;
    });
    const request = Promise.resolve()
      .then(() => deps.client.firstTurnSignal({ signal: controller.signal }))
      .then(
        (result): FetchOutcome => {
          if (result.ok) return { kind: 'ok', value: result.value };
          if (result.error.status === 404) return { kind: 'terminal' };
          if (result.error.kind === 'unavailable' || result.error.kind === 'protocol') {
            return { kind: 'retryable' };
          }
          return { kind: 'terminal' };
        },
        (): FetchOutcome => ({ kind: 'retryable' }),
      );
    return await Promise.race([request, timeout]);
  } catch {
    return { kind: 'retryable' };
  } finally {
    if (started) deps.timer.clearTimeout(handle);
  }
}

export function createFirstTurn(deps: FirstTurnDeps): FirstTurnController {
  let trackedSessionId: string | null = null;
  let delivered = false;
  let reshow = false;
  let attempts = 0;
  let terminal = false;
  // Last delivered line in this session, so a compaction never re-injects the
  // same bytes (S5, inject only on change).
  let lastContent: string | null = null;

  function reset(): void {
    trackedSessionId = null;
    delivered = false;
    reshow = false;
    attempts = 0;
    terminal = false;
    lastContent = null;
  }

  function markCompacted(): void {
    reshow = true;
    attempts = 0;
  }

  function recordInjection(sessionId: string | null, content: string): void {
    if (deps.spend === undefined) return;
    if (sessionId === null) return;
    try {
      deps.spend.report({
        source: 'injection',
        feature: 'first_turn',
        reasonCode: 'first_turn_signal',
        characters: content.length,
        sessionId,
      });
    } catch {
      // The ledger is fail-open: reporting never blocks or breaks the injection.
    }
  }

  async function beforeAgentStart(
    _event: BeforeAgentStartEvent,
    ctx: PiContext,
  ): Promise<BeforeAgentStartResult | undefined> {
    if (!(deps.config.mode === 'observer' && deps.config.canSend)) return undefined;
    const sessionId = readSessionId(ctx);
    if (sessionId !== null && sessionId !== trackedSessionId) {
      trackedSessionId = sessionId;
      delivered = false;
      reshow = false;
      attempts = 0;
      terminal = false;
      lastContent = null;
    }
    if (terminal) return undefined;
    if (delivered && !reshow) return undefined;
    if (attempts >= FIRST_TURN_MAX_ATTEMPTS) return undefined;
    attempts += 1;

    const outcome = await fetchCountsWithinBudget(deps);
    if (outcome.kind === 'terminal') {
      terminal = true;
      return undefined;
    }
    if (outcome.kind === 'retryable') return undefined;
    const wasReshow = reshow;
    delivered = true;
    reshow = false;
    attempts = 0;
    const content = renderFirstTurnSignal({
      pending_proposals: outcome.value.pending_proposals,
      changed_anchored_memories: outcome.value.changed_anchored_memories,
    });
    if (content === null) return undefined;
    // A compaction re-show only spends tokens when the line changed; the same
    // bytes in the same session are never injected twice (S5).
    if (wasReshow && content === lastContent) return undefined;
    lastContent = content;
    recordInjection(sessionId, content);
    const display = deps.activity?.signalVisible() === true;
    return {
      message: {
        customType: FIRST_TURN_CUSTOM_TYPE,
        content,
        display,
      },
    };
  }

  return {
    beforeAgentStart,
    reset,
    markCompacted,
  };
}

export function installFirstTurn(host: PiHost, deps: FirstTurnDeps): FirstTurnController {
  const controller = createFirstTurn(deps);
  // Registered only when the switch is on, so an off switch adds no hook at all
  // and the default session hook list stays unchanged.
  if (deps.config.firstTurn.enabled) {
    host.on('before_agent_start', async (event, ctx) => {
      try {
        return await controller.beforeAgentStart(event, ctx);
      } catch {
        // Fail open: no signal and no error reaches the agent.
        return undefined;
      }
    });
  }
  return controller;
}
