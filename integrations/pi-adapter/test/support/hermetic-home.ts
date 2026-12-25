import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

// Every path the adapter derives from the ambient environment: `homedir()` /
// HOME for the local token file and autostart log, plus the XDG overrides used
// by config, models and autostart.
const ISOLATED_KEYS = [
  'HOME',
  'XDG_DATA_HOME',
  'XDG_CONFIG_HOME',
  'XDG_STATE_HOME',
  'XDG_CACHE_HOME',
  'MNEMORA_DATABASE_PATH',
] as const;

export interface HermeticHome {
  readonly dir: string;
  restore(): void;
}

/**
 * Point the ambient environment at a fresh temporary home so code that falls
 * back to `process.env.HOME` never reads an installed Mnemora token file or
 * any other real user state. Call `restore()` in `afterEach`.
 */
export function installHermeticHome(): HermeticHome {
  const dir = mkdtempSync(join(tmpdir(), 'mnemora-adapter-home-'));
  const previous = new Map<string, string | undefined>();
  const env: Record<string, string> = {
    HOME: dir,
    XDG_DATA_HOME: join(dir, '.local', 'share'),
    XDG_CONFIG_HOME: join(dir, '.config'),
    XDG_STATE_HOME: join(dir, '.local', 'state'),
    XDG_CACHE_HOME: join(dir, '.cache'),
  };
  for (const key of ISOLATED_KEYS) {
    previous.set(key, process.env[key]);
  }
  for (const [key, value] of Object.entries(env)) {
    process.env[key] = value;
  }
  delete process.env.MNEMORA_DATABASE_PATH;

  let restored = false;
  return {
    dir,
    restore(): void {
      if (restored) return;
      restored = true;
      for (const key of ISOLATED_KEYS) {
        const value = previous.get(key);
        if (value === undefined) {
          delete process.env[key];
        } else {
          process.env[key] = value;
        }
      }
      rmSync(dir, { recursive: true, force: true });
    },
  };
}
