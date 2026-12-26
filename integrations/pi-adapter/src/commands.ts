import { randomUUID } from 'node:crypto';
import type { MnemoraClient } from './client';
import { describeConfig, type AdapterConfig } from './config';
import type {
  CuratorModelProfileRequest,
  CuratorModelRequestPayload,
  CuratorModelResponse,
  DecisionOutcome,
  MemoryKind,
  MemoryProposal,
  ProposalOperation,
  Tier2Config,
  Tier2Digest,
} from './contracts';
import {
  clipProposalText,
  clipText,
  disabledFailureText,
  errorKindFromReason,
  failureText,
  formatSnapshotSummary,
  formatVerdictLine,
  sanitizeTerminalText,
} from './format';
import type {
  ArgumentCompletionItem,
  CommandDefinition,
  HarnessAssistantMessage,
  HarnessModel,
  HarnessModelContext,
  PiContext,
  PiHost,
  ThinkingLevel,
} from './host';
import {
  catalogueFromContext,
  clampThinkingLevel,
  curatorDisclosureText,
  formatModelProfiles,
  isModelConfirmed,
  loadModelProfiles,
  MODEL_ROLES,
  recordModelConfirmation,
  saveModelProfiles,
  supportedThinkingLevels,
  type ModelCatalogueEntry,
  type ModelRole,
  type ModelSelection,
} from './models';
import type { LossSummarySource } from './loss-ledger';
import { formatLossStatus } from './loss-ledger';
import type { PendingHandle } from './pending';
import { looksLikeSecret, redactText } from './redact';
import type { SpendRecorder } from './spend';
import { readSessionId } from './tools/session';
import { isValidId, MAX_REASON_CHARS } from './tools/validate';
import { safeNotify } from './tools/result';
import { systemTimer, type Timer } from './time';

export type CommandClient = Pick<
  MnemoraClient,
  | 'ready'
  | 'advisorListVerdicts'
  | 'advisorDecide'
  | 'getSnapshot'
  | 'listProposals'
  | 'getProposal'
  | 'applyProposal'
  | 'rejectProposal'
  | 'memoryHistory'
  | 'deleteMemoryOrigin'
  | 'getTier2Digest'
  | 'undoProposal'
  | 'getTier2Config'
  | 'setTier2Config'
  | 'requestCuratorModelContext'
  | 'submitCuratorModelDraft'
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
  // Capture loss ledger; read once per status command, never injected into text.
  readonly loss?: LossSummarySource | undefined;
  // Spending ledger sink for curator model calls (S2, W1b); fail-open.
  readonly spend?: SpendRecorder | undefined;
  readonly source?: (() => string) | undefined;
  readonly env?: Record<string, string | undefined> | undefined;
  readonly clock?: { now(): number } | undefined;
  readonly timer?: Timer | undefined;
}

const DECIDE_USAGE = 'usage: /mnemora:decide <verdict-id> accept|reject [reason...]';
const APPLY_USAGE = 'usage: /mnemora:apply <proposal-id>';
const REJECT_USAGE = 'usage: /mnemora:reject <proposal-id> [reason...]';
const HISTORY_USAGE = 'usage: /mnemora:history <topic>';
const DELETE_ORIGIN_USAGE = 'usage: /mnemora:delete-origin <session-id> <reason...>';
const DIGEST_USAGE = 'usage: /mnemora:digest';
const UNDO_USAGE = 'usage: /mnemora:undo <proposal-id> <reason...>';
const TIER2_USAGE = 'usage: /mnemora:tier2 show|enable|disable [window-seconds]';
const MODELS_USAGE = 'usage: /mnemora:models [show]';
const CURATE_USAGE = 'usage: /mnemora:curate <memory-id>';
const CURATOR_OFF_OPTION = 'off (no model)';
const CURATOR_SYSTEM_PROMPT =
  'You draft reviewable memory proposals. Reply with a single JSON object and nothing ' +
  'else, using exactly this schema: ' +
  '{"relations": [{"memory_id": "<candidate id>", "relation": "same|replaces|different", ' +
  '"reason": "<short reason>"}], "kind": "<fact|decision|constraint|convention|gotcha|' +
  'dead_end|preference>", "topic_key": "<optional topic key>"}. ' +
  'Reference only candidate ids from the request. Never apply, merge or delete anything. ' +
  "Answer 'different' when there is no relation.";
const CURATOR_KINDS: readonly MemoryKind[] = [
  'fact',
  'decision',
  'constraint',
  'convention',
  'gotcha',
  'dead_end',
  'preference',
];
const CURATOR_RELATIONS = ['same', 'replaces', 'different'] as const;
const MAX_CURATOR_REASON_CHARS = 1000;
const MAX_CURATOR_TOPIC_KEY_CHARS = 200;
const CURATOR_MAX_TOKENS = 512;
// A reasoning model spends part of the completion budget before the JSON answer;
// the cap grows with the chosen effort so the answer itself still fits.
const CURATOR_REASONING_TOKEN_BUDGET: Readonly<Record<ThinkingLevel, number>> = {
  off: 0,
  minimal: 256,
  low: 512,
  medium: 1024,
  high: 2048,
  xhigh: 4096,
  max: 8192,
};
// Total deadline for one harness model call; bounded in time and never retried.
const CURATOR_MODEL_DEADLINE_MS = 30_000;
const CURATOR_DEADLINE_SECONDS = CURATOR_MODEL_DEADLINE_MS / 1000;
const MAX_PROVIDER_ERROR_CHARS = 200;
const HUMAN_ACTOR = 'human';
const MAX_TOPIC_CHARS = 200;
const MAX_DELETE_ORIGIN_REASON_CHARS = 200;
const MAX_UNDO_REASON_CHARS = 200;
const MIN_TIER2_WINDOW_SECONDS = 60;
const MAX_TIER2_WINDOW_SECONDS = 2592000;
const MAX_PROPOSAL_SUMMARY_CHARS = 200;
const MAX_PROPOSAL_OPERATION_CHARS = 160;
const MAX_PROPOSAL_EXCERPT_CHARS = 500;
const MAX_CONFIRM_OPERATIONS = 20;
const MAX_SHORT_DIGEST_CHARS = 12;
const MAX_ONE_LINE_SUMMARY_CHARS = 120;
const MAX_HISTORY_CONTENT_CHARS = 200;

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

