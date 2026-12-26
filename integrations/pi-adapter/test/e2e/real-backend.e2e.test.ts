import { execFileSync, spawn, spawnSync, type ChildProcess } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { CaptureEventsRequest, CaptureSnapshot } from '../../src/contracts';
import type { FetchLike } from '../../src/client';
import type { ToolResult } from '../../src/host';
import { installExtension } from '../../src/wiring';
import {
  backendPythonMissingError,
  backendPythonSkipMessage,
  resolveBackendPython,
} from '../../../../tools/e2e/backend-python';
import { FakeContext, FakeHost } from '../support/fake-host';

const backendDir = fileURLToPath(new URL('../../../../backend', import.meta.url));
const backendPython = resolveBackendPython(backendDir);
const pythonPath = backendPython.path;
const pythonAvailable = backendPython.available;
const requireBackend = backendPython.required;

if (!pythonAvailable && !requireBackend) {
  process.stderr.write(`${backendPythonSkipMessage(backendPython)}\n`);
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// Recovery after an outage cannot happen before the capture breaker cooldown
// (10s, fixed in wiring) elapses plus up to one periodic flush interval (2s),
// so a wait shorter than that can never pass. Keep a generous bounded deadline
// that still fits inside the 60s test timeout.
const OUTAGE_DEADLINE_MS = 30_000;

async function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      if (address === null || typeof address === 'string') {
        server.close(() => reject(new Error('no port')));
        return;
      }
      const port = address.port;
      server.close(() => resolve(port));
    });
  });
}

function runId(): string {
  return randomBytes(4).toString('hex');
}

