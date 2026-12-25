import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { loadConfig } from '../src/config';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';

let home: HermeticHome | null = null;

afterEach(() => {
  home?.restore();
  home = null;
});

const GUARD_TOKEN = 'guard-token-0123456789abcdef';

describe('hermetic home guard', () => {
  it('keeps the real home and its token file invisible to the ambient config', () => {
    home = installHermeticHome();

    expect(process.env.HOME).toBe(home.dir);
    expect(process.env.XDG_DATA_HOME).toBe(join(home.dir, '.local', 'share'));
    expect(process.env.MNEMORA_DATABASE_PATH).toBeUndefined();
    expect(loadConfig({}, '/tmp/x').token).toBeNull();
    expect(loadConfig({}, '/tmp/x').canSend).toBe(true);
  });

  it('resolves the default data dir inside the isolated home', () => {
    home = installHermeticHome();
    const dataDir = join(home.dir, '.local', 'share', 'mnemora');
    mkdirSync(dataDir, { recursive: true });

    expect(loadConfig({}, '/tmp/x').token).toBeNull();
    expect(loadConfig({}, '/tmp/x').canSend).toBe(true);
  });

  it('restores the ambient environment after the helper is torn down', () => {
    const before = { home: process.env.HOME, xdg: process.env.XDG_DATA_HOME };
    const helper = installHermeticHome();
    expect(process.env.HOME).not.toBe(before.home);
    helper.restore();

    expect(process.env.HOME).toBe(before.home);
    expect(process.env.XDG_DATA_HOME).toBe(before.xdg);
  });
});

describe('hermetic token file in the isolated home', () => {
  it('reads only a token written into the isolated home, never the real one', () => {
    home = installHermeticHome();
    expect(loadConfig({}, '/tmp/x').token).toBeNull();

    const isolated = join(home.dir, '.local', 'share', 'mnemora');
    mkdirSync(isolated, { recursive: true });
    writeFileSync(join(isolated, 'api-token'), `${GUARD_TOKEN}\n`, 'utf8');
    expect(loadConfig({}, '/tmp/x').token).toBe(GUARD_TOKEN);
  });
});
