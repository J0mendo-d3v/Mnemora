import { MnemoraClient, type ClientOptions } from '../src/client';
import type { FetchLike } from '../src/client';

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
