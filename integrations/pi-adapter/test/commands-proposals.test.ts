import { describe, expect, it } from 'vitest';
import { notifiedText, runCommand, setupCommands } from './support/command-fixtures';
import { sampleTimestamp } from './samples';

const ESCAPE = '\u001b[31mred\u001b[0m\x07';

function sampleProposal(overrides: Record<string, unknown> = {}) {
  return {
    id: 'prop-1',
    tenant_id: 'default',
    project_id: 'proj',
    origin: 'agent',
    status: 'PENDING',
    tier: 3,
    summary: `update database fact ${ESCAPE}`,
    operations: [
      {
        op: 'supersede',
        memory_id: 'mem-old',
        version_id: 'v1',
        content: `use postgresql ${ESCAPE}`,
        kind: 'decision',
        topic_key: 'database',
        since: '2026-03-01T00:00:00Z',
        reason: 'migration decided',
      },
      { op: 'create', content: 'never use mongodb', kind: 'constraint' },
    ],
    base_versions: { 'mem-old': 'v1' },
    operations_digest: 'a'.repeat(64),
    created_at: sampleTimestamp,
    decided_at: null,
    decided_by: null,
    ...overrides,
  };
}

function sampleDecision(status: string, changed: string[] = ['mem-old', 'mem-new']) {
  return {
    proposal: sampleProposal({
      status,
      decided_at: sampleTimestamp,
      decided_by: 'human',
    }),
    changed_memory_ids: changed,
    stale_memory_id: null,
  };
}

describe('/mnemora:review', () => {
  it('shows sanitized evidence excerpts in pending proposals', async () => {
    const excerpt = `quote win\r\nline safe\rEVIL ${ESCAPE} sk-abcdefghijklmnopqrstuvwx`;
    const pemExcerpt = '-----BEGIN PRIVATE KEY-----\nMIIBfake\n-----END PRIVATE KEY-----';
    const proposal = sampleProposal({
      operations: [
        { op: 'create', content: 'fact from evidence', kind: 'fact', excerpt },
        {
          op: 'reinforce',
          memory_id: 'mem-1',
          version_id: 'v1',
          reason: 'more',
          excerpt: 'second excerpt',
        },
        { op: 'create', content: 'fact from pem evidence', kind: 'fact', excerpt: pemExcerpt },
      ],
    });
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.listProposals = async () => ({ ok: true, value: { proposals: [proposal] } });
      },
    });

    await runCommand(host, 'mnemora:review', '', ctx);

    const text = notifiedText(ctx);
    expect(text).toContain('excerpt: quote win line safe?EVIL red? [REDACTED]');
    expect(text).toContain('excerpt: second excerpt');
    expect(text).toContain('(excerpt: [REDACTED])');
    expect(text).not.toContain('BEGIN PRIVATE KEY');
    expect(text).not.toContain('MIIBfake');
    expect(text).not.toContain('sk-abcdefghijklmnopqrstuvwx');
    expect(text).not.toContain('\r');
    expect(text).not.toContain('\u001b');
  });

  it('redacts credentials in summary, content and reason while leaving ordinary content intact', async () => {
    const secret = 'sk-abcdefghijklmnopqrstuvwx';
    const ordinaryId = '123e4567-e89b-12d3-a456-426614174000';
    const ordinaryLongWord = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
    const ordinaryProse = 'The service retries 3 times over 12 minutes and uses 2 workers.';
    const proposal = sampleProposal({
      summary: `update database ${secret}`,
      operations: [
        {
          op: 'supersede',
          memory_id: 'mem-old',
          version_id: 'v1',
          content: `keep ${ordinaryId} ${ordinaryLongWord} ${ordinaryProse}`,
          kind: 'decision',
          reason: `migration decided password: hunter2hunter2 for ${secret}`,
        },
      ],
    });
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.listProposals = async () => ({ ok: true, value: { proposals: [proposal] } });
      },
    });

    await runCommand(host, 'mnemora:review', '', ctx);

    const text = notifiedText(ctx);
    expect(text).toContain('[REDACTED]');
    expect(text).not.toContain(secret);
    expect(text).not.toContain('hunter2hunter2');
    expect(text).toContain(ordinaryId);
    expect(text).toContain(ordinaryLongWord);
    expect(text).toContain(ordinaryProse);
  });

  it('lists pending proposals with sanitized summary, origin and operations', async () => {
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.listProposals = async () => ({
          ok: true,
          value: { proposals: [sampleProposal(), sampleProposal({ id: 'prop-2' })] },
        });
      },
    });

    await runCommand(host, 'mnemora:review', '', ctx);

    expect(client.callsOf('listProposals')).toEqual([['PENDING']]);
    const text = notifiedText(ctx);
    expect(text).toContain('pending proposals (2 total):');
    expect(text).toContain('- prop-1 [agent] PENDING tier=3');
    expect(text).toContain('update database fact red');
    expect(text).toContain('supersede mem-old: use postgresql red');
    expect(text).toContain('create: never use mongodb');
    expect(text).not.toContain('\u001b');
    expect(text).not.toContain('\x07');
  });

  it('shows the proposal tier and the Tier 2 automation statuses', async () => {
    const proposals = [
      sampleProposal({ id: 'prop-auto', status: 'AUTO_APPLIED', tier: 2 }),
      sampleProposal({ id: 'prop-vetoed', status: 'VETOED', tier: 3 }),
      sampleProposal({ id: 'prop-reverted', status: 'REVERTED', tier: 2 }),
    ];
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.listProposals = async () => ({ ok: true, value: { proposals } });
      },
    });

    await runCommand(host, 'mnemora:review', '', ctx);

    const text = notifiedText(ctx);
    expect(text).toContain('- prop-auto [agent] AUTO_APPLIED tier=2');
    expect(text).toContain('- prop-vetoed [agent] VETOED tier=3');
    expect(text).toContain('- prop-reverted [agent] REVERTED tier=2');
  });

  it('reports empty, unavailable, disabled and throwing outcomes', async () => {
    const empty = setupCommands({
      configure: (fake) => {
        fake.handlers.listProposals = async () => ({ ok: true, value: { proposals: [] } });
      },
    });
    await runCommand(empty.host, 'mnemora:review', '', empty.ctx);
    expect(notifiedText(empty.ctx)).toContain('no pending proposals');

    const unavailable = setupCommands();
    await runCommand(unavailable.host, 'mnemora:review', '', unavailable.ctx);
    expect(notifiedText(unavailable.ctx)).toContain('failed: unavailable');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:review', '', disabled.ctx);
    expect(disabled.client.calls).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:review', '', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('failed: unexpected');
  });
});

