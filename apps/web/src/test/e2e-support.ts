import { randomBytes } from 'node:crypto';
import { existsSync } from 'node:fs';
import { createServer } from 'node:net';
import { join } from 'node:path';
import type { ReactNode } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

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

export function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      if (address === null || typeof address === 'string') {
        server.close(() => reject(new Error('no port')));
        return;
      }
      const port = address.port;
      server.close(() => resolve(port));
    });
  });
}

export function runId(): string {
  return randomBytes(4).toString('hex');
}

export async function waitFor<T>(
  label: string,
  probe: () => T | null | undefined | false | Promise<T | null | undefined | false>,
  timeoutMs = 10_000,
): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const value = await probe();
    if (value !== null && value !== undefined && value !== false) return value;
    if (Date.now() >= deadline) throw new Error(`timed out waiting for ${label}`);
    await delay(25);
  }
}

export function renderServerElement(element: ReactNode): string {
  return renderToStaticMarkup(element);
}

// Convert rendered markup to visible text so assertions ignore tag and comment markers.
export function htmlText(html: string): string {
  return html
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<[^>]*>/g, ' ')
    .replace(/&quot;/g, '"')
    .replace(/&#x27;|&#39;/g, "'")
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/\s+/g, ' ')
    .trim();
}
