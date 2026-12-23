import type { Result } from './client';
import type {
  ProposalListResponse,
  ProposalStatus,
  VerdictListResponse,
  VerdictStatus,
} from './contracts';
import { clipText, PENDING_RECOMMENDATION_CHARS } from './format';
import type { Clock } from './time';

export const PENDING_STATUS_KEY = 'mnemora';
export const PENDING_REFRESH_MIN_INTERVAL_MS = 10_000;
export const PENDING_FAILURE_BACKOFF_MS = 2_000;
export const PENDING_VERDICT_LIMIT = 100;

export interface PendingVerdictSummary {
  readonly id: string;
  readonly impact: string;
  readonly intervention_level: string;
  readonly status: string;
  readonly created_at: string;
  readonly recommendation: string;
}

export interface PendingSummary {
  readonly count: number;
  readonly display: string;
}

export type PendingListener = (summary: PendingSummary | null) => void;

export interface PendingClient {
  advisorListVerdicts(
    status: VerdictStatus | null,
    limit?: number,
  ): Promise<Result<VerdictListResponse>>;
  listProposals(status: ProposalStatus | null): Promise<Result<ProposalListResponse>>;
}

export interface PendingRefreshOptions {
  readonly force?: boolean | undefined;
}

// Shared handle used by the lifecycle footer, tools and commands so the pending
// count has one owner and one throttle window.
export interface PendingHandle {
  current(): PendingSummary | null;
  reviewSummary(): PendingSummary | null;
  verdict(id: string): PendingVerdictSummary | undefined;
  hasFreshSummary(): boolean;
  refresh(options?: PendingRefreshOptions): Promise<PendingSummary | null>;
  subscribe(listener: PendingListener): () => void;
  subscribeChange(listener: () => void): () => void;
}

export interface PendingTrackerOptions {
  readonly client: PendingClient;
  readonly clock: Clock;
  readonly minIntervalMs?: number;
  readonly failureBackoffMs?: number;
  readonly limit?: number;
}

export type FooterState = 'ok' | 'degraded' | 'off';

export function footerStatusText(
  state: FooterState,
  pending: PendingSummary | null,
  review: PendingSummary | null = null,
): string {
  if (state !== 'ok') return `${PENDING_STATUS_KEY}: ${state}`;
  const parts: string[] = [];
  if (pending !== null && pending.count > 0) parts.push(`pending ${pending.display}`);
  if (review !== null && review.count > 0) parts.push(`review ${review.display}`);
  return parts.length === 0
    ? `${PENDING_STATUS_KEY}: ok`
    : `${PENDING_STATUS_KEY}: ${parts.join(' · ')}`;
}

export class PendingTracker implements PendingHandle {
  private readonly client: PendingClient;
  private readonly clock: Clock;
  private readonly minIntervalMs: number;
  private readonly failureBackoffMs: number;
  private readonly limit: number;
  private summary: PendingSummary | null = null;
  private review: PendingSummary | null = null;
  private verdicts = new Map<string, PendingVerdictSummary>();
  // Last successful load only: failures never move the stale window forward.
  private lastAttemptAt: number | null = null;
  private lastFailureAt: number | null = null;
  private inflight: Promise<PendingSummary | null> | null = null;
  private followUp: Promise<PendingSummary | null> | null = null;
  private readonly listeners = new Set<PendingListener>();
  private readonly changeListeners = new Set<() => void>();

  constructor(options: PendingTrackerOptions) {
    this.client = options.client;
    this.clock = options.clock;
    this.minIntervalMs = options.minIntervalMs ?? PENDING_REFRESH_MIN_INTERVAL_MS;
    this.failureBackoffMs = options.failureBackoffMs ?? PENDING_FAILURE_BACKOFF_MS;
    this.limit = options.limit ?? PENDING_VERDICT_LIMIT;
  }

  current(): PendingSummary | null {
    return this.summary;
  }

  reviewSummary(): PendingSummary | null {
    return this.review;
  }

  verdict(id: string): PendingVerdictSummary | undefined {
    return this.verdicts.get(id);
  }

  hasFreshSummary(): boolean {
    if (this.lastAttemptAt === null) return false;
    return this.clock.now() - this.lastAttemptAt < this.minIntervalMs;
  }