describe('/mnemora:apply', () => {
  it('requires UI, validates the id and never confirms or calls the client on bad input', async () => {
    const noUi = setupCommands({ context: { hasUI: false } });
    await runCommand(noUi.host, 'mnemora:apply', 'prop-1', noUi.ctx);
    expect(noUi.ctx.ui.confirms).toEqual([]);
    expect(noUi.client.calls).toEqual([]);
    expect(notifiedText(noUi.ctx)).toContain('cancelled');

    const invalid = setupCommands();
    for (const args of ['', '   ', '../bad', '.hidden', `${'a'.repeat(129)}`, 'prop-1 extra']) {
      await runCommand(invalid.host, 'mnemora:apply', args, invalid.ctx);
    }
    expect(invalid.ctx.ui.confirms).toEqual([]);
    expect(invalid.client.calls).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain('usage: /mnemora:apply');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:apply', 'prop-1', disabled.ctx);
    expect(disabled.ctx.ui.confirms).toEqual([]);
    expect(disabled.client.calls).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');
  });

  it('fetches the proposal, confirms with sanitized field summary and applies once', async () => {
    const { host, client, pending, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: sampleProposal() });
        fake.handlers.applyProposal = async () => ({ ok: true, value: sampleDecision('APPLIED') });
      },
    });

    await runCommand(host, 'mnemora:apply', 'prop-1', ctx);

    expect(client.callsOf('getProposal')).toEqual([['prop-1']]);
    expect(ctx.ui.confirms).toHaveLength(1);
    const confirm = ctx.ui.confirms[0];
    expect(confirm?.message).toContain('Proposal: prop-1');
    expect(confirm?.message).toContain('Action: APPLY');
    expect(confirm?.message).toContain('update database fact red');
    expect(confirm?.message).toContain('supersede, create');
    expect(confirm?.message).not.toContain('\u001b');
    expect(confirm?.message).not.toContain('\x07');

    const applyCalls = client.callsOf('applyProposal');
    expect(applyCalls).toHaveLength(1);
    expect(applyCalls[0]?.[0]).toBe('prop-1');
    expect(applyCalls[0]?.[1]).toBe('human');
    const key = applyCalls[0]?.[2];
    expect(typeof key).toBe('string');
    expect(String(key).length).toBeGreaterThan(0);
    expect(pending.forceRefreshCalls).toBe(1);
    expect(notifiedText(ctx)).toContain('proposal prop-1: APPLIED');
    expect(notifiedText(ctx)).toContain('2 changed');
  });

  it('shows the short digest and a one-line summary and sends the shown digest', async () => {
    const digest = '0123456789abcdef'.repeat(4);
    const proposal = sampleProposal({ operations_digest: digest });
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: proposal });
        fake.handlers.applyProposal = async () => ({ ok: true, value: sampleDecision('APPLIED') });
      },
    });

    await runCommand(host, 'mnemora:apply', 'prop-1', ctx);

    const message = ctx.ui.confirms[0]?.message ?? '';
    expect(message).toContain('Digest: 0123456789ab');
    expect(message).not.toContain(digest);
    expect(message).toContain(
      'One line: 2 operations: supersede, create · update database fact red',
    );
    expect(message).toContain('Action: APPLY');
    expect(client.callsOf('applyProposal')[0]?.[3]).toBe(digest);
  });

  it('reports a missing digest and still sends the apply without it', async () => {
    const proposal = sampleProposal();
    delete (proposal as { operations_digest?: string }).operations_digest;
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: proposal });
        fake.handlers.applyProposal = async () => ({ ok: true, value: sampleDecision('APPLIED') });
      },
    });

    await runCommand(host, 'mnemora:apply', 'prop-1', ctx);

    expect(ctx.ui.confirms[0]?.message).toContain('Digest: unavailable');
    expect(client.callsOf('applyProposal')[0]?.[3]).toBeUndefined();
  });

  it('keeps the digest and one-line summary within the declared display budget', async () => {
    // S8: the short digest is 12 characters and the one-line summary clips the
    // proposal summary to 120 characters; neither enters the model context.
    const digest = 'e'.repeat(64);
    const proposal = sampleProposal({
      operations_digest: digest,
      summary: `bounded ${'S'.repeat(4000)}`,
    });
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: proposal });
        fake.handlers.applyProposal = async () => ({ ok: true, value: sampleDecision('APPLIED') });
      },
    });

    await runCommand(host, 'mnemora:apply', 'prop-1', ctx);

    const message = ctx.ui.confirms[0]?.message ?? '';
    const digestLine = message.split('\n').find((line) => line.startsWith('Digest: '));
    expect(digestLine).toBe(`Digest: ${'e'.repeat(12)}`);
    const oneLine = message.split('\n').find((line) => line.startsWith('One line: '));
    const prefix = 'One line: 2 operations: supersede, create · ';
    expect(oneLine?.startsWith(prefix)).toBe(true);
    expect((oneLine ?? '').length - prefix.length).toBeLessThanOrEqual(120);
  });

  it('keeps the reject confirmation free of the apply digest', async () => {
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: sampleProposal() });
        fake.handlers.rejectProposal = async () => ({
          ok: true,
          value: sampleDecision('REJECTED'),
        });
      },
    });

    await runCommand(host, 'mnemora:reject', 'prop-1', ctx);

    const message = ctx.ui.confirms[0]?.message ?? '';
    expect(message).toContain('Action: REJECT');
    expect(message).not.toContain('Digest:');
    expect(message).not.toContain('One line:');
  });

  it('shows sanitized evidence excerpts in the confirmation', async () => {
    const proposal = sampleProposal({
      operations: [
        {
          op: 'create',
          content: 'fact with evidence',
          kind: 'fact',
          excerpt: `win\r\nline safe\rEVIL ${ESCAPE} sk-abcdefghijklmnopqrstuvwx`,
        },
      ],
    });
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: proposal });
        fake.handlers.applyProposal = async () => ({ ok: true, value: sampleDecision('APPLIED') });
      },
    });

    await runCommand(host, 'mnemora:apply', 'prop-1', ctx);

    const message = ctx.ui.confirms[0]?.message ?? '';
    expect(message).toContain('excerpt=win line safe?EVIL red? [REDACTED]');
    expect(message).not.toContain('sk-abcdefghijklmnopqrstuvwx');
    expect(message).not.toContain('\r');
    expect(message).not.toContain('\u001b');
  });

  it('redacts summary, content and reason in the confirmation without touching ordinary content', async () => {
    const secret = 'sk-abcdefghijklmnopqrstuvwx';
    const ordinaryProse = 'The service retries 3 times over 12 minutes and uses 2 workers.';
    const proposal = sampleProposal({
      summary: `review ${secret}`,
      operations: [
        {
          op: 'create',
          content: `keep ${ordinaryProse}`,
          kind: 'fact',
          reason: 'token=supersecretvalue',
        },
      ],
    });
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: proposal });
        fake.handlers.applyProposal = async () => ({ ok: true, value: sampleDecision('APPLIED') });
      },
    });

    await runCommand(host, 'mnemora:apply', 'prop-1', ctx);

    const message = ctx.ui.confirms[0]?.message ?? '';
    expect(message).toContain('Summary: review [REDACTED]');
    expect(message).toContain('reason=[REDACTED]');
    expect(message).toContain(`content=keep ${ordinaryProse}`);
    expect(message).not.toContain(secret);
    expect(message).not.toContain('supersecretvalue');
  });

  it('shows every effect-bearing operation field sanitized in the confirmation', async () => {
    const proposal = sampleProposal({
      operations: [
        {
          op: 'merge',
          memory_id: 'mem-target',
          version_id: 'v2',
          content: `merged content ${ESCAPE}`,
          kind: 'decision',
          topic_key: `database ${ESCAPE}`,
          applies_to: ['src/**', `api${ESCAPE}`],
          since: '2026-03-01T00:00:00Z',
          reason: 'consolidate',
          evidence_refs: ['ev-1'],
          sources: [
            { memory_id: 'mem-src-1', version_id: 'v1' },
            { memory_id: 'mem-src-2', version_id: 'v2' },
          ],
        },
      ],
    });
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: proposal });
        fake.handlers.applyProposal = async () => ({ ok: true, value: sampleDecision('APPLIED') });
      },
    });

    await runCommand(host, 'mnemora:apply', 'prop-1', ctx);

    const message = ctx.ui.confirms[0]?.message ?? '';
    expect(message).toContain(`content=merged content red?`);
    expect(message).toContain('kind=decision');
    expect(message).toContain('topic_key=database red?');
    expect(message).toContain('applies_to=[src/**, apired?]');
    expect(message).toContain('since=2026-03-01T00:00:00Z');
    expect(message).toContain('evidence_refs=[ev-1]');
    expect(message).toContain('sources=[mem-src-1@v1, mem-src-2@v2]');
    expect(message).not.toContain('\u001b');
    expect(message).not.toContain('\x07');
  });

  it('reports unshown operations explicitly instead of dropping them silently', async () => {
    const operations = Array.from({ length: 25 }, (_, index) => ({
      op: 'create',
      memory_id: `mem-${index}`,
    }));
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({
          ok: true,
          value: sampleProposal({ operations }),
        });
      },
    });
    ctx.ui.answer = false;

    await runCommand(host, 'mnemora:apply', 'prop-1', ctx);

    const message = ctx.ui.confirms[0]?.message ?? '';
    expect(message).toContain('+5 more operations');
  });

  it('sends nothing when confirmation is denied or the proposal is not pending', async () => {
    const denied = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: sampleProposal() });
      },
    });
    denied.ctx.ui.answer = false;
    await runCommand(denied.host, 'mnemora:apply', 'prop-1', denied.ctx);
    expect(denied.ctx.ui.confirms).toHaveLength(1);
    expect(denied.client.callsOf('applyProposal')).toEqual([]);
    expect(denied.pending.forceRefreshCalls).toBe(0);
    expect(notifiedText(denied.ctx)).toContain('cancelled');

    const applied = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({
          ok: true,
          value: sampleProposal({ status: 'APPLIED' }),
        });
      },
    });
    await runCommand(applied.host, 'mnemora:apply', 'prop-1', applied.ctx);
    expect(applied.ctx.ui.confirms).toEqual([]);
    expect(applied.client.callsOf('applyProposal')).toEqual([]);
    expect(notifiedText(applied.ctx)).toContain('not pending');
  });

  it('reports fetch errors, conflict, unexpected rejection and refreshes after a decision', async () => {
    const missing = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({
          ok: false,
          error: { kind: 'not_found', message: 'not found', status: 404, retryAfterMs: null },
        });
      },
    });
    await runCommand(missing.host, 'mnemora:apply', 'prop-1', missing.ctx);
    expect(missing.ctx.ui.confirms).toEqual([]);
    expect(missing.client.callsOf('applyProposal')).toEqual([]);
    expect(notifiedText(missing.ctx)).toContain('failed: not_found');

    const conflict = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: sampleProposal() });
        fake.handlers.applyProposal = async () => ({
          ok: false,
          error: { kind: 'conflict', message: 'conflict', status: 409, retryAfterMs: null },
        });
      },
    });
    await runCommand(conflict.host, 'mnemora:apply', 'prop-1', conflict.ctx);
    expect(notifiedText(conflict.ctx)).toContain('stale or already decided');
    expect(conflict.pending.forceRefreshCalls).toBe(1);

    const throwing = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => {
          throw new Error('exploded');
        };
      },
    });
    await expect(
      runCommand(throwing.host, 'mnemora:apply', 'prop-1', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('failed: unexpected');
  });
});

