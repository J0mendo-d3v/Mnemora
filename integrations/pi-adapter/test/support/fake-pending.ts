import type {
  PendingHandle,
  PendingListener,
  PendingRefreshOptions,
  PendingSummary,
  PendingVerdictSummary,
} from '../../src/pending';

export class FakePending implements PendingHandle {
  refreshCalls = 0;
  forceRefreshCalls = 0;
  summary: PendingSummary | null = null;
  review: PendingSummary | null = null;
  verdicts = new Map<string, PendingVerdictSummary>();
  fresh = true;
  onRefresh: ((options: PendingRefreshOptions) => void) | undefined;
  private readonly listeners = new Set<PendingListener>();
  private readonly changeListeners = new Set<() => void>();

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
    return this.fresh;
  }

  refresh(options: PendingRefreshOptions = {}): Promise<PendingSummary | null> {
    this.refreshCalls += 1;
    if (options.force === true) this.forceRefreshCalls += 1;
    this.onRefresh?.(options);
    return Promise.resolve(this.summary);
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

  setSummary(summary: PendingSummary | null): void {
    this.summary = summary;
    for (const listener of this.listeners) listener(summary);
    for (const listener of this.changeListeners) listener();
  }

  setVerdict(verdict: PendingVerdictSummary, fresh = true): void {
    this.verdicts.set(verdict.id, verdict);
    this.fresh = fresh;
  }
}
