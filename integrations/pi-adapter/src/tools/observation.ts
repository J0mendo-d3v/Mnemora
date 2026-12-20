import { createHash } from 'node:crypto';
import type { MemoryConfidence, MemoryIngestRequest, MemoryType } from '../contracts';
import { ADAPTER_HARNESS } from '../ids';

export const AGENT_ACTOR = 'agent';
// Observation event type from the spec event list (backend accepts any non-empty value).
export const OBSERVATION_EVENT_TYPE = 'LEARNING_CANDIDATE';

export interface ObservationInput {
  readonly projectId: string;
  readonly content: string;
  readonly evidenceRef: string;
  readonly confidence: MemoryConfidence;
  readonly memoryType: MemoryType;
  readonly sessionId: string;
  readonly timestamp: string;
}

export function normalizeContent(content: string): string {
  return content.normalize('NFKC').replace(/\s+/g, ' ').trim();
}

export function idempotencyKey(
  sessionId: string,
  memoryType: MemoryType,
  confidence: MemoryConfidence,
  normalizedContent: string,
  evidenceRef: string,
): string {
  return createHash('sha256')
    .update(`${sessionId}\n${memoryType}\n${confidence}\n${normalizedContent}\n${evidenceRef}`)
    .digest('hex')
    .slice(0, 32);
}

export function buildObservation(input: ObservationInput): MemoryIngestRequest {
  return {
    project_id: input.projectId,
    memory_type: input.memoryType,
    content: input.content,
    actor: AGENT_ACTOR,
    session_id: input.sessionId,
    harness: ADAPTER_HARNESS,
    timestamp: input.timestamp,
    event_type: OBSERVATION_EVENT_TYPE,
    idempotency_key: idempotencyKey(
      input.sessionId,
      input.memoryType,
      input.confidence,
      normalizeContent(input.content),
      input.evidenceRef,
    ),
    confidence: input.confidence,
    evidence_refs: [input.evidenceRef],
  };
}
