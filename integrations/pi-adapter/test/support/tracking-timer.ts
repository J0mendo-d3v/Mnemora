import type { Timer } from '../../src/time';

// Wraps another Timer and tracks the handles still scheduled, so tests can
// assert that no timer leaks after recovery or shutdown.
export class TrackingTimer implements Timer {
  private readonly active = new Map<unknown, true>();

  constructor(private readonly inner: Timer) {}

  get activeCount(): number {
    return this.active.size;
  }

  setTimeout(callback: () => void, ms: number): unknown {
    const handle: unknown = this.inner.setTimeout(() => {
      this.active.delete(handle);
      callback();
    }, ms);
    this.active.set(handle, true);
    return handle;
  }

  clearTimeout(handle: unknown): void {
    this.active.delete(handle);
    this.inner.clearTimeout(handle);
  }
}
