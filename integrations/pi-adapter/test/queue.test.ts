import { describe, expect, it } from 'vitest';
import { BoundedQueue } from '../src/queue';

describe('BoundedQueue', () => {
  it('takes FIFO items up to the requested count', () => {
    const queue = new BoundedQueue<number>(5);
    queue.enqueue(1);
    queue.enqueue(2);
    queue.enqueue(3);
    expect(queue.size).toBe(3);
    expect(queue.take(2)).toEqual([1, 2]);
    expect(queue.size).toBe(1);
    expect(queue.take(10)).toEqual([3]);
    expect(queue.take(1)).toEqual([]);
  });

  it('drops the oldest item when full and counts drops', () => {
    const queue = new BoundedQueue<number>(3);
    for (const value of [1, 2, 3, 4, 5]) queue.enqueue(value);
    expect(queue.size).toBe(3);
    expect(queue.dropped).toBe(2);
    expect(queue.take(3)).toEqual([3, 4, 5]);
  });

  it('rejects invalid capacity and clears items', () => {
    expect(() => new BoundedQueue<number>(0)).toThrow(RangeError);
    const queue = new BoundedQueue<number>(2);
    queue.enqueue(1);
    queue.clear();
    expect(queue.size).toBe(0);
    expect(queue.take(2)).toEqual([]);
  });
});
