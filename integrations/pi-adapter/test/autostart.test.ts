import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createAutostart,
  type AutostartFs,
  type BackendAutostart,
  type SpawnLike,
} from '../src/autostart';
import type { FetchLike } from '../src/client';
import { loadConfig } from '../src/config';
import { installExtension } from '../src/wiring';
import { createFetch, jsonResponse, mnemoraHealth } from './fake-http';
import { FakeTime } from './fake-time';
import { FakeContext, FakeHost } from './support/fake-host';
import { sampleCaptureResponse, sampleReady } from './samples';

const BASE_URL = 'http://127.0.0.1:8123';
const VALID_TOKEN = 'test-token-0123456789abcdef';
const BACKEND_DIR = fileURLToPath(new URL('../../../backend', import.meta.url));

let tempDir = '';

beforeEach(() => {
  tempDir = mkdtempSync(join(tmpdir(), 'mnemora-autostart-test-'));
});

afterEach(() => {
  if (tempDir !== '') rmSync(tempDir, { recursive: true, force: true });
});

interface SpawnCall {
  readonly command: string;
  readonly args: readonly string[];
  readonly options: Parameters<SpawnLike>[2];
}

interface SpawnState {
  readonly calls: SpawnCall[];
  mode: 'ok' | 'null' | 'throw';
}

interface FsCall {
  readonly op: 'mkdir' | 'stat' | 'truncate' | 'open' | 'close';
  readonly path?: string;
  readonly flags?: string;
  readonly fd?: number;
  readonly size?: number;
  readonly len?: number;
}

interface FakeFsOptions {
  readonly sizes?: Readonly<Record<string, number>>;
  readonly failMkdir?: boolean;
  readonly failOpen?: boolean;
}

interface FakeCommandFs {
  statSync(path: string): { readonly mode: number; isFile(): boolean };
}

function createFakeCommandFs(
  entries: Record<string, { mode: number; isFile?: boolean }>,
): FakeCommandFs {
  return {
    statSync: (path) => {
      const entry = entries[path];
      if (entry === undefined) throw new Error(`ENOENT: ${path}`);
      return { mode: entry.mode, isFile: () => entry.isFile ?? true };
    },
  };
}

const MISSING_BACKEND_MESSAGE =
  'Mnemora backend not found. Install it with: uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"';

function createFakeFs(calls: FsCall[], options: FakeFsOptions = {}): AutostartFs {
  let nextFd = 40;
  const sizes = new Map(Object.entries(options.sizes ?? {}));
  return {
    mkdirSync: (path) => {
      calls.push({ op: 'mkdir', path });
      if (options.failMkdir === true) throw new Error('mkdir failed');
    },
    statSync: (path) => {
      const size = sizes.get(path) ?? 0;
      calls.push({ op: 'stat', path, size });
      return { size };
    },
    truncateSync: (path, len) => {
      calls.push({ op: 'truncate', path, len });
      sizes.set(path, len);
    },
    openSync: (path, flags) => {
      const fd = nextFd++;
      calls.push({ op: 'open', path, flags, fd });
      if (options.failOpen === true) throw new Error('open failed');
      return fd;
    },
    closeSync: (fd) => {
      calls.push({ op: 'close', fd });
    },
  };
}

interface AutostartSetup {
  readonly configEnv?: Record<string, string | undefined>;
  readonly env?: Record<string, string | undefined>;
  readonly health?: (call: number) => Response;
  readonly spawnState?: Partial<SpawnState>;
  readonly fsOptions?: FakeFsOptions;
  readonly commandFs?: FakeCommandFs;
}

