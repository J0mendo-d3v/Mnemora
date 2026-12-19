import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { sampleContextBuild, sampleSnapshot } from './samples';
import { allActionParams, resultText, runTool, setupTools } from './support/tool-fixtures';
import { sampleMemorySearch } from './support/tool-samples';

describe('tool registration', () => {
  it('registers exactly the four grouped tools with strict schemas', () => {
    const { host } = setupTools();

    expect(host.tools.map((tool) => tool.name)).toEqual([
      'mnemora_memory',
      'mnemora_code',
      'mnemora_advisor',
      'mnemora_context',
    ]);
    expect(host.commands).toEqual([]);
    expect(host.registrations).toEqual([]);
    for (const tool of host.tools) {
      expect(tool.label.length).toBeGreaterThan(0);
      expect(tool.description.length).toBeGreaterThan(0);
      expect(tool.promptSnippet?.length).toBeGreaterThan(0);
      expect(tool.promptGuidelines?.length).toBeGreaterThan(0);
      const schema = tool.parameters as {
        type?: string;
        properties?: Record<string, unknown>;
        required?: string[];
        additionalProperties?: boolean;
      };
      expect(schema.type).toBe('object');
      expect(schema.additionalProperties).toBe(false);
      expect(schema.required).toEqual(['action']);
      expect(Object.keys(schema.properties ?? {})).toContain('action');
    }
  });

  it('rejects unknown actions and non-object parameters without client calls', async () => {
    const { host, client, ctx } = setupTools();
    for (const name of ['mnemora_memory', 'mnemora_code', 'mnemora_advisor', 'mnemora_context']) {
      const unknown = await runTool(host, name, { action: 'decide' }, ctx);
      expect(unknown.isError).toBe(true);
      expect(resultText(unknown)).toContain('invalid input');
      const notObject = await runTool(host, name, 'search', ctx);
      expect(notObject.isError).toBe(true);
    }
    expect(client.calls).toEqual([]);
  });
});

describe('tool module hygiene', () => {
  it('imports neither node:fs nor node:child_process', () => {
    const files = [
      'src/tools.ts',
      'src/tools/validate.ts',
      'src/tools/schemas.ts',
      'src/tools/types.ts',
      'src/tools/session.ts',
      'src/tools/observation.ts',
      'src/tools/result.ts',
      'src/tools/memory.ts',
      'src/tools/code.ts',
      'src/tools/advisor.ts',
      'src/tools/context.ts',
      'src/commands.ts',
      'src/pending.ts',
      'src/format.ts',
    ];
    for (const file of files) {
      const source = readFileSync(new URL(`../${file}`, import.meta.url), 'utf8');
      expect(source, file).not.toMatch(/from ['"]node:(fs|child_process)['"]/);
      expect(source, file).not.toMatch(/require\(['"]node:(fs|child_process)['"]\)/);
    }
  });
});

describe('mnemora_context actions', () => {
  it('maps build query and paths to contextBuild and formats sections', async () => {
    const value = {
      ...sampleContextBuild,
      package: {
        ...sampleContextBuild.package,
        items_by_section: { CONSTRAINT: [{ text: 'no writes' }], MEMORY: [] },
        citations: [
          { citation_id: 'c1', kind: 'CONSTRAINT' as const, label: 'rule', locator: null },
        ],
      },
    };
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.contextBuild = async () => ({ ok: true, value });
      },
    });

    const result = await runTool(
      host,
      'mnemora_context',
      { action: 'build', query: 'ctx', paths: ['src/app.py'] },
      ctx,
    );

    expect(client.callsOf('contextBuild')).toEqual([
      [{ project_id: 'proj', query: 'ctx', focus_paths: ['src/app.py'] }],
    ]);
    const text = resultText(result);
    expect(text).toContain('context build "ctx"');
    expect(text).toContain('sections: CONSTRAINT=1, MEMORY=0');
    expect(text).toContain('citations: 1');
    expect(result.details).toEqual({
      action: 'build',
      context_hash: 'h',
      sections: 2,
      citations: 1,
      fused_candidates: 0,
      redactions: 0,
    });
  });

  it('fetches the snapshot for the session id and formats the summary', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.getSnapshot = async () => ({ ok: true, value: sampleSnapshot });
      },
    });

    const result = await runTool(host, 'mnemora_context', { action: 'snapshot' }, ctx);

    expect(client.callsOf('getSnapshot')).toEqual([['sess-1']]);
    expect(resultText(result)).toContain('capture snapshot sess-1');
    expect(resultText(result)).toContain('pending verdicts: 0');
    expect(result.details).toEqual({
      action: 'snapshot',
      session_id: 'sess-1',
      pending_verdicts: 0,
      modified_files_total: 1,
      compaction_count: 0,
    });
  });

  it('requires an active session id for snapshot and rejects invalid context input', async () => {
    const { host, client, ids, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.getSnapshot = async () => ({ ok: true, value: sampleSnapshot });
      },
    });
    ctx.sessionId = null;

    const result = await runTool(host, 'mnemora_context', { action: 'snapshot' }, ctx);
    expect(result.isError).toBe(true);
    expect(resultText(result)).toContain('no active session id');
    expect(client.calls).toEqual([]);
    expect(ids.calls).toBe(0);

    const cases: unknown[] = [
      { action: 'build' },
      { action: 'build', query: 'x'.repeat(501) },
      { action: 'build', query: 'x', paths: ['../escape'] },
      { action: 'snapshot', query: 'nope' },
    ];
    for (const params of cases) {
      const invalid = await runTool(host, 'mnemora_context', params, ctx);
      expect(invalid.isError).toBe(true);
      expect(resultText(invalid)).toContain('invalid input');
    }
  });

  it('keeps session-free build and search working when no session id exists', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.contextBuild = async () => ({ ok: true, value: sampleContextBuild });
        fake.handlers.memorySearch = async () => ({ ok: true, value: sampleMemorySearch });
      },
    });
    ctx.sessionId = null;

    const build = await runTool(host, 'mnemora_context', { action: 'build', query: 'ctx' }, ctx);
    const search = await runTool(host, 'mnemora_memory', { action: 'search', query: 'note' }, ctx);
    expect(build.isError).toBeUndefined();
    expect(search.isError).toBeUndefined();
    expect(client.methods()).toEqual(['contextBuild', 'memorySearch']);
  });

  it('refuses a secret-looking context build query without client calls', async () => {
    const { host, client, ctx } = setupTools();
    const fakeKey = ['sk', '-', 'A1b2C3d4E5f6G7h8I9j0'].join('');
    const result = await runTool(
      host,
      'mnemora_context',
      { action: 'build', query: `context ${fakeKey}` },
      ctx,
    );
    expect(result.isError).toBe(true);
    expect(resultText(result)).toContain('invalid input');
    expect(resultText(result)).toContain('secret');
    expect(resultText(result)).not.toContain(fakeKey);
    expect(client.calls).toEqual([]);
  });
});

