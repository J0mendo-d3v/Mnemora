import { describe, expect, it } from 'vitest';
import { createFetch, jsonResponse } from './fake-http';
import { endpointRequests, makeClient, withHealth } from './client-helpers';
import { sampleTimestamp } from './samples';

const proposal = {
  id: 'prop-1',
  tenant_id: 'default',
  project_id: 'proj',
  origin: 'agent',
  status: 'PENDING',
  summary: 'update database fact',
  operations: [
    {
      op: 'supersede',
      memory_id: 'mem-old',
      version_id: 'v1',
      content: 'use postgresql',
      kind: 'decision',
      topic_key: 'database',
      since: '2026-03-01T00:00:00Z',
      reason: 'migration decided',
    },
  ],
  base_versions: { 'mem-old': 'v1' },
  created_at: sampleTimestamp,
  decided_at: null,
  decided_by: null,
};

const decision = {
  proposal: { ...proposal, status: 'APPLIED', decided_at: sampleTimestamp, decided_by: 'human' },
  changed_memory_ids: ['mem-old'],
  stale_memory_id: null,
};

const history = {
  entries: [
    {
      memory_id: 'mem-1',
      tenant_id: 'default',
      project_id: 'proj',
      kind: 'decision',
      topic_key: 'database',
      state: 'ACTIVE',
      content: 'use postgresql',
      valid_from: '2026-03-01T00:00:00Z',
      valid_to: null,
      superseded_by: null,
      applies_to: null,
      suggested_kind: null,
    },
  ],
};

describe('client proposal and history endpoints', () => {
  it('lists proposals with project and status and omits a null status', async () => {
    const harness = createFetch(withHealth(() => jsonResponse({ proposals: [proposal] })));
    const client = makeClient(harness.fetchImpl);

    expect(await client.listProposals('PENDING')).toEqual({
      ok: true,
      value: { proposals: [proposal] },
    });
    const first = endpointRequests(harness)[0];
    expect(first?.method).toBe('GET');
    expect(first?.url.pathname).toBe('/v1/memory/proposals');
    expect(first?.url.searchParams.get('project_id')).toBe('proj');
    expect(first?.url.searchParams.get('status')).toBe('PENDING');
    expect(first?.url.searchParams.has('tenant_id')).toBe(false);

    await client.listProposals(null);
    const second = endpointRequests(harness)[1];
    expect(second?.url.searchParams.has('status')).toBe(false);
  });

  it('gets a proposal and applies it without the human credential header', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.url.pathname.endsWith('/apply')) return jsonResponse(decision);
        return jsonResponse(proposal);
      }),
    );
    const client = makeClient(harness.fetchImpl, { token: 'api-token-0123456789abcdef' });

    expect(await client.getProposal('prop/1')).toEqual({ ok: true, value: proposal });
    const fetched = endpointRequests(harness)[0];
    expect(fetched?.url.pathname).toBe('/v1/memory/proposals/prop%2F1');
    expect(fetched?.url.searchParams.get('project_id')).toBe('proj');

    expect(await client.applyProposal('prop-1', 'human', 'idem-1')).toEqual({
      ok: true,
      value: decision,
    });
    const applied = endpointRequests(harness)[1];
    expect(applied?.method).toBe('POST');
    expect(applied?.url.pathname).toBe('/v1/memory/proposals/prop-1/apply');
    expect(applied?.url.searchParams.get('project_id')).toBe('proj');
    expect(JSON.parse(applied?.body ?? '{}')).toEqual({
      actor: 'human',
      idempotency_key: 'idem-1',
    });
    for (const request of harness.requests) {
      expect(Object.keys(request.headers).map((key) => key.toLowerCase())).not.toContain(
        'x-mnemora-human',
      );
    }
  });

  it('rejects with optional reason and reads history by topic key', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.url.pathname === '/v1/memory/history') return jsonResponse(history);
        if (request.url.pathname.endsWith('/reject')) {
          return jsonResponse({
            ...decision,
            proposal: { ...proposal, status: 'REJECTED' },
          });
        }
        return jsonResponse(proposal);
      }),
    );
    const client = makeClient(harness.fetchImpl);

    await client.rejectProposal('prop-1', 'human', 'idem-2', 'not enough evidence');
    await client.rejectProposal('prop-1', 'human', 'idem-3');
    expect(await client.memoryHistory('database')).toEqual({ ok: true, value: history });

    const requests = endpointRequests(harness);
    expect(requests[0]?.url.pathname).toBe('/v1/memory/proposals/prop-1/reject');
    expect(JSON.parse(requests[0]?.body ?? '{}')).toEqual({
      actor: 'human',
      idempotency_key: 'idem-2',
      reason: 'not enough evidence',
    });
    expect(JSON.parse(requests[1]?.body ?? '{}')).toEqual({
      actor: 'human',
      idempotency_key: 'idem-3',
    });
    const historyRequest = requests[2];
    expect(historyRequest?.method).toBe('GET');
    expect(historyRequest?.url.pathname).toBe('/v1/memory/history');
    expect(historyRequest?.url.searchParams.get('project_id')).toBe('proj');
    expect(historyRequest?.url.searchParams.get('topic_key')).toBe('database');
    expect(historyRequest?.url.searchParams.has('tenant_id')).toBe(false);
  });

  it('maps malformed proposal and history responses to protocol errors', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.url.pathname === '/v1/memory/history') return jsonResponse({ entries: [{}] });
        if (request.url.pathname === '/v1/memory/proposals') {
          return jsonResponse({ proposals: [{ ...proposal, status: 'UNKNOWN' }] });
        }
        return jsonResponse({ ...proposal, operations: [{ op: 'delete' }] });
      }),
    );
    const client = makeClient(harness.fetchImpl);

    const list = await client.listProposals();
    expect(list.ok).toBe(false);
    expect(!list.ok && list.error.kind).toBe('protocol');
    const fetched = await client.getProposal('prop-1');
    expect(fetched.ok).toBe(false);
    expect(!fetched.ok && fetched.error.kind).toBe('protocol');
    const historyResult = await client.memoryHistory('database');
    expect(historyResult.ok).toBe(false);
    expect(!historyResult.ok && historyResult.error.kind).toBe('protocol');
  });
});


