import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { loadConfig } from '../src/config';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';

let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
});

const token = ['https', 'matrix', 'test', 'key'].join('-').padEnd(24, 'h');

type Row = readonly [
  scheme: 'http' | 'https',
  remote: boolean,
  token: boolean,
  allowRemote: boolean,
  canSend: boolean,
  reason: string | null,
];

const MATRIX: readonly Row[] = [
  ['http', false, false, false, true, null],
  ['http', false, false, true, true, null],
  ['http', false, true, false, true, null],
  ['http', false, true, true, true, null],
  ['https', false, false, false, true, null],
  ['https', false, false, true, true, null],
  ['https', false, true, false, true, null],
  ['https', false, true, true, true, null],
  ['http', true, false, false, false, 'remote-host-refused'],
  ['http', true, true, false, false, 'remote-host-refused'],
  ['http', true, false, true, false, 'remote-requires-https'],
  ['http', true, true, true, false, 'remote-requires-https'],
  ['https', true, false, false, false, 'remote-host-refused'],
  ['https', true, true, false, false, 'remote-host-refused'],
  ['https', true, false, true, false, 'remote-requires-token'],
  ['https', true, true, true, true, null],
];

describe('config remote HTTPS policy', () => {
  it('refuses remote http even with allow-remote and a token', () => {
    const config = loadConfig(
      {
        MNEMORA_URL: 'http://api.example.test:8000',
        MNEMORA_ALLOW_REMOTE: '1',
        MNEMORA_API_TOKEN: token,
      },
      '/tmp/x',
    );
    expect(config.canSend).toBe(false);
    expect(config.disabledReason).toBe('remote-requires-https');
  });

  it('covers scheme x host x token x allow-remote', () => {
    for (const [scheme, remote, hasToken, allowRemote, canSend, reason] of MATRIX) {
      const host = remote ? 'api.example.test' : '127.0.0.1';
      const env: Record<string, string | undefined> = { MNEMORA_URL: `${scheme}://${host}:8000` };
      if (hasToken) env.MNEMORA_API_TOKEN = token;
      if (allowRemote) env.MNEMORA_ALLOW_REMOTE = '1';
      const label = `${scheme} remote=${String(remote)} token=${String(hasToken)} allow=${String(allowRemote)}`;

      const config = loadConfig(env, '/tmp/x');

      expect(config.canSend, label).toBe(canSend);
      expect(config.disabledReason, label).toBe(reason);
    }
  });
});
