import {
  chmodSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { FakeTime } from './fake-time';
import { TrackingTimer } from './support/tracking-timer';
import type {
  HarnessAssistantMessage,
  HarnessModel,
  HarnessModelContext,
  HarnessModelRegistry,
  HarnessModelRequestOptions,
} from '../src/host';
import { notifiedText, runCommand, setupCommands } from './support/command-fixtures';
import type { FakeContextOptions } from './support/fake-host';
import type { FakeClient } from './support/fake-client';

const scratchDirs: string[] = [];

function configDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'mnemora-adapter-models-'));
  scratchDirs.push(dir);
  return dir;
}

afterEach(() => {
  for (const dir of scratchDirs.splice(0)) {
    rmSync(dir, { recursive: true, force: true });
  }
});

const reasoningModel: HarnessModel = {
  id: 'claude-x',
  provider: 'anthropic',
  api: 'anthropic-messages',
  reasoning: true,
  thinkingLevelMap: { minimal: null, xhigh: 'xhigh' },
};

const plainModel: HarnessModel = {
  id: 'gpt-plain',
  provider: 'openai',
  api: 'openai-completions',
  reasoning: false,
};

interface FakeRegistry extends HarnessModelRegistry {
  readonly calls: {
    readonly model: HarnessModel;
    readonly context: HarnessModelContext;
    readonly options: HarnessModelRequestOptions | undefined;
  }[];
  setAnswer(answer: HarnessAssistantMessage | Error | Promise<HarnessAssistantMessage>): void;
}

function createRegistry(
  models: readonly HarnessModel[],
  answer: HarnessAssistantMessage | Error | Promise<HarnessAssistantMessage> = {
    content: [{ type: 'text', text: '{"relations": []}' }],
    stopReason: 'stop',
  },
): FakeRegistry {
  const calls: FakeRegistry['calls'] = [];
  let current = answer;
  return {
    calls,
    getAvailable: () => models,
    find: (provider, modelId) =>
      models.find((model) => model.provider === provider && model.id === modelId),
    complete: (model, context, options) => {
      calls.push({ model, context, options });
      if (current instanceof Error) return Promise.reject(current);
      if (current instanceof Promise) return current;
      return Promise.resolve(current);
    },
    setAnswer: (next) => {
      current = next;
    },
  };
}

function modelSelectionContext(
  dir: string,
  registry: FakeRegistry,
  overrides: Partial<FakeContextOptions> = {},
): FakeContextOptions {
  return {
    modelRegistry: registry,
    ...overrides,
  };
}

function envFor(dir: string, extra: Record<string, string | undefined> = {}) {
  return { XDG_CONFIG_HOME: dir, ...extra };
}

