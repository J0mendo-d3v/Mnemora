import { REDACTION_MARKER, redactText } from './redact';
import { systemClock, systemTimer, type Clock, type Timer } from './time';
import {
  parseAdvisorEvaluateResponse,
  parseCaptureEventsResponse,
  parseCaptureSessionListResponse,
  parseCaptureSnapshot,
  parseCodeExploreResponse,
  parseCodeGraphResponse,
  parseCodeImpactResponse,
  parseCodeSearchResponse,
  parseContextBuildResponse,
  parseDecisionResponse,
  parseMemoryDetailResponse,
  parseMemoryIngestResponse,
  parseMemorySearchResponse,
  parseReadyResponse,
  parseVerdictListResponse,
  type AdvisorEvaluateRequest,
  type AdvisorEvaluateResponse,
  type CaptureEventsRequest,
  type CaptureEventsResponse,
  type CaptureSessionListResponse,
  type CaptureSnapshot,
  type CodeExploreRequest,
  type CodeExploreResponse,
  type CodeGraphResponse,
  type CodeImpactResponse,
  type CodeSearchResponse,
  type ContextBuildRequest,
  type ContextBuildResponse,
  type DecisionOutcome,
  type DecisionResponse,
  type MemoryDetailResponse,
  type MemoryIngestRequest,
  type MemoryIngestResponse,
  type MemorySearchResponse,
  type ReadyResponse,
  type VerdictListResponse,
  type VerdictStatus,
} from './contracts';

export type FetchLike = (input: string, init: RequestInit) => Promise<Response>;

export type ClientErrorKind =
  | 'unavailable'
  | 'unauthorized'
  | 'forbidden'
  | 'invalid'
  | 'conflict'
  | 'not_found'
  | 'too_large'
  | 'protocol';

export interface ClientError {
  readonly kind: ClientErrorKind;
  readonly message: string;
  readonly status: number | null;
  readonly retryAfterMs: number | null;
}

export type Result<T, E = ClientError> =
  { readonly ok: true; readonly value: T } | { readonly ok: false; readonly error: E };

export interface ClientOptions {
  readonly baseUrl: string;
  readonly token: string | null;
  readonly projectId: string;
  readonly requestTimeoutMs?: number;
  readonly maxResponseBytes?: number;
  readonly fetch?: FetchLike;
  readonly clock?: Clock;
  readonly timer?: Timer;
}

const DEFAULT_REQUEST_TIMEOUT_MS = 2000;
const DEFAULT_MAX_RESPONSE_BYTES = 1024 * 1024;
const MAX_RETRY_AFTER_MS = 30000;

type BodyRead =
  | { readonly ok: true; readonly text: string }
  | { readonly ok: false; readonly reason: 'too_large' | 'aborted' };

function fail(
  kind: ClientErrorKind,
  message: string,
  status: number | null = null,
  retryAfterMs: number | null = null,
): Result<never, ClientError> {
  return { ok: false, error: { kind, message, status, retryAfterMs } };
}

function stripTenant(value: object): Record<string, unknown> {
  const copy = { ...(value as Record<string, unknown>) };
  delete copy.tenant_id;
  return copy;
}

function defaultFetch(input: string, init: RequestInit): Promise<Response> {
  return globalThis.fetch(input, init);
}

export class MnemoraClient {
  readonly baseUrl: string;
  readonly projectId: string;
  readonly clock: Clock;
  private readonly token: string | null;
  private readonly requestTimeoutMs: number;
  private readonly maxResponseBytes: number;
  private readonly fetchImpl: FetchLike;
  private readonly timer: Timer;

