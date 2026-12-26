import type { MemoryConfidence, MemoryType } from '../contracts';
import { formatUtcTimestamp } from '../events';
import { clipText } from '../format';
import type { PiContext, ToolResult } from '../host';
import { buildObservation } from './observation';
import {
  clientErrorResult,
  disabledResult,
  errorResult,
  isEnabled,
  okResult,
  safeNotify,
} from './result';
import { resolveToolSessionId } from './session';
import type { ResolvedToolDeps } from './types';
import {
  readEnum,
  readEvidenceRef,
  readId,
  readLimit,
  readObservationContent,
  readQuery,
  rejectUnknown,
  type Params,
} from './validate';

const MEMORY_TYPES: readonly MemoryType[] = [
  'PROJECT_MEMORY',
  'PERSONAL_GLOBAL_KNOWLEDGE',
  'USER_MEMORY',
];
const CONFIDENCES: readonly MemoryConfidence[] = ['LOW', 'MEDIUM', 'HIGH'];

export async function runMemoryAction(
  action: string,
  params: Params,
  ctx: PiContext,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  if (action === 'search') return search(params, deps, signal);
  if (action === 'get') return get(params, deps, signal);
  return submitObservation(params, ctx, deps, signal);
}

async function search(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_memory search';
  rejectUnknown(params, ['action', 'query', 'limit']);
  const query = readQuery(params);
  const limit = readLimit(params);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const result = await deps.client.memorySearch(query, limit, { signal });
  if (!result.ok) return clientErrorResult(prefix, result.error);
  const items = result.value.results;
  const lines = [`memory search "${clipText(query, 100)}": ${items.length} result(s)`];
  if (items.length === 0) lines.push('no matches');
  for (const item of items) {
    lines.push(
      `- ${item.memory_id} [${item.memory_type}/${item.state}/${item.confidence}] ` +
        `score=${item.score}: ${clipText(item.content, 200)}`,
    );
  }
  return okResult(lines.join('\n'), {
    action: 'search',
    count: items.length,
    memory_ids: items.map((item) => item.memory_id),
  });
}

async function get(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_memory get';
  rejectUnknown(params, ['action', 'id']);
  const id = readId(params, 'id');
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const result = await deps.client.memoryGet(id, { signal });
  if (!result.ok) return clientErrorResult(prefix, result.error);
  const memory = result.value;
  const text = [
    `memory ${memory.memory_id} [${memory.memory_type}/${memory.state}/${memory.confidence}] ` +
      `version ${memory.version_number}`,
    memory.content,
  ].join('\n');
  return okResult(text, {
    action: 'get',
    memory_id: memory.memory_id,
    state: memory.state,
    version_number: memory.version_number,
  });
}

async function submitObservation(
  params: Params,
  ctx: PiContext,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_memory submit_observation';
  rejectUnknown(params, ['action', 'content', 'evidence_ref', 'confidence', 'memory_type']);
  const content = readObservationContent(params);
  const evidenceRef = readEvidenceRef(params);
  const confidence = readEnum(params, 'confidence', CONFIDENCES, 'MEDIUM');
  const memoryType = readEnum(params, 'memory_type', MEMORY_TYPES, 'PROJECT_MEMORY');
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const sessionId = resolveToolSessionId(ctx);
  if (sessionId === null) {
    return errorResult(`${prefix} failed: no active session id`, 'no_session');
  }
  const observation = buildObservation({
    projectId: deps.config.projectId,
    content,
    evidenceRef,
    confidence,
    memoryType,
    sessionId,
    timestamp: formatUtcTimestamp(deps.clock.now()),
  });
  const result = await deps.client.memoryIngest(observation, { signal });
  if (!result.ok) return clientErrorResult(prefix, result.error);
  const value = result.value;
  if (!value.duplicate) {
    // Activity layer (S10): the saved line names the kind and a filtered fragment,
    // and shows only the id and the kind when the fragment is turned off.
    const line = deps.activity.saveNotification({
      kind: value.suggested_kind ?? 'fact',
      state: value.state,
      id: value.memory_id,
      content,
    });
    if (line !== null) safeNotify(ctx, line, 'info');
  }
  const text = [
    `memory_id: ${value.memory_id}`,
    `state: ${value.state}`,
    `duplicate: ${value.duplicate ? 'yes' : 'no'}`,
  ].join('\n');
  return okResult(text, {
    action: 'submit_observation',
    memory_id: value.memory_id,
    state: value.state,
    duplicate: value.duplicate,
  });

}
