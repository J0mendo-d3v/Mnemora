import { loadConfig } from '../../src/config';
import type { ToolDefinition, ToolResult } from '../../src/host';
import type { PendingHandle } from '../../src/pending';
import { registerTools } from '../../src/tools';
import { FakeTime } from '../fake-time';
import { FakeClient } from './fake-client';
import { FakeContext, FakeHost, type FakeContextOptions } from './fake-host';
import { CountingIdSource } from './lifecycle-fixtures';

export interface ToolSetupOptions {
  readonly env?: Record<string, string | undefined>;
  readonly context?: FakeContextOptions;
  readonly pending?: PendingHandle;
  readonly configure?: (client: FakeClient) => void;
}

export function setupTools(options: ToolSetupOptions = {}) {
  const host = new FakeHost();
  const client = new FakeClient();
  options.configure?.(client);
  const time = new FakeTime();
  const ids = new CountingIdSource('pi-fallback');
  const config = loadConfig({ MNEMORA_PROJECT_ID: 'proj', ...(options.env ?? {}) }, '/tmp/proj');
  registerTools(host, {
    config,
    client,
    clock: time,
    pending: options.pending,
  });
  const ctx = new FakeContext(options.context);
  return { host, client, time, ids, config, ctx };
}

export function toolFor(host: FakeHost, name: string): ToolDefinition {
  const definition = host.tools.find((tool) => tool.name === name);
  if (definition === undefined) throw new Error(`missing tool ${name}`);
  return definition;
}

export async function runTool(
  host: FakeHost,
  name: string,
  params: unknown,
  ctx: FakeContext,
  signal?: AbortSignal,
): Promise<ToolResult> {
  return toolFor(host, name).execute('call-1', params, signal, undefined, ctx);
}

export function resultText(result: ToolResult): string {
  return result.content.map((item) => item.text).join('\n');
}

export const allActionParams: readonly {
  readonly name: string;
  readonly params: Readonly<Record<string, unknown>>;
}[] = [
  { name: 'mnemora_memory', params: { action: 'search', query: 'needle' } },
  { name: 'mnemora_memory', params: { action: 'get', id: 'mem-1' } },
  {
    name: 'mnemora_memory',
    params: { action: 'submit_observation', content: 'note', evidence_ref: 'src/app.py' },
  },
  { name: 'mnemora_code', params: { action: 'explore', query: 'handler' } },
  { name: 'mnemora_code', params: { action: 'search', query: 'handler' } },
  { name: 'mnemora_code', params: { action: 'callers', symbol: 'app.handler' } },
  { name: 'mnemora_code', params: { action: 'callees', symbol: 'app.handler' } },
  { name: 'mnemora_code', params: { action: 'impact', symbol: 'app.handler' } },
  { name: 'mnemora_code', params: { action: 'guide', intent: 'locate the handler' } },
  {
    name: 'mnemora_code',
    params: { action: 'validate_evidence', token: 'mnev1.payload.0123456789abcdef' },
  },
  { name: 'mnemora_advisor', params: { action: 'evaluate', question: 'Which option?' } },
  { name: 'mnemora_advisor', params: { action: 'verdicts' } },
  { name: 'mnemora_context', params: { action: 'build', query: 'context' } },
  { name: 'mnemora_context', params: { action: 'snapshot' } },
];
