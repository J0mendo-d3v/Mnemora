import type { ClientError, RequestOptions, Result } from '../../src/client';
import type {
  AdvisorEvaluateRequest,
  AdvisorEvaluateResponse,
  CaptureSnapshot,
  CodeEvidenceValidation,
  CodeEvidenceValidationRequest,
  CodeExploreRequest,
  CodeExploreResponse,
  CodeGraphResponse,
  CodeGuideRequest,
  CodeGuideResponse,
  CodeImpactResponse,
  CodeSearchResponse,
  ContextBuildRequest,
  ContextBuildResponse,
  DecisionOutcome,
  DecisionResponse,
  MemoryDetailResponse,
  MemoryHistoryResponse,
  MemoryIngestRequest,
  MemoryIngestResponse,
  MemoryOriginDeleteResponse,
  MemoryProposal,
  CuratorModelDraftRequest,
  CuratorModelDraftResponse,
  CuratorModelRequestRequest,
  CuratorModelRequestResponse,
  MemorySearchResponse,
  MemorySessionIndexResponse,
  ProposalDecisionResponse,
  ProposalListResponse,
  ProposalStatus,
  ReadyResponse,
  Tier2Config,
  Tier2Digest,
  VerdictListResponse,
  VerdictStatus,
} from '../../src/contracts';

export type FakeResult<T> = Result<T, ClientError>;
export type FakeHandler = (...args: unknown[]) => Promise<unknown>;

export function clientError(kind: ClientError['kind'], message = 'error'): FakeResult<never> {
  return { ok: false, error: { kind, message, status: null, retryAfterMs: null } };
}

export function unavailable<T>(): FakeResult<T> {
  return {
    ok: false,
    error: { kind: 'unavailable', message: 'service unavailable', status: 503, retryAfterMs: null },
  };
}

export interface FakeCall {
  readonly method: string;
  readonly args: readonly unknown[];
}

export interface FakeRequest {
  readonly method: string;
  readonly args: readonly unknown[];
  readonly signal: AbortSignal | undefined;
}

// Structural fake of MnemoraClient used by tool/command tests. Every method
// records its call; tests configure handlers per method or set throwAll.
export class FakeClient {
  readonly calls: FakeCall[] = [];
  readonly requests: FakeRequest[] = [];
  readonly handlers: Record<string, FakeHandler | undefined> = {};
  throwAll = false;

  private async invoke(
    method: string,
    args: readonly unknown[],
    options?: RequestOptions,
  ): Promise<unknown> {
    this.calls.push({ method, args });
    this.requests.push({ method, args, signal: options?.signal });
    if (this.throwAll) throw new Error('client exploded');
    const handler = this.handlers[method];
    if (handler !== undefined) return handler(...args);
    return unavailable();
  }

  methods(): string[] {
    return this.calls.map((call) => call.method);
  }

  callsOf(method: string): readonly (readonly unknown[])[] {
    return this.calls.filter((call) => call.method === method).map((call) => call.args);
  }

  reset(): void {
    this.calls.length = 0;
    this.requests.length = 0;
  }

  memorySearch(
    q: string,
    limit?: number,
    options?: RequestOptions,
  ): Promise<FakeResult<MemorySearchResponse>> {
    return this.invoke('memorySearch', [q, limit], options) as Promise<
      FakeResult<MemorySearchResponse>
    >;
  }

  memoryGet(id: string, options?: RequestOptions): Promise<FakeResult<MemoryDetailResponse>> {
    return this.invoke('memoryGet', [id], options) as Promise<FakeResult<MemoryDetailResponse>>;
  }

  memorySessionIndex(options?: RequestOptions): Promise<FakeResult<MemorySessionIndexResponse>> {
    return this.invoke('memorySessionIndex', [], options) as Promise<
      FakeResult<MemorySessionIndexResponse>
    >;
  }