function lossStatusLine(deps: CommandDeps): string | null {
  if (deps.loss === undefined) return null;
  try {
    return formatLossStatus(deps.loss.summary());
  } catch {
    return null;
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
  const lossLine = lossStatusLine(deps);
  if (lossLine !== null) lines.push(lossLine);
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

function operationNames(proposal: MemoryProposal): string {
  return proposal.operations.length === 0
    ? 'none'
    : proposal.operations.map((operation) => operation.op).join(', ');
}

function formatProposalOperationLine(operation: ProposalOperation): string {
  const target = operation.memory_id === undefined ? '' : ` ${clipText(operation.memory_id, 128)}`;
  const content =
    operation.content === undefined
      ? ''
      : `: ${clipProposalText(operation.content, MAX_PROPOSAL_OPERATION_CHARS)}`;
  const reason =
    operation.reason === undefined ? '' : ` (reason: ${clipProposalText(operation.reason, 100)})`;
  const excerpt =
    operation.excerpt === undefined || operation.excerpt === null
      ? ''
      : ` (excerpt: ${clipProposalText(operation.excerpt, MAX_PROPOSAL_EXCERPT_CHARS)})`;
  return `  - ${operation.op}${target}${content}${reason}${excerpt}`;
}

function formatProposalOperations(proposal: MemoryProposal): string[] {
  return proposal.operations.map(formatProposalOperationLine);
}

function formatOperationFieldList(values: readonly string[]): string {
  return `[${values.map((value) => clipText(value, 80)).join(', ')}]`;
}

function formatConfirmationOperation(operation: ProposalOperation): string {
  const fields: string[] = [];
  if (operation.memory_id !== undefined)
    fields.push(`memory_id=${clipText(operation.memory_id, 128)}`);
  if (operation.version_id !== undefined)
    fields.push(`version_id=${clipText(operation.version_id, 128)}`);
  if (operation.content !== undefined)
    fields.push(`content=${clipProposalText(operation.content, MAX_PROPOSAL_OPERATION_CHARS)}`);
  if (operation.kind !== undefined) fields.push(`kind=${clipText(operation.kind, 64)}`);
  if (operation.topic_key !== undefined) {
    const topic = operation.topic_key === null ? 'null' : clipText(operation.topic_key, 128);
    fields.push(`topic_key=${topic}`);
  }
  if (operation.applies_to !== undefined) {
    const value =
      operation.applies_to === null ? 'null' : formatOperationFieldList(operation.applies_to);
    fields.push(`applies_to=${clipText(value, MAX_PROPOSAL_OPERATION_CHARS)}`);
  }
  if (operation.since !== undefined) fields.push(`since=${clipText(operation.since, 64)}`);
  if (operation.reason !== undefined)
    fields.push(`reason=${clipProposalText(operation.reason, 100)}`);
  if (operation.excerpt !== undefined && operation.excerpt !== null) {
    fields.push(`excerpt=${clipProposalText(operation.excerpt, MAX_PROPOSAL_EXCERPT_CHARS)}`);
  }
  if (operation.evidence_refs !== undefined) {
    const value = clipText(
      formatOperationFieldList(operation.evidence_refs),
      MAX_PROPOSAL_OPERATION_CHARS,
    );
    fields.push(`evidence_refs=${value}`);
  }
  if (operation.sources !== undefined) {
    const sources = operation.sources.map((source) =>
      clipText(`${source.memory_id}@${source.version_id}`, 128),
    );
    const value = clipText(`[${sources.join(', ')}]`, MAX_PROPOSAL_OPERATION_CHARS);
    fields.push(`sources=${value}`);
  }
  const tail = fields.length === 0 ? '' : ` ${fields.join(' ')}`;
  return `  - ${operation.op}${tail}`;
}

function formatConfirmationOperations(proposal: MemoryProposal): string[] {
  const shown = proposal.operations.slice(0, MAX_CONFIRM_OPERATIONS);
  const lines = shown.map(formatConfirmationOperation);
  const remaining = proposal.operations.length - shown.length;
  if (remaining > 0) lines.push(`  +${remaining} more operations`);
  return lines;
}

function formatProposalSummary(proposal: MemoryProposal): string {
  return [
    `- ${proposal.id} [${proposal.origin}] ${proposal.status} tier=${proposal.tier} ` +
      `${proposal.created_at}: ` +
      `${clipProposalText(proposal.summary, MAX_PROPOSAL_SUMMARY_CHARS)} (ops: ${operationNames(proposal)})`,
    ...formatProposalOperations(proposal),
  ].join('\n');
}

async function handleReview(_args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:review', deps.config), 'error');
    return;
  }
  let result;
  try {
    result = await deps.client.listProposals('PENDING');
  } catch {
    safeNotify(ctx, 'mnemora:review failed: unexpected', 'error');
    return;
  }
  if (!result.ok) {
    safeNotify(ctx, failureText('mnemora:review', result.error.kind), 'error');
    return;
  }
  const proposals = result.value.proposals;
  if (proposals.length === 0) {
    safeNotify(ctx, 'no pending proposals', 'info');
    return;
  }
  const lines = [`pending proposals (${proposals.length} total):`];
  for (const proposal of proposals) lines.push(formatProposalSummary(proposal));
  safeNotify(ctx, lines.join('\n'), 'info');
}

async function loadProposalForDecision(
  ctx: PiContext,
  deps: CommandDeps,
  proposalId: string,
  action: 'apply' | 'reject',
): Promise<MemoryProposal | null> {
  let result;
  try {
    result = await deps.client.getProposal(proposalId);
  } catch {
    safeNotify(ctx, `mnemora:${action} failed: unexpected`, 'error');
    return null;
  }
  if (!result.ok) {
    safeNotify(ctx, failureText(`mnemora:${action}`, result.error.kind), 'error');
    return null;
  }
  if (result.value.status !== 'PENDING') {
    safeNotify(ctx, `proposal ${proposalId} is ${result.value.status}; not pending`, 'warning');
    return null;
  }
  return result.value;
}

function decisionConfirmationMessage(
  proposal: MemoryProposal,
  action: 'apply' | 'reject',
  reason: string,
): string {
  const lines = [
    `Proposal: ${clipText(proposal.id, 128)}`,
    `Status: ${proposal.status}`,
    `Origin: ${proposal.origin}`,
    `Summary: ${clipProposalText(proposal.summary, MAX_PROPOSAL_SUMMARY_CHARS)}`,
    `Operations: ${operationNames(proposal)}`,
  ];
  if (action === 'apply') {
    lines.push(`Digest: ${shortOperationsDigest(proposal)}`);
    lines.push(`One line: ${oneLineProposalSummary(proposal)}`);
  }
  lines.push(...formatConfirmationOperations(proposal));
  if (action === 'reject') {
    lines.push(`Reason: ${reason === '' ? '(none)' : clipProposalText(reason, 200)}`);
  }
  lines.push(`Action: ${action.toUpperCase()}`);
  return sanitizeTerminalText(lines.join('\n'));
}

// Short digest of the operations the confirmation is about: the same prefix the
// CLI prints, sent back so a proposal that changed in between is refused (S6).
function shortOperationsDigest(proposal: MemoryProposal): string {
  const digest = proposal.operations_digest;
  if (digest === undefined || digest === '') return 'unavailable';
  return sanitizeTerminalText(digest).slice(0, MAX_SHORT_DIGEST_CHARS);
}

function oneLineProposalSummary(proposal: MemoryProposal): string {
  const count = proposal.operations.length;
  const noun = count === 1 ? 'operation' : 'operations';
  const names = operationNames(proposal);
  const summary = clipProposalText(proposal.summary, MAX_ONE_LINE_SUMMARY_CHARS);
  return `${count} ${noun}: ${names} · ${summary}`;
}

async function confirmDecision(
  ctx: PiContext,
  title: string,
  message: string,
  cancelled: string,
): Promise<boolean> {
  let confirmed = false;
  try {
    confirmed = await ctx.ui.confirm(title, message);
  } catch {
    confirmed = false;
  }
  if (!confirmed) {
    safeNotify(ctx, cancelled, 'info');
    return false;
  }
  return true;
}

function readSingleProposalId(args: string, usage: string, ctx: PiContext): string | null {
  const trimmed = args.trim();
  const tokens = trimmed === '' ? [] : trimmed.split(/\s+/);
  if (tokens.length !== 1) {
    safeNotify(ctx, usage, 'warning');
    return null;
  }
  const id = tokens[0] ?? '';
  if (!isValidId(id)) {
    safeNotify(ctx, `${usage} (invalid proposal id)`, 'warning');
    return null;
  }
  return id;
}

async function handleApply(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const proposalId = readSingleProposalId(args, APPLY_USAGE, ctx);
  if (proposalId === null) return;
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:apply', deps.config), 'error');
    return;
  }
  if (!ctx.hasUI) {
    safeNotify(ctx, 'apply cancelled: interactive confirmation required', 'warning');
    return;
  }
  const proposal = await loadProposalForDecision(ctx, deps, proposalId, 'apply');
  if (proposal === null) return;
  const message = decisionConfirmationMessage(proposal, 'apply', '');
  const confirmed = await confirmDecision(
    ctx,
    'Confirm apply proposal',
    message,
    'apply cancelled: confirmation denied',
  );
  if (!confirmed) return;

  let result;
  try {
    result = await deps.client.applyProposal(
      proposalId,
      HUMAN_ACTOR,
      randomUUID(),
      proposal.operations_digest,
    );
  } catch {
    safeNotify(ctx, `mnemora:apply ${proposalId} failed: unexpected`, 'error');
    refreshPending(deps);
    return;
  }
  if (result.ok) {
    const value = result.value;
    const changed = value.changed_memory_ids.length;
    const stale =
      value.stale_memory_id === null ? '' : `, stale: ${clipText(value.stale_memory_id, 128)}`;
    safeNotify(
      ctx,
      `proposal ${value.proposal.id}: ${value.proposal.status} (${changed} changed${stale})`,
      'info',
    );
  } else if (result.error.kind === 'conflict') {
    safeNotify(
      ctx,
      `proposal ${proposalId} not applied: conflict (stale or already decided)`,
      'warning',
    );
  } else {
    safeNotify(ctx, failureText('mnemora:apply', result.error.kind), 'error');
  }
  refreshPending(deps);
}

