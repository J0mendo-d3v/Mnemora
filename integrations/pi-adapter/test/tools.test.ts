import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { sampleContextBuild, sampleSnapshot } from './samples';
import { allActionParams, resultText, runTool, setupTools } from './support/tool-fixtures';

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

  it('uses a generated fallback session id and rejects invalid context input', async () => {
    const { host, client, ids, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.getSnapshot = async () => ({ ok: true, value: sampleSnapshot });
      },
    });
    ctx.sessionId = null;

    await runTool(host, 'mnemora_context', { action: 'snapshot' }, ctx);
    expect(client.callsOf('getSnapshot')).toEqual([['pi-fallback']]);
    expect(ids.calls).toBe(1);

    const cases: unknown[] = [
      { action: 'build' },
      { action: 'build', query: 'x'.repeat(501) },
      { action: 'build', query: 'x', paths: ['../escape'] },
      { action: 'snapshot', query: 'nope' },
    ];
    for (const params of cases) {
      const result = await runTool(host, 'mnemora_context', params, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
    }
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
