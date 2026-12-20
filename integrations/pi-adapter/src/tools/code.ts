import type {
  CodeGraphNode,
  CodeGraphResponse,
  CodeImpactResponse,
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
  const result =
    action === 'callers'
      ? await deps.client.codeCallers(symbol, limit, { signal })
      : await deps.client.codeCallees(symbol, limit, { signal });
  if (!result.ok) {
    return clientErrorResult(
      prefix,
      result.error,
      result.error.kind === 'not_found' ? NOT_REGISTERED_HINT : undefined,
    );
  }
  return graphResult(action, result.value);
}

function graphResult(action: 'callers' | 'callees', value: CodeGraphResponse): ToolResult {
  const lines = [
    `${action} of ${value.root.qualified_name}: ${value.nodes.length} node(s), ` +
      `${value.relations.length} relation(s)${value.truncated ? ' (truncated)' : ''}`,
  ];
  if (value.nodes.length === 0) lines.push('no matches');
  for (const node of value.nodes) lines.push(graphNodeLine(node));
  return okResult(lines.join('\n'), {
    action,
    root_id: value.root.id,
    nodes: value.returned_nodes,
    relations: value.returned_edges,
    truncated: value.truncated,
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
  const result = await deps.client.codeImpact(symbol, limit, { signal });
  if (!result.ok) {
    return clientErrorResult(
      prefix,
      result.error,
      result.error.kind === 'not_found' ? NOT_REGISTERED_HINT : undefined,
    );
  }
  return impactResult(result.value);
}

function impactResult(value: CodeImpactResponse): ToolResult {
  const lines = [
    `impact of ${value.root.qualified_name}: direct ${value.direct.length}, ` +
      `transitive ${value.transitive.length}${value.truncated ? ' (truncated)' : ''}`,
  ];
  if (value.direct.length === 0 && value.transitive.length === 0) lines.push('no matches');
  for (const node of value.direct) lines.push(`direct ${graphNodeLine(node)}`);
  for (const node of value.transitive) lines.push(`transitive ${graphNodeLine(node)}`);
  return okResult(lines.join('\n'), {
    action: 'impact',
    root_id: value.root.id,
    direct: value.direct.length,
    transitive: value.transitive.length,
    truncated: value.truncated,
  });
}
