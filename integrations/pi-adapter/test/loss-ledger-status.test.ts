import { describe, expect, it } from 'vitest';
import type { LossSummary } from '../src/loss-ledger';
import { notifiedText, runCommand, setupCommands } from './support/command-fixtures';

function captureLossLine(ctx: {
  ui: { notifications: { message: string }[] };
}): string | undefined {
  return notifiedText(ctx as Parameters<typeof notifiedText>[0])
    .split('\n')
    .find((line) => line.startsWith('capture_loss:'));
}

describe('/mnemora:status capture loss line', () => {
  it('prints nothing when nothing was lost', async () => {
    const { host, ctx } = setupCommands({
      loss: { summary: () => ({ total: 0, reasons: [], corrupt: false }) },
    });
    await runCommand(host, 'mnemora:status', '', ctx);
    expect(notifiedText(ctx)).not.toContain('capture_loss');
  });

  it('prints the exact bounded line with the total and the top three reasons', async () => {
    const summary: LossSummary = {
      total: 21,
      reasons: [
        { reason: 'queue_full', count: 6 },
        { reason: 'send_failure', count: 5 },
        { reason: 'circuit_open', count: 4 },
        { reason: 'backend_unreachable', count: 3 },
        { reason: 'mode_off', count: 2 },
        { reason: 'redaction_refusal', count: 1 },
      ],
      corrupt: false,
    };
    const { host, ctx } = setupCommands({ loss: { summary: () => summary } });
    await runCommand(host, 'mnemora:status', '', ctx);
    const line = captureLossLine(ctx);
    expect(line).toBe(
      'capture_loss: 21 lost in 24h (queue_full 6, send_failure 5, circuit_open 4, +3 more)',
    );
    expect(line!.length).toBeLessThanOrEqual(120);
  });

  it('prints a corrupt ledger report', async () => {
    const { host, ctx } = setupCommands({
      loss: { summary: () => ({ total: 0, reasons: [], corrupt: true }) },
    });
    await runCommand(host, 'mnemora:status', '', ctx);
    expect(captureLossLine(ctx)).toBe(
      'capture_loss: ledger corrupt (fix or remove loss-ledger.json)',
    );
  });

  it('stays silent and never throws when the ledger summary throws', async () => {
    const { host, ctx } = setupCommands({
      loss: {
        summary: () => {
          throw new Error('ledger down');
        },
      },
    });
    await expect(runCommand(host, 'mnemora:status', '', ctx)).resolves.toBeUndefined();
    expect(notifiedText(ctx)).not.toContain('capture_loss');
    expect(notifiedText(ctx)).toContain('mnemora status');
  });
});
