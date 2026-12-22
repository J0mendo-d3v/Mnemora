import { describe, expect, it } from 'vitest';
import { createFetch, jsonResponse } from './fake-http';
import { endpointRequests, makeClient, withHealth } from './client-helpers';
import {
  sampleAdvisorEvaluate,
  sampleContextBuild,
  sampleDecision,
  sampleVerdictList,
} from './samples';

describe('client context and advisor endpoints', () => {
  it('builds context and evaluates advisor questions', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.url.pathname === '/v1/context/build') return jsonResponse(sampleContextBuild);
        return jsonResponse(sampleAdvisorEvaluate);
      }),
    );
    const client = makeClient(harness.fetchImpl);

    expect(await client.contextBuild({ project_id: 'proj', query: 'q' })).toEqual({
      ok: true,
      value: sampleContextBuild,
    });
    expect(await client.advisorEvaluate({ project_id: 'proj', question: 'q' })).toEqual({
      ok: true,
      value: sampleAdvisorEvaluate,
    });

    const build = endpointRequests(harness)[0];
    expect(build?.method).toBe('POST');
    expect(build?.url.pathname).toBe('/v1/context/build');
    expect(build?.url.searchParams.has('tenant_id')).toBe(false);
    expect(JSON.parse(build?.body ?? '{}')).toEqual({ project_id: 'proj', query: 'q' });

    const evaluate = endpointRequests(harness)[1];
    expect(evaluate?.method).toBe('POST');
    expect(evaluate?.url.pathname).toBe('/v1/advisor/evaluate');
    expect(evaluate?.url.searchParams.has('tenant_id')).toBe(false);
    expect(JSON.parse(evaluate?.body ?? '{}')).toEqual({ project_id: 'proj', question: 'q' });
  });

  it('lists verdicts with project, status and limit', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleVerdictList)));
    const client = makeClient(harness.fetchImpl);

    const result = await client.advisorListVerdicts('PROPOSED', 15);

    expect(result).toEqual({ ok: true, value: sampleVerdictList });
    const request = endpointRequests(harness)[0];
    expect(request?.method).toBe('GET');
    expect(request?.url.pathname).toBe('/v1/advisor/verdicts');
    expect(request?.url.searchParams.get('project_id')).toBe('proj');
    expect(request?.url.searchParams.get('status')).toBe('PROPOSED');
    expect(request?.url.searchParams.get('limit')).toBe('15');
    expect(request?.url.searchParams.has('tenant_id')).toBe(false);
  });

  it('records an advisor decision with outcome and reason', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(sampleDecision)));
    const client = makeClient(harness.fetchImpl);

    const result = await client.advisorDecide('ver/1', 'ACCEPT', 'looks right');

    expect(result).toEqual({ ok: true, value: sampleDecision });
    const request = endpointRequests(harness)[0];
    expect(request?.method).toBe('POST');
    expect(request?.url.pathname).toBe('/v1/advisor/verdicts/ver%2F1/decision');
    expect(request?.url.searchParams.get('project_id')).toBe('proj');
    expect(request?.url.searchParams.has('tenant_id')).toBe(false);
    expect(JSON.parse(request?.body ?? '{}')).toEqual({ outcome: 'ACCEPT', reason: 'looks right' });
  });
});
