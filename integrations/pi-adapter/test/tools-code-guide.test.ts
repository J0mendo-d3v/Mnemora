import { describe, expect, it } from 'vitest';
import { TRUNCATION_LIMIT_BYTES, utf8ByteLength } from '../src/format';
import { CODE_EVIDENCE_TOKEN_MAX_CHARS, CODE_GUIDE_INTENT_MAX_CHARS } from '../src/tools/code';
import { CODE_ACTIONS, codeParameters } from '../src/tools/schemas';
import { endpointRequests, makeClient, withHealth } from './client-helpers';
import { createFetch, jsonResponse } from './fake-http';
import { clientError } from './support/fake-client';
import { resultText, runTool, setupTools } from './support/tool-fixtures';
import {
  sampleCodeEvidenceInvalid,
  sampleCodeEvidenceValid,
  sampleCodeGuide,
} from './support/tool-samples';

describe('MnemoraClient guide and evidence validation endpoints', () => {
  it('posts guide intent and evidence tokens without tenant', async () => {
    const harness = createFetch(
      withHealth((request) =>
        jsonResponse(
          request.url.pathname.endsWith('/guide') ? sampleCodeGuide : sampleCodeEvidenceValid,
        ),
      ),
    );
    const client = makeClient(harness.fetchImpl);

    expect(await client.codeGuide({ intent: 'find the handler' })).toEqual({
      ok: true,
      value: sampleCodeGuide,
    });
    expect(await client.codeValidateEvidence({ token: 'mnev1.payload.0123456789abcdef' })).toEqual({
      ok: true,
      value: sampleCodeEvidenceValid,
    });

    const requests = endpointRequests(harness);
    expect(requests.map((request) => request.url.pathname)).toEqual([
      '/v1/projects/proj/code/guide',
      '/v1/projects/proj/code/evidence/validate',
    ]);
    for (const request of requests) {
      expect(request?.method).toBe('POST');
      expect(request?.url.searchParams.has('tenant_id')).toBe(false);
    }
    expect(JSON.parse(requests[0]?.body ?? '{}')).toEqual({ intent: 'find the handler' });
    expect(JSON.parse(requests[1]?.body ?? '{}')).toEqual({
      token: 'mnev1.payload.0123456789abcdef',
    });
  });

  it('rejects malformed guide responses strictly', async () => {
    const cases: unknown[] = [
      { ...sampleCodeGuide, text: 7 },
      { ...sampleCodeGuide, shown: '1' },
      { ...sampleCodeGuide, partial: 'no' },
      { ...sampleCodeGuide, freshness: null },
      { ...sampleCodeGuide, primary: { ...sampleCodeGuide.primary, callers: 'app.main' } },
      { ...sampleCodeGuide, primary: { ...sampleCodeGuide.primary, kind: 1 } },
      {
        ...sampleCodeGuide,
        secondary: [{ ...sampleCodeGuide.primary, tests: [{ name: 't', path: 'p' }] }],
      },
      {
        ...sampleCodeGuide,
        primary: {
          ...sampleCodeGuide.primary,
          co_changed: {
            files: 'src/app.py',
            inspected_commits: 1,
            skipped_bulk_commits: 0,
            label: 'weak',
            reason: null,
          },
        },
      },
    ];
    for (const value of cases) {
      const harness = createFetch(withHealth(() => jsonResponse(value)));
      const client = makeClient(harness.fetchImpl);
      const result = await client.codeGuide({ intent: 'x' });
      expect(result.ok, JSON.stringify(value).slice(0, 80)).toBe(false);
      if (!result.ok) expect(result.error.kind).toBe('protocol');
    }
  });

  it('rejects malformed evidence validation responses strictly', async () => {
    const cases: unknown[] = [
      { ...sampleCodeEvidenceValid, valid: 'yes' },
      { ...sampleCodeEvidenceValid, start_line: '10' },
      { ...sampleCodeEvidenceValid, reason: 5 },
      { valid: true, reason: null, project_id: 'proj', path: 'p', start_line: 1, end_line: 2 },
    ];
    for (const value of cases) {
      const harness = createFetch(withHealth(() => jsonResponse(value)));
      const client = makeClient(harness.fetchImpl);
      const result = await client.codeValidateEvidence({ token: 't' });
      expect(result.ok).toBe(false);
      if (!result.ok) expect(result.error.kind).toBe('protocol');
    }
  });
});

