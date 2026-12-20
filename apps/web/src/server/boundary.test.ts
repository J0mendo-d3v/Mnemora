// @vitest-environment node
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const webRoot = fileURLToPath(new URL('../..', import.meta.url));
const srcRoot = join(webRoot, 'src');

function collectFiles(dir: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      files.push(...collectFiles(full));
    } else if (/\.(ts|tsx|js|jsx|css|mjs)$/.test(entry)) {
      files.push(full);
    }
  }
  return files;
}

const files = collectFiles(srcRoot).map((path) => ({
  path,
  relativePath: relative(webRoot, path).split(sep).join('/'),
  source: readFileSync(path, 'utf8'),
}));
const productionFiles = files.filter(
  (file) => !/\.test\.tsx?$/.test(file.relativePath) && !file.relativePath.startsWith('src/test/'),
);

describe('source security boundaries', () => {
  it('never imports the server backend from a client component', () => {
    const clientFiles = productionFiles.filter((file) =>
      /^\s*['"]use client['"]/m.test(file.source),
    );
    for (const file of clientFiles) {
      expect(file.source, file.relativePath).not.toMatch(/from\s+['"]@\/server\/backend['"]/);
      expect(file.source, file.relativePath).not.toMatch(/from\s+['"][^'"]*server\/backend['"]/);
    }
  });

  it('reads MNEMORA_API_TOKEN only inside src/server', () => {
    const offenders = productionFiles.filter(
      (file) =>
        !file.relativePath.startsWith('src/server/') &&
        /process\.env\.MNEMORA_API_TOKEN|process\.env\[['"]MNEMORA_API_TOKEN['"]\]/.test(
          file.source,
        ),
    );
    expect(offenders.map((file) => file.relativePath)).toEqual([]);
  });

  it('never exposes tokens through NEXT_PUBLIC_* variables', () => {
    for (const file of productionFiles) {
      expect(file.source, file.relativePath).not.toMatch(/NEXT_PUBLIC_[A-Z0-9_]*TOKEN/);
    }
  });

  it('contains no server actions, dangerous HTML injection or fetch calls outside the server client', () => {
    for (const file of productionFiles) {
      expect(file.source, file.relativePath).not.toMatch(/^\s*['"]use server['"]/m);
      expect(file.source, file.relativePath).not.toContain('dangerouslySetInnerHTML');
      if (file.relativePath !== 'src/server/backend.ts') {
        expect(file.source, file.relativePath).not.toMatch(/\bfetch\s*\(/);
      }
    }
  });

  it('uses only GET requests except the read-only code explore query', () => {
    const backend = productionFiles.find((file) => file.relativePath === 'src/server/backend.ts');
    expect(backend).toBeDefined();
    const source = backend!.source;
    const methods = [...source.matchAll(/this\.request\(\s*'([A-Z]+)'/g)].map((match) => match[1]);
    expect(methods.filter((method) => method !== 'GET')).toEqual(['POST']);
    expect(source).toContain('/code/explore');
    for (const forbidden of [
      '/v1/memory/ingest',
      '/code/index',
      '/code/sync',
      '/v1/advisor/evaluate',
      '/decision',
      '/v1/capture/events',
      "method: 'PUT'",
      "method: 'PATCH'",
      "method: 'DELETE'",
    ]) {
      expect(source).not.toContain(forbidden);
    }
  });
});