async function handleReject(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const trimmed = args.trim();
  const tokens = trimmed === '' ? [] : trimmed.split(/\s+/);
  if (tokens.length < 1) {
    safeNotify(ctx, REJECT_USAGE, 'warning');
    return;
  }
  const proposalId = tokens[0] ?? '';
  if (!isValidId(proposalId)) {
    safeNotify(ctx, `${REJECT_USAGE} (invalid proposal id)`, 'warning');
    return;
  }
  const reason = tokens.slice(1).join(' ');
  if (reason.length > MAX_REASON_CHARS) {
    safeNotify(ctx, `reason must be at most ${MAX_REASON_CHARS} characters`, 'warning');
    return;
  }
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:reject', deps.config), 'error');
    return;
  }
  if (!ctx.hasUI) {
    safeNotify(ctx, 'reject cancelled: interactive confirmation required', 'warning');
    return;
  }
  const proposal = await loadProposalForDecision(ctx, deps, proposalId, 'reject');
  if (proposal === null) return;
  const message = decisionConfirmationMessage(proposal, 'reject', reason);
  const confirmed = await confirmDecision(
    ctx,
    'Confirm reject proposal',
    message,
    'reject cancelled: confirmation denied',
  );
  if (!confirmed) return;

  let result;
  try {
    result = await deps.client.rejectProposal(
      proposalId,
      HUMAN_ACTOR,
      randomUUID(),
      reason === '' ? undefined : reason,
    );
  } catch {
    safeNotify(ctx, `mnemora:reject ${proposalId} failed: unexpected`, 'error');
    refreshPending(deps);
    return;
  }
  if (result.ok) {
    const value = result.value;
    safeNotify(ctx, `proposal ${value.proposal.id}: ${value.proposal.status}`, 'info');
  } else if (result.error.kind === 'conflict') {
    safeNotify(
      ctx,
      `proposal ${proposalId} not rejected: conflict (already decided or not pending)`,
      'warning',
    );
  } else {
    safeNotify(ctx, failureText('mnemora:reject', result.error.kind), 'error');
  }
  refreshPending(deps);
}

function readHistoryTopic(args: string, ctx: PiContext): string | null {
  const trimmed = args.trim();
  if (
    trimmed === '' ||
    trimmed.length > MAX_TOPIC_CHARS ||
    /[\x00-\x1f\x7f]/.test(trimmed) ||
    looksLikeSecret(trimmed)
  ) {
    safeNotify(ctx, `${HISTORY_USAGE} (invalid topic)`, 'warning');
    return null;
  }
  return trimmed;
}

async function handleHistory(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const topic = readHistoryTopic(args, ctx);
  if (topic === null) return;
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:history', deps.config), 'error');
    return;
  }
  let result;
  try {
    result = await deps.client.memoryHistory(topic);
  } catch {
    safeNotify(ctx, 'mnemora:history failed: unexpected', 'error');
    return;
  }
  if (!result.ok) {
    safeNotify(ctx, failureText('mnemora:history', result.error.kind), 'error');
    return;
  }
  const entries = result.value.entries;
  const label = clipText(topic, 100);
  if (entries.length === 0) {
    safeNotify(ctx, `no history for topic "${label}"`, 'info');
    return;
  }
  const lines = [`history for topic "${label}" (${entries.length} entries):`];
  for (const entry of entries) {
    const period = `${entry.valid_from ?? 'start'} -> ${entry.valid_to ?? 'current'}`;
    const content =
      entry.content === null ? '(no content)' : clipText(entry.content, MAX_HISTORY_CONTENT_CHARS);
    let line = `- ${entry.memory_id} [${entry.kind}/${entry.state}] ${period}: ${content}`;
    if (entry.superseded_by !== null) line += ` superseded_by=${entry.superseded_by}`;
    if (entry.applies_to !== null && entry.applies_to.length > 0) {
      line += ` applies_to: ${entry.applies_to.map((item) => clipText(item, 60)).join(', ')}`;
    }
    if (entry.suggested_kind !== null) line += ` suggested_kind=${entry.suggested_kind}`;
    lines.push(line);
  }
  safeNotify(ctx, lines.join('\n'), 'info');
}

