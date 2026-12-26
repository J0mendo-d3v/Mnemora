import { createHash } from 'node:crypto';
import { describe, expect, it } from 'vitest';
import type { MemoryIngestRequest } from '../src/contracts';
import { resultText, runTool, setupTools } from './support/tool-fixtures';
import {
  sampleMemoryDetail,
  sampleMemoryDetailLong,
  sampleMemoryIngest,
  sampleMemoryIngestDuplicate,
  sampleMemorySearch,
} from './support/tool-samples';
import { TRUNCATION_LIMIT_BYTES } from '../src/format';

describe('mnemora_memory search', () => {
  it('maps query and limit to the client and formats the results', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memorySearch = async () => ({ ok: true, value: sampleMemorySearch });
      },
    });

    const result = await runTool(host, 'mnemora_memory', { action: 'search', query: 'note' }, ctx);

    expect(result.isError).toBeUndefined();
    expect(client.callsOf('memorySearch')).toEqual([['note', 5]]);
    const text = resultText(result);
    expect(text).toContain('memory search "note": 1 result(s)');
    expect(text).toContain('- mem-1 [PROJECT_MEMORY/ACTIVE/HIGH] score=0.5: note');
    expect(result.details).toEqual({ action: 'search', count: 1, memory_ids: ['mem-1'] });
  });

  it('uses the explicit limit and reports empty searches', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memorySearch = async () => ({ ok: true, value: { results: [] } });
      },
    });
    const result = await runTool(
      host,
      'mnemora_memory',
      { action: 'search', query: 'nothing', limit: 20 },
      ctx,
    );
    expect(client.callsOf('memorySearch')).toEqual([['nothing', 20]]);
    expect(resultText(result)).toContain('no matches');
  });
});

describe('mnemora_memory get', () => {
  it('maps the id and formats the memory content and version', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryGet = async () => ({ ok: true, value: sampleMemoryDetail });
      },
    });

    const result = await runTool(host, 'mnemora_memory', { action: 'get', id: 'mem-1' }, ctx);

    expect(client.callsOf('memoryGet')).toEqual([['mem-1']]);
    expect(resultText(result)).toContain('memory mem-1 [PROJECT_MEMORY/ACTIVE/HIGH] version 1');
    expect(resultText(result)).toContain('note');
    expect(result.details).toEqual({
      action: 'get',
      memory_id: 'mem-1',
      state: 'ACTIVE',
      version_number: 1,
    });
  });

  it('truncates oversized content at the 16 KiB boundary with the pointer line', async () => {
    const content = 'é'.repeat(TRUNCATION_LIMIT_BYTES); // 2 bytes per char
    const { host, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryGet = async () => ({
          ok: true,
          value: sampleMemoryDetailLong(content),
        });
      },
    });

    const result = await runTool(host, 'mnemora_memory', { action: 'get', id: 'mem-1' }, ctx);
    const text = resultText(result);
    expect(text).toMatch(/\n\[truncated: \d+ bytes omitted; narrow the request\]$/);
    expect(text).not.toContain('\uFFFD');
    expect(result.details).not.toHaveProperty('content');
  });
});

