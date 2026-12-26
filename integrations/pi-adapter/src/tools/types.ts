import type { ActivityHandle } from '../activity';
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
  | 'codeGuide'
  | 'codeValidateEvidence'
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
  // Display-only activity layer (S10); registered with a default when absent.
  readonly activity?: ActivityHandle | undefined;
}

export interface ResolvedToolDeps {
  readonly config: AdapterConfig;
  readonly client: ToolClient;
  readonly clock: Clock;
  readonly pending?: PendingHandle | undefined;
  readonly activity: ActivityHandle;
}
