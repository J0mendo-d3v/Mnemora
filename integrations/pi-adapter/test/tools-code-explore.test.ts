import { describe, expect, it } from 'vitest';
import { utf8ByteLength } from '../src/format';
import {
  CODE_EXPLORE_BUDGET_BYTES,
  CODE_UNRESOLVED_SHOWN_LIMIT,
  formatExplore,
} from '../src/tools/code';
import { parseCodeExploreResponse, type CodeExploreResponse } from '../src/contracts';
import { resultText, runTool, setupTools } from './support/tool-fixtures';
import { sampleCodeExplore, sampleCodeUnresolved } from './support/tool-samples';

const edge = (over: Record<string, unknown> = {}) => ({
  edge_kind: 'CALLS',
  source_id: 'sym-2',
  source_qualified_name: 'app.main',
  source_file_path: 'src/app.py',
  source_kind: 'function',
  target_id: 'sym-1',
  target_qualified_name: 'app.handler',
  target_file_path: 'src/handler.py',
  target_kind: 'function',
  confidence: 'RESOLVED_EXACT',
  strategy: 'qualified_name',
  evidence_source: 'static',
  ref_start_line: 12,
  ref_start_column: 4,
  ref_end_line: 12,
  ref_end_column: 16,
  depth: 1,
  ...over,
});

const symbol = (over: Record<string, unknown> = {}) => ({
  id: 'sym-1',
  tenant_id: 'default',
  project_id: 'proj',
  kind: 'function',
  name: 'handler',
  qualified_name: 'app.handler',
  file_path: 'src/handler.py',
  language: 'python',
  start_line: 10,
  start_column: 0,
  end_line: 20,
  end_column: 0,
  signature: 'def handler(x)',
  exported: true,
  score: 2.5,
  focus: true,
  ...over,
});

const contextLimits = (over: Record<string, unknown> = {}) => ({
  max_depth: 2,
  max_nodes: 200,
  max_edges: 500,
  max_snippets: 20,
  max_snippet_lines: 40,
  max_chars: 8000,
  max_bytes: 65536,
  returned_nodes: 2,
  returned_edges: 1,
  returned_snippets: 1,
  returned_chars: 120,
  response_bytes: 2048,
  redacted_snippets: 0,
  stale_snippets: 0,
  truncated: false,
  truncated_nodes: false,
  truncated_edges: false,
  truncated_depth: false,
  truncated_snippets: false,
  truncated_chars: false,
  truncated_call_paths: false,
  truncated_anchors: false,
  truncated_anchor_call_paths: false,
  truncated_unresolved_callers: false,
  truncated_relevant_symbols: false,
  truncated_relations: false,
  truncated_dependencies: false,
  truncated_unresolved_refs: false,
  truncated_evidence: false,
  truncated_impact: false,
  truncated_response_budget: false,
  truncated_summary: false,
  query_truncated: false,
  unresolved_limit: 100,
  unresolved_effective_limit: 100,
  unresolved_budget_shrunk: false,
  unresolved_total: 1,
  unresolved_truncated: false,
  dropped_blocks: [],
  ...over,
});