describe('client delete by origin and operation excerpts', () => {
  const originDeleted = {
    session_id: 'sess/1',
    tenant_id: 'default',
    project_id: 'proj',
    deleted_memory_ids: ['mem-1'],
    kept_memory_ids: ['mem-2'],
    removed_evidence: 2,
    removed_sources: 2,
    updated_proposals: 1,
    updated_verdicts: 1,
    removed_verdict_evidence: 1,
    removed_supersede_rows: 1,
    audit_event_id: 'audit-1',
  };

  it('parses operation excerpts including null and deletes by origin over DELETE', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.method === 'DELETE') return jsonResponse(originDeleted);
        return jsonResponse({
          ...proposal,
          operations: [
            { ...proposal.operations[0], excerpt: 'quoted evidence' },
            { op: 'create', content: 'no evidence', excerpt: null },
          ],
        });
      }),
    );
    const client = makeClient(harness.fetchImpl, { token: 'api-token-0123456789abcdef' });

    const fetched = await client.getProposal('prop-1');
    expect(fetched.ok).toBe(true);
    if (fetched.ok) {
      expect(fetched.value.operations[0]?.excerpt).toBe('quoted evidence');
      expect(fetched.value.operations[1]?.excerpt).toBeNull();
    }

    expect(
      await client.deleteMemoryOrigin('sess/1', 'human', 'idem-origin', 'remove session'),
    ).toEqual({ ok: true, value: originDeleted });

    const deletion = endpointRequests(harness).find((request) => request.method === 'DELETE');
    expect(deletion?.url.pathname).toBe('/v1/memory/origin/sess%2F1');
    expect(deletion?.url.searchParams.get('project_id')).toBe('proj');
    expect(JSON.parse(deletion?.body ?? '{}')).toEqual({
      actor: 'human',
      idempotency_key: 'idem-origin',
      reason: 'remove session',
    });
    expect(
      Object.keys(deletion?.headers ?? {}).map((key) => key.toLowerCase()),
    ).not.toContain('x-mnemora-human');
  });

  it('maps malformed delete-by-origin responses to protocol errors', async () => {
    const harness = createFetch(
      withHealth(() => jsonResponse({ ...originDeleted, deleted_memory_ids: 'nope' })),
    );
    const client = makeClient(harness.fetchImpl);

    const result = await client.deleteMemoryOrigin('sess-1', 'human', 'idem-1', 'cleanup');
    expect(result.ok).toBe(false);
    expect(!result.ok && result.error.kind).toBe('protocol');
  });
});
