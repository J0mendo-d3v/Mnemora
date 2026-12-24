import { describe, expect, it } from 'vitest';
import { endpointRequests, makeClient, withHealth } from './client-helpers';
import { createFetch, jsonResponse } from './fake-http';
import { clientError } from './support/fake-client';
import { resultText, runTool, setupTools } from './support/tool-fixtures';
import {
  sampleCodeExplore,
  sampleCodeGraph,
  sampleCodeImpact,
  sampleCodeSearch,
  sampleCodeSymbol,
} from './support/tool-samples';

describe('MnemoraClient code query endpoints', () => {
  it('searches symbols with q, limit and path_prefix and no tenant', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleCodeSearch)));
    const client = makeClient(harness.fetchImpl);

    const result = await client.codeSearch('handler', 5, 'src/app');

    expect(result).toEqual({ ok: true, value: sampleCodeSearch });
    const request = endpointRequests(harness)[0];
    expect(request?.method).toBe('GET');
    expect(request?.url.pathname).toBe('/v1/projects/proj/code/search');
    expect(request?.url.searchParams.get('q')).toBe('handler');
    expect(request?.url.searchParams.get('limit')).toBe('5');
    expect(request?.url.searchParams.get('path_prefix')).toBe('src/app');
    expect(request?.url.searchParams.has('tenant_id')).toBe(false);
  });

  it('queries callers, callees and impact by qualified name with max_nodes', async () => {
    const harness = createFetch(
      withHealth((request) =>
        jsonResponse(request.url.pathname.endsWith('/impact') ? sampleCodeImpact : sampleCodeGraph),
      ),
    );
    const client = makeClient(harness.fetchImpl);

    expect(await client.codeCallers('app.handler', 7)).toEqual({
      ok: true,
      value: sampleCodeGraph,
    });
    expect(await client.codeCallees('app.handler', 7)).toEqual({
      ok: true,
      value: sampleCodeGraph,
    });
    expect(await client.codeImpact('app.handler', 7)).toEqual({
      ok: true,
      value: sampleCodeImpact,
    });

    const requests = endpointRequests(harness);
    expect(requests.map((request) => request.url.pathname)).toEqual([
      '/v1/projects/proj/code/callers',
      '/v1/projects/proj/code/callees',
      '/v1/projects/proj/code/impact',
    ]);
    for (const request of requests) {
      expect(request.method).toBe('GET');
      expect(request.url.searchParams.get('qualified_name')).toBe('app.handler');
      expect(request.url.searchParams.get('max_nodes')).toBe('7');
      expect(request.url.searchParams.has('tenant_id')).toBe(false);
    }
  });
});

const exploreResponse = {
  ...sampleCodeExplore,
  query: 'handler',
  summary: 'found handler',
  relevant_symbols: [sampleCodeSymbol],
  relations: [{}],
  call_paths: [{}],
  snippets: [{}, {}],
  unresolved_refs: [],
};

describe('mnemora_code explore and search', () => {
  it('maps explore query, paths and limit to codeExplore and formats symbols', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({ ok: true, value: exploreResponse });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'explore', query: 'handler', paths: ['src/app.py'], limit: 3 },
      ctx,
    );

    expect(client.callsOf('codeExplore')).toEqual([
      [{ query: 'handler', focus_paths: ['src/app.py'], max_snippets: 3 }],
    ]);
    const text = resultText(result);
    expect(text).toContain('code explore "handler": found handler');
    expect(text).toContain('symbols=1 relations=1 call_paths=1 snippets=2 unresolved=0');
    expect(text).toContain('- app.handler [function] src/app.py:10');
    expect(result.details).toEqual({
      action: 'explore',
      symbols: 1,
      relations: 1,
      call_paths: 1,
      snippets: 2,
    });
  });

  it('maps search query, limit and a single path to codeSearch and formats hits', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeSearch = async () => ({ ok: true, value: sampleCodeSearch });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'search', query: 'handler', paths: ['src/app'], limit: 5 },
      ctx,
    );

    expect(client.callsOf('codeSearch')).toEqual([['handler', 5, 'src/app']]);
    expect(resultText(result)).toContain('symbol search "handler": 1 result(s)');
    expect(resultText(result)).toContain('- app.handler [function] src/app.py:10 score=1.5');
    expect(result.details).toEqual({ action: 'search', count: 1, symbol_ids: ['sym-1'] });
  });
});

