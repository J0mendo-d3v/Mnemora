import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { MnemoraClient } from '../src/client';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';
import { sampleCaptureResponse, sampleReady } from './samples';

const TOKEN = 'identity-token-0123456789abcdef';
const VALID_HEALTH = { status: 'ok', version: '0.1.0', uptime_seconds: 12 };

interface CapturedRequest {
  readonly method: string;
  readonly url: string;
  readonly headers: IncomingMessage['headers'];
  readonly body: string;
}

interface FakeServer {
  readonly url: string;
  readonly requests: CapturedRequest[];
  close(): Promise<void>;
}

let tempDir = '';
let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
  tempDir = mkdtempSync(join(tmpdir(), 'mnemora-identity-test-'));
});

afterEach(() => {
  home?.restore();
  home = null;
  if (tempDir !== '') rmSync(tempDir, { recursive: true, force: true });
});

function emptyVerdicts() {
  return {
    project_id: 'proj',
    status: 'PROPOSED',
    total: 0,
    limit: 100,
    offset: 0,
    results: [],
  };
}

function sendJson(response: ServerResponse, body: unknown, status = 200): void {
  response.writeHead(status, { 'Content-Type': 'application/json' });
  response.end(JSON.stringify(body));
}

async function startFakeServer(healthBody: unknown): Promise<FakeServer> {
  const requests: CapturedRequest[] = [];
  const server = createServer((request, response) => {
    let body = '';
    request.setEncoding('utf8');
    request.on('data', (chunk: string) => {
      body += chunk;
    });
    request.on('end', () => {
      requests.push({
        method: request.method ?? '',
        url: request.url ?? '',
        headers: request.headers,
        body,
      });
      const path = new URL(request.url ?? '/', 'http://127.0.0.1').pathname;
      if (path === '/health') return sendJson(response, healthBody);
      if (path === '/ready') return sendJson(response, sampleReady);
      if (path === '/v1/advisor/verdicts') return sendJson(response, emptyVerdicts());
      if (path === '/v1/capture/events') return sendJson(response, sampleCaptureResponse);
      return sendJson(response, { detail: 'not found' }, 404);
    });
  });
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => resolve());
  });
  const address = server.address();
  if (address === null || typeof address === 'string') {
    throw new Error('fake server did not expose a TCP port');
  }
  return {
    url: `http://127.0.0.1:${address.port}`,
    requests,
    close: () =>
      new Promise<void>((resolve, reject) => {
        server.close((error) => (error ? reject(error) : resolve()));
      }),
  };
}

async function pump(time: FakeTime, turns = 12): Promise<void> {
  for (let index = 0; index < turns; index += 1) {
    await new Promise<void>((resolve) => setTimeout(resolve, 1));
    await time.flush();
  }
}

function setupExtension(serverUrl: string, spawnCalls: unknown[]) {
  const time = new FakeTime();
  const host = new FakeHost();
  const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-identity' });
  const handle = installExtension(host, {
    env: {
      MNEMORA_PROJECT_ID: 'proj',
      MNEMORA_URL: serverUrl,
      MNEMORA_API_TOKEN: TOKEN,
      MNEMORA_AUTOSTART_IDLE_SECONDS: '300',
      MNEMORA_FLUSH_INTERVAL_MS: '250',
      MNEMORA_REQUEST_TIMEOUT_MS: '500',
      MNEMORA_SHUTDOWN_DEADLINE_MS: '500',
      MNEMORA_BACKEND_PYTHON: '/nonexistent/python',
      XDG_STATE_HOME: tempDir,
    },
    cwd: '/tmp/proj',
    clock: time,
    timer: time,
    fetch: (input, init) => globalThis.fetch(input, init),
    spawn: (command, args, options) => {
      spawnCalls.push({ command, args, options });
      return null;
    },
  });
  return { time, host, ctx, handle };
}

async function runSession(time: FakeTime, host: FakeHost, ctx: FakeContext): Promise<void> {
  await host.emit('session_start', { reason: 'startup' }, ctx);
  await pump(time);
  await host.emit(
    'tool_execution_start',
    { toolCallId: 'c1', toolName: 'read', args: { path: 'src/app.ts' } },
    ctx,
  );
  await host.emit(
    'tool_execution_end',
    { toolCallId: 'c1', toolName: 'read', isError: false, result: { content: 'private' } },
    ctx,
  );
  await time.advance(250);
  await pump(time);
  const shutdown = host.emit('session_shutdown', { reason: 'quit' }, ctx);
  await pump(time);
  await shutdown;
}