describe('/mnemora:models selection surface', () => {
  it('is registered as a human command and never as an agent tool', async () => {
    const { host } = setupCommands();
    expect(host.commands.map((command) => command.name)).toContain('mnemora:models');
    expect(host.tools).toEqual([]);
  });

  it('picks a model and only supported reasoning levels per role and saves role -> {model, thinking}', async () => {
    const dir = configDir();
    const registry = createRegistry([reasoningModel, plainModel]);
    const answers: Record<string, string> = {
      'Select curator model': 'anthropic/claude-x',
      'Select curator reasoning effort': 'high',
      'Select consultant model': 'off (no model)',
    };
    const { host, client, ctx } = setupCommands({
      env: envFor(dir, {
        OPENAI_API_KEY: 'sk-provider-key-0123456789abcdef',
        ANTHROPIC_API_KEY: 'sk-ant-provider-key-0123456789abcdef',
      }),
      context: modelSelectionContext(dir, registry),
    });
    ctx.ui.selectAnswer = (title) => answers[title];

    await runCommand(host, 'mnemora:models', '', ctx);

    expect(client.calls).toEqual([]);
    expect(ctx.ui.confirms).toHaveLength(1);
    const curatorEffort = ctx.ui.selects.find(
      (call) => call.title === 'Select curator reasoning effort',
    );
    expect(curatorEffort?.options).toEqual(['off', 'low', 'medium', 'high', 'xhigh']);
    const consultantSelect = ctx.ui.selects.find(
      (call) => call.title === 'Select consultant model',
    );
    expect(consultantSelect?.options).toEqual([
      'off (no model)',
      'anthropic/claude-x',
      'openai/gpt-plain',
    ]);
    const saved = JSON.parse(readFileSync(join(dir, 'mnemora', 'models.json'), 'utf8')) as Record<
      string,
      unknown
    >;
    expect(saved).toEqual({ curator: { model: 'anthropic/claude-x', thinking: 'high' } });
    const raw = readFileSync(join(dir, 'mnemora', 'models.json'), 'utf8');
    expect(raw).not.toContain('sk-provider-key');
    expect(raw).not.toContain('sk-ant-provider-key');
    expect(notifiedText(ctx)).toContain(
      'models saved: curator=anthropic/claude-x thinking=high; consultant=off',
    );

    const shown = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    await runCommand(shown.host, 'mnemora:models', 'show', shown.ctx);
    const text = notifiedText(shown.ctx);
    expect(text).toContain('mnemora models');
    expect(text).toContain('curator: anthropic/claude-x thinking=high');
    expect(text).toContain('consultant: off');
  });

  it('offers only the levels a non-reasoning model supports and keeps both roles separate', async () => {
    const dir = configDir();
    const registry = createRegistry([reasoningModel, plainModel]);
    const answers: Record<string, string> = {
      'Select curator model': 'openai/gpt-plain',
      'Select curator reasoning effort': 'off',
      'Select consultant model': 'anthropic/claude-x',
      'Select consultant reasoning effort': 'xhigh',
    };
    const { host, ctx } = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    ctx.ui.selectAnswer = (title) => answers[title];

    await runCommand(host, 'mnemora:models', '', ctx);

    const plainEffort = ctx.ui.selects.find(
      (call) => call.title === 'Select curator reasoning effort',
    );
    expect(plainEffort?.options).toEqual(['off']);
    const saved = JSON.parse(readFileSync(join(dir, 'mnemora', 'models.json'), 'utf8'));
    expect(saved).toEqual({
      curator: { model: 'openai/gpt-plain', thinking: 'off' },
      consultant: { model: 'anthropic/claude-x', thinking: 'xhigh' },
    });
  });

  it('clamps a chosen effort the model does not support to the nearest supported level', async () => {
    const dir = configDir();
    const registry = createRegistry([reasoningModel]);
    const answers: Record<string, string> = {
      'Select curator model': 'anthropic/claude-x',
      'Select curator reasoning effort': 'max',
      'Select consultant model': 'off (no model)',
    };
    const { host, ctx } = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    ctx.ui.selectAnswer = (title) => answers[title];

    await runCommand(host, 'mnemora:models', '', ctx);

    const saved = JSON.parse(readFileSync(join(dir, 'mnemora', 'models.json'), 'utf8'));
    expect(saved).toEqual({ curator: { model: 'anthropic/claude-x', thinking: 'xhigh' } });
  });

  it('uses the scoped models and their pinned thinking level as the catalogue', async () => {
    const dir = configDir();
    const registry = createRegistry([reasoningModel, plainModel]);
    const answers: Record<string, string> = {
      'Select curator model': 'anthropic/claude-x',
      'Select curator reasoning effort': 'medium',
      'Select consultant model': 'off (no model)',
    };
    const { host, client, ctx } = setupCommands({
      env: envFor(dir),
      context: {
        modelRegistry: registry,
        scopedModels: [{ model: reasoningModel, thinkingLevel: 'high' }],
      },
    });
    ctx.ui.selectAnswer = (title) => answers[title];

    await runCommand(host, 'mnemora:models', '', ctx);

    expect(client.calls).toEqual([]);
    const curatorSelect = ctx.ui.selects.find((call) => call.title === 'Select curator model');
    expect(curatorSelect?.options).toEqual(['off (no model)', 'anthropic/claude-x']);
    const curatorEffort = ctx.ui.selects.find(
      (call) => call.title === 'Select curator reasoning effort',
    );
    expect(curatorEffort).toBeUndefined();
    const consultantSelect = ctx.ui.selects.find(
      (call) => call.title === 'Select consultant model',
    );
    expect(consultantSelect?.options).toEqual(['off (no model)', 'anthropic/claude-x']);
    const saved = JSON.parse(readFileSync(join(dir, 'mnemora', 'models.json'), 'utf8'));
    expect(saved).toEqual({ curator: { model: 'anthropic/claude-x', thinking: 'high' } });
    expect(notifiedText(ctx)).toContain(
      'models saved: curator=anthropic/claude-x thinking=high; consultant=off',
    );
  });

  it('changes nothing on rejected input, cancellation, missing UI or missing catalogue', async () => {
    const dir = configDir();
    const registry = createRegistry([reasoningModel]);
    const modelsPath = join(dir, 'mnemora', 'models.json');
    const seeded = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    seeded.ctx.ui.selectAnswer = (title) => {
      if (title === 'Select curator model') return 'anthropic/claude-x';
      if (title === 'Select curator reasoning effort') return 'low';
      return 'off (no model)';
    };
    await runCommand(seeded.host, 'mnemora:models', '', seeded.ctx);
    const before = readFileSync(modelsPath, 'utf8');

    const invalidArgs = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    await runCommand(invalidArgs.host, 'mnemora:models', 'set curator x high', invalidArgs.ctx);
    expect(invalidArgs.ctx.ui.selects).toEqual([]);
    expect(notifiedText(invalidArgs.ctx)).toContain('usage: /mnemora:models');
    expect(readFileSync(modelsPath, 'utf8')).toBe(before);

    const cancelled = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    cancelled.ctx.ui.selectAnswer = (title) =>
      title === 'Select curator model' ? undefined : 'off (no model)';
    await runCommand(cancelled.host, 'mnemora:models', '', cancelled.ctx);
    expect(cancelled.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(cancelled.ctx)).toContain('cancelled');
    expect(readFileSync(modelsPath, 'utf8')).toBe(before);

    const denied = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    denied.ctx.ui.answer = false;
    denied.ctx.ui.selectAnswer = (title) => {
      if (title === 'Select curator model') return 'anthropic/claude-x';
      if (title === 'Select curator reasoning effort') return 'low';
      return 'off (no model)';
    };
    await runCommand(denied.host, 'mnemora:models', '', denied.ctx);
    expect(denied.ctx.ui.confirms).toHaveLength(1);
    expect(notifiedText(denied.ctx)).toContain('cancelled');
    expect(readFileSync(modelsPath, 'utf8')).toBe(before);

    const noUi = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry, { hasUI: false }),
    });
    await runCommand(noUi.host, 'mnemora:models', '', noUi.ctx);
    expect(noUi.ctx.ui.selects).toEqual([]);
    expect(notifiedText(noUi.ctx)).toContain('cancelled');
    expect(readFileSync(modelsPath, 'utf8')).toBe(before);

    const emptyCatalogue = createRegistry([]);
    const noModels = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, emptyCatalogue),
    });
    await runCommand(noModels.host, 'mnemora:models', '', noModels.ctx);
    expect(noModels.ctx.ui.selects).toEqual([]);
    expect(notifiedText(noModels.ctx)).toContain('no models registered in Pi');
    expect(readFileSync(modelsPath, 'utf8')).toBe(before);

    const unknownChoice = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    unknownChoice.ctx.ui.selectAnswer = (title) =>
      title === 'Select curator model' ? 'anthropic/not-registered' : 'off (no model)';
    await runCommand(unknownChoice.host, 'mnemora:models', '', unknownChoice.ctx);
    expect(unknownChoice.ctx.ui.confirms).toEqual([]);
    expect(readFileSync(modelsPath, 'utf8')).toBe(before);
  });

  it('reports malformed or key-carrying config files without echoing secrets and never persists them', async () => {
    const dir = configDir();
    const modelsPath = join(dir, 'mnemora', 'models.json');
    const registry = createRegistry([reasoningModel]);
    const first = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    first.ctx.ui.selectAnswer = (title) => {
      if (title === 'Select curator model') return 'anthropic/claude-x';
      if (title === 'Select curator reasoning effort') return 'high';
      return 'off (no model)';
    };
    await runCommand(first.host, 'mnemora:models', '', first.ctx);

    writeFileSync(
      modelsPath,
      JSON.stringify({
        curator: {
          model: 'anthropic/claude-x',
          thinking: 'high',
          api_key: 'sk-injected-key-0123456789abcdef',
        },
      }),
      'utf8',
    );
    const polluted = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    await runCommand(polluted.host, 'mnemora:models', 'show', polluted.ctx);
    expect(notifiedText(polluted.ctx)).toContain('models config corrupt');
    expect(notifiedText(polluted.ctx)).not.toContain('curator: off');
    expect(notifiedText(polluted.ctx)).not.toContain('sk-injected-key');

    writeFileSync(modelsPath, '{not json', 'utf8');
    const corrupt = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    await runCommand(corrupt.host, 'mnemora:models', 'show', corrupt.ctx);
    expect(notifiedText(corrupt.ctx)).toContain('models config corrupt');
    expect(notifiedText(corrupt.ctx)).not.toContain('curator: off');

    const secretModel = { id: 'sk-secret-model-0123456789abcdef', provider: 'p' };
    const secretRegistry = createRegistry([secretModel]);
    const secretSave = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, secretRegistry),
    });
    secretSave.ctx.ui.selectAnswer = (title) =>
      title === 'Select curator model' ? 'p/sk-secret-model-0123456789abcdef' : 'off (no model)';
    await runCommand(secretSave.host, 'mnemora:models', '', secretSave.ctx);
    expect(secretSave.ctx.ui.confirms).toEqual([]);
    expect(notifiedText(secretSave.ctx)).not.toContain('sk-secret-model');
    expect(readFileSync(modelsPath, 'utf8')).toBe('{not json');
  });

  it('writes models.json atomically in the same directory with mode 0600 and no leftover temp file', async () => {
    const dir = configDir();
    const modelsDir = join(dir, 'mnemora');
    const modelsPath = join(modelsDir, 'models.json');
    const registry = createRegistry([reasoningModel]);
    const save = async () => {
      const setup = setupCommands({
        env: envFor(dir),
        context: modelSelectionContext(dir, registry),
      });
      setup.ctx.ui.selectAnswer = (title) => {
        if (title === 'Select curator model') return 'anthropic/claude-x';
        if (title === 'Select curator reasoning effort') return 'high';
        return 'off (no model)';
      };
      await runCommand(setup.host, 'mnemora:models', '', setup.ctx);
      return notifiedText(setup.ctx);
    };

    expect(await save()).toContain('models saved:');
    expect(readdirSync(modelsDir)).toEqual(['models.json']);
    expect(statSync(modelsPath).mode & 0o777).toBe(0o600);
    const firstInode = statSync(modelsPath).ino;

    expect(await save()).toContain('models saved:');
    expect(readdirSync(modelsDir)).toEqual(['models.json']);
    expect(statSync(modelsPath).mode & 0o777).toBe(0o600);
    expect(statSync(modelsPath).ino).not.toBe(firstInode);
  });

  it('leaves the previous models.json untouched when the atomic write cannot complete', async () => {
    const dir = configDir();
    const modelsDir = join(dir, 'mnemora');
    const modelsPath = join(modelsDir, 'models.json');
    const registry = createRegistry([reasoningModel]);
    const select = (setup: ReturnType<typeof setupCommands>) => {
      setup.ctx.ui.selectAnswer = (title) => {
        if (title === 'Select curator model') return 'anthropic/claude-x';
        if (title === 'Select curator reasoning effort') return 'high';
        return 'off (no model)';
      };
    };
    const first = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    select(first);
    await runCommand(first.host, 'mnemora:models', '', first.ctx);
    const before = readFileSync(modelsPath, 'utf8');

    chmodSync(modelsDir, 0o500);
    try {
      expect(readdirSync(modelsDir)).toEqual(['models.json']);
      const blocked = setupCommands({
        env: envFor(dir),
        context: modelSelectionContext(dir, registry),
      });
      select(blocked);
      await runCommand(blocked.host, 'mnemora:models', '', blocked.ctx);
      expect(notifiedText(blocked.ctx)).toContain('models failed: selection not saved');
      expect(readFileSync(modelsPath, 'utf8')).toBe(before);
      expect(readdirSync(modelsDir)).toEqual(['models.json']);
    } finally {
      chmodSync(modelsDir, 0o700);
    }
  });
});

