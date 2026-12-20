import { describe, expect, it } from 'vitest';
import { boundedInt, firstParam, parseMemoryState, parseMemoryType, parseOffset } from './params';

describe('params', () => {
  it('clamps bounded integers and rejects invalid input', () => {
    expect(boundedInt('9999', 20, 1, 50)).toBe(50);
    expect(boundedInt('-5', 20, 1, 50)).toBe(1);
    expect(boundedInt('abc', 20, 1, 50)).toBe(20);
    expect(boundedInt(undefined, 20, 1, 50)).toBe(20);
    expect(parseOffset('999999')).toBe(10000);
    expect(parseOffset('-1')).toBe(0);
    expect(parseOffset('nope')).toBe(0);
  });

  it('takes the first value and validates states/types against the known set', () => {
    expect(firstParam(['a', 'b'])).toBe('a');
    expect(firstParam('a')).toBe('a');
    expect(firstParam(undefined)).toBeUndefined();
    expect(parseMemoryState(['ACTIVE', 'DELETED'])).toBe('ACTIVE');
    expect(parseMemoryState('INVENTED')).toBeUndefined();
    expect(parseMemoryType('USER_MEMORY')).toBe('USER_MEMORY');
    expect(parseMemoryType('WRONG')).toBeUndefined();
  });
});