async function handleDeleteOrigin(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const trimmed = args.trim();
  const tokens = trimmed === '' ? [] : trimmed.split(/\s+/);
  if (tokens.length < 2) {
    safeNotify(ctx, DELETE_ORIGIN_USAGE, 'warning');
    return;
  }
  const sessionId = tokens[0] ?? '';
  if (!isValidId(sessionId)) {
    safeNotify(ctx, `${DELETE_ORIGIN_USAGE} (invalid session id)`, 'warning');
    return;
  }
  const reason = tokens.slice(1).join(' ');
  if (reason.length > MAX_REASON_CHARS) {
    safeNotify(ctx, `reason must be at most ${MAX_REASON_CHARS} characters`, 'warning');
    return;
  }
  if (reason.length > MAX_DELETE_ORIGIN_REASON_CHARS) {
    safeNotify(
      ctx,
      `reason must be at most ${MAX_DELETE_ORIGIN_REASON_CHARS} characters`,
      'warning',
    );
    return;
  }
  if (redactText(reason).redactions > 0) {
    safeNotify(ctx, 'reason must not contain credential-like text', 'warning');
    return;
  }
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:delete-origin', deps.config), 'error');
    return;
  }
  if (!ctx.hasUI) {
    safeNotify(ctx, 'delete-origin cancelled: interactive confirmation required', 'warning');
    return;
  }
  const confirmedReason = clipProposalText(reason, MAX_DELETE_ORIGIN_REASON_CHARS);
  const message = sanitizeTerminalText(
    [
      `Session: ${clipProposalText(sessionId, 128)}`,
      `Reason: ${confirmedReason}`,
      'Effect: permanently removes memories and evidence whose only origin is this session; shared memories are kept.',
      'Action: DELETE ORIGIN',
    ].join('\n'),
  );
  const confirmed = await confirmDecision(
    ctx,
    'Confirm delete by origin',
    message,
    'delete-origin cancelled: confirmation denied',
  );
  if (!confirmed) return;

  let result;
  try {
    result = await deps.client.deleteMemoryOrigin(
      sessionId,
      HUMAN_ACTOR,
      randomUUID(),
      confirmedReason,
    );
  } catch {
    safeNotify(ctx, 'mnemora:delete-origin failed: unexpected', 'error');
    refreshPending(deps);
    return;
  }
  if (result.ok) {
    const value = result.value;
    safeNotify(
      ctx,
      `origin ${clipText(value.session_id, 100)}: ` +
        `${value.deleted_memory_ids.length} deleted, ${value.kept_memory_ids.length} kept, ` +
        `${value.removed_evidence} evidence removed, ` +
        `${value.updated_proposals} proposals updated, ` +
        `${value.updated_verdicts} verdicts updated ` +
        `(audit ${clipText(value.audit_event_id, 128)})`,
      'info',
    );
  } else {
    safeNotify(ctx, failureText('mnemora:delete-origin', result.error.kind), 'error');
  }
  refreshPending(deps);
}

function formatTier2Config(config: Tier2Config): string {
  const updatedAt = config.updated_at === null ? 'never' : clipText(config.updated_at, 64);
  const updatedBy = config.updated_by === null ? 'never' : clipProposalText(config.updated_by, 128);
  return [
    `tier 2 auto-apply: ${config.enabled ? 'enabled' : 'disabled'}`,
    `project: ${clipText(config.project_id, 128)}`,
    `veto window: ${config.veto_window_seconds} seconds`,
    `updated at: ${updatedAt}`,
    `updated by: ${updatedBy}`,
  ].join('\n');
}

function formatTier2Digest(digest: Tier2Digest): string {
  if (digest.entries.length === 0) return 'no auto-applied tier 2 proposals';
  const lines = [`tier 2 digest (${digest.entries.length} entries):`];
  for (const entry of digest.entries) {
    const window = entry.undo_available ? 'undo available' : 'window closed';
    const trust =
      entry.evidence_trust.length === 0
        ? 'none'
        : entry.evidence_trust.map((value) => clipText(value, 32)).join(', ');
    lines.push(
      `- ${clipText(entry.proposal_id, 128)} [${window}] ` +
        `${clipText(entry.applied_at, 64)} -> ${clipText(entry.window_end, 64)}: ` +
        `${clipProposalText(entry.summary, MAX_PROPOSAL_SUMMARY_CHARS)}`,
    );
    lines.push(`  evidence_trust: ${trust}`);
    for (const operation of entry.operations) {
      lines.push(formatProposalOperationLine(operation));
    }
  }
  return lines.join('\n');
}

async function handleDigest(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  if (args.trim() !== '') {
    safeNotify(ctx, DIGEST_USAGE, 'warning');
    return;
  }
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:digest', deps.config), 'error');
    return;
  }
  let result;
  try {
    result = await deps.client.getTier2Digest();
  } catch {
    safeNotify(ctx, 'mnemora:digest failed: unexpected', 'error');
    return;
  }
  if (!result.ok) {
    safeNotify(ctx, failureText('mnemora:digest', result.error.kind), 'error');
    return;
  }
  safeNotify(ctx, formatTier2Digest(result.value), 'info');
}

