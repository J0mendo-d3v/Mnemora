import type { ActivityLevel, AdapterConfig } from './config';
import { clipText, sanitizeTerminalText } from './format';
import type {
  HarnessComponent,
  HarnessMessage,
  HarnessMessageRenderOptions,
  ToolRenderContext,
  ToolRenderOptions,
  ToolResult,
} from './host';
import type { PendingHandle } from './pending';
import { REDACTION_MARKER, redactText } from './redact';
import { estimateSpendTokens } from './spend';

// Activity layer (S10, W8): display-only lines that show what Mnemora does
// without spending tokens. Nothing here enters the model context, the tool
// result text or any injected message: renderers only shape the screen and the
// save notification is a ui.notify call.

// Declared budgets (S8), pinned by tests.
export const ACTIVITY_LINE_CHAR_LIMIT = 120;
export const ACTIVITY_FRAGMENT_CHAR_LIMIT = 60;

const KINDS: Readonly<Record<string, string>> = {
  fact: 'hecho',
  decision: 'decisión',
  constraint: 'restricción',
  convention: 'convención',
  gotcha: 'trampa',
  dead_end: 'callejón sin salida',
  preference: 'preferencia',
};

const STATES: Readonly<Record<string, string>> = {
  CANDIDATE: 'candidata',
  ACTIVE: 'activa',
  UNCERTAIN: 'sin confirmar',
  DEPRECATED: 'obsoleta',
  DELETED: 'eliminada',
};

const RISKS: Readonly<Record<string, string>> = {
  LOW: 'bajo',
  MEDIUM: 'medio',
  HIGH: 'alto',
  IRREVERSIBLE: 'irreversible',
  LEGAL: 'legal',
  PRIVACY: 'privacidad',
  SECURITY: 'seguridad',
};

const TOOL_NAMES: Readonly<Record<string, string>> = {
  mnemora_memory: 'memoria',
  mnemora_code: 'código',
  mnemora_advisor: 'Advisor',
  mnemora_context: 'contexto',
};

const ACTION_LABELS: Readonly<Record<string, string>> = {
  'mnemora_memory:search': 'búsqueda',
  'mnemora_memory:get': 'memoria',
  'mnemora_memory:submit_observation': 'guardado',
  'mnemora_code:explore': 'código · explorar',
  'mnemora_code:search': 'código · búsqueda',
  'mnemora_code:callers': 'código · llamadores',
  'mnemora_code:callees': 'código · llamadas',
  'mnemora_code:impact': 'código · impacto',
  'mnemora_advisor:evaluate': 'Advisor',
  'mnemora_advisor:verdicts': 'Advisor · veredictos',
  'mnemora_context:build': 'contexto · construir',
  'mnemora_context:snapshot': 'contexto · instantánea',
};

export interface ActivitySaveInput {
  readonly kind: string | null;
  readonly state: string;
  readonly id: string;
  readonly fragment: string;
  readonly pending: number | null;
  readonly level: ActivityLevel;
  readonly fragmentEnabled: boolean;
}

export interface ActivityIndexInput {
  readonly memories: number;
  readonly candidates?: number | undefined;
  readonly tokens: number;
  readonly level?: ActivityLevel | undefined;
}

export interface ActivityToolResultContext {
  readonly args?: unknown;
}

// Freshness line for the code index (S10, S11): one display-only line, no
// tokens, never injected into the model context.
export interface ActivityFreshnessInput {
  readonly status: string;
  readonly isCurrent?: boolean | undefined;
  readonly created?: number | undefined;
  readonly modified?: number | undefined;
  readonly deleted?: number | undefined;
  readonly level?: ActivityLevel | undefined;
}

const FRESHNESS_LABELS: Readonly<Record<string, string>> = {
  SYNCED: 'índice al día',
  PENDING: 'índice pendiente',
  DEGRADED: 'índice degradado',
};

