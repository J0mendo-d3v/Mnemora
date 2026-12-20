import { accessSync, constants } from 'node:fs';
import { join } from 'node:path';

export interface BackendPython {
  path: string;
  available: boolean;
  required: boolean;
}

function isTruthy(value: string | undefined): boolean {
  if (value === undefined) return false;
  const normalized = value.trim().toLowerCase();
  return normalized !== '' && normalized !== '0' && normalized !== 'false';
}

function requiresBackend(env: NodeJS.ProcessEnv): boolean {
  const flag = env.MNEMORA_E2E_REQUIRE_BACKEND?.trim().toLowerCase();
  if (flag === '1' || flag === 'true') return true;
  return isTruthy(env.CI);
}

function isExecutable(path: string): boolean {
  try {
    accessSync(path, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

/**
 * Resolve the Python interpreter used by the real backend e2e suites.
 *
 * `required` is true only when `MNEMORA_E2E_REQUIRE_BACKEND` is `1`/`true`
 * (case-insensitive) or `CI` is truthy: defined, non-empty and not `0`/`false`
 * (case-insensitive). Empty or falsy `CI` values keep local skip behavior.
 *
 * A configured interpreter path counts as available only when it exists and is
 * executable; a non-executable override is treated like a missing interpreter
 * so it fails when required and skips with a clear message locally.
 */
export function resolveBackendPython(
  backendDir: string,
  env: NodeJS.ProcessEnv = process.env,
): BackendPython {
  const override = env.MNEMORA_BACKEND_PYTHON;
  const path =
    override !== undefined && override !== ''
      ? override
      : join(backendDir, '.venv', 'bin', 'python');
  return {
    path,
    available: isExecutable(path),
    required: requiresBackend(env),
  };
}

export function backendPythonSkipMessage(backend: BackendPython): string {
  return (
    `Skipping real backend e2e: ${backend.path} is missing or not executable. ` +
    'Create it with `cd backend && uv sync --frozen` or set MNEMORA_BACKEND_PYTHON.'
  );
}

export function backendPythonMissingError(backend: BackendPython): string {
  return (
    `Real backend e2e requires ${backend.path}, but it is missing or not executable. ` +
    'Create it with `cd backend && uv sync --frozen`, or set MNEMORA_BACKEND_PYTHON to a suitable Python.'
  );
}