async function handleUndo(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const trimmed = args.trim();
  const tokens = trimmed === '' ? [] : trimmed.split(/\s+/);
  if (tokens.length < 2) {
    safeNotify(ctx, UNDO_USAGE, 'warning');
    return;
  }
  const proposalId = tokens[0] ?? '';
  if (!isValidId(proposalId)) {
    safeNotify(ctx, `${UNDO_USAGE} (invalid proposal id)`, 'warning');
    return;
  }
  const reason = tokens.slice(1).join(' ');
  if (reason.length > MAX_REASON_CHARS) {
    safeNotify(ctx, `reason must be at most ${MAX_REASON_CHARS} characters`, 'warning');
    return;
  }
  if (reason.length > MAX_UNDO_REASON_CHARS) {
    safeNotify(ctx, `reason must be at most ${MAX_UNDO_REASON_CHARS} characters`, 'warning');
    return;
  }
  if (redactText(reason).redactions > 0) {
    safeNotify(ctx, 'reason must not contain credential-like text', 'warning');
    return;
  }
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:undo', deps.config), 'error');
    return;
  }
  if (!ctx.hasUI) {
    safeNotify(ctx, 'undo cancelled: interactive confirmation required', 'warning');
    return;
  }
  const confirmedReason = clipProposalText(reason, MAX_UNDO_REASON_CHARS);
  const message = sanitizeTerminalText(
    [
      `Proposal: ${clipText(proposalId, 128)}`,
      `Reason: ${confirmedReason}`,
      'Effect: reverts the auto-applied Tier 2 change inside its veto window.',
      'Action: UNDO',
    ].join('\n'),
  );
  const confirmed = await confirmDecision(
    ctx,
    'Confirm undo proposal',
    message,
    'undo cancelled: confirmation denied',
  );
  if (!confirmed) return;

  let result;
  try {
    result = await deps.client.undoProposal(proposalId, HUMAN_ACTOR, randomUUID(), confirmedReason);
  } catch {
    safeNotify(ctx, `mnemora:undo ${proposalId} failed: unexpected`, 'error');
    refreshPending(deps);
    return;
  }
  if (result.ok) {
    const value = result.value;
    const changed = value.changed_memory_ids.length;
    const stale =
      value.stale_memory_id === null ? '' : `, stale: ${clipText(value.stale_memory_id, 128)}`;
    safeNotify(
      ctx,
      `proposal ${clipText(value.proposal.id, 128)}: ${value.proposal.status} ` +
        `(${changed} changed${stale})`,
      'info',
    );
  } else if (result.error.kind === 'conflict') {
    safeNotify(
      ctx,
      `proposal ${proposalId} not undone: conflict (window expired, stale, or not auto-applied)`,
      'warning',
    );
  } else {
    safeNotify(ctx, failureText('mnemora:undo', result.error.kind), 'error');
  }
  refreshPending(deps);
}

