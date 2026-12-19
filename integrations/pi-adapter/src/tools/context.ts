import { clipText, formatSnapshotSummary } from '../format';
import type { PiContext, ToolResult } from '../host';
import { clientErrorResult, disabledResult, errorResult, isEnabled, okResult } from './result';
import { resolveToolSessionId } from './session';
import type { ResolvedToolDeps } from './types';
import { readPaths, readQuery, rejectUnknown, type Params } from './validate';

export async function runContextAction(
  action: string,
  params: Params,
  ctx: PiContext,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  if (action === 'build') return build(params, deps, signal);
  return snapshot(params, ctx, deps, signal);
}

async function build(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_context build';
  rejectUnknown(params, ['action', 'query', 'paths']);
  const query = readQuery(params);
  const paths = readPaths(params);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const request =
    paths.length > 0
      ? { project_id: deps.config.projectId, query, focus_paths: paths }
      : { project_id: deps.config.projectId, query };
  const result = await deps.client.contextBuild(request, { signal });
  if (!result.ok) return clientErrorResult(prefix, result.error);
  const value = result.value;
  const contextPackage = value.package;
  const sectionKeys = Object.keys(contextPackage.items_by_section).sort();
  const sections = sectionKeys
    .map((key) => `${key}=${contextPackage.items_by_section[key]?.length ?? 0}`)
    .join(', ');
  const lines = [
    `context build "${clipText(query, 100)}"`,
    `context_hash: ${contextPackage.context_hash}`,
    `sections: ${sections === '' ? 'none' : sections}`,
    `citations: ${contextPackage.citations.length}`,
    `budget: ${JSON.stringify(contextPackage.budget)}`,
    `items: ${JSON.stringify(contextPackage.items_by_section)}`,
  ];
  return okResult(lines.join('\n'), {
    action: 'build',
    context_hash: contextPackage.context_hash,
    sections: sectionKeys.length,
    citations: contextPackage.citations.length,
    fused_candidates: value.diagnostics.fused_candidates,
    redactions: value.diagnostics.redactions,
  });
}

async function snapshot(
  params: Params,
  ctx: PiContext,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_context snapshot';
  rejectUnknown(params, ['action']);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const sessionId = resolveToolSessionId(ctx);
  if (sessionId === null) {
    return errorResult(`${prefix} failed: no active session id`, 'no_session');
  }
  const result = await deps.client.getSnapshot(sessionId, { signal });
  if (!result.ok) return clientErrorResult(prefix, result.error);
  const snapshot = result.value;
  return okResult(formatSnapshotSummary(snapshot), {
    action: 'snapshot',
    session_id: snapshot.session_id,
    pending_verdicts: snapshot.pending_verdicts,
    modified_files_total: snapshot.modified_files_total,
    compaction_count: snapshot.compaction_count,
  });
}
