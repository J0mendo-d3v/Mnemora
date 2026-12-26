import { describe, expect, it } from 'vitest';
import {
  parseCodeGraphResponse,
  parseCodeImpactResponse,
  parseCodeSearchResponse,
} from '../src/contracts';
import {
  sampleCodeGraph,
  sampleCodeImpact,
  sampleCodeSearch,
  sampleCodeSymbol,
  sampleCodeUnresolved,
} from './support/tool-samples';

describe('parseCodeSearchResponse', () => {
  it('accepts a valid symbol search response and empty results', () => {
    expect(parseCodeSearchResponse(sampleCodeSearch)).toEqual(sampleCodeSearch);
    expect(parseCodeSearchResponse({ results: [], limit: 5, offset: 0 })).toEqual({
      results: [],
      limit: 5,
      offset: 0,
    });
  });

  it('rejects missing pagination, non-array results and invalid result fields', () => {
    expect(parseCodeSearchResponse(null)).toBeNull();
    expect(parseCodeSearchResponse({ results: [], limit: 5 })).toBeNull();
    expect(parseCodeSearchResponse({ results: {}, limit: 5, offset: 0 })).toBeNull();
    expect(
      parseCodeSearchResponse({
        results: [{ ...sampleCodeSymbol, score: 'high' }],
        limit: 5,
        offset: 0,
      }),
    ).toBeNull();
    expect(
      parseCodeSearchResponse({
        results: [{ ...sampleCodeSymbol, start_line: '10', score: 1.5 }],
        limit: 5,
        offset: 0,
      }),
    ).toBeNull();
  });
});

describe('parseCodeGraphResponse', () => {
  it('accepts a valid callers or callees graph response', () => {
    expect(parseCodeGraphResponse(sampleCodeGraph)).toEqual(sampleCodeGraph);
    expect(
      parseCodeGraphResponse({
        ...sampleCodeGraph,
        nodes: [],
        relations: [],
        returned_nodes: 0,
        returned_edges: 0,
      }),
    ).toEqual({
      ...sampleCodeGraph,
      nodes: [],
      relations: [],
      returned_nodes: 0,
      returned_edges: 0,
    });
  });

  it('accepts and validates the optional unresolved_callers field', () => {
    const withUnresolved = { ...sampleCodeGraph, unresolved_callers: [sampleCodeUnresolved] };
    expect(parseCodeGraphResponse(withUnresolved)).toEqual(withUnresolved);
    expect(parseCodeGraphResponse({ ...sampleCodeGraph, unresolved_callers: [] })).toEqual({
      ...sampleCodeGraph,
      unresolved_callers: [],
    });
    expect(
      parseCodeGraphResponse({
        ...sampleCodeGraph,
        unresolved_callers: [{ ...sampleCodeUnresolved, ref_start_line: '12' }],
      }),
    ).toBeNull();
    expect(
      parseCodeGraphResponse({
        ...sampleCodeGraph,
        unresolved_callers: [{ ...sampleCodeUnresolved, candidates: 'app.report' }],
      }),
    ).toBeNull();
  });

  it('rejects missing root, malformed nodes, edges and tail fields', () => {
    const withoutRoot = { ...sampleCodeGraph };
    Reflect.deleteProperty(withoutRoot, 'root');
    expect(parseCodeGraphResponse(withoutRoot)).toBeNull();
    expect(parseCodeGraphResponse({ ...sampleCodeGraph, assumptions: 'none' })).toBeNull();
    expect(parseCodeGraphResponse({ ...sampleCodeGraph, truncated: 'no' })).toBeNull();
    expect(
      parseCodeGraphResponse({
        ...sampleCodeGraph,
        nodes: [{ depth: '1', symbol: sampleCodeSymbol }],
      }),
    ).toBeNull();
    expect(
      parseCodeGraphResponse({
        ...sampleCodeGraph,
        nodes: [{ depth: 1, symbol: { ...sampleCodeSymbol, file_path: null } }],
      }),
    ).toBeNull();
    expect(
      parseCodeGraphResponse({
        ...sampleCodeGraph,
        relations: [{ edge_kind: 'CALLS', source_qualified_name: 'a', depth: 1 }],
      }),
    ).toBeNull();
  });
});

describe('parseCodeImpactResponse', () => {
  it('accepts a valid impact response and empty impact lists', () => {
    expect(parseCodeImpactResponse(sampleCodeImpact)).toEqual(sampleCodeImpact);
    expect(
      parseCodeImpactResponse({
        ...sampleCodeImpact,
        direct: [],
        transitive: [],
        returned_nodes: 0,
        returned_edges: 0,
      }),
    ).toEqual({
      ...sampleCodeImpact,
      direct: [],
      transitive: [],
      returned_nodes: 0,
      returned_edges: 0,
    });
  });

  it('accepts and validates the optional unresolved_callers field', () => {
    const withUnresolved = { ...sampleCodeImpact, unresolved_callers: [sampleCodeUnresolved] };
    expect(parseCodeImpactResponse(withUnresolved)).toEqual(withUnresolved);
    expect(
      parseCodeImpactResponse({
        ...sampleCodeImpact,
        unresolved_callers: [{ ...sampleCodeUnresolved, source_file_path: null }],
      }),
    ).toBeNull();
  });

  it('rejects missing impact lists and malformed node fields', () => {
    const withoutDirect = { ...sampleCodeImpact };
    Reflect.deleteProperty(withoutDirect, 'direct');
    expect(parseCodeImpactResponse(withoutDirect)).toBeNull();
    expect(parseCodeImpactResponse({ ...sampleCodeImpact, transitive: {} })).toBeNull();
    expect(parseCodeImpactResponse({ ...sampleCodeImpact, returned_nodes: '1' })).toBeNull();
    expect(
      parseCodeImpactResponse({
        ...sampleCodeImpact,
        direct: [{ depth: 1, symbol: { ...sampleCodeSymbol, id: 7 } }],
      }),
    ).toBeNull();
  });
});