async function handleTier2(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const trimmed = args.trim();
  const tokens = trimmed === '' ? [] : trimmed.split(/\s+/);
  const action = tokens[0];
  if (action !== 'show' && action !== 'enable' && action !== 'disable') {
    safeNotify(ctx, TIER2_USAGE, 'warning');
    return;
  }
  if (action === 'show') {
    if (tokens.length !== 1) {
      safeNotify(ctx, TIER2_USAGE, 'warning');
      return;
    }
    if (!isEnabled(deps.config)) {
      safeNotify(ctx, disabledFailureText('mnemora:tier2', deps.config), 'error');
      return;
    }
    let result;
    try {
      result = await deps.client.getTier2Config();
    } catch {
      safeNotify(ctx, 'mnemora:tier2 failed: unexpected', 'error');
      return;
    }
    if (!result.ok) {
      safeNotify(ctx, failureText('mnemora:tier2', result.error.kind), 'error');
      return;
    }
    safeNotify(ctx, formatTier2Config(result.value), 'info');
    return;
  }

  if (tokens.length > 2) {
    safeNotify(ctx, TIER2_USAGE, 'warning');
    return;
  }
  let windowSeconds: number | null = null;
  if (tokens.length === 2) {
    const raw = tokens[1] ?? '';
    if (!/^\d+$/.test(raw)) {
      safeNotify(ctx, `${TIER2_USAGE} (window seconds must be an integer)`, 'warning');
      return;
    }
    windowSeconds = Number(raw);
    if (
      !Number.isSafeInteger(windowSeconds) ||
      windowSeconds < MIN_TIER2_WINDOW_SECONDS ||
      windowSeconds > MAX_TIER2_WINDOW_SECONDS
    ) {
      safeNotify(
        ctx,
        `${TIER2_USAGE} (window seconds must be between ${MIN_TIER2_WINDOW_SECONDS} and ${MAX_TIER2_WINDOW_SECONDS})`,
        'warning',
      );
      return;
    }
  }
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:tier2', deps.config), 'error');
    return;
  }
  if (!ctx.hasUI) {
    safeNotify(ctx, `${action} cancelled: interactive confirmation required`, 'warning');
    return;
  }
  if (windowSeconds === null) {
    let current;
    try {
      current = await deps.client.getTier2Config();
    } catch {
      safeNotify(ctx, `mnemora:tier2 ${action} failed: unexpected`, 'error');
      return;
    }
    if (!current.ok) {
      safeNotify(ctx, failureText('mnemora:tier2', current.error.kind), 'error');
      return;
    }
    windowSeconds = current.value.veto_window_seconds;
  }
  const enabled = action === 'enable';
  const effect = enabled
    ? 'new low-risk Tier 2 proposals in this project are applied automatically and listed in the digest with a veto window.'
    : 'new low-risk Tier 2 proposals in this project stay pending for human review.';
  const message = sanitizeTerminalText(
    [
      `Project: ${clipText(deps.config.projectId, 128)}`,
      `Action: ${enabled ? 'ENABLE' : 'DISABLE'} TIER 2 AUTO-APPLY`,
      `Veto window: ${windowSeconds} seconds`,
      `Effect: ${effect}`,
    ].join('\n'),
  );
  const confirmed = await confirmDecision(
    ctx,
    `Confirm ${action} Tier 2 auto-apply`,
    message,
    `${action} cancelled: confirmation denied`,
  );
  if (!confirmed) return;

  let result;
  try {
    result = await deps.client.setTier2Config(enabled, windowSeconds, HUMAN_ACTOR);
  } catch {
    safeNotify(ctx, `mnemora:tier2 ${action} failed: unexpected`, 'error');
    refreshPending(deps);
    return;
  }
  if (result.ok) {
    const value = result.value;
    safeNotify(
      ctx,
      `tier 2 auto-apply for ${clipText(value.project_id, 128)}: ` +
        `${value.enabled ? 'enabled' : 'disabled'} ` +
        `(veto window ${value.veto_window_seconds}s)`,
      'info',
    );
  } else {
    safeNotify(ctx, failureText('mnemora:tier2', result.error.kind), 'error');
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

function envOf(deps: CommandDeps): Record<string, string | undefined> {
  return deps.env ?? process.env;
}

function modelRowText(role: ModelRole, selection: ModelSelection | undefined): string {
  return selection === undefined
    ? `${role}=off`
    : `${role}=${selection.model} thinking=${selection.thinking}`;
}

function findCatalogueEntry(
  catalogue: readonly ModelCatalogueEntry[],
  reference: string,
): ModelCatalogueEntry | undefined {
  return catalogue.find((entry) => entry.reference === reference);
}

function promptSelect(
  ctx: PiContext,
  title: string,
  options: readonly string[],
): Promise<string | undefined> | null {
  const select = ctx.ui.select;
  if (select === undefined) return null;
  try {
    return Promise.resolve(select.call(ctx.ui, title, [...options]));
  } catch {
    return null;
  }
}

async function selectRoleRow(
  ctx: PiContext,
  role: ModelRole,
  catalogue: readonly ModelCatalogueEntry[],
): Promise<{ cancelled: true } | { cancelled: false; selection: ModelSelection | null }> {
  const options = [CURATOR_OFF_OPTION, ...catalogue.map((entry) => entry.reference)];
  const modelPrompt = promptSelect(ctx, `Select ${role} model`, options);
  if (modelPrompt === null) return { cancelled: true };
  const choice = await modelPrompt;
  if (choice === undefined) return { cancelled: true };
  if (choice === CURATOR_OFF_OPTION) return { cancelled: false, selection: null };
  const entry = findCatalogueEntry(catalogue, choice);
  if (entry === undefined) {
    safeNotify(ctx, `${MODELS_USAGE} (unknown model ${clipText(choice, 100)})`, 'warning');
    return { cancelled: true };
  }
  if (entry.pinnedThinking !== undefined) {
    return {
      cancelled: false,
      selection: { model: entry.reference, thinking: entry.pinnedThinking },
    };
  }
  const levels = supportedThinkingLevels(entry.model);
  const effortPrompt = promptSelect(
    ctx,
    `Select ${role} reasoning effort`,
    levels.length > 0 ? levels : ['off'],
  );
  if (effortPrompt === null) return { cancelled: true };
  const effort = await effortPrompt;
  if (effort === undefined) return { cancelled: true };
  const thinking = clampThinkingLevel(entry.model, effort);
  return {
    cancelled: false,
    selection: { model: entry.reference, thinking },
  };
}

async function handleModels(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const trimmed = args.trim();
  const env = envOf(deps);
  if (trimmed === 'show') {
    const loaded = loadModelProfiles(env);
    if (loaded.corrupt) {
      safeNotify(ctx, 'models config corrupt: fix or remove models.json', 'warning');
      return;
    }
    safeNotify(ctx, formatModelProfiles(loaded.profiles), 'info');
    return;
  }
  if (trimmed !== '') {
    safeNotify(ctx, MODELS_USAGE, 'warning');
    return;
  }
  const loaded = loadModelProfiles(env);
  if (loaded.corrupt) {
    safeNotify(ctx, 'models config corrupt: fix or remove models.json', 'warning');
    return;
  }
  if (!ctx.hasUI) {
    safeNotify(ctx, 'models cancelled: interactive selection required', 'warning');
    return;
  }
  const catalogue = catalogueFromContext(ctx);
  if (catalogue.length === 0) {
    safeNotify(ctx, 'no models registered in Pi', 'warning');
    return;
  }
  const previous = loaded.profiles;
  const next: Partial<Record<ModelRole, ModelSelection>> = {};
  for (const role of MODEL_ROLES) {
    const result = await selectRoleRow(ctx, role, catalogue);
    if (result.cancelled) {
      safeNotify(ctx, 'models cancelled: selection cancelled', 'info');
      return;
    }
    if (result.selection !== null) next[role] = result.selection;
  }
  const message = sanitizeTerminalText(
    [
      'Save Mnemora model selection (adapter configuration, never the memory database):',
      ...MODEL_ROLES.map(
        (role) =>
          `${role}: ${next[role] === undefined ? 'off' : `${clipText(next[role]!.model, 128)} thinking=${next[role]!.thinking}`}`,
      ),
      `Previous: ${MODEL_ROLES.map((role) => modelRowText(role, previous[role])).join('; ')}`,
      'Action: SAVE MODELS',
    ].join('\n'),
  );
  const confirmed = await confirmDecision(
    ctx,
    'Confirm Mnemora model selection',
    message,
    'models cancelled: confirmation denied',
  );
  if (!confirmed) return;
  try {
    saveModelProfiles(env, next);
  } catch {
    safeNotify(ctx, 'models failed: selection not saved', 'error');
    return;
  }
  const summary = MODEL_ROLES.map((role) =>
    next[role] === undefined ? `${role}=off` : modelRowText(role, next[role]),
  ).join('; ');
  safeNotify(ctx, `models saved: ${summary}`, 'info');
}

function payloadContainsSecret(payload: CuratorModelRequestPayload): boolean {
  const values: (string | null | undefined)[] = [
    payload.memory.content,
    payload.memory.topic_key,
    ...payload.candidates.flatMap((candidate) => [candidate.content, candidate.topic_key]),
    ...payload.excerpts,
  ];
  return values.some((value) => value !== null && value !== undefined && looksLikeSecret(value));
}

function parseCuratorModelResponse(
  raw: string,
  candidateIds: readonly string[],
): CuratorModelResponse | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return null;
  const record = parsed as Record<string, unknown>;
  for (const key of Object.keys(record)) {
    if (key !== 'relations' && key !== 'kind' && key !== 'topic_key') return null;
  }
  const relationsRaw = record.relations;
  if (!Array.isArray(relationsRaw)) return null;
  const allowed = new Set(candidateIds);
  const seen = new Set<string>();
  const relations: {
    memory_id: string;
    relation: 'same' | 'replaces' | 'different';
    reason: string;
  }[] = [];
  for (const item of relationsRaw) {
    if (typeof item !== 'object' || item === null || Array.isArray(item)) return null;
    const entry = item as Record<string, unknown>;
    for (const key of Object.keys(entry)) {
      if (key !== 'memory_id' && key !== 'relation' && key !== 'reason') return null;
    }
    const { memory_id: memoryId, relation, reason } = entry;
    if (typeof memoryId !== 'string' || !allowed.has(memoryId) || seen.has(memoryId)) {
      return null;
    }
    if (
      typeof relation !== 'string' ||
      !(CURATOR_RELATIONS as readonly string[]).includes(relation)
    ) {
      return null;
    }
    if (
      typeof reason !== 'string' ||
      reason.trim() === '' ||
      reason.trim().length > MAX_CURATOR_REASON_CHARS ||
      looksLikeSecret(reason)
    ) {
      return null;
    }
    seen.add(memoryId);
    relations.push({
      memory_id: memoryId,
      relation: relation as 'same' | 'replaces' | 'different',
      reason: reason.trim(),
    });
  }
  const result: { relations: typeof relations; kind?: MemoryKind; topic_key?: string } = {
    relations,
  };
  if (record.kind !== undefined) {
    if (
      typeof record.kind !== 'string' ||
      !(CURATOR_KINDS as readonly string[]).includes(record.kind)
    ) {
      return null;
    }
    result.kind = record.kind as MemoryKind;
  }
  if (record.topic_key !== undefined) {
    if (
      typeof record.topic_key !== 'string' ||
      record.topic_key.trim() === '' ||
      record.topic_key.trim().length > MAX_CURATOR_TOPIC_KEY_CHARS ||
      looksLikeSecret(record.topic_key)
    ) {
      return null;
    }
    result.topic_key = record.topic_key.trim();
  }
  return result;
}