  memoryIngest(
    observation: MemoryIngestRequest,
    options?: RequestOptions,
  ): Promise<FakeResult<MemoryIngestResponse>> {
    return this.invoke('memoryIngest', [observation], options) as Promise<
      FakeResult<MemoryIngestResponse>
    >;
  }

  codeExplore(
    args: CodeExploreRequest,
    options?: RequestOptions,
  ): Promise<FakeResult<CodeExploreResponse>> {
    return this.invoke('codeExplore', [args], options) as Promise<FakeResult<CodeExploreResponse>>;
  }

  codeSearch(
    q: string,
    limit?: number,
    pathPrefix?: string,
    options?: RequestOptions,
  ): Promise<FakeResult<CodeSearchResponse>> {
    return this.invoke('codeSearch', [q, limit, pathPrefix], options) as Promise<
      FakeResult<CodeSearchResponse>
    >;
  }

  codeCallers(
    symbol: string,
    maxNodes?: number,
    options?: RequestOptions,
  ): Promise<FakeResult<CodeGraphResponse>> {
    return this.invoke('codeCallers', [symbol, maxNodes], options) as Promise<
      FakeResult<CodeGraphResponse>
    >;
  }

  codeCallees(
    symbol: string,
    maxNodes?: number,
    options?: RequestOptions,
  ): Promise<FakeResult<CodeGraphResponse>> {
    return this.invoke('codeCallees', [symbol, maxNodes], options) as Promise<
      FakeResult<CodeGraphResponse>
    >;
  }

  codeImpact(
    symbol: string,
    maxNodes?: number,
    options?: RequestOptions,
  ): Promise<FakeResult<CodeImpactResponse>> {
    return this.invoke('codeImpact', [symbol, maxNodes], options) as Promise<
      FakeResult<CodeImpactResponse>
    >;
  }

  codeGuide(
    args: CodeGuideRequest,
    options?: RequestOptions,
  ): Promise<FakeResult<CodeGuideResponse>> {
    return this.invoke('codeGuide', [args], options) as Promise<FakeResult<CodeGuideResponse>>;
  }

  codeValidateEvidence(
    args: CodeEvidenceValidationRequest,
    options?: RequestOptions,
  ): Promise<FakeResult<CodeEvidenceValidation>> {
    return this.invoke('codeValidateEvidence', [args], options) as Promise<
      FakeResult<CodeEvidenceValidation>
    >;
  }

  advisorEvaluate(
    args: AdvisorEvaluateRequest,
    options?: RequestOptions,
  ): Promise<FakeResult<AdvisorEvaluateResponse>> {
    return this.invoke('advisorEvaluate', [args], options) as Promise<
      FakeResult<AdvisorEvaluateResponse>
    >;
  }

  advisorListVerdicts(
    status: VerdictStatus | null = null,
    limit?: number,
    options?: RequestOptions,
  ): Promise<FakeResult<VerdictListResponse>> {
    return this.invoke('advisorListVerdicts', [status, limit], options) as Promise<
      FakeResult<VerdictListResponse>
    >;
  }

  advisorDecide(
    id: string,
    outcome: DecisionOutcome,
    reason: string,
    options?: RequestOptions,
  ): Promise<FakeResult<DecisionResponse>> {
    return this.invoke('advisorDecide', [id, outcome, reason], options) as Promise<
      FakeResult<DecisionResponse>
    >;
  }

  listProposals(
    status: ProposalStatus | null = null,
    options?: RequestOptions,
  ): Promise<FakeResult<ProposalListResponse>> {
    return this.invoke('listProposals', [status], options) as Promise<
      FakeResult<ProposalListResponse>
    >;
  }

  getProposal(id: string, options?: RequestOptions): Promise<FakeResult<MemoryProposal>> {
    return this.invoke('getProposal', [id], options) as Promise<FakeResult<MemoryProposal>>;
  }

