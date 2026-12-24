import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { loadConfig } from '../src/config';
import { createFetch, jsonResponse, mnemoraHealth } from './fake-http';
import { makeClient } from './client-helpers';

const HUMAN_TOKEN = 'human-token-0123456789abcdef';
const API_TOKEN = 'api-token-0123456789abcdef';

const readPaths = vi.hoisted(() => [] as string[]);

vi.mock('node:fs', async (importOriginal) => {
  const actual = await importOriginal<typeof import('node:fs')>();
  return {
    ...actual,
    readFileSync: ((...args: Parameters<typeof actual.readFileSync>) => {
      readPaths.push(String(args[0]));
      return actual.readFileSync(...args);
    }) as typeof actual.readFileSync,
  };
});

const scratchDirs: string[] = [];

function dataDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'mnemora-adapter-human-'));
  scratchDirs.push(dir);
  return dir;
}

function databaseEnv(dir: string, extra: Record<string, string | undefined> = {}) {
  return { MNEMORA_DATABASE_PATH: join(dir, 'mnemora.db'), ...extra };
}

afterEach(() => {
  readPaths.splice(0);
  for (const dir of scratchDirs.splice(0)) {
    rmSync(dir, { recursive: true, force: true });
  }
});

describe('adapter human credential boundary', () => {
  it('never reads the human-token file and ignores the human credential', async () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'human-token'), `${HUMAN_TOKEN}\n`, 'utf8');

    const config = loadConfig(databaseEnv(dir, { MNEMORA_HUMAN_TOKEN: HUMAN_TOKEN }), '/tmp/x');

    expect(config.token).toBeNull();
    expect(config.canSend).toBe(true);
    expect(readPaths.some((path) => path.endsWith('human-token'))).toBe(false);
    expect(JSON.stringify(config)).not.toContain(HUMAN_TOKEN);

    const harness = createFetch((request) =>
      request.url.pathname === '/health' ? jsonResponse(mnemoraHealth) : jsonResponse({}),
    );
    const client = makeClient(harness.fetchImpl, { token: config.token });
    await client.ready();

    for (const request of harness.requests) {
      expect(Object.keys(request.headers).map((key) => key.toLowerCase())).not.toContain(
        'x-mnemora-human',
      );
    }
  });

  it('keeps reading only api-token when both files exist', () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'api-token'), `${API_TOKEN}\n`, 'utf8');
    writeFileSync(join(dir, 'human-token'), `${HUMAN_TOKEN}\n`, 'utf8');

    const config = loadConfig(databaseEnv(dir), '/tmp/x');

    expect(config.token).toBe(API_TOKEN);
    expect(readPaths.some((path) => path.endsWith('human-token'))).toBe(false);
  });
});