function assistantText(message: HarnessAssistantMessage): string | null {
  const text = message.content
    .filter((block) => block.type === 'text' && typeof block.text === 'string')
    .map((block) => block.text ?? '')
    .join('');
  return text.trim() === '' ? null : text;
}

type HarnessModelOutcome =
  | { readonly kind: 'message'; readonly message: HarnessAssistantMessage }
  | { readonly kind: 'timeout' }
  | { readonly kind: 'failed'; readonly error: string | null };

function curatorMaxTokens(thinking: ThinkingLevel): number {
  return CURATOR_MAX_TOKENS + (CURATOR_REASONING_TOKEN_BUDGET[thinking] ?? 0);
}

// The provider error text is untrusted server-side text: redact credentials,
// neutralize terminal escapes and control characters, and clip it.
function sanitizedProviderError(raw: string | undefined): string | null {
  if (typeof raw !== 'string') return null;
  const clean = clipText(redactText(raw).text, MAX_PROVIDER_ERROR_CHARS);
  return clean === '' ? null : clean;
}

async function callHarnessModel(
  ctx: PiContext,
  model: HarnessModel,
  payload: CuratorModelRequestPayload,
  thinking: ThinkingLevel,
  timestamp: number,
  timer: Timer,
): Promise<HarnessModelOutcome> {
  const registry = ctx.modelRegistry;
  if (registry === undefined) return { kind: 'failed', error: null };
  const context: HarnessModelContext = {
    systemPrompt: CURATOR_SYSTEM_PROMPT,
    messages: [
      {
        role: 'user',
        content: [{ type: 'text', text: JSON.stringify(payload) }],
        timestamp,
      },
    ],
  };
  const controller = new AbortController();
  let timedOut = false;
  let handle: unknown;
  const deadline = new Promise<HarnessModelOutcome>((resolve) => {
    handle = timer.setTimeout(() => {
      timedOut = true;
      controller.abort();
      resolve({ kind: 'timeout' });
    }, CURATOR_MODEL_DEADLINE_MS);
  });
  const options = {
    reasoning: thinking,
    maxTokens: curatorMaxTokens(thinking),
    temperature: 0,
    signal: controller.signal,
  };
  const call = async (): Promise<HarnessModelOutcome> => {
    try {
      if (registry.complete !== undefined) {
        return { kind: 'message', message: await registry.complete(model, context, options) };
      }
      if (registry.streamSimple !== undefined) {
        return {
          kind: 'message',
          message: await registry.streamSimple(model, context, options).result(),
        };
      }
    } catch (error) {
      if (timedOut || controller.signal.aborted) return { kind: 'timeout' };
      return {
        kind: 'failed',
        error: error instanceof Error ? sanitizedProviderError(error.message) : null,
      };
    }
    return { kind: 'failed', error: null };
  };
  try {
    return await Promise.race([call(), deadline]);
  } finally {
    timer.clearTimeout(handle);
  }
}

// One spend record per curator model call: sizes and identifiers only, never the
// prompt or the answer text (S2, W1b). Fail-open: the ledger never breaks a command.
function reportCuratorSpend(
  deps: CommandDeps,
  ctx: PiContext,
  payload: CuratorModelRequestPayload,
  outcome: HarnessModelOutcome,
): void {
  if (deps.spend === undefined) return;
  try {
    let characters = CURATOR_SYSTEM_PROMPT.length;
    try {
      characters += JSON.stringify(payload).length;
    } catch {
      // A payload that cannot be sized is still reported with the prompt size.
    }
    let actualTokens: number | null = null;
    if (outcome.kind === 'message') {
      const text = assistantText(outcome.message);
      if (text !== null) characters += text.length;
      actualTokens = reportedTotalTokens(outcome.message);
    }
    deps.spend.report({
      source: 'curator_model',
      feature: 'curator',
      reasonCode: 'curator_draft',
      characters,
      sessionId: readSessionId(ctx),
      actualTokens,
      // `used` stays unset: a drafted proposal is decided later by a person, so
      // whether the call's content was used is not known when it is reported.
    });
  } catch {
    // Spending reporting is fail-open everywhere.
  }
}

// Real usage is recorded only when the harness reports it; otherwise the entry
// stays an estimate.
function reportedTotalTokens(message: HarnessAssistantMessage): number | null {
  const usage = message.usage;
  if (usage === undefined) return null;
  const amount = (value: unknown): number =>
    typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : 0;
  const total = amount(usage.totalTokens);
  if (total > 0) return total;
  const sum =
    amount(usage.input) + amount(usage.output) + amount(usage.cacheRead) + amount(usage.cacheWrite);
  if (sum > 0) return sum;
  // A reported total of zero is still real usage; only absent usage stays null.
  return usage.totalTokens === 0 ? 0 : null;
}

