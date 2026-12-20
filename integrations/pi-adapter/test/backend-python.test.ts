import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  backendPythonMissingError,
  backendPythonSkipMessage,
  resolveBackendPython,
  type BackendPython,
} from './support/backend-python';

let tempDir = '';

function writeInterpreter(path: string, mode: number): string {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, '#!/bin/sh\n', 'utf8');
  chmodSync(path, mode);
  return path;
}

beforeEach(() => {
  tempDir = mkdtempSync(join(tmpdir(), 'mnemora-backend-python-test-'));
});

afterEach(() => {
  if (tempDir !== '') rmSync(tempDir, { recursive: true, force: true });
});

describe('resolveBackendPython', () => {
  it('uses an executable MNEMORA_BACKEND_PYTHON override', () => {
    const override = writeInterpreter(join(tempDir, 'custom-python'), 0o755);
    const resolved = resolveBackendPython(join(tempDir, 'backend'), {
      MNEMORA_BACKEND_PYTHON: override,
    });
    expect(resolved).toEqual({ path: override, available: true, required: false });
  });

  it('falls back to backend/.venv/bin/python when the override is unset or empty', () => {
    const backendDir = join(tempDir, 'backend');
    const expected = join(backendDir, '.venv', 'bin', 'python');
    expect(resolveBackendPython(backendDir, {})).toEqual({
      path: expected,
      available: false,
      required: false,
    });
    expect(resolveBackendPython(backendDir, { MNEMORA_BACKEND_PYTHON: '' })).toEqual({
      path: expected,
      available: false,
      required: false,
    });
  });

  it('detects an executable default interpreter', () => {
    const backendDir = join(tempDir, 'backend');
    const defaultPath = writeInterpreter(join(backendDir, '.venv', 'bin', 'python'), 0o755);
    expect(resolveBackendPython(backendDir, {})).toEqual({
      path: defaultPath,
      available: true,
      required: false,
    });
  });

  it('treats a non-executable override as missing', () => {
    const override = writeInterpreter(join(tempDir, 'not-executable-python'), 0o644);
    const resolved = resolveBackendPython(join(tempDir, 'backend'), {
      MNEMORA_BACKEND_PYTHON: override,
    });
    expect(resolved).toEqual({ path: override, available: false, required: false });
    expect(backendPythonSkipMessage(resolved)).toContain('not executable');
    expect(backendPythonMissingError(resolved)).toContain(override);
  });

  it('keeps the required flag when the non-executable override is required', () => {
    const override = writeInterpreter(join(tempDir, 'not-executable-python'), 0o644);
    const resolved = resolveBackendPython(join(tempDir, 'backend'), {
      MNEMORA_BACKEND_PYTHON: override,
      CI: '1',
    });
    expect(resolved).toEqual({ path: override, available: false, required: true });
  });

  describe('required flag', () => {
    const cases: { name: string; env: NodeJS.ProcessEnv; required: boolean }[] = [
      { name: 'unset CI', env: {}, required: false },
      { name: 'empty CI', env: { CI: '' }, required: false },
      { name: 'CI=0', env: { CI: '0' }, required: false },
      { name: 'CI=false', env: { CI: 'false' }, required: false },
      { name: 'CI=FALSE', env: { CI: 'FALSE' }, required: false },
      { name: 'CI=False', env: { CI: 'False' }, required: false },
      { name: 'CI=1', env: { CI: '1' }, required: true },
      { name: 'CI=true', env: { CI: 'true' }, required: true },
      { name: 'CI=TRUE', env: { CI: 'TRUE' }, required: true },
      { name: 'CI=yes', env: { CI: 'yes' }, required: true },
      { name: 'require backend unset', env: {}, required: false },
      { name: 'require backend empty', env: { MNEMORA_E2E_REQUIRE_BACKEND: '' }, required: false },
      {
        name: 'require backend 0',
        env: { MNEMORA_E2E_REQUIRE_BACKEND: '0' },
        required: false,
      },
      {
        name: 'require backend false',
        env: { MNEMORA_E2E_REQUIRE_BACKEND: 'false' },
        required: false,
      },
      {
        name: 'require backend FALSE',
        env: { MNEMORA_E2E_REQUIRE_BACKEND: 'FALSE' },
        required: false,
      },
      {
        name: 'require backend yes',
        env: { MNEMORA_E2E_REQUIRE_BACKEND: 'yes' },
        required: false,
      },
      {
        name: 'require backend 1',
        env: { MNEMORA_E2E_REQUIRE_BACKEND: '1' },
        required: true,
      },
      {
        name: 'require backend true',
        env: { MNEMORA_E2E_REQUIRE_BACKEND: 'true' },
        required: true,
      },
      {
        name: 'require backend TRUE',
        env: { MNEMORA_E2E_REQUIRE_BACKEND: 'TRUE' },
        required: true,
      },
      {
        name: 'CI falsy but require backend 1',
        env: { CI: 'false', MNEMORA_E2E_REQUIRE_BACKEND: '1' },
        required: true,
      },
      {
        name: 'CI truthy and require backend 0',
        env: { CI: '1', MNEMORA_E2E_REQUIRE_BACKEND: '0' },
        required: true,
      },
    ];

    for (const testCase of cases) {
      it(`maps ${testCase.name} to required=${String(testCase.required)}`, () => {
        const resolved = resolveBackendPython(join(tempDir, 'backend'), testCase.env);
        expect(resolved.required).toBe(testCase.required);
      });
    }
  });
});

describe('backend python messages', () => {
  it('name the missing path and the uv sync hint in both skip and failure text', () => {
    const backend: BackendPython = {
      path: '/tmp/mnemora-venv/bin/python',
      available: false,
      required: false,
    };
    for (const message of [backendPythonSkipMessage(backend), backendPythonMissingError(backend)]) {
      expect(message).toContain('/tmp/mnemora-venv/bin/python');
      expect(message).toContain('cd backend && uv sync --frozen');
    }
  });
});
