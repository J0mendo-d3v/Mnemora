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

const token = ['url', 'test', 'token', 'value'].join('-').padEnd(24, 'y');

describe('config URL policy', () => {
  it('allows loopback hosts without a token', () => {
    for (const url of ['http://127.0.0.1:8000', 'https://localhost:9443', 'http://[::1]:8000/']) {
      const config = loadConfig({ MNEMORA_URL: url }, '/tmp/x');
      expect(config.canSend).toBe(true);
      expect(config.disabledReason).toBeNull();
    }
    expect(loadConfig({ MNEMORA_URL: 'http://[::1]:8000/' }, '/tmp/x').url).toBe(
      'http://[::1]:8000',
    );
  });

  it('refuses remote hosts unless allow-remote and a token are set', () => {
    const refused = loadConfig({ MNEMORA_URL: 'https://api.example.test' }, '/tmp/x');
    expect(refused.canSend).toBe(false);
    expect(refused.disabledReason).toBe('remote-host-refused');

    const noToken = loadConfig(
      { MNEMORA_URL: 'https://api.example.test', MNEMORA_ALLOW_REMOTE: '1' },
      '/tmp/x',
    );
    expect(noToken.canSend).toBe(false);
    expect(noToken.disabledReason).toBe('remote-requires-token');

    const allowed = loadConfig(
      {
        MNEMORA_URL: 'https://api.example.test',
        MNEMORA_ALLOW_REMOTE: '1',
        MNEMORA_API_TOKEN: token,
      },
      '/tmp/x',
    );
    expect(allowed.canSend).toBe(true);
    expect(allowed.disabledReason).toBeNull();

    const notExact = loadConfig(
      {
        MNEMORA_URL: 'https://api.example.test',
        MNEMORA_ALLOW_REMOTE: 'true',
        MNEMORA_API_TOKEN: token,
      },
      '/tmp/x',
    );
    expect(notExact.disabledReason).toBe('remote-host-refused');
  });

  it('rejects credentials, unsupported schemes and malformed URLs', () => {
    const credentials = loadConfig({ MNEMORA_URL: 'http://user:pass@127.0.0.1:8000' }, '/tmp/x');
    expect(credentials.canSend).toBe(false);
    expect(credentials.url).toBeNull();
    expect(credentials.disabledReason).toBe('url-credentials');

    const ftp = loadConfig({ MNEMORA_URL: 'ftp://127.0.0.1:21' }, '/tmp/x');
    expect(ftp.canSend).toBe(false);
    expect(ftp.disabledReason).toBe('unsupported-scheme');

    const broken = loadConfig({ MNEMORA_URL: 'not a url' }, '/tmp/x');
    expect(broken.canSend).toBe(false);
    expect(broken.disabledReason).toBe('invalid-url');
  });
});
