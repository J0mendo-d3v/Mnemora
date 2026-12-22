import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { describeConfig, loadConfig } from '../src/config';

const FILE_TOKEN = 'file-token-0123456789abcdef';
const ENV_TOKEN = 'env-token-0123456789abcdef';

const scratchDirs: string[] = [];

function dataDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'mnemora-adapter-token-'));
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

describe('config local token file', () => {
  it('reads and trims the token next to MNEMORA_DATABASE_PATH when the env token is unset', () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'api-token'), `${FILE_TOKEN}\n`, 'utf8');

    const config = loadConfig(databaseEnv(dir), '/tmp/x');

    expect(config.token).toBe(FILE_TOKEN);
    expect(config.canSend).toBe(true);
    const description = describeConfig(config);
    expect(description).toContain('token: set');
    expect(description).not.toContain(FILE_TOKEN);
  });

  it('reads the default data dir from HOME when MNEMORA_DATABASE_PATH is unset', () => {
    const dir = dataDir();
    const tokenDir = join(dir, '.local', 'share', 'mnemora');
    mkdirSync(tokenDir, { recursive: true });
    writeFileSync(join(tokenDir, 'api-token'), `${FILE_TOKEN}\r\n`, 'utf8');

    const config = loadConfig({ HOME: dir }, '/tmp/x');

    expect(config.token).toBe(FILE_TOKEN);
  });

  it('keeps a set-but-blank env token invalid and lets a real env token win', () => {
    const dir = dataDir();
    writeFileSync(join(dir, 'api-token'), FILE_TOKEN, 'utf8');

    for (const raw of ['', '   ']) {
      for (const base of [dir, dataDir()]) {
        const config = loadConfig(databaseEnv(base, { MNEMORA_API_TOKEN: raw }), '/tmp/x');
        expect(config.token).toBeNull();
        expect(config.canSend).toBe(false);
        expect(config.disabledReason).toBe('invalid-token');
        expect(describeConfig(config)).not.toContain(FILE_TOKEN);
      }
    }
    const config = loadConfig(databaseEnv(dir, { MNEMORA_API_TOKEN: ENV_TOKEN }), '/tmp/x');
    expect(config.token).toBe(ENV_TOKEN);
    const description = describeConfig(config);
    expect(description).not.toContain(ENV_TOKEN);
    expect(description).not.toContain(FILE_TOKEN);
  });

  it('ignores a missing or empty token file silently', () => {
    const missing = dataDir();
    const missingConfig = loadConfig(databaseEnv(missing), '/tmp/x');
    expect(missingConfig.token).toBeNull();
    expect(missingConfig.canSend).toBe(true);
    expect(describeConfig(missingConfig)).toContain('token: unset');

    const empty = dataDir();
    writeFileSync(join(empty, 'api-token'), ' \n\t', 'utf8');
    const emptyConfig = loadConfig(databaseEnv(empty), '/tmp/x');
    expect(emptyConfig.token).toBeNull();
    expect(describeConfig(emptyConfig)).toContain('token: unset');
  });

  it('ignores an unreadable token file without throwing', () => {
    const dir = dataDir();
    mkdirSync(join(dir, 'api-token'));

    const config = loadConfig(databaseEnv(dir), '/tmp/x');

    expect(config.token).toBeNull();
    expect(config.canSend).toBe(true);
  });

  it('never exposes a rejected file token in config or description', () => {
    const dir = dataDir();
    const badToken = 'short';
    writeFileSync(join(dir, 'api-token'), badToken, 'utf8');

    const config = loadConfig(databaseEnv(dir), '/tmp/x');

    expect(config.token).toBeNull();
    expect(config.disabledReason).toBe('invalid-token');
    const description = describeConfig(config);
    expect(description).toContain('token: unset');
    expect(description).not.toContain(badToken);
  });
});