describe('mnemora_code guide action (S2)', () => {
  it('maps intent to codeGuide and renders the budgeted guide text', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeGuide = async () => ({ ok: true, value: sampleCodeGuide });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'guide', intent: 'find the handler' },
      ctx,
    );

    expect(client.callsOf('codeGuide')).toEqual([[{ intent: 'find the handler' }]]);
    const text = resultText(result);
    expect(text).toContain('code guide "find the handler": shown=1 total=1 partial=false');
    expect(text).toContain('freshness: SYNCED');
    expect(text).toContain('app.handler [function] src/app.py:10-20');
    expect(result.details).toEqual({
      action: 'guide',
      shown: 1,
      total: 1,
      partial: false,
      partial_reason: null,
    });
  });

  it('reports a partial guide reason when the budget dropped results', async () => {
    const value = {
      ...sampleCodeGuide,
      shown: 1,
      total: 4,
      partial: true,
      partial_reason: 'item_limit',
    };
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeGuide = async () => ({ ok: true, value });
      },
    });

    const result = await runTool(host, 'mnemora_code', { action: 'guide', intent: 'handler' }, ctx);

    expect(resultText(result)).toContain('partial=true partial_reason=item_limit');
    expect(result.details).toMatchObject({ shown: 1, total: 4, partial: true });
  });

  it('truncates oversized guide text within the tool truncation budget', async () => {
    const value = { ...sampleCodeGuide, text: 'g'.repeat(TRUNCATION_LIMIT_BYTES + 500) };
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeGuide = async () => ({ ok: true, value });
      },
    });

    const result = await runTool(host, 'mnemora_code', { action: 'guide', intent: 'handler' }, ctx);
    const text = resultText(result);
    const markerIndex = text.lastIndexOf('\n[truncated:');
    expect(markerIndex).toBeGreaterThan(0);
    expect(utf8ByteLength(text.slice(0, markerIndex))).toBeLessThanOrEqual(TRUNCATION_LIMIT_BYTES);
  });

  it('maps not_found to the register-project-root hint', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeGuide = async () => clientError('not_found');
      },
    });
    const result = await runTool(host, 'mnemora_code', { action: 'guide', intent: 'x' }, ctx);
    expect(result.isError).toBe(true);
    expect(resultText(result)).toContain('register the project root in the backend first');
  });
});

describe('mnemora_code validate_evidence action (S2)', () => {
  it('maps the token to codeValidateEvidence and renders a valid result', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeValidateEvidence = async () => ({
          ok: true,
          value: sampleCodeEvidenceValid,
        });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'validate_evidence', token: 'mnev1.payload.0123456789abcdef' },
      ctx,
    );

    expect(client.callsOf('codeValidateEvidence')).toEqual([
      [{ token: 'mnev1.payload.0123456789abcdef' }],
    ]);
    const text = resultText(result);
    expect(text).toContain('evidence valid');
    expect(text).toContain('path=src/app.py:10-20');
    expect(text).toContain(`current_sha256=${'a'.repeat(64)}`);
    expect(result.details).toEqual({
      action: 'validate_evidence',
      valid: true,
      reason: null,
    });
  });

  it('renders an invalid result with its typed reason', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeValidateEvidence = async () => ({
          ok: true,
          value: sampleCodeEvidenceInvalid,
        });
      },
    });

    const result = await runTool(
      host,
      'mnemora_code',
      { action: 'validate_evidence', token: 'mnev1.payload.0123456789abcdef' },
      ctx,
    );

    const text = resultText(result);
    expect(text).toContain('evidence invalid');
    expect(text).toContain('reason=stale_hash');
    expect(result.details).toEqual({
      action: 'validate_evidence',
      valid: false,
      reason: 'stale_hash',
    });
  });
});

