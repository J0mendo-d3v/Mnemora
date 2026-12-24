import type {
  CommandDefinition,
  PiContext,
  PiEventMap,
  PiEventName,
  PiHost,
  ToolDefinition,
  UiNotifyLevel,
} from '../../src/host';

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

export class FakeUi {
  readonly statuses: UiStatusCall[] = [];
  readonly notifications: UiNotifyCall[] = [];
  readonly confirms: UiConfirmCall[] = [];
  answer = true;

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

  statusTexts(): (string | undefined)[] {
    return this.statuses.map((call) => call.text);
  }
}

export interface FakeContextOptions {
  readonly cwd?: string;
  readonly hasUI?: boolean;
  readonly mode?: PiContext['mode'];
  readonly sessionId?: string | null;
}

export class FakeContext implements PiContext {
  sessionId: string | null;
  readonly cwd: string;
  readonly hasUI: boolean;
  readonly mode: PiContext['mode'];
  readonly ui = new FakeUi();
  readonly sessionManager: { getSessionId(): string };

  constructor(options: FakeContextOptions = {}) {
    this.cwd = options.cwd ?? '/tmp/proj';
    this.hasUI = options.hasUI ?? true;
    this.mode = options.mode ?? 'tui';
    this.sessionId = options.sessionId === undefined ? 'sess-1' : options.sessionId;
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
