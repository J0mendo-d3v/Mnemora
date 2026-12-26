import type { ClientError, Result } from '../client';
import type {
  CodeEvidenceValidation,
  CodeExploreResponse,
  CodeGraphNode,
  CodeGraphResponse,
  CodeGuideResponse,
  CodeImpactResponse,
  CodeSearchResult,
  CodeUnresolvedRef,
  JsonObject,
} from '../contracts';
import { clipText, utf8ByteLength } from '../format';
import type { ToolResult } from '../host';
import { clientErrorResult, disabledResult, isEnabled, okResult } from './result';
import type { ResolvedToolDeps } from './types';
import {
  InputError,
  readLimit,
  readPaths,
  readQuery,
  readRequiredString,
  readSymbol,
  rejectSecret,
  rejectUnknown,
  type Params,
} from './validate';

const NOT_REGISTERED_HINT =
  'register the project root in the backend first (or the symbol was not found)';

// Declared bounds (S8): candidate list returned for an ambiguous bare symbol,
// unresolved caller lines rendered to explain an empty graph result, the byte
// budget of the explore rendering and the guide/evidence input caps.
export const CODE_SYMBOL_CANDIDATE_LIMIT = 10;
export const CODE_UNRESOLVED_SHOWN_LIMIT = 3;
export const CODE_EXPLORE_BUDGET_BYTES = 4 * 1024;
export const CODE_GUIDE_INTENT_MAX_CHARS = 512;
export const CODE_EVIDENCE_TOKEN_MAX_CHARS = 8192;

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
    case 'impact':
      return impact(params, deps, signal);
    case 'guide':
      return guide(params, deps, signal);
    case 'validate_evidence':
      return validateEvidence(params, deps, signal);
    default:
      throw new InputError(`unknown code action "${action}"`);
  }
}

function graphNodeLine(node: CodeGraphNode): string {
  const symbol = node.symbol;
  return `- ${symbol.qualified_name} [${symbol.kind}] ${symbol.file_path}:${symbol.start_line} depth=${node.depth}`;
}

// ---------------------------------------------------------------- explore ---
// The backend explore answer is rendered as compact labeled text within
// CODE_EXPLORE_BUDGET_BYTES. Only what an agent needs to act is printed:
// qualified name, kind and line range, anchors, definitive anchor call paths,
// snippet bodies with line numbers, short `A -> B` edge lines (confidence only
// when the edge is not definitive), impact names, unresolved callers, freshness
// and truncation notes. Every other
// backend field is listed in CODE_EXPLORE_OMITTED_FIELDS with its reason, or
// reported by the context_limits truncation note (field-parity test).

const DEFINITIVE_CONFIDENCES: ReadonlySet<string> = new Set(['RESOLVED_EXACT', 'RESOLVED_STATIC']);

