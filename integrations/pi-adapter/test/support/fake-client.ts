import type { ClientError, Result } from '../../src/client';
import type {
  AdvisorEvaluateRequest,
  AdvisorEvaluateResponse,
  CaptureSnapshot,
  CodeExploreRequest,
  CodeExploreResponse,
  CodeGraphResponse,
  CodeImpactResponse,
  CodeSearchResponse,
  ContextBuildRequest,
  ContextBuildResponse,
  DecisionOutcome,
  DecisionResponse,
  MemoryDetailResponse,
  MemoryIngestRequest,
  MemoryIngestResponse,
  MemorySearchResponse,
  ReadyResponse,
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

// Structural fake of MnemoraClient used by tool/command tests. Every method
// records its call; tests configure handlers per method or set throwAll.
export class FakeClient {
  readonly calls: FakeCall[] = [];
  readonly handlers: Record<string, FakeHandler | undefined> = {};
  throwAll = false;

  private async invoke(method: string, args: readonly unknown[]): Promise<unknown> {
    this.calls.push({ method, args });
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
  }

  memorySearch(q: string, limit?: number): Promise<FakeResult<MemorySearchResponse>> {
    return this.invoke('memorySearch', [q, limit]) as Promise<FakeResult<MemorySearchResponse>>;
  }

  memoryGet(id: string): Promise<FakeResult<MemoryDetailResponse>> {
    return this.invoke('memoryGet', [id]) as Promise<FakeResult<MemoryDetailResponse>>;
  }

  memoryIngest(observation: MemoryIngestRequest): Promise<FakeResult<MemoryIngestResponse>> {
    return this.invoke('memoryIngest', [observation]) as Promise<FakeResult<MemoryIngestResponse>>;
  }

  codeExplore(args: CodeExploreRequest): Promise<FakeResult<CodeExploreResponse>> {
    return this.invoke('codeExplore', [args]) as Promise<FakeResult<CodeExploreResponse>>;
  }

  codeSearch(
    q: string,
    limit?: number,
    pathPrefix?: string,
  ): Promise<FakeResult<CodeSearchResponse>> {
    return this.invoke('codeSearch', [q, limit, pathPrefix]) as Promise<
      FakeResult<CodeSearchResponse>
    >;
  }

  codeCallers(symbol: string, maxNodes?: number): Promise<FakeResult<CodeGraphResponse>> {
    return this.invoke('codeCallers', [symbol, maxNodes]) as Promise<FakeResult<CodeGraphResponse>>;
  }

  codeCallees(symbol: string, maxNodes?: number): Promise<FakeResult<CodeGraphResponse>> {
    return this.invoke('codeCallees', [symbol, maxNodes]) as Promise<FakeResult<CodeGraphResponse>>;
  }

  codeImpact(symbol: string, maxNodes?: number): Promise<FakeResult<CodeImpactResponse>> {
    return this.invoke('codeImpact', [symbol, maxNodes]) as Promise<FakeResult<CodeImpactResponse>>;
  }

  advisorEvaluate(args: AdvisorEvaluateRequest): Promise<FakeResult<AdvisorEvaluateResponse>> {
    return this.invoke('advisorEvaluate', [args]) as Promise<FakeResult<AdvisorEvaluateResponse>>;
  }

  advisorListVerdicts(
    status: VerdictStatus | null = null,
    limit?: number,
  ): Promise<FakeResult<VerdictListResponse>> {
    return this.invoke('advisorListVerdicts', [status, limit]) as Promise<
      FakeResult<VerdictListResponse>
    >;
  }

  advisorDecide(
    id: string,
    outcome: DecisionOutcome,
    reason: string,
  ): Promise<FakeResult<DecisionResponse>> {
    return this.invoke('advisorDecide', [id, outcome, reason]) as Promise<
      FakeResult<DecisionResponse>
    >;
  }

  contextBuild(args: ContextBuildRequest): Promise<FakeResult<ContextBuildResponse>> {
    return this.invoke('contextBuild', [args]) as Promise<FakeResult<ContextBuildResponse>>;
  }

  getSnapshot(sessionId: string): Promise<FakeResult<CaptureSnapshot>> {
    return this.invoke('getSnapshot', [sessionId]) as Promise<FakeResult<CaptureSnapshot>>;
  }

  ready(): Promise<FakeResult<ReadyResponse>> {
    return this.invoke('ready', []) as Promise<FakeResult<ReadyResponse>>;
  }
}