describe('mnemora_memory search validation', () => {
  it('rejects invalid query, limit and unknown fields without client calls', async () => {
    const { host, client, ctx } = setupTools();
    const cases: unknown[] = [
      { action: 'search' },
      { action: 'search', query: '' },
      { action: 'search', query: 'x'.repeat(501) },
      { action: 'search', query: 'ok', limit: 0 },
      { action: 'search', query: 'ok', limit: 21 },
      { action: 'search', query: 'ok', limit: 1.5 },
      { action: 'search', query: 'ok', extra: true },
    ];
    for (const params of cases) {
      const result = await runTool(host, 'mnemora_memory', params, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
    }
    expect(client.calls).toEqual([]);
  });
});

describe('mnemora_memory submit_observation', () => {
  it('builds the full backend observation with a deterministic idempotency key and notifies once', async () => {
    const { host, client, ctx, time } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({ ok: true, value: sampleMemoryIngest });
      },
    });
    await time.advance(1000);
    const evidenceRef = 'src/app.py:10';
    const content = '  remember   this  ';
    const expectedKey = createHash('sha256')
      .update(`sess-1\nPROJECT_MEMORY\nMEDIUM\nremember this\n${evidenceRef}`)
      .digest('hex')
      .slice(0, 32);

    const result = await runTool(
      host,
      'mnemora_memory',
      { action: 'submit_observation', content, evidence_ref: evidenceRef },
      ctx,
    );

    const sent = client.callsOf('memoryIngest')[0]?.[0] as MemoryIngestRequest;
    expect(sent).toEqual({
      project_id: 'proj',
      memory_type: 'PROJECT_MEMORY',
      content: 'remember   this',
      actor: 'agent',
      session_id: 'sess-1',
      harness: 'pi',
      timestamp: new Date(1000).toISOString(),
      event_type: 'LEARNING_CANDIDATE',
      idempotency_key: expectedKey,
      confidence: 'MEDIUM',
      evidence_refs: [evidenceRef],
    });
    expect(sent.idempotency_key).toMatch(/^[0-9a-f]{32}$/);
    expect(resultText(result)).toContain('memory_id: mem-1');
    expect(resultText(result)).toContain('state: CANDIDATE');
    expect(resultText(result)).toContain('duplicate: no');
    expect(result.details).toEqual({
      action: 'submit_observation',
      memory_id: 'mem-1',
      state: 'CANDIDATE',
      duplicate: false,
    });
    // The backend sent no suggested kind, so the save line shows no kind instead
    // of inventing one.
    expect(ctx.ui.notifications).toEqual([
      { message: 'guardado · «remember this» · candidata', level: 'info' },
    ]);
    // S10: the saved line carries a filtered fragment of at most 60 characters,
    // never the full content and never a newline.
    const line = ctx.ui.notifications[0]?.message ?? '';
    const fragment = line.split('«')[1]?.split('»')[0] ?? '';
    expect(fragment).toBe('remember this');
    expect(fragment.length).toBeLessThanOrEqual(60);
    expect(line).not.toContain('\n');
  });

  it('reports duplicates without notifying and honors explicit confidence and memory type', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({ ok: true, value: sampleMemoryIngestDuplicate });
      },
    });
    const result = await runTool(
      host,
      'mnemora_memory',
      {
        action: 'submit_observation',
        content: 'note',
        evidence_ref: 'src/app.py',
        confidence: 'HIGH',
        memory_type: 'USER_MEMORY',
      },
      ctx,
    );
    const sent = client.callsOf('memoryIngest')[0]?.[0] as MemoryIngestRequest;
    expect(sent.confidence).toBe('HIGH');
    expect(sent.memory_type).toBe('USER_MEMORY');
    expect(sent.project_id).toBe('*');
    expect(resultText(result)).toContain('duplicate: yes');
    expect(result.details).toEqual({
      action: 'submit_observation',
      memory_id: 'mem-1',
      state: 'CANDIDATE',
      duplicate: true,
    });
    expect(ctx.ui.notifications).toEqual([]);
  });

  it('sends the global project id for personal and user memories only', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({ ok: true, value: sampleMemoryIngest });
      },
    });
    for (const [index, memoryType] of (
      ['PROJECT_MEMORY', 'PERSONAL_GLOBAL_KNOWLEDGE', 'USER_MEMORY'] as const
    ).entries()) {
      await runTool(
        host,
        'mnemora_memory',
        {
          action: 'submit_observation',
          content: `scope note ${memoryType}`,
          evidence_ref: `src/app.py:${index}`,
          memory_type: memoryType,
        },
        ctx,
      );
      const sent = client.callsOf('memoryIngest').at(-1)?.[0] as MemoryIngestRequest;
      expect(sent.memory_type).toBe(memoryType);
      expect(sent.project_id).toBe(memoryType === 'PROJECT_MEMORY' ? 'proj' : '*');
    }
  });

  it('derives a deterministic idempotency key from scope and confidence too', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({ ok: true, value: sampleMemoryIngest });
      },
    });
    const base = {
      action: 'submit_observation',
      content: 'remember this',
      evidence_ref: 'src/app.py:10',
    };
    const send = async (extra: Record<string, unknown>) => {
      await runTool(host, 'mnemora_memory', { ...base, ...extra }, ctx);
      return (client.callsOf('memoryIngest').at(-1)?.[0] as MemoryIngestRequest).idempotency_key;
    };

    const baseKey = await send({});
    expect(await send({})).toBe(baseKey);
    const highConfidence = await send({ confidence: 'HIGH' });
    const userMemory = await send({ memory_type: 'USER_MEMORY' });
    expect(highConfidence).not.toBe(baseKey);
    expect(userMemory).not.toBe(baseKey);
    expect(highConfidence).not.toBe(userMemory);
  });
});

