import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import type { components } from '@/contracts/api';
import {
  codeExploreSchema,
  memoryDetailSchema,
  memoryListSchema,
  memorySearchSchema,
  overviewSchema,
  projectIndexSchema,
  projectListSchema,
} from './schemas';

export const DEFAULT_BACKEND_URL = 'http://127.0.0.1:8000';
export const REQUEST_TIMEOUT_MS = 3000;
export const MAX_RESPONSE_BYTES = 256 * 1024;

const TOKEN_MIN_LENGTH = 16;
const TOKEN_BAD_CHARS = /[\s\x00-\x1f\x7f-\x9f]/;
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1']);
const API_TOKEN_FILENAME = 'api-token';
const HUMAN_TOKEN_FILENAME = 'human-token';

// Mirrors backend settings: `<data dir>/api-token` and `<data dir>/human-token`,
// where the data dir is the parent of MNEMORA_DATABASE_PATH or
// `~/.local/share/mnemora` by default.
function localTokenPath(env: BackendEnv, filename: string): string {
  const databasePath = env.MNEMORA_DATABASE_PATH;
  if (databasePath !== undefined) {
    return join(dirname(databasePath), filename);
  }
  const home = env.HOME !== undefined && env.HOME.trim() !== '' ? env.HOME : homedir();
  return join(home, '.local', 'share', 'mnemora', filename);
}

function readLocalToken(env: BackendEnv, filename: string): string | null {
  let raw: string;
  try {
    raw = readFileSync(localTokenPath(env, filename), 'utf8');
  } catch {
    return null;
  }
  const trimmed = raw.trim();
  return trimmed === '' ? null : trimmed;
}

function validToken(value: string): boolean {
  return value.length >= TOKEN_MIN_LENGTH && !TOKEN_BAD_CHARS.test(value);
}

type TokenResult = { readonly ok: true; readonly token: string | null } | { readonly ok: false };

function resolveToken(env: BackendEnv, envName: string, filename: string): TokenResult {
  const rawEnvToken = env[envName];
  if (rawEnvToken !== undefined) {
    return validToken(rawEnvToken) ? { ok: true, token: rawEnvToken } : { ok: false };
  }
  const fileToken = readLocalToken(env, filename);
  if (fileToken === null) return { ok: true, token: null };
  return validToken(fileToken) ? { ok: true, token: fileToken } : { ok: false };
}

type ConsoleOverview = components['schemas']['ConsoleOverviewResponse'];
type ConsoleProjectList = components['schemas']['ConsoleProjectListResponse'];
type ConsoleProjectIndex = components['schemas']['ConsoleProjectIndexResponse'];
type ConsoleMemoryList = components['schemas']['ConsoleMemoryListResponse'];
type MemorySearchResponse = components['schemas']['MemorySearchResponse'];
type MemoryDetailResponse = components['schemas']['MemoryDetailResponse'];
type CodeExploreResponse = components['schemas']['CodeExploreResponseModel'];

export type BackendErrorKind =
  | 'config'
  | 'unavailable'
  | 'timeout'
  | 'oversize'
  | 'schema'
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'invalid_request'
  | 'server'
  | 'http';

export interface BackendFailureLog {
  readonly level: 'error';
  readonly event: 'backend_failure';
  readonly endpoint: string;
  readonly status: number | null;
  readonly kind: BackendErrorKind;
  readonly issue_paths: readonly string[];
  readonly duration_ms: number;
}

export type BackendFailureLogger = (record: BackendFailureLog) => void;

function defaultFailureLogger(record: BackendFailureLog): void {
  console.error(JSON.stringify(record));
}

export class BackendError extends Error {
  readonly kind: BackendErrorKind;
  readonly status: number | null;

  constructor(kind: BackendErrorKind, status: number | null = null) {
    // The message is the kind only: URLs, tokens and backend bodies never enter errors.
    super(kind);
    this.name = 'BackendError';
    this.kind = kind;
    this.status = status;
  }
}

export interface BackendConfig {
  readonly baseUrl: string;
  readonly token: string | null;
}

export type BackendConfigResult =
  | { readonly ok: true; readonly config: BackendConfig }
  | { readonly ok: false; readonly kind: 'config' };

interface ResolvedBackendConfig extends BackendConfig {
  readonly humanToken: string | null;
}

type ResolvedBackendConfigResult =
  | { readonly ok: true; readonly config: ResolvedBackendConfig }
  | { readonly ok: false; readonly kind: 'config' };

export type UrlResult =
  { readonly ok: true; readonly baseUrl: string } | { readonly ok: false; readonly kind: 'config' };

export type BackendEnv = Record<string, string | undefined>;

export function resolveBackendUrl(raw: string): UrlResult {
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return { ok: false, kind: 'config' };
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { ok: false, kind: 'config' };
  }
  if (parsed.username !== '' || parsed.password !== '') {
    return { ok: false, kind: 'config' };
  }
  const path = parsed.pathname.replace(/\/+$/, '');
  return { ok: true, baseUrl: `${parsed.origin}${path}` };
}