async function handleCurate(args: string, ctx: PiContext, deps: CommandDeps): Promise<void> {
  const trimmed = args.trim();
  const tokens = trimmed === '' ? [] : trimmed.split(/\s+/);
  if (tokens.length !== 1) {
    safeNotify(ctx, CURATE_USAGE, 'warning');
    return;
  }
  const memoryId = tokens[0] ?? '';
  if (!isValidId(memoryId)) {
    safeNotify(ctx, `${CURATE_USAGE} (invalid memory id)`, 'warning');
    return;
  }
  if (!isEnabled(deps.config)) {
    safeNotify(ctx, disabledFailureText('mnemora:curate', deps.config), 'error');
    return;
  }
  const env = envOf(deps);
  const loadedProfiles = loadModelProfiles(env);
  if (loadedProfiles.corrupt) {
    safeNotify(ctx, 'models config corrupt: fix or remove models.json', 'warning');
    return;
  }
  const selection = loadedProfiles.profiles.curator;
  if (selection === undefined) {
    safeNotify(ctx, 'curator model off: choose a model with /mnemora:models', 'info');
    return;
  }
  const catalogue = catalogueFromContext(ctx);
  const entry = findCatalogueEntry(catalogue, selection.model);
  if (entry === undefined) {
    safeNotify(
      ctx,
      `curator model ${clipText(selection.model, 100)} is not registered in Pi`,
      'warning',
    );
    return;
  }
  const profile: CuratorModelProfileRequest = {
    provider_id: entry.provider,
    model_id: entry.id,
    reasoning_effort: selection.thinking,
  };
  const confirmation = isModelConfirmed(env, entry.provider, entry.id);
  if (confirmation.corrupt) {
    safeNotify(ctx, 'consent config corrupt: fix or remove model-consent.json', 'warning');
    return;
  }
  if (!confirmation.confirmed) {
    if (!ctx.hasUI) {
      safeNotify(ctx, 'curate cancelled: interactive confirmation required', 'warning');
      return;
    }
    const message = curatorDisclosureText(entry.provider, entry.id);
    let confirmed = false;
    try {
      confirmed = await ctx.ui.confirm('Confirm curator model disclosure', message);
    } catch {
      confirmed = false;
    }
    if (!confirmed) {
      safeNotify(ctx, 'curate cancelled: confirmation denied', 'info');
      return;
    }
    try {
      recordModelConfirmation(env, entry.provider, entry.id);
    } catch {
      safeNotify(ctx, 'curate failed: consent not stored', 'error');
      return;
    }
  }
  let requestResult;
  try {
    requestResult = await deps.client.requestCuratorModelContext({
      project_id: deps.config.projectId,
      memory_id: memoryId,
      profile,
    });
  } catch {
    safeNotify(ctx, 'mnemora:curate failed: unexpected', 'error');
    return;
  }
  if (!requestResult.ok) {
    safeNotify(ctx, failureText('mnemora:curate', requestResult.error.kind), 'error');
    return;
  }
  const payload = requestResult.value.request;
  if (payloadContainsSecret(payload)) {
    safeNotify(
      ctx,
      'mnemora:curate blocked: outbound request contains secret-like text; nothing sent',
      'warning',
    );
    return;
  }
  const outcome = await callHarnessModel(
    ctx,
    entry.model,
    payload,
    selection.thinking,
    deps.clock?.now() ?? Date.now(),
    deps.timer ?? systemTimer,
  );
  reportCuratorSpend(deps, ctx, payload, outcome);
  if (outcome.kind === 'timeout') {
    safeNotify(
      ctx,
      `curator model timed out after ${CURATOR_DEADLINE_SECONDS}s; nothing stored`,
      'error',
    );
    return;
  }
  if (outcome.kind === 'failed') {
    safeNotify(
      ctx,
      outcome.error === null
        ? 'curator model call failed; nothing stored'
        : `curator model call failed: ${outcome.error}; nothing stored`,
      'error',
    );
    return;
  }
  const answer = outcome.message;
  if (answer.stopReason === 'error') {
    const detail = sanitizedProviderError(answer.errorMessage);
    safeNotify(
      ctx,
      detail === null
        ? 'curator model provider error; nothing stored'
        : `curator model provider error: ${detail}; nothing stored`,
      'error',
    );
    return;
  }
  if (answer.stopReason === 'aborted') {
    safeNotify(ctx, 'curator model call aborted; nothing stored', 'error');
    return;
  }
  const text = assistantText(answer);
  const candidateIds = payload.candidates.map((candidate) => candidate.memory_id);
  const response = text === null ? null : parseCuratorModelResponse(text, candidateIds);
  if (response === null) {
    safeNotify(ctx, 'invalid model response discarded; nothing stored', 'warning');
    return;
  }
  let submitResult;
  try {
    submitResult = await deps.client.submitCuratorModelDraft({
      project_id: deps.config.projectId,
      memory_id: memoryId,
      candidate_ids: candidateIds,
      profile,
      response,
    });
  } catch {
    safeNotify(ctx, 'mnemora:curate failed: unexpected', 'error');
    return;
  }
  if (!submitResult.ok) {
    safeNotify(ctx, failureText('mnemora:curate', submitResult.error.kind), 'error');
    return;
  }
  const proposals = submitResult.value.proposals;
  refreshPending(deps);
  if (proposals.length === 0) {
    safeNotify(ctx, 'curator drafted no proposals', 'info');
    return;
  }
  const ids = proposals.map((proposal) => clipText(proposal.id, 128)).join(', ');
  safeNotify(ctx, `curator drafted ${proposals.length} proposal(s): ${ids}`, 'info');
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
  host.registerCommand('mnemora:review', {
    description: 'List pending memory proposals awaiting human review',
    handler: wrap('mnemora:review', deps, (args, ctx) => handleReview(args, ctx, deps)),
  });
  host.registerCommand('mnemora:apply', {
    description: 'Apply a pending memory proposal after human confirmation: /mnemora:apply <id>',
    handler: wrap('mnemora:apply', deps, (args, ctx) => handleApply(args, ctx, deps)),
  });
  host.registerCommand('mnemora:reject', {
    description:
      'Reject a pending memory proposal after human confirmation: /mnemora:reject <id> [reason...]',
    handler: wrap('mnemora:reject', deps, (args, ctx) => handleReject(args, ctx, deps)),
  });
  host.registerCommand('mnemora:history', {
    description: 'Show the validity history of a memory topic: /mnemora:history <topic>',
    handler: wrap('mnemora:history', deps, (args, ctx) => handleHistory(args, ctx, deps)),
  });
  host.registerCommand('mnemora:delete-origin', {
    description:
      'Delete everything that came from one session after human confirmation: ' +
      '/mnemora:delete-origin <session-id> <reason...> ' +
      '(reason at most 200 characters, no credential-like text; confirmed verbatim)',
    handler: wrap('mnemora:delete-origin', deps, (args, ctx) =>
      handleDeleteOrigin(args, ctx, deps),
    ),
  });
  host.registerCommand('mnemora:digest', {
    description: 'Show the auto-applied Tier 2 proposals awaiting human review',
    handler: wrap('mnemora:digest', deps, (args, ctx) => handleDigest(args, ctx, deps)),
  });
  host.registerCommand('mnemora:undo', {
    description:
      'Undo an auto-applied Tier 2 proposal after human confirmation: ' +
      '/mnemora:undo <proposal-id> <reason...> ' +
      '(reason at most 200 characters, no credential-like text; confirmed verbatim)',
    handler: wrap('mnemora:undo', deps, (args, ctx) => handleUndo(args, ctx, deps)),
  });
  host.registerCommand('mnemora:tier2', {
    description:
      'Show or change Tier 2 auto-apply configuration: ' +
      '/mnemora:tier2 show|enable|disable [window-seconds]',
    handler: wrap('mnemora:tier2', deps, (args, ctx) => handleTier2(args, ctx, deps)),
  });
  host.registerCommand('mnemora:models', {
    description:
      'Choose the curator and consultant models from those registered in Pi and their ' +
      'reasoning effort: /mnemora:models [show]',
    handler: wrap('mnemora:models', deps, (args, ctx) => handleModels(args, ctx, deps)),
  });
  host.registerCommand('mnemora:curate', {
    description:
      'Draft pending proposals for one memory with the chosen curator model: ' +
      '/mnemora:curate <memory-id>',
    handler: wrap('mnemora:curate', deps, (args, ctx) => handleCurate(args, ctx, deps)),
  });
}
