import {
  ID_PATTERN_SOURCE,
  LIMIT_DEFAULT,
  LIMIT_MAX,
  LIMIT_MIN,
  MAX_ALTERNATIVES,
  MAX_ALTERNATIVE_DESCRIPTION_CHARS,
  MAX_ALTERNATIVE_TITLE_CHARS,
  MAX_CONTENT_CHARS,
  MAX_EVIDENCE_REF_CHARS,
  MAX_ID_CHARS,
  MAX_PATHS,
  MAX_QUERY_CHARS,
  MAX_QUESTION_CHARS,
  MAX_SYMBOL_CHARS,
} from './validate';
import { CODE_EVIDENCE_TOKEN_MAX_CHARS, CODE_GUIDE_INTENT_MAX_CHARS } from './code';

export const MEMORY_ACTIONS = ['search', 'get', 'submit_observation'] as const;
export const CODE_ACTIONS = [
  'explore',
  'search',
  'callers',
  'callees',
  'impact',
  'guide',
  'validate_evidence',
] as const;
export const ADVISOR_ACTIONS = ['evaluate', 'verdicts'] as const;
export const CONTEXT_ACTIONS = ['build', 'snapshot'] as const;

const MEMORY_TYPES = ['PROJECT_MEMORY', 'PERSONAL_GLOBAL_KNOWLEDGE', 'USER_MEMORY'] as const;
const CONFIDENCES = ['LOW', 'MEDIUM', 'HIGH'] as const;
const IMPACTS = ['LOW', 'MEDIUM', 'HIGH', 'IRREVERSIBLE', 'LEGAL', 'PRIVACY', 'SECURITY'] as const;
const VERDICT_STATUSES = ['PROPOSED', 'ACCEPTED', 'REJECTED', 'SUPERSEDED'] as const;

const LIMIT_PROPERTY = {
  type: 'integer',
  minimum: LIMIT_MIN,
  maximum: LIMIT_MAX,
  description: `Result limit ${LIMIT_MIN}..${LIMIT_MAX} (default ${LIMIT_DEFAULT})`,
};

const PATHS_PROPERTY = {
  type: 'array',
  maxItems: MAX_PATHS,
  items: { type: 'string', description: 'Project-relative path without ".." segments' },
  description: 'Project-relative focus paths',
};

// Plain JSON Schema objects (TypeBox emits the same shape); Pi validates tool
// arguments as JSON Schema.
export const memoryParameters: Readonly<Record<string, unknown>> = {
  type: 'object',
  additionalProperties: false,
  required: ['action'],
  properties: {
    action: {
      type: 'string',
      enum: [...MEMORY_ACTIONS],
      description: 'search | get | submit_observation',
    },
    query: { type: 'string', maxLength: MAX_QUERY_CHARS, description: 'Search query (search)' },
    limit: LIMIT_PROPERTY,
    id: {
      type: 'string',
      maxLength: MAX_ID_CHARS,
      pattern: ID_PATTERN_SOURCE,
      description: 'Memory id (get)',
    },
    content: {
      type: 'string',
      maxLength: MAX_CONTENT_CHARS,
      description: 'Observation content (submit_observation)',
    },
    evidence_ref: {
      type: 'string',
      maxLength: MAX_EVIDENCE_REF_CHARS,
      description: 'Evidence reference, required for submit_observation',
    },
    confidence: {
      type: 'string',
      enum: [...CONFIDENCES],
      description: 'Observation confidence (default MEDIUM)',
    },
    memory_type: {
      type: 'string',
      enum: [...MEMORY_TYPES],
      description: 'Memory type (default PROJECT_MEMORY)',
    },
  },
};

export const codeParameters: Readonly<Record<string, unknown>> = {
  type: 'object',
  additionalProperties: false,
  required: ['action'],
  properties: {
    action: {
      type: 'string',
      enum: [...CODE_ACTIONS],
      description: 'explore | search | callers | callees | impact | guide | validate_evidence',
    },
    query: {
      type: 'string',
      maxLength: MAX_QUERY_CHARS,
      description: 'Explore or symbol search text',
    },
    intent: {
      type: 'string',
      minLength: 1,
      maxLength: CODE_GUIDE_INTENT_MAX_CHARS,
      description: 'Short natural-language intent (guide, read-only)',
    },
    token: {
      type: 'string',
      minLength: 1,
      maxLength: CODE_EVIDENCE_TOKEN_MAX_CHARS,
      description: 'Portable evidence token to revalidate (validate_evidence, read-only)',
    },
    symbol: {
      type: 'string',
      maxLength: MAX_SYMBOL_CHARS,
      description:
        'Qualified symbol name, or bare name resolved by search (callers, callees, impact)',
    },
    paths: PATHS_PROPERTY,
    limit: LIMIT_PROPERTY,
  },
};

export const advisorParameters: Readonly<Record<string, unknown>> = {
  type: 'object',
  additionalProperties: false,
  required: ['action'],
  properties: {
    action: { type: 'string', enum: [...ADVISOR_ACTIONS], description: 'evaluate | verdicts' },
    question: {
      type: 'string',
      maxLength: MAX_QUESTION_CHARS,
      description: 'Question to evaluate (evaluate)',
    },
    alternatives: {
      type: 'array',
      maxItems: MAX_ALTERNATIVES,
      description: 'Candidate alternatives (evaluate)',
      items: {
        type: 'object',
        additionalProperties: false,
        required: ['title'],
        properties: {
          title: { type: 'string', maxLength: MAX_ALTERNATIVE_TITLE_CHARS },
          description: { type: 'string', maxLength: MAX_ALTERNATIVE_DESCRIPTION_CHARS },
        },
      },
    },
    impact: { type: 'string', enum: [...IMPACTS], description: 'Impact level (default LOW)' },
    status: {
      type: 'string',
      enum: [...VERDICT_STATUSES],
      description: 'Verdict status filter (verdicts, default PROPOSED)',
    },
    limit: LIMIT_PROPERTY,
  },
};

export const contextParameters: Readonly<Record<string, unknown>> = {
  type: 'object',
  additionalProperties: false,
  required: ['action'],
  properties: {
    action: { type: 'string', enum: [...CONTEXT_ACTIONS], description: 'build | snapshot' },
    query: {
      type: 'string',
      maxLength: MAX_QUERY_CHARS,
      description: 'Context build query (build)',
    },
    paths: PATHS_PROPERTY,
  },
};
