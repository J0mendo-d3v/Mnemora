// Minimal structural subset of the documented Pi Extension API. It mirrors only
// the sections the adapter uses, so the package depends on no host package (D1).
//
// Mirrors:
// - docs/extensions.md "ExtensionAPI Methods": pi.on, pi.registerTool, pi.registerCommand
// - docs/extensions.md "ExtensionContext": ctx.cwd, ctx.hasUI, ctx.mode, ctx.ui,
//   ctx.sessionManager.getSessionId(), ctx.modelRegistry, ctx.scopedModels,
//   ctx.thinkingLevel
// - docs/extensions.md "Custom UI > Dialogs" and "Widgets, Status, and Footer":
//   ui.notify(message, level?), ui.setStatus(key, text | undefined), ui.confirm(title, message)
// - docs/extensions.md "Session Events": session_start, session_before_compact,
//   session_compact, session_shutdown
// - docs/extensions.md "tool_execution_start / tool_execution_update / tool_execution_end"
// - docs/extensions.md "pi.registerTool(definition)" and "Custom Tools > Tool Definition":
//   name, label, description, promptSnippet, promptGuidelines, parameters (JSON Schema),
//   execute(toolCallId, params, signal, onUpdate, ctx) returning content/details/isError
// - docs/extensions.md "pi.registerCommand(name, options)": description, handler(args, ctx),
//   getArgumentCompletions(prefix)
// - docs/extensions.md "Custom Rendering" and "pi.registerMessageRenderer(customType, renderer)":
//   renderCall(args, theme, context), renderResult(result, options, theme, context) and
//   message renderers returning a TUI component. The adapter depends on no host package (D1),
//   so renderers are typed structurally: only `render(width)` is required.
// - examples/extensions/status-line.ts, notify.ts, permission-gate.ts, protected-paths.ts,
//   hello.ts, dynamic-tools.ts, todo.ts, message-renderer.ts

export type ExtensionMode = 'tui' | 'rpc' | 'json' | 'print';

export type UiNotifyLevel = 'info' | 'warning' | 'error';

// ExtensionUIContext subset (docs/extensions.md "Dialogs", "Widgets, Status, and Footer").
export interface UiApi {
  notify(message: string, level?: UiNotifyLevel): void;
  setStatus(key: string, text: string | undefined): void;
  confirm(title: string, message: string): Promise<boolean>;
  // Present in interactive Pi hosts; missing or undefined means "cancelled".
  select?(title: string, options: string[]): Promise<string | undefined>;
}

// Thinking levels Pi understands for a model (docs/models.md "Map thinking levels").
export type ThinkingLevel = 'off' | 'minimal' | 'low' | 'medium' | 'high' | 'xhigh' | 'max';

// Model catalogue entry subset (ctx.modelRegistry / ctx.scopedModels).
export interface HarnessModel {
  readonly id: string;
  readonly provider: string;
  readonly api?: string;
  readonly reasoning?: boolean;
  readonly thinkingLevelMap?: Readonly<Record<string, string | null | undefined>>;
}

export interface HarnessScopedModel {
  readonly model: HarnessModel;
  readonly thinkingLevel?: ThinkingLevel;
}

export interface HarnessTextContent {
  readonly type: 'text';
  readonly text: string;
}

export interface HarnessUserMessage {
  readonly role: 'user';
  readonly content: readonly HarnessTextContent[];
  readonly timestamp: number;
}

export interface HarnessModelContext {
  readonly systemPrompt?: string;
  readonly messages: readonly HarnessUserMessage[];
}

export interface HarnessModelRequestOptions {
  readonly reasoning?: ThinkingLevel;
  readonly maxTokens?: number;
  readonly temperature?: number;
  readonly signal?: AbortSignal;
}

export interface HarnessAssistantContent {
  readonly type: string;
  readonly text?: string;
}

// Reported token usage is optional: not every host or provider fills it, so the
// adapter records real tokens only when the harness reports them.
export interface HarnessModelUsage {
  readonly input?: number;
  readonly output?: number;
  readonly cacheRead?: number;
  readonly cacheWrite?: number;
  readonly totalTokens?: number;
}

export interface HarnessAssistantMessage {
  readonly content: readonly HarnessAssistantContent[];
  readonly stopReason?: string;
  readonly errorMessage?: string;
  readonly usage?: HarnessModelUsage;
}

export interface HarnessModelStream {
  result(): Promise<HarnessAssistantMessage>;
}