function resolveBackendConfig(env: BackendEnv): ResolvedBackendConfigResult {
  const apiTokenResult = resolveToken(env, 'MNEMORA_API_TOKEN', API_TOKEN_FILENAME);
  if (!apiTokenResult.ok) {
    return { ok: false, kind: 'config' };
  }
  const token = apiTokenResult.token;
  const humanTokenResult = resolveToken(env, 'MNEMORA_HUMAN_TOKEN', HUMAN_TOKEN_FILENAME);
  if (!humanTokenResult.ok) {
    return { ok: false, kind: 'config' };
  }

  const urlResult = resolveBackendUrl(env.MNEMORA_URL ?? DEFAULT_BACKEND_URL);
  if (!urlResult.ok) {
    return { ok: false, kind: 'config' };
  }
  const parsed = new URL(urlResult.baseUrl);
  const host = parsed.hostname.replace(/^\[|\]$/g, '').toLowerCase();
  if (!LOOPBACK_HOSTS.has(host)) {
    if (env.MNEMORA_ALLOW_REMOTE !== '1') {
      return { ok: false, kind: 'config' };
    }
    if (parsed.protocol !== 'https:') {
      return { ok: false, kind: 'config' };
    }
    if (token === null) {
      return { ok: false, kind: 'config' };
    }
  }

  return {
    ok: true,
    config: { baseUrl: urlResult.baseUrl, token, humanToken: humanTokenResult.token },
  };
}

export function loadBackendConfig(env: BackendEnv = process.env): BackendConfigResult {
  const result = resolveBackendConfig(env);
  if (!result.ok) {
    return result;
  }
  return {
    ok: true,
    config: { baseUrl: result.config.baseUrl, token: result.config.token },
  };
}

type QueryValue = string | number | undefined | readonly string[];

export interface ProjectListParams {
  readonly limit?: number;
  readonly offset?: number;
}

export interface MemoryListParams {
  readonly project?: string;
  readonly state?: string;
  readonly type?: string;
  readonly limit?: number;
  readonly offset?: number;
}

export interface MemorySearchParams {
  readonly q: string;
  readonly project: string;
  readonly states?: readonly string[];
  readonly limit?: number;
  readonly offset?: number;
}

export interface BackendClientOptions {
  readonly env?: BackendEnv;
  readonly fetchImpl?: typeof fetch;
  readonly timeoutMs?: number;
  readonly maxResponseBytes?: number;
  readonly logger?: BackendFailureLogger;
}

interface ResponseSchema<T> {
  safeParse(input: unknown):
    | { readonly success: true; readonly data: T }
    | {
        readonly success: false;
        readonly error: {
          readonly issues: ReadonlyArray<{ readonly path: ReadonlyArray<PropertyKey> }>;
        };
      };
}

function mapStatus(status: number): BackendErrorKind {
  if (status === 401) return 'unauthorized';
  if (status === 403) return 'forbidden';
  if (status === 404) return 'not_found';
  if (status === 408 || status === 425 || status === 429 || status === 503) {
    return 'unavailable';
  }
  if (status >= 500) return 'server';
  if (status >= 400) return 'invalid_request';
  return 'http';
}

function buildUrl(baseUrl: string, path: string, query: Record<string, QueryValue>): string {
  const url = new URL(`${baseUrl}${path}`);
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined) continue;
    if (Array.isArray(value)) {
      for (const item of value) url.searchParams.append(key, item);
    } else {
      url.searchParams.set(key, String(value));
    }
  }
  return url.toString();
}

export class BackendClient {
  private readonly env: BackendEnv;
  private readonly fetchImpl: typeof fetch;
  private readonly timeoutMs: number;
  private readonly maxResponseBytes: number;
  private readonly logger: BackendFailureLogger;

  constructor(options: BackendClientOptions = {}) {
    this.env = options.env ?? process.env;
    this.fetchImpl = options.fetchImpl ?? fetch;
    this.timeoutMs = options.timeoutMs ?? REQUEST_TIMEOUT_MS;
    this.maxResponseBytes = options.maxResponseBytes ?? MAX_RESPONSE_BYTES;
    this.logger = options.logger ?? defaultFailureLogger;
  }

  getOverview(): Promise<ConsoleOverview> {
    return this.request(
      'GET',
      '/v1/console/overview',
      {},
      overviewSchema,
    ) as Promise<ConsoleOverview>;
  }

  listProjects(params: ProjectListParams = {}): Promise<ConsoleProjectList> {
    return this.request(
      'GET',
      '/v1/console/projects',
      { limit: params.limit, offset: params.offset },
      projectListSchema,
    ) as Promise<ConsoleProjectList>;
  }

  getProjectIndex(projectId: string): Promise<ConsoleProjectIndex> {
    return this.request(
      'GET',
      `/v1/console/projects/${encodeURIComponent(projectId)}/index`,
      {},
      projectIndexSchema,
    ) as Promise<ConsoleProjectIndex>;
  }