describe('tool abort signal', () => {
  it('returns an aborted error with zero client calls when already aborted at entry', async () => {
    const { host, client, ctx } = setupTools();
    const controller = new AbortController();
    controller.abort();
    for (const { name, params } of allActionParams) {
      const result = await runTool(host, name, params, ctx, controller.signal);
      expect(result.isError, name).toBe(true);
      expect(resultText(result), name).toContain('aborted');
      expect(result.details, name).toEqual({ error: 'aborted' });
    }
    expect(client.calls).toEqual([]);
  });

  it('passes the execute signal to every client call', async () => {
    const { host, client, ctx } = setupTools();
    const controller = new AbortController();
    for (const { name, params } of allActionParams) {
      await runTool(host, name, params, ctx, controller.signal);
    }
    expect(client.requests.length).toBe(allActionParams.length);
    expect(client.requests.every((request) => request.signal === controller.signal)).toBe(true);
  });
});

describe('disabled mode', () => {
  it('returns a concise disabled error without client calls for every tool action', async () => {
    const { host, client, ctx } = setupTools({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    for (const { name, params } of allActionParams) {
      const result = await runTool(host, name, params, ctx);
      expect(result.isError, name).toBe(true);
      expect(resultText(result)).toContain('disabled');
      expect(JSON.stringify(result)).not.toContain('http://');
    }
    expect(client.calls).toEqual([]);
  });

  it('returns a disabled error when configuration disables sending', async () => {
    const { host, client, ctx } = setupTools({
      env: { MNEMORA_URL: 'http://user:pw@127.0.0.1:8000' },
    });
    const result = await runTool(host, 'mnemora_context', { action: 'build', query: 'ctx' }, ctx);
    expect(result.isError).toBe(true);
    expect(resultText(result)).toContain('disabled');
    expect(JSON.stringify(result)).not.toContain('pw');
    expect(client.calls).toEqual([]);
  });
});

describe('unavailable backend and client failures', () => {
  it('returns concise error text for every action when the backend is unavailable', async () => {
    const { host, client, ctx } = setupTools({
      env: { MNEMORA_API_TOKEN: 'token-value-0123456789abcdef' },
    });
    for (const { name, params } of allActionParams) {
      const result = await runTool(host, name, params, ctx);
      expect(result.isError, name).toBe(true);
      expect(resultText(result)).toContain('unavailable');
      const serialized = JSON.stringify(result);
      expect(serialized).not.toContain('token-value-0123456789abcdef');
      expect(serialized).not.toContain('http://');
    }
    expect(client.calls.length).toBe(allActionParams.length);
  });

  it('never throws when every client method rejects', async () => {
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.throwAll = true;
      },
    });
    for (const { name, params } of allActionParams) {
      const result = await runTool(host, name, params, ctx);
      expect(result.isError, name).toBe(true);
      expect(resultText(result)).toContain('failed: unexpected');
      expect(result.details).toEqual({ error: 'unexpected' });
    }
  });
});
