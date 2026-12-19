import type {
  PendingHandle,
  PendingListener,
  PendingSummary,
  PendingVerdictSummary,
} from '../../src/pending';

export class FakePending implements PendingHandle {
  refreshCalls = 0;
  summary: PendingSummary | null = null;
  verdicts = new Map<string, PendingVerdictSummary>();
  private readonly listeners = new Set<PendingListener>();

  current(): PendingSummary | null {
    return this.summary;
  }

  verdict(id: string): PendingVerdictSummary | undefined {
    return this.verdicts.get(id);
  }

  refresh(): Promise<PendingSummary | null> {
    this.refreshCalls += 1;
    return Promise.resolve(this.summary);
  }

  subscribe(listener: PendingListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  setSummary(summary: PendingSummary | null): void {
    this.summary = summary;
    for (const listener of this.listeners) listener(summary);
  }
}
