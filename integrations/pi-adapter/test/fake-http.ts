import type { FetchLike } from '../src/client';

export interface RecordedRequest {
  readonly url: URL;
  readonly method: string;
  readonly headers: Record<string, string>;
  readonly body: string | null;
  readonly signal: AbortSignal | null;
}

export interface FetchHarness {
  readonly fetchImpl: FetchLike;
  readonly requests: RecordedRequest[];
}

export const mnemoraHealth = {
  status: 'ok',
  version: '0.1.0',
  uptime_seconds: 12,
} as const;

export function createFetch(
  handler: (request: RecordedRequest) => Response | Promise<Response>,
): FetchHarness {
  const requests: RecordedRequest[] = [];
  const fetchImpl: FetchLike = async (input, init) => {
    const headers: Record<string, string> = {};
    if (init.headers) {
      if (init.headers instanceof Headers) {
        init.headers.forEach((value, key) => {
          headers[key] = value;
        });
      } else if (Array.isArray(init.headers)) {
        for (const [key, value] of init.headers) {
          if (key !== undefined && value !== undefined) headers[key] = value;
        }
      } else {
        for (const [key, value] of Object.entries(init.headers)) {
          if (value !== undefined) headers[key] = value;
        }
      }
    }
    const request: RecordedRequest = {
      url: new URL(input),
      method: init.method ?? 'GET',
      headers,
      body: typeof init.body === 'string' ? init.body : null,
      signal: init.signal ?? null,
    };
    requests.push(request);
    return handler(request);
  };
  return { fetchImpl, requests };
}

export function jsonResponse(
  body: unknown,
  status = 200,
  headers?: Record<string, string>,
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...(headers ?? {}) },
  });
}
