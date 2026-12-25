import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { describeConfig, loadConfig } from '../src/config';
import { installHermeticHome, type HermeticHome } from './support/hermetic-home';

let home: HermeticHome | null = null;

beforeEach(() => {
  home = installHermeticHome();
});

afterEach(() => {
  home?.restore();
  home = null;
});

const validToken = ['test', 'token', 'fragment', 'value'].join('-').padEnd(24, 'x');

describe('config token validation', () => {
  it('accepts a valid token and keeps it out of describeConfig', () => {
    const config = loadConfig({ MNEMORA_API_TOKEN: validToken }, '/tmp/x');

    expect(config.token).toBe(validToken);
    expect(config.canSend).toBe(true);
    const description = describeConfig(config);
    expect(description).toContain('token: set');
    expect(description).not.toContain(validToken);
  });

  it('disables sending for short, blank and control-bearing tokens without echoing them', () => {
    const samples = [
      'short-token',
      '',
      '   ',
      ['has', 'space', 'padding', 'value'].join(' '),
      ['line', 'break', 'value', 'token'].join('\n'),
      ['control', 'char', 'value', '\u0007'].join('-'),
    ];
    for (const sample of samples) {
      const config = loadConfig({ MNEMORA_API_TOKEN: sample }, '/tmp/x');
      expect(config.token).toBeNull();
      expect(config.canSend).toBe(false);
      expect(config.disabledReason).toBe('invalid-token');
      const description = describeConfig(config);
      expect(description).toContain('token: unset');
      if (sample !== '') expect(description).not.toContain(sample);
    }
  });

  it('describes unset token and effective settings', () => {
    const config = loadConfig(
      { MNEMORA_BATCH_SIZE: '40', MNEMORA_PROJECT_ID: 'proj' },
      '/tmp/proj',
    );
    const description = describeConfig(config);
    expect(description).toContain('token: unset');
    expect(description).toContain('project_id: proj');
    expect(description).toContain('mode: observer');
    expect(description).toContain('batch_size: 40');
    expect(description).toContain('send: enabled');
  });
});