const richExplore = {
  query: 'handler',
  summary: 'found handler and its callers',
  relevant_symbols: [symbol()],
  relations: [edge()],
  call_paths: [
    { nodes: ['app.main', 'app.handler'], symbol_ids: ['sym-2', 'sym-1'], edges: [edge()] },
  ],
  dependencies: [edge({ edge_kind: 'IMPORTS' })],
  snippets: [
    {
      symbol_id: 'sym-1',
      qualified_name: 'app.handler',
      path: 'src/handler.py',
      start_line: 10,
      end_line: 12,
      text: 'def handler(x):\n    return x',
      stale: false,
      redacted: false,
      truncated: false,
    },
  ],
  impact: {
    roots: ['app.handler'],
    direct: [
      { depth: 1, symbol: symbol({ id: 'sym-2', name: 'main', qualified_name: 'app.main' }) },
    ],
    transitive: [],
    relations: [edge()],
    assumptions: ['only definitive CALLS edges'],
    truncated: false,
    truncated_nodes: false,
    truncated_edges: false,
    truncated_depth: false,
  },
  unresolved_refs: [sampleCodeUnresolved],
  evidence: [
    {
      relation_kind: 'CALLS',
      source: 'app.main',
      target: 'app.handler',
      confidence: 'RESOLVED_EXACT',
      strategy: 'qualified_name',
      evidence_source: 'static',
      file_path: 'src/app.py',
      ref_start_line: 12,
      ref_end_line: 12,
    },
  ],
  freshness: {
    status: 'SYNCED',
    is_current: true,
    created: 0,
    modified: 0,
    deleted: 0,
    unchanged: 5,
    skipped: 0,
    parse_errors: 0,
    sample_paths: ['src/app.py'],
    reasons: [],
    last_run: null,
    cached: false,
    age_ms: 120,
  },
  context_limits: contextLimits(),
};

const anchorCallPath = (over: Record<string, unknown> = {}) => ({
  nodes: ['app.main', 'app.middle', 'app.handler'],
  symbol_ids: ['sym-2', 'sym-3', 'sym-1'],
  edges: [
    edge({ source_qualified_name: 'app.main', target_qualified_name: 'app.middle' }),
    edge({ source_qualified_name: 'app.middle', target_qualified_name: 'app.handler' }),
  ],
  ...over,
});

const anchoredPathExplore = {
  ...richExplore,
  anchors: [
    symbol({
      id: 'sym-2',
      name: 'main',
      qualified_name: 'app.main',
      file_path: 'src/app.py',
      start_line: 1,
      end_line: 5,
    }),
    symbol(),
  ],
  anchor_path_status: 'found',
  anchor_call_paths: [anchorCallPath()],
  unresolved_callers: [],
};

const anchoredNoPathExplore = {
  ...richExplore,
  anchors: [symbol()],
  anchor_path_status: 'no_definitive_path',
  anchor_call_paths: [],
  unresolved_callers: [sampleCodeUnresolved],
};

