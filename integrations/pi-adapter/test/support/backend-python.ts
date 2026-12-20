import { existsSync } from 'node:fs';
import { join } from 'node:path';

export interface BackendPython {
  path: string;
  available: boolean;
  required: boolean;
}

export function resolveBackendPython(backendDir: string): BackendPython {
  const override = process.env.MNEMORA_BACKEND_PYTHON;
  const path =
    override !== undefined && override !== ''
      ? override
      : join(backendDir, '.venv', 'bin', 'python');
  return {
    path,
    available: existsSync(path),
    required: process.env.CI !== undefined || process.env.MNEMORA_E2E_REQUIRE_BACKEND === '1',
  };
}

export function backendPythonSkipMessage(backend: BackendPython): string {
  return (
    `Skipping real backend e2e: ${backend.path} not found. ` +
    'Create it with `cd backend && uv sync --frozen` or set MNEMORA_BACKEND_PYTHON.'
  );
}

export function backendPythonMissingError(backend: BackendPython): string {
  return (
    `Real backend e2e requires ${backend.path}, but it was not found. ` +
    'Create it with `cd backend && uv sync --frozen`, or set MNEMORA_BACKEND_PYTHON to a suitable Python.'
  );
}