describe('/mnemora:reject', () => {
  it('validates id and reason before any network call', async () => {
    const invalid = setupCommands();
    for (const args of ['', '   ']) {
      await runCommand(invalid.host, 'mnemora:reject', args, invalid.ctx);
    }
    await runCommand(invalid.host, 'mnemora:reject', '../bad reason', invalid.ctx);
    expect(invalid.ctx.ui.confirms).toEqual([]);
    expect(invalid.client.calls).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain('usage: /mnemora:reject');

    const longReason = setupCommands();
    await runCommand(
      longReason.host,
      'mnemora:reject',
      `prop-1 ${'r'.repeat(1001)}`,
      longReason.ctx,
    );
    expect(longReason.client.calls).toEqual([]);
    expect(notifiedText(longReason.ctx)).toContain('at most 1000 characters');

    const noUi = setupCommands({ context: { hasUI: false } });
    await runCommand(noUi.host, 'mnemora:reject', 'prop-1 no', noUi.ctx);
    expect(noUi.client.calls).toEqual([]);
    expect(noUi.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(noUi.ctx)).toContain('cancelled');
  });

  it('confirms with the proposal summary and rejects with the optional reason', async () => {
    const { host, client, pending, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: sampleProposal() });
        fake.handlers.rejectProposal = async () => ({
          ok: true,
          value: sampleDecision('REJECTED', []),
        });
      },
    });

    await runCommand(host, 'mnemora:reject', 'prop-1 not enough evidence', ctx);

    expect(client.callsOf('getProposal')).toEqual([['prop-1']]);
    expect(ctx.ui.confirms).toHaveLength(1);
    expect(ctx.ui.confirms[0]?.message).toContain('Action: REJECT');
    expect(ctx.ui.confirms[0]?.message).toContain('Reason: not enough evidence');
    expect(ctx.ui.confirms[0]?.message).not.toContain('\u001b');
    const rejectCalls = client.callsOf('rejectProposal');
    expect(rejectCalls).toHaveLength(1);
    expect(rejectCalls[0]?.[0]).toBe('prop-1');
    expect(rejectCalls[0]?.[1]).toBe('human');
    expect(rejectCalls[0]?.[3]).toBe('not enough evidence');
    expect(pending.forceRefreshCalls).toBe(1);
    expect(notifiedText(ctx)).toContain('proposal prop-1: REJECTED');
  });

  it('redacts summary and reason in the reject confirmation', async () => {
    const secret = 'sk-abcdefghijklmnopqrstuvwx';
    const proposal = sampleProposal({ summary: `cleanup ${secret}` });
    const { host, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: proposal });
        fake.handlers.rejectProposal = async () => ({
          ok: true,
          value: sampleDecision('REJECTED', []),
        });
      },
    });

    await runCommand(host, 'mnemora:reject', `prop-1 not needed ${secret}`, ctx);

    const message = ctx.ui.confirms[0]?.message ?? '';
    expect(message).toContain('Summary: cleanup [REDACTED]');
    expect(message).toContain('Reason: not needed [REDACTED]');
    expect(message).not.toContain(secret);
  });

  it('cancels on denial, reports conflict and never throws unexpectedly', async () => {
    const denied = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: sampleProposal() });
      },
    });
    denied.ctx.ui.answer = false;
    await runCommand(denied.host, 'mnemora:reject', 'prop-1 because', denied.ctx);
    expect(denied.client.callsOf('rejectProposal')).toEqual([]);
    expect(notifiedText(denied.ctx)).toContain('cancelled');

    const conflict = setupCommands({
      configure: (fake) => {
        fake.handlers.getProposal = async () => ({ ok: true, value: sampleProposal() });
        fake.handlers.rejectProposal = async () => ({
          ok: false,
          error: { kind: 'conflict', message: 'conflict', status: 409, retryAfterMs: null },
        });
      },
    });
    await runCommand(conflict.host, 'mnemora:reject', 'prop-1 because', conflict.ctx);
    expect(notifiedText(conflict.ctx)).toContain('not rejected');
    expect(conflict.pending.forceRefreshCalls).toBe(1);

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:reject', 'prop-1 because', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('failed: unexpected');
  });
});

