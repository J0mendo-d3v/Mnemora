import type { MnemoraClient } from '../client';
import type { AdapterConfig } from '../config';
import type { PendingHandle } from '../pending';
import type { Clock } from '../time';

// Every tool action goes through the existing MnemoraClient Result methods.
export type ToolClient = Pick<
  MnemoraClient,
  | 'memorySearch'
  | 'memoryGet'
  | 'memoryIngest'
  | 'codeExplore'
  | 'codeSearch'
  | 'codeCallers'
  | 'codeCallees'
  | 'codeImpact'
  | 'advisorEvaluate'
  | 'advisorListVerdicts'
  | 'contextBuild'
  | 'getSnapshot'
>;

export interface ToolDeps {
  readonly config: AdapterConfig;
  readonly client: ToolClient;
  readonly clock: Clock;
  readonly pending?: PendingHandle | undefined;
}

export interface ResolvedToolDeps {
  readonly config: AdapterConfig;
  readonly client: ToolClient;
  readonly clock: Clock;
  readonly pending?: PendingHandle | undefined;
}
