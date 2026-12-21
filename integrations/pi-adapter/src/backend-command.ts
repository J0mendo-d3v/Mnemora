import { statSync } from 'node:fs';
import { delimiter, join } from 'node:path';

export interface CommandStat {
  readonly mode: number;
  isFile(): boolean;
}

export interface CommandFs {
  statSync(path: string): CommandStat;
}

export interface BackendCommand {
  readonly command: string;
  readonly args: readonly string[];
}

export const MISSING_BACKEND_MESSAGE =
  'Mnemora backend not found. Install it with: uv tool install "git+https://github.com/J0mendo-d3v/Mnemora#subdirectory=backend"';

const defaultCommandFs: CommandFs = { statSync: (path) => statSync(path) };

function isExecutableFile(fs: CommandFs, path: string): boolean {
  try {
    const stat = fs.statSync(path);
    return stat.isFile() && (stat.mode & 0o111) !== 0;
  } catch {
    return false;
  }
}

function findOnPath(
  name: string,
  env: Record<string, string | undefined>,
  fs: CommandFs,
): string | null {
  for (const dir of (env.PATH ?? '').split(delimiter)) {
    if (dir.trim() === '') continue;
    const candidate = join(dir, name);
    if (isExecutableFile(fs, candidate)) return candidate;
  }
  return null;
}

export function resolveBackendCommand(deps: {
  readonly env: Record<string, string | undefined>;
  readonly host: string;
  readonly port: number;
  readonly backendDir: string;
  readonly fs?: CommandFs | undefined;
}): BackendCommand | null {
  const fs = deps.fs ?? defaultCommandFs;
  const serveArgs = ['--host', deps.host, '--port', String(deps.port)];
  const override = deps.env.MNEMORA_BACKEND_PYTHON?.trim();
  if (override !== undefined && override !== '') {
    return { command: override, args: ['-m', 'mnemora.serve', ...serveArgs] };
  }
  const mnemora = findOnPath('mnemora', deps.env, fs);
  if (mnemora !== null) {
    return { command: mnemora, args: ['serve', ...serveArgs] };
  }
  const venvPython = join(deps.backendDir, '.venv', 'bin', 'python');
  if (isExecutableFile(fs, venvPython)) {
    return { command: venvPython, args: ['-m', 'mnemora.serve', ...serveArgs] };
  }
  return null;
}
