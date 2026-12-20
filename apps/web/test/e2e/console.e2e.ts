import { spawn, spawnSync, type ChildProcess } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import CodePage from '@/app/code/page';
import HomePage from '@/app/page';
import MemoryDetailPage from '@/app/memories/[id]/page';
import MemoriesPage from '@/app/memories/page';
import ProjectDetailPage from '@/app/projects/[id]/page';
import ProjectsPage from '@/app/projects/page';
import { BackendClient } from '@/server/backend';
import { delay, freePort, htmlText, renderServerElement, runId, waitFor } from '@/test/e2e-support';
import {
  backendPythonMissingError,
  backendPythonSkipMessage,
  resolveBackendPython,
} from '../../../../tools/e2e/backend-python';

const backendDir = fileURLToPath(new URL('../../../../backend', import.meta.url));
const backendPython = resolveBackendPython(backendDir);
const pythonPath = backendPython.path;
const pythonAvailable = backendPython.available;
const requireBackend = backendPython.required;

if (!pythonAvailable && !requireBackend) {
  process.stderr.write(`${backendPythonSkipMessage(backendPython)}\n`);
}

interface EvaluationReportFile {
  schema_version: number;
  generated_at: string;
  summary: {
    quality: Record<string, number>;
    consumption: Record<string, number | null>;
    failures: Record<string, number>;
  };
}

interface RecordedRequest {
  method: string;
  url: string;
  authorization: string | null;
}

