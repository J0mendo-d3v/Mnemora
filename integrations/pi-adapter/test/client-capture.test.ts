import { describe, expect, it } from 'vitest';
import { createFetch, jsonResponse } from './fake-http';
import { endpointRequests, makeClient, withHealth } from './client-helpers';
import {
  sampleCaptureEvent,
  sampleCaptureResponse,
  sampleReady,
  sampleSessionList,
  sampleSnapshot,
} from './samples';

const token = ['client', 'header', 'test', 'key'].join('-').padEnd(24, 'k');

describe('client capture endpoints', () => {
  it('posts capture event batches with auth and no tenant', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleCaptureResponse)));
    const client = makeClient(harness.fetchImpl, { token });
    const batch = { project_id: 'proj', events: [sampleCaptureEvent] };

    const result = await client.postCaptureEvents(batch);

    expect(result).toEqual({ ok: true, value: sampleCaptureResponse });
    const request = endpointRequests(harness)[0];
    expect(request?.method).toBe('POST');
    expect(request?.url.pathname).toBe('/v1/capture/events');
    expect(request?.url.search).toBe('');
    expect(request?.headers.Authorization).toBe(`Bearer ${token}`);
    expect(request?.headers['Content-Type']).toBe('application/json');
    expect(JSON.parse(request?.body ?? '{}')).toEqual(batch);
  });

  it('reads readiness and snapshot with project query', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.url.pathname === '/ready') return jsonResponse(sampleReady);
        return jsonResponse(sampleSnapshot);
      }),
    );
    const client = makeClient(harness.fetchImpl);

    expect(await client.ready()).toEqual({ ok: true, value: sampleReady });
    expect(await client.getSnapshot('sess/1')).toEqual({ ok: true, value: sampleSnapshot });

    expect(endpointRequests(harness)[0]?.url.pathname).toBe('/ready');
    const snapshotRequest = endpointRequests(harness)[1];
    expect(snapshotRequest?.url.pathname).toBe('/v1/capture/sessions/sess%2F1/snapshot');
    expect(snapshotRequest?.url.searchParams.get('project_id')).toBe('proj');
    expect(snapshotRequest?.url.searchParams.has('tenant_id')).toBe(false);
    expect(snapshotRequest?.headers.Authorization).toBeUndefined();
  });

  it('lists sessions with optional pagination', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleSessionList)));
    const client = makeClient(harness.fetchImpl);

    const result = await client.listSessions(10, 5);

    expect(result).toEqual({ ok: true, value: sampleSessionList });
    const request = endpointRequests(harness)[0];
    expect(request?.method).toBe('GET');
    expect(request?.url.pathname).toBe('/v1/capture/sessions');
    expect(request?.url.searchParams.get('project_id')).toBe('proj');
    expect(request?.url.searchParams.get('limit')).toBe('10');
    expect(request?.url.searchParams.get('offset')).toBe('5');
    expect(request?.url.searchParams.has('tenant_id')).toBe(false);
  });
});