function oneLine(text: string): string {
  return sanitizeTerminalText(text)
    .replace(/[\r\n\t]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function boundedLine(parts: readonly (string | null | undefined)[]): string {
  const line = parts
    .filter((part): part is string => part !== undefined && part !== null && part !== '')
    .join(' · ');
  if (line.length <= ACTIVITY_LINE_CHAR_LIMIT) return line;
  return clipText(line, ACTIVITY_LINE_CHAR_LIMIT);
}

// The saved-content fragment always passes the sensitive-data filter before it is
// clipped, so a credential is never shortened into a partial leak.
export function activityFragment(text: string, token: string | null = null): string {
  let filtered = oneLine(text);
  if (token !== null && token !== '') {
    filtered = filtered.split(token).join(REDACTION_MARKER);
  }
  filtered = redactText(filtered).text;
  filtered = oneLine(filtered);
  if (filtered.length <= ACTIVITY_FRAGMENT_CHAR_LIMIT) return filtered;
  return `${filtered.slice(0, ACTIVITY_FRAGMENT_CHAR_LIMIT - 1).trimEnd()}…`;
}

function kindLabel(kind: string): string {
  return KINDS[kind] ?? oneLine(kind);
}

function stateLabel(state: string): string {
  return STATES[state] ?? oneLine(state);
}

function riskLabel(impact: unknown): string | null {
  if (typeof impact !== 'string') return null;
  if (!Object.prototype.hasOwnProperty.call(RISKS, impact)) return null;
  const label = RISKS[impact];
  return label === undefined ? null : `riesgo ${label}`;
}

function tokenSuffix(tokens: number): string {
  return `~${tokens} tokens (estimado)`;
}

function plural(countValue: number, singular: string, pluralForm: string): string {
  return `${countValue} ${countValue === 1 ? singular : pluralForm}`;
}

export function formatIndexLine(input: ActivityIndexInput): string {
  const level = input.level ?? 'normal';
  const parts = [
    'índice inyectado',
    plural(input.memories, 'memoria', 'memorias'),
    tokenSuffix(input.tokens),
  ];
  if (level === 'verbose' && input.candidates !== undefined && input.candidates > 0) {
    parts.push(`${input.candidates} por revisar`);
  }
  return boundedLine(parts);
}

export function formatIndexFreshnessLine(input: ActivityFreshnessInput): string {
  const level = input.level ?? 'normal';
  const statusLabel = FRESHNESS_LABELS[input.status] ?? 'índice';
  const changed = (input.created ?? 0) + (input.modified ?? 0) + (input.deleted ?? 0);
  const parts: string[] = [statusLabel];
  if (input.isCurrent === false) parts.push('no actualizado');
  if (level !== 'quiet' && changed > 0) {
    parts.push(`${changed} cambio${changed === 1 ? '' : 's'}`);
  }
  if (level === 'verbose' && input.isCurrent === true) parts.push('sin cambios pendientes');
  return boundedLine(parts);
}

export function formatSaveLine(input: ActivitySaveInput): string {
  const parts = ['guardado'];
  if (input.kind !== null && input.kind !== '') parts.push(kindLabel(input.kind));
  if (input.fragmentEnabled) {
    const fragment = activityFragment(input.fragment);
    if (fragment !== '') parts.push(`«${fragment}»`);
    parts.push(stateLabel(input.state));
    if (input.level === 'verbose') parts.push(oneLine(input.id));
  } else {
    // Fragment off: only the id and the kind are shown.
    return boundedLine([...parts, oneLine(input.id)]);
  }
  if (input.pending !== null && input.pending > 0) parts.push(`pendientes ${input.pending}`);
  return boundedLine(parts);
}

export function formatToolCallLine(
  toolName: string,
  args: unknown,
  level: ActivityLevel,
  token: string | null = null,
): string | null {
  if (level === 'off' || level === 'quiet') return null;
  const record = asRecord(args);
  const action = typeof record?.action === 'string' ? record.action : '';
  const label = ACTION_LABELS[`${toolName}:${action}`] ?? TOOL_NAMES[toolName] ?? 'Mnemora';
  const parts: string[] = [label];
  if (action === 'search' && typeof record?.query === 'string') {
    parts.push(`«${activityFragment(record.query, token)}»`);
  }
  if (action === 'evaluate') {
    const risk = riskLabel(record?.impact);
    if (risk !== null) parts.push(risk);
  }
  if (level === 'verbose' && action !== '') parts.push(oneLine(action));
  return boundedLine(parts);
}

function resultCharacters(result: ToolResult): number {
  const text = result.content.map((item) => item.text).join('\n');
  return text.length;
}

export function formatToolResultLine(
  toolName: string,
  result: ToolResult,
  args: unknown,
  level: ActivityLevel = 'normal',
): string | null {
  if (level === 'off') return null;
  const details = asRecord(result.details);
  const record = asRecord(args);
  const action =
    typeof details?.action === 'string'
      ? details.action
      : typeof record?.action === 'string'
        ? record.action
        : '';
  const rawError = typeof details?.error === 'string' ? details.error : null;
  if (result.isError === true || rawError !== null) {
    const prefix = TOOL_NAMES[toolName] ?? 'Mnemora';
    const errorText = rawError === null ? 'failed' : oneLine(rawError) || 'failed';
    return boundedLine([prefix, 'error', errorText]);
  }
  const label = ACTION_LABELS[`${toolName}:${action}`] ?? TOOL_NAMES[toolName] ?? 'Mnemora';
  if (action === 'evaluate') {
    const risk = riskLabel(record?.impact) ?? 'evaluación';
    const parts = ['Advisor', risk];
    if (level === 'verbose') {
      parts.push(tokenSuffix(estimateSpendTokens(resultCharacters(result))));
    }
    return boundedLine(parts);
  }
  if (level === 'quiet') return null;
  const characters = resultCharacters(result);
  const tokens = estimateSpendTokens(characters);
  const parts: string[] = [label];
  const countValue = numericDetail(details, 'count');
  if (countValue !== null) parts.push(plural(countValue, 'resultado', 'resultados'));
  if (action === 'verdicts') {
    const total = numericDetail(details, 'total');
    if (total !== null) parts.push(plural(total, 'veredicto', 'veredictos'));
  }
  if (action === 'explore') {
    const symbols = numericDetail(details, 'symbols');
    if (symbols !== null) parts.push(plural(symbols, 'símbolo', 'símbolos'));
  }
  if (action === 'callers' || action === 'callees') {
    const nodes = numericDetail(details, 'nodes');
    if (nodes !== null) parts.push(plural(nodes, 'nodo', 'nodos'));
  }
  if (action === 'impact') {
    const direct = numericDetail(details, 'direct');
    if (direct !== null) parts.push(`${direct} directo${direct === 1 ? '' : 's'}`);
  }
  if (action === 'build') {
    const sections = numericDetail(details, 'sections');
    if (sections !== null) parts.push(plural(sections, 'sección', 'secciones'));
  }
  if (level === 'verbose') parts.push(`${characters} caracteres`);
  parts.push(tokenSuffix(tokens));
  return boundedLine(parts);
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

function numericDetail(details: Record<string, unknown> | null, key: string): number | null {
  const raw = details?.[key];
  return typeof raw === 'number' && Number.isFinite(raw) && raw >= 0 ? Math.floor(raw) : null;
}

function emptyComponent(): HarnessComponent {
  return { render: () => [] };
}

function lineComponent(line: string | null): HarnessComponent {
  if (line === null || line === '') return emptyComponent();
  return { render: () => [line] };
}

export interface ActivityDeps {
  readonly config: AdapterConfig;
  readonly canRenderMessage: boolean;
  readonly pending?: PendingHandle | undefined;
}

export interface ActivityHandle {
  indexVisible(): boolean;
  // Whether an injected bounded line (first-turn signal) is shown on screen.
  // Its content is already display-ready, so only the verbosity level applies.
  signalVisible(): boolean;
  indexDetails(content: string, memories: number, candidates: number): Record<string, unknown>;
  renderIndexMessage(
    message: HarnessMessage,
    options: HarnessMessageRenderOptions,
  ): HarnessComponent;
  renderToolCall(toolName: string, args: unknown): HarnessComponent;
  renderToolResult(
    toolName: string,
    result: ToolResult,
    options: ToolRenderOptions,
    context: ToolRenderContext,
  ): HarnessComponent;
  saveNotification(input: {
    readonly kind: string | null;
    readonly state: string;
    readonly id: string;
    readonly content: string;
  }): string | null;
  // One-line code index freshness state for the footer status (S11).
  freshnessLine(status: string, changed: number): string | null;
}

function safePendingCount(pending: PendingHandle | undefined): number | null {
  if (pending === undefined) return null;
  try {
    const verdicts = pending.current()?.count ?? 0;
    const review = pending.reviewSummary()?.count ?? 0;
    return verdicts + review;
  } catch {
    return null;
  }
}

export function createActivity(deps: ActivityDeps): ActivityHandle {
  const level = deps.config.activity.level;
  const fragmentEnabled = deps.config.activity.fragment;
  const token = deps.config.token;

  return {
    indexVisible(): boolean {
      return deps.canRenderMessage && (level === 'normal' || level === 'verbose');
    },
    signalVisible(): boolean {
      return level === 'normal' || level === 'verbose';
    },
    indexDetails(content: string, memories: number, candidates: number): Record<string, unknown> {
      return {
        memories,
        candidates,
        tokens: estimateSpendTokens(content.length),
      };
    },
    renderIndexMessage(message: HarnessMessage): HarnessComponent {
      try {
        if (level === 'off' || level === 'quiet') return emptyComponent();
        const raw: unknown = message;
        if (raw === null || typeof raw !== 'object') return emptyComponent();
        const record = raw as HarnessMessage;
        if (typeof record.content !== 'string') return emptyComponent();
        const details = asRecord(record.details);
        const memories = numericDetail(details, 'memories') ?? 0;
        const tokens =
          numericDetail(details, 'tokens') ?? estimateSpendTokens(record.content.length);
        const candidates = numericDetail(details, 'candidates') ?? undefined;
        return lineComponent(
          formatIndexLine({
            memories,
            tokens,
            ...(candidates === undefined ? {} : { candidates }),
            level,
          }),
        );
      } catch {
        return emptyComponent();
      }
    },
    renderToolCall(toolName: string, args: unknown): HarnessComponent {
      try {
        return lineComponent(formatToolCallLine(toolName, args, level, token));
      } catch {
        return emptyComponent();
      }
    },
    renderToolResult(
      toolName: string,
      result: ToolResult,
      _options: ToolRenderOptions,
      context: ToolRenderContext,
    ): HarnessComponent {
      try {
        return lineComponent(formatToolResultLine(toolName, result, context.args, level));
      } catch {
        return emptyComponent();
      }
    },
    freshnessLine(status, changed): string | null {
      if (level === 'off' || level === 'quiet') return null;
      try {
        return formatIndexFreshnessLine({
          status,
          isCurrent: status === 'SYNCED',
          modified: changed,
          level,
        });
      } catch {
        return null;
      }
    },
    saveNotification(input): string | null {
      if (level === 'off' || level === 'quiet') return null;
      try {
        return formatSaveLine({
          kind: input.kind,
          state: input.state,
          id: input.id,
          fragment: activityFragment(input.content, token),
          pending: safePendingCount(deps.pending),
          level,
          fragmentEnabled,
        });
      } catch {
        return null;
      }
    },
  };
}
