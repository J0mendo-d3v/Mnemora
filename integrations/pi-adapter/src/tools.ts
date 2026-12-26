import { createActivity, type ActivityHandle } from './activity';
import type { PiContext, PiHost, ToolDefinition, ToolResult } from './host';
import { runAdvisorAction } from './tools/advisor';
import { runCodeAction } from './tools/code';
import { runContextAction } from './tools/context';
import { MEMORY_EVIDENCE_GUIDANCE } from './tools/guidance';
import { runMemoryAction } from './tools/memory';
import { errorResult } from './tools/result';
import {
  ADVISOR_ACTIONS,
  advisorParameters,
  CODE_ACTIONS,
  codeParameters,
  CONTEXT_ACTIONS,
  contextParameters,
  MEMORY_ACTIONS,
  memoryParameters,
} from './tools/schemas';
import type { ResolvedToolDeps, ToolDeps } from './tools/types';
import { asParams, InputError, readAction, type Params } from './tools/validate';

type ActionRunner = (
  action: string,
  params: Params,
  ctx: PiContext,
  deps: ResolvedToolDeps,
  signal: AbortSignal | undefined,
) => Promise<ToolResult>;

interface ToolSpec {
  readonly name: string;
  readonly label: string;
  readonly description: string;
  readonly promptSnippet: string;
  readonly promptGuidelines: readonly string[];
  readonly parameters: Readonly<Record<string, unknown>>;
  readonly actions: readonly string[];
  readonly run: ActionRunner;
}

const TOOL_SPECS: readonly ToolSpec[] = [
  {
    name: 'mnemora_memory',
    label: 'Mnemora Memory',
    description:
      'Read Mnemora memories or submit a memory candidate observation. ' +
      'Actions: search, get, submit_observation. Never writes project files.',
    promptSnippet: 'Search, read or submit Mnemora memory observations',
    promptGuidelines: [
      'Use mnemora_memory search or get to recall authorized project memory, and mnemora_memory submit_observation only to propose a memory candidate for human review.',
    ],
    parameters: memoryParameters,
    actions: MEMORY_ACTIONS,
    run: (action, params, ctx, deps, signal) => runMemoryAction(action, params, ctx, deps, signal),
  },
  {
    name: 'mnemora_code',
    label: 'Mnemora Code',
    description:
      'Query the indexed project code graph. ' +
      'Actions: explore, search, callers, callees, impact, guide, validate_evidence. ' +
      'Never registers, indexes or syncs projects.',
    promptSnippet:
      'Explore symbols, callers, callees, impact, compact guides and evidence validation from the Mnemora code index',
    promptGuidelines: [
      'Use mnemora_code for indexed symbol search, callers, callees, impact and code exploration instead of guessing from memory; use mnemora_code guide for a compact budgeted reading guide and mnemora_code validate_evidence to revalidate one portable evidence token, both read-only.',
    ],
    parameters: codeParameters,
    actions: CODE_ACTIONS,
    run: (action, params, _ctx, deps, signal) => runCodeAction(action, params, deps, signal),
  },
  {
    name: 'mnemora_advisor',
    label: 'Mnemora Advisor',
    description:
      'Evaluate a decision question or list verdicts. ' +
      'Actions: evaluate, verdicts. Accepting or rejecting a verdict is human-only via /mnemora:decide.',
    promptSnippet: 'Request an Advisor evaluation or list existing verdicts',
    promptGuidelines: [
      'Use mnemora_advisor evaluate to request an advisory verdict; the agent must never accept or reject a verdict itself, because only the human command /mnemora:decide records a decision.',
    ],
    parameters: advisorParameters,
    actions: ADVISOR_ACTIONS,
    run: (action, params, ctx, deps, signal) => runAdvisorAction(action, params, ctx, deps, signal),
  },
  {
    name: 'mnemora_context',
    label: 'Mnemora Context',
    description:
      'Build an on-demand context package or read the compact capture snapshot of the current session. ' +
      'Actions: build, snapshot.',
    promptSnippet: 'Build an on-demand context package or read the session capture snapshot',
    promptGuidelines: [
      'Use mnemora_context build to retrieve a bounded context package and mnemora_context snapshot for the compact session snapshot.',
    ],
    parameters: contextParameters,
    actions: CONTEXT_ACTIONS,
    run: (action, params, ctx, deps, signal) => runContextAction(action, params, ctx, deps, signal),
  },
];

// The memory-as-evidence contract is shared guidance: it is appended once, to the
// first tool's guidelines, so it is not repeated per tool.
const SHARED_GUIDANCE: readonly string[] = [MEMORY_EVIDENCE_GUIDANCE];

function buildDefinition(
  spec: ToolSpec,
  deps: ResolvedToolDeps,
  activity: ActivityHandle,
): ToolDefinition {
  const shared = spec.name === 'mnemora_memory' ? SHARED_GUIDANCE : [];
  return {
    name: spec.name,
    label: spec.label,
    description: spec.description,
    promptSnippet: spec.promptSnippet,
    promptGuidelines: [...spec.promptGuidelines, ...shared],
    parameters: spec.parameters,
    // Display-only renderers (S10): compact one-line call and result, never part of
    // the tool result text or the model context.
    renderCall(args, _theme, context) {
      return activity.renderToolCall(spec.name, args ?? context?.args);
    },
    renderResult(result, options, _theme, context) {
      return activity.renderToolResult(spec.name, result, options, context);
    },
    async execute(_toolCallId, params, signal, _onUpdate, ctx): Promise<ToolResult> {
      let action = 'unknown';
      if (signal?.aborted === true) {
        return errorResult(`${spec.name} failed: aborted`, 'aborted');
      }
      try {
        const parsed = asParams(params);
        action = readAction(parsed, spec.actions);
        return await spec.run(action, parsed, ctx, deps, signal);
      } catch (error) {
        if (error instanceof InputError) {
          return errorResult(`${spec.name} invalid input: ${error.message}`, 'invalid');
        }
        return errorResult(`${spec.name} ${action} failed: unexpected`, 'unexpected');
      }
    },
  };
}

export function registerTools(host: PiHost, deps: ToolDeps): void {
  const activity =
    deps.activity ??
    createActivity({
      config: deps.config,
      canRenderMessage: false,
      pending: deps.pending,
    });
  const resolved: ResolvedToolDeps = {
    config: deps.config,
    client: deps.client,
    clock: deps.clock,
    pending: deps.pending,
    activity,
  };
  for (const spec of TOOL_SPECS) host.registerTool(buildDefinition(spec, resolved, activity));
}
