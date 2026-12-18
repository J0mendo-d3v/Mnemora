import { shared } from './dupes';

export function consume(): string {
  return shared();
}