describe.skipIf(!pythonAvailable && !requireBackend)(
  'web console e2e against the real backend (requires backend/.venv/bin/python)',
  () => {
    if (!pythonAvailable) {
      it('requires backend/.venv/bin/python', () => {
        throw new Error(backendPythonMissingError(backendPython));
      });
      return;
    }

    const projectId = 'proj-e2e';
    const memoryIds: string[] = [];
    let memoryToken = '';
    let memoryContents: string[] = [];
    let port = 0;
    let baseUrl = '';
    let tempDir = '';
    let dbPath = '';
    let evalDir = '';
    let token = '';
    let tenant = '';
    let child: ChildProcess | null = null;
    let childOutput = '';
    let codeSymbols = 0;
    let codeEdges = 0;
    let evaluationGeneratedAt = '';
    let evaluationRecallAt5 = 0;
    let evaluationPeakRss = 0;
    const previousUrl = process.env.MNEMORA_URL;
    const previousToken = process.env.MNEMORA_API_TOKEN;

    async function startBackend(): Promise<void> {
      if (child !== null) return;
      childOutput = '';
      const env: NodeJS.ProcessEnv = {
        ...process.env,
        MNEMORA_DATABASE_PATH: dbPath,
        MNEMORA_TENANT_ID: tenant,
        MNEMORA_API_TOKEN: token,
        MNEMORA_EVALUATION_DIR: evalDir,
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

    function setConsoleEnv(): void {
      process.env.MNEMORA_URL = baseUrl;
      process.env.MNEMORA_API_TOKEN = token;
    }

    function restoreConsoleEnv(): void {
      if (previousUrl === undefined) {
        delete process.env.MNEMORA_URL;
      } else {
        process.env.MNEMORA_URL = previousUrl;
      }
      if (previousToken === undefined) {
        delete process.env.MNEMORA_API_TOKEN;
      } else {
        process.env.MNEMORA_API_TOKEN = previousToken;
      }
    }

    function writeProjectFixture(root: string): void {
      mkdirSync(root, { recursive: true });
      writeFileSync(
        join(root, 'util.py'),
        'def helper(value: int) -> int:\n    return value + 1\n',
        'utf8',
      );
      writeFileSync(
        join(root, 'app.py'),
        [
          'from util import helper',
          '',
          '',
          'def greet(name: str) -> str:',
          '    return f"hello {name}"',
          '',
          '',
          'def main() -> str:',
          '    return f"{greet(helper(1))}"',
          '',
        ].join('\n'),
        'utf8',
      );
    }

    function generateEvaluationReport(): void {
      const result = spawnSync(
        pythonPath,
        ['-m', 'mnemora.evaluation', 'run', '--quick', '--out', evalDir],
        {
          cwd: backendDir,
          encoding: 'utf8',
          timeout: 120_000,
          env: process.env,
        },
      );
      if (result.error !== undefined || result.status !== 0) {
        throw new Error(
          `evaluation CLI failed (${String(result.status)}): ${String(result.stderr ?? '')}${result.error?.message ?? ''}`,
        );
      }
      const reportFiles = readdirSync(evalDir).filter(
        (name) => name.startsWith('evaluation-') && name.endsWith('.json'),
      );
      if (reportFiles.length !== 1) {
        throw new Error(`expected one evaluation report, found ${String(reportFiles.length)}`);
      }
      const report = JSON.parse(
        readFileSync(join(evalDir, reportFiles[0]!), 'utf8'),
      ) as EvaluationReportFile;
      if (report.schema_version !== 1) {
        throw new Error(`unexpected evaluation schema ${String(report.schema_version)}`);
      }
      const recallAt5 = report.summary.quality['memory_recall_at_5'];
      const peakRss = report.summary.consumption['peak_rss_mb'];
      if (typeof recallAt5 !== 'number' || typeof peakRss !== 'number') {
        throw new Error('evaluation summary is missing expected metrics');
      }
      evaluationGeneratedAt = report.generated_at;
      evaluationRecallAt5 = recallAt5;
      evaluationPeakRss = peakRss;
    }

    async function seedBackend(): Promise<void> {
      for (const [index, content] of memoryContents.entries()) {
        const response = await api('/v1/memory/ingest', {
          method: 'POST',
          body: JSON.stringify({
            project_id: projectId,
            memory_type: 'PROJECT_MEMORY',
            content,
            actor: 'developer',
            session_id: `session-${runId()}`,
            harness: 'pi',
            timestamp: '2026-02-03T12:00:00+00:00',
            event_type: 'observation',
            confidence: 'HIGH',
            source_type: 'session',
            artifact_ref: `artifact-${memoryToken}-${index}`,
            evidence_refs: [`artifact-${memoryToken}-${index}`],
            evidence_type: 'artifact',
            idempotency_key: `ingest-${memoryToken}-${index}`,
          }),
        });
        expect(response.status).toBe(201);
        const body = (await response.json()) as {
          memory_id: string;
          state: string;
          duplicate: boolean;
        };
        expect(body.state).toBe('CANDIDATE');
        expect(body.duplicate).toBe(false);
        memoryIds.push(body.memory_id);
      }

      const projectRoot = join(tempDir, 'project');
      writeProjectFixture(projectRoot);
      const registered = await api(`/v1/projects/${encodeURIComponent(projectId)}/code`, {
        method: 'PUT',
        body: JSON.stringify({ root: projectRoot, languages: ['python'] }),
      });
      expect(registered.status).toBe(200);
      const indexed = await api(`/v1/projects/${encodeURIComponent(projectId)}/code/index`, {
        method: 'POST',
      });
      expect(indexed.status).toBe(200);
      const indexBody = (await indexed.json()) as {
        counts: { discovered: number; symbols: number; edges: number };
      };
      expect(indexBody.counts.discovered).toBe(2);
      expect(indexBody.counts.symbols).toBeGreaterThan(0);
      codeSymbols = indexBody.counts.symbols;
      codeEdges = indexBody.counts.edges;

      const verdict = await api('/v1/advisor/evaluate', {
        method: 'POST',
        body: JSON.stringify({
          project_id: projectId,
          question: `Should we keep WAL mode for e2e ${runId()}?`,
          alternatives: [{ id: 'a1', title: 'Keep WAL mode', description: 'Already tested' }],
        }),
      });
      expect(verdict.status).toBe(200);
      const verdictBody = (await verdict.json()) as { verdict_id: string; status: string };
      expect(verdictBody.status).toBe('PROPOSED');

      const sessionId = `sess-${runId()}`;
      const capture = await api('/v1/capture/events', {
        method: 'POST',
        body: JSON.stringify({
          project_id: projectId,
          events: [
            {
              session_id: sessionId,
              source: 'pi',
              seq: 0,
              event_type: 'SESSION_STARTED',
              occurred_at: '2026-02-03T12:00:00+00:00',
              harness: 'pi',
              actor: 'developer',
            },
            {
              session_id: sessionId,
              source: 'pi',
              seq: 1,
              event_type: 'SESSION_ENDED',
              occurred_at: '2026-02-03T12:01:00+00:00',
              harness: 'pi',
              actor: 'developer',
            },
          ],
        }),
      });
      expect(capture.status).toBe(200);
      const captureBody = (await capture.json()) as { accepted: number };
      expect(captureBody.accepted).toBe(2);
    }

    beforeAll(async () => {
      port = await freePort();
      baseUrl = `http://127.0.0.1:${port}`;
      tempDir = mkdtempSync(join(tmpdir(), 'mnemora-web-e2e-'));
      dbPath = join(tempDir, 'db', 'mnemora.db');
      evalDir = join(tempDir, 'evaluation');
      mkdirSync(join(tempDir, 'db'), { recursive: true });
      mkdirSync(evalDir, { recursive: true });
      token = `e2e${randomBytes(16).toString('hex')}`;
      tenant = `tenant-e2e-${runId()}`;
      memoryToken = runId();
      memoryContents = [
        `e2e memory alpha deploy uses wal mode ${memoryToken}`,
        `e2e memory beta release checklist requires backup ${memoryToken}`,
        `e2e memory gamma rollback plan uses snapshot ${memoryToken}`,
      ];
      generateEvaluationReport();
      await startBackend();
      await seedBackend();
      setConsoleEnv();
    });

    afterAll(async () => {
      await stopBackend();
      restoreConsoleEnv();
      if (tempDir !== '') rmSync(tempDir, { recursive: true, force: true });
    });

    it('renders real console pages, leaks no token and calls only the explore POST', async () => {
      const requests: RecordedRequest[] = [];
      const originalFetch = globalThis.fetch;
      const recordingFetch: typeof fetch = async (input, init) => {
        const url =
          typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
        const method = (
          init?.method ?? (input instanceof Request ? input.method : 'GET')
        ).toUpperCase();
        const headers = new Headers(
          init?.headers ?? (input instanceof Request ? input.headers : undefined),
        );
        requests.push({ method, url, authorization: headers.get('authorization') });
        return originalFetch(input, init);
      };
      globalThis.fetch = recordingFetch;
      try {
        const client = new BackendClient({
          env: { MNEMORA_URL: baseUrl, MNEMORA_API_TOKEN: token },
        });
        const overview = await client.getOverview();
        expect(overview.memory_total).toBe(3);

        const dashboardHtml = renderServerElement(await HomePage());
        const projectsHtml = renderServerElement(
          await ProjectsPage({ searchParams: Promise.resolve({}) }),
        );
        const projectIndexHtml = renderServerElement(
          await ProjectDetailPage({ params: Promise.resolve({ id: projectId }) }),
        );
        const memoriesHtml = renderServerElement(
          await MemoriesPage({ searchParams: Promise.resolve({ project: projectId }) }),
        );
        const searchHtml = renderServerElement(
          await MemoriesPage({
            searchParams: Promise.resolve({
              project: projectId,
              q: memoryToken,
              state: 'CANDIDATE',
            }),
          }),
        );
        const memoryDetailHtml = renderServerElement(
          await MemoryDetailPage({
            params: Promise.resolve({ id: memoryIds[0]! }),
            searchParams: Promise.resolve({ project_id: projectId }),
          }),
        );
        const codeHtml = renderServerElement(
          await CodePage({
            searchParams: Promise.resolve({ project: projectId, q: 'greet' }),
          }),
        );

        const rendered = [
          dashboardHtml,
          projectsHtml,
          projectIndexHtml,
          memoriesHtml,
          searchHtml,
          memoryDetailHtml,
          codeHtml,
        ];
        for (const html of rendered) {
          expect(html).not.toContain(token);
        }

        const dashboardText = htmlText(dashboardHtml);
        expect(dashboardText).toContain('Estado del sistema');
        expect(dashboardText).toContain('Total de memorias: 3');
        expect(dashboardText).toContain('PROJECT_MEMORY 3');
        expect(dashboardText).toContain('Sesiones de captura 1');
        expect(dashboardText).toContain('Veredictos pendientes 1');
        expect(dashboardText).toContain(evaluationGeneratedAt);
        expect(dashboardText).toContain(`memory_recall_at_5 ${evaluationRecallAt5}`);
        expect(dashboardText).toContain(`peak_rss_mb ${evaluationPeakRss}`);
        expect(dashboardText).toContain('crashed 0');

        const projectsText = htmlText(projectsHtml);
        expect(projectsText).toContain(`${projectId} 3 2 ${codeSymbols} 1 1`);

        const projectIndexText = htmlText(projectIndexHtml);
        expect(projectIndexText).toContain(projectId);
        expect(projectIndexText).toContain('Registrado Sí');
        expect(projectIndexText).toContain('Archivos 2');
        expect(projectIndexText).toContain(`Símbolos ${codeSymbols}`);
        expect(projectIndexText).toContain(`Aristas ${codeEdges}`);
        expect(projectIndexText).toContain('python 2');

        const memoriesText = htmlText(memoriesHtml);
        expect(memoriesText).toContain(memoryIds[0]!);
        expect(memoriesText).toContain(memoryContents[0]!);
        expect(memoriesText).toContain('CANDIDATE');

        const searchText = htmlText(searchHtml);
        expect(searchText).toContain(memoryIds[0]!);
        expect(searchText).toContain(memoryContents[0]!);

        const memoryDetailText = htmlText(memoryDetailHtml);
        expect(memoryDetailText).toContain(`Memoria ${memoryIds[0]!}`);
        expect(memoryDetailText).toContain(memoryContents[0]!);
        expect(memoryDetailText).toContain('PROJECT_MEMORY');

        const codeText = htmlText(codeHtml);
        expect(codeText).toContain('Resultados de exploración');
        expect(codeText).toContain('def greet');

        for (const request of requests) {
          expect(request.authorization).toBe(`Bearer ${token}`);
          expect(request.url).not.toContain(token);
        }
        const nonGet = requests.filter((request) => request.method !== 'GET');
        expect(nonGet).toHaveLength(1);
        expect(nonGet[0]?.method).toBe('POST');
        expect(new URL(nonGet[0]!.url).pathname).toBe(
          `/v1/projects/${encodeURIComponent(projectId)}/code/explore`,
        );
      } finally {
        globalThis.fetch = originalFetch;
      }
    });

    it('renders a degraded state without the backend and recovers on the same database', async () => {
      await stopBackend();
      const degradedHtml = renderServerElement(await HomePage());
      const degradedText = htmlText(degradedHtml);
      expect(degradedText).toContain('Backend no disponible');
      expect(degradedText).toContain('Motivo: unavailable');
      expect(degradedHtml).not.toContain(token);

      await startBackend();
      await waitFor('backend recovered', async () => {
        try {
          const response = await fetch(`${baseUrl}/ready`, {
            signal: AbortSignal.timeout(1000),
          });
          return response.status === 200;
        } catch {
          return false;
        }
      });

      const recoveredHtml = renderServerElement(await HomePage());
      const recoveredText = htmlText(recoveredHtml);
      expect(recoveredText).toContain('Total de memorias: 3');
      expect(recoveredText).toContain(evaluationGeneratedAt);
      expect(recoveredHtml).not.toContain(token);

      const recoveredProjectsHtml = renderServerElement(
        await ProjectsPage({ searchParams: Promise.resolve({}) }),
      );
      expect(htmlText(recoveredProjectsHtml)).toContain(projectId);
      expect(recoveredProjectsHtml).not.toContain(token);
    });
  },
);