  constructor(options: ClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '');
    this.token = options.token;
    this.projectId = options.projectId;
    this.requestTimeoutMs = options.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
    this.maxResponseBytes = options.maxResponseBytes ?? DEFAULT_MAX_RESPONSE_BYTES;
    this.fetchImpl = options.fetch ?? defaultFetch;
    this.clock = options.clock ?? systemClock;
    this.timer = options.timer ?? systemTimer;
  }

  ready(): Promise<Result<ReadyResponse>> {
    return this.request('GET', '/ready', {}, undefined, parseReadyResponse);
  }

  postCaptureEvents(batch: CaptureEventsRequest): Promise<Result<CaptureEventsResponse>> {
    const body = {
      project_id: batch.project_id,
      events: batch.events.map((event) => stripTenant(event)),
    };
    return this.request('POST', '/v1/capture/events', {}, body, parseCaptureEventsResponse);
  }

  getSnapshot(sessionId: string): Promise<Result<CaptureSnapshot>> {
    const path = `/v1/capture/sessions/${encodeURIComponent(sessionId)}/snapshot`;
    return this.request(
      'GET',
      path,
      { project_id: this.projectId },
      undefined,
      parseCaptureSnapshot,
    );
  }

  listSessions(limit?: number, offset?: number): Promise<Result<CaptureSessionListResponse>> {
    return this.request(
      'GET',
      '/v1/capture/sessions',
      { project_id: this.projectId, limit, offset },
      undefined,
      parseCaptureSessionListResponse,
    );
  }

  memorySearch(q: string, limit?: number): Promise<Result<MemorySearchResponse>> {
    return this.request(
      'GET',
      '/v1/memory/search',
      { project_id: this.projectId, q, limit },
      undefined,
      parseMemorySearchResponse,
    );
  }

  memoryGet(id: string): Promise<Result<MemoryDetailResponse>> {
    return this.request(
      'GET',
      `/v1/memory/${encodeURIComponent(id)}`,
      { project_id: this.projectId },
      undefined,
      parseMemoryDetailResponse,
    );
  }

  memoryIngest(observation: MemoryIngestRequest): Promise<Result<MemoryIngestResponse>> {
    return this.request(
      'POST',
      '/v1/memory/ingest',
      {},
      stripTenant(observation),
      parseMemoryIngestResponse,
    );
  }

  codeExplore(args: CodeExploreRequest): Promise<Result<CodeExploreResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/explore`;
    return this.request('POST', path, {}, stripTenant(args), parseCodeExploreResponse);
  }

  codeSearch(q: string, limit?: number, pathPrefix?: string): Promise<Result<CodeSearchResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/search`;
    return this.request(
      'GET',
      path,
      { q, limit, path_prefix: pathPrefix },
      undefined,
      parseCodeSearchResponse,
    );
  }

  codeCallers(symbol: string, maxNodes?: number): Promise<Result<CodeGraphResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/callers`;
    return this.request(
      'GET',
      path,
      { qualified_name: symbol, max_nodes: maxNodes },
      undefined,
      parseCodeGraphResponse,
    );
  }

  codeCallees(symbol: string, maxNodes?: number): Promise<Result<CodeGraphResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/callees`;
    return this.request(
      'GET',
      path,
      { qualified_name: symbol, max_nodes: maxNodes },
      undefined,
      parseCodeGraphResponse,
    );
  }

  codeImpact(symbol: string, maxNodes?: number): Promise<Result<CodeImpactResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/impact`;
    return this.request(
      'GET',
      path,
      { qualified_name: symbol, max_nodes: maxNodes },
      undefined,
      parseCodeImpactResponse,
    );
  }

  contextBuild(args: ContextBuildRequest): Promise<Result<ContextBuildResponse>> {
    return this.request(
      'POST',
      '/v1/context/build',
      {},
      stripTenant(args),
      parseContextBuildResponse,
    );
  }

  advisorEvaluate(args: AdvisorEvaluateRequest): Promise<Result<AdvisorEvaluateResponse>> {
    return this.request(
      'POST',
      '/v1/advisor/evaluate',
      {},
      stripTenant(args),
      parseAdvisorEvaluateResponse,
    );
  }

  advisorListVerdicts(
    status: VerdictStatus | null = null,
    limit?: number,
  ): Promise<Result<VerdictListResponse>> {
    return this.request(
      'GET',
      '/v1/advisor/verdicts',
      {
        project_id: this.projectId,
        status: status === null ? undefined : status,
        limit,
      },
      undefined,
      parseVerdictListResponse,
    );
  }

  advisorDecide(
    id: string,
    outcome: DecisionOutcome,
    reason: string,
  ): Promise<Result<DecisionResponse>> {
    return this.request(
      'POST',
      `/v1/advisor/verdicts/${encodeURIComponent(id)}/decision`,
      { project_id: this.projectId },
      { outcome, reason },
      parseDecisionResponse,
    );
  }

  private sanitizeDetail(raw: string): string {
    let text = raw;
    if (this.token !== null) text = text.split(this.token).join(REDACTION_MARKER);
    text = redactText(text).text;
    text = text
      .replace(/[\x00-\x1f\x7f]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (text.length > 200) text = text.slice(0, 200).trimEnd();
    return text;
  }

  private parseInvalidDetail(raw: string): string {
    try {
      const parsed: unknown = JSON.parse(raw);
      if (
        typeof parsed === 'object' &&
        parsed !== null &&
        typeof (parsed as Record<string, unknown>).detail === 'string'
      ) {
        const detail = this.sanitizeDetail((parsed as Record<string, unknown>).detail as string);
        if (detail !== '') return detail;
      }
    } catch {
      // Fall through to the generic invalid message.
    }
    return 'invalid request';
  }

  private parseRetryAfter(raw: string | null): number | null {
    if (raw === null) return null;
    const trimmed = raw.trim();
    if (/^\d+$/.test(trimmed)) {
      const seconds = Number(trimmed);
      if (!Number.isFinite(seconds)) return null;
      return Math.min(MAX_RETRY_AFTER_MS, seconds * 1000);
    }
    const at = Date.parse(trimmed);
    if (Number.isNaN(at)) return null;
    const delta = at - this.clock.now();
    if (delta <= 0) return 0;
    return Math.min(MAX_RETRY_AFTER_MS, delta);
  }

  private async readBody(response: Response, controller: AbortController): Promise<BodyRead> {
    const body = response.body;
    if (body === null) return { ok: true, text: '' };
    const reader = body.getReader();
    const chunks: Uint8Array[] = [];
    let total = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value !== undefined) {
          total += value.byteLength;
          if (total > this.maxResponseBytes) {
            await reader.cancel().catch(() => undefined);
            controller.abort();
            return { ok: false, reason: 'too_large' };
          }
          chunks.push(value);
        }
      }
    } catch {
      return { ok: false, reason: 'aborted' };
    }
    const bytes = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return { ok: true, text: new TextDecoder().decode(bytes) };
  }

  private async request<T>(
    method: 'GET' | 'POST',
    path: string,
    query: Readonly<Record<string, string | number | undefined>>,
    body: unknown,
    parse: (value: unknown) => T | null,
  ): Promise<Result<T>> {
    const controller = new AbortController();
    let timedOut = false;
    let timerStarted = false;
    let timerHandle: unknown;
    try {
      const url = new URL(`${this.baseUrl}${path}`);
      for (const [key, value] of Object.entries(query)) {
        if (value !== undefined) url.searchParams.set(key, String(value));
      }
      const headers: Record<string, string> = { Accept: 'application/json' };
      const init: RequestInit = { method, headers, signal: controller.signal };
      if (body !== undefined) {
        headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(body);
      }
      if (this.token !== null) headers.Authorization = `Bearer ${this.token}`;

      timerHandle = this.timer.setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, this.requestTimeoutMs);
      timerStarted = true;

      let response: Response;
      try {
        response = await this.fetchImpl(url.toString(), init);
      } catch {
        if (timedOut) return fail('unavailable', 'request timed out');
        return fail('unavailable', 'network error');
      }

      const read = await this.readBody(response, controller);
      if (!read.ok) {
        if (read.reason === 'too_large') {
          return fail('too_large', 'response body exceeded limit', response.status);
        }
        if (timedOut) return fail('unavailable', 'request timed out');
        return fail('unavailable', 'network error');
      }

      const status = response.status;
      if (status >= 200 && status < 300) {
        let payload: unknown;
        try {
          payload = JSON.parse(read.text);
        } catch {
          return fail('protocol', 'invalid JSON response', status);
        }
        const parsed = parse(payload);
        if (parsed === null) return fail('protocol', 'unexpected response shape', status);
        return { ok: true, value: parsed };
      }

      if (status === 401) return fail('unauthorized', 'unauthorized', status);
      if (status === 403) return fail('forbidden', 'forbidden', status);
      if (status === 404) return fail('not_found', 'not found', status);
      if (status === 409) return fail('conflict', 'conflict', status);
      if (status === 413) return fail('too_large', 'request too large', status);
      if (status === 422) {
        return fail('invalid', this.parseInvalidDetail(read.text), status);
      }
      if (status === 408) {
        const retryAfterMs = this.parseRetryAfter(response.headers.get('retry-after'));
        return fail('unavailable', 'request timeout', status, retryAfterMs);
      }
      if (status === 425) {
        const retryAfterMs = this.parseRetryAfter(response.headers.get('retry-after'));
        return fail('unavailable', 'too early', status, retryAfterMs);
      }
      if (status === 429) {
        const retryAfterMs = this.parseRetryAfter(response.headers.get('retry-after'));
        return fail('unavailable', 'too many requests', status, retryAfterMs);
      }
      if (status === 503) {
        const retryAfterMs = this.parseRetryAfter(response.headers.get('retry-after'));
        return fail('unavailable', 'service unavailable', status, retryAfterMs);
      }
      if (status >= 500 && status < 600) {
        return fail('unavailable', 'server error', status);
      }
      return fail('protocol', `unexpected HTTP status ${status}`, status);
    } catch {
      return fail('protocol', 'request could not be completed');
    } finally {
      if (timerStarted) this.timer.clearTimeout(timerHandle);
    }
  }
}
