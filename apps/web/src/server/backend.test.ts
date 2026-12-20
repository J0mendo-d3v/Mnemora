// @vitest-environment node
import { describe, expect, it, vi } from 'vitest';
import {
  BackendClient,
  BackendError,
  loadBackendConfig,
  type BackendErrorKind,
  resolveBackendUrl,
} from './backend';
import {
  codeExploreFixture,
  memoryDetailFixture,
  memorySearchFixture,
  memoriesFixture,
  overviewFixture,
  projectIndexFixture,
  projectsFixture,
} from '@/test/fixtures';

const TOKEN = 'test-token-1234567890';
const BASE_ENV = { MNEMORA_URL: 'http://127.0.0.1:8000', MNEMORA_API_TOKEN: TOKEN };

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function fakeFetch(response: Response | (() => Promise<Response>)) {
  return vi.fn<typeof fetch>(async () => (typeof response === 'function' ? response() : response));
}

async function expectKind(
  promise: Promise<unknown>,
  kind: BackendErrorKind,
): Promise<BackendError> {
  let caught: unknown;
  try {
    await promise;
  } catch (error) {
    caught = error;
  }
  expect(caught).toBeInstanceOf(BackendError);
  const backendError = caught as BackendError;
  expect(backendError.kind).toBe(kind);
  expect(backendError.message).not.toContain(TOKEN);
  return backendError;
}

describe('backend config', () => {
  it('defaults to loopback without a token', () => {
    const result = loadBackendConfig({});
    expect(result).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: null },
    });
  });

  it('allows loopback http with a valid token', () => {
    const result = loadBackendConfig(BASE_ENV);
    expect(result).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: TOKEN },
    });
  });

  it('refuses remote hosts without MNEMORA_ALLOW_REMOTE=1', () => {
    expect(
      loadBackendConfig({ MNEMORA_URL: 'https://api.example.test', MNEMORA_API_TOKEN: TOKEN }),
    ).toEqual({ ok: false, kind: 'config' });
  });

  it('refuses remote plain http even with remote access and a token', () => {
    expect(
      loadBackendConfig({
        MNEMORA_URL: 'http://api.example.test',
        MNEMORA_ALLOW_REMOTE: '1',
        MNEMORA_API_TOKEN: TOKEN,
      }),
    ).toEqual({ ok: false, kind: 'config' });
  });

  it('refuses remote https without a token', () => {
    expect(
      loadBackendConfig({
        MNEMORA_URL: 'https://api.example.test',
        MNEMORA_ALLOW_REMOTE: '1',
      }),
    ).toEqual({ ok: false, kind: 'config' });
  });

  it('accepts remote https with MNEMORA_ALLOW_REMOTE=1 and a token', () => {
    expect(
      loadBackendConfig({
        MNEMORA_URL: 'https://api.example.test/base/',
        MNEMORA_ALLOW_REMOTE: '1',
        MNEMORA_API_TOKEN: TOKEN,
      }),
    ).toEqual({
      ok: true,
      config: { baseUrl: 'https://api.example.test/base', token: TOKEN },
    });
  });

  it('refuses URLs with credentials and invalid tokens without echoing them', () => {
    expect(resolveBackendUrl('http://user:secret@127.0.0.1:8000')).toEqual({
      ok: false,
      kind: 'config',
    });
    expect(resolveBackendUrl('ftp://127.0.0.1:8000')).toEqual({ ok: false, kind: 'config' });
    expect(resolveBackendUrl('not a url')).toEqual({ ok: false, kind: 'config' });
    expect(loadBackendConfig({ MNEMORA_API_TOKEN: 'short' })).toEqual({
      ok: false,
      kind: 'config',
    });
    expect(loadBackendConfig({ MNEMORA_API_TOKEN: 'bad token with spaces' })).toEqual({
      ok: false,
      kind: 'config',
    });
  });
});

