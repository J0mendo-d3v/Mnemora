// @vitest-environment node
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { BackendClient, loadBackendConfig } from './backend';

const FILE_TOKEN = 'file-token-0123456789abcdef';
const ENV_TOKEN = 'env-token-0123456789abcdef';

const scratchDirs: string[] = [];

function dataDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'mnemora-web-token-'));
  scratchDirs.push(dir);
  return dir;
}

function databaseEnv(dir: string, extra: Record<string, string | undefined> = {}) {
  return { MNEMORA_DATABASE_PATH: join(dir, 'mnemora.db'), ...extra };
}

afterEach(() => {
  for (const dir of scratchDirs.splice(0)) {
    rmSync(dir, { recursive: true, force: true });
  }
});

describe('backend local token file', () => {
  it('reads and trims the token next to MNEMORA_DATABASE_PATH when the env token is unset', () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'api-token'), `${FILE_TOKEN}\n`, 'utf8');

    expect(loadBackendConfig(databaseEnv(dir))).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: FILE_TOKEN },
    });
  });

  it('reads the default data dir from HOME when MNEMORA_DATABASE_PATH is unset', () => {
    const dir = dataDir();
    const tokenDir = join(dir, '.local', 'share', 'mnemora');
    mkdirSync(tokenDir, { recursive: true });
    writeFileSync(join(tokenDir, 'api-token'), `${FILE_TOKEN}\r\n`, 'utf8');

    expect(loadBackendConfig({ HOME: dir })).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: FILE_TOKEN },
    });
  });

  it('falls back to the file for an empty env token and lets a real env token win', () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'api-token'), FILE_TOKEN, 'utf8');

    expect(loadBackendConfig(databaseEnv(dir, { MNEMORA_API_TOKEN: '' }))).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: FILE_TOKEN },
    });
    expect(loadBackendConfig(databaseEnv(dir, { MNEMORA_API_TOKEN: '   ' }))).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: FILE_TOKEN },
    });
    expect(loadBackendConfig(databaseEnv(dir, { MNEMORA_API_TOKEN: ENV_TOKEN }))).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: ENV_TOKEN },
    });
  });

  it('ignores a missing or empty token file silently', () => {
    expect(loadBackendConfig(databaseEnv(dataDir()))).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: null },
    });

    const empty = dataDir();
    writeFileSync(join(empty, 'api-token'), ' \n\t', 'utf8');
    expect(loadBackendConfig(databaseEnv(empty))).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: null },
    });
  });

  it('ignores an unreadable token file without throwing', () => {
    const dir = dataDir();
    mkdirSync(join(dir, 'api-token'));

    expect(loadBackendConfig(databaseEnv(dir))).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: null },
    });
  });

  it('never exposes the file token in failures or structured logs', async () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'api-token'), FILE_TOKEN, 'utf8');
    const logger = vi.fn();
    const fetchImpl = vi.fn<typeof fetch>(
      async () =>
        new Response(JSON.stringify({ detail: `failure for ${FILE_TOKEN}` }), {
          status: 500,
          headers: { 'content-type': 'application/json' },
        }),
    );
    const client = new BackendClient({ env: databaseEnv(dir), fetchImpl, logger });

    let caught: unknown;
    try {
      await client.getOverview();
    } catch (error) {
      caught = error;
    }

    expect(caught).toBeInstanceOf(Error);
    expect(String((caught as Error).message)).not.toContain(FILE_TOKEN);
    expect(logger).toHaveBeenCalledTimes(1);
    expect(JSON.stringify(logger.mock.calls[0]![0])).not.toContain(FILE_TOKEN);
  });

  it('rejects a malformed file token without revealing it', () => {
    const dir = dataDir();
    const badToken = 'short';
    writeFileSync(join(dir, 'api-token'), badToken, 'utf8');

    expect(loadBackendConfig(databaseEnv(dir))).toEqual({ ok: false, kind: 'config' });
  });
});