describe.skipIf(!pythonAvailable && !requireBackend)(
  'pi-adapter real backend e2e (requires backend/.venv/bin/python)',
  () => {
    if (!pythonAvailable) {
      it('requires backend/.venv/bin/python', () => {
        throw new Error(backendPythonMissingError(backendPython));
      });
      return;
    }

    let port = 0;
    let baseUrl = '';
    let tempDir = '';
    let dbPath = '';
    let token = '';
    let tenant = '';
    let child: ChildProcess | null = null;
    let childOutput = '';
    const projectId = 'proj-e2e';
    const cwd = '/tmp/mnemora-e2e-project';

    async function startBackend(): Promise<void> {
      if (child !== null) return;
      childOutput = '';
      const env: NodeJS.ProcessEnv = {
        ...process.env,
        MNEMORA_DATABASE_PATH: dbPath,
        MNEMORA_TENANT_ID: tenant,
        MNEMORA_API_TOKEN: token,
      };
      const proc = spawn(
        pythonPath,
        [
          '-m',
          'uvicorn',
          'mnemora.api.app:create_app',
          '--factory',
          '--host',
          '127.0.0.1',
          '--port',
          String(port),
          '--log-level',
          'warning',
        ],
        { cwd: backendDir, env, stdio: ['ignore', 'pipe', 'pipe'] },
      );
      const append = (chunk: Buffer): void => {
        childOutput = (childOutput + chunk.toString()).slice(-4000);
      };
      proc.stdout?.on('data', append);
      proc.stderr?.on('data', append);
      child = proc;
      const deadline = Date.now() + 15_000;
      for (;;) {
        if (proc.exitCode !== null) {
          child = null;
          throw new Error(`backend exited before ready: ${childOutput}`);
        }
        try {
          const response = await fetch(`${baseUrl}/ready`, {
            signal: AbortSignal.timeout(1000),
          });
          if (response.status === 200) return;
        } catch {
          // Still starting.
        }
        if (Date.now() >= deadline) {
          throw new Error(`backend not ready: ${childOutput}`);
        }
        await delay(50);
      }
    }

    async function stopBackend(): Promise<void> {
      const proc = child;
      child = null;
      if (proc === null || proc.exitCode !== null) return;
      const exited = new Promise<void>((resolve) => proc.once('exit', () => resolve()));
      proc.kill('SIGTERM');
      const killTimer = setTimeout(() => {
        if (proc.exitCode === null) proc.kill('SIGKILL');
      }, 5000);
      try {
        await Promise.race([exited, delay(7000)]);
      } finally {
        clearTimeout(killTimer);
      }
      if (proc.exitCode === null) {
        proc.kill('SIGKILL');
        await Promise.race([exited, delay(2000)]);
      }
    }

    async function api(path: string, init: RequestInit = {}): Promise<Response> {
      const headers = new Headers(init.headers);
      headers.set('Authorization', `Bearer ${token}`);
      if (typeof init.body === 'string' && !headers.has('content-type')) {
        headers.set('Content-Type', 'application/json');
      }
      return fetch(`${baseUrl}${path}`, {
        ...init,
        headers,
        signal: init.signal ?? AbortSignal.timeout(5000),
      });
    }

    async function readSnapshot(
      sessionId: string,
    ): Promise<{ status: number; snapshot: CaptureSnapshot | null }> {
      const response = await api(
        `/v1/capture/sessions/${encodeURIComponent(sessionId)}/snapshot` +
          `?project_id=${encodeURIComponent(projectId)}`,
      );
      if (response.status !== 200) return { status: response.status, snapshot: null };
      return { status: response.status, snapshot: (await response.json()) as CaptureSnapshot };
    }

    // The session-start batch is flushed asynchronously by the adapter sender,
    // so the snapshot endpoint answers 404 until the batch lands. Poll on the
    // observable condition instead of reading once.
    async function waitForSnapshot(
      sessionId: string,
      label = `capture snapshot for ${sessionId}`,
      timeoutMs = 30_000,
    ): Promise<CaptureSnapshot> {
      const deadline = Date.now() + timeoutMs;
      let lastStatus = 0;
      for (;;) {
        const result = await readSnapshot(sessionId);
        lastStatus = result.status;
        if (result.snapshot !== null) return result.snapshot;
        if (Date.now() >= deadline) {
          throw new Error(
            `timed out waiting for ${label} after ${timeoutMs}ms: last status ${lastStatus}`,
          );
        }
        await delay(25);
      }
    }

    async function waitFor<T>(
      label: string,
      probe: () => T | null | undefined | false | Promise<T | null | undefined | false>,
      timeoutMs = 10_000,
      describeState?: () => string,
    ): Promise<T> {
      const deadline = Date.now() + timeoutMs;
      for (;;) {
        const value = await probe();
        if (value !== null && value !== undefined && value !== false) return value;
        if (Date.now() >= deadline) {
          const state = describeState?.();
          throw new Error(
            `timed out waiting for ${label} after ${timeoutMs}ms` +
              (state === undefined ? '' : ` (last observed: ${state})`),
          );
        }
        await delay(25);
      }
    }

    function footerState(ctx: FakeContext): string {
      const statuses = ctx.ui.statusTexts();
      const notifications = ctx.ui.notifications.map((entry) => entry.message);
      return (
        `footer=${JSON.stringify(statuses.at(-1) ?? null)} ` +
        `statuses=${JSON.stringify(statuses)} ` +
        `notifications=${JSON.stringify(notifications)}`
      );
    }

    function adapterEnv(overrides: Record<string, string> = {}): Record<string, string> {
      return {
        MNEMORA_URL: baseUrl,
        MNEMORA_API_TOKEN: token,
        MNEMORA_PROJECT_ID: projectId,
        MNEMORA_ADAPTER_MODE: 'observer',
        MNEMORA_AUTOSTART: '0',
        ...overrides,
      };
    }

    function toolByName(host: FakeHost, name: string) {
      const tool = host.tools.find((entry) => entry.name === name);
      if (tool === undefined) throw new Error(`missing tool ${name}`);
      return tool;
    }

    function commandByName(host: FakeHost, name: string) {
      const command = host.commands.find((entry) => entry.name === name);
      if (command === undefined) throw new Error(`missing command ${name}`);
      return command.definition;
    }

    function resultText(result: ToolResult): string {
      return result.content.map((item) => item.text).join('\n');
    }

    function readCaptureEventRows(): Record<string, unknown>[] {
      const script = [
        'import json, sqlite3, sys',
        'conn = sqlite3.connect(sys.argv[1])',
        'conn.execute("PRAGMA query_only = ON")',
        'cur = conn.execute("SELECT * FROM capture_events")',
        'columns = [item[0] for item in cur.description]',
        'rows = [dict(zip(columns, row)) for row in cur.fetchall()]',
        'print(json.dumps(rows, default=str))',
      ].join('\n');
      const result = spawnSync(pythonPath, ['-c', script, dbPath], {
        encoding: 'utf8',
        timeout: 10_000,
      });
      if (result.status !== 0) {
        throw new Error(`sqlite read failed: ${result.stderr}`);
      }
      return JSON.parse(result.stdout) as Record<string, unknown>[];
    }

    beforeAll(async () => {
      port = await freePort();
      baseUrl = `http://127.0.0.1:${port}`;
      tempDir = mkdtempSync(join(tmpdir(), 'mnemora-adapter-e2e-'));
      dbPath = join(tempDir, 'mnemora.db');
      token = `e2e${randomBytes(16).toString('hex')}`;
      tenant = `tenant-e2e-${runId()}`;
      await startBackend();
    });

    afterAll(async () => {
      await stopBackend();
      if (tempDir !== '') rmSync(tempDir, { recursive: true, force: true });
    });

    it('captures lifecycle events, memory candidates, advisor decisions and reload idempotency', async () => {
      const sentBatches: CaptureEventsRequest[] = [];
      const recordingFetch: FetchLike = async (input, init) => {
        if (typeof init.body === 'string' && String(input).endsWith('/v1/capture/events')) {
          sentBatches.push(JSON.parse(init.body) as CaptureEventsRequest);
        }
        return globalThis.fetch(input, init);
      };
      const argSentinel = `SENTINEL_ARG_${runId()}`;
      const outputSentinel = `SENTINEL_OUTPUT_${runId()}`;
      const sessionId = `sess-e2e-main-${runId()}`;
      const host = new FakeHost();
      const handle = installExtension(host, {
        env: adapterEnv({
          MNEMORA_FLUSH_INTERVAL_MS: '30000',
          MNEMORA_REQUEST_TIMEOUT_MS: '200',
          MNEMORA_SHUTDOWN_DEADLINE_MS: '5000',
        }),
        cwd,
        fetch: recordingFetch,
      });
      const ctx = new FakeContext({ cwd, sessionId, hasUI: true });

      await host.emit('session_start', { reason: 'startup' }, ctx);
      const toolRun = async (
        toolCallId: string,
        toolName: string,
        args: unknown,
        isError: boolean,
      ): Promise<void> => {
        await host.emit('tool_execution_start', { toolCallId, toolName, args }, ctx);
        await host.emit(
          'tool_execution_end',
          {
            toolCallId,
            toolName,
            isError,
            result: { content: [{ type: 'text', text: outputSentinel }] },
          },
          ctx,
        );
      };
      await toolRun('call-read', 'read', { path: 'src/app.py', note: argSentinel }, false);
      await toolRun(
        'call-write',
        'write',
        { path: 'src/generated.ts', content: argSentinel },
        false,
      );
      await toolRun('call-edit', 'edit', { path: 'src/app.py', patch: argSentinel }, false);
      await toolRun('call-fail', 'bash', { command: argSentinel }, true);
      await host.emit('session_before_compact', { reason: 'manual', willRetry: false }, ctx);
      await host.emit(
        'session_compact',
        { reason: 'manual', fromExtension: false, willRetry: false },
        ctx,
      );
      await host.emit('session_shutdown', { reason: 'quit' }, ctx);
      expect(host.handlerErrors).toEqual([]);

      const snapshot1 = await waitForSnapshot(sessionId);
      expect(snapshot1.event_counts).toEqual({
        FILE_CHANGED: 2,
        SESSION_COMPACTED: 1,
        SESSION_ENDED: 1,
        SESSION_STARTED: 1,
        TOOL_EXECUTED: 3,
        TOOL_FAILED: 1,
      });
      expect(snapshot1.tool_counts).toEqual({ edit: 1, read: 1, write: 1 });
      expect(snapshot1.tool_failure_counts).toEqual({ bash: 1 });
      expect(snapshot1.modified_files).toEqual(['src/app.py', 'src/generated.ts']);
      expect(snapshot1.modified_files_total).toBe(2);
      expect(snapshot1.compaction_count).toBe(1);
      expect(snapshot1.ended_at).not.toBeNull();

      const sessionsResponse = await api(
        `/v1/capture/sessions?project_id=${encodeURIComponent(projectId)}&limit=20`,
      );
      expect(sessionsResponse.status).toBe(200);
      const sessions = (await sessionsResponse.json()) as {
        results: { session_id: string; harness: string; event_count: number }[];
      };
      const listed = sessions.results.find((entry) => entry.session_id === sessionId);
      expect(listed).toBeDefined();
      expect(listed?.harness).toBe('pi');
      expect(listed?.event_count).toBe(9);

      const firstBatch = sentBatches[0];
      expect(firstBatch).toBeDefined();
      expect(firstBatch?.events).toHaveLength(9);
      const resendResponse = await api('/v1/capture/events', {
        method: 'POST',
        body: JSON.stringify(firstBatch),
      });
      expect(resendResponse.status).toBe(200);
      const resendBody = (await resendResponse.json()) as {
        accepted: number;
        duplicates: number;
      };
      expect(resendBody.accepted).toBe(0);
      expect(resendBody.duplicates).toBe(9);
      const snapshotAfterResend = await waitForSnapshot(sessionId);
      expect(snapshotAfterResend.event_counts).toEqual(snapshot1.event_counts);
      expect(snapshotAfterResend.snapshot_hash).toBe(snapshot1.snapshot_hash);

      const reloadHost = new FakeHost();
      installExtension(reloadHost, {
        env: adapterEnv({
          MNEMORA_FLUSH_INTERVAL_MS: '30000',
          MNEMORA_REQUEST_TIMEOUT_MS: '200',
          MNEMORA_SHUTDOWN_DEADLINE_MS: '5000',
        }),
        cwd,
        fetch: (input, init) => globalThis.fetch(input, init),
      });
      const reloadCtx = new FakeContext({ cwd, sessionId, hasUI: true });
      await reloadHost.emit('session_start', { reason: 'reload' }, reloadCtx);
      await reloadHost.emit(
        'tool_execution_start',
        { toolCallId: 'reload-read', toolName: 'read', args: { path: 'src/app.py' } },
        reloadCtx,
      );
      await reloadHost.emit(
        'tool_execution_end',
        { toolCallId: 'reload-read', toolName: 'read', isError: false, result: null },
        reloadCtx,
      );
      await reloadHost.emit('session_shutdown', { reason: 'reload' }, reloadCtx);
      expect(reloadHost.handlerErrors).toEqual([]);

      const snapshot2 = await waitForSnapshot(sessionId);
      expect(snapshot2.event_counts).toEqual({
        FILE_CHANGED: 2,
        SESSION_COMPACTED: 1,
        SESSION_ENDED: 2,
        SESSION_STARTED: 2,
        TOOL_EXECUTED: 4,
        TOOL_FAILED: 1,
      });
      expect(snapshot2.tool_counts).toEqual({ edit: 1, read: 2, write: 1 });
      expect(snapshot2.sources_total).toBe(2);
      expect(Object.values(snapshot2.last_seq_by_source).sort((a, b) => a - b)).toEqual([2, 8]);

      const resendAfterReload = await api('/v1/capture/events', {
        method: 'POST',
        body: JSON.stringify(firstBatch),
      });
      expect(resendAfterReload.status).toBe(200);
      const resendAfterReloadBody = (await resendAfterReload.json()) as {
        accepted: number;
        duplicates: number;
      };
      expect(resendAfterReloadBody.accepted).toBe(0);
      expect(resendAfterReloadBody.duplicates).toBe(9);
      const snapshotAfterReloadResend = await waitForSnapshot(sessionId);
      expect(snapshotAfterReloadResend.event_counts).toEqual(snapshot2.event_counts);
      expect(snapshotAfterReloadResend.snapshot_hash).toBe(snapshot2.snapshot_hash);

      const memoryTool = toolByName(host, 'mnemora_memory');
      const observationToken = runId();
      const observationText = `e2e candidate observation ${observationToken} staging release constraint`;
      const submitResult = await memoryTool.execute(
        'tool-memory-submit',
        {
          action: 'submit_observation',
          content: observationText,
          evidence_ref: 'src/app.py:1',
          confidence: 'HIGH',
        },
        undefined,
        undefined,
        ctx,
      );
      expect(submitResult.isError).toBeUndefined();
      expect(resultText(submitResult)).toContain('state: CANDIDATE');
      expect(resultText(submitResult)).toContain('duplicate: no');
      const memoryId = submitResult.details?.memory_id;
      expect(typeof memoryId).toBe('string');
      const getResult = await memoryTool.execute(
        'tool-memory-get',
        { action: 'get', id: memoryId },
        undefined,
        undefined,
        ctx,
      );
      expect(getResult.isError).toBeUndefined();
      expect(resultText(getResult)).toContain('CANDIDATE');
      expect(resultText(getResult)).toContain(observationText);

      const candidateSearchResponse = await api(
        `/v1/memory/search?project_id=${encodeURIComponent(projectId)}` +
          `&q=${encodeURIComponent(observationToken)}&states=CANDIDATE`,
      );
      expect(candidateSearchResponse.status).toBe(200);
      const candidateSearch = (await candidateSearchResponse.json()) as {
        results: { memory_id: string; state: string }[];
      };
      const candidateHit = candidateSearch.results.find((entry) => entry.memory_id === memoryId);
      expect(candidateHit?.state).toBe('CANDIDATE');

      const defaultSearchResponse = await api(
        `/v1/memory/search?project_id=${encodeURIComponent(projectId)}` +
          `&q=${encodeURIComponent(observationToken)}`,
      );
      expect(defaultSearchResponse.status).toBe(200);
      const defaultSearch = (await defaultSearchResponse.json()) as {
        results: { memory_id: string }[];
      };
      expect(defaultSearch.results.some((entry) => entry.memory_id === memoryId)).toBe(false);

      const advisorTool = toolByName(host, 'mnemora_advisor');
      const evaluateResult = await advisorTool.execute(
        'tool-advisor-eval',
        {
          action: 'evaluate',
          question: `Should we drop the legacy events table in e2e ${runId()}?`,
          alternatives: [{ title: 'Archive then drop', description: 'Reversible first step' }],
          impact: 'HIGH',
        },
        undefined,
        undefined,
        ctx,
      );
      expect(evaluateResult.isError).toBeUndefined();
      expect(resultText(evaluateResult)).toContain('status PROPOSED');
      const verdictId = evaluateResult.details?.verdict_id;
      expect(typeof verdictId).toBe('string');
      const verdictResponse = await api(
        `/v1/advisor/verdicts/${encodeURIComponent(verdictId as string)}` +
          `?project_id=${encodeURIComponent(projectId)}`,
      );
      expect(verdictResponse.status).toBe(200);
      const verdict = (await verdictResponse.json()) as { id: string; status: string };
      expect(verdict.id).toBe(verdictId);
      expect(verdict.status).toBe('PROPOSED');

      await waitFor(
        'advisor pending summary',
        () =>
          handle.pending.verdict(verdictId as string) !== undefined &&
          handle.pending.hasFreshSummary(),
      );
      const decide = commandByName(host, 'mnemora:decide');
      await decide.handler(`${verdictId as string} accept reviewed in e2e`, ctx);
      const confirmCall = ctx.ui.confirms.at(-1);
      expect(confirmCall?.message).toContain(verdictId as string);
      expect(confirmCall?.message).toContain('ACCEPT');
      const notificationText = ctx.ui.notifications
        .map((notification) => notification.message)
        .join('\n');
      expect(notificationText).toContain(`decision recorded for ${verdictId as string}: ACCEPT`);
      const decidedResponse = await api(
        `/v1/advisor/verdicts/${encodeURIComponent(verdictId as string)}` +
          `?project_id=${encodeURIComponent(projectId)}`,
      );
      expect(decidedResponse.status).toBe(200);
      const decided = (await decidedResponse.json()) as { status: string };
      expect(decided.status).toBe('ACCEPTED');

      const conflict = await handle.client.advisorDecide(
        verdictId as string,
        'ACCEPT',
        'second decision attempt',
      );
      expect(conflict.ok).toBe(false);
      if (!conflict.ok) {
        expect(conflict.error.status).toBe(409);
        expect(conflict.error.kind).toBe('conflict');
      }
      const secondDecisionResponse = await api(
        `/v1/advisor/verdicts/${encodeURIComponent(verdictId as string)}/decision` +
          `?project_id=${encodeURIComponent(projectId)}`,
        {
          method: 'POST',
          body: JSON.stringify({ outcome: 'ACCEPT', reason: 'second direct attempt' }),
        },
      );
      expect(secondDecisionResponse.status).toBe(409);

      const storedRows = readCaptureEventRows();
      expect(storedRows).toHaveLength(12);
      const serializedRows = JSON.stringify(storedRows);
      expect(serializedRows).not.toContain(argSentinel);
      expect(serializedRows).not.toContain(outputSentinel);
      expect(serializedRows).not.toContain(cwd);
      const snapshotJson = JSON.stringify(snapshotAfterReloadResend);
      expect(snapshotJson).not.toContain(argSentinel);
      expect(snapshotJson).not.toContain(outputSentinel);
      expect(storedRows.some((row) => row['event_type'] === 'FILE_CHANGED')).toBe(true);
    });

    it('asks once for a Git root, then indexes and syncs it in the background', async () => {
      const repoRoot = mkdtempSync(join(tmpdir(), 'mnemora-e2e-repo-'));
      try {
        execFileSync('git', ['init', '-q'], { cwd: repoRoot, stdio: 'ignore' });
        mkdirSync(join(repoRoot, 'app'), { recursive: true });
        writeFileSync(join(repoRoot, 'app', 'main.py'), 'def main():\n    return 1\n', 'utf8');
        const codeProject = `proj-e2e-code-${runId()}`;
        const host = new FakeHost();
        installExtension(host, {
          env: adapterEnv({
            MNEMORA_PROJECT_ID: codeProject,
            MNEMORA_FLUSH_INTERVAL_MS: '30000',
            MNEMORA_REQUEST_TIMEOUT_MS: '2000',
            MNEMORA_SHUTDOWN_DEADLINE_MS: '5000',
            MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: '1',
            MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS: '1',
          }),
          cwd: repoRoot,
          fetch: (input, init) => globalThis.fetch(input, init),
        });
        const ctx = new FakeContext({ cwd: repoRoot, sessionId: `sess-e2e-code-${runId()}` });
        await host.emit('session_start', { reason: 'startup' }, ctx);
        await waitFor('root confirmation shown', () => ctx.ui.confirms.length === 1, 10_000);
        expect(ctx.ui.confirms[0]?.message).toContain(repoRoot);
        expect(ctx.ui.confirms[0]?.message).not.toContain(token);

        // The newly registered root is indexed in the background (sync route).
        await waitFor(
          'background index of the new root',
          async () => {
            const response = await api(
              `/v1/projects/${encodeURIComponent(codeProject)}/code/status`,
            );
            if (response.status !== 200) return false;
            const body = (await response.json()) as {
              freshness: { status: string };
              last_run: { kind: string; status: string } | null;
            };
            return body.last_run !== null && body.last_run.status === 'SUCCEEDED';
          },
          20_000,
        );

        // A FILE_CHANGED burst then syncs the edited file in the background.
        writeFileSync(
          join(repoRoot, 'app', 'main.py'),
          'def main():\n    return 2\n\ndef helper():\n    return 3\n',
          'utf8',
        );
        await host.emit(
          'tool_execution_start',
          { toolCallId: 'e2e-write', toolName: 'write', args: { path: 'app/main.py' } },
          ctx,
        );
        await host.emit(
          'tool_execution_end',
          { toolCallId: 'e2e-write', toolName: 'write', isError: false, result: null },
          ctx,
        );
        await waitFor(
          'background sync after FILE_CHANGED',
          async () => {
            const response = await api(
              `/v1/projects/${encodeURIComponent(codeProject)}/code/search` + `?q=helper&limit=5`,
            );
            if (response.status !== 200) return false;
            const body = (await response.json()) as { results: { name: string }[] };
            return body.results.some((item) => item.name === 'helper');
          },
          20_000,
        );
        await waitFor(
          'freshness activity line',
          () =>
            ctx.ui.notifications.some((notification) => notification.message.startsWith('índice')),
          10_000,
        );
        expect(host.handlerErrors).toEqual([]);
        await host.emit('session_shutdown', { reason: 'quit' }, ctx);
      } finally {
        rmSync(repoRoot, { recursive: true, force: true });
      }
    });

    it('reports degraded without throwing while the backend is down and recovers on restart', async () => {
      const sessionId = `sess-e2e-outage-${runId()}`;
      const host = new FakeHost();
      installExtension(host, {
        env: adapterEnv({
          MNEMORA_FLUSH_INTERVAL_MS: '2000',
          MNEMORA_REQUEST_TIMEOUT_MS: '200',
          MNEMORA_SHUTDOWN_DEADLINE_MS: '5000',
        }),
        cwd,
        fetch: (input, init) => globalThis.fetch(input, init),
      });
      const ctx = new FakeContext({ cwd, sessionId, hasUI: true });
      await host.emit('session_start', { reason: 'startup' }, ctx);
      await waitFor('initial ok footer', () => ctx.ui.statusTexts().includes('mnemora: ok'));

      await stopBackend();
      await host.emit(
        'tool_execution_start',
        { toolCallId: 'outage-read', toolName: 'read', args: { path: 'src/app.py' } },
        ctx,
      );
      await host.emit(
        'tool_execution_end',
        { toolCallId: 'outage-read', toolName: 'read', isError: false, result: null },
        ctx,
      );

      await waitFor(
        'degraded footer',
        () => ctx.ui.statusTexts().includes('mnemora: degraded'),
        OUTAGE_DEADLINE_MS,
        () => footerState(ctx),
      );
      expect(host.handlerErrors).toEqual([]);
      expect(
        ctx.ui.notifications.some(
          (notification) => notification.message === 'Mnemora backend unavailable',
        ),
      ).toBe(true);

      await startBackend();
      await waitFor(
        'recovered footer',
        () => {
          const statuses = ctx.ui.statusTexts();
          return statuses.at(-1) === 'mnemora: ok';
        },
        OUTAGE_DEADLINE_MS,
        () => footerState(ctx),
      );
      expect(
        ctx.ui.notifications.some(
          (notification) => notification.message === 'Mnemora backend recovered',
        ),
      ).toBe(true);
      expect(host.handlerErrors).toEqual([]);

      await waitFor(
        'capture events after recovery',
        async () => {
          const result = await readSnapshot(sessionId);
          if (result.snapshot === null) return false;
          const snap = result.snapshot;
          return (
            snap.event_counts['TOOL_EXECUTED'] === 1 && snap.event_counts['SESSION_STARTED'] === 1
          );
        },
        OUTAGE_DEADLINE_MS,
      );
      await host.emit('session_shutdown', { reason: 'quit' }, ctx);
      const finalSnapshot = await waitForSnapshot(sessionId);
      expect(finalSnapshot.event_counts).toEqual({
        SESSION_ENDED: 1,
        SESSION_STARTED: 1,
        TOOL_EXECUTED: 1,
      });
      expect(finalSnapshot.tool_counts).toEqual({ read: 1 });
      expect(host.handlerErrors).toEqual([]);
    });
  },
);