describe('mnemora_code explore full payload (S2)', () => {
  it('parses and renders every explore block the agent needs', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({ ok: true, value: richExplore });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'handler' },
      ctx,
    );

    const text = resultText(result);
    expect(text).toContain('code explore "handler": found handler and its callers');
    expect(text).toContain('symbols=1 relations=1 call_paths=1 snippets=1 unresolved=1');

    expect(text).toContain('relevant_symbols (1):');
    expect(text).toContain(
      '- app.handler [function] src/handler.py:10-20 signature=def handler(x) exported=true focus=true',
    );

    expect(text).toContain('snippets (1):');
    expect(text).toContain('snippet src/handler.py:10-12 app.handler');
    expect(text).toContain('10| def handler(x):');
    expect(text).toContain('11|     return x');

    expect(text).toContain('relations (1):');
    expect(text).toContain('- CALLS app.main -> app.handler');
    expect(text).not.toContain('confidence=RESOLVED_EXACT');

    expect(text).toContain('call_paths (1):');
    expect(text).toContain('- edges=[CALLS app.main -> app.handler]');

    expect(text).toContain('impact:');
    expect(text).toContain('roots=[app.handler]');
    expect(text).toContain('assumptions=[only definitive CALLS edges]');
    expect(text).toContain('direct=1 transitive=0');
    expect(text).toContain('- direct symbol=app.main [function] src/handler.py:10-20 depth=1');

    expect(text).toContain('unresolved_refs (1 of 1):');
    expect(text).toContain('- unresolved app.main src/app.py:12 CALLS deps.report (no_definition)');

    expect(text).toContain('dependencies (1):');
    expect(text).toContain('- IMPORTS app.main -> app.handler');

    expect(text).toContain('evidence (1):');
    expect(text).toContain('- CALLS app.main -> app.handler src/app.py:12-12');

    expect(text).toContain('freshness:');
    expect(text).toContain(
      'SYNCED is_current=true modified=0 deleted=0 parse_errors=0 sample_paths=[src/app.py]',
    );

    expect(text).toContain('context_limits: none');
    expect(text).toContain('adapter_truncated: none');
    expect(text).not.toContain('anchors (');
    expect(text).not.toContain('anchor_call_paths');
    expect(text).not.toContain('unresolved_callers');

    // Machine ids, columns, scope and duplicate fields stay out of the text.
    for (const omitted of ['sym-1', 'sym-2', 'tenant_id', 'project_id', 'start_column', 'score=']) {
      expect(text).not.toContain(omitted);
    }
  });

  it('prints confidence only when the edge is not definitive', async () => {
    const value = {
      ...richExplore,
      relations: [edge({ confidence: 'AMBIGUOUS' })],
      call_paths: [
        {
          nodes: ['app.main', 'app.handler'],
          symbol_ids: ['sym-2', 'sym-1'],
          edges: [edge({ confidence: 'UNSUPPORTED_DYNAMIC' })],
        },
      ],
    };
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({ ok: true, value });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'handler' },
      ctx,
    );

    const text = resultText(result);
    expect(text).toContain('- CALLS app.main -> app.handler confidence=AMBIGUOUS');
    expect(text).toContain('edges=[CALLS app.main -> app.handler confidence=UNSUPPORTED_DYNAMIC]');
  });

  it('renders anchors and definitive anchor call paths ahead of relations and snippets', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({ ok: true, value: anchoredPathExplore });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'app.main app.handler' },
      ctx,
    );

    const text = resultText(result);
    expect(text).toContain('anchors (2):');
    expect(text).toContain('- app.main [function] src/app.py:1-5');
    expect(text).toContain('- app.handler [function] src/handler.py:10-20');
    expect(text).toContain('anchor_call_paths (1, definitive edges only) status=found:');
    expect(text).toContain('- app.main -> app.middle -> app.handler');
    expect(text).not.toContain('confidence=RESOLVED_EXACT');
    expect(text.indexOf('anchors (')).toBeLessThan(text.indexOf('snippets ('));
    expect(text.indexOf('anchor_call_paths (')).toBeLessThan(text.indexOf('relations ('));
  });

  it('renders a truncated anchor status without reporting zero paths', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({
          ok: true,
          value: {
            ...richExplore,
            anchors: [symbol()],
            anchor_path_status: 'truncated',
            context_limits: contextLimits({
              truncated: true,
              truncated_anchor_call_paths: true,
              dropped_blocks: ['anchor_call_paths'],
            }),
          },
        });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'app.handler' },
      ctx,
    );

    const text = resultText(result);
    expect(text).toContain('anchor_call_paths (dropped, definitive edges only) status=truncated:');
    expect(text).not.toContain('status=no_definitive_path');
  });

  it('renders no_definitive_path with bounded unresolved callers', async () => {
    const callers = Array.from({ length: CODE_UNRESOLVED_SHOWN_LIMIT + 2 }, (_, index) => ({
      ...sampleCodeUnresolved,
      source_qualified_name: `app.caller${index}`,
      name: `deps.report${index}`,
      ref_start_line: 12 + index,
    }));
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({
          ok: true,
          value: {
            ...anchoredNoPathExplore,
            anchor_path_status: 'no_definitive_path',
            anchor_call_paths: [],
            unresolved_callers: callers,
          },
        });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'app.handler' },
      ctx,
    );

    const text = resultText(result);
    expect(text).toContain(
      'anchor_call_paths (0, definitive edges only) status=no_definitive_path:',
    );
    expect(text).toContain(`unresolved_callers: ${callers.length}`);
    expect(text.match(/^- unresolved app\.caller/gm)?.length).toBe(CODE_UNRESOLVED_SHOWN_LIMIT);
    expect(text).toContain(
      '- unresolved app.caller0 src/app.py:12 CALLS deps.report0 (no_definition)',
    );
    expect(text).toContain('(+2 more unresolved callers)');
    expect(text).not.toContain('app.caller3');
  });

  it('reports what the backend truncated from context_limits', async () => {
    const truncated = {
      ...richExplore,
      context_limits: contextLimits({
        truncated: true,
        truncated_snippets: true,
        truncated_relations: true,
        truncated_anchors: true,
        truncated_anchor_call_paths: true,
        truncated_unresolved_callers: true,
        query_truncated: true,
        dropped_blocks: ['evidence'],
      }),
    };
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({ ok: true, value: truncated });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'handler' },
      ctx,
    );

    const note = resultText(result)
      .split('\n')
      .find((line) => line.startsWith('context_limits:'));
    expect(note).toBeDefined();
    expect(note?.split(' ')).toContain('truncated');
    expect(note).toContain('truncated_snippets');
    expect(note).toContain('truncated_relations');
    expect(note).toContain('truncated_anchors');
    expect(note).toContain('truncated_anchor_call_paths');
    expect(note).toContain('truncated_unresolved_callers');
    expect(note).toContain('query_truncated');
    expect(note).toContain('dropped_blocks=[evidence]');
  });

  it('bounds unresolved refs to the declared short list with a remainder note', async () => {
    const unresolved = Array.from({ length: CODE_UNRESOLVED_SHOWN_LIMIT + 2 }, (_, index) => ({
      ...sampleCodeUnresolved,
      source_id: `sym-${index}`,
      source_qualified_name: `app.caller${index}`,
      ref_start_line: 10 + index,
    }));
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({
          ok: true,
          value: {
            ...richExplore,
            unresolved_refs: unresolved,
            context_limits: contextLimits({ unresolved_total: unresolved.length }),
          },
        });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'handler' },
      ctx,
    );

    const text = resultText(result);
    expect(text).toContain(`unresolved_refs (${unresolved.length} of ${unresolved.length}):`);
    expect(text.match(/^- unresolved /gm)?.length).toBe(CODE_UNRESOLVED_SHOWN_LIMIT);
    expect(text).toContain('(+2 more unresolved_refs)');
  });

  it('pins the declared explore rendering budget', () => {
    expect(CODE_EXPLORE_BUDGET_BYTES).toBe(4096);
  });

  it('pins the declared shrink order with anchor blocks kept last', () => {
    const fullyAnchored = {
      ...anchoredPathExplore,
      unresolved_callers: [sampleCodeUnresolved],
    };
    const text = formatExplore(fullyAnchored as unknown as CodeExploreResponse, 1);
    const note = text.split('\n').find((line) => line.startsWith('adapter_truncated:'));
    expect(note).toBe(
      'adapter_truncated: blocks=[freshness,evidence,dependencies,unresolved_refs,impact,call_paths,relations,snippets,relevant_symbols,unresolved_callers,anchor_call_paths,anchors]',
    );
  });

  it('shrinks within the declared byte budget and names what the adapter dropped', async () => {
    const hugeSymbols = Array.from({ length: 60 }, (_, index) =>
      symbol({ id: `sym-${index}`, qualified_name: `app.mod${index}.handler` }),
    );
    const hugeSnippets = Array.from({ length: 20 }, (_, index) => ({
      symbol_id: `sym-${index}`,
      qualified_name: `app.mod${index}.handler`,
      path: `src/mod${index}.py`,
      start_line: 1,
      end_line: 3,
      text: Array.from({ length: 20 }, () => 'x'.repeat(80)).join('\n'),
      stale: false,
      redacted: false,
      truncated: false,
    }));
    const huge = {
      ...richExplore,
      relevant_symbols: hugeSymbols,
      snippets: hugeSnippets,
      relations: Array.from({ length: 40 }, (_, index) => edge({ depth: index + 1 })),
      call_paths: Array.from({ length: 20 }, () => ({
        nodes: ['app.main', 'app.handler'],
        symbol_ids: ['sym-2', 'sym-1'],
        edges: [edge()],
      })),
      dependencies: Array.from({ length: 20 }, () => edge({ edge_kind: 'IMPORTS' })),
      evidence: Array.from({ length: 20 }, () => richExplore.evidence[0]),
      unresolved_refs: Array.from({ length: 20 }, () => sampleCodeUnresolved),
      freshness: { ...richExplore.freshness, reasons: ['r'.repeat(200)] },
    };
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({ ok: true, value: huge });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'handler' },
      ctx,
    );
    const text = resultText(result);

    expect(utf8ByteLength(text)).toBeLessThanOrEqual(CODE_EXPLORE_BUDGET_BYTES);
    expect(text).toContain('relevant_symbols (');
    const note = text.split('\n').find((line) => line.startsWith('adapter_truncated:'));
    expect(note).toBeDefined();
    expect(note).toContain(
      'blocks=[freshness,evidence,dependencies,unresolved_refs,impact,call_paths',
    );
    expect(note).not.toContain('blocks=[relevant_symbols');

    const called = formatExplore(huge as unknown as CodeExploreResponse);
    expect(called).toBe(text);
  });

  it('reports trimmed item counts instead of dropping a whole block when trimming is enough', () => {
    const full = formatExplore(richExplore as unknown as CodeExploreResponse, 1_000_000);
    const smaller = utf8ByteLength(full) - 120;
    const trimmed = formatExplore(richExplore as unknown as CodeExploreResponse, smaller);

    expect(utf8ByteLength(trimmed)).toBeLessThanOrEqual(smaller);
    expect(trimmed).toContain('relevant_symbols (');
    const note = trimmed.split('\n').find((line) => line.startsWith('adapter_truncated:'));
    expect(note).toBeDefined();
    expect(note).not.toBe('adapter_truncated: none');
  });

  it('keeps the bare symbol name line readable after compaction', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({
          ok: true,
          value: {
            ...richExplore,
            relevant_symbols: [symbol({ exported: false, focus: false, signature: null })],
          },
        });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'handler' },
      ctx,
    );
    const text = resultText(result);
    expect(text).toContain('- app.handler [function] src/handler.py:10-20');
    expect(text).not.toContain('exported=');
    expect(text).not.toContain('focus=');
  });
});