  listMemories(params: MemoryListParams = {}): Promise<ConsoleMemoryList> {
    return this.request(
      'GET',
      '/v1/console/memories',
      {
        project_id: params.project,
        state: params.state,
        type: params.type,
        limit: params.limit,
        offset: params.offset,
      },
      memoryListSchema,
    ) as Promise<ConsoleMemoryList>;
  }

  searchMemories(params: MemorySearchParams): Promise<MemorySearchResponse> {
    return this.request(
      'GET',
      '/v1/memory/search',
      {
        q: params.q,
        project_id: params.project,
        states: params.states,
        limit: params.limit,
        offset: params.offset,
      },
      memorySearchSchema,
    ) as Promise<MemorySearchResponse>;
  }

  getMemory(memoryId: string, projectId: string): Promise<MemoryDetailResponse> {
    return this.request(
      'GET',
      `/v1/memory/${encodeURIComponent(memoryId)}`,
      { project_id: projectId },
      memoryDetailSchema,
    ) as Promise<MemoryDetailResponse>;
  }

  exploreCode(projectId: string, query: string): Promise<CodeExploreResponse> {
    // The existing code explore endpoint is a read-only query exposed as POST by its contract.
    return this.request(
      'POST',
      `/v1/projects/${encodeURIComponent(projectId)}/code/explore`,
      {},
      codeExploreSchema,
      {
        query,
        max_bytes: 65536,
        max_chars: 8000,
        max_depth: 2,
        max_edges: 500,
        max_nodes: 200,
        max_snippet_lines: 40,
        max_snippets: 20,
        unresolved_limit: 100,
      },
    ) as Promise<CodeExploreResponse>;
  }

  private logFailure(
    path: string,
    error: BackendError,
    issuePaths: readonly string[],
    startedAt: number,
  ): void {
    this.logger({
      level: 'error',
      event: 'backend_failure',
      endpoint: path,
      status: error.status,
      kind: error.kind,
      issue_paths: issuePaths,
      duration_ms: Math.max(0, Date.now() - startedAt),
    });
  }

  private async request<T>(
    method: 'GET' | 'POST',
    path: string,
    query: Record<string, QueryValue>,
    schema: ResponseSchema<T>,
    body?: unknown,
  ): Promise<T> {
    const startedAt = Date.now();
    const configResult = resolveBackendConfig(this.env);
    if (!configResult.ok) {
      const error = new BackendError('config');
      this.logFailure(path, error, [], startedAt);
      throw error;
    }
    const { baseUrl, token, humanToken } = configResult.config;
    const url = buildUrl(baseUrl, path, query);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (token !== null) {
      headers.Authorization = `Bearer ${token}`;
    }
    if (humanToken !== null) {
      headers['X-Mnemora-Human'] = humanToken;
    }
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    const init: RequestInit = {
      method,
      headers,
      signal: controller.signal,
      redirect: 'error',
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    };

    let issuePaths: string[] = [];
    try {
      const response = await this.fetchImpl(url, init);
      if (!response.ok) {
        await response.body?.cancel().catch(() => undefined);
        throw new BackendError(mapStatus(response.status), response.status);
      }
      const text = await this.readBounded(response);
      let json: unknown;
      try {
        json = JSON.parse(text);
      } catch {
        throw new BackendError('schema', response.status);
      }
      const parsed = schema.safeParse(json);
      if (!parsed.success) {
        issuePaths = parsed.error.issues.map((issue) => issue.path.map(String).join('.'));
        throw new BackendError('schema', response.status);
      }
      return parsed.data;
    } catch (error) {
      let backendError: BackendError;
      if (error instanceof BackendError) {
        backendError = error;
      } else if (
        controller.signal.aborted ||
        (error instanceof Error && error.name === 'AbortError')
      ) {
        backendError = new BackendError('timeout');
      } else {
        backendError = new BackendError('unavailable');
      }
      this.logFailure(path, backendError, issuePaths, startedAt);
      throw backendError;
    } finally {
      clearTimeout(timer);
    }
  }

  private async readBounded(response: Response): Promise<string> {
    const declared = response.headers.get('content-length');
    if (declared !== null) {
      const length = Number(declared);
      if (Number.isFinite(length) && length > this.maxResponseBytes) {
        throw new BackendError('oversize');
      }
    }
    if (!response.body) {
      const text = await response.text();
      if (new TextEncoder().encode(text).byteLength > this.maxResponseBytes) {
        throw new BackendError('oversize');
      }
      return text;
    }
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let total = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value) {
          total += value.byteLength;
          if (total > this.maxResponseBytes) {
            await reader.cancel().catch(() => undefined);
            throw new BackendError('oversize');
          }
          chunks.push(value);
        }
      }
    } finally {
      reader.releaseLock();
    }
    const combined = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      combined.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return new TextDecoder().decode(combined);
  }
}

export function getBackendClient(env: BackendEnv = process.env): BackendClient {
  return new BackendClient({ env });
}
