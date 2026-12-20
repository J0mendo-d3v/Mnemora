import type { MnemoraClient } from './client';
import { describeConfig, type AdapterConfig } from './config';
import type { DecisionOutcome } from './contracts';
import {
  clipText,
  disabledFailureText,
  errorKindFromReason,
  failureText,
  formatSnapshotSummary,
  formatVerdictLine,
} from './format';
import type { ArgumentCompletionItem, CommandDefinition, PiContext, PiHost } from './host';
import type { PendingHandle } from './pending';
import { readSessionId } from './tools/session';
import { isValidId, MAX_REASON_CHARS } from './tools/validate';
import { safeNotify } from './tools/result';

export type CommandClient = Pick<
  MnemoraClient,
  'ready' | 'advisorListVerdicts' | 'advisorDecide' | 'getSnapshot'
>;

export interface SinkDiagnostics {
  readonly status?: string;
  readonly queued?: number;
  readonly inflight?: number;
  readonly queueDropped?: number;
  readonly lastError?: string | null;
  readonly lastDropReason?: string | null;
}

export interface DiagnosticsSink {
  snapshot?(): SinkDiagnostics;
}

export interface CommandDeps {
  readonly config: AdapterConfig;
  readonly client: CommandClient;
  readonly pending?: PendingHandle | undefined;
  readonly sink?: DiagnosticsSink | undefined;
  readonly source?: (() => string) | undefined;
}

const DECIDE_USAGE = 'usage: /mnemora:decide <verdict-id> accept|reject [reason...]';

function isEnabled(config: AdapterConfig): boolean {
  return config.mode === 'observer' && config.canSend;
}

function readDiagnostics(deps: CommandDeps): SinkDiagnostics | null {
  if (deps.sink?.snapshot === undefined) return null;
  try {
    return deps.sink.snapshot();
  } catch {
    return null;
  }
}

function sourceLabel(deps: CommandDeps): string {
  if (deps.source === undefined) return 'unknown';
  try {
    return deps.source();
  } catch {
    return 'unknown';
  }
}

async function backendStatus(deps: CommandDeps): Promise<string> {
  try {
    const result = await deps.client.ready();
    if (result.ok) return `ready (migrations ${result.value.migrations})`;
    return `unavailable (${result.error.kind})`;
  } catch {
    return 'unavailable (unexpected)';
  }
}

async function handleStatus(_args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const lines: string[] = ['mnemora status', `mode: ${deps.config.mode}`];
  if (!isEnabled(deps.config)) {
    const reason = deps.config.disabledReason;
    lines.push(`backend: disabled${reason === null ? '' : ` (${reason})`}`);
  } else {
    lines.push(`backend: ${await backendStatus(deps)}`);
  }
  const diagnostics = readDiagnostics(deps);
  if (diagnostics === null) {
    lines.push('queue: unavailable');
    lines.push('last_error: none');
  } else {
    lines.push(
      `queue: queued=${diagnostics.queued ?? 0} inflight=${diagnostics.inflight ?? 0} ` +
        `dropped=${diagnostics.queueDropped ?? 0}`,
    );
    lines.push(
      `last_error: ${errorKindFromReason(diagnostics.lastError ?? diagnostics.lastDropReason)}`,
    );
  }
  lines.push(`session_id: ${readSessionId(ctx) ?? '(unavailable)'}`);
  lines.push(`adapter_source: ${sourceLabel(deps)}`);
  lines.push('config:');
  lines.push(describeConfig(deps.config));
  safeNotify(ctx, lines.join('\n'), 'info');
}

async function handlePending(_args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:pending', deps.config), 'error');
    return;
  }
  let result;
  try {
    result = await deps.client.advisorListVerdicts('PROPOSED', 10);
  } catch {
    safeNotify(ctx, 'mnemora:pending failed: unexpected', 'error');
    return;
  }
  if (!result.ok) {
    safeNotify(ctx, failureText('mnemora:pending', result.error.kind), 'error');
    return;
  }
  const verdicts = result.value.results.slice(0, 10);
  if (verdicts.length === 0) {
    safeNotify(ctx, 'no pending verdicts', 'info');
    return;
  }
  const lines = [`pending verdicts (${result.value.total} total, showing ${verdicts.length}):`];
  for (const verdict of verdicts) lines.push(formatVerdictLine(verdict));
  safeNotify(ctx, lines.join('\n'), 'info');
}

function refreshPending(deps: CommandDeps): void {
  if (deps.pending === undefined) return;
  void deps.pending.refresh({ force: true });
}

async function freshRecommendation(
  ctx: PiContext,
  deps: CommandDeps,
  verdictId: string,
): Promise<string | null> {
  const pending = deps.pending;
  if (pending === undefined) {
    safeNotify(ctx, `verdict summary unavailable for ${verdictId}; decision cancelled`, 'error');
    return null;
  }
  if (!pending.hasFreshSummary() || pending.verdict(verdictId) === undefined) {
    try {
      await pending.refresh({ force: true });
    } catch {
      // Fall through to the freshness check below.
    }
  }
  const verdict = pending.verdict(verdictId);
  if (!pending.hasFreshSummary() || verdict === undefined) {
    safeNotify(ctx, `verdict summary unavailable for ${verdictId}; decision cancelled`, 'error');
    return null;
  }
  return verdict.recommendation;
}

