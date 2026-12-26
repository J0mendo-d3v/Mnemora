import { REDACTION_MARKER, redactText } from './redact';
import { systemClock, systemTimer, type Clock, type Timer } from './time';
import {
  parseAdvisorEvaluateResponse,
  parseCaptureEventsResponse,
  parseCaptureSessionListResponse,
  parseCaptureSnapshot,
  parseCodeEvidenceValidation,
  parseCodeExploreResponse,
  parseCodeGraphResponse,
  parseCodeGuideResponse,
  parseCodeImpactResponse,
  parseCodeProjectRegistration,
  parseCodeProjectStatus,
  parseCodeSearchResponse,
  parseCodeSyncResult,
  parseContextBuildResponse,
  parseCuratorModelDraftResponse,
  parseCuratorModelRequestResponse,
  parseDecisionResponse,
  parseFirstTurnSignalResponse,
  parseMemoryDetailResponse,
  parseMemoryHistoryResponse,
  parseMemoryIngestResponse,
  parseMemoryOriginDeleteResponse,
  parseMemorySearchResponse,
  parseMemorySessionIndexResponse,
  parseProposalDecisionResponse,
  parseProposalListResponse,
  parseProposalResponse,
  parseReadyResponse,
  parseSpendEntriesResponse,
  parseTier2ConfigResponse,
  parseTier2DigestResponse,
  parseVerdictListResponse,
  type AdvisorEvaluateRequest,
  type AdvisorEvaluateResponse,
  type CaptureEventsRequest,
  type CaptureEventsResponse,
  type CaptureSessionListResponse,
  type CaptureSnapshot,
  type CodeEvidenceValidation,
  type CodeEvidenceValidationRequest,
  type CodeExploreRequest,
  type CodeExploreResponse,
  type CodeGraphResponse,
  type CodeGuideRequest,
  type CodeGuideResponse,
  type CodeImpactResponse,
  type CodeProjectRegistration,
  type CodeProjectRegistrationRequest,
  type CodeProjectStatus,
  type CodeSearchResponse,
  type CodeSyncResult,
  type ContextBuildRequest,
  type ContextBuildResponse,
  type CuratorModelDraftRequest,
  type CuratorModelDraftResponse,
  type CuratorModelRequestRequest,
  type CuratorModelRequestResponse,
  type DecisionOutcome,
  type DecisionResponse,
  type FirstTurnSignalResponse,
  type MemoryDetailResponse,
  type MemoryHistoryResponse,
  type MemoryIngestRequest,
  type MemoryIngestResponse,
  type MemoryOriginDeleteResponse,
  type MemoryProposal,
  type MemorySearchResponse,
  type MemorySessionIndexResponse,
  type ProposalDecisionResponse,
  type ProposalListResponse,
  type ProposalStatus,
  type ReadyResponse,
  type SpendEntriesRequest,
  type SpendEntriesResponse,
  type Tier2Config,
  type Tier2Digest,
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
  | 'aborted'
  | 'protocol';

export interface RequestOptions {
  readonly signal?: AbortSignal | undefined;
}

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
  readonly onUnavailable?: (() => void) | undefined;
}

const DEFAULT_REQUEST_TIMEOUT_MS = 2000;
const DEFAULT_MAX_RESPONSE_BYTES = 1024 * 1024;
const HEALTH_MAX_RESPONSE_BYTES = 64 * 1024;
const MAX_RETRY_AFTER_MS = 30000;

