import { MnemoraClient, type ClientOptions } from '../src/client';
import type { FetchLike } from '../src/client';
import { jsonResponse, mnemoraHealth } from './fake-http';
import type { FetchHarness, RecordedRequest } from './fake-http';

export function makeClient(
  fetchImpl: FetchLike,
  options: Partial<Omit<ClientOptions, 'fetch'>> = {},
): MnemoraClient {
  return new MnemoraClient({
    baseUrl: 'http://127.0.0.1:8000',
    token: null,
    projectId: 'proj',
    ...options,
    fetch: fetchImpl,
  });
}

export function withHealth(
  handler: (request: RecordedRequest) => Response | Promise<Response>,
): (request: RecordedRequest) => Response | Promise<Response> {
  return (request) =>
    request.url.pathname === '/health' ? jsonResponse(mnemoraHealth) : handler(request);
}

export function endpointRequests(harness: FetchHarness): RecordedRequest[] {
  return harness.requests.filter((request) => request.url.pathname !== '/health');
}