  subscribe(listener: PendingListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  subscribeChange(listener: () => void): () => void {
    this.changeListeners.add(listener);
    return () => {
      this.changeListeners.delete(listener);
    };
  }

  refresh(options: PendingRefreshOptions = {}): Promise<PendingSummary | null> {
    const force = options.force === true;
    if (this.inflight !== null) {
      if (!force) return this.inflight;
      if (this.followUp === null) {
        const followUp = this.inflight.then(() => {
          this.followUp = null;
          return this.startLoad();
        });
        this.followUp = followUp;
      }
      return this.followUp;
    }
    if (!this.canAttempt(force)) return Promise.resolve(this.summary);
    return this.startLoad();
  }

  private canAttempt(force: boolean): boolean {
    if (force) return true;
    const now = this.clock.now();
    if (this.lastAttemptAt !== null && now - this.lastAttemptAt < this.minIntervalMs) {
      return false;
    }
    if (this.lastFailureAt !== null && now - this.lastFailureAt < this.failureBackoffMs) {
      return false;
    }
    return true;
  }

  private startLoad(): Promise<PendingSummary | null> {
    const promise = this.load()
      .catch(() => ({ ok: false, summary: this.summary }))
      .then((outcome) => {
        if (outcome.ok) {
          this.lastAttemptAt = this.clock.now();
          this.lastFailureAt = null;
        } else {
          this.lastFailureAt = this.clock.now();
        }
        if (this.inflight === promise) this.inflight = null;
        return outcome.summary;
      });
    this.inflight = promise;
    return promise;
  }

  private async loadVerdicts(): Promise<{ readonly ok: boolean; readonly changed: boolean }> {
    let result: Result<VerdictListResponse>;
    try {
      result = await this.client.advisorListVerdicts('PROPOSED', this.limit);
    } catch {
      return { ok: false, changed: false };
    }
    if (!result.ok) return { ok: false, changed: false };

    const response = result.value;
    const cache = new Map<string, PendingVerdictSummary>();
    for (const verdict of response.results) {
      cache.set(verdict.id, {
        id: verdict.id,
        impact: verdict.impact,
        intervention_level: verdict.intervention_level,
        status: verdict.status,
        created_at: verdict.created_at,
        recommendation: clipText(verdict.dictamen.recommendation, PENDING_RECOMMENDATION_CHARS),
      });
    }
    this.verdicts = cache;
    const rawCount = Math.max(response.total, response.results.length);
    const next: PendingSummary = {
      count: rawCount,
      display: rawCount >= this.limit ? '99+' : String(rawCount),
    };
    const previous = this.summary;
    this.summary = next;
    return {
      ok: true,
      changed: previous === null || previous.count !== next.count || previous.display !== next.display,
    };
  }

  private async loadProposals(): Promise<{ readonly ok: boolean; readonly changed: boolean }> {
    let result: Result<ProposalListResponse>;
    try {
      result = await this.client.listProposals('PENDING');
    } catch {
      return { ok: false, changed: false };
    }
    if (!result.ok) return { ok: false, changed: false };
    const count = result.value.proposals.length;
    const next: PendingSummary = {
      count,
      display: count >= this.limit ? '99+' : String(count),
    };
    const previous = this.review;
    this.review = next;
    return {
      ok: true,
      changed: previous === null || previous.count !== next.count || previous.display !== next.display,
    };
  }

  private async load(): Promise<{
    readonly ok: boolean;
    readonly summary: PendingSummary | null;
  }> {
    const [verdicts, proposals] = await Promise.all([
      this.loadVerdicts(),
      this.loadProposals(),
    ]);
    if (verdicts.changed) this.notify(this.summary);
    if (verdicts.changed || proposals.changed) this.notifyChange();
    return { ok: verdicts.ok, summary: this.summary };
  }

  private notify(summary: PendingSummary | null): void {
    for (const listener of this.listeners) {
      try {
        listener(summary);
      } catch {
        // A listener must never break a refresh.
      }
    }
  }

  private notifyChange(): void {
    for (const listener of this.changeListeners) {
      try {
        listener();
      } catch {
        // A listener must never break a refresh.
      }
    }
  }
}