const modelRequestPayload = {
  task: 'draft_memory_relation_proposals',
  memory: {
    memory_id: 'mem-1',
    content: 'La base de datos es MySQL',
    memory_type: 'PROJECT_MEMORY',
    kind: 'fact',
    topic_key: 'db-engine',
  },
  candidates: [
    {
      memory_id: 'mem-2',
      content: 'La base de datos es PostgreSQL',
      memory_type: 'PROJECT_MEMORY',
      kind: 'fact',
      topic_key: 'db-engine',
    },
  ],
  excerpts: ['migracion a mysql'],
};

function sampleModelRequest() {
  return {
    tenant_id: 'default',
    project_id: 'proj',
    profile_id: 'a'.repeat(64),
    request: modelRequestPayload,
  };
}

function sampleDraftResponse() {
  return {
    tenant_id: 'default',
    project_id: 'proj',
    proposals: [
      {
        id: 'prop-1',
        tenant_id: 'default',
        project_id: 'proj',
        origin: 'reflect',
        status: 'PENDING',
        tier: 3,
        summary: 'Curator model drafted relation replaces',
        operations: [
          {
            op: 'supersede',
            memory_id: 'mem-2',
            version_id: 'v2',
            content: 'La base de datos es MySQL',
            kind: 'decision',
            topic_key: 'db-engine',
            since: '2026-03-01T00:00:00Z',
            reason: 'changed engine',
          },
        ],
        base_versions: { 'mem-2': 'v2', 'mem-1': 'v1' },
        created_at: '2026-03-01T00:00:00Z',
        decided_at: null,
        decided_by: null,
      },
    ],
  };
}

