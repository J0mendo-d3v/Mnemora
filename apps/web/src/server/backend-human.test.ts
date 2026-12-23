// @vitest-environment node
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { overviewFixture } from '@/test/fixtures';
import { BackendClient, loadBackendConfig } from './backend';

const API_TOKEN = 'api-token-0123456789abcdef';
const HUMAN_TOKEN = 'human-token-0123456789abcdef';
const ENV_HUMAN_TOKEN = 'env-human-token-0123456789ab';

const scratchDirs: string[] = [];

function dataDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'mnemora-web-human-'));
  scratchDirs.push(dir);
  return dir;
}

function databaseEnv(dir: string, extra: Record<string, string | undefined> = {}) {
  return { MNEMORA_DATABASE_PATH: join(dir, 'mnemora.db'), ...extra };
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

afterEach(() => {
  for (const dir of scratchDirs.splice(0)) {
    rmSync(dir, { recursive: true, force: true });
  }
});

describe('backend human credential', () => {
  it('reads human-token next to MNEMORA_DATABASE_PATH and sends it only in X-Mnemora-Human', async () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'api-token'), `${API_TOKEN}\n`, 'utf8');
    writeFileSync(join(dir, 'human-token'), `${HUMAN_TOKEN}\r\n`, 'utf8');
    const env = databaseEnv(dir);
    expect(loadBackendConfig(env)).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: API_TOKEN },
    });

    const fetchImpl = vi.fn<typeof fetch>(async () => jsonResponse(overviewFixture));
    const client = new BackendClient({ env, fetchImpl });
    await expect(client.getOverview()).resolves.toEqual(overviewFixture);

    const [url, init] = fetchImpl.mock.calls[0]!;
    expect(String(url)).not.toContain(HUMAN_TOKEN);
    expect(init?.headers).toMatchObject({
      Authorization: `Bearer ${API_TOKEN}`,
      'X-Mnemora-Human': HUMAN_TOKEN,
    });
  });

  it('reads the default data dir from HOME and works without an API token', async () => {
    const dir = dataDir();
    const tokenDir = join(dir, '.local', 'share', 'mnemora');
    mkdirSync(tokenDir, { recursive: true });
    writeFileSync(join(tokenDir, 'human-token'), HUMAN_TOKEN, 'utf8');
    const env = { HOME: dir };

    expect(loadBackendConfig(env)).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: null },
    });

    const fetchImpl = vi.fn<typeof fetch>(async () => jsonResponse(overviewFixture));
    const client = new BackendClient({ env, fetchImpl });
    await client.getOverview();
    const [, init] = fetchImpl.mock.calls[0]!;
    expect(init?.headers).toMatchObject({ 'X-Mnemora-Human': HUMAN_TOKEN });
    expect(init?.headers).not.toHaveProperty('Authorization');
  });

  it('lets a real env human token win and rejects blank or malformed values', () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'human-token'), HUMAN_TOKEN, 'utf8');

    expect(loadBackendConfig(databaseEnv(dir, { MNEMORA_HUMAN_TOKEN: ENV_HUMAN_TOKEN }))).toEqual({
      ok: true,
      config: { baseUrl: 'http://127.0.0.1:8000', token: null },
    });

    for (const raw of ['', '   ', 'short', 'human token with spaces']) {
      expect(loadBackendConfig(databaseEnv(dir, { MNEMORA_HUMAN_TOKEN: raw }))).toEqual({
        ok: false,
        kind: 'config',
      });
      expect(loadBackendConfig(databaseEnv(dataDir(), { MNEMORA_HUMAN_TOKEN: raw }))).toEqual({
        ok: false,
        kind: 'config',
      });
    }
  });

  it('sends no human header when the file is missing, empty or unreadable', async () => {
    for (const prepare of [
      (_dir: string) => undefined,
      (dir: string) => writeFileSync(join(dir, 'human-token'), ' \n\t', 'utf8'),
      (dir: string) => mkdirSync(join(dir, 'human-token')),
    ]) {
      const dir = dataDir();
      prepare(dir);
      const fetchImpl = vi.fn<typeof fetch>(async () => jsonResponse(overviewFixture));
      const client = new BackendClient({ env: databaseEnv(dir), fetchImpl });
      await client.getOverview();
      const [, init] = fetchImpl.mock.calls[0]!;
      expect(init?.headers).not.toHaveProperty('X-Mnemora-Human');
    }
  });

  it('rejects a malformed human token file and never logs either credential', async () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'api-token'), API_TOKEN, 'utf8');
    writeFileSync(join(dir, 'human-token'), 'short', 'utf8');
    expect(loadBackendConfig(databaseEnv(dir))).toEqual({ ok: false, kind: 'config' });

    writeFileSync(join(dir, 'human-token'), HUMAN_TOKEN, 'utf8');
    const logger = vi.fn();
    const fetchImpl = vi.fn<typeof fetch>(
      async () =>
        new Response(JSON.stringify({ detail: `failure for ${HUMAN_TOKEN}` }), {
          status: 500,
          headers: { 'content-type': 'application/json' },
        }),
    );
    const client = new BackendClient({
      env: databaseEnv(dir),
      fetchImpl,
      logger,
    });
    await expect(client.getOverview()).rejects.toMatchObject({ kind: 'server' });
    expect(logger).toHaveBeenCalledTimes(1);
    const logged = JSON.stringify(logger.mock.calls[0]![0]);
    expect(logged).not.toContain(HUMAN_TOKEN);
    expect(logged).not.toContain(API_TOKEN);
  });
});