describe('BackendClient requests', () => {
  it('parses a successful overview and sends the token only as a bearer header', async () => {
    const fetchImpl = fakeFetch(jsonResponse(overviewFixture));
    const client = new BackendClient({ env: BASE_ENV, fetchImpl });

    await expect(client.getOverview()).resolves.toEqual(overviewFixture);

    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const [url, init] = fetchImpl.mock.calls[0]!;
    expect(String(url)).toBe('http://127.0.0.1:8000/v1/console/overview');
    expect(String(url)).not.toContain(TOKEN);
    expect(init?.method).toBe('GET');
    expect(init?.headers).toMatchObject({ Authorization: `Bearer ${TOKEN}` });
  });

  it('encodes paths and query parameters for console, memory and explore calls', async () => {
    const fetchImpl = fakeFetch(jsonResponse(projectsFixture));
    const client = new BackendClient({ env: BASE_ENV, fetchImpl });
    await client.listProjects({ limit: 20, offset: 40 });
    expect(String(fetchImpl.mock.calls[0]![0])).toBe(
      'http://127.0.0.1:8000/v1/console/projects?limit=20&offset=40',
    );

    fetchImpl.mockResolvedValueOnce(jsonResponse(projectIndexFixture));
    await client.getProjectIndex('proj alpha/1');
    expect(String(fetchImpl.mock.calls[1]![0])).toBe(
      'http://127.0.0.1:8000/v1/console/projects/proj%20alpha%2F1/index',
    );

    fetchImpl.mockResolvedValueOnce(jsonResponse(memoriesFixture));
    await client.listMemories({
      project: 'proj-alpha',
      state: 'ACTIVE',
      type: 'PROJECT_MEMORY',
      limit: 10,
      offset: 20,
    });
    expect(String(fetchImpl.mock.calls[2]![0])).toBe(
      'http://127.0.0.1:8000/v1/console/memories?project_id=proj-alpha&state=ACTIVE&type=PROJECT_MEMORY&limit=10&offset=20',
    );

    fetchImpl.mockResolvedValueOnce(jsonResponse(memorySearchFixture));
    await client.searchMemories({
      q: 'wal mode',
      project: 'proj-alpha',
      states: ['ACTIVE', 'CANDIDATE'],
      limit: 20,
      offset: 0,
    });
    expect(String(fetchImpl.mock.calls[3]![0])).toBe(
      'http://127.0.0.1:8000/v1/memory/search?q=wal+mode&project_id=proj-alpha&states=ACTIVE&states=CANDIDATE&limit=20&offset=0',
    );

    fetchImpl.mockResolvedValueOnce(jsonResponse(memoryDetailFixture));
    await client.getMemory('memory 1', 'proj-alpha');
    expect(String(fetchImpl.mock.calls[4]![0])).toBe(
      'http://127.0.0.1:8000/v1/memory/memory%201?project_id=proj-alpha',
    );

    fetchImpl.mockResolvedValueOnce(jsonResponse(codeExploreFixture));
    await client.exploreCode('proj-alpha', 'UserService');
    const [exploreUrl, exploreInit] = fetchImpl.mock.calls[5]!;
    expect(String(exploreUrl)).toBe('http://127.0.0.1:8000/v1/projects/proj-alpha/code/explore');
    expect(exploreInit?.method).toBe('POST');
    expect(JSON.parse(String(exploreInit?.body))).toMatchObject({
      query: 'UserService',
      max_bytes: 65536,
    });
  });

  it('maps timeout to a typed timeout error', async () => {
    const fetchImpl = (() =>
      new Promise<Response>((_resolve, reject) => {
        const signal = fetchImplSignal;
        signal.addEventListener('abort', () => {
          reject(new DOMException('Aborted', 'AbortError'));
        });
      })) as unknown as typeof fetch;
    let fetchImplSignal = new AbortController().signal;
    const wrapped = ((input: RequestInfo | URL, init?: RequestInit) => {
      fetchImplSignal = init?.signal ?? new AbortController().signal;
      return fetchImpl(input, init);
    }) as typeof fetch;
    const client = new BackendClient({ env: BASE_ENV, fetchImpl: wrapped, timeoutMs: 15 });

    await expectKind(client.getOverview(), 'timeout');
  });

  it('rejects oversized responses without parsing them', async () => {
    const fetchImpl = fakeFetch(new Response('x'.repeat(300 * 1024), { status: 200 }));
    const client = new BackendClient({ env: BASE_ENV, fetchImpl });

    await expectKind(client.getOverview(), 'oversize');
  });

  it('maps schema mismatches and invalid JSON to a typed schema error', async () => {
    const fetchImpl = fakeFetch(jsonResponse({ unexpected: true }));
    const client = new BackendClient({ env: BASE_ENV, fetchImpl });
    await expectKind(client.getOverview(), 'schema');

    fetchImpl.mockResolvedValueOnce(new Response('not json', { status: 200 }));
    await expectKind(client.getOverview(), 'schema');
  });

  it.each([
    [401, 'unauthorized'],
    [403, 'forbidden'],
    [404, 'not_found'],
    [422, 'invalid_request'],
    [500, 'server'],
    [503, 'unavailable'],
  ] as const)('maps HTTP %s to %s without leaking the token', async (status, kind) => {
    const fetchImpl = fakeFetch(jsonResponse({ detail: `failure for ${TOKEN}` }, status));
    const client = new BackendClient({ env: BASE_ENV, fetchImpl });
    await expectKind(client.getOverview(), kind);
  });

  it('maps network failures to unavailable and config failures to config', async () => {
    const fetchImpl = vi.fn<typeof fetch>(async () => {
      throw new TypeError('connection refused');
    });
    const client = new BackendClient({ env: BASE_ENV, fetchImpl });
    await expectKind(client.getOverview(), 'unavailable');

    const misconfigured = new BackendClient({
      env: { MNEMORA_URL: 'https://api.example.test' },
      fetchImpl,
    });
    await expectKind(misconfigured.getOverview(), 'config');
  });

  it('logs nothing on success and never logs the token, query values or response bodies', async () => {
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => {});
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    try {
      const fetchImpl = fakeFetch(jsonResponse(overviewFixture));
      const client = new BackendClient({ env: BASE_ENV, fetchImpl });
      await client.getOverview();
      expect(logSpy).not.toHaveBeenCalled();
      expect(errorSpy).not.toHaveBeenCalled();
      expect(warnSpy).not.toHaveBeenCalled();
    } finally {
      logSpy.mockRestore();
      errorSpy.mockRestore();
      warnSpy.mockRestore();
    }
  });

  it('logs one structured JSON line on every backend failure without token or query values', async () => {
    const logger = vi.fn();
    const fetchImpl = fakeFetch(jsonResponse({ detail: `failure for ${TOKEN}` }, 500));
    const client = new BackendClient({ env: BASE_ENV, fetchImpl, logger });

    await expectKind(
      client.searchMemories({ q: 'private query value', project: 'proj-alpha' }),
      'server',
    );

    expect(logger).toHaveBeenCalledTimes(1);
    const record = logger.mock.calls[0]![0];
    expect(record).toMatchObject({
      endpoint: '/v1/memory/search',
      status: 500,
      kind: 'server',
      issue_paths: [],
    });
    expect(typeof record.duration_ms).toBe('number');
    const line = JSON.stringify(record);
    expect(line).not.toContain(TOKEN);
    expect(line).not.toContain('private query value');
    expect(line).not.toContain('proj-alpha');
    expect(line).not.toContain('failure for');
  });

  it('writes the structured failure line to console.error by default', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const fetchImpl = fakeFetch(jsonResponse({ detail: TOKEN }, 500));
      const client = new BackendClient({ env: BASE_ENV, fetchImpl });
      await expectKind(client.getOverview(), 'server');

      expect(errorSpy).toHaveBeenCalledTimes(1);
      const line = String(errorSpy.mock.calls[0]![0]);
      const record = JSON.parse(line);
      expect(record).toMatchObject({
        endpoint: '/v1/console/overview',
        status: 500,
        kind: 'server',
        issue_paths: [],
      });
      expect(typeof record.duration_ms).toBe('number');
      expect(line).not.toContain(TOKEN);
    } finally {
      errorSpy.mockRestore();
    }
  });

  it('logs zod issue paths without response values on schema failures', async () => {
    const logger = vi.fn();
    const payload = {
      ...overviewFixture,
      memory_total: 'secret-value-should-not-log',
      health: { status: 123, uptime_seconds: -1 },
    };
    const client = new BackendClient({
      env: BASE_ENV,
      fetchImpl: fakeFetch(jsonResponse(payload)),
      logger,
    });

    await expectKind(client.getOverview(), 'schema');

    expect(logger).toHaveBeenCalledTimes(1);
    const record = logger.mock.calls[0]![0];
    expect(record.kind).toBe('schema');
    expect(record.status).toBe(200);
    expect(record.issue_paths).toEqual(
      expect.arrayContaining(['memory_total', 'health.status', 'health.uptime_seconds']),
    );
    const line = JSON.stringify(record);
    expect(line).not.toContain('secret-value-should-not-log');
    expect(line).not.toContain(TOKEN);
  });

  it('accepts unknown backend enum values instead of degrading the response', async () => {
    const fetchImpl = vi.fn<typeof fetch>();
    const client = new BackendClient({ env: BASE_ENV, fetchImpl });

    fetchImpl.mockResolvedValueOnce(
      jsonResponse({
        ...overviewFixture,
        health: { status: 'DEGRADED', uptime_seconds: 1 },
        readiness: { status: 'not_ready', reason: 'future_reason', migrations: 1 },
      }),
    );
    await expect(client.getOverview()).resolves.toMatchObject({
      health: { status: 'DEGRADED' },
      readiness: { reason: 'future_reason' },
    });

    fetchImpl.mockResolvedValueOnce(
      jsonResponse({
        ...memoryDetailFixture,
        state: 'ARCHIVED_FUTURE',
        memory_type: 'FUTURE_TYPE',
      }),
    );
    await expect(client.getMemory('memory-1', 'proj-alpha')).resolves.toMatchObject({
      state: 'ARCHIVED_FUTURE',
      memory_type: 'FUTURE_TYPE',
    });

    fetchImpl.mockResolvedValueOnce(
      jsonResponse({
        ...projectIndexFixture,
        languages: [{ language: 'rust', files: 1 }],
        freshness: { ...projectIndexFixture.freshness!, status: 'STALE_FUTURE' },
      }),
    );
    await expect(client.getProjectIndex('proj-alpha')).resolves.toMatchObject({
      languages: [{ language: 'rust', files: 1 }],
      freshness: { status: 'STALE_FUTURE' },
    });

    fetchImpl.mockResolvedValueOnce(
      jsonResponse({
        ...codeExploreFixture,
        evidence: [
          {
            confidence: 'FUTURE_CONFIDENCE',
            evidence_source: 'static',
            file_path: 'src/app.py',
            ref_end_line: 1,
            ref_start_line: 1,
            relation_kind: 'FUTURE_EDGE_KIND',
            source: 'app.a',
            strategy: 'future_strategy',
            target: 'app.b',
          },
        ],
      }),
    );
    await expect(client.exploreCode('proj-alpha', 'UserService')).resolves.toMatchObject({
      evidence: [{ relation_kind: 'FUTURE_EDGE_KIND' }],
    });
  });
});
