import type { Clock, Timer } from '../src/time';

interface Scheduled {
  id: number;
  at: number;
  callback: () => void;
  cleared: boolean;
}

export class FakeTime implements Clock, Timer {
  private current = 0;
  private nextId = 1;
  private timers: Scheduled[] = [];

  now(): number {
    return this.current;
  }

  setTimeout(callback: () => void, ms: number): unknown {
    const entry: Scheduled = {
      id: this.nextId++,
      at: this.current + Math.max(0, ms),
      callback,
      cleared: false,
    };
    this.timers.push(entry);
    return entry.id;
  }

  clearTimeout(handle: unknown): void {
    const entry = this.timers.find((candidate) => candidate.id === handle);
    if (entry) entry.cleared = true;
  }

  async flush(): Promise<void> {
    await new Promise<void>((resolve) => {
      setImmediate(resolve);
    });
  }

  async advance(ms: number): Promise<void> {
    const target = this.current + Math.max(0, ms);
    for (;;) {
      const due = this.timers
        .filter((entry) => !entry.cleared && entry.at <= target)
        .sort((a, b) => a.at - b.at || a.id - b.id)[0];
      if (!due) break;
      this.timers = this.timers.filter((entry) => entry !== due);
      this.current = due.at;
      due.callback();
      await this.flush();
    }
    this.current = target;
    await this.flush();
  }
}