// Intentionally omitted explore response fields (S2, S10): each key is
// `<OpenApiModel>.<field>` and the value is the one-line reason it is not
// rendered. docs/pi-adapter.md mirrors this allowlist.
export const CODE_EXPLORE_OMITTED_FIELDS: Readonly<Record<string, string>> = {
  // Machine identifiers: qualified names identify symbols and edges.
  'CodeRelevantSymbolModel.id': 'machine symbol id; qualified_name identifies the symbol',
  'CodeSnippetModel.symbol_id': 'machine symbol id; the snippet carries path and qualified_name',
  'CodeCallPathModel.symbol_ids': 'machine symbol ids; call path edges carry qualified names',
  // Scope: the client is already bound to one tenant and project.
  'CodeRelevantSymbolModel.tenant_id':
    'scope metadata; the client is bound to one tenant and project',
  'CodeRelevantSymbolModel.project_id': 'scope metadata; the client is bound to one project',
  // Columns and duplicate spellings of the same location or name.
  'CodeRelevantSymbolModel.start_column': 'column position; the line range locates the symbol',
  'CodeRelevantSymbolModel.end_column': 'column position; the line range locates the symbol',
  'CodeRelevantSymbolModel.name': 'duplicate of the last segment of qualified_name',
  'CodeRelevantSymbolModel.language': 'derived from the file extension and kind',
  'CodeRelevantSymbolModel.score': 'ranking score; block order already conveys rank',
  // Nested graph-node symbols are names and coordinates only.
  'CodeSymbolModel.id': 'machine symbol id; qualified_name identifies the symbol',
  'CodeSymbolModel.tenant_id': 'scope metadata; the client is bound to one tenant',
  'CodeSymbolModel.project_id': 'scope metadata; the client is bound to one project',
  'CodeSymbolModel.name': 'duplicate of the last segment of qualified_name',
  'CodeSymbolModel.language': 'derived from the file extension and kind',
  'CodeSymbolModel.start_column': 'column position; the line range locates the symbol',
  'CodeSymbolModel.end_column': 'column position; the line range locates the symbol',
  'CodeSymbolModel.signature': 'already rendered on the relevant symbol line',
  'CodeSymbolModel.exported': 'already rendered on the relevant symbol line',
  // Edge internals: edges render as short `A -> B` lines.
  'CodeEdgeModel.source_id': 'machine symbol id; the edge carries qualified names',
  'CodeEdgeModel.source_file_path': 'endpoint locations are rendered on the symbol lines',
  'CodeEdgeModel.source_kind': 'symbol kind is rendered on the symbol lines',
  'CodeEdgeModel.target_id': 'machine symbol id; the edge carries qualified names',
  'CodeEdgeModel.target_file_path': 'endpoint locations are rendered on the symbol lines',
  'CodeEdgeModel.target_kind': 'symbol kind is rendered on the symbol lines',
  'CodeEdgeModel.strategy':
    'resolution internals; confidence states whether the edge is definitive',
  'CodeEdgeModel.evidence_source':
    'resolution internals; confidence states whether the edge is definitive',
  'CodeEdgeModel.ref_start_line': 'reference span internals; edges render name-based',
  'CodeEdgeModel.ref_start_column': 'reference span internals; edges render name-based',
  'CodeEdgeModel.ref_end_line': 'reference span internals; edges render name-based',
  'CodeEdgeModel.ref_end_column': 'reference span internals; edges render name-based',
  'CodeEdgeModel.depth': 'traversal depth; edges render as flat name pairs',
  // Call path nodes duplicate the path edges (rendered only for an edgeless path).
  'CodeCallPathModel.nodes':
    'duplicate of the path edges endpoints; rendered only for an edgeless path',
  // Impact relations duplicate the top-level relations block.
  'CodeImpactSummaryModel.relations': 'duplicate of the top-level relations block',
  // Unresolved reference internals.
  'CodeUnresolvedModel.source_id': 'machine symbol id; the line names the source symbol',
  'CodeUnresolvedModel.confidence': 'unresolved references are non-definitive by construction',
  'CodeUnresolvedModel.evidence_source':
    'resolution internals; unresolved lines keep kind and reason',
  'CodeUnresolvedModel.strategy': 'resolution internals; unresolved lines keep kind and reason',
  'CodeUnresolvedModel.ref_start_column': 'column position; the line number locates the reference',
  'CodeUnresolvedModel.ref_end_line':
    'reference span internals; the start line locates the reference',
  'CodeUnresolvedModel.ref_end_column':
    'reference span internals; the start line locates the reference',
  'CodeUnresolvedModel.retry_state': 'retry bookkeeping; not an action available to the agent',
  // Evidence internals.
  'CodeEvidenceModel.confidence': 'duplicate of the relations block confidence',
  'CodeEvidenceModel.strategy': 'resolution internals; evidence keeps kind, endpoints and location',
  'CodeEvidenceModel.evidence_source':
    'resolution internals; evidence keeps kind, endpoints and location',
  // Freshness bookkeeping.
  'CodeFreshnessModel.created': 'index accounting; status and modified/deleted carry freshness',
  'CodeFreshnessModel.unchanged': 'index accounting; status and modified/deleted carry freshness',
  'CodeFreshnessModel.skipped': 'index accounting; status and modified/deleted carry freshness',
  'CodeFreshnessModel.cached': 'server cache marker; status reports freshness',
  'CodeFreshnessModel.age_ms': 'cache age in milliseconds; status reports freshness',
  'CodeFreshnessModel.last_run':
    'index run bookkeeping; freshness status and counts carry the state',
  // Last-run summary and counts, reachable only through the omitted last_run.
  'CodeRunSummaryModel.run_id': 'index run bookkeeping; reached only through last_run',
  'CodeRunSummaryModel.kind': 'index run bookkeeping; reached only through last_run',
  'CodeRunSummaryModel.status': 'index run bookkeeping; reached only through last_run',
  'CodeRunSummaryModel.started_at': 'index run bookkeeping; reached only through last_run',
  'CodeRunSummaryModel.finished_at': 'index run bookkeeping; reached only through last_run',
  'CodeRunSummaryModel.duration_ms': 'index run bookkeeping; reached only through last_run',
  'CodeRunSummaryModel.error_summary': 'index run bookkeeping; reached only through last_run',
  'CodeRunSummaryModel.counts': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.discovered': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.created': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.modified': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.unchanged': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.deleted': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.moved': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.skipped': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.errors': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.symbols': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.edges': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.unresolved': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.duplicates_dropped': 'index run bookkeeping; reached only through last_run',
  'CodeRunCountsModel.unsupported_constructs':
    'index run bookkeeping; reached only through last_run',
  // Context limit bookkeeping; truncation flags are reported in the note.
  'CodeExploreContextLimitsModel.max_depth':
    'backend traversal bound already applied to the answer',
  'CodeExploreContextLimitsModel.max_nodes':
    'backend traversal bound already applied to the answer',
  'CodeExploreContextLimitsModel.max_edges':
    'backend traversal bound already applied to the answer',
  'CodeExploreContextLimitsModel.max_snippets':
    'backend snippet bound already applied to the answer',
  'CodeExploreContextLimitsModel.max_snippet_lines':
    'backend snippet bound already applied to the answer',
  'CodeExploreContextLimitsModel.max_chars':
    'backend character budget already applied to the answer',
  'CodeExploreContextLimitsModel.max_bytes': 'backend byte budget already applied to the answer',
  'CodeExploreContextLimitsModel.returned_nodes':
    'duplicate of the rendered symbol, relation and impact counts',
  'CodeExploreContextLimitsModel.returned_edges': 'duplicate of the rendered relation counts',
  'CodeExploreContextLimitsModel.returned_snippets': 'duplicate of the snippets block count',
  'CodeExploreContextLimitsModel.returned_chars':
    'backend character accounting; snippet bodies carry the content',
  'CodeExploreContextLimitsModel.response_bytes': 'backend wire-size accounting',
  'CodeExploreContextLimitsModel.redacted_snippets':
    'per-snippet redacted flags are rendered on each snippet',
  'CodeExploreContextLimitsModel.stale_snippets':
    'per-snippet stale flags are rendered on each snippet',
  'CodeExploreContextLimitsModel.unresolved_limit':
    'backend query limit; the short list and remainder note convey it',
  'CodeExploreContextLimitsModel.unresolved_effective_limit':
    'backend query limit after budget shrink; the short list conveys it',
};