describe('mnemora_memory submit_observation local refusal', () => {
  it('requires an active session id and makes no client call when it is missing', async () => {
    const { host, client, ids, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({ ok: true, value: sampleMemoryIngest });
      },
    });
    ctx.sessionId = null;
    const result = await runTool(
      host,
      'mnemora_memory',
      { action: 'submit_observation', content: 'note', evidence_ref: 'src/app.py' },
      ctx,
    );
    expect(result.isError).toBe(true);
    expect(resultText(result)).toContain('no active session id');
    expect(client.calls).toEqual([]);
    expect(ids.calls).toBe(0);
  });

  it('refuses a secret-looking search query before any network call', async () => {
    const { host, client, ctx } = setupTools();
    const fakeKey = ['sk', '-', 'A1b2C3d4E5f6G7h8I9j0'].join('');
    const result = await runTool(
      host,
      'mnemora_memory',
      { action: 'search', query: `token ${fakeKey}` },
      ctx,
    );
    expect(result.isError).toBe(true);
    expect(resultText(result)).toContain('invalid input');
    expect(resultText(result)).toContain('secret');
    expect(resultText(result)).not.toContain(fakeKey);
    expect(client.calls).toEqual([]);
  });

  it('refuses secret-looking content and evidence refs before any network call', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.memoryIngest = async () => ({ ok: true, value: sampleMemoryIngest });
      },
    });
    // Built at runtime so no realistic credential literal lives in the suite.
    const fakeKey = ['sk', '-', 'A1b2C3d4E5f6G7h8I9j0'].join('');
    const contentResult = await runTool(
      host,
      'mnemora_memory',
      { action: 'submit_observation', content: `use ${fakeKey}`, evidence_ref: 'src/app.py' },
      ctx,
    );
    expect(contentResult.isError).toBe(true);
    expect(resultText(contentResult)).toContain('secret');

    const refResult = await runTool(
      host,
      'mnemora_memory',
      {
        action: 'submit_observation',
        content: 'ordinary note',
        evidence_ref: `ref-${fakeKey}`,
      },
      ctx,
    );
    expect(refResult.isError).toBe(true);
    expect(resultText(refResult)).toContain('secret');
    expect(resultText(contentResult)).not.toContain(fakeKey);
    expect(client.calls).toEqual([]);
    expect(ctx.ui.notifications).toEqual([]);
  });

  it('rejects missing, oversized and invalid enum inputs without client calls', async () => {
    const { host, client, ctx } = setupTools();
    const cases: unknown[] = [
      { action: 'submit_observation', evidence_ref: 'src/app.py' },
      { action: 'submit_observation', content: 'note' },
      { action: 'submit_observation', content: '   ', evidence_ref: 'src/app.py' },
      { action: 'submit_observation', content: 'x'.repeat(2001), evidence_ref: 'src/app.py' },
      { action: 'submit_observation', content: 'note', evidence_ref: 'r'.repeat(257) },
      {
        action: 'submit_observation',
        content: 'note',
        evidence_ref: 'src/app.py',
        confidence: 'VERIFIED',
      },
      {
        action: 'submit_observation',
        content: 'note',
        evidence_ref: 'src/app.py',
        memory_type: 'BOGUS',
      },
    ];
    for (const params of cases) {
      const result = await runTool(host, 'mnemora_memory', params, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
    }
    expect(client.calls).toEqual([]);
  });
});

describe('mnemora_memory get validation', () => {
  it('rejects ids longer than 128 chars, unsafe patterns and missing ids', async () => {
    const { host, client, ctx } = setupTools();
    const cases: unknown[] = [
      { action: 'get' },
      { action: 'get', id: '../escape' },
      { action: 'get', id: 'a'.repeat(129) },
      { action: 'get', id: '.hidden' },
      { action: 'get', id: 'mem-1', query: 'extra' },
    ];
    for (const params of cases) {
      const result = await runTool(host, 'mnemora_memory', params, ctx);
      expect(result.isError).toBe(true);
    }
    expect(client.calls).toEqual([]);
  });
});