describe('backend identity verification (S5/A11)', () => {
  it('sends no token or session events to a foreign service answering 200 and degrades', async () => {
    const server = await startFakeServer({ status: 'ok' });
    try {
      const spawnCalls: unknown[] = [];
      const { time, host, ctx } = setupExtension(server.url, spawnCalls);

      await runSession(time, host, ctx);

      expect(server.requests.length).toBeGreaterThan(0);
      for (const request of server.requests) {
        expect(request.method).toBe('GET');
        expect(new URL(request.url, server.url).pathname).toBe('/health');
        expect(request.headers.authorization).toBeUndefined();
        expect(request.body).toBe('');
        expect(request.url).not.toContain(TOKEN);
      }

      const uiTexts = [
        ...ctx.ui.statuses.map((status) => status.text ?? ''),
        ...ctx.ui.notifications.map((notification) => notification.message),
      ];
      expect(uiTexts).toContain('mnemora: degraded');
      expect(
        ctx.ui.notifications.some(
          (notification) =>
            notification.level === 'warning' &&
            notification.message.includes('Mnemora backend unavailable'),
        ),
      ).toBe(true);
      expect(uiTexts.join('\n')).not.toContain(TOKEN);
      expect(host.handlerErrors).toEqual([]);

      const logFile = join(tempDir, 'mnemora', 'mnemora-backend.log');
      let logText = '';
      try {
        logText = readFileSync(logFile, 'utf8');
      } catch {
        // A spawn that failed before opening the log leaves no file.
      }
      expect(logText).not.toContain(TOKEN);
      expect(spawnCalls.length).toBeGreaterThan(0);
    } finally {
      await server.close();
    }
  });

  it('accepts the legitimate Mnemora health shape and still sends the token normally', async () => {
    const server = await startFakeServer(VALID_HEALTH);
    try {
      const spawnCalls: unknown[] = [];
      const { time, host, ctx } = setupExtension(server.url, spawnCalls);

      await runSession(time, host, ctx);

      expect(spawnCalls).toEqual([]);
      const healthRequests = server.requests.filter(
        (request) => new URL(request.url, server.url).pathname === '/health',
      );
      expect(healthRequests.length).toBeGreaterThan(0);
      for (const request of healthRequests) {
        expect(request.headers.authorization).toBeUndefined();
      }
      const authenticated = server.requests.filter(
        (request) => new URL(request.url, server.url).pathname !== '/health',
      );
      const paths = authenticated.map((request) => new URL(request.url, server.url).pathname);
      expect(paths).toContain('/ready');
      expect(paths).toContain('/v1/advisor/verdicts');
      expect(paths).toContain('/v1/capture/events');
      for (const request of authenticated) {
        expect(request.headers.authorization).toBe(`Bearer ${TOKEN}`);
        expect(request.body).not.toContain(TOKEN);
      }
      const captureBodies = authenticated
        .filter((request) => new URL(request.url, server.url).pathname === '/v1/capture/events')
        .map((request) => request.body)
        .join('\n');
      expect(captureBodies).toContain('TOOL_EXECUTED');

      const uiTexts = [
        ...ctx.ui.statuses.map((status) => status.text ?? ''),
        ...ctx.ui.notifications.map((notification) => notification.message),
      ];
      expect(uiTexts).toContain('mnemora: ok');
      expect(uiTexts.join('\n')).not.toContain(TOKEN);
      expect(host.handlerErrors).toEqual([]);
    } finally {
      await server.close();
    }
  });

  it('requires status ok, a string version and a numeric uptime_seconds before sending requests', async () => {
    const badShapes: readonly unknown[] = [
      { status: 'ok' },
      { status: 'ok', version: '1.0.0' },
      { status: 'ok', uptime_seconds: 1 },
      { status: 'ok', version: 1, uptime_seconds: 1 },
      { status: 'ok', version: '1.0.0', uptime_seconds: '1' },
      { status: 'ok', version: '1.0.0', uptime_seconds: true },
      { status: 'foreign', version: '1.0.0', uptime_seconds: 1 },
      [],
      null,
    ];
    for (const healthBody of badShapes) {
      const harness = createFetch((request) => {
        if (request.url.pathname === '/health') return jsonResponse(healthBody);
        return jsonResponse(sampleReady);
      });
      const client = new MnemoraClient({
        baseUrl: 'http://127.0.0.1:8000',
        token: TOKEN,
        projectId: 'proj',
        fetch: harness.fetchImpl,
      });
      const result = await client.ready();
      expect(result.ok, JSON.stringify(healthBody)).toBe(false);
      if (!result.ok) expect(result.error.kind, JSON.stringify(healthBody)).toBe('protocol');
      expect(
        harness.requests.map((request) => request.url.pathname),
        JSON.stringify(healthBody),
      ).toEqual(['/health']);
      expect(harness.requests[0]?.headers.Authorization).toBeUndefined();
      expect(harness.requests[0]?.headers.authorization).toBeUndefined();
    }
  });
});
