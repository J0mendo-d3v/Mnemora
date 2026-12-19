// Minimal structural subset of the documented Pi Extension API. It mirrors only
// the sections the adapter uses, so the package depends on no host package (D1).
//
// Mirrors:
// - docs/extensions.md "ExtensionAPI Methods": pi.on, pi.registerTool, pi.registerCommand
// - docs/extensions.md "ExtensionContext": ctx.cwd, ctx.hasUI, ctx.mode, ctx.ui,
//   ctx.sessionManager.getSessionId()
// - docs/extensions.md "Custom UI > Dialogs" and "Widgets, Status, and Footer":
//   ui.notify(message, level?), ui.setStatus(key, text | undefined), ui.confirm(title, message)
// - docs/extensions.md "Session Events": session_start, session_before_compact,
//   session_compact, session_shutdown
// - docs/extensions.md "tool_execution_start / tool_execution_update / tool_execution_end"
// - examples/extensions/status-line.ts, notify.ts, permission-gate.ts, protected-paths.ts, todo.ts
//
// Layout is additive: later units (T4) extend these groups with new members only.

export type ExtensionMode = 'tui' | 'rpc' | 'json' | 'print';

export type UiNotifyLevel = 'info' | 'warning' | 'error';

// ExtensionUIContext subset (docs/extensions.md "Dialogs", "Widgets, Status, and Footer").
export interface UiApi {
  notify(message: string, level?: UiNotifyLevel): void;
  setStatus(key: string, text: string | undefined): void;
  confirm(title: string, message: string): Promise<boolean>;
}

// ExtensionContext.sessionManager subset (docs/extensions.md "ctx.sessionManager").
export interface SessionManagerApi {
  getSessionId(): string;
}

// ExtensionContext subset (docs/extensions.md "ExtensionContext").
export interface PiContext {
  readonly cwd: string;
  readonly hasUI: boolean;
  readonly mode: ExtensionMode;
  readonly ui: UiApi;
  readonly sessionManager: SessionManagerApi;
}

// Session events (docs/extensions.md "Session Events").
export type SessionStartReason = 'startup' | 'reload' | 'new' | 'resume' | 'fork';
export type SessionShutdownReason = 'quit' | 'reload' | 'new' | 'resume' | 'fork';
export type CompactReason = 'manual' | 'threshold' | 'overflow';

export interface SessionStartEvent {
  readonly reason: SessionStartReason;
  readonly previousSessionFile?: string;
}

export interface SessionShutdownEvent {
  readonly reason: SessionShutdownReason;
  readonly targetSessionFile?: string;
}

export interface SessionBeforeCompactEvent {
  readonly reason: CompactReason;
  readonly willRetry: boolean;
}

export interface SessionCompactEvent {
  readonly reason: CompactReason;
  readonly fromExtension: boolean;
  readonly willRetry: boolean;
}

// Tool execution events (docs/extensions.md "tool_execution_start / tool_execution_update /
// tool_execution_end"). `result` is typed unknown and never read by the adapter.
export interface ToolExecutionStartEvent {
  readonly toolCallId: string;
  readonly toolName: string;
  readonly args: unknown;
}

export interface ToolExecutionEndEvent {
  readonly toolCallId: string;
  readonly toolName: string;
  readonly result: unknown;
  readonly isError: boolean;
}

export interface PiEventMap {
  session_start: SessionStartEvent;
  session_before_compact: SessionBeforeCompactEvent;
  session_compact: SessionCompactEvent;
  session_shutdown: SessionShutdownEvent;
  tool_execution_start: ToolExecutionStartEvent;
  tool_execution_end: ToolExecutionEndEvent;
}

export type PiEventName = keyof PiEventMap;

// Notification and transform handlers are documented as sync or async (() => void | Promise<...>).
export type PiEventHandler<E> = (event: E, ctx: PiContext) => void | Promise<void>;

// pi.registerTool definition subset (docs/extensions.md "pi.registerTool(definition)").
export interface ToolTextContent {
  readonly type: 'text';
  readonly text: string;
}

export interface ToolResult {
  readonly content: readonly ToolTextContent[];
  readonly details?: Readonly<Record<string, unknown>>;
  readonly isError?: boolean;
}

export interface ToolDefinition {
  readonly name: string;
  readonly label: string;
  readonly description: string;
  readonly parameters: Readonly<Record<string, unknown>>;
  execute(
    toolCallId: string,
    params: unknown,
    signal: AbortSignal | undefined,
    ctx: PiContext,
  ): Promise<ToolResult>;
}

// pi.registerCommand subset (docs/extensions.md "pi.registerCommand(name, options)").
export interface CommandDefinition {
  readonly description: string;
  handler(args: string, ctx: PiContext): void | Promise<void>;
}

// ExtensionAPI subset used by the adapter (docs/extensions.md "ExtensionAPI Methods").
export interface PiHost {
  on<K extends PiEventName>(event: K, handler: PiEventHandler<PiEventMap[K]>): () => void;
  registerTool(definition: ToolDefinition): void;
  registerCommand(name: string, definition: CommandDefinition): void;
}