describe('/mnemora:history', () => {
  const historyEntry = {
    memory_id: 'mem-1',
    tenant_id: 'default',
    project_id: 'proj',
    kind: 'decision',
    topic_key: 'database',
    state: 'ACTIVE',
    content: `use postgresql ${ESCAPE}`,
    valid_from: '2026-03-01T00:00:00Z',
    valid_to: null,
    superseded_by: null,
    applies_to: ['*'],
    suggested_kind: null,
  };

  it('prints the ordered topic chain with lifecycle fields and sanitized content', async () => {
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.memoryHistory = async () => ({
          ok: true,
          value: {
            entries: [
              historyEntry,
              {
                ...historyEntry,
                memory_id: 'mem-2',
                valid_from: null,
                valid_to: '2026-03-01T00:00:00Z',
                superseded_by: 'mem-3',
                content: null,
                applies_to: null,
                suggested_kind: 'fact',
              },
            ],
          },
        });
      },
    });

    await runCommand(host, 'mnemora:history', 'database', ctx);

    expect(client.callsOf('memoryHistory')).toEqual([['database']]);
    const text = notifiedText(ctx);
    expect(text).toContain('history for topic "database" (2 entries):');
    expect(text).toContain('- mem-1 [decision/ACTIVE]');
    expect(text).toContain('2026-03-01T00:00:00Z -> current');
    expect(text).toContain('use postgresql red');
    expect(text).toContain('applies_to: *');
    expect(text).toContain('- mem-2 [decision/ACTIVE]');
    expect(text).toContain('start -> 2026-03-01T00:00:00Z');
    expect(text).toContain('superseded_by=mem-3');
    expect(text).toContain('suggested_kind=fact');
    expect(text).toContain('(no content)');
    expect(text).not.toContain('\u001b');
    expect(text).not.toContain('\x07');
  });

  it('validates the topic and reports empty, disabled, errors and rejections', async () => {
    const invalid = setupCommands();
    for (const args of ['', '   ', 't'.repeat(201), 'sk-abcdefghijklmnopqrstuvwx']) {
      await runCommand(invalid.host, 'mnemora:history', args, invalid.ctx);
    }
    expect(invalid.client.calls).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain('usage: /mnemora:history');

    const empty = setupCommands({
      configure: (fake) => {
        fake.handlers.memoryHistory = async () => ({ ok: true, value: { entries: [] } });
      },
    });
    await runCommand(empty.host, 'mnemora:history', 'database', empty.ctx);
    expect(notifiedText(empty.ctx)).toContain('no history for topic "database"');

    const unavailable = setupCommands();
    await runCommand(unavailable.host, 'mnemora:history', 'database', unavailable.ctx);
    expect(notifiedText(unavailable.ctx)).toContain('failed: unavailable');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:history', 'database', disabled.ctx);
    expect(disabled.client.calls).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:history', 'database', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('failed: unexpected');
  });
});