export function isMnemoraHealth(value: unknown): boolean {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false;
  const payload = value as Record<string, unknown>;
  return (
    payload.status === 'ok' &&
    typeof payload.version === 'string' &&
    typeof payload.uptime_seconds === 'number' &&
    Number.isFinite(payload.uptime_seconds)
  );
}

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
  private readonly onUnavailable: (() => void) | undefined;

  constructor(options: ClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, '');
    this.token = options.token;
    this.projectId = options.projectId;
    this.requestTimeoutMs = options.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
    this.maxResponseBytes = options.maxResponseBytes ?? DEFAULT_MAX_RESPONSE_BYTES;
    this.fetchImpl = options.fetch ?? defaultFetch;
    this.clock = options.clock ?? systemClock;
    this.timer = options.timer ?? systemTimer;
    this.onUnavailable = options.onUnavailable;
  }

  ready(options?: RequestOptions): Promise<Result<ReadyResponse>> {
    return this.request('GET', '/ready', {}, undefined, parseReadyResponse, options);
  }

  postCaptureEvents(
    batch: CaptureEventsRequest,
    options?: RequestOptions,
  ): Promise<Result<CaptureEventsResponse>> {
    const body = {
      project_id: batch.project_id,
      events: batch.events.map((event) => stripTenant(event)),
    };
    return this.request(
      'POST',
      '/v1/capture/events',
      {},
      body,
      parseCaptureEventsResponse,
      options,
    );
  }

  postSpend(
    batch: SpendEntriesRequest,
    options?: RequestOptions,
  ): Promise<Result<SpendEntriesResponse>> {
    return this.request('POST', '/v1/spend', {}, batch, parseSpendEntriesResponse, options);
  }

  getSnapshot(sessionId: string, options?: RequestOptions): Promise<Result<CaptureSnapshot>> {
    const path = `/v1/capture/sessions/${encodeURIComponent(sessionId)}/snapshot`;
    return this.request(
      'GET',
      path,
      { project_id: this.projectId },
      undefined,
      parseCaptureSnapshot,
      options,
    );
  }

  listSessions(
    limit?: number,
    offset?: number,
    options?: RequestOptions,
  ): Promise<Result<CaptureSessionListResponse>> {
    return this.request(
      'GET',
      '/v1/capture/sessions',
      { project_id: this.projectId, limit, offset },
      undefined,
      parseCaptureSessionListResponse,
      options,
    );
  }

  memorySearch(
    q: string,
    limit?: number,
    options?: RequestOptions,
  ): Promise<Result<MemorySearchResponse>> {
    return this.request(
      'GET',
      '/v1/memory/search',
      { project_id: this.projectId, q, limit },
      undefined,
      parseMemorySearchResponse,
      options,
    );
  }

  memoryGet(id: string, options?: RequestOptions): Promise<Result<MemoryDetailResponse>> {
    return this.request(
      'GET',
      `/v1/memory/${encodeURIComponent(id)}`,
      { project_id: this.projectId },
      undefined,
      parseMemoryDetailResponse,
      options,
    );
  }

  memorySessionIndex(options?: RequestOptions): Promise<Result<MemorySessionIndexResponse>> {
    return this.request(
      'GET',
      '/v1/memory/session-index',
      { project_id: this.projectId },
      undefined,
      parseMemorySessionIndexResponse,
      options,
    );
  }

  firstTurnSignal(options?: RequestOptions): Promise<Result<FirstTurnSignalResponse>> {
    return this.request(
      'GET',
      '/v1/memory/first-turn',
      { project_id: this.projectId },
      undefined,
      parseFirstTurnSignalResponse,
      options,
    );
  }

  memoryIngest(
    observation: MemoryIngestRequest,
    options?: RequestOptions,
  ): Promise<Result<MemoryIngestResponse>> {
    return this.request(
      'POST',
      '/v1/memory/ingest',
      {},
      stripTenant(observation),
      parseMemoryIngestResponse,
      options,
    );
  }

  memoryHistory(
    topicKey: string,
    options?: RequestOptions,
  ): Promise<Result<MemoryHistoryResponse>> {
    return this.request(
      'GET',
      '/v1/memory/history',
      { project_id: this.projectId, topic_key: topicKey },
      undefined,
      parseMemoryHistoryResponse,
      options,
    );
  }

  deleteMemoryOrigin(
    sessionId: string,
    actor: string,
    idempotencyKey: string,
    reason: string,
    options?: RequestOptions,
  ): Promise<Result<MemoryOriginDeleteResponse>> {
    return this.request(
      'DELETE',
      `/v1/memory/origin/${encodeURIComponent(sessionId)}`,
      { project_id: this.projectId },
      { actor, idempotency_key: idempotencyKey, reason },
      parseMemoryOriginDeleteResponse,
      options,
    );
  }

  listProposals(
    status: ProposalStatus | null = null,
    options?: RequestOptions,
  ): Promise<Result<ProposalListResponse>> {
    return this.request(
      'GET',
      '/v1/memory/proposals',
      { project_id: this.projectId, status: status === null ? undefined : status },
      undefined,
      parseProposalListResponse,
      options,
    );
  }

  getProposal(id: string, options?: RequestOptions): Promise<Result<MemoryProposal>> {
    return this.request(
      'GET',
      `/v1/memory/proposals/${encodeURIComponent(id)}`,
      { project_id: this.projectId },
      undefined,
      parseProposalResponse,
      options,
    );
  }

  applyProposal(
    id: string,
    actor: string,
    idempotencyKey: string,
    operationsDigest?: string,
    options?: RequestOptions,
  ): Promise<Result<ProposalDecisionResponse>> {
    const body: Record<string, string> = { actor, idempotency_key: idempotencyKey };
    if (operationsDigest !== undefined) body.operations_digest = operationsDigest;
    return this.request(
      'POST',
      `/v1/memory/proposals/${encodeURIComponent(id)}/apply`,
      { project_id: this.projectId },
      body,
      parseProposalDecisionResponse,
      options,
    );
  }

  rejectProposal(
    id: string,
    actor: string,
    idempotencyKey: string,
    reason?: string,
    options?: RequestOptions,
  ): Promise<Result<ProposalDecisionResponse>> {
    const body: Record<string, string> = { actor, idempotency_key: idempotencyKey };
    if (reason !== undefined) body.reason = reason;
    return this.request(
      'POST',
      `/v1/memory/proposals/${encodeURIComponent(id)}/reject`,
      { project_id: this.projectId },
      body,
      parseProposalDecisionResponse,
      options,
    );
  }

  undoProposal(
    id: string,
    actor: string,
    idempotencyKey: string,
    reason: string,
    options?: RequestOptions,
  ): Promise<Result<ProposalDecisionResponse>> {
    return this.request(
      'POST',
      `/v1/memory/proposals/${encodeURIComponent(id)}/undo`,
      { project_id: this.projectId },
      { actor, idempotency_key: idempotencyKey, reason },
      parseProposalDecisionResponse,
      options,
    );
  }

  requestCuratorModelContext(
    args: CuratorModelRequestRequest,
    options?: RequestOptions,
  ): Promise<Result<CuratorModelRequestResponse>> {
    return this.request(
      'POST',
      '/v1/memory/proposals/model-requests',
      {},
      stripTenant(args),
      parseCuratorModelRequestResponse,
      options,
    );
  }

  submitCuratorModelDraft(
    args: CuratorModelDraftRequest,
    options?: RequestOptions,
  ): Promise<Result<CuratorModelDraftResponse>> {
    return this.request(
      'POST',
      '/v1/memory/proposals/model-drafts',
      {},
      stripTenant(args),
      parseCuratorModelDraftResponse,
      options,
    );
  }

  getTier2Digest(limit?: number, options?: RequestOptions): Promise<Result<Tier2Digest>> {
    return this.request(
      'GET',
      '/v1/memory/proposals/digest',
      { project_id: this.projectId, limit },
      undefined,
      parseTier2DigestResponse,
      options,
    );
  }

  getTier2Config(options?: RequestOptions): Promise<Result<Tier2Config>> {
    return this.request(
      'GET',
      '/v1/memory/proposals/config',
      { project_id: this.projectId },
      undefined,
      parseTier2ConfigResponse,
      options,
    );
  }

  setTier2Config(
    enabled: boolean,
    vetoWindowSeconds: number,
    actor: string,
    options?: RequestOptions,
  ): Promise<Result<Tier2Config>> {
    return this.request(
      'PUT',
      '/v1/memory/proposals/config',
      { project_id: this.projectId },
      { enabled, veto_window_seconds: vetoWindowSeconds, actor },
      parseTier2ConfigResponse,
      options,
    );
  }

  codeExplore(
    args: CodeExploreRequest,
    options?: RequestOptions,
  ): Promise<Result<CodeExploreResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/explore`;
    return this.request('POST', path, {}, stripTenant(args), parseCodeExploreResponse, options);
  }

  codeSearch(
    q: string,
    limit?: number,
    pathPrefix?: string,
    options?: RequestOptions,
  ): Promise<Result<CodeSearchResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/search`;
    return this.request(
      'GET',
      path,
      { q, limit, path_prefix: pathPrefix },
      undefined,
      parseCodeSearchResponse,
      options,
    );
  }

  codeCallers(
    symbol: string,
    maxNodes?: number,
    options?: RequestOptions,
  ): Promise<Result<CodeGraphResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/callers`;
    return this.request(
      'GET',
      path,
      { qualified_name: symbol, max_nodes: maxNodes },
      undefined,
      parseCodeGraphResponse,
      options,
    );
  }

  codeCallees(
    symbol: string,
    maxNodes?: number,
    options?: RequestOptions,
  ): Promise<Result<CodeGraphResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/callees`;
    return this.request(
      'GET',
      path,
      { qualified_name: symbol, max_nodes: maxNodes },
      undefined,
      parseCodeGraphResponse,
      options,
    );
  }

  codeImpact(
    symbol: string,
    maxNodes?: number,
    options?: RequestOptions,
  ): Promise<Result<CodeImpactResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/impact`;
    return this.request(
      'GET',
      path,
      { qualified_name: symbol, max_nodes: maxNodes },
      undefined,
      parseCodeImpactResponse,
      options,
    );
  }

  codeGuide(args: CodeGuideRequest, options?: RequestOptions): Promise<Result<CodeGuideResponse>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/guide`;
    return this.request('POST', path, {}, stripTenant(args), parseCodeGuideResponse, options);
  }

  codeValidateEvidence(
    args: CodeEvidenceValidationRequest,
    options?: RequestOptions,
  ): Promise<Result<CodeEvidenceValidation>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/evidence/validate`;
    return this.request(
      'POST',
      path,
      {},
      { token: args.token },
      parseCodeEvidenceValidation,
      options,
    );
  }

  // Human-confirmed root registration and background freshness (S11, W9). The
  // adapter calls these only from the code-index controller, never from an agent
  // tool: authorizing a root is a person's decision.
  codeRegisterProject(
    args: CodeProjectRegistrationRequest,
    options?: RequestOptions,
  ): Promise<Result<CodeProjectRegistration>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code`;
    return this.request('PUT', path, {}, stripTenant(args), parseCodeProjectRegistration, options);
  }

  codeStatus(options?: RequestOptions): Promise<Result<CodeProjectStatus>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/status`;
    return this.request('GET', path, {}, undefined, parseCodeProjectStatus, options);
  }

  codeSync(options?: RequestOptions): Promise<Result<CodeSyncResult>> {
    const path = `/v1/projects/${encodeURIComponent(this.projectId)}/code/sync`;
    return this.request('POST', path, {}, undefined, parseCodeSyncResult, options);
  }

  contextBuild(
    args: ContextBuildRequest,
    options?: RequestOptions,
  ): Promise<Result<ContextBuildResponse>> {
    return this.request(
      'POST',
      '/v1/context/build',
      {},
      stripTenant(args),
      parseContextBuildResponse,
      options,
    );
  }

  advisorEvaluate(
    args: AdvisorEvaluateRequest,
    options?: RequestOptions,
  ): Promise<Result<AdvisorEvaluateResponse>> {
    return this.request(
      'POST',
      '/v1/advisor/evaluate',
      {},
      stripTenant(args),
      parseAdvisorEvaluateResponse,
      options,
    );
  }

  advisorListVerdicts(
    status: VerdictStatus | null = null,
    limit?: number,
    options?: RequestOptions,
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
      options,
    );
  }

  advisorDecide(
    id: string,
    outcome: DecisionOutcome,
    reason: string,
    options?: RequestOptions,
  ): Promise<Result<DecisionResponse>> {
    return this.request(
      'POST',
      `/v1/advisor/verdicts/${encodeURIComponent(id)}/decision`,
      { project_id: this.projectId },
      { outcome, reason },
      parseDecisionResponse,
      options,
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

  private async readBody(
    response: Response,
    controller: AbortController,
    maxBytes: number = this.maxResponseBytes,
  ): Promise<BodyRead> {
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
          if (total > maxBytes) {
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
    method: 'GET' | 'POST' | 'PUT' | 'DELETE',
    path: string,
    query: Readonly<Record<string, string | number | undefined>>,
    body: unknown,
    parse: (value: unknown) => T | null,
    options?: RequestOptions,
  ): Promise<Result<T>> {
    const result = await this.requestInner(method, path, query, body, parse, options);
    if (!result.ok && result.error.kind === 'unavailable') {
      try {
        this.onUnavailable?.();
      } catch {
        // Recovery notification is best effort.
      }
    }
    return result;
  }

  private async verifyService(callerSignal?: AbortSignal): Promise<Result<true>> {
    const controller = new AbortController();
    let callerAborted = false;
    const onCallerAbort = (): void => {
      callerAborted = true;
      controller.abort();
    };
    if (callerSignal !== undefined) {
      callerSignal.addEventListener('abort', onCallerAbort, { once: true });
      if (callerSignal.aborted) {
        callerAborted = true;
        controller.abort();
      }
    }
    let timedOut = false;
    let timerStarted = false;
    let timerHandle: unknown;
    try {
      timerHandle = this.timer.setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, this.requestTimeoutMs);
      timerStarted = true;
      let response: Response;
      try {
        response = await this.fetchImpl(`${this.baseUrl}/health`, {
          method: 'GET',
          headers: { Accept: 'application/json' },
          signal: controller.signal,
        });
      } catch {
        if (callerAborted) return fail('aborted', 'request aborted');
        if (timedOut) return fail('unavailable', 'request timed out');
        return fail('unavailable', 'network error');
      }
      if (callerAborted) return fail('aborted', 'request aborted');
      const read = await this.readBody(response, controller, HEALTH_MAX_RESPONSE_BYTES);
      if (!read.ok) {
        if (callerAborted) return fail('aborted', 'request aborted');
        if (timedOut) return fail('unavailable', 'request timed out');
        if (read.reason === 'too_large') {
          return fail('protocol', 'service identity check failed', response.status);
        }
        return fail('unavailable', 'network error');
      }
      if (callerAborted) return fail('aborted', 'request aborted');
      if (response.status !== 200) {
        return fail(
          'unavailable',
          'service identity check failed',
          response.status,
          this.parseRetryAfter(response.headers.get('retry-after')),
        );
      }
      let payload: unknown;
      try {
        payload = JSON.parse(read.text);
      } catch {
        return fail('protocol', 'service identity check failed', response.status);
      }
      if (!isMnemoraHealth(payload)) {
        return fail('protocol', 'service identity check failed', response.status);
      }
      return { ok: true, value: true };
    } finally {
      if (callerSignal !== undefined) callerSignal.removeEventListener('abort', onCallerAbort);
      if (timerStarted) this.timer.clearTimeout(timerHandle);
    }
  }

  private async requestInner<T>(
    method: 'GET' | 'POST' | 'PUT' | 'DELETE',
    path: string,
    query: Readonly<Record<string, string | number | undefined>>,
    body: unknown,
    parse: (value: unknown) => T | null,
    options?: RequestOptions,
  ): Promise<Result<T>> {
    const callerSignal = options?.signal;
    if (callerSignal?.aborted === true) return fail('aborted', 'request aborted');
    const identity = await this.verifyService(callerSignal);
    if (!identity.ok) return identity;
    const controller = new AbortController();
    let callerAborted = false;
    const onCallerAbort = (): void => {
      callerAborted = true;
      controller.abort();
    };
    if (callerSignal !== undefined) {
      callerSignal.addEventListener('abort', onCallerAbort, { once: true });
      if (callerSignal.aborted) {
        callerAborted = true;
        controller.abort();
      }
    }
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
        if (callerAborted) return fail('aborted', 'request aborted');
        if (timedOut) return fail('unavailable', 'request timed out');
        return fail('unavailable', 'network error');
      }
      if (callerAborted) return fail('aborted', 'request aborted');

      const read = await this.readBody(response, controller);
      if (!read.ok) {
        if (read.reason === 'too_large') {
          return fail('too_large', 'response body exceeded limit', response.status);
        }
        if (callerAborted) return fail('aborted', 'request aborted');
        if (timedOut) return fail('unavailable', 'request timed out');
        return fail('unavailable', 'network error');
      }
      if (callerAborted) return fail('aborted', 'request aborted');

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
      if (callerAborted) return fail('aborted', 'request aborted');
      return fail('protocol', 'request could not be completed');
    } finally {
      if (callerSignal !== undefined) callerSignal.removeEventListener('abort', onCallerAbort);
      if (timerStarted) this.timer.clearTimeout(timerHandle);
    }
  }
}
