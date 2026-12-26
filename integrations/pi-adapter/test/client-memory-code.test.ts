import { describe, expect, it } from 'vitest';
import { parseMemoryIngestResponse } from '../src/contracts';
import { createFetch, jsonResponse } from './fake-http';
import { endpointRequests, makeClient, withHealth } from './client-helpers';
import {
  memoryIngestInput,
  sampleCodeExplore,
  sampleMemoryDetail,
  sampleMemoryIngest,
  sampleMemorySearch,
} from './samples';

describe('client memory and code endpoints', () => {
  it('searches memories with query and limit but no tenant', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleMemorySearch)));
    const client = makeClient(harness.fetchImpl);

    const result = await client.memorySearch('needle', 5);

    expect(result).toEqual({ ok: true, value: sampleMemorySearch });
    const request = endpointRequests(harness)[0];
    expect(request?.method).toBe('GET');
    expect(request?.url.pathname).toBe('/v1/memory/search');
    expect(request?.url.searchParams.get('q')).toBe('needle');
    expect(request?.url.searchParams.get('project_id')).toBe('proj');
    expect(request?.url.searchParams.get('limit')).toBe('5');
    expect(request?.url.searchParams.has('tenant_id')).toBe(false);
  });

  it('fetches the project session index without tenant', async () => {
    const sampleSessionIndex = {
      tenant_id: 'default',
      project_id: 'proj',
      text: 'Mnemora · proyecto proj · 1 vigentes, 0 por revisar\n[c1] constraint  No usar MongoDB',
      current_count: 1,
      candidate_count: 0,
      items: [
        {
          ref: 'c1',
          memory_id: 'mem-1',
          kind: 'constraint',
          content: 'No usar MongoDB',
          valid_from: null,
          scope: 'project',
        },
      ],
    };
    const harness = createFetch(withHealth(() => jsonResponse(sampleSessionIndex)));
    const client = makeClient(harness.fetchImpl);

    const result = await client.memorySessionIndex();

    expect(result).toEqual({ ok: true, value: sampleSessionIndex });
    const request = endpointRequests(harness)[0];
    expect(request?.method).toBe('GET');
    expect(request?.url.pathname).toBe('/v1/memory/session-index');
    expect(request?.url.searchParams.get('project_id')).toBe('proj');
    expect(request?.url.searchParams.has('tenant_id')).toBe(false);
  });

  it('rejects malformed session index responses', async () => {
    const harness = createFetch(
      withHealth(() => jsonResponse({ tenant_id: 'default', project_id: 'proj', text: 7 })),
    );
    const client = makeClient(harness.fetchImpl);

    const result = await client.memorySessionIndex();

    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error.kind).toBe('protocol');
  });

  it('gets one memory by encoded id', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleMemoryDetail)));
    const client = makeClient(harness.fetchImpl);

    const result = await client.memoryGet('mem/1');

    expect(result).toEqual({ ok: true, value: sampleMemoryDetail });
    const request = endpointRequests(harness)[0];
    expect(request?.url.pathname).toBe('/v1/memory/mem%2F1');
    expect(request?.url.searchParams.get('project_id')).toBe('proj');
  });

  it('ingests an observation without tenant and explores code', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.url.pathname === '/v1/memory/ingest') {
          return jsonResponse(sampleMemoryIngest);
        }
        return jsonResponse(sampleCodeExplore);
      }),
    );
    const client = makeClient(harness.fetchImpl);

    expect(await client.memoryIngest(memoryIngestInput)).toEqual({
      ok: true,
      value: sampleMemoryIngest,
    });
    expect(await client.codeExplore({ query: 'find symbol' })).toEqual({
      ok: true,
      value: sampleCodeExplore,
    });

    const ingest = endpointRequests(harness)[0];
    expect(ingest?.method).toBe('POST');
    expect(ingest?.url.pathname).toBe('/v1/memory/ingest');
    expect(JSON.parse(ingest?.body ?? '{}')).toEqual(memoryIngestInput);
    expect(JSON.parse(ingest?.body ?? '{}')).not.toHaveProperty('tenant_id');

    const explore = endpointRequests(harness)[1];
    expect(explore?.method).toBe('POST');
    expect(explore?.url.pathname).toBe('/v1/projects/proj/code/explore');
    expect(explore?.url.searchParams.has('tenant_id')).toBe(false);
    expect(JSON.parse(explore?.body ?? '{}')).toEqual({ query: 'find symbol' });
  });

  it('drops an unknown suggested_kind from a successful ingest response', async () => {
    const base = { memory_id: 'mem-1', state: 'CANDIDATE', duplicate: false };
    expect(parseMemoryIngestResponse({ ...base, suggested_kind: 'future_kind' })).toEqual(base);
    expect(parseMemoryIngestResponse({ ...base, suggested_kind: null })).toEqual(base);
    expect(parseMemoryIngestResponse({ ...base, suggested_kind: 'convention' })).toEqual({
      ...base,
      suggested_kind: 'convention',
    });

    const harness = createFetch(
      withHealth(() => jsonResponse({ ...base, suggested_kind: 'future_kind' })),
    );
    const client = makeClient(harness.fetchImpl);
    expect(await client.memoryIngest(memoryIngestInput)).toEqual({ ok: true, value: base });
  });
});