describe('/mnemora:delete-origin', () => {
  const originResponse = {
    session_id: 'sess-1',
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

  it('validates arguments, UI and enabled state before any client call', async () => {
    const invalid = setupCommands();
    for (const args of [
      '',
      '   ',
      'sess-1',
      '../bad reason',
      'sk-abcdefghijklmnopqrstuvwx reason',
    ]) {
      await runCommand(invalid.host, 'mnemora:delete-origin', args, invalid.ctx);
    }
    expect(invalid.client.calls).toEqual([]);
    expect(invalid.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain(
      'usage: /mnemora:delete-origin <session-id> <reason...>',
    );

    const longReason = setupCommands();
    await runCommand(
      longReason.host,
      'mnemora:delete-origin',
      `sess-1 ${'r'.repeat(1001)}`,
      longReason.ctx,
    );
    expect(longReason.client.calls).toEqual([]);
    expect(notifiedText(longReason.ctx)).toContain('at most 1000 characters');

    const noUi = setupCommands({ context: { hasUI: false } });
    await runCommand(noUi.host, 'mnemora:delete-origin', 'sess-1 cleanup', noUi.ctx);
    expect(noUi.client.calls).toEqual([]);
    expect(noUi.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(noUi.ctx)).toContain('cancelled');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:delete-origin', 'sess-1 cleanup', disabled.ctx);
    expect(disabled.client.calls).toEqual([]);
    expect(disabled.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');
  });

  it('confirms with sanitized effect fields and deletes by origin once', async () => {
    const { host, client, pending, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.deleteMemoryOrigin = async () => ({ ok: true, value: originResponse });
      },
    });

    await runCommand(host, 'mnemora:delete-origin', `sess-1 cleanup ${ESCAPE}`, ctx);

    expect(ctx.ui.confirms).toHaveLength(1);
    const confirm = ctx.ui.confirms[0];
    expect(confirm?.title).toBe('Confirm delete by origin');
    expect(confirm?.message).toContain('Session: sess-1');
    expect(confirm?.message).toContain('Reason: cleanup red?');
    expect(confirm?.message).toContain('Action: DELETE ORIGIN');
    expect(confirm?.message).not.toContain('\u001b');
    expect(confirm?.message).not.toContain('\x07');

    const calls = client.callsOf('deleteMemoryOrigin');
    expect(calls).toHaveLength(1);
    expect(calls[0]?.[0]).toBe('sess-1');
    expect(calls[0]?.[1]).toBe('human');
    expect(typeof calls[0]?.[2]).toBe('string');
    expect(String(calls[0]?.[2]).length).toBeGreaterThan(0);
    const confirmedReason = confirm?.message
      .split('\n')
      .find((line) => line.startsWith('Reason: '))
      ?.slice('Reason: '.length);
    expect(confirmedReason).toBe('cleanup red?');
    expect(calls[0]?.[3]).toBe(confirmedReason);
    expect(pending.forceRefreshCalls).toBe(1);
    const text = notifiedText(ctx);
    expect(text).toContain('origin sess-1: 1 deleted, 1 kept');
    expect(text).toContain('2 evidence removed');
    expect(text).toContain('audit-1');
  });

  it('refuses reasons over the displayed limit or with credential-like text before any call', async () => {
    const overLimit = setupCommands();
    await runCommand(
      overLimit.host,
      'mnemora:delete-origin',
      `sess-1 ${'r'.repeat(201)}`,
      overLimit.ctx,
    );
    expect(overLimit.ctx.ui.confirms).toEqual([]);
    expect(overLimit.client.calls).toEqual([]);
    expect(notifiedText(overLimit.ctx)).toContain('reason must be at most 200 characters');

    const credential = setupCommands();
    const secretReason = 'cleanup sk-abcdefghijklmnopqrstuvwx';
    await runCommand(
      credential.host,
      'mnemora:delete-origin',
      `sess-1 ${secretReason}`,
      credential.ctx,
    );
    expect(credential.ctx.ui.confirms).toEqual([]);
    expect(credential.client.calls).toEqual([]);
    expect(notifiedText(credential.ctx)).toContain('reason must not contain credential-like text');
    expect(notifiedText(credential.ctx)).not.toContain('sk-abcdefghijklmnopqrstuvwx');
  });

  it('documents the reason rules in the command help', () => {
    const { host } = setupCommands();
    const command = host.commands.find((entry) => entry.name === 'mnemora:delete-origin');
    expect(command?.definition.description).toContain('200 characters');
    expect(command?.definition.description).toContain('credential-like');
  });

  it('cancels on denial, reports client failures and never throws', async () => {
    const denied = setupCommands();
    denied.ctx.ui.answer = false;
    await runCommand(denied.host, 'mnemora:delete-origin', 'sess-1 cleanup', denied.ctx);
    expect(denied.ctx.ui.confirms).toHaveLength(1);
    expect(denied.client.callsOf('deleteMemoryOrigin')).toEqual([]);
    expect(notifiedText(denied.ctx)).toContain('cancelled');

    const unavailable = setupCommands();
    await runCommand(unavailable.host, 'mnemora:delete-origin', 'sess-1 cleanup', unavailable.ctx);
    expect(notifiedText(unavailable.ctx)).toContain('failed: unavailable');

    const forbidden = setupCommands({
      configure: (fake) => {
        fake.handlers.deleteMemoryOrigin = async () => ({
          ok: false,
          error: { kind: 'forbidden', message: 'forbidden', status: 403, retryAfterMs: null },
        });
      },
    });
    await runCommand(forbidden.host, 'mnemora:delete-origin', 'sess-1 cleanup', forbidden.ctx);
    expect(notifiedText(forbidden.ctx)).toContain('failed: forbidden');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:delete-origin', 'sess-1 cleanup', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('failed: unexpected');
  });
});

function sampleDigest() {
  return {
    tenant_id: 'default',
    project_id: 'proj',
    generated_at: sampleTimestamp,
    limit: 20,
    entries: [
      {
        proposal_id: 'prop-auto',
        summary: `reinforce cache fact ${ESCAPE} sk-abcdefghijklmnopqrstuvwx`,
        operations: [
          {
            op: 'reinforce',
            memory_id: 'mem-1',
            version_id: 'v1',
            reason: `more evidence ${ESCAPE}`,
            excerpt: `quote win\r\nline\rEVIL ${ESCAPE}`,
          },
        ],
        evidence_trust: ['USER', 'AGENT'],
        applied_at: '2026-01-01T00:00:00Z',
        window_end: '2026-01-02T00:00:00Z',
        undo_available: true,
      },
    ],
  };
}

function sampleTier2Config(overrides: Record<string, unknown> = {}) {
  return {
    tenant_id: 'default',
    project_id: 'proj',
    enabled: true,
    veto_window_seconds: 3600,
    updated_at: sampleTimestamp,
    updated_by: `human-reviewer ${ESCAPE}`,
    ...overrides,
  };
}

describe('/mnemora:digest', () => {
  it('validates arguments and enabled state before any client call', async () => {
    const invalid = setupCommands();
    await runCommand(invalid.host, 'mnemora:digest', '10', invalid.ctx);
    expect(invalid.client.calls).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain('usage: /mnemora:digest');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:digest', '', disabled.ctx);
    expect(disabled.client.calls).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');
  });

  it('shows sanitized digest entries with trust and undo availability', async () => {
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getTier2Digest = async () => ({ ok: true, value: sampleDigest() });
      },
    });

    await runCommand(host, 'mnemora:digest', '', ctx);

    expect(client.callsOf('getTier2Digest')).toHaveLength(1);
    const text = notifiedText(ctx);
    expect(text).toContain('tier 2 digest (1 entries):');
    expect(text).toContain('- prop-auto [undo available]');
    expect(text).toContain('reinforce cache fact red? [REDACTED]');
    expect(text).toContain('evidence_trust: USER, AGENT');
    expect(text).toContain('excerpt: quote win line?EVIL red?');
    expect(text).not.toContain('sk-abcdefghijklmnopqrstuvwx');
    expect(text).not.toContain('\u001b');
    expect(text).not.toContain('\r');
  });

  it('reports empty, unavailable and throwing outcomes without escaping', async () => {
    const empty = setupCommands({
      configure: (fake) => {
        fake.handlers.getTier2Digest = async () => ({
          ok: true,
          value: { ...sampleDigest(), entries: [] },
        });
      },
    });
    await runCommand(empty.host, 'mnemora:digest', '', empty.ctx);
    expect(notifiedText(empty.ctx)).toContain('no auto-applied tier 2 proposals');

    const unavailable = setupCommands();
    await runCommand(unavailable.host, 'mnemora:digest', '', unavailable.ctx);
    expect(notifiedText(unavailable.ctx)).toContain('mnemora:digest failed: unavailable');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:digest', '', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('mnemora:digest failed: unexpected');
  });
});

