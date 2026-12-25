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

describe('config defaults and project id', () => {
  it('returns frozen defaults from an empty environment', () => {
    const config = loadConfig({}, '/home/dev/My Project');

    expect(config.url).toBe('http://127.0.0.1:8000');
    expect(config.token).toBeNull();
    expect(config.projectId).toMatch(/^my-project-[0-9a-f]{8}$/);
    expect(config.projectDisplayName).toBe('My Project');
    expect(config.mode).toBe('observer');
    expect(config.canSend).toBe(true);
    expect(config.disabledReason).toBeNull();
    expect(config.limits).toEqual({
      batchSize: 20,
      queueSize: 500,
      flushIntervalMs: 2000,
      requestTimeoutMs: 2000,
      shutdownDeadlineMs: 1500,
    });
    expect(Object.isFrozen(config)).toBe(true);
    expect(Object.isFrozen(config.limits)).toBe(true);
  });

  it('sanitizes explicit project ids and falls back to project', () => {
    expect(loadConfig({ MNEMORA_PROJECT_ID: 'My_Project.v2' }, '/tmp/x').projectId).toBe(
      'my_project.v2',
    );
    expect(loadConfig({ MNEMORA_PROJECT_ID: 'a b///c' }, '/tmp/x').projectId).toBe('a-b-c');
    expect(loadConfig({ MNEMORA_PROJECT_ID: '---' }, '/tmp/x').projectId).toBe('project');
    expect(loadConfig({ MNEMORA_PROJECT_ID: 'A'.repeat(80) }, '/tmp/x').projectId).toBe(
      'a'.repeat(64),
    );
  });

  it('maps adapter mode values with typed reasons', () => {
    const off = loadConfig({ MNEMORA_ADAPTER_MODE: 'off' }, '/tmp/x');
    expect(off.mode).toBe('off');
    expect(off.canSend).toBe(false);
    expect(off.disabledReason).toBe('mode-off');

    const invalid = loadConfig({ MNEMORA_ADAPTER_MODE: 'observer ' }, '/tmp/x');
    expect(invalid.mode).toBe('off');
    expect(invalid.canSend).toBe(false);
    expect(invalid.disabledReason).toBe('invalid-mode');
  });
});