  applyProposal(
    id: string,
    actor: string,
    idempotencyKey: string,
    operationsDigest?: string,
    options?: RequestOptions,
  ): Promise<FakeResult<ProposalDecisionResponse>> {
    return this.invoke(
      'applyProposal',
      [id, actor, idempotencyKey, operationsDigest],
      options,
    ) as Promise<FakeResult<ProposalDecisionResponse>>;
  }

  rejectProposal(
    id: string,
    actor: string,
    idempotencyKey: string,
    reason?: string,
    options?: RequestOptions,
  ): Promise<FakeResult<ProposalDecisionResponse>> {
    return this.invoke('rejectProposal', [id, actor, idempotencyKey, reason], options) as Promise<
      FakeResult<ProposalDecisionResponse>
    >;
  }

  undoProposal(
    id: string,
    actor: string,
    idempotencyKey: string,
    reason: string,
    options?: RequestOptions,
  ): Promise<FakeResult<ProposalDecisionResponse>> {
    return this.invoke('undoProposal', [id, actor, idempotencyKey, reason], options) as Promise<
      FakeResult<ProposalDecisionResponse>
    >;
  }

  requestCuratorModelContext(
    args: CuratorModelRequestRequest,
    options?: RequestOptions,
  ): Promise<FakeResult<CuratorModelRequestResponse>> {
    return this.invoke('requestCuratorModelContext', [args], options) as Promise<
      FakeResult<CuratorModelRequestResponse>
    >;
  }

  submitCuratorModelDraft(
    args: CuratorModelDraftRequest,
    options?: RequestOptions,
  ): Promise<FakeResult<CuratorModelDraftResponse>> {
    return this.invoke('submitCuratorModelDraft', [args], options) as Promise<
      FakeResult<CuratorModelDraftResponse>
    >;
  }

  getTier2Digest(limit?: number, options?: RequestOptions): Promise<FakeResult<Tier2Digest>> {
    return this.invoke('getTier2Digest', [limit], options) as Promise<FakeResult<Tier2Digest>>;
  }

  getTier2Config(options?: RequestOptions): Promise<FakeResult<Tier2Config>> {
    return this.invoke('getTier2Config', [], options) as Promise<FakeResult<Tier2Config>>;
  }

  setTier2Config(
    enabled: boolean,
    vetoWindowSeconds: number,
    actor: string,
    options?: RequestOptions,
  ): Promise<FakeResult<Tier2Config>> {
    return this.invoke('setTier2Config', [enabled, vetoWindowSeconds, actor], options) as Promise<
      FakeResult<Tier2Config>
    >;
  }

  memoryHistory(
    topicKey: string,
    options?: RequestOptions,
  ): Promise<FakeResult<MemoryHistoryResponse>> {
    return this.invoke('memoryHistory', [topicKey], options) as Promise<
      FakeResult<MemoryHistoryResponse>
    >;
  }

  deleteMemoryOrigin(
    sessionId: string,
    actor: string,
    idempotencyKey: string,
    reason: string,
    options?: RequestOptions,
  ): Promise<FakeResult<MemoryOriginDeleteResponse>> {
    return this.invoke(
      'deleteMemoryOrigin',
      [sessionId, actor, idempotencyKey, reason],
      options,
    ) as Promise<FakeResult<MemoryOriginDeleteResponse>>;
  }

  contextBuild(
    args: ContextBuildRequest,
    options?: RequestOptions,
  ): Promise<FakeResult<ContextBuildResponse>> {
    return this.invoke('contextBuild', [args], options) as Promise<
      FakeResult<ContextBuildResponse>
    >;
  }

  getSnapshot(sessionId: string, options?: RequestOptions): Promise<FakeResult<CaptureSnapshot>> {
    return this.invoke('getSnapshot', [sessionId], options) as Promise<FakeResult<CaptureSnapshot>>;
  }

  ready(options?: RequestOptions): Promise<FakeResult<ReadyResponse>> {
    return this.invoke('ready', [], options) as Promise<FakeResult<ReadyResponse>>;
  }
}