describe('/mnemora:undo', () => {
  function sampleUndoDecision() {
    return {
      proposal: sampleProposal({
        id: 'prop-auto',
        status: 'REVERTED',
        tier: 2,
        decided_at: sampleTimestamp,
        decided_by: 'system:tier2',
      }),
      changed_memory_ids: ['mem-1'],
      stale_memory_id: null,
    };
  }

  it('validates id, reason, UI and enabled state before any call', async () => {
    const invalid = setupCommands();
    for (const args of [
      '',
      '   ',
      'prop-auto',
      '../bad reason',
      'sk-abcdefghijklmnopqrstuvwx reason',
    ]) {
      await runCommand(invalid.host, 'mnemora:undo', args, invalid.ctx);
    }
    expect(invalid.client.calls).toEqual([]);
    expect(invalid.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain('usage: /mnemora:undo <proposal-id> <reason...>');

    const longReason = setupCommands();
    await runCommand(
      longReason.host,
      'mnemora:undo',
      `prop-auto ${'r'.repeat(1001)}`,
      longReason.ctx,
    );
    expect(longReason.client.calls).toEqual([]);
    expect(notifiedText(longReason.ctx)).toContain('at most 1000 characters');

    const noUi = setupCommands({ context: { hasUI: false } });
    await runCommand(noUi.host, 'mnemora:undo', 'prop-auto restore', noUi.ctx);
    expect(noUi.client.calls).toEqual([]);
    expect(noUi.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(noUi.ctx)).toContain('cancelled');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    await runCommand(disabled.host, 'mnemora:undo', 'prop-auto restore', disabled.ctx);
    expect(disabled.client.calls).toEqual([]);
    expect(disabled.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');
  });

  it('refuses reasons over the displayed limit or with credential-like text', async () => {
    const overLimit = setupCommands();
    await runCommand(overLimit.host, 'mnemora:undo', `prop-auto ${'r'.repeat(201)}`, overLimit.ctx);
    expect(overLimit.ctx.ui.confirms).toEqual([]);
    expect(overLimit.client.calls).toEqual([]);
    expect(notifiedText(overLimit.ctx)).toContain('reason must be at most 200 characters');

    const credential = setupCommands();
    await runCommand(
      credential.host,
      'mnemora:undo',
      'prop-auto restore sk-abcdefghijklmnopqrstuvwx',
      credential.ctx,
    );
    expect(credential.ctx.ui.confirms).toEqual([]);
    expect(credential.client.calls).toEqual([]);
    expect(notifiedText(credential.ctx)).toContain('reason must not contain credential-like text');
  });

  it('documents the reason rules in the command help', () => {
    const { host } = setupCommands();
    const command = host.commands.find((entry) => entry.name === 'mnemora:undo');
    expect(command?.definition.description).toContain('200 characters');
    expect(command?.definition.description).toContain('credential-like');
  });

  it('confirms with sanitized effect fields and sends undo once, without the human credential', async () => {
    const { host, client, pending, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.undoProposal = async () => ({ ok: true, value: sampleUndoDecision() });
      },
    });

    await runCommand(host, 'mnemora:undo', `prop-auto restore ${ESCAPE}`, ctx);

    expect(ctx.ui.confirms).toHaveLength(1);
    const confirm = ctx.ui.confirms[0];
    expect(confirm?.title).toBe('Confirm undo proposal');
    expect(confirm?.message).toContain('Proposal: prop-auto');
    expect(confirm?.message).toContain('Reason: restore red?');
    expect(confirm?.message).toContain('Action: UNDO');
    expect(confirm?.message).not.toContain('\u001b');
    expect(confirm?.message).not.toContain('\x07');

    const calls = client.callsOf('undoProposal');
    expect(calls).toHaveLength(1);
    expect(calls[0]?.[0]).toBe('prop-auto');
    expect(calls[0]?.[1]).toBe('human');
    expect(typeof calls[0]?.[2]).toBe('string');
    const confirmedReason = confirm?.message
      .split('\n')
      .find((line) => line.startsWith('Reason: '))
      ?.slice('Reason: '.length);
    expect(calls[0]?.[3]).toBe(confirmedReason);
    expect(pending.forceRefreshCalls).toBe(1);
    const text = notifiedText(ctx);
    expect(text).toContain('proposal prop-auto: REVERTED');
    expect(text).toContain('1 changed');
  });

  it('cancels on denial with no call, reports conflict and never throws', async () => {
    const denied = setupCommands();
    denied.ctx.ui.answer = false;
    await runCommand(denied.host, 'mnemora:undo', 'prop-auto restore', denied.ctx);
    expect(denied.ctx.ui.confirms).toHaveLength(1);
    expect(denied.client.calls).toEqual([]);
    expect(notifiedText(denied.ctx)).toContain('cancelled');

    const conflict = setupCommands({
      configure: (fake) => {
        fake.handlers.undoProposal = async () => ({
          ok: false,
          error: { kind: 'conflict', message: 'conflict', status: 409, retryAfterMs: null },
        });
      },
    });
    await runCommand(conflict.host, 'mnemora:undo', 'prop-auto restore', conflict.ctx);
    expect(notifiedText(conflict.ctx)).toContain('not undone');
    expect(conflict.pending.forceRefreshCalls).toBe(1);

    const forbidden = setupCommands({
      configure: (fake) => {
        fake.handlers.undoProposal = async () => ({
          ok: false,
          error: { kind: 'forbidden', message: 'forbidden', status: 403, retryAfterMs: null },
        });
      },
    });
    await runCommand(forbidden.host, 'mnemora:undo', 'prop-auto restore', forbidden.ctx);
    expect(notifiedText(forbidden.ctx)).toContain('mnemora:undo failed: forbidden');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:undo', 'prop-auto restore', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('mnemora:undo prop-auto failed: unexpected');
  });
});