describe('mnemora_code callers, callees and impact', () => {
  it('maps symbol and limit for callers and callees and formats nodes', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeCallers = async () => ({ ok: true, value: sampleCodeGraph });
        fake.handlers.codeCallees = async () => ({ ok: true, value: sampleCodeGraph });
      },
    });

    const callers = await runTool(
      host,
      'mnemora_code',
      { action: 'callers', symbol: 'app.handler', limit: 7 },
      ctx,
    );
    const callees = await runTool(
      host,
      'mnemora_code',
      { action: 'callees', symbol: 'app.handler' },
      ctx,
    );

    expect(client.callsOf('codeCallers')).toEqual([['app.handler', 7]]);
    expect(client.callsOf('codeCallees')).toEqual([['app.handler', 5]]);
    expect(resultText(callers)).toContain('callers of app.handler: 1 node(s), 1 relation(s)');
    expect(resultText(callers)).toContain('- app.main [function] src/app.py:10 depth=1');
    expect(callers.details).toEqual({
      action: 'callers',
      root_id: 'sym-1',
      nodes: 1,
      relations: 1,
      truncated: false,
    });
    expect(resultText(callees)).toContain('callees of app.handler');
  });

  it('maps symbol and limit for impact and formats direct and transitive nodes', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeImpact = async () => ({ ok: true, value: sampleCodeImpact });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'impact', symbol: 'app.handler', limit: 4 },
      ctx,
    );

    expect(client.callsOf('codeImpact')).toEqual([['app.handler', 4]]);
    expect(resultText(result)).toContain('impact of app.handler: direct 1, transitive 0');
    expect(resultText(result)).toContain('direct - app.main [function] src/app.py:10 depth=1');
    expect(result.details).toEqual({
      action: 'impact',
      root_id: 'sym-1',
      direct: 1,
      transitive: 0,
      truncated: false,
    });
  });
});

describe('mnemora_code error mapping and validation', () => {
  it('turns a 404 into the register-project-root hint without leaking URLs or tokens', async () => {
    const { host, client, ctx } = setupTools({
      env: { MNEMORA_API_TOKEN: 'token-value-0123456789abcdef' },
      configure: (fake) => {
        fake.handlers.codeExplore = async () => clientError('not_found');
        fake.handlers.codeCallers = async () => clientError('not_found');
      },
    });

    const explore = await runTool(host, 'mnemora_code', { action: 'explore', query: 'x' }, ctx);
    const callers = await runTool(
      host,
      'mnemora_code',
      { action: 'callers', symbol: 'app.handler' },
      ctx,
    );

    expect(explore.isError).toBe(true);
    expect(resultText(explore)).toContain('register the project root in the backend first');
    expect(resultText(callers)).toContain('register the project root in the backend first');
    for (const result of [explore, callers]) {
      const serialized = JSON.stringify(result);
      expect(serialized).not.toContain('token-value-0123456789abcdef');
      expect(serialized).not.toContain('http://');
    }
    expect(client.methods()).toEqual(['codeExplore', 'codeCallers']);
  });

  it('rejects invalid queries, symbols, paths and limits without client calls', async () => {
    const { host, client, ctx } = setupTools();
    const cases: unknown[] = [
      { action: 'explore' },
      { action: 'explore', query: 'x'.repeat(501) },
      { action: 'explore', query: 'x', paths: ['/etc/passwd'] },
      { action: 'explore', query: 'x', paths: ['../escape.ts'] },
      { action: 'explore', query: 'x', paths: Array.from({ length: 21 }, (_, i) => `f${i}`) },
      { action: 'explore', query: 'x', limit: 0 },
      { action: 'search', query: 'x', paths: ['a.ts', 'b.ts'] },
      { action: 'search', query: 'x', symbol: 'nope' },
      { action: 'callers' },
      { action: 'callers', symbol: 's'.repeat(513) },
      { action: 'callers', symbol: 'app.handler', paths: ['a.ts'] },
      { action: 'callees', symbol: 'app.handler', limit: 21 },
      { action: 'impact', symbol: '' },
      { action: 'impact', symbol: 'app.handler', extra: 'x' },
    ];
    for (const params of cases) {
      const result = await runTool(host, 'mnemora_code', params, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
    }
    expect(client.calls).toEqual([]);
  });

  it('refuses secret-looking explore and search queries without client calls', async () => {
    const { host, client, ctx } = setupTools();
    // Built at runtime so no realistic credential literal lives in the suite.
    const fakeKey = ['sk', '-', 'A1b2C3d4E5f6G7h8I9j0'].join('');
    for (const action of ['explore', 'search']) {
      const result = await runTool(host, 'mnemora_code', { action, query: `find ${fakeKey}` }, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
      expect(resultText(result)).toContain('secret');
      expect(resultText(result)).not.toContain(fakeKey);
    }
    expect(client.calls).toEqual([]);
  });
});