// ModelRegistry subset: the catalogue registered in Pi and its provider-neutral calls.
export interface HarnessModelRegistry {
  getAvailable(): readonly HarnessModel[];
  find?(provider: string, modelId: string): HarnessModel | undefined;
  complete?(
    model: HarnessModel,
    context: HarnessModelContext,
    options?: HarnessModelRequestOptions,
  ): Promise<HarnessAssistantMessage>;
  streamSimple?(
    model: HarnessModel,
    context: HarnessModelContext,
    options?: HarnessModelRequestOptions,
  ): HarnessModelStream;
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
  readonly modelRegistry?: HarnessModelRegistry | undefined;
  readonly scopedModels?: readonly HarnessScopedModel[] | undefined;
  readonly thinkingLevel?: ThinkingLevel | undefined;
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

export interface BeforeAgentStartEvent {
  readonly messageType?: 'user' | 'custom';
  readonly prompt?: string;
}

// The injected session index message. `display` is true only when the activity layer
// registered a message renderer for it; the rendered line is display-only and the
// message content is unchanged.
export interface HiddenMessage {
  readonly customType: string;
  readonly content: string;
  readonly display: boolean;
  readonly details?: Readonly<Record<string, unknown>>;
}

export interface BeforeAgentStartResult {
  readonly message?: HiddenMessage;
}

// Structural TUI component (docs/tui.md "Component"): the adapter never imports host TUI
// classes, so an activity renderer returns only a plain object with `render(width)`.
export interface HarnessComponent {
  render(width: number): readonly string[];
}

// Message renderer input (docs/extensions.md "Message and Entry Rendering").
export interface HarnessMessage {
  readonly customType: string;
  readonly content: string;
  readonly details?: Readonly<Record<string, unknown>> | undefined;
}

export interface HarnessMessageRenderOptions {
  readonly expanded: boolean;
  readonly outputPad?: number | undefined;
}

// Render context subset received by renderCall/renderResult; the adapter reads only `args`.
export interface ToolRenderContext {
  readonly args: unknown;
  readonly cwd?: string | undefined;
  readonly expanded?: boolean | undefined;
  readonly isPartial?: boolean | undefined;
  readonly isError?: boolean | undefined;
  readonly toolCallId?: string | undefined;
  readonly state?: Readonly<Record<string, unknown>> | undefined;
}

export interface ToolRenderOptions {
  readonly expanded: boolean;
  readonly isPartial: boolean;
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
  before_agent_start: BeforeAgentStartEvent;
  session_start: SessionStartEvent;
  session_before_compact: SessionBeforeCompactEvent;
  session_compact: SessionCompactEvent;
  session_shutdown: SessionShutdownEvent;
  tool_execution_start: ToolExecutionStartEvent;
  tool_execution_end: ToolExecutionEndEvent;
}

export interface PiEventResultMap {
  before_agent_start: BeforeAgentStartResult;
}

export type PiEventName = keyof PiEventMap;
export type PiEventResult<K extends PiEventName> = K extends keyof PiEventResultMap
  ? PiEventResultMap[K]
  : void;

// Notification and transform handlers are documented as sync or async (() => void | Promise<...>).
export type PiEventHandler<E, R = void> = (
  event: E,
  ctx: PiContext,
) => R | void | Promise<R | void>;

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

// Documented `execute` updates use the same result shape (docs/extensions.md "Tool Definition").
export type ToolUpdateCallback = (update: ToolResult) => void;

export interface ToolDefinition {
  readonly name: string;
  readonly label: string;
  readonly description: string;
  readonly promptSnippet?: string;
  readonly promptGuidelines?: readonly string[];
  readonly parameters: Readonly<Record<string, unknown>>;
  execute(
    toolCallId: string,
    params: unknown,
    signal: AbortSignal | undefined,
    onUpdate: ToolUpdateCallback | undefined,
    ctx: PiContext,
  ): Promise<ToolResult>;
  // Optional display-only renderers (S10). They never change the result text.
  renderCall?(
    args: unknown,
    theme: unknown,
    context: ToolRenderContext,
  ): HarnessComponent;
  renderResult?(
    result: ToolResult,
    options: ToolRenderOptions,
    theme: unknown,
    context: ToolRenderContext,
  ): HarnessComponent;
}

// Autocomplete items returned by getArgumentCompletions (docs/extensions.md
// "pi.registerCommand(name, options)").
export interface ArgumentCompletionItem {
  readonly value: string;
  readonly label: string;
  readonly description?: string;
}

// pi.registerCommand subset (docs/extensions.md "pi.registerCommand(name, options)").
export interface CommandDefinition {
  readonly description: string;
  getArgumentCompletions?(
    prefix: string,
  ): readonly ArgumentCompletionItem[] | null | Promise<readonly ArgumentCompletionItem[] | null>;
  handler(args: string, ctx: PiContext): void | Promise<void>;
}

// ExtensionAPI subset used by the adapter (docs/extensions.md "ExtensionAPI Methods").
export interface PiHost {
  on<K extends PiEventName>(
    event: K,
    handler: PiEventHandler<PiEventMap[K], PiEventResult<K>>,
  ): () => void;
  registerTool(definition: ToolDefinition): void;
  registerCommand(name: string, definition: CommandDefinition): void;
  // Documented as pi.registerMessageRenderer(customType, renderer); optional so a
  // minimal host still loads (the injected index then stays hidden).
  registerMessageRenderer?(
    customType: string,
    renderer: (
      message: HarnessMessage,
      options: HarnessMessageRenderOptions,
      theme: unknown,
    ) => HarnessComponent | undefined,
  ): void;
}
