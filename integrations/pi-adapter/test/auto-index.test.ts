import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { ACTIVITY_LINE_CHAR_LIMIT, formatIndexFreshnessLine } from '../src/activity';
import { describeConfig, loadConfig } from '../src/config';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse, mnemoraHealth } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';
import { sampleCaptureResponse, sampleReady } from './samples';

let home: HermeticHome | null = null;
const scratch: string[] = [];

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
  for (const dir of scratch.splice(0)) rmSync(dir, { recursive: true, force: true });
});

function tempDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'mnemora-auto-index-'));
  scratch.push(dir);
  return dir;
}

// The confirmation only happens inside a Git repository, so the fixture roots
// are real repositories (no commits or network needed).
function gitRepo(): string {
  const dir = tempDir();
  execFileSync('git', ['init', '-q'], { cwd: dir, stdio: 'ignore' });
  return dir;
}

function emptyVerdicts() {
  return {
    project_id: 'proj',
    status: 'PROPOSED',
    total: 0,
    limit: 100,
    offset: 0,
    results: [],
  };
}

function projectRegistration(root: string, status = 'PENDING') {
  return {
    tenant_id: 'default',
    project_id: 'proj',
    canonical_root: root,
    languages: ['python'],
    extra_ignores: [],
    freshness: {
      status,
      is_current: status === 'SYNCED',
      created: status === 'PENDING' ? 3 : 0,
      modified: 0,
      deleted: 0,
      unchanged: 0,
      skipped: 0,
      parse_errors: 0,
      sample_paths: [],
      reasons: [],
      last_run: null,
      cached: false,
      age_ms: 0,
    },
  };
}

function codeStatus(root: string, status: string, lastRun: unknown = null) {
  return {
    tenant_id: 'default',
    project_id: 'proj',
    canonical_root: root,
    languages: ['python'],
    extra_ignores: [],
    freshness: {
      status,
      is_current: status === 'SYNCED',
      created: 0,
      modified: 0,
      deleted: 0,
      unchanged: 4,
      skipped: 0,
      parse_errors: 0,
      sample_paths: [],
      reasons: [],
      last_run: lastRun,
      cached: false,
      age_ms: 0,
    },
    last_run: lastRun,
  };
}

function runResponse(status = 'SUCCEEDED') {
  return {
    run_id: 'run-1',
    tenant_id: 'default',
    project_id: 'proj',
    kind: 'sync',
    status,
    started_at: '2026-01-01T00:00:00+00:00',
    finished_at: '2026-01-01T00:00:01+00:00',
    duration_ms: 1000,
    counts: {
      discovered: 4,
      created: 0,
      modified: 1,
      unchanged: 3,
      deleted: 0,
      moved: 0,
      skipped: 0,
      errors: 0,
      symbols: 10,
      edges: 5,
      unresolved: 0,
      duplicates_dropped: 0,
      unsupported_constructs: 0,
    },
    error_summary: null,
    error_files: [],
    skipped: [],
    freshness: codeStatus('/repo', 'SYNCED').freshness,
  };
}

interface SetupOptions {
  readonly env?: Record<string, string | undefined>;
  readonly root?: string;
  readonly freshStatus?: string;
  readonly confirmAnswer?: boolean;
  readonly codeStatusResult?: string;
}

