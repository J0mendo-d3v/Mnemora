import { describe, expect, it } from 'vitest';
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
});
