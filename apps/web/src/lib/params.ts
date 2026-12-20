export type SearchParams = Record<string, string | string[] | undefined>;

export const MEMORY_STATES = ['CANDIDATE', 'ACTIVE', 'UNCERTAIN', 'DEPRECATED', 'DELETED'] as const;

export const MEMORY_TYPES = ['PROJECT_MEMORY', 'PERSONAL_GLOBAL_KNOWLEDGE', 'USER_MEMORY'] as const;

export type MemoryState = (typeof MEMORY_STATES)[number];
export type MemoryType = (typeof MEMORY_TYPES)[number];

export function firstParam(value: string | string[] | undefined): string | undefined {
  if (Array.isArray(value)) return value[0];
  return value;
}

export function boundedInt(
  raw: string | undefined,
  fallback: number,
  min: number,
  max: number,
): number {
  if (raw === undefined || !/^-?\d+$/.test(raw.trim())) return fallback;
  const value = Number(raw);
  if (!Number.isFinite(value)) return fallback;
  if (value < min) return min;
  if (value > max) return max;
  return value;
}

export function parseOffset(value: string | string[] | undefined): number {
  return boundedInt(firstParam(value), 0, 0, 10000);
}

export function parseMemoryState(value: string | string[] | undefined): MemoryState | undefined {
  const raw = firstParam(value);
  return MEMORY_STATES.find((state) => state === raw);
}

export function parseMemoryType(value: string | string[] | undefined): MemoryType | undefined {
  const raw = firstParam(value);
  return MEMORY_TYPES.find((type) => type === raw);
}
