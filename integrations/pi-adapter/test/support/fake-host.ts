import type {
  CommandDefinition,
  HarnessComponent,
  HarnessMessage,
  HarnessMessageRenderOptions,
  HarnessModelRegistry,
  HarnessScopedModel,
  PiContext,
  PiEventMap,
  PiEventName,
  PiHost,
  ThinkingLevel,
  ToolDefinition,
  UiNotifyLevel,
} from '../../src/host';

export type MessageRenderer = (
  message: HarnessMessage,
  options: HarnessMessageRenderOptions,
  theme: unknown,
) => HarnessComponent | undefined;

type StoredHandler = (event: unknown, ctx: PiContext) => unknown | Promise<unknown>;

export interface UiStatusCall {
  readonly key: string;
  readonly text: string | undefined;
}

export interface UiNotifyCall {
  readonly message: string;
  readonly level: UiNotifyLevel | undefined;
}

export interface UiConfirmCall {
  readonly title: string;
  readonly message: string;
}

export interface UiSelectCall {
  readonly title: string;
  readonly options: readonly string[];
}

export class FakeUi {
  readonly statuses: UiStatusCall[] = [];
  readonly notifications: UiNotifyCall[] = [];
  readonly confirms: UiConfirmCall[] = [];
  readonly selects: UiSelectCall[] = [];
  answer = true;
  selectOffer = true;
  selectAnswer: ((title: string, options: readonly string[]) => string | undefined) | undefined;

  notify(message: string, level?: UiNotifyLevel): void {
    this.notifications.push({ message, level });
  }

  setStatus(key: string, text: string | undefined): void {
    this.statuses.push({ key, text });
  }

  confirm(title: string, message: string): Promise<boolean> {
    this.confirms.push({ title, message });
    return Promise.resolve(this.answer);
  }

  select(title: string, options: string[]): Promise<string | undefined> {
    this.selects.push({ title, options: [...options] });
    if (!this.selectOffer) return Promise.resolve(undefined);
    return Promise.resolve(this.selectAnswer?.(title, options));
  }

  statusTexts(): (string | undefined)[] {
    return this.statuses.map((call) => call.text);
  }
}

export interface FakeContextOptions {
  readonly cwd?: string;
  readonly hasUI?: boolean;
  readonly mode?: PiContext['mode'];
  readonly sessionId?: string | null;
  readonly modelRegistry?: HarnessModelRegistry;
  readonly scopedModels?: readonly HarnessScopedModel[];
  readonly thinkingLevel?: ThinkingLevel;
}

export class FakeContext implements PiContext {
  sessionId: string | null;
  readonly cwd: string;
  readonly hasUI: boolean;
  readonly mode: PiContext['mode'];
  readonly ui = new FakeUi();
  readonly sessionManager: { getSessionId(): string };
  readonly modelRegistry: HarnessModelRegistry | undefined;
  readonly scopedModels: readonly HarnessScopedModel[] | undefined;
  readonly thinkingLevel: ThinkingLevel | undefined;

  constructor(options: FakeContextOptions = {}) {
    this.cwd = options.cwd ?? '/tmp/proj';
    this.hasUI = options.hasUI ?? true;
    this.mode = options.mode ?? 'tui';
    this.sessionId = options.sessionId === undefined ? 'sess-1' : options.sessionId;
    this.modelRegistry = options.modelRegistry;
    this.scopedModels = options.scopedModels;
    this.thinkingLevel = options.thinkingLevel;
    this.sessionManager = {
      getSessionId: () => {
        if (this.sessionId === null) throw new Error('session manager unavailable');
        return this.sessionId;
      },
    };
  }
}

export interface CommandRegistration {
  readonly name: string;
  readonly definition: CommandDefinition;
}

export class FakeHost implements PiHost {
  readonly registrations: { event: PiEventName; handler: StoredHandler }[] = [];
  readonly tools: ToolDefinition[] = [];
  readonly commands: CommandRegistration[] = [];
  readonly messageRenderers = new Map<string, MessageRenderer>();
  readonly handlerErrors: unknown[] = [];

  on<K extends PiEventName>(
    event: K,
    handler: (event: PiEventMap[K], ctx: PiContext) => unknown | Promise<unknown>,
  ): () => void {
    const entry = { event, handler: handler as unknown as StoredHandler };
    this.registrations.push(entry);
    return () => {
      const index = this.registrations.indexOf(entry);
      if (index >= 0) this.registrations.splice(index, 1);
    };
  }

  registerTool(definition: ToolDefinition): void {
    this.tools.push(definition);
  }

  registerCommand(name: string, definition: CommandDefinition): void {
    this.commands.push({ name, definition });
  }

  registerMessageRenderer(customType: string, renderer: MessageRenderer): void {
    this.messageRenderers.set(customType, renderer);
  }

  eventNames(): PiEventName[] {
    return this.registrations.map((entry) => entry.event);
  }

  async emit(event: PiEventName, payload: unknown, ctx: FakeContext): Promise<void> {
    await this.emitResults(event, payload, ctx);
  }

  async emitResults(event: PiEventName, payload: unknown, ctx: FakeContext): Promise<unknown[]> {
    const results: unknown[] = [];
    for (const entry of this.registrations) {
      if (entry.event !== event) continue;
      try {
        results.push(await entry.handler(payload, ctx));
      } catch (error) {
        this.handlerErrors.push(error);
      }
    }
    return results;
  }
}
