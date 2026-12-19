import { describe, expect, it } from 'vitest';
import { resultText, runTool, setupTools } from './support/tool-fixtures';
import { FakePending } from './support/fake-pending';
import { sampleAdvisorEvaluate, sampleTimestamp, sampleVerdictList } from './samples';

describe('mnemora_advisor evaluate', () => {
  it('maps question, alternatives and impact, notifies once and refreshes pending', async () => {
    const pending = new FakePending();
    const { host, client, ctx } = setupTools({
      pending,
      configure: (fake) => {
        fake.handlers.advisorEvaluate = async () => ({
          ok: true,
          value: {
            ...sampleAdvisorEvaluate,
            dictamen: { ...sampleAdvisorEvaluate.dictamen, recommendation: 'prefer option A' },
          },
        });
      },
    });

    const result = await runTool(
      host,
      'mnemora_advisor',
      {
        action: 'evaluate',
        question: 'Which option should we take?',
        alternatives: [{ title: 'Option A', description: 'first option' }, { title: 'Option B' }],
        impact: 'HIGH',
      },
      ctx,
    );

    const sent = client.callsOf('advisorEvaluate')[0]?.[0];
    expect(sent).toEqual({
      project_id: 'proj',
      question: 'Which option should we take?',
      alternatives: [
        { id: 'alt-1', title: 'Option A', description: 'first option' },
        { id: 'alt-2', title: 'Option B', description: '' },
      ],
      impact: 'HIGH',
    });
    expect(resultText(result)).toContain(
      'verdict: ver-1 (status PROPOSED, intervention OBSERVATION)',
    );
    expect(resultText(result)).toContain('recommendation: prefer option A');
    expect(result.details).toEqual({
      action: 'evaluate',
      verdict_id: 'ver-1',
      status: 'PROPOSED',
      intervention_level: 'OBSERVATION',
    });
    expect(ctx.ui.notifications).toEqual([
      { message: 'advisor verdict created: ver-1 (HIGH, OBSERVATION)', level: 'info' },
    ]);
    expect(pending.refreshCalls).toBe(1);
    expect(pending.forceRefreshCalls).toBe(1);
  });
});

describe('mnemora_advisor verdicts', () => {
  it('defaults to PROPOSED and limit 5 and formats pending verdicts', async () => {
    const baseVerdict = sampleVerdictList.results[0];
    if (baseVerdict === undefined) throw new Error('sample verdict missing');
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.advisorListVerdicts = async () => ({
          ok: true,
          value: {
            ...sampleVerdictList,
            status: 'PROPOSED',
            results: [
              {
                ...baseVerdict,
                dictamen: { ...baseVerdict.dictamen, recommendation: 'keep it' },
              },
            ],
          },
        });
      },
    });

    const result = await runTool(host, 'mnemora_advisor', { action: 'verdicts' }, ctx);

    expect(client.callsOf('advisorListVerdicts')).toEqual([['PROPOSED', 5]]);
    expect(resultText(result)).toContain('verdicts (PROPOSED): 1 shown of 1');
    expect(resultText(result)).toContain(`- ver-1 [LOW/OBSERVATION] ${sampleTimestamp}: keep it`);
    expect(result.details).toEqual({
      action: 'verdicts',
      status: 'PROPOSED',
      count: 1,
      total: 1,
      verdict_ids: ['ver-1'],
    });
  });

  it('accepts an explicit status filter and limit', async () => {
    const { host, client, ctx } = setupTools({
      configure: (fake) => {
        fake.handlers.advisorListVerdicts = async () => ({
          ok: true,
          value: { ...sampleVerdictList, results: [] },
        });
      },
    });
    const result = await runTool(
      host,
      'mnemora_advisor',
      { action: 'verdicts', status: 'ACCEPTED', limit: 10 },
      ctx,
    );
    expect(client.callsOf('advisorListVerdicts')).toEqual([['ACCEPTED', 10]]);
    expect(resultText(result)).toContain('no verdicts');
  });
});

describe('mnemora_advisor validation and decision boundary', () => {
  it('rejects invalid question, alternatives, enums and the human-only decide action', async () => {
    const { host, client, ctx } = setupTools();
    const cases: unknown[] = [
      { action: 'evaluate' },
      { action: 'evaluate', question: 'q'.repeat(4001) },
      { action: 'evaluate', question: 'q', impact: 'EXTREME' },
      {
        action: 'evaluate',
        question: 'q',
        alternatives: Array.from({ length: 11 }, (_, i) => ({ title: `t${i}` })),
      },
      { action: 'evaluate', question: 'q', alternatives: [{ title: 't'.repeat(201) }] },
      {
        action: 'evaluate',
        question: 'q',
        alternatives: [{ title: 'ot', description: 'd'.repeat(2001) }],
      },
      { action: 'evaluate', question: 'q', alternatives: [{ title: 'ot', id: 'x' }] },
      { action: 'verdicts', status: 'BOGUS' },
      { action: 'verdicts', limit: 21 },
      { action: 'decide', id: 'ver-1', outcome: 'accept' },
    ];
    for (const params of cases) {
      const result = await runTool(host, 'mnemora_advisor', params, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
    }
    expect(client.calls).toEqual([]);
  });

  it('refuses secret-looking question, alternative title and description without client calls', async () => {
    const { host, client, ctx } = setupTools();
    // Built at runtime so no realistic credential literal lives in the suite.
    const fakeKey = ['sk', '-', 'A1b2C3d4E5f6G7h8I9j0'].join('');
    const cases: unknown[] = [
      { action: 'evaluate', question: `should we use ${fakeKey}` },
      {
        action: 'evaluate',
        question: 'safe question',
        alternatives: [{ title: `credential ${fakeKey}` }],
      },
      {
        action: 'evaluate',
        question: 'safe question',
        alternatives: [{ title: 'safe title', description: `value ${fakeKey}` }],
      },
    ];
    for (const params of cases) {
      const result = await runTool(host, 'mnemora_advisor', params, ctx);
      expect(result.isError).toBe(true);
      expect(resultText(result)).toContain('invalid input');
      expect(resultText(result)).toContain('secret');
      expect(resultText(result)).not.toContain(fakeKey);
    }
    expect(client.calls).toEqual([]);
  });
});
