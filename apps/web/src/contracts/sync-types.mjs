import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(scriptDir, '../..');
const repoRoot = resolve(webRoot, '../..');
const schemaPath = join(repoRoot, 'contracts', 'openapi.json');
const targetPath = join(scriptDir, 'api.d.ts');
const prettierConfigPath = join(repoRoot, '.prettierrc.json');
const mode = process.argv[2] ?? 'generate';

function generateInto(outputPath) {
  execFileSync('openapi-typescript', [schemaPath, '-o', outputPath], {
    cwd: webRoot,
    stdio: ['ignore', 'ignore', 'inherit'],
  });
  execFileSync('prettier', ['--config', prettierConfigPath, '--write', outputPath], {
    cwd: webRoot,
    stdio: ['ignore', 'ignore', 'inherit'],
  });
}

if (mode === 'generate') {
  generateInto(targetPath);
  console.log(`Generated ${targetPath}`);
} else if (mode === 'check') {
  const scratch = mkdtempSync(join(tmpdir(), 'mnemora-web-contracts-'));
  try {
    const candidate = join(scratch, 'api.d.ts');
    generateInto(candidate);
    const expected = existsSync(targetPath) ? readFileSync(targetPath, 'utf8') : '';
    const actual = readFileSync(candidate, 'utf8');
    if (expected !== actual) {
      console.error('Contract types are out of date. Run `pnpm contracts:generate`.');
      process.exitCode = 1;
    } else {
      console.log('Contract types up to date.');
    }
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
} else {
  console.error(`Unknown mode: ${mode}`);
  process.exitCode = 1;
}