function setupAutostart(options: AutostartSetup = {}) {
  const time = new FakeTime();
  const pythonPath = join(tempDir, 'fake-python');
  const config = loadConfig(
    {
      MNEMORA_URL: BASE_URL,
      MNEMORA_REQUEST_TIMEOUT_MS: '200',
      ...options.configEnv,
    },
    '/tmp/proj',
  );
  const logPath = join(tempDir, 'mnemora', 'mnemora-backend.log');
  const fsCalls: FsCall[] = [];
  const fs = createFakeFs(fsCalls, options.fsOptions);
  const env: Record<string, string | undefined> = {
    MNEMORA_BACKEND_PYTHON: pythonPath,
    XDG_STATE_HOME: tempDir,
    ...options.env,
  };
  let healthCalls = 0;
  const { fetchImpl, requests } = createFetch((request) => {
    if (request.url.pathname === '/health') {
      healthCalls += 1;
      return (options.health ?? (() => jsonResponse(mnemoraHealth)))(healthCalls);
    }
    return jsonResponse({ detail: 'not found' }, 404);
  });
  const spawnState: SpawnState = {
    calls: [],
    mode: options.spawnState?.mode ?? 'ok',
  };
  const spawn: SpawnLike = (command, args, spawnOptions) => {
    spawnState.calls.push({ command, args, options: spawnOptions });
    if (spawnState.mode === 'throw') throw new Error('spawn failed');
    if (spawnState.mode === 'null') return null;
    return { pid: 7001, unref() {} };
  };
  const autostart = createAutostart({
    config,
    env,
    clock: time,
    timer: time,
    fetch: fetchImpl,
    spawn,
    fs,
    ...(options.commandFs === undefined ? {} : { commandFs: options.commandFs }),
  });
  return { autostart, time, pythonPath, requests, spawnState, config, fsCalls, logPath };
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

describe('autostart start', () => {
  it('spawns a detached mnemora.serve backend with the idle shutdown env when /health is down', async () => {
    const { autostart, pythonPath, requests, spawnState, fsCalls, logPath } = setupAutostart({
      configEnv: { MNEMORA_AUTOSTART_IDLE_SECONDS: '45' },
      health: (call) =>
        call === 1 ? jsonResponse({ detail: 'starting' }, 503) : jsonResponse(mnemoraHealth),
    });

    await autostart.start();

    expect(spawnState.calls).toHaveLength(1);
    const call = spawnState.calls[0]!;
    expect(call.command).toBe(pythonPath);
    expect(call.args).toEqual(['-m', 'mnemora.serve', '--host', '127.0.0.1', '--port', '8123']);
    expect(call.options.detached).toBe(true);
    const openCall = fsCalls.find((entry) => entry.op === 'open');
    expect(openCall?.path).toBe(logPath);
    expect(openCall?.flags).toBe('a');
    expect(fsCalls).toContainEqual({ op: 'mkdir', path: join(tempDir, 'mnemora') });
    expect(call.options.stdio).toEqual(['ignore', openCall?.fd, openCall?.fd]);
    expect(call.options.cwd).toBe(BACKEND_DIR);
    expect(call.options.env.MNEMORA_IDLE_SHUTDOWN_SECONDS).toBe('45');
    expect(call.options.env.MNEMORA_BACKEND_PYTHON).toBe(pythonPath);
    expect(requests.map((request) => request.url.pathname)).toEqual(['/health', '/health']);
    expect(autostart.degraded?.()).toBe(false);
  });

  it('prefers an executable mnemora found on PATH and runs mnemora serve', async () => {
    const binDir = join(tempDir, 'bin');
    const mnemora = join(binDir, 'mnemora');
    const missingDir = join(tempDir, 'missing-bin');
    const { autostart, spawnState, fsCalls, logPath } = setupAutostart({
      configEnv: { MNEMORA_AUTOSTART_IDLE_SECONDS: '45' },
      env: {
        MNEMORA_BACKEND_PYTHON: '',
        PATH: `${missingDir}:${binDir}`,
      },
      commandFs: createFakeCommandFs({ [mnemora]: { mode: 0o755 } }),
      health: (call) =>
        call === 1 ? jsonResponse({ detail: 'starting' }, 503) : jsonResponse(mnemoraHealth),
    });

    await autostart.start();

    expect(spawnState.calls).toHaveLength(1);
    const call = spawnState.calls[0]!;
    expect(call.command).toBe(mnemora);
    expect(call.args).toEqual(['serve', '--host', '127.0.0.1', '--port', '8123']);
    expect(call.options.detached).toBe(true);
    const openCall = fsCalls.find((entry) => entry.op === 'open');
    expect(openCall?.path).toBe(logPath);
    expect(call.options.stdio).toEqual(['ignore', openCall?.fd, openCall?.fd]);
    expect(call.options.cwd).toBe(BACKEND_DIR);
    expect(call.options.env.MNEMORA_IDLE_SHUTDOWN_SECONDS).toBe('45');
    expect(autostart.degraded?.()).toBe(false);
  });

  it('falls back to the repo checkout venv when no mnemora is on PATH', async () => {
    const binDir = join(tempDir, 'empty-bin');
    const venvPython = join(BACKEND_DIR, '.venv', 'bin', 'python');
    const { autostart, spawnState } = setupAutostart({
      env: { MNEMORA_BACKEND_PYTHON: '', PATH: binDir },
      commandFs: createFakeCommandFs({ [venvPython]: { mode: 0o755 } }),
      health: (call) =>
        call === 1 ? jsonResponse({ detail: 'starting' }, 503) : jsonResponse(mnemoraHealth),
    });

    await autostart.start();

    expect(spawnState.calls).toHaveLength(1);
    const call = spawnState.calls[0]!;
    expect(call.command).toBe(venvPython);
    expect(call.args).toEqual(['-m', 'mnemora.serve', '--host', '127.0.0.1', '--port', '8123']);
    expect(call.options.cwd).toBe(BACKEND_DIR);
  });

  it('prefers MNEMORA_BACKEND_PYTHON over an executable mnemora on PATH', async () => {
    const binDir = join(tempDir, 'bin');
    const mnemora = join(binDir, 'mnemora');
    const venvPython = join(BACKEND_DIR, '.venv', 'bin', 'python');
    const { autostart, pythonPath, spawnState } = setupAutostart({
      env: { PATH: binDir },
      commandFs: createFakeCommandFs({
        [mnemora]: { mode: 0o755 },
        [venvPython]: { mode: 0o755 },
      }),
      health: (call) =>
        call === 1 ? jsonResponse({ detail: 'starting' }, 503) : jsonResponse(mnemoraHealth),
    });

    await autostart.start();

    expect(spawnState.calls).toHaveLength(1);
    const call = spawnState.calls[0]!;
    expect(call.command).toBe(pythonPath);
    expect(call.args).toEqual(['-m', 'mnemora.serve', '--host', '127.0.0.1', '--port', '8123']);
  });

  it('ignores a non-executable mnemora on PATH', async () => {
    const binDir = join(tempDir, 'bin');
    const mnemora = join(binDir, 'mnemora');
    const { autostart, time, spawnState } = setupAutostart({
      env: { MNEMORA_BACKEND_PYTHON: '', PATH: binDir },
      commandFs: createFakeCommandFs({ [mnemora]: { mode: 0o644 } }),
      health: () => jsonResponse({ detail: 'down' }, 503),
    });

    const starting = autostart.start();
    await time.flush();
    await time.advance(10_000);
    await starting;

    expect(spawnState.calls).toEqual([]);
    expect(autostart.degraded?.()).toBe(true);
    expect(autostart.unavailableMessage?.()).toBe(MISSING_BACKEND_MESSAGE);
  });

  it('does not spawn and degrades with an actionable message when no backend command exists', async () => {
    const { autostart, time, requests, spawnState } = setupAutostart({
      env: { MNEMORA_BACKEND_PYTHON: '', PATH: join(tempDir, 'empty-bin') },
      commandFs: createFakeCommandFs({}),
      health: () => jsonResponse({ detail: 'down' }, 503),
    });

    const starting = autostart.start();
    await time.flush();
    await time.advance(10_000);
    await starting;

    expect(spawnState.calls).toEqual([]);
    expect(requests.map((request) => request.url.pathname)).toEqual(['/health']);
    expect(autostart.degraded?.()).toBe(true);
    expect(autostart.unavailableMessage?.()).toBe(MISSING_BACKEND_MESSAGE);
  });

  it('appends backend output to one log file and leaves a small log untruncated', async () => {
    const expectedLogPath = join(tempDir, 'mnemora', 'mnemora-backend.log');
    const { autostart, time, spawnState, fsCalls, logPath } = setupAutostart({
      env: { MNEMORA_API_TOKEN: VALID_TOKEN },
      health: () => jsonResponse({ detail: 'down' }, 503),
      fsOptions: { sizes: { [expectedLogPath]: 1024 } },
    });

    const first = autostart.start();
    await time.flush();
    await time.advance(10_000);
    await first;
    autostart.stop();
    const second = autostart.start();
    await time.flush();
    await time.advance(10_000);
    await second;

    expect(spawnState.calls).toHaveLength(2);
    const opens = fsCalls.filter((entry) => entry.op === 'open');
    expect(opens).toHaveLength(2);
    expect(opens.map((entry) => entry.path)).toEqual([logPath, logPath]);
    expect(opens.map((entry) => entry.flags)).toEqual(['a', 'a']);
    expect(fsCalls.filter((entry) => entry.op === 'truncate')).toEqual([]);
    expect(spawnState.calls[0]?.options.stdio).toEqual(['ignore', opens[0]?.fd, opens[0]?.fd]);
    expect(spawnState.calls[1]?.options.stdio).toEqual(['ignore', opens[1]?.fd, opens[1]?.fd]);
    expect(fsCalls.map((entry) => entry.op)).toEqual([
      'mkdir',
      'stat',
      'open',
      'close',
      'mkdir',
      'stat',
      'open',
      'close',
    ]);
    expect(fsCalls.filter((entry) => entry.op === 'stat').map((entry) => entry.size)).toEqual([
      1024, 1024,
    ]);
    expect(JSON.stringify(fsCalls)).not.toContain(VALID_TOKEN);
  });

  it('truncates a log larger than 1 MiB once before appending', async () => {
    const expectedLogPath = join(tempDir, 'mnemora', 'mnemora-backend.log');
    const { autostart, spawnState, fsCalls, logPath } = setupAutostart({
      health: (call) =>
        call === 1 ? jsonResponse({ detail: 'starting' }, 503) : jsonResponse(mnemoraHealth),
      fsOptions: { sizes: { [expectedLogPath]: 2 * 1024 * 1024 } },
    });

    await autostart.start();

    expect(spawnState.calls).toHaveLength(1);
    const truncates = fsCalls.filter((entry) => entry.op === 'truncate');
    expect(truncates).toEqual([{ op: 'truncate', path: logPath, len: 0 }]);
    const openCall = fsCalls.find((entry) => entry.op === 'open');
    expect(openCall?.flags).toBe('a');
    expect(fsCalls.map((entry) => entry.op)).toEqual([
      'mkdir',
      'stat',
      'truncate',
      'open',
      'close',
    ]);
    expect(spawnState.calls[0]?.options.stdio).toEqual(['ignore', openCall?.fd, openCall?.fd]);
  });

  it('does not spawn when /health already answers', async () => {
    const { autostart, requests, spawnState } = setupAutostart();

    await autostart.start();

    expect(spawnState.calls).toEqual([]);
    expect(requests.map((request) => request.url.pathname)).toEqual(['/health']);
    expect(autostart.degraded?.()).toBe(false);
  });

  it('does not spawn for a non-loopback URL', async () => {
    const { autostart, requests, spawnState } = setupAutostart({
      configEnv: {
        MNEMORA_URL: 'https://mnemora.example.com',
        MNEMORA_ALLOW_REMOTE: '1',
        MNEMORA_API_TOKEN: VALID_TOKEN,
      },
    });

    await autostart.start();

    expect(requests).toEqual([]);
    expect(spawnState.calls).toEqual([]);
  });

  it('does not spawn when MNEMORA_AUTOSTART=0', async () => {
    const { autostart, requests, spawnState } = setupAutostart({
      configEnv: { MNEMORA_AUTOSTART: '0' },
    });

    await autostart.start();

    expect(requests).toEqual([]);
    expect(spawnState.calls).toEqual([]);
  });

  it('degrades without throwing when spawn throws', async () => {
    const { autostart, time, requests, spawnState } = setupAutostart({
      health: () => jsonResponse({ detail: 'down' }, 503),
      spawnState: { mode: 'throw' },
    });

    await expect(autostart.start()).resolves.toBeUndefined();

    expect(autostart.degraded?.()).toBe(true);
    expect(spawnState.calls).toHaveLength(1);
    const requestCount = requests.length;
    await time.advance(60_000);
    expect(requests).toHaveLength(requestCount);
    expect(spawnState.calls).toHaveLength(1);
  });

  it('degrades without throwing when spawn returns null', async () => {
    const { autostart, spawnState } = setupAutostart({
      health: () => jsonResponse({ detail: 'down' }, 503),
      spawnState: { mode: 'null' },
    });

    await expect(autostart.start()).resolves.toBeUndefined();

    expect(autostart.degraded?.()).toBe(true);
    expect(spawnState.calls).toHaveLength(1);
  });

  it('degrades after the bounded health timeout without retrying before the cooldown', async () => {
    const { autostart, time, requests, spawnState } = setupAutostart({
      health: () => jsonResponse({ detail: 'down' }, 503),
    });

    const starting = autostart.start();
    await time.flush();
    await time.advance(10_000);
    await starting;

    expect(autostart.degraded?.()).toBe(true);
    expect(spawnState.calls).toHaveLength(1);
    const requestCount = requests.length;
    await time.advance(60_000);
    expect(requests).toHaveLength(requestCount);
  });
});

describe('autostart heartbeat and recovery', () => {
  it('sends /health every idle/3 while active and clears at stop', async () => {
    const { autostart, time, requests, spawnState } = setupAutostart({
      configEnv: { MNEMORA_AUTOSTART_IDLE_SECONDS: '30' },
    });

    await autostart.start();
    expect(requests).toHaveLength(1);

    await time.advance(9_999);
    expect(requests).toHaveLength(1);

    await time.advance(1);
    expect(requests).toHaveLength(2);

    await time.advance(20_000);
    expect(requests).toHaveLength(4);
    expect(spawnState.calls).toEqual([]);

    autostart.stop();
    const countAtStop = requests.length;
    await time.advance(60_000);
    expect(requests).toHaveLength(countAtStop);
    expect(spawnState.calls).toEqual([]);
  });

  it('respawns after a heartbeat failure with a 30 s cooldown and at most 3 attempts per session', async () => {
    const { autostart, time, spawnState } = setupAutostart({
      configEnv: { MNEMORA_AUTOSTART_IDLE_SECONDS: '60' },
      health: (call) => (call === 1 ? jsonResponse(mnemoraHealth) : jsonResponse({}, 503)),
    });

    await autostart.start();
    expect(spawnState.calls).toEqual([]);

    await time.advance(20_000);
    await time.flush();
    expect(spawnState.calls).toHaveLength(1);

    await time.advance(20_000);
    await time.flush();
    expect(spawnState.calls).toHaveLength(1);

    await time.advance(19_999);
    await time.flush();
    expect(spawnState.calls).toHaveLength(1);

    await time.advance(1);
    await time.flush();
    expect(spawnState.calls).toHaveLength(2);

    await time.advance(40_000);
    await time.flush();
    expect(spawnState.calls).toHaveLength(3);

    await time.advance(80_000);
    await time.flush();
    expect(spawnState.calls).toHaveLength(3);
    expect(autostart.degraded?.()).toBe(true);
  });

  it('recovers from a normal request failure only when /health is down, single-flight', async () => {
    let down = false;
    const { autostart, time, spawnState } = setupAutostart({
      health: () => (down ? jsonResponse({ detail: 'down' }, 503) : jsonResponse(mnemoraHealth)),
    });

    await autostart.start();
    autostart.notifyUnavailable?.();
    await time.flush();
    expect(spawnState.calls).toEqual([]);

    down = true;
    autostart.notifyUnavailable?.();
    await time.flush();
    expect(spawnState.calls).toHaveLength(1);

    autostart.notifyUnavailable?.();
    await time.flush();
    expect(spawnState.calls).toHaveLength(1);

    await time.advance(10_000);
    await time.flush();
    expect(autostart.degraded?.()).toBe(true);
  });

  it('resets the respawn budget after a confirmed healthy recovery', async () => {
    let failuresLeft = 0;
    let alwaysDown = false;
    const { autostart, time, spawnState } = setupAutostart({
      configEnv: { MNEMORA_AUTOSTART_IDLE_SECONDS: '30' },
      health: () => {
        if (alwaysDown) return jsonResponse({ detail: 'down' }, 503);
        if (failuresLeft > 0) {
          failuresLeft -= 1;
          return jsonResponse({ detail: 'down' }, 503);
        }
        return jsonResponse(mnemoraHealth);
      },
    });

    await autostart.start();
    expect(spawnState.calls).toEqual([]);

    for (let cycle = 0; cycle < 4; cycle += 1) {
      failuresLeft = 1;
      await time.advance(40_000);
      await time.flush();
      expect(spawnState.calls).toHaveLength(cycle + 1);
      expect(autostart.degraded?.()).toBe(false);
    }
    expect(spawnState.calls).toHaveLength(4);

    alwaysDown = true;
    await time.advance(120_000);
    await time.flush();
    expect(spawnState.calls).toHaveLength(7);
    expect(autostart.degraded?.()).toBe(true);
  });

  it('coalesces a burst of unavailable notifications and resumes probes after the interval', async () => {
    const { autostart, time, requests } = setupAutostart({
      health: () => jsonResponse({ detail: 'down' }, 503),
      spawnState: { mode: 'throw' },
    });
    const healthCount = () =>
      requests.filter((request) => request.url.pathname === '/health').length;

    const starting = autostart.start();
    await time.flush();
    await starting;
    expect(healthCount()).toBe(1);
    expect(autostart.degraded?.()).toBe(true);

    for (let index = 0; index < 5; index += 1) autostart.notifyUnavailable?.();
    await time.flush();
    expect(healthCount()).toBe(2);

    autostart.notifyUnavailable?.();
    await time.flush();
    expect(healthCount()).toBe(2);

    await time.advance(29_999);
    autostart.notifyUnavailable?.();
    await time.flush();
    expect(healthCount()).toBe(2);

    await time.advance(1);
    autostart.notifyUnavailable?.();
    await time.flush();
    expect(healthCount()).toBe(3);
  });

  it('starts a fresh attempt budget on a new session', async () => {
    const { autostart, time, spawnState } = setupAutostart({
      configEnv: { MNEMORA_AUTOSTART_IDLE_SECONDS: '30' },
      health: () => jsonResponse({ detail: 'down' }, 503),
    });

    const first = autostart.start();
    await time.flush();
    await time.advance(10_000);
    await first;
    expect(spawnState.calls).toHaveLength(1);

    await time.advance(30_000);
    await time.flush();
    expect(spawnState.calls).toHaveLength(2);
    autostart.stop();

    const second = autostart.start();
    await time.flush();
    expect(spawnState.calls).toHaveLength(3);
    await time.advance(10_000);
    await second;
  });

  it('never throws when stop is called twice and after a failed start', async () => {
    const { autostart, time, spawnState } = setupAutostart({
      health: () => jsonResponse({ detail: 'down' }, 503),
      spawnState: { mode: 'throw' },
    });
    await autostart.start();
    expect(() => autostart.stop()).not.toThrow();
    expect(() => autostart.stop()).not.toThrow();
    await time.advance(60_000);
    expect(spawnState.calls).toHaveLength(1);
  });

  it('never signals any process', async () => {
    const killSpy = vi.spyOn(process, 'kill');
    try {
      const { autostart, time } = setupAutostart({
        configEnv: { MNEMORA_AUTOSTART_IDLE_SECONDS: '10' },
        health: (call) =>
          call === 1 ? jsonResponse({ detail: 'starting' }, 503) : jsonResponse({}, 503),
      });
      const starting = autostart.start();
      await time.flush();
      await time.advance(10_000);
      await starting;
      await time.advance(30_000);
      autostart.stop();
      await time.advance(60_000);
      expect(killSpy).not.toHaveBeenCalled();
    } finally {
      killSpy.mockRestore();
    }
  });
});

describe('wiring autostart', () => {
  interface WiringOptions {
    readonly env: Record<string, string | undefined>;
    readonly spawnMode?: SpawnState['mode'];
    readonly health?: (call: number) => Response;
    readonly readyOk?: boolean;
    readonly down?: { down: boolean };
    readonly autostart?: BackendAutostart;
    readonly fsOptions?: FakeFsOptions;
    readonly commandFs?: FakeCommandFs;
    readonly onSpawn?: () => void;
  }

  function setupWiring(options: WiringOptions) {
    const time = new FakeTime();
    const pythonPath = join(tempDir, 'fake-python');
    const downState = options.down ?? { down: false };
    let healthCalls = 0;
    const { fetchImpl, requests } = createFetch((request) => {
      const path = request.url.pathname;
      if (options.health !== undefined && path === '/health') {
        healthCalls += 1;
        return options.health(healthCalls);
      }
      if (downState.down && ['/health', '/ready', '/v1/capture/events'].includes(path)) {
        return jsonResponse({ detail: 'down' }, 503);
      }
      if (path === '/health') return jsonResponse(mnemoraHealth);
      if (path === '/ready') {
        return options.readyOk === false
          ? jsonResponse({ detail: 'unavailable' }, 503)
          : jsonResponse(sampleReady);
      }
      if (path === '/v1/advisor/verdicts') return jsonResponse(emptyVerdicts());
      if (path === '/v1/capture/events') return jsonResponse(sampleCaptureResponse);
      return jsonResponse({ detail: 'not found' }, 404);
    });
    const fetchImplRouting: FetchLike = (input, init) => fetchImpl(input, init);
    const spawnCalls: SpawnCall[] = [];
    const spawn: SpawnLike = (command, args, spawnOptions) => {
      spawnCalls.push({ command, args, options: spawnOptions });
      options.onSpawn?.();
      if (options.spawnMode === 'throw') throw new Error('spawn failed');
      if (options.spawnMode === 'null') return null;
      return { pid: 7001, unref() {} };
    };
    const logPath = join(tempDir, 'mnemora', 'mnemora-backend.log');
    const fsCalls: FsCall[] = [];
    const fs = createFakeFs(fsCalls, options.fsOptions);
    const host = new FakeHost();
    const handle = installExtension(host, {
      env: {
        MNEMORA_PROJECT_ID: 'proj',
        MNEMORA_URL: BASE_URL,
        MNEMORA_BACKEND_PYTHON: pythonPath,
        MNEMORA_REQUEST_TIMEOUT_MS: '200',
        MNEMORA_SHUTDOWN_DEADLINE_MS: '200',
        MNEMORA_FLUSH_INTERVAL_MS: '250',
        XDG_STATE_HOME: tempDir,
        ...options.env,
      },
      cwd: '/tmp/proj',
      clock: time,
      timer: time,
      fetch: fetchImplRouting,
      spawn,
      fs,
      ...(options.commandFs === undefined ? {} : { commandFs: options.commandFs }),
      ...(options.autostart === undefined ? {} : { autostart: options.autostart }),
    });
    const ctx = new FakeContext({ cwd: '/tmp/proj', sessionId: 'sess-wire' });
    return {
      time,
      host,
      ctx,
      requests,
      spawnCalls,
      pythonPath,
      handle,
      downState,
      logPath,
      fsCalls,
    };
  }

  it('starts the backend on session_start and clears the heartbeat at session_shutdown', async () => {
    const killSpy = vi.spyOn(process, 'kill');
    try {
      let spawned = false;
      const { time, host, ctx, requests, spawnCalls, pythonPath } = setupWiring({
        env: { MNEMORA_AUTOSTART_IDLE_SECONDS: '30' },
        health: () =>
          spawned ? jsonResponse(mnemoraHealth) : jsonResponse({ detail: 'starting' }, 503),
        onSpawn: () => {
          spawned = true;
        },
      });
      const healthRequests = () =>
        requests.filter((request) => request.url.pathname === '/health').length;

      await host.emit('session_start', { reason: 'startup' }, ctx);
      await time.flush();

      expect(spawnCalls).toHaveLength(1);
      expect(spawnCalls[0]?.command).toBe(pythonPath);
      expect(spawnCalls[0]?.args).toEqual([
        '-m',
        'mnemora.serve',
        '--host',
        '127.0.0.1',
        '--port',
        '8123',
      ]);
      expect(spawnCalls[0]?.options.env.MNEMORA_IDLE_SHUTDOWN_SECONDS).toBe('30');
      expect(healthRequests()).toBeGreaterThan(0);
      const afterStart = healthRequests();

      await time.advance(10_000);
      await time.flush();
      expect(healthRequests()).toBeGreaterThan(afterStart);

      await host.emit('session_shutdown', { reason: 'quit' }, ctx);
      await time.flush();
      const afterShutdown = healthRequests();
      await time.advance(60_000);
      await time.flush();

      expect(healthRequests()).toBe(afterShutdown);
      expect(spawnCalls).toHaveLength(1);
      expect(host.handlerErrors).toEqual([]);
      expect(killSpy).not.toHaveBeenCalled();
    } finally {
      killSpy.mockRestore();
    }
  });

  it('does nothing when MNEMORA_AUTOSTART=0', async () => {
    const { time, host, ctx, requests, spawnCalls } = setupWiring({
      env: { MNEMORA_AUTOSTART: '0' },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    const paths = requests.map((request) => request.url.pathname);
    expect(paths).toContain('/health');
    expect(paths).toContain('/ready');
    expect(spawnCalls).toEqual([]);

    await host.emit('session_shutdown', { reason: 'quit' }, ctx);
    await time.flush();
    const afterShutdown = requests.length;
    await time.advance(60_000);
    await time.flush();
    expect(requests).toHaveLength(afterShutdown);
    expect(spawnCalls).toEqual([]);
    expect(host.handlerErrors).toEqual([]);
  });

  it('degrades with one notice and never blocks session_start when spawn and health fail', async () => {
    const { time, host, ctx, spawnCalls, logPath, fsCalls } = setupWiring({
      env: {},
      health: () => jsonResponse({ detail: 'down' }, 503),
      spawnMode: 'throw',
      readyOk: false,
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    expect(host.handlerErrors).toEqual([]);

    await time.advance(11_000);
    await time.flush();

    expect(host.handlerErrors).toEqual([]);
    expect(spawnCalls).toHaveLength(1);
    expect(fsCalls.some((entry) => entry.op === 'open' && entry.path === logPath)).toBe(true);
    expect(ctx.ui.notifications).toEqual([
      { message: `Mnemora backend unavailable (backend log: ${logPath})`, level: 'warning' },
    ]);
    expect(ctx.ui.statusTexts()).toContain('mnemora: degraded');
  });

  it('degrades with the actionable install notice when no backend command exists', async () => {
    const { time, host, ctx, spawnCalls, requests } = setupWiring({
      env: {
        MNEMORA_BACKEND_PYTHON: '',
        PATH: join(tempDir, 'empty-bin'),
      },
      commandFs: createFakeCommandFs({}),
      health: () => jsonResponse({ detail: 'down' }, 503),
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await time.advance(11_000);
    await time.flush();

    expect(host.handlerErrors).toEqual([]);
    expect(spawnCalls).toEqual([]);
    expect(requests.map((request) => request.url.pathname)).toContain('/health');
    expect(ctx.ui.notifications).toEqual([{ message: MISSING_BACKEND_MESSAGE, level: 'warning' }]);
    expect(ctx.ui.statusTexts()).toContain('mnemora: degraded');
  });

  it('spawns with ignored stdio and omits the log path when creating the log directory throws', async () => {
    const { time, host, ctx, spawnCalls, logPath } = setupWiring({
      env: {},
      health: () => jsonResponse({ detail: 'down' }, 503),
      fsOptions: { failMkdir: true },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    expect(spawnCalls).toHaveLength(1);
    expect(spawnCalls[0]?.options.stdio).toEqual(['ignore', 'ignore', 'ignore']);

    await time.advance(11_000);
    await time.flush();

    expect(host.handlerErrors).toEqual([]);
    expect(ctx.ui.notifications).toEqual([
      { message: 'Mnemora backend unavailable', level: 'warning' },
    ]);
    expect(JSON.stringify(ctx.ui.notifications)).not.toContain(logPath);
    expect(ctx.ui.statusTexts()).toContain('mnemora: degraded');
  });

  it('spawns with ignored stdio and omits the log path when opening the log file throws', async () => {
    const { time, host, ctx, spawnCalls, logPath } = setupWiring({
      env: {},
      health: () => jsonResponse({ detail: 'down' }, 503),
      fsOptions: { failOpen: true },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();

    expect(spawnCalls).toHaveLength(1);
    expect(spawnCalls[0]?.options.stdio).toEqual(['ignore', 'ignore', 'ignore']);

    await time.advance(11_000);
    await time.flush();

    expect(host.handlerErrors).toEqual([]);
    expect(ctx.ui.notifications).toEqual([
      { message: 'Mnemora backend unavailable', level: 'warning' },
    ]);
    expect(JSON.stringify(ctx.ui.notifications)).not.toContain(logPath);
    expect(ctx.ui.statusTexts()).toContain('mnemora: degraded');
  });

  it('recovers on a normal request failure and surfaces a failed respawn as degraded', async () => {
    const { time, host, ctx, requests, spawnCalls, handle, downState, logPath } = setupWiring({
      env: { MNEMORA_AUTOSTART_IDLE_SECONDS: '300' },
    });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    expect(spawnCalls).toEqual([]);

    downState.down = true;
    await handle.client.ready();
    await time.flush();
    expect(spawnCalls).toHaveLength(1);
    expect(requests.filter((request) => request.url.pathname === '/health').length).toBeGreaterThan(
      0,
    );

    await time.advance(10_000);
    await time.flush();
    await time.advance(250);
    await time.flush();

    expect(host.handlerErrors).toEqual([]);
    expect(spawnCalls).toHaveLength(1);
    expect(ctx.ui.notifications).toEqual([
      { message: `Mnemora backend unavailable (backend log: ${logPath})`, level: 'warning' },
    ]);
    expect(ctx.ui.statusTexts()).toContain('mnemora: degraded');
  });

  it('never throws at shutdown when autostart stop fails', async () => {
    const autostart: BackendAutostart = {
      start: () => Promise.resolve(),
      stop: () => {
        throw new Error('stop failed');
      },
    };
    const { time, host, ctx } = setupWiring({ env: {}, autostart });

    await host.emit('session_start', { reason: 'startup' }, ctx);
    await time.flush();
    await expect(host.emit('session_shutdown', { reason: 'quit' }, ctx)).resolves.toBeUndefined();

    expect(host.handlerErrors).toEqual([]);
    expect(ctx.ui.statusTexts().at(-1)).toBeUndefined();
  });
});