describe('mnemora_code read-only surface and declared budgets (S2, S10)', () => {
  it('exposes guide and validate_evidence on the existing tool without write actions', () => {
    expect([...CODE_ACTIONS]).toEqual([
      'explore',
      'search',
      'callers',
      'callees',
      'impact',
      'guide',
      'validate_evidence',
    ]);
    const properties = codeParameters.properties as {
      action?: { enum?: readonly string[]; description?: string };
    };
    expect(properties.action?.enum).toEqual([...CODE_ACTIONS]);
    expect(properties.action?.description).toContain('guide');
    expect(properties.action?.description).toContain('validate_evidence');
    for (const forbidden of ['register', 'index', 'sync', 'register_project', 'code_index']) {
      expect(CODE_ACTIONS as readonly string[]).not.toContain(forbidden);
    }
    const { host } = setupTools();
    expect(host.tools.map((tool) => tool.name)).toEqual([
      'mnemora_memory',
      'mnemora_code',
      'mnemora_advisor',
      'mnemora_context',
    ]);
    const codeTool = host.tools.find((tool) => tool.name === 'mnemora_code');
    expect(codeTool?.description).toContain('guide');
    expect(codeTool?.description).toContain('validate_evidence');
    expect(codeTool?.description).toContain('Never registers, indexes or syncs projects');
    expect(codeTool?.promptSnippet).toContain('guide');
    expect(codeTool?.promptSnippet).toContain('evidence validation');
    expect((codeTool?.promptGuidelines ?? []).join(' ')).toContain('validate_evidence');
  });

  it('never calls project registration, indexing or sync from any code action', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.codeExplore = async () => ({ ok: true, value: { ...richExploreMinimal } });
        fake.handlers.codeSearch = async () => ({
          ok: true,
          value: { results: [], limit: 5, offset: 0 },
        });
        fake.handlers.codeCallers = async () => clientError('not_found');
        fake.handlers.codeCallees = async () => clientError('not_found');
        fake.handlers.codeImpact = async () => clientError('not_found');
        fake.handlers.codeGuide = async () => ({ ok: true, value: sampleCodeGuide });
        fake.handlers.codeValidateEvidence = async () => ({
          ok: true,
          value: sampleCodeEvidenceValid,
        });
      },
    });
    const calls = [
      { action: 'explore', query: 'handler' },
      { action: 'search', query: 'handler' },
      { action: 'callers', symbol: 'app.handler' },
      { action: 'callees', symbol: 'app.handler' },
      { action: 'impact', symbol: 'app.handler' },
      { action: 'guide', intent: 'handler' },
      { action: 'validate_evidence', token: 'mnev1.payload.0123456789abcdef' },
    ];
    for (const params of calls) {
      await runTool(host, 'mnemora_code', params, ctx);
    }
    for (const method of client.methods()) {
      expect(['codeRegisterProject', 'codeSync', 'codeStatus', 'codeIndex']).not.toContain(method);
    }
    for (const action of ['register', 'index', 'sync']) {
      const result = await runTool(host, 'mnemora_code', { action }, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
    }
  });

  it('pins the guide intent and evidence token budgets', () => {
    expect(CODE_GUIDE_INTENT_MAX_CHARS).toBe(512);
    expect(CODE_EVIDENCE_TOKEN_MAX_CHARS).toBe(8192);
  });

  it('rejects out-of-budget intents and tokens without client calls', async () => {
    const { host, client, ctx } = setupTools();
    const cases: unknown[] = [
      { action: 'guide' },
      { action: 'guide', intent: '' },
      { action: 'guide', intent: 'x'.repeat(CODE_GUIDE_INTENT_MAX_CHARS + 1) },
      { action: 'guide', intent: 'x', limit: 5 },
      { action: 'guide', intent: 'x', symbol: 'app.handler' },
      { action: 'validate_evidence' },
      { action: 'validate_evidence', token: '' },
      { action: 'validate_evidence', token: 'x'.repeat(CODE_EVIDENCE_TOKEN_MAX_CHARS + 1) },
      { action: 'validate_evidence', token: 'x', paths: ['a.ts'] },
      { action: 'validate_evidence', token: 'mnev1\u0000payload' },
    ];
    for (const params of cases) {
      const result = await runTool(host, 'mnemora_code', params, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
    }
    expect(client.calls).toEqual([]);
  });
});

const richExploreMinimal = {
  query: 'handler',
  summary: 'found handler',
  relevant_symbols: [],
  relations: [],
  call_paths: [],
  dependencies: [],
  snippets: [],
  impact: {},
  unresolved_refs: [],
  evidence: [],
  freshness: {},
  context_limits: {},
};