async function configureCurator(dir: string) {
  const registry = createRegistry([reasoningModel]);
  const setup = setupCommands({
    env: envFor(dir),
    context: modelSelectionContext(dir, registry),
  });
  setup.ctx.ui.selectAnswer = (title) => {
    if (title === 'Select curator model') return 'anthropic/claude-x';
    if (title === 'Select curator reasoning effort') return 'high';
    return 'off (no model)';
  };
  await runCommand(setup.host, 'mnemora:models', '', setup.ctx);
  return registry;
}

function curateSetup(
  dir: string,
  registry: FakeRegistry,
  configure?: ((fake: FakeClient) => void) | undefined,
  contextOverrides: Partial<FakeContextOptions> = {},
) {
  return setupCommands({
    env: envFor(dir),
    context: modelSelectionContext(dir, registry, contextOverrides),
    configure: (fake) => {
      fake.handlers.requestCuratorModelContext = async () => ({
        ok: true,
        value: sampleModelRequest(),
      });
      fake.handlers.submitCuratorModelDraft = async () => ({
        ok: true,
        value: sampleDraftResponse(),
      });
      configure?.(fake);
    },
  });
}

describe('/mnemora:curate harness curator model flow', () => {
  it('requires one-time disclosure consent naming provider and model before any text leaves', async () => {
    const dir = configDir();
    const registry = await configureCurator(dir);
    const denied = curateSetup(dir, registry);
    denied.ctx.ui.answer = false;

    await runCommand(denied.host, 'mnemora:curate', 'mem-1', denied.ctx);

    expect(denied.ctx.ui.confirms).toHaveLength(1);
    const confirm = denied.ctx.ui.confirms[0];
    expect(confirm?.message).toContain('anthropic');
    expect(confirm?.message).toContain('claude-x');
    expect(confirm?.message).toContain('5 evidence excerpts');
    expect(confirm?.message).toContain('500 characters');
    expect(denied.client.callsOf('requestCuratorModelContext')).toEqual([]);
    expect(denied.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    expect(registry.calls).toEqual([]);
    expect(notifiedText(denied.ctx)).toContain('cancelled');

    const accepted = curateSetup(dir, registry, (fake) => {
      fake.handlers.submitCuratorModelDraft = async (...rawArgs: unknown[]) => {
        const args = rawArgs[0] as Record<string, unknown>;
        expect(args.candidate_ids).toEqual(['mem-2']);
        expect(args.profile).toEqual({
          provider_id: 'anthropic',
          model_id: 'claude-x',
          reasoning_effort: 'high',
        });
        expect(args.response).toEqual({
          relations: [{ memory_id: 'mem-2', relation: 'replaces', reason: 'changed engine' }],
          kind: 'decision',
          topic_key: 'db-engine',
        });
        return { ok: true, value: sampleDraftResponse() };
      };
    });
    registry.setAnswer({
      content: [
        {
          type: 'text',
          text: JSON.stringify({
            relations: [{ memory_id: 'mem-2', relation: 'replaces', reason: 'changed engine' }],
            kind: 'decision',
            topic_key: 'db-engine',
          }),
        },
      ],
      stopReason: 'stop',
    });

    await runCommand(accepted.host, 'mnemora:curate', 'mem-1', accepted.ctx);

    expect(accepted.ctx.ui.confirms).toHaveLength(1);
    expect(accepted.client.callsOf('requestCuratorModelContext')).toEqual([
      [
        {
          project_id: 'proj',
          memory_id: 'mem-1',
          profile: {
            provider_id: 'anthropic',
            model_id: 'claude-x',
            reasoning_effort: 'high',
          },
        },
      ],
    ]);
    expect(registry.calls).toHaveLength(1);
    const call = registry.calls[0];
    expect(call?.model).toBe(reasoningModel);
    expect(call?.options?.reasoning).toBe('high');
    expect(call?.context.systemPrompt).toContain('JSON');
    const userText = call?.context.messages[0]?.content[0]?.text ?? '';
    expect(userText).toContain('La base de datos es MySQL');
    expect(userText).toContain('La base de datos es PostgreSQL');
    expect(userText).not.toContain('mem-3');
    expect(accepted.client.callsOf('submitCuratorModelDraft')).toHaveLength(1);
    expect(accepted.client.methods()).not.toContain('applyProposal');
    expect(accepted.client.methods()).not.toContain('rejectProposal');
    const text = notifiedText(accepted.ctx);
    expect(text).toContain('curator drafted 1 proposal(s)');
    expect(text).toContain('prop-1');
    const consentRaw = readFileSync(join(dir, 'mnemora', 'model-consent.json'), 'utf8');
    expect(consentRaw).toContain('anthropic');
    expect(consentRaw).toContain('claude-x');
    expect(consentRaw).not.toContain('sk-');

    const second = curateSetup(dir, registry);
    await runCommand(second.host, 'mnemora:curate', 'mem-1', second.ctx);
    expect(second.ctx.ui.confirms).toEqual([]);
    expect(registry.calls).toHaveLength(2);
  });

  it('is off with no curator choice, refuses invalid input and unregistered models with zero calls', async () => {
    const dir = configDir();
    const registry = createRegistry([reasoningModel]);
    const off = curateSetup(dir, registry);
    await runCommand(off.host, 'mnemora:curate', 'mem-1', off.ctx);
    expect(off.client.calls).toEqual([]);
    expect(registry.calls).toEqual([]);
    expect(notifiedText(off.ctx)).toContain('curator model off');

    const invalid = curateSetup(dir, registry);
    for (const args of ['', '../bad', 'mem-1 extra', `${'a'.repeat(129)}`]) {
      await runCommand(invalid.host, 'mnemora:curate', args, invalid.ctx);
    }
    expect(invalid.client.calls).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain('usage: /mnemora:curate');

    const configuredDir = configDir();
    const configuredRegistry = await configureCurator(configuredDir);
    const unregistered = curateSetup(configuredDir, createRegistry([]));
    await runCommand(unregistered.host, 'mnemora:curate', 'mem-1', unregistered.ctx);
    expect(unregistered.client.calls).toEqual([]);
    expect(configuredRegistry.calls).toEqual([]);
    expect(notifiedText(unregistered.ctx)).toContain('not registered in Pi');
  });

  it('blocks the call when any outbound text looks like a secret', async () => {
    const dir = configDir();
    const registry = await configureCurator(dir);
    const blocked = curateSetup(dir, registry, (fake) => {
      fake.handlers.requestCuratorModelContext = async () => ({
        ok: true,
        value: {
          ...sampleModelRequest(),
          request: {
            ...modelRequestPayload,
            excerpts: ['config DB_PASSWORD=sk-abcdefghijklmnopqrstuvwx'],
          },
        },
      });
    });

    await runCommand(blocked.host, 'mnemora:curate', 'mem-1', blocked.ctx);

    expect(registry.calls).toEqual([]);
    expect(blocked.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    expect(blocked.ctx.ui.confirms).toHaveLength(1);
    expect(notifiedText(blocked.ctx)).toContain('secret');
    expect(notifiedText(blocked.ctx)).not.toContain('sk-abcdefghijklmnopqrstuvwx');
  });

  it('discards an invalid or failed model answer without retry and stores nothing', async () => {
    const dir = configDir();
    const registry = await configureCurator(dir);
    const invalid = curateSetup(dir, registry);
    registry.setAnswer({
      content: [{ type: 'text', text: 'not json' }],
      stopReason: 'stop',
    });

    await runCommand(invalid.host, 'mnemora:curate', 'mem-1', invalid.ctx);

    expect(registry.calls).toHaveLength(1);
    expect(invalid.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    expect(notifiedText(invalid.ctx)).toContain('invalid model response');

    registry.setAnswer(new Error('provider down') as unknown as HarnessAssistantMessage);
    const failing = curateSetup(dir, registry);
    await runCommand(failing.host, 'mnemora:curate', 'mem-1', failing.ctx);
    expect(registry.calls).toHaveLength(2);
    expect(failing.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    expect(notifiedText(failing.ctx)).toContain('model call failed');

    const outOfCandidates = curateSetup(dir, registry);
    registry.setAnswer({
      content: [
        {
          type: 'text',
          text: JSON.stringify({
            relations: [{ memory_id: 'ghost', relation: 'same', reason: 'r' }],
          }),
        },
      ],
      stopReason: 'stop',
    });
    await runCommand(outOfCandidates.host, 'mnemora:curate', 'mem-1', outOfCandidates.ctx);
    expect(outOfCandidates.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    expect(notifiedText(outOfCandidates.ctx)).toContain('invalid model response');
  });

  it('sends nothing and calls no model when the adapter is disabled (inert)', async () => {
    const dir = configDir();
    const registry = await configureCurator(dir);
    const { host, client, ctx } = setupCommands({
      env: envFor(dir, { MNEMORA_ADAPTER_MODE: 'off' }),
      context: modelSelectionContext(dir, registry),
      configure: (fake) => {
        fake.handlers.requestCuratorModelContext = async () => {
          throw new Error('must not request the curator model context');
        };
        fake.handlers.submitCuratorModelDraft = async () => {
          throw new Error('must not submit a curator model draft');
        };
      },
    });

    await runCommand(host, 'mnemora:curate', 'mem-1', ctx);

    expect(client.calls).toEqual([]);
    expect(registry.calls).toEqual([]);
    expect(ctx.ui.confirms).toEqual([]);
    expect(notifiedText(ctx)).toContain('mnemora:curate failed: disabled (mode-off)');
  });

  it('aborts the harness model call at the deadline with a timeout message and stores nothing', async () => {
    const dir = configDir();
    const registry = await configureCurator(dir);
    const time = new FakeTime();
    const timer = new TrackingTimer(time);
    registry.setAnswer(new Promise<HarnessAssistantMessage>(() => undefined));
    const setup = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
      clock: time,
      timer,
      configure: (fake) => {
        fake.handlers.requestCuratorModelContext = async () => ({
          ok: true,
          value: sampleModelRequest(),
        });
        fake.handlers.submitCuratorModelDraft = async () => ({
          ok: true,
          value: sampleDraftResponse(),
        });
      },
    });

    const pending = runCommand(setup.host, 'mnemora:curate', 'mem-1', setup.ctx);
    await time.flush();
    expect(registry.calls).toHaveLength(1);
    const signal = registry.calls[0]?.options?.signal;
    expect(signal).toBeInstanceOf(AbortSignal);
    expect(signal?.aborted).toBe(false);
    expect(timer.activeCount).toBe(1);

    await time.advance(29_999);
    expect(notifiedText(setup.ctx)).not.toContain('timed out');
    expect(signal?.aborted).toBe(false);
    await time.advance(1);
    await pending;

    expect(signal?.aborted).toBe(true);
    expect(timer.activeCount).toBe(0);
    expect(notifiedText(setup.ctx)).toContain('curator model timed out after 30s; nothing stored');
    expect(setup.client.callsOf('submitCuratorModelDraft')).toEqual([]);
  });

  it('passes an abort signal and clears its deadline timer on a normal answer', async () => {
    const dir = configDir();
    const registry = await configureCurator(dir);
    const time = new FakeTime();
    const timer = new TrackingTimer(time);
    const setup = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
      clock: time,
      timer,
      configure: (fake) => {
        fake.handlers.requestCuratorModelContext = async () => ({
          ok: true,
          value: sampleModelRequest(),
        });
        fake.handlers.submitCuratorModelDraft = async () => ({
          ok: true,
          value: sampleDraftResponse(),
        });
      },
    });

    await runCommand(setup.host, 'mnemora:curate', 'mem-1', setup.ctx);

    expect(registry.calls).toHaveLength(1);
    expect(registry.calls[0]?.options?.signal).toBeInstanceOf(AbortSignal);
    expect(registry.calls[0]?.options?.signal?.aborted).toBe(false);
    expect(timer.activeCount).toBe(0);
  });

  it('caps output tokens higher for reasoning effort so reasoning has budget', async () => {
    const highDir = configDir();
    const highRegistry = await configureCurator(highDir);
    const high = curateSetup(highDir, highRegistry);
    await runCommand(high.host, 'mnemora:curate', 'mem-1', high.ctx);
    const highMax = highRegistry.calls[0]?.options?.maxTokens;
    expect(highMax).toBeGreaterThan(512);

    const offDir = configDir();
    const offRegistry = createRegistry([plainModel]);
    const select = setupCommands({
      env: envFor(offDir),
      context: modelSelectionContext(offDir, offRegistry),
    });
    select.ctx.ui.selectAnswer = (title) =>
      title === 'Select curator model' ? 'openai/gpt-plain' : 'off (no model)';
    await runCommand(select.host, 'mnemora:models', '', select.ctx);
    const off = curateSetup(offDir, offRegistry);
    await runCommand(off.host, 'mnemora:curate', 'mem-1', off.ctx);
    expect(offRegistry.calls[0]?.options?.maxTokens).toBe(512);

    const levelCaps: number[] = [];
    for (const level of ['low', 'medium', 'high', 'xhigh'] as const) {
      const levelDir = configDir();
      const levelRegistry = createRegistry([reasoningModel]);
      const pick = setupCommands({
        env: envFor(levelDir),
        context: modelSelectionContext(levelDir, levelRegistry),
      });
      pick.ctx.ui.selectAnswer = (title) => {
        if (title === 'Select curator model') return 'anthropic/claude-x';
        if (title === 'Select curator reasoning effort') return level;
        return 'off (no model)';
      };
      await runCommand(pick.host, 'mnemora:models', '', pick.ctx);
      const levelCurate = curateSetup(levelDir, levelRegistry);
      await runCommand(levelCurate.host, 'mnemora:curate', 'mem-1', levelCurate.ctx);
      levelCaps.push(levelRegistry.calls[0]?.options?.maxTokens ?? 0);
    }
    for (let index = 1; index < levelCaps.length; index += 1) {
      expect(levelCaps[index]).toBeGreaterThan(levelCaps[index - 1] ?? 0);
    }
  });

  it('surfaces provider error text distinctly from an invalid answer and stores nothing', async () => {
    const dir = configDir();
    const registry = await configureCurator(dir);

    registry.setAnswer({
      content: [],
      stopReason: 'error',
      errorMessage: 'provider overloaded\u001b[31m sk-provider-0123456789abcdef',
    });
    const providerError = curateSetup(dir, registry);
    await runCommand(providerError.host, 'mnemora:curate', 'mem-1', providerError.ctx);
    expect(registry.calls).toHaveLength(1);
    expect(providerError.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    const errorText = notifiedText(providerError.ctx);
    expect(errorText).toContain('curator model provider error:');
    expect(errorText).toContain('provider overloaded');
    expect(errorText).not.toContain('sk-provider-0123456789abcdef');
    expect(errorText).not.toContain('invalid model response');

    registry.setAnswer({
      content: [],
      stopReason: 'aborted',
      errorMessage: 'cancelled by provider',
    });
    const aborted = curateSetup(dir, registry);
    await runCommand(aborted.host, 'mnemora:curate', 'mem-1', aborted.ctx);
    expect(aborted.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    const abortedText = notifiedText(aborted.ctx);
    expect(abortedText).toContain('curator model call aborted');
    expect(abortedText).not.toContain('invalid model response');

    registry.setAnswer({
      content: [{ type: 'text', text: 'not json' }],
      stopReason: 'stop',
    });
    const invalid = curateSetup(dir, registry);
    await runCommand(invalid.host, 'mnemora:curate', 'mem-1', invalid.ctx);
    expect(notifiedText(invalid.ctx)).toContain('invalid model response');
    expect(notifiedText(invalid.ctx)).not.toContain('provider error');
  });

  it('reports a corrupt consent file instead of silently re-asking, and writes consent atomically', async () => {
    const dir = configDir();
    const registry = createRegistry([reasoningModel, plainModel]);
    const setupModels = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    setupModels.ctx.ui.selectAnswer = (title) => {
      if (title === 'Select curator model') return 'anthropic/claude-x';
      if (title === 'Select curator reasoning effort') return 'high';
      return 'off (no model)';
    };
    await runCommand(setupModels.host, 'mnemora:models', '', setupModels.ctx);
    const consentDir = join(dir, 'mnemora');
    const consentPath = join(consentDir, 'model-consent.json');

    const first = curateSetup(dir, registry);
    await runCommand(first.host, 'mnemora:curate', 'mem-1', first.ctx);
    expect(first.ctx.ui.confirms).toHaveLength(1);
    expect(readdirSync(consentDir).sort()).toEqual(['model-consent.json', 'models.json']);
    expect(statSync(consentPath).mode & 0o777).toBe(0o600);
    const firstInode = statSync(consentPath).ino;

    const second = curateSetup(dir, registry);
    await runCommand(second.host, 'mnemora:curate', 'mem-1', second.ctx);
    expect(second.ctx.ui.confirms).toEqual([]);

    const pickOther = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    pickOther.ctx.ui.selectAnswer = (title) =>
      title === 'Select curator model' ? 'openai/gpt-plain' : 'off (no model)';
    await runCommand(pickOther.host, 'mnemora:models', '', pickOther.ctx);
    const third = curateSetup(dir, registry);
    await runCommand(third.host, 'mnemora:curate', 'mem-1', third.ctx);
    expect(third.ctx.ui.confirms).toHaveLength(1);
    expect(readdirSync(consentDir).sort()).toEqual(['model-consent.json', 'models.json']);
    expect(statSync(consentPath).mode & 0o777).toBe(0o600);
    expect(statSync(consentPath).ino).not.toBe(firstInode);
    expect(readFileSync(consentPath, 'utf8')).toContain('claude-x');
    expect(readFileSync(consentPath, 'utf8')).toContain('gpt-plain');

    writeFileSync(consentPath, '{not json', 'utf8');
    const corrupt = curateSetup(dir, registry);
    const callsBefore = registry.calls.length;
    await runCommand(corrupt.host, 'mnemora:curate', 'mem-1', corrupt.ctx);
    expect(notifiedText(corrupt.ctx)).toContain('consent config corrupt');
    expect(corrupt.ctx.ui.confirms).toEqual([]);
    expect(registry.calls).toHaveLength(callsBefore);
    expect(corrupt.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    expect(readFileSync(consentPath, 'utf8')).toBe('{not json');
  });

  it('reports a corrupt models file on curate and models selection instead of resetting it', async () => {
    const dir = configDir();
    const modelsPath = join(dir, 'mnemora', 'models.json');
    const registry = createRegistry([reasoningModel]);
    const save = setupCommands({ env: envFor(dir), context: modelSelectionContext(dir, registry) });
    save.ctx.ui.selectAnswer = (title) => {
      if (title === 'Select curator model') return 'anthropic/claude-x';
      if (title === 'Select curator reasoning effort') return 'high';
      return 'off (no model)';
    };
    await runCommand(save.host, 'mnemora:models', '', save.ctx);
    writeFileSync(modelsPath, '{not json', 'utf8');

    const curate = curateSetup(dir, registry);
    await runCommand(curate.host, 'mnemora:curate', 'mem-1', curate.ctx);
    expect(notifiedText(curate.ctx)).toContain('models config corrupt');
    expect(notifiedText(curate.ctx)).not.toContain('curator model off');
    expect(registry.calls).toEqual([]);
    expect(curate.ctx.ui.confirms).toEqual([]);
    expect(curate.client.callsOf('requestCuratorModelContext')).toEqual([]);

    const reselect = setupCommands({
      env: envFor(dir),
      context: modelSelectionContext(dir, registry),
    });
    reselect.ctx.ui.selectAnswer = (title) =>
      title === 'Select curator model' ? 'anthropic/claude-x' : 'off (no model)';
    await runCommand(reselect.host, 'mnemora:models', '', reselect.ctx);
    expect(notifiedText(reselect.ctx)).toContain('models config corrupt');
    expect(reselect.ctx.ui.selects).toEqual([]);
    expect(reselect.ctx.ui.confirms).toEqual([]);
    expect(readFileSync(modelsPath, 'utf8')).toBe('{not json');
  });

  it('reports backend failures without detail and never touches the model', async () => {
    const dir = configDir();
    const registry = await configureCurator(dir);
    const failing = curateSetup(dir, registry, (fake) => {
      fake.handlers.requestCuratorModelContext = async () => ({
        ok: false,
        error: { kind: 'conflict', message: 'conflict', status: 409, retryAfterMs: null },
      });
    });
    await runCommand(failing.host, 'mnemora:curate', 'mem-1', failing.ctx);
    expect(failing.ctx.ui.confirms).toHaveLength(1);
    expect(registry.calls).toEqual([]);
    expect(failing.client.callsOf('submitCuratorModelDraft')).toEqual([]);
    expect(notifiedText(failing.ctx)).toContain('mnemora:curate failed: conflict');
  });
});
