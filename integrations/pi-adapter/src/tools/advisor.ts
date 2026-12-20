import type { Impact, VerdictStatus } from '../contracts';
import { clipText, formatVerdictLine } from '../format';
import type { PiContext, ToolResult } from '../host';
import { clientErrorResult, disabledResult, isEnabled, okResult, safeNotify } from './result';
import type { ResolvedToolDeps } from './types';
import {
  MAX_QUESTION_CHARS,
  readAlternatives,
  readEnum,
  readLimit,
  readRequiredString,
  rejectSecret,
  rejectUnknown,
  type Params,
} from './validate';

const IMPACTS: readonly Impact[] = [
  'LOW',
  'MEDIUM',
  'HIGH',
  'IRREVERSIBLE',
  'LEGAL',
  'PRIVACY',
  'SECURITY',
];
const VERDICT_STATUSES: readonly VerdictStatus[] = [
  'PROPOSED',
  'ACCEPTED',
  'REJECTED',
  'SUPERSEDED',
];

export async function runAdvisorAction(
  action: string,
  params: Params,
  ctx: PiContext,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  if (action === 'evaluate') return evaluate(params, ctx, deps, signal);
  return verdicts(params, deps, signal);
}

async function evaluate(
  params: Params,
  ctx: PiContext,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_advisor evaluate';
  rejectUnknown(params, ['action', 'question', 'alternatives', 'impact']);
  const question = readRequiredString(params, 'question', MAX_QUESTION_CHARS);
  rejectSecret('question', question);
  const alternatives = readAlternatives(params);
  const impact = readEnum(params, 'impact', IMPACTS, 'LOW');
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const result = await deps.client.advisorEvaluate(
    {
      project_id: deps.config.projectId,
      question,
      alternatives: alternatives.map((alternative) => ({
        id: alternative.id,
        title: alternative.title,
        description: alternative.description,
      })),
      impact,
    },
    { signal },
  );
  if (!result.ok) return clientErrorResult(prefix, result.error);
  const value = result.value;
  safeNotify(
    ctx,
    `advisor verdict created: ${value.verdict_id} (${impact}, ${value.intervention_level})`,
    'info',
  );
  if (deps.pending !== undefined) void deps.pending.refresh({ force: true });
  const lines = [
    `verdict: ${value.verdict_id} (status ${value.status}, intervention ${value.intervention_level})`,
    `confidence: ${value.dictamen.confidence}`,
    `recommendation: ${clipText(value.dictamen.recommendation, 500)}`,
    `alternatives considered: ${value.dictamen.alternatives_considered.length}`,
    `evidence sources: ${value.dictamen.evidence_and_sources.length}`,
  ];
  return okResult(lines.join('\n'), {
    action: 'evaluate',
    verdict_id: value.verdict_id,
    status: value.status,
    intervention_level: value.intervention_level,
  });
}

async function verdicts(
  params: Params,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
): Promise<ToolResult> {
  const prefix = 'mnemora_advisor verdicts';
  rejectUnknown(params, ['action', 'status', 'limit']);
  const status = readEnum(params, 'status', VERDICT_STATUSES, 'PROPOSED');
  const limit = readLimit(params);
  if (!isEnabled(deps.config)) return disabledResult(prefix, deps.config);
  const result = await deps.client.advisorListVerdicts(status, limit, { signal });
  if (!result.ok) return clientErrorResult(prefix, result.error);
  const value = result.value;
  const lines = [`verdicts (${status}): ${value.results.length} shown of ${value.total}`];
  if (value.results.length === 0) lines.push('no verdicts');
  for (const verdict of value.results) lines.push(formatVerdictLine(verdict));
  return okResult(lines.join('\n'), {
    action: 'verdicts',
    status,
    count: value.results.length,
    total: value.total,
    verdict_ids: value.results.map((verdict) => verdict.id),
  });
}