describe('/mnemora:tier2', () => {
  it('validates action, window and UI before any call', async () => {
    const invalid = setupCommands();
    for (const args of [
      '',
      '   ',
      'unknown',
      'show extra',
      'enable 10 extra',
      'enable abc',
      'enable 59',
      'enable 2592001',
    ]) {
      await runCommand(invalid.host, 'mnemora:tier2', args, invalid.ctx);
    }
    expect(invalid.client.calls).toEqual([]);
    expect(invalid.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain(
      'usage: /mnemora:tier2 show|enable|disable [window-seconds]',
    );

    const noUi = setupCommands({ context: { hasUI: false } });
    await runCommand(noUi.host, 'mnemora:tier2', 'enable 3600', noUi.ctx);
    expect(noUi.client.calls).toEqual([]);
    expect(noUi.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(noUi.ctx)).toContain('cancelled');

    const disabled = setupCommands({ env: { MNEMORA_ADAPTER_MODE: 'off' } });
    for (const args of ['show', 'enable 3600']) {
      await runCommand(disabled.host, 'mnemora:tier2', args, disabled.ctx);
    }
    expect(disabled.client.calls).toEqual([]);
    expect(disabled.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(disabled.ctx)).toContain('disabled');
  });

  it('shows the sanitized Tier 2 configuration and reports errors', async () => {
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getTier2Config = async () => ({
          ok: true,
          value: sampleTier2Config(),
        });
      },
    });

    await runCommand(host, 'mnemora:tier2', 'show', ctx);

    expect(client.callsOf('getTier2Config')).toHaveLength(1);
    const text = notifiedText(ctx);
    expect(text).toContain('tier 2 auto-apply: enabled');
    expect(text).toContain('project: proj');
    expect(text).toContain('veto window: 3600 seconds');
    expect(text).toContain('updated by: human-reviewer red?');
    expect(text).not.toContain('\u001b');

    const unavailable = setupCommands();
    await runCommand(unavailable.host, 'mnemora:tier2', 'show', unavailable.ctx);
    expect(notifiedText(unavailable.ctx)).toContain('mnemora:tier2 failed: unavailable');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:tier2', 'show', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('mnemora:tier2 failed: unexpected');
  });

  it('confirms enable with the window and sends the human actor', async () => {
    const { host, client, pending, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.setTier2Config = async () => ({
          ok: true,
          value: sampleTier2Config(),
        });
      },
    });

    await runCommand(host, 'mnemora:tier2', 'enable 3600', ctx);

    expect(ctx.ui.confirms).toHaveLength(1);
    const confirm = ctx.ui.confirms[0];
    expect(confirm?.title).toBe('Confirm enable Tier 2 auto-apply');
    expect(confirm?.message).toContain('Project: proj');
    expect(confirm?.message).toContain('Action: ENABLE TIER 2 AUTO-APPLY');
    expect(confirm?.message).toContain('Veto window: 3600 seconds');
    expect(confirm?.message).not.toContain('\u001b');
    expect(client.callsOf('getTier2Config')).toEqual([]);
    const calls = client.callsOf('setTier2Config');
    expect(calls).toEqual([[true, 3600, 'human']]);
    expect(pending.forceRefreshCalls).toBe(1);
    expect(notifiedText(ctx)).toContain('tier 2 auto-apply for proj: enabled (veto window 3600s)');
  });

  it('preserves the saved window when enable or disable omits it', async () => {
    for (const action of ['enable', 'disable'] as const) {
      const { host, client, pending, ctx } = setupCommands({
        configure: (fake) => {
          fake.handlers.getTier2Config = async () => ({
            ok: true,
            value: sampleTier2Config({ enabled: true, veto_window_seconds: 3600 }),
          });
          fake.handlers.setTier2Config = async () => ({
            ok: true,
            value: sampleTier2Config({ enabled: action === 'enable' }),
          });
        },
      });

      await runCommand(host, 'mnemora:tier2', action, ctx);

      expect(client.callsOf('getTier2Config')).toHaveLength(1);
      expect(ctx.ui.confirms[0]?.title).toBe(
        action === 'enable'
          ? 'Confirm enable Tier 2 auto-apply'
          : 'Confirm disable Tier 2 auto-apply',
      );
      expect(ctx.ui.confirms[0]?.message).toContain('Veto window: 3600 seconds');
      expect(client.callsOf('setTier2Config')).toEqual([[action === 'enable', 3600, 'human']]);
      expect(pending.forceRefreshCalls).toBe(1);
      expect(notifiedText(ctx)).toContain(
        `tier 2 auto-apply for proj: ${action === 'enable' ? 'enabled' : 'disabled'} ` +
          '(veto window 3600s)',
      );
    }
  });

  it('uses the default window reported by GET when disable omits it and no config exists', async () => {
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getTier2Config = async () => ({
          ok: true,
          value: sampleTier2Config({
            enabled: false,
            veto_window_seconds: 86400,
            updated_at: null,
            updated_by: null,
          }),
        });
        fake.handlers.setTier2Config = async () => ({
          ok: true,
          value: sampleTier2Config({ enabled: false, veto_window_seconds: 86400 }),
        });
      },
    });

    await runCommand(host, 'mnemora:tier2', 'disable', ctx);

    expect(client.callsOf('getTier2Config')).toHaveLength(1);
    expect(ctx.ui.confirms[0]?.title).toBe('Confirm disable Tier 2 auto-apply');
    expect(ctx.ui.confirms[0]?.message).toContain('Action: DISABLE TIER 2 AUTO-APPLY');
    expect(ctx.ui.confirms[0]?.message).toContain('Veto window: 86400 seconds');
    expect(client.callsOf('setTier2Config')).toEqual([[false, 86400, 'human']]);
    expect(notifiedText(ctx)).toContain(
      'tier 2 auto-apply for proj: disabled (veto window 86400s)',
    );
  });

  it('refuses to mutate when reading the saved window fails', async () => {
    const forbidden = setupCommands({
      configure: (fake) => {
        fake.handlers.getTier2Config = async () => ({
          ok: false,
          error: { kind: 'forbidden', message: 'forbidden', status: 403, retryAfterMs: null },
        });
      },
    });
    await runCommand(forbidden.host, 'mnemora:tier2', 'enable', forbidden.ctx);
    expect(forbidden.client.callsOf('getTier2Config')).toHaveLength(1);
    expect(forbidden.client.callsOf('setTier2Config')).toEqual([]);
    expect(forbidden.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(forbidden.ctx)).toContain('mnemora:tier2 failed: forbidden');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:tier2', 'disable', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(throwing.client.callsOf('setTier2Config')).toEqual([]);
    expect(throwing.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(throwing.ctx)).toContain('mnemora:tier2 disable failed: unexpected');
  });

  it('cancels after reading the saved window with no PUT', async () => {
    const { host, client, ctx } = setupCommands({
      configure: (fake) => {
        fake.handlers.getTier2Config = async () => ({
          ok: true,
          value: sampleTier2Config({ veto_window_seconds: 3600 }),
        });
      },
    });
    ctx.ui.answer = false;
    await runCommand(host, 'mnemora:tier2', 'enable', ctx);
    expect(client.callsOf('getTier2Config')).toHaveLength(1);
    expect(ctx.ui.confirms).toHaveLength(1);
    expect(ctx.ui.confirms[0]?.message).toContain('Veto window: 3600 seconds');
    expect(client.callsOf('setTier2Config')).toEqual([]);
    expect(notifiedText(ctx)).toContain('cancelled');
  });

  it('cancels on denial with no call and reports failures', async () => {
    const denied = setupCommands();
    denied.ctx.ui.answer = false;
    await runCommand(denied.host, 'mnemora:tier2', 'enable 3600', denied.ctx);
    expect(denied.ctx.ui.confirms).toHaveLength(1);
    expect(denied.client.calls).toEqual([]);
    expect(notifiedText(denied.ctx)).toContain('cancelled');

    const forbidden = setupCommands({
      configure: (fake) => {
        fake.handlers.setTier2Config = async () => ({
          ok: false,
          error: { kind: 'forbidden', message: 'forbidden', status: 403, retryAfterMs: null },
        });
      },
    });
    await runCommand(forbidden.host, 'mnemora:tier2', 'enable 3600', forbidden.ctx);
    expect(notifiedText(forbidden.ctx)).toContain('mnemora:tier2 failed: forbidden');

    const throwing = setupCommands();
    throwing.client.throwAll = true;
    await expect(
      runCommand(throwing.host, 'mnemora:tier2', 'enable 3600', throwing.ctx),
    ).resolves.toBeUndefined();
    expect(notifiedText(throwing.ctx)).toContain('mnemora:tier2 enable failed: unexpected');
  });
});