type Raw = JsonObject;

interface ExploreBlock {
  readonly name: string;
  readonly title: string;
  readonly items: readonly (readonly string[])[];
}

interface ShrinkBlock {
  readonly name: string;
  readonly title: string;
  items: string[][];
  readonly total: number;
  dropped: boolean;
}

function isRaw(value: unknown): value is Raw {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function rawString(raw: Raw, key: string): string | null {
  const value = raw[key];
  return typeof value === 'string' ? value : null;
}

function rawNumber(raw: Raw, key: string): number | null {
  const value = raw[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function rawBoolean(raw: Raw, key: string): boolean | null {
  const value = raw[key];
  return typeof value === 'boolean' ? value : null;
}

function rawObject(raw: Raw, key: string): Raw | null {
  const value = raw[key];
  return isRaw(value) ? value : null;
}

function rawObjects(raw: Raw, key: string): readonly Raw[] {
  const value = raw[key];
  return Array.isArray(value) ? value.filter(isRaw) : [];
}

function rawStrings(raw: Raw, key: string): readonly string[] {
  const value = raw[key];
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : [];
}

function pushFlag(parts: string[], raw: Raw, key: string): void {
  if (rawBoolean(raw, key) === true) parts.push(`${key}=true`);
}

function rawLineRange(raw: Raw, path: string): string {
  const start = rawNumber(raw, 'start_line');
  const end = rawNumber(raw, 'end_line');
  if (start === null) return path;
  return end === null ? `${path}:${start}` : `${path}:${start}-${end}`;
}

function exploreSymbolLine(raw: Raw): string {
  const qualified = rawString(raw, 'qualified_name') ?? rawString(raw, 'name') ?? '(unknown)';
  const kind = rawString(raw, 'kind');
  const location = rawLineRange(raw, rawString(raw, 'file_path') ?? '');
  const parts: string[] = [
    `${qualified}${kind === null || kind === '' ? '' : ` [${kind}]`} ${location}`.trimEnd(),
  ];
  const signature = rawString(raw, 'signature');
  if (signature !== null && signature !== '') parts.push(`signature=${clipText(signature, 80)}`);
  pushFlag(parts, raw, 'exported');
  pushFlag(parts, raw, 'focus');
  return `- ${parts.join(' ')}`;
}

function exploreImpactSymbol(raw: Raw): string {
  const qualified = rawString(raw, 'qualified_name') ?? rawString(raw, 'name') ?? '(unknown)';
  const kind = rawString(raw, 'kind');
  const location = rawLineRange(raw, rawString(raw, 'file_path') ?? '');
  return `${qualified}${kind === null || kind === '' ? '' : ` [${kind}]`} ${location}`.trimEnd();
}

function edgeText(raw: Raw): string {
  const edgeKind = rawString(raw, 'edge_kind') ?? '(edge)';
  const source = rawString(raw, 'source_qualified_name') ?? '?';
  const target = rawString(raw, 'target_qualified_name') ?? '?';
  const confidence = rawString(raw, 'confidence');
  const suffix =
    confidence !== null && confidence !== '' && !DEFINITIVE_CONFIDENCES.has(confidence)
      ? ` confidence=${confidence}`
      : '';
  return `${edgeKind} ${source} -> ${target}${suffix}`;
}

function exploreEdgeLine(raw: Raw): string {
  return `- ${edgeText(raw)}`;
}

function exploreSnippetItem(raw: Raw): string[] {
  const path = rawString(raw, 'path') ?? '?';
  const qualified = rawString(raw, 'qualified_name') ?? '?';
  const parts = [`snippet ${rawLineRange(raw, path)} ${qualified}`.trimEnd()];
  pushFlag(parts, raw, 'stale');
  pushFlag(parts, raw, 'redacted');
  pushFlag(parts, raw, 'truncated');
  const lines = [parts.join(' ')];
  const text = rawString(raw, 'text') ?? '';
  const baseLine = rawNumber(raw, 'start_line') ?? 1;
  text.split('\n').forEach((line, index) => {
    lines.push(`  ${baseLine + index}| ${line}`);
  });
  return lines;
}

function exploreCallPathItem(raw: Raw): string[] {
  const edges = rawObjects(raw, 'edges');
  if (edges.length === 0) {
    const nodes = rawStrings(raw, 'nodes');
    return [`- ${nodes.join(' -> ') || '(empty path)'}`];
  }
  return [`- edges=[${edges.map((edge) => edgeText(edge)).join('; ')}]`];
}

function exploreAnchorLine(raw: Raw): string {
  return `- ${exploreImpactSymbol(raw)}`;
}

function anchorCallPathChain(raw: Raw): string {
  const edges = rawObjects(raw, 'edges');
  if (edges.length === 0) {
    const nodes = rawStrings(raw, 'nodes');
    return nodes.join(' -> ') || '(empty path)';
  }
  const names: string[] = [];
  for (const edge of edges) {
    if (names.length === 0) names.push(rawString(edge, 'source_qualified_name') ?? '?');
    names.push(rawString(edge, 'target_qualified_name') ?? '?');
  }
  return names.join(' -> ');
}

function exploreAnchorCallPathLine(raw: Raw): string {
  return `- ${anchorCallPathChain(raw)}`;
}

function exploreUnresolvedCallerBlock(
  unresolved: readonly CodeUnresolvedRef[] | undefined,
): ExploreBlock | null {
  if (unresolved === undefined || unresolved.length === 0) return null;
  const lines: string[] = [];
  appendUnresolvedCallers(lines, unresolved);
  const [title, ...items] = lines;
  return {
    name: 'unresolved_callers',
    title: title ?? `unresolved_callers: ${unresolved.length}`,
    items: items.map((line) => [line]),
  };
}

function exploreAnchorBlocks(value: CodeExploreResponse): ExploreBlock[] {
  const blocks: ExploreBlock[] = [];
  if (value.anchors !== undefined) {
    blocks.push({
      name: 'anchors',
      title: `anchors (${value.anchors.length}):`,
      items: value.anchors.map((anchor) => [exploreAnchorLine(anchor)]),
    });
  }
  if (value.anchor_call_paths !== undefined || value.anchor_path_status !== undefined) {
    const rawPaths = value.anchor_call_paths;
    const paths = rawPaths === undefined || rawPaths === null ? [] : rawPaths;
    const status = value.anchor_path_status;
    const statusText = status === undefined || status === null ? 'none' : status;
    const pathsDropped =
      (rawPaths === undefined || rawPaths === null) && statusText === 'truncated';
    const countText = pathsDropped ? 'dropped' : String(paths.length);
    blocks.push({
      name: 'anchor_call_paths',
      title: `anchor_call_paths (${countText}, definitive edges only) status=${statusText}:`,
      items: paths.map((path) => [exploreAnchorCallPathLine(path)]),
    });
  }
  const callers = exploreUnresolvedCallerBlock(value.unresolved_callers);
  if (callers !== null) blocks.push(callers);
  return blocks;
}

function exploreGraphNodeLine(label: string, raw: Raw): string {
  const depth = rawNumber(raw, 'depth');
  const symbol = rawObject(raw, 'symbol');
  const symbolText = symbol === null ? '(unknown)' : exploreImpactSymbol(symbol);
  const depthPart = depth === null ? '' : ` depth=${depth}`;
  return `- ${label} symbol=${symbolText}${depthPart}`;
}

function exploreImpactItems(raw: Raw): string[][] {
  const roots = rawStrings(raw, 'roots');
  const assumptions = rawStrings(raw, 'assumptions');
  const direct = rawObjects(raw, 'direct');
  const transitive = rawObjects(raw, 'transitive');
  const parts: string[] = [];
  if (roots.length > 0) parts.push(`roots=[${roots.join(', ')}]`);
  if (assumptions.length > 0) parts.push(`assumptions=[${assumptions.join('; ')}]`);
  parts.push(`direct=${direct.length} transitive=${transitive.length}`);
  pushFlag(parts, raw, 'truncated');
  pushFlag(parts, raw, 'truncated_nodes');
  pushFlag(parts, raw, 'truncated_edges');
  pushFlag(parts, raw, 'truncated_depth');
  const items: string[][] = [[parts.join(' ')]];
  for (const node of direct) items.push([exploreGraphNodeLine('direct', node)]);
  for (const node of transitive) items.push([exploreGraphNodeLine('transitive', node)]);
  return items;
}

function exploreUnresolvedLine(raw: Raw): string {
  const source = rawString(raw, 'source_qualified_name') ?? '?';
  const filePath = rawString(raw, 'source_file_path') ?? '?';
  const startLine = rawNumber(raw, 'ref_start_line');
  const kind = rawString(raw, 'kind') ?? '?';
  const name = rawString(raw, 'name') ?? '?';
  const reason = rawString(raw, 'reason') ?? 'unknown';
  const location = startLine === null ? filePath : `${filePath}:${startLine}`;
  const parts = [`- unresolved ${source} ${location} ${kind} ${name} (${reason})`];
  const candidates = rawStrings(raw, 'candidates');
  if (candidates.length > 0) parts.push(`candidates=[${candidates.join(', ')}]`);
  return parts.join(' ');
}

function exploreEvidenceLine(raw: Raw): string {
  const relation = rawString(raw, 'relation_kind') ?? '?';
  const source = rawString(raw, 'source') ?? '?';
  const target = rawString(raw, 'target') ?? '?';
  const filePath = rawString(raw, 'file_path');
  let location = '';
  if (filePath !== null) {
    const start = rawNumber(raw, 'ref_start_line');
    const end = rawNumber(raw, 'ref_end_line');
    location =
      start === null
        ? ` ${filePath}`
        : end === null
          ? ` ${filePath}:${start}`
          : ` ${filePath}:${start}-${end}`;
  }
  return `- ${relation} ${source} -> ${target}${location}`;
}

function exploreFreshnessItems(raw: Raw): string[][] {
  const parts: string[] = [];
  const status = rawString(raw, 'status');
  if (status !== null && status !== '') parts.push(status);
  pushFlag(parts, raw, 'is_current');
  for (const key of ['modified', 'deleted', 'parse_errors'] as const) {
    const value = rawNumber(raw, key);
    if (value !== null) parts.push(`${key}=${value}`);
  }
  const samplePaths = rawStrings(raw, 'sample_paths');
  if (samplePaths.length > 0) parts.push(`sample_paths=[${samplePaths.join(', ')}]`);
  const reasons = rawStrings(raw, 'reasons');
  if (reasons.length > 0) parts.push(`reasons=[${reasons.join('; ')}]`);
  return [[parts.join(' ')]];
}

const BACKEND_TRUNCATION_FLAGS = [
  'truncated',
  'truncated_nodes',
  'truncated_edges',
  'truncated_depth',
  'truncated_snippets',
  'truncated_chars',
  'truncated_call_paths',
  'truncated_anchors',
  'truncated_anchor_call_paths',
  'truncated_unresolved_callers',
  'truncated_relevant_symbols',
  'truncated_relations',
  'truncated_dependencies',
  'truncated_unresolved_refs',
  'truncated_evidence',
  'truncated_impact',
  'truncated_response_budget',
  'truncated_summary',
  'query_truncated',
  'unresolved_budget_shrunk',
  'unresolved_truncated',
] as const;

function exploreContextLimitsNote(limits: Raw | null): string {
  const marked: string[] = [];
  if (limits !== null) {
    for (const flag of BACKEND_TRUNCATION_FLAGS) {
      if (rawBoolean(limits, flag) === true) marked.push(flag);
    }
    const dropped = rawStrings(limits, 'dropped_blocks');
    if (dropped.length > 0) marked.push(`dropped_blocks=[${dropped.join(', ')}]`);
  }
  return marked.length === 0 ? 'context_limits: none' : `context_limits: ${marked.join(' ')}`;
}

function exploreBlocks(value: CodeExploreResponse): ExploreBlock[] {
  const unresolved = value.unresolved_refs;
  const rawLimits = isRaw(value.context_limits) ? value.context_limits : null;
  const unresolvedTotal = rawLimits === null ? null : rawNumber(rawLimits, 'unresolved_total');
  const unresolvedTitle =
    unresolvedTotal === null
      ? `unresolved_refs (${unresolved.length}):`
      : `unresolved_refs (${unresolved.length} of ${unresolvedTotal}):`;
  const unresolvedItems: string[][] = unresolved
    .slice(0, CODE_UNRESOLVED_SHOWN_LIMIT)
    .map((ref) => [exploreUnresolvedLine(ref)]);
  if (unresolved.length > CODE_UNRESOLVED_SHOWN_LIMIT) {
    unresolvedItems.push([
      `(+${unresolved.length - CODE_UNRESOLVED_SHOWN_LIMIT} more unresolved_refs)`,
    ]);
  }
  const impact = isRaw(value.impact) ? value.impact : {};
  const freshness = isRaw(value.freshness) ? value.freshness : {};
  return [
    ...exploreAnchorBlocks(value),
    {
      name: 'relevant_symbols',
      title: `relevant_symbols (${value.relevant_symbols.length}):`,
      items: value.relevant_symbols.map((symbol) => [exploreSymbolLine(symbol)]),
    },
    {
      name: 'snippets',
      title: `snippets (${value.snippets.length}):`,
      items: value.snippets.map((snippet) => exploreSnippetItem(snippet)),
    },
    {
      name: 'relations',
      title: `relations (${value.relations.length}):`,
      items: value.relations.map((edge) => [exploreEdgeLine(edge)]),
    },
    {
      name: 'call_paths',
      title: `call_paths (${value.call_paths.length}):`,
      items: value.call_paths.map((path) => exploreCallPathItem(path)),
    },
    {
      name: 'impact',
      title: 'impact:',
      items: exploreImpactItems(impact),
    },
    {
      name: 'unresolved_refs',
      title: unresolvedTitle,
      items: unresolvedItems,
    },
    {
      name: 'dependencies',
      title: `dependencies (${value.dependencies.length}):`,
      items: value.dependencies.map((edge) => [exploreEdgeLine(edge)]),
    },
    {
      name: 'evidence',
      title: `evidence (${value.evidence.length}):`,
      items: value.evidence.map((entry) => [exploreEvidenceLine(entry)]),
    },
    {
      name: 'freshness',
      title: 'freshness:',
      items: exploreFreshnessItems(freshness),
    },
  ];
}

function assembleExplore(
  header: readonly string[],
  blocks: readonly ShrinkBlock[],
  fixedTail: readonly string[],
  dropped: readonly string[],
  trimmed: readonly { readonly name: string; removed: number; total: number }[],
): string {
  const lines: string[] = [...header];
  for (const block of blocks) {
    if (block.dropped) continue;
    lines.push(block.title);
    for (const item of block.items) lines.push(...item);
  }
  lines.push(...fixedTail);
  const adapterParts: string[] = [];
  if (dropped.length > 0) adapterParts.push(`blocks=[${dropped.join(',')}]`);
  if (trimmed.length > 0) {
    adapterParts.push(
      `trimmed=[${trimmed.map((entry) => `${entry.name}:${entry.removed}/${entry.total}`).join(',')}]`,
    );
  }
  lines.push(
    adapterParts.length === 0
      ? 'adapter_truncated: none'
      : `adapter_truncated: ${adapterParts.join(' ')}`,
  );
  return lines.join('\n');
}

// Renders the explore answer within budgetBytes. Shrinking is deterministic:
// the lowest-value block (freshness, evidence, dependencies, unresolved_refs,
// impact, call_paths, relations, snippets, relevant_symbols, unresolved_callers,
// anchor_call_paths, anchors) loses its last item first and then its title,
// until the text fits. The anchor blocks are kept longest. Header,
// context_limits and the truncation notes are always kept.
export function formatExplore(
  value: CodeExploreResponse,
  budgetBytes: number = CODE_EXPLORE_BUDGET_BYTES,
): string {
  const header = [
    `code explore "${clipText(value.query, 100)}": ${clipText(value.summary, 400)}`,
    `symbols=${value.relevant_symbols.length} relations=${value.relations.length} ` +
      `call_paths=${value.call_paths.length} snippets=${value.snippets.length} ` +
      `unresolved=${value.unresolved_refs.length}`,
  ];
  const rawLimits = isRaw(value.context_limits) ? value.context_limits : null;
  const fixedTail = [exploreContextLimitsNote(rawLimits)];
  const blocks: ShrinkBlock[] = exploreBlocks(value).map((block) => ({
    name: block.name,
    title: block.title,
    items: block.items.map((item) => [...item]),
    total: block.items.length,
    dropped: false,
  }));
  const dropped: string[] = [];
  const trimmed: { name: string; removed: number; total: number }[] = [];
  let text = assembleExplore(header, blocks, fixedTail, dropped, trimmed);
  let remaining = blocks.reduce((sum, block) => sum + block.items.length + 1, 0) + 1;
  while (utf8ByteLength(text) > budgetBytes && remaining > 0) {
    remaining -= 1;
    let changed = false;
    for (let index = blocks.length - 1; index >= 0; index -= 1) {
      const block = blocks[index];
      if (block === undefined || block.dropped) continue;
      if (block.items.length > 0) {
        block.items.pop();
        if (block.items.length === 0) {
          block.dropped = true;
          dropped.push(block.name);
          const existing = trimmed.findIndex((entry) => entry.name === block.name);
          if (existing >= 0) trimmed.splice(existing, 1);
        } else {
          const entry = trimmed.find((item) => item.name === block.name);
          if (entry === undefined) {
            trimmed.push({ name: block.name, removed: 1, total: block.total });
          } else {
            entry.removed = block.total - block.items.length;
          }
        }
        changed = true;
        break;
      }
      block.dropped = true;
      dropped.push(block.name);
      changed = true;
      break;
    }
    if (!changed) break;
    text = assembleExplore(header, blocks, fixedTail, dropped, trimmed);
  }
  return text;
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
  return okResult(formatExplore(value), {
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

async function guide(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_code guide';
  rejectUnknown(params, ['action', 'intent']);
  const intent = readRequiredString(params, 'intent', CODE_GUIDE_INTENT_MAX_CHARS);
  rejectSecret('intent', intent);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const result = await deps.client.codeGuide({ intent }, { signal });
  if (!result.ok) {
    return clientErrorResult(
      prefix,
      result.error,
      result.error.kind === 'not_found' ? NOT_REGISTERED_HINT : undefined,
    );
  }
  return guideResult(intent, result.value);
}

function guideResult(intent: string, value: CodeGuideResponse): ToolResult {
  const header =
    `code guide "${clipText(intent, 100)}": shown=${value.shown} total=${value.total} ` +
    `partial=${value.partial} partial_reason=${value.partial_reason ?? 'none'}`;
  const body = value.text === '' ? '(empty guide)' : value.text;
  return okResult(`${header}\n${body}`, {
    action: 'guide',
    shown: value.shown,
    total: value.total,
    partial: value.partial,
    partial_reason: value.partial_reason,
  });
}

async function validateEvidence(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_code validate_evidence';
  rejectUnknown(params, ['action', 'token']);
  const token = readRequiredString(params, 'token', CODE_EVIDENCE_TOKEN_MAX_CHARS);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const result = await deps.client.codeValidateEvidence({ token }, { signal });
  if (!result.ok) {
    return clientErrorResult(
      prefix,
      result.error,
      result.error.kind === 'not_found' ? NOT_REGISTERED_HINT : undefined,
    );
  }
  return validationResult(result.value);
}

function validationResult(value: CodeEvidenceValidation): ToolResult {
  const status = value.valid ? 'evidence valid' : 'evidence invalid';
  const location =
    value.path === null
      ? 'none'
      : `${value.path}:${value.start_line ?? '?'}-${value.end_line ?? '?'}`;
  const parts = [
    `reason=${value.reason ?? 'none'}`,
    `project_id=${value.project_id ?? 'none'}`,
    `path=${location}`,
    `current_sha256=${value.current_sha256 ?? 'none'}`,
  ];
  return okResult(`${status} ${parts.join(' ')}`, {
    action: 'validate_evidence',
    valid: value.valid,
    reason: value.reason,
  });
}