describe('parseCodeExploreResponse additive anchor fields', () => {
  it('accepts valid optional anchor fields and preserves their absence', () => {
    expect(parseCodeExploreResponse(sampleCodeExplore)).toEqual(sampleCodeExplore);
    const withAnchors = {
      ...sampleCodeExplore,
      anchors: [symbol()],
      anchor_path_status: 'found',
      anchor_call_paths: [anchorCallPath()],
      unresolved_callers: [sampleCodeUnresolved],
    };
    expect(parseCodeExploreResponse(withAnchors)).toEqual(withAnchors);
    const withNulls = {
      ...sampleCodeExplore,
      anchor_path_status: null,
      anchor_call_paths: null,
    };
    expect(parseCodeExploreResponse(withNulls)).toEqual(withNulls);
    const withTruncated = {
      ...sampleCodeExplore,
      anchors: [symbol()],
      anchor_path_status: 'truncated',
    };
    expect(parseCodeExploreResponse(withTruncated)).toEqual(withTruncated);
  });

  it('rejects malformed optional anchor fields', () => {
    const invalid = [
      { anchors: {} },
      { anchors: 'nope' },
      { anchor_path_status: 7 },
      { anchor_path_status: {} },
      { anchor_call_paths: 'nope' },
      { anchor_call_paths: [7] },
      { unresolved_callers: 'nope' },
      { unresolved_callers: [7] },
    ];
    for (const extra of invalid) {
      expect(parseCodeExploreResponse({ ...sampleCodeExplore, ...extra })).toBeNull();
    }
  });
});
