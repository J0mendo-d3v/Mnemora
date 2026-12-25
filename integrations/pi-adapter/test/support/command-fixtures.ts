import type { CommandDefinition, PiContext } from '../../src/host';
import { registerCommands, type CommandDeps, type SinkDiagnostics } from '../../src/commands';
import { FakeClient } from './fake-client';
import { FakeContext, FakeHost, type FakeContextOptions } from './fake-host';
import { FakePending } from './fake-pending';
import { loadConfig } from '../../src/config';
import type { LossSummarySource } from '../../src/loss-ledger';
import type { Clock, Timer } from '../../src/time';

export interface CommandSetupOptions {
  readonly env?: Record<string, string | undefined>;
  readonly context?: FakeContextOptions;
  readonly diagnostics?: SinkDiagnostics | null;
  readonly loss?: LossSummarySource;
  readonly source?: string;
  readonly configure?: (client: FakeClient) => void;
  readonly clock?: Clock;
  readonly timer?: Timer;
}

export function setupCommands(options: CommandSetupOptions = {}) {
  const host = new FakeHost();
  const client = new FakeClient();
  options.configure?.(client);
  const config = loadConfig({ MNEMORA_PROJECT_ID: 'proj', ...(options.env ?? {}) }, '/tmp/proj');
  const pending = new FakePending();
  const diagnostics = options.diagnostics;
  const deps: CommandDeps = {
    config,
    client,
    pending,
    source: () => options.source ?? 'pi-adapter.0a1b2c3d',
    sink: diagnostics === null ? undefined : { snapshot: () => diagnostics ?? { status: 'ok' } },
    ...(options.loss === undefined ? {} : { loss: options.loss }),
    env: { MNEMORA_PROJECT_ID: 'proj', ...(options.env ?? {}) },
    clock: options.clock ?? { now: () => 1_772_000_000_000 },
    timer: options.timer,
  };
  registerCommands(host, deps);
  const ctx = new FakeContext(options.context);
  return { host, client, config, pending, ctx };
}

export function commandFor(host: FakeHost, name: string): CommandDefinition {
  const registration = host.commands.find((command) => command.name === name);
  if (registration === undefined) throw new Error(`missing command ${name}`);
  return registration.definition;
}

export async function runCommand(
  host: FakeHost,
  name: string,
  args: string,
  ctx: PiContext,
): Promise<void> {
  await commandFor(host, name).handler(args, ctx);
}

export function notifiedText(ctx: FakeContext): string {
  return ctx.ui.notifications.map((notification) => notification.message).join('\n');
}