function setup(options: SetupOptions = {}) {
  const root = options.root ?? gitRepo();
  const time = new FakeTime();
  const { fetchImpl, requests } = createFetch((request) => {
    const path = request.url.pathname;
    if (path === '/health') return jsonResponse(mnemoraHealth);
    if (path === '/ready') return jsonResponse(sampleReady);
    if (path === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
    if (path === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
    if (path === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
    if (path === '/v1/spend') return jsonResponse({ accepted: 1, duplicates: 0 });
    if (path === '/v1/projects/proj/code' && request.method === 'PUT') {
      return jsonResponse(projectRegistration(root));
    }
    if (path === '/v1/projects/proj/code/status') {
      return jsonResponse(codeStatus(root, options.codeStatusResult ?? 'PENDING'));
    }
    if (path === '/v1/projects/proj/code/sync') {
      return jsonResponse(runResponse());
    }
    return jsonResponse({ detail: 'not found' }, 404);
  });
  const host = new FakeHost();
  installExtension(host, {
    env: {
      MNEMORA_PROJECT_ID: 'proj',
      MNEMORA_AUTOSTART: '0',
      MNEMORA_REQUEST_TIMEOUT_MS: '200',
      MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: '1',
      MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS: '1',
      ...(options.env ?? {}),
    },
    cwd: root,
    clock: time,
    timer: time,
    fetch: fetchImpl,
  });
  const ctx = new FakeContext({ cwd: root, sessionId: 'sess-auto' });
  ctx.ui.answer = options.confirmAnswer ?? true;
  return {
    host,
    ctx,
    time,
    requests,
    paths: () => requests.map((request) => request.url.pathname),
  };
}

describe('autonomous code index switches and configuration', () => {
  it('defaults to a 20 s quiet debounce and at most one sync per 60 s', () => {
    const config = loadConfig({}, '/tmp/proj');
    expect(config.autoIndex).toEqual({
      enabled: true,
      debounceSeconds: 20,
      minIntervalSeconds: 60,
    });
    expect(Object.isFrozen(config.autoIndex)).toBe(true);
  });

  it('parses and clamps the switches', () => {
    const parsed = (env: Record<string, string>) => loadConfig(env, '/tmp/proj').autoIndex;
    expect(parsed({ MNEMORA_AUTO_INDEX: '0' }).enabled).toBe(false);
    expect(parsed({ MNEMORA_AUTO_INDEX: '1' }).enabled).toBe(true);
    expect(parsed({ MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: '5' }).debounceSeconds).toBe(5);
    expect(parsed({ MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: '0' }).debounceSeconds).toBe(1);
    expect(parsed({ MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: 'soon' }).debounceSeconds).toBe(20);
    expect(parsed({ MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS: '5' }).minIntervalSeconds).toBe(5);
    expect(parsed({ MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS: '0' }).minIntervalSeconds).toBe(1);
    expect(parsed({ MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS: 'x' }).minIntervalSeconds).toBe(60);
  });

  it('shows the switches in describeConfig without printing a state path', () => {
    const enabled = describeConfig(loadConfig({ HOME: '/home/dev' }, '/tmp/proj'));
    expect(enabled).toContain('auto_index: enabled');
    expect(enabled).toContain('auto_index_debounce_seconds: 20');
    expect(enabled).toContain('auto_index_min_interval_seconds: 60');
    const disabled = describeConfig(
      loadConfig(
        { MNEMORA_AUTO_INDEX: '0', MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: '5', HOME: '/home/dev' },
        '/tmp/proj',
      ),
    );
    expect(disabled).toContain('auto_index: disabled');
    expect(disabled).toContain('auto_index_debounce_seconds: 5');
    expect(disabled).not.toContain('/home/dev');
  });
});

describe('root registration confirmation (S11)', () => {
  it('asks once with the absolute root path and registers only after an answer of yes', async () => {
    const { host, ctx, time, requests } = setup({ confirmAnswer: true });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    expect(ctx.ui.confirms).toHaveLength(1);
    expect(ctx.ui.confirms[0]?.message).toContain(ctx.cwd);

    const puts = requests.filter(
      (request) => request.method === 'PUT' && request.url.pathname === '/v1/projects/proj/code',
    );
    expect(puts).toHaveLength(1);
    expect(JSON.parse(puts[0]?.body ?? '{}')).toMatchObject({ root: ctx.cwd });
    // The first index of a newly registered root runs in the background.
    await time.advance(1_000);
    await time.flush();
    expect(requests.some((request) => request.url.pathname.endsWith('/code/sync'))).toBe(true);
  });

  it('registers nothing when there is no answer', async () => {
    const { host, ctx, time, requests } = setup();
    // An unanswered confirmation never resolves: no answer registers nothing.
    const pendingConfirm = new Promise<boolean>(() => undefined);
    const originalConfirm = ctx.ui.confirm.bind(ctx.ui);
    ctx.ui.confirm = (title, message) => {
      void originalConfirm(title, message);
      return pendingConfirm;
    };
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await time.advance(120_000);
    await time.flush();

    expect(ctx.ui.confirms).toHaveLength(1);
    expect(requests.some((request) => request.method === 'PUT')).toBe(false);
    expect(requests.some((request) => request.url.pathname.endsWith('/code/sync'))).toBe(false);
  });

  it('remembers a refusal per root and does not ask again in a later session', async () => {
    const root = gitRepo();
    const first = setup({ root, confirmAnswer: false });
    await first.host.emit('session_start', { reason: 'startup' }, first.ctx);
    await first.time.flush();
    expect(first.ctx.ui.confirms).toHaveLength(1);
    expect(first.requests.some((request) => request.method === 'PUT')).toBe(false);

    const second = setup({ root, confirmAnswer: true });
    await second.host.emit('session_start', { reason: 'startup' }, second.ctx);
    await second.time.flush();
    await second.time.advance(120_000);
    await second.time.flush();
    expect(second.ctx.ui.confirms).toHaveLength(0);
    expect(second.requests.some((request) => request.method === 'PUT')).toBe(false);
  });

  it('stores the decision in adapter configuration, never with credentials', async () => {
    const root = gitRepo();
    const { host, ctx, time } = setup({
      root,
      env: { MNEMORA_API_TOKEN: 'tok-0123456789abcdef' },
      confirmAnswer: true,
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    const raw = readFileSync(
      join(process.env.XDG_CONFIG_HOME ?? '', 'mnemora', 'code-roots.json'),
      'utf8',
    );
    expect(raw).toContain(root);
    expect(raw).not.toContain('tok-0123456789abcdef');
    expect(raw.toLowerCase()).not.toContain('token');
    expect(raw.toLowerCase()).not.toContain('authorization');
  });

  it('never asks again when the root was already accepted earlier', async () => {
    const root = gitRepo();
    const first = setup({ root, confirmAnswer: true });
    await first.host.emit('session_start', { reason: 'startup' }, first.ctx);
    await first.time.flush();
    expect(first.ctx.ui.confirms).toHaveLength(1);
    expect(first.requests.some((request) => request.method === 'PUT')).toBe(true);

    const second = setup({ root, confirmAnswer: true });
    await second.host.emit('session_start', { reason: 'startup' }, second.ctx);
    await second.time.flush();
    expect(second.ctx.ui.confirms).toHaveLength(0);
    expect(second.requests.some((request) => request.method === 'PUT')).toBe(false);
    // The accepted root still gets its freshness check and background refresh.
    expect(second.requests.some((request) => request.url.pathname.endsWith('/code/status'))).toBe(
      true,
    );
  });

  it('does not ask outside a Git repository', async () => {
    const { host, ctx, time, requests } = setup({ root: tempDir() });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await time.advance(120_000);
    await time.flush();

    expect(ctx.ui.confirms).toHaveLength(0);
    expect(requests.some((request) => request.method === 'PUT')).toBe(false);
  });

  it('never registers a root from an agent tool call', async () => {
    const { host, ctx, time, requests } = setup();
    const codeTool = host.tools.find((tool) => tool.name === 'mnemora_code');
    expect(codeTool).toBeDefined();
    for (const action of ['register', 'index', 'sync']) {
      const result = await codeTool!.execute(
        't1',
        { action, query: 'x', path: '/repo' },
        undefined,
        undefined,
        ctx,
      );
      expect(result.isError).toBe(true);
    }
    await time.flush();
    expect(requests.some((request) => request.method === 'PUT')).toBe(false);
  });
});

describe('debounced background incremental sync from FILE_CHANGED', () => {
  it('debounces a burst of file changes into one sync after the quiet period', async () => {
    const root = gitRepo();
    const { host, ctx, time, requests, paths } = setup({ root });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    const before = requests.length;

    const burst = async (count: number, start: number) => {
      for (let index = 0; index < count; index += 1) {
        const id = `w${start + index}`;
        await host.emit(
          'tool_execution_start',
          { toolCallId: id, toolName: 'write', args: { path: `src/f${index}.py` } },
          ctx,
        );
        await host.emit(
          'tool_execution_end',
          { toolCallId: id, toolName: 'write', isError: false },
          ctx,
        );
      }
    };

    await burst(3, 0);
    await time.advance(999);
    await time.flush();
    expect(paths().slice(before)).not.toContain('/v1/projects/proj/code/sync');

    await time.advance(1);
    await time.flush();
    const syncs = paths().filter((path) => path === '/v1/projects/proj/code/sync');
    expect(syncs).toHaveLength(1);
  });

  it('limits syncs to at most one per min interval', async () => {
    const root = gitRepo();
    const { host, ctx, time, paths } = setup({
      root,
      env: {
        MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: '1',
        MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS: '60',
      },
    });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    const write = async (id: string) => {
      await host.emit(
        'tool_execution_start',
        { toolCallId: id, toolName: 'write', args: { path: `src/${id}.py` } },
        ctx,
      );
      await host.emit(
        'tool_execution_end',
        { toolCallId: id, toolName: 'write', isError: false },
        ctx,
      );
    };

    await write('a');
    await time.advance(1_000);
    await time.flush();
    expect(paths().filter((p) => p === '/v1/projects/proj/code/sync')).toHaveLength(1);

    await write('b');
    await time.advance(1_000);
    await time.flush();
    // The quiet period elapsed, but the minimum interval has not: no second sync yet.
    expect(paths().filter((p) => p === '/v1/projects/proj/code/sync')).toHaveLength(1);

    await time.advance(59_000);
    await time.flush();
    expect(paths().filter((p) => p === '/v1/projects/proj/code/sync')).toHaveLength(2);
  });

  it('never blocks a turn: file change events return without waiting for a sync', async () => {
    const root = gitRepo();
    const time = new FakeTime();
    const pending: { release: (() => void) | null } = { release: null };
    const { fetchImpl } = createFetch((request) => {
      const path = request.url.pathname;
      if (path === '/health') return jsonResponse(mnemoraHealth);
      if (path === '/ready') return jsonResponse(sampleReady);
      if (path === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
      if (path === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
      if (path === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
      if (path === '/v1/projects/proj/code/status') {
        return jsonResponse(codeStatus(root, 'SYNCED'));
      }
      if (path === '/v1/projects/proj/code/sync') {
        return new Promise<Response>((resolve) => {
          pending.release = () => resolve(jsonResponse(runResponse()));
        });
      }
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const host = new FakeHost();
    installExtension(host, {
      env: {
        MNEMORA_PROJECT_ID: 'proj',
        MNEMORA_AUTOSTART: '0',
        MNEMORA_REQUEST_TIMEOUT_MS: '200',
        MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: '1',
        MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS: '1',
      },
      cwd: root,
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: root, sessionId: 'sess-nonblocking' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await host.emit(
      'tool_execution_start',
      { toolCallId: 'w1', toolName: 'write', args: { path: 'src/a.py' } },
      ctx,
    );
    const started = Date.now();
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'w1', toolName: 'write', isError: false },
      ctx,
    );
    await time.advance(1_000);
    await time.flush();
    // The sync request is in flight; the events above already returned.
    expect(Date.now() - started).toBeLessThan(500);
    expect(pending.release).not.toBeNull();
    pending.release?.();
    await time.flush();
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
  });

  it('fails open: a sync error never surfaces into a hook or tool', async () => {
    const root = gitRepo();
    const time = new FakeTime();
    const { fetchImpl, requests } = createFetch((request) => {
      const path = request.url.pathname;
      if (path === '/health') return jsonResponse(mnemoraHealth);
      if (path === '/ready') return jsonResponse(sampleReady);
      if (path === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
      if (path === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
      if (path === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
      if (path === '/v1/projects/proj/code/status') {
        return jsonResponse(codeStatus(root, 'SYNCED'));
      }
      if (path === '/v1/projects/proj/code/sync') {
        return jsonResponse({ detail: 'internal error' }, 500);
      }
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const host = new FakeHost();
    installExtension(host, {
      env: {
        MNEMORA_PROJECT_ID: 'proj',
        MNEMORA_AUTOSTART: '0',
        MNEMORA_REQUEST_TIMEOUT_MS: '200',
        MNEMORA_AUTO_INDEX_DEBOUNCE_SECONDS: '1',
        MNEMORA_AUTO_INDEX_MIN_INTERVAL_SECONDS: '1',
      },
      cwd: root,
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: root, sessionId: 'sess-fail' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await host.emit(
      'tool_execution_start',
      { toolCallId: 'w1', toolName: 'write', args: { path: 'src/a.py' } },
      ctx,
    );
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'w1', toolName: 'write', isError: false },
      ctx,
    );
    await time.advance(1_000);
    await time.flush();
    expect(requests.some((request) => request.url.pathname.endsWith('/code/sync'))).toBe(true);
    expect(host.handlerErrors).toEqual([]);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
  });
});

describe('auto index switch off', () => {
  it('asks nothing, schedules nothing and sends nothing when MNEMORA_AUTO_INDEX=0', async () => {
    const root = gitRepo();
    const time = new FakeTime();
    const { fetchImpl, requests } = createFetch((request) => {
      const path = request.url.pathname;
      if (path === '/health') return jsonResponse(mnemoraHealth);
      if (path === '/ready') return jsonResponse(sampleReady);
      if (path === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
      if (path === '/v1/memory/proposals') return jsonResponse({ proposals: [] });
      if (path === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
      if (path === '/v1/projects/proj/code/status') {
        return jsonResponse(codeStatus(root, 'PENDING'));
      }
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const host = new FakeHost();
    const handle = installExtension(host, {
      env: {
        MNEMORA_PROJECT_ID: 'proj',
        MNEMORA_AUTOSTART: '0',
        MNEMORA_REQUEST_TIMEOUT_MS: '200',
        MNEMORA_AUTO_INDEX: '0',
      },
      cwd: root,
      clock: time,
      timer: time,
      fetch: fetchImpl,
    });
    const ctx = new FakeContext({ cwd: root, sessionId: 'sess-off' });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await host.emit(
      'tool_execution_start',
      { toolCallId: 'w1', toolName: 'write', args: { path: 'src/a.py' } },
      ctx,
    );
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'w1', toolName: 'write', isError: false },
      ctx,
    );
    await time.advance(120_000);
    await time.flush();

    expect(ctx.ui.confirms).toHaveLength(0);
    expect(requests.some((request) => request.method === 'PUT')).toBe(false);
    expect(requests.some((request) => request.url.pathname.endsWith('/code/sync'))).toBe(false);
    expect(requests.some((request) => request.url.pathname.endsWith('/code/status'))).toBe(false);
    expect(handle.codeIndex.pendingSync()).toBe(false);
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
  });
});

describe('root decision state file', () => {
  it('writes the decision file owner-only and re-asks after a corrupt file', async () => {
    const root = gitRepo();
    const stateDir = join(process.env.XDG_CONFIG_HOME ?? '', 'mnemora');
    const statePath = join(stateDir, 'code-roots.json');
    const first = setup({ root, confirmAnswer: false });
    await first.host.emit('session_start', { reason: 'startup' }, first.ctx);
    await first.time.flush();
    const { statSync } = await import('node:fs');
    expect(statSync(statePath).mode & 0o777).toBe(0o600);

    // A corrupt file is never trusted as an acceptance: the person is asked again.
    const { writeFileSync } = await import('node:fs');
    writeFileSync(statePath, 'not json', 'utf8');
    const second = setup({ root, confirmAnswer: true });
    await second.host.emit('session_start', { reason: 'startup' }, second.ctx);
    await second.time.flush();
    expect(second.ctx.ui.confirms).toHaveLength(1);
    expect(second.requests.some((request) => request.method === 'PUT')).toBe(true);
    await first.host.emit('session_shutdown', { reason: 'quit' }, first.ctx);
    await second.host.emit('session_shutdown', { reason: 'quit' }, second.ctx);
  });
});

describe('freshness activity line (S10, S11)', () => {
  it('renders the index freshness state as one bounded activity line', () => {
    expect(formatIndexFreshnessLine({ status: 'SYNCED', isCurrent: true })).toBe('índice al día');
    expect(formatIndexFreshnessLine({ status: 'PENDING', isCurrent: false, created: 3 })).toBe(
      'índice pendiente · no actualizado · 3 cambios',
    );
    expect(formatIndexFreshnessLine({ status: 'DEGRADED', isCurrent: false, modified: 1 })).toBe(
      'índice degradado · no actualizado · 1 cambio',
    );
    for (const line of [
      formatIndexFreshnessLine({ status: 'PENDING', isCurrent: false, created: 999_999 }),
      formatIndexFreshnessLine({ status: 'UNKNOWN', isCurrent: false, modified: 999_999 }),
    ]) {
      expect(line).not.toContain('\n');
      expect(line.length).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);
    }
  });

  it('shows the freshness line after a background sync, without injecting tokens', async () => {
    const root = gitRepo();
    const { host, ctx, time } = setup({ root });
    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await host.emit(
      'tool_execution_start',
      { toolCallId: 'w1', toolName: 'write', args: { path: 'src/a.py' } },
      ctx,
    );
    await host.emit(
      'tool_execution_end',
      { toolCallId: 'w1', toolName: 'write', isError: false },
      ctx,
    );
    await time.advance(1_000);
    await time.flush();

    const lines = ctx.ui.notifications.map((notification) => notification.message);
    expect(lines).toContain('índice al día');
    for (const line of lines) {
      expect(line).not.toContain('\n');
      expect(line.length).toBeLessThanOrEqual(ACTIVITY_LINE_CHAR_LIMIT);
    }
    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
  });

  it('keeps the freshness line silent when the activity level is off or quiet', async () => {
    for (const level of ['off', 'quiet']) {
      const root = gitRepo();
      const { host, ctx, time } = setup({
        root,
        env: { MNEMORA_ACTIVITY: level, MNEMORA_ACTIVITY_FRAGMENT: '0' },
      });
      await host.emit('session_start', { reason: 'startup' }, ctx);
      await time.flush();
      await host.emit(
        'tool_execution_start',
        { toolCallId: 'w1', toolName: 'write', args: { path: 'src/a.py' } },
        ctx,
      );
      await host.emit(
        'tool_execution_end',
        { toolCallId: 'w1', toolName: 'write', isError: false },
        ctx,
      );
      await time.advance(1_000);
      await time.flush();
      expect(
        ctx.ui.notifications.some((notification) => notification.message.startsWith('índice')),
        level,
      ).toBe(false);
      await host.emit('session_shutdown', { reason: 'quit' }, ctx);
      await time.flush();
    }
  });
});