async function handleDecide(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const trimmed = args.trim();
  const tokens = trimmed === '' ? [] : trimmed.split(/\s+/);
  if (tokens.length < 2) {
    safeNotify(ctx, DECIDE_USAGE, 'warning');
    return;
  }
  const verdictId = tokens[0] ?? '';
  const rawOutcome = tokens[1] ?? '';
  if (!isValidId(verdictId)) {
    safeNotify(ctx, `${DECIDE_USAGE} (invalid verdict id)`, 'warning');
    return;
  }
  const normalized = rawOutcome.toLowerCase();
  const outcome: DecisionOutcome | null =
    normalized === 'accept' ? 'ACCEPT' : normalized === 'reject' ? 'REJECT' : null;
  if (outcome === null) {
    safeNotify(ctx, `${DECIDE_USAGE} (outcome must be accept or reject)`, 'warning');
    return;
  }
  const reason = tokens.slice(2).join(' ');
  if (reason.length > MAX_REASON_CHARS) {
    safeNotify(ctx, `reason must be at most ${MAX_REASON_CHARS} characters`, 'warning');
    return;
  }
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:decide', deps.config), 'error');
    return;
  }
  if (!ctx.hasUI) {
    safeNotify(ctx, 'decision cancelled: interactive confirmation required', 'warning');
    return;
  }
  const recommendation = await freshRecommendation(ctx, deps, verdictId);
  if (recommendation === null) return;
  const message = [
    `Verdict: ${verdictId}`,
    `Outcome: ${outcome}`,
    `Reason: ${reason === '' ? '(none)' : clipText(reason, 200)}`,
    `Recommendation: ${recommendation}`,
  ].join('\n');
  let confirmed = false;
  try {
    confirmed = await ctx.ui.confirm('Confirm advisor verdict', message);
  } catch {
    confirmed = false;
  }
  if (!confirmed) {
    safeNotify(ctx, 'decision cancelled: confirmation denied', 'info');
    return;
  }
  let result;
  try {
    result = await deps.client.advisorDecide(verdictId, outcome, reason);
  } catch {
    safeNotify(ctx, `mnemora:decide ${verdictId} failed: unexpected`, 'error');
    refreshPending(deps);
    return;
  }
  if (result.ok) {
    safeNotify(ctx, `decision recorded for ${verdictId}: ${outcome}`, 'info');
  } else if (result.error.kind === 'conflict') {
    safeNotify(ctx, `verdict ${verdictId}: already decided`, 'warning');
  } else {
    safeNotify(ctx, failureText('mnemora:decide', result.error.kind), 'error');
  }
  refreshPending(deps);
}

async function handleSnapshot(_args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:snapshot', deps.config), 'error');
    return;
  }
  const sessionId = readSessionId(ctx);
  if (sessionId === null) {
    safeNotify(ctx, 'mnemora:snapshot failed: no session id', 'error');
    return;
  }
  let result;
  try {
    result = await deps.client.getSnapshot(sessionId);
  } catch {
    safeNotify(ctx, 'mnemora:snapshot failed: unexpected', 'error');
    return;
  }
  if (!result.ok) {
    safeNotify(ctx, failureText('mnemora:snapshot', result.error.kind), 'error');
    return;
  }
  safeNotify(ctx, formatSnapshotSummary(result.value), 'info');
}

function decideCompletions(prefix: string): readonly ArgumentCompletionItem[] | null {
  const items: readonly ArgumentCompletionItem[] = [
    { value: 'accept', label: 'accept' },
    { value: 'reject', label: 'reject' },
  ];
  const trimmed = prefix.trim();
  const parts = trimmed === '' ? [] : trimmed.split(/\s+/);
  const last = parts.length > 0 ? parts[parts.length - 1] : undefined;
  const token = (last ?? '').toLowerCase();
  const filtered = items.filter((item) => item.value.startsWith(token));
  return filtered.length > 0 ? filtered : null;
}

function wrap(
  name: string,
  deps: CommandDeps,
  handler: (args: string, ctx: PiContext) => Promise<void>,
): CommandDefinition['handler'] {
  return async (args: string, ctx: PiContext): Promise<void> => {
    try {
      await handler(args, ctx);
    } catch {
      safeNotify(ctx, `${name} failed: unexpected`, 'error');
    }
  };
}

export function registerCommands(host: PiHost, deps: CommandDeps): void {
  host.registerCommand('mnemora:status', {
    description: 'Show Mnemora adapter status, backend reachability and session info',
    handler: wrap('mnemora:status', deps, (args, ctx) => handleStatus(args, ctx, deps)),
  });
  host.registerCommand('mnemora:pending', {
    description: 'List up to 10 pending Advisor verdicts',
    handler: wrap('mnemora:pending', deps, (args, ctx) => handlePending(args, ctx, deps)),
  });
  host.registerCommand('mnemora:decide', {
    description:
      'Record a human decision for an Advisor verdict: /mnemora:decide <id> accept|reject [reason]',
    getArgumentCompletions: decideCompletions,
    handler: wrap('mnemora:decide', deps, (args, ctx) => handleDecide(args, ctx, deps)),
  });
  host.registerCommand('mnemora:snapshot', {
    description: 'Show the compact capture snapshot of the current session',
    handler: wrap('mnemora:snapshot', deps, (args, ctx) => handleSnapshot(args, ctx, deps)),
  });
}
