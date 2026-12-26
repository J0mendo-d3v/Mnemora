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
  tier: 3,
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

  it('sends the optional operations digest on apply and keeps the legacy body without it', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(decision)));
    const client = makeClient(harness.fetchImpl);

    await client.applyProposal('prop-1', 'human', 'idem-digest', 'b'.repeat(64));
    await client.applyProposal('prop-1', 'human', 'idem-legacy');

    const requests = endpointRequests(harness);
    expect(JSON.parse(requests[0]?.body ?? '{}')).toEqual({
      actor: 'human',
      idempotency_key: 'idem-digest',
      operations_digest: 'b'.repeat(64),
    });
    expect(JSON.parse(requests[1]?.body ?? '{}')).toEqual({
      actor: 'human',
      idempotency_key: 'idem-legacy',
    });
  });

  it('parses a proposal operations digest when present and rejects a non-string one', async () => {
    const digest = 'c'.repeat(64);
    const withDigest = createFetch(
      withHealth(() => jsonResponse({ ...proposal, operations_digest: digest })),
    );
    const parsed = await makeClient(withDigest.fetchImpl).getProposal('prop-1');
    expect(parsed.ok).toBe(true);
    expect(parsed.ok && parsed.value.operations_digest).toBe(digest);

    const withoutDigest = createFetch(withHealth(() => jsonResponse(proposal)));
    const legacy = await makeClient(withoutDigest.fetchImpl).getProposal('prop-1');
    expect(legacy.ok).toBe(true);
    expect(legacy.ok && legacy.value.operations_digest).toBeUndefined();

    const malformed = createFetch(
      withHealth(() => jsonResponse({ ...proposal, operations_digest: 42 })),
    );
    const rejected = await makeClient(malformed.fetchImpl).getProposal('prop-1');
    expect(rejected.ok).toBe(false);
    expect(!rejected.ok && rejected.error.kind).toBe('protocol');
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
    expect(Object.keys(deletion?.headers ?? {}).map((key) => key.toLowerCase())).not.toContain(
      'x-mnemora-human',
    );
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

describe('client Tier 2 digest, undo and config endpoints', () => {
  const digest = {
    tenant_id: 'default',
    project_id: 'proj',
    generated_at: sampleTimestamp,
    limit: 20,
    entries: [
      {
        proposal_id: 'prop-auto',
        summary: 'reinforce cache fact',
        operations: [
          {
            op: 'reinforce',
            memory_id: 'mem-1',
            version_id: 'v1',
            reason: 'more evidence',
            excerpt: 'quoted',
          },
        ],
        evidence_trust: ['USER', 'AGENT'],
        applied_at: '2026-01-01T00:00:00Z',
        window_end: '2026-01-02T00:00:00Z',
        undo_available: true,
      },
    ],
  };
  const config = {
    tenant_id: 'default',
    project_id: 'proj',
    enabled: true,
    veto_window_seconds: 3600,
    updated_at: null,
    updated_by: null,
  };

  it('reads the digest with bounded limit and parses evidence trust', async () => {
    const harness = createFetch(withHealth(() => jsonResponse(digest)));
    const client = makeClient(harness.fetchImpl, { token: 'api-token-0123456789abcdef' });

    expect(await client.getTier2Digest(5)).toEqual({ ok: true, value: digest });
    expect(await client.getTier2Digest()).toEqual({ ok: true, value: digest });

    const requests = endpointRequests(harness);
    expect(requests[0]?.method).toBe('GET');
    expect(requests[0]?.url.pathname).toBe('/v1/memory/proposals/digest');
    expect(requests[0]?.url.searchParams.get('project_id')).toBe('proj');
    expect(requests[0]?.url.searchParams.get('limit')).toBe('5');
    expect(requests[1]?.url.searchParams.has('limit')).toBe(false);
    for (const request of harness.requests) {
      expect(Object.keys(request.headers).map((key) => key.toLowerCase())).not.toContain(
        'x-mnemora-human',
      );
    }
  });

  it('undoes a proposal with reason and without the human header', async () => {
    const reverted = {
      ...decision,
      proposal: { ...proposal, status: 'REVERTED', decided_by: 'system:tier2' },
    };
    const harness = createFetch(withHealth(() => jsonResponse(reverted)));
    const client = makeClient(harness.fetchImpl, { token: 'api-token-0123456789abcdef' });

    expect(await client.undoProposal('prop-1', 'human', 'idem-undo', 'restore')).toEqual({
      ok: true,
      value: reverted,
    });

    const request = endpointRequests(harness)[0];
    expect(request?.method).toBe('POST');
    expect(request?.url.pathname).toBe('/v1/memory/proposals/prop-1/undo');
    expect(request?.url.searchParams.get('project_id')).toBe('proj');
    expect(JSON.parse(request?.body ?? '{}')).toEqual({
      actor: 'human',
      idempotency_key: 'idem-undo',
      reason: 'restore',
    });
    expect(Object.keys(request?.headers ?? {}).map((key) => key.toLowerCase())).not.toContain(
      'x-mnemora-human',
    );
  });

  it('reads and updates the Tier 2 config over GET and PUT', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.method === 'PUT') return jsonResponse({ ...config, enabled: false });
        return jsonResponse(config);
      }),
    );
    const client = makeClient(harness.fetchImpl, { token: 'api-token-0123456789abcdef' });

    expect(await client.getTier2Config()).toEqual({ ok: true, value: config });
    expect(await client.setTier2Config(false, 120, 'human')).toEqual({
      ok: true,
      value: { ...config, enabled: false },
    });

    const requests = endpointRequests(harness);
    const getRequest = requests.find((request) => request.method === 'GET');
    const putRequest = requests.find((request) => request.method === 'PUT');
    expect(getRequest?.url.pathname).toBe('/v1/memory/proposals/config');
    expect(getRequest?.url.searchParams.get('project_id')).toBe('proj');
    expect(putRequest?.url.pathname).toBe('/v1/memory/proposals/config');
    expect(putRequest?.url.searchParams.get('project_id')).toBe('proj');
    expect(JSON.parse(putRequest?.body ?? '{}')).toEqual({
      enabled: false,
      veto_window_seconds: 120,
      actor: 'human',
    });
    for (const request of harness.requests) {
      expect(Object.keys(request.headers).map((key) => key.toLowerCase())).not.toContain(
        'x-mnemora-human',
      );
    }
  });

  it('accepts automation statuses and rejects malformed tier, digest and config payloads', async () => {
    const statuses = ['AUTO_APPLIED', 'VETOED', 'REVERTED'];
    for (const status of statuses) {
      const harness = createFetch(withHealth(() => jsonResponse({ ...proposal, status, tier: 2 })));
      const client = makeClient(harness.fetchImpl);
      const fetched = await client.getProposal('prop-1');
      expect(fetched.ok).toBe(true);
    }

    const missingTier = createFetch(
      withHealth(() => jsonResponse({ ...proposal, tier: undefined })),
    );
    const missingTierResult = await makeClient(missingTier.fetchImpl).getProposal('prop-1');
    expect(missingTierResult.ok).toBe(false);
    expect(!missingTierResult.ok && missingTierResult.error.kind).toBe('protocol');

    const badDigest = createFetch(
      withHealth(() =>
        jsonResponse({ ...digest, entries: [{ ...digest.entries[0], evidence_trust: ['BOGUS'] }] }),
      ),
    );
    const badDigestResult = await makeClient(badDigest.fetchImpl).getTier2Digest();
    expect(badDigestResult.ok).toBe(false);
    expect(!badDigestResult.ok && badDigestResult.error.kind).toBe('protocol');

    const badConfig = createFetch(withHealth(() => jsonResponse({ ...config, enabled: 'yes' })));
    const badConfigResult = await makeClient(badConfig.fetchImpl).getTier2Config();
    expect(badConfigResult.ok).toBe(false);
    expect(!badConfigResult.ok && badConfigResult.error.kind).toBe('protocol');
  });
});

