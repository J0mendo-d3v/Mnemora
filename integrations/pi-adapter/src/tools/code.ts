import type { ClientError, Result } from '../client';
import type {
  CodeGraphNode,
  CodeGraphResponse,
  CodeImpactResponse,
  CodeSearchResult,
  CodeUnresolvedRef,
  JsonObject,
} from '../contracts';
import { clipText } from '../format';
import type { ToolResult } from '../host';
import { clientErrorResult, disabledResult, isEnabled, okResult } from './result';
import type { ResolvedToolDeps } from './types';
import {
  InputError,
  readLimit,
  readPaths,
  readQuery,
  readSymbol,
  rejectUnknown,
  type Params,
} from './validate';

const NOT_REGISTERED_HINT =
  'register the project root in the backend first (or the symbol was not found)';

// Declared bounds (S8): candidate list returned for an ambiguous bare symbol
// and unresolved caller lines rendered to explain an empty graph result.
export const CODE_SYMBOL_CANDIDATE_LIMIT = 10;
export const CODE_UNRESOLVED_SHOWN_LIMIT = 3;

function isBareSymbolName(symbol: string): boolean {
  return !/[./\\:#]/.test(symbol);
}

function appendUnresolvedCallers(lines: string[], unresolved: readonly CodeUnresolvedRef[]): void {
  if (unresolved.length === 0) return;
  lines.push(`unresolved_callers: ${unresolved.length}`);
  for (const ref of unresolved.slice(0, CODE_UNRESOLVED_SHOWN_LIMIT)) {
    lines.push(
      `- unresolved ${ref.source_qualified_name} ${ref.source_file_path}:${ref.ref_start_line} ` +
        `${ref.kind} ${ref.name} (${ref.reason})`,
    );
  }
  if (unresolved.length > CODE_UNRESOLVED_SHOWN_LIMIT) {
    lines.push(`(+${unresolved.length - CODE_UNRESOLVED_SHOWN_LIMIT} more unresolved callers)`);
  }
}

export async function runCodeAction(
  action: string,
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  switch (action) {
    case 'explore':
      return explore(params, deps, signal);
    case 'search':
      return search(params, deps, signal);
    case 'callers':
      return graph('callers', params, deps, signal);
    case 'callees':
      return graph('callees', params, deps, signal);
    default:
      return impact(params, deps, signal);
  }
}

function jsonString(raw: JsonObject, key: string): string {
  const value = raw[key];
  return typeof value === 'string' ? value : '';
}

function jsonNumber(raw: JsonObject, key: string): number | null {
  const value = raw[key];
  return typeof value === 'number' ? value : null;
}

function jsonSymbolLine(raw: JsonObject): string {
  const qualified = jsonString(raw, 'qualified_name') || jsonString(raw, 'name') || '(unknown)';
  const kind = jsonString(raw, 'kind');
  const filePath = jsonString(raw, 'file_path');
  const startLine = jsonNumber(raw, 'start_line');
  const location = startLine === null ? filePath : `${filePath}:${startLine}`;
  const kindSuffix = kind === '' ? '' : ` [${kind}]`;
  return `- ${qualified}${kindSuffix} ${location}`.trimEnd();
}

function graphNodeLine(node: CodeGraphNode): string {
  const symbol = node.symbol;
  return `- ${symbol.qualified_name} [${symbol.kind}] ${symbol.file_path}:${symbol.start_line} depth=${node.depth}`;
}

async function explore(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_code explore';
  rejectUnknown(params, ['action', 'query', 'paths', 'limit']);
  const query = readQuery(params);
  const paths = readPaths(params);
  const limit = readLimit(params);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const request =
    paths.length > 0
      ? { query, focus_paths: paths, max_snippets: limit }
      : { query, max_snippets: limit };
  const result = await deps.client.codeExplore(request, { signal });
  if (!result.ok) {
    return clientErrorResult(
      prefix,
      result.error,
      result.error.kind === 'not_found' ? NOT_REGISTERED_HINT : undefined,
    );
  }
  const value = result.value;
  const lines = [
    `code explore "${clipText(query, 100)}": ${clipText(value.summary, 400)}`,
    `symbols=${value.relevant_symbols.length} relations=${value.relations.length} ` +
      `call_paths=${value.call_paths.length} snippets=${value.snippets.length} ` +
      `unresolved=${value.unresolved_refs.length}`,
  ];
  for (const symbol of value.relevant_symbols) lines.push(jsonSymbolLine(symbol));
  return okResult(lines.join('\n'), {
    action: 'explore',
    symbols: value.relevant_symbols.length,
    relations: value.relations.length,
    call_paths: value.call_paths.length,
    snippets: value.snippets.length,
  });
}

async function search(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_code search';
  rejectUnknown(params, ['action', 'query', 'paths', 'limit']);
  const query = readQuery(params);
  const paths = readPaths(params);
  if (paths.length > 1) {
    throw new InputError('paths accepts at most one path for action search');
  }
  const limit = readLimit(params);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const result = await deps.client.codeSearch(query, limit, paths[0], { signal });
  if (!result.ok) {
    return clientErrorResult(
      prefix,
      result.error,
      result.error.kind === 'not_found' ? NOT_REGISTERED_HINT : undefined,
    );
  }
  const items = result.value.results;
  const lines = [`symbol search "${clipText(query, 100)}": ${items.length} result(s)`];
  if (items.length === 0) lines.push('no matches');
  for (const item of items) {
    lines.push(
      `- ${item.qualified_name} [${item.kind}] ${item.file_path}:${item.start_line} score=${item.score}`,
    );
  }
  return okResult(lines.join('\n'), {
    action: 'search',
    count: items.length,
    symbol_ids: items.map((item) => item.id),
  });
}

type GraphActionResult = 'callers' | 'callees' | 'impact';

type SymbolRequestOutcome<T> =
  | { readonly kind: 'value'; readonly value: T }
  | { readonly kind: 'error'; readonly error: ClientError }
  | {
      readonly kind: 'candidates';
      readonly candidates: readonly CodeSearchResult[];
      readonly total: number;
    };

// S5: a bare name is resolved through one code search before giving up. A
// single exact name hit is selected; several (or fuzzy) hits become candidates
// and are never guessed among (S8).
async function requestWithBareFallback<T>(
  symbol: string,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
  request: (qualifiedName: string) => Promise<Result<T>>,
): Promise<SymbolRequestOutcome<T>> {
  const initial = await request(symbol);
  if (initial.ok) return { kind: 'value', value: initial.value };
  if (initial.error.kind !== 'not_found' || !isBareSymbolName(symbol)) {
    return { kind: 'error', error: initial.error };
  }
  const search = await deps.client.codeSearch(symbol, CODE_SYMBOL_CANDIDATE_LIMIT, undefined, {
    signal,
  });
  if (!search.ok) return { kind: 'error', error: search.error };
  const results = search.value.results;
  const exact = results.filter((item) => item.name === symbol);
  const hit = exact.length === 1 ? exact[0] : undefined;
  if (hit !== undefined) {
    const resolved = await request(hit.qualified_name);
    if (resolved.ok) return { kind: 'value', value: resolved.value };
    return { kind: 'error', error: resolved.error };
  }
  const pool = exact.length > 1 ? exact : results;
  return {
    kind: 'candidates',
    candidates: pool.slice(0, CODE_SYMBOL_CANDIDATE_LIMIT),
    total: pool.length,
  };
}

function candidatesResult(
  action: GraphActionResult,
  symbol: string,
  candidates: readonly CodeSearchResult[],
  total: number,
): ToolResult {
  const lines = [
    `${action} of "${clipText(symbol, 100)}": bare symbol not found; ${total} candidate(s)`,
  ];
  if (candidates.length === 0) lines.push('no matching symbol found');
  for (const item of candidates) {
    lines.push(`- ${item.qualified_name} [${item.kind}] ${item.file_path}:${item.start_line}`);
  }
  if (total > candidates.length) lines.push(`(+${total - candidates.length} more candidates)`);
  if (candidates.length > 0) lines.push('use a candidate qualified_name as symbol');
  return okResult(lines.join('\n'), {
    action,
    candidates: total,
    candidate_ids: candidates.map((item) => item.id),
  });
}

function requestOutcomeResult<T>(
  prefix: string,
  action: GraphActionResult,
  symbol: string,
  outcome: SymbolRequestOutcome<T>,
  formatValue: (value: T) => ToolResult,
): ToolResult {
  if (outcome.kind === 'error') {
    return clientErrorResult(
      prefix,
      outcome.error,
      outcome.error.kind === 'not_found' ? NOT_REGISTERED_HINT : undefined,
    );
  }
  if (outcome.kind === 'candidates') {
    return candidatesResult(action, symbol, outcome.candidates, outcome.total);
  }
  return formatValue(outcome.value);
}

async function graph(
  action: 'callers' | 'callees',
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = `mnemora_code ${action}`;
  rejectUnknown(params, ['action', 'symbol', 'limit']);
  const symbol = readSymbol(params);
  const limit = readLimit(params);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const outcome = await requestWithBareFallback(symbol, deps, signal, (qualifiedName) =>
    action === 'callers'
      ? deps.client.codeCallers(qualifiedName, limit, { signal })
      : deps.client.codeCallees(qualifiedName, limit, { signal }),
  );
  return requestOutcomeResult(prefix, action, symbol, outcome, (value) =>
    graphResult(action, value),
  );
}

function graphResult(action: 'callers' | 'callees', value: CodeGraphResponse): ToolResult {
  const unresolved = value.unresolved_callers ?? [];
  const lines = [
    `${action} of ${value.root.qualified_name}: ${value.nodes.length} node(s), ` +
      `${value.relations.length} relation(s)${value.truncated ? ' (truncated)' : ''}`,
  ];
  if (value.nodes.length === 0) lines.push('no matches');
  for (const node of value.nodes) lines.push(graphNodeLine(node));
  appendUnresolvedCallers(lines, unresolved);
  return okResult(lines.join('\n'), {
    action,
    root_id: value.root.id,
    nodes: value.returned_nodes,
    relations: value.returned_edges,
    truncated: value.truncated,
    unresolved_callers: unresolved.length,
  });
}

async function impact(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_code impact';
  rejectUnknown(params, ['action', 'symbol', 'limit']);
  const symbol = readSymbol(params);
  const limit = readLimit(params);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const outcome = await requestWithBareFallback(symbol, deps, signal, (qualifiedName) =>
    deps.client.codeImpact(qualifiedName, limit, { signal }),
  );
  return requestOutcomeResult(prefix, 'impact', symbol, outcome, impactResult);
}

function impactResult(value: CodeImpactResponse): ToolResult {
  const unresolved = value.unresolved_callers ?? [];
  const lines = [
    `impact of ${value.root.qualified_name}: direct ${value.direct.length}, ` +
      `transitive ${value.transitive.length}${value.truncated ? ' (truncated)' : ''}`,
  ];
  if (value.direct.length === 0 && value.transitive.length === 0) lines.push('no matches');
  for (const node of value.direct) lines.push(`direct ${graphNodeLine(node)}`);
  for (const node of value.transitive) lines.push(`transitive ${graphNodeLine(node)}`);
  appendUnresolvedCallers(lines, unresolved);
  return okResult(lines.join('\n'), {
    action: 'impact',
    root_id: value.root.id,
    direct: value.direct.length,
    transitive: value.transitive.length,
    truncated: value.truncated,
    unresolved_callers: unresolved.length,
  });
}
