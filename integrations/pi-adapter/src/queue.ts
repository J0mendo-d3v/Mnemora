export class BoundedQueue<T> {
  private readonly items: T[] = [];
  private droppedCount = 0;
  readonly capacity: number;

  constructor(capacity: number) {
    if (!Number.isInteger(capacity) || capacity < 1) {
      throw new RangeError('capacity must be a positive integer');
    }
    this.capacity = capacity;
  }

  get size(): number {
    return this.items.length;
  }

  get dropped(): number {
    return this.droppedCount;
  }

  // Returns how many items this enqueue evicted (0 or 1) so the caller can
  // account for loss without reading counters back.
  enqueue(item: T): number {
    let evicted = 0;
    if (this.items.length >= this.capacity) {
      this.items.shift();
      this.droppedCount += 1;
      evicted = 1;
    }
    this.items.push(item);
    return evicted;
  }

  take(max: number): T[] {
    if (!Number.isFinite(max) || max <= 0) return [];
    const count = Math.min(Math.floor(max), this.items.length);
    return this.items.splice(0, count);
  }

  clear(): void {
    this.items.length = 0;
  }
}
