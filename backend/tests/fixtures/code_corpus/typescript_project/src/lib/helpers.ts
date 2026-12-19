import { DEFAULT_LIMIT } from '../models';

export function clamp(value: number): number {
  return value > DEFAULT_LIMIT ? DEFAULT_LIMIT : value;
}
