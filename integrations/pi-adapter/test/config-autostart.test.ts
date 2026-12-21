import { describe, expect, it } from 'vitest';
import { describeConfig, loadConfig } from '../src/config';

describe('config autostart', () => {
  it('defaults to enabled with a 300 s idle timeout', () => {
    const config = loadConfig({ HOME: '/home/dev' }, '/tmp/proj');
    expect(config.autostart).toEqual({ enabled: true, idleSeconds: 300 });
    expect(Object.isFrozen(config.autostart)).toBe(true);
  });

  it('disables autostart with MNEMORA_AUTOSTART=0 and keeps it enabled otherwise', () => {
    expect(loadConfig({ MNEMORA_AUTOSTART: '0' }, '/tmp/x').autostart.enabled).toBe(false);
    expect(loadConfig({ MNEMORA_AUTOSTART: ' 0 ' }, '/tmp/x').autostart.enabled).toBe(false);
    expect(loadConfig({ MNEMORA_AUTOSTART: '1' }, '/tmp/x').autostart.enabled).toBe(true);
    expect(loadConfig({ MNEMORA_AUTOSTART: '' }, '/tmp/x').autostart.enabled).toBe(true);
  });

  it('parses and clamps MNEMORA_AUTOSTART_IDLE_SECONDS', () => {
    const idle = (raw: string) =>
      loadConfig({ MNEMORA_AUTOSTART_IDLE_SECONDS: raw }, '/tmp/x').autostart.idleSeconds;
    expect(idle('45')).toBe(45);
    expect(idle(' 120 ')).toBe(120);
    expect(idle('10')).toBe(10);
    expect(idle('9')).toBe(10);
    expect(idle('0')).toBe(10);
    expect(idle('-5')).toBe(10);
    expect(idle('86400')).toBe(86400);
    expect(idle('999999999')).toBe(86400);
    expect(idle('soon')).toBe(300);
  });

  it('exposes only enabled and idleSeconds', () => {
    const config = loadConfig({ HOME: '/home/dev' }, '/tmp/proj');
    expect(Object.keys(config.autostart).sort()).toEqual(['enabled', 'idleSeconds']);
  });

  it('describes autostart settings without printing a state path', () => {
    const enabled = describeConfig(loadConfig({ HOME: '/home/dev' }, '/tmp/x'));
    expect(enabled).toContain('autostart: enabled');
    expect(enabled).toContain('autostart_idle_seconds: 300');

    const disabled = describeConfig(
      loadConfig(
        {
          MNEMORA_AUTOSTART: '0',
          MNEMORA_AUTOSTART_IDLE_SECONDS: '45',
          HOME: '/home/dev',
        },
        '/tmp/x',
      ),
    );
    expect(disabled).toContain('autostart: disabled');
    expect(disabled).toContain('autostart_idle_seconds: 45');
    expect(disabled).not.toContain('/home/dev');
  });
});