describe('client curator model request and draft endpoints', () => {
  const modelRequest = {
    tenant_id: 'default',
    project_id: 'proj',
    profile_id: 'b'.repeat(64),
    request: {
      task: 'draft_memory_relation_proposals',
      memory: {
        memory_id: 'mem-1',
        content: 'La base de datos es MySQL',
        memory_type: 'PROJECT_MEMORY',
        kind: 'fact',
        topic_key: 'db-engine',
      },
      candidates: [
        {
          memory_id: 'mem-2',
          content: 'La base de datos es PostgreSQL',
          memory_type: 'PROJECT_MEMORY',
          kind: 'fact',
          topic_key: null,
        },
      ],
      excerpts: ['migracion a mysql'],
    },
  };
  const profile = { provider_id: 'anthropic', model_id: 'claude-x', reasoning_effort: 'high' };

  it('posts the bounded model request and the validated draft with the API token only', async () => {
    const harness = createFetch(
      withHealth((request) => {
        if (request.url.pathname === '/v1/memory/proposals/model-requests') {
          return jsonResponse(modelRequest);
        }
        return jsonResponse({ tenant_id: 'default', project_id: 'proj', proposals: [proposal] });
      }),
    );
    const client = makeClient(harness.fetchImpl, { token: 'api-token-0123456789abcdef' });

    const requested = await client.requestCuratorModelContext({
      project_id: 'proj',
      memory_id: 'mem-1',
      profile,
    });
    expect(requested).toEqual({ ok: true, value: modelRequest });
    const drafted = await client.submitCuratorModelDraft({
      project_id: 'proj',
      memory_id: 'mem-1',
      candidate_ids: ['mem-2'],
      profile,
      response: {
        relations: [{ memory_id: 'mem-2', relation: 'replaces', reason: 'changed' }],
        kind: 'decision',
      },
    });
    expect(drafted).toEqual({
      ok: true,
      value: { tenant_id: 'default', project_id: 'proj', proposals: [proposal] },
    });

    const requests = endpointRequests(harness);
    expect(requests[0]?.method).toBe('POST');
    expect(requests[0]?.url.pathname).toBe('/v1/memory/proposals/model-requests');
    expect(JSON.parse(requests[0]?.body ?? '{}')).toEqual({
      project_id: 'proj',
      memory_id: 'mem-1',
      profile,
    });
    expect(requests[1]?.method).toBe('POST');
    expect(requests[1]?.url.pathname).toBe('/v1/memory/proposals/model-drafts');
    expect(JSON.parse(requests[1]?.body ?? '{}')).toEqual({
      project_id: 'proj',
      memory_id: 'mem-1',
      candidate_ids: ['mem-2'],
      profile,
      response: {
        relations: [{ memory_id: 'mem-2', relation: 'replaces', reason: 'changed' }],
        kind: 'decision',
      },
    });
    for (const request of harness.requests) {
      expect(Object.keys(request.headers).map((key) => key.toLowerCase())).not.toContain(
        'x-mnemora-human',
      );
      expect(request.url.toString()).not.toContain('tenant_id');
    }
  });

  it('maps malformed model request and draft responses to protocol errors', async () => {
    const badRequest = createFetch(
      withHealth(() =>
        jsonResponse({
          ...modelRequest,
          request: { ...modelRequest.request, candidates: [{ memory_id: 'mem-2' }] },
        }),
      ),
    );
    const requestResult = await makeClient(badRequest.fetchImpl).requestCuratorModelContext({
      project_id: 'proj',
      memory_id: 'mem-1',
      profile,
    });
    expect(requestResult.ok).toBe(false);
    expect(!requestResult.ok && requestResult.error.kind).toBe('protocol');

    const badDraft = createFetch(
      withHealth(() => jsonResponse({ tenant_id: 'default', project_id: 'proj', proposals: [{}] })),
    );
    const draftResult = await makeClient(badDraft.fetchImpl).submitCuratorModelDraft({
      project_id: 'proj',
      memory_id: 'mem-1',
      candidate_ids: ['mem-2'],
      profile,
      response: { relations: [] },
    });
    expect(draftResult.ok).toBe(false);
    expect(!draftResult.ok && draftResult.error.kind).toBe('protocol');
  });
});
