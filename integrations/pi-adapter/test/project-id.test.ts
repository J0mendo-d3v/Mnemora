import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { loadConfig } from '../src/config';

const scratch: string[] = [];

function tempDir(): string {
  const dir = mkdtempSync(join(tmpdir(), 'mnemora-project-id-'));
  scratch.push(dir);
  return dir;
}

function git(cwd: string, args: readonly string[]): void {
  execFileSync('git', args, { cwd, stdio: 'ignore' });
}

function gitRepo(parent: string, name: string, remote?: string): string {
  const dir = join(parent, name);
  mkdirSync(dir, { recursive: true });
  git(dir, ['init', '-q']);
  if (remote !== undefined) git(dir, ['remote', 'add', 'origin', remote]);
  return dir;
}

afterEach(() => {
  for (const dir of scratch.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe('derived project ids', () => {
  it('uses the same id from a git repository root and a subfolder', () => {
    const repo = gitRepo(tempDir(), 'repo', 'https://example.com/acme/repo.git');
    mkdirSync(join(repo, 'src'));

    const root = loadConfig({}, repo);
    const nested = loadConfig({}, join(repo, 'src'));

    expect(nested.projectId).toBe(root.projectId);
    expect(root.projectDisplayName).toBe('repo');
    expect(nested.projectDisplayName).toBe('repo');
    expect(root.projectId).toMatch(/^repo-[0-9a-f]{8}$/);
  });

  it('gives different ids to different repositories with the same folder name', () => {
    const parent = tempDir();
    const clientA = join(parent, 'clientA');
    const clientB = join(parent, 'clientB');
    mkdirSync(clientA);
    mkdirSync(clientB);
    const repoA = gitRepo(clientA, 'backend');
    const repoB = gitRepo(clientB, 'backend');

    const a = loadConfig({}, repoA);
    const b = loadConfig({}, repoB);

    expect(a.projectDisplayName).toBe('backend');
    expect(b.projectDisplayName).toBe('backend');
    expect(a.projectId).not.toBe(b.projectId);
  });

  it('uses normalized remote urls for repositories with the same folder name', () => {
    const parent = tempDir();
    const parentA = join(parent, 'parentA');
    const parentB = join(parent, 'parentB');
    mkdirSync(parentA);
    mkdirSync(parentB);
    const cloneA = gitRepo(parentA, 'repo', 'https://user:secret@example.com/acme/repo.git');
    const cloneB = gitRepo(parentB, 'repo', 'git@example.com:acme/repo');

    expect(loadConfig({}, cloneA).projectId).toBe(loadConfig({}, cloneB).projectId);
  });

  it('keeps non-ASCII-only folders distinct rather than collapsing to project', () => {
    const parent = tempDir();
    const japanese = join(parent, '日本');
    const chinese = join(parent, '中文');
    mkdirSync(japanese);
    mkdirSync(chinese);

    const jp = loadConfig({}, japanese);
    const cn = loadConfig({}, chinese);

    expect(jp.projectId).not.toBe(cn.projectId);
    expect(jp.projectId).not.toBe('project');
    expect(cn.projectId).not.toBe('project');
    expect(jp.projectDisplayName).toBe('日本');
    expect(cn.projectDisplayName).toBe('中文');
    for (const id of [jp.projectId, cn.projectId]) {
      expect(id).toMatch(/^[a-z0-9._-]{1,64}$/);
    }
  });

  it('keeps derived ids within the sanitized charset and length limit', () => {
    const repo = gitRepo(tempDir(), 'a'.repeat(80));

    const config = loadConfig({}, repo);

    expect(config.projectId).toMatch(/^[a-z0-9._-]{1,64}$/);
    expect(config.projectId).toMatch(/-[0-9a-f]{8}$/);
    expect(config.projectId.length).toBeLessThanOrEqual(64);
  });

  it('lets an explicit project id override derivation', () => {
    const repo = gitRepo(tempDir(), 'repo', 'https://example.com/acme/repo.git');

    const config = loadConfig({ MNEMORA_PROJECT_ID: 'My_Project.v2' }, join(repo, 'src'));

    expect(config.projectId).toBe('my_project.v2');
  });

  it('is stable across repeated resolution', () => {
    const repo = gitRepo(tempDir(), 'stable');

    const first = loadConfig({}, join(repo, 'src'));
    const second = loadConfig({}, join(repo, 'src'));

    expect(second.projectId).toBe(first.projectId);
    expect(second.projectDisplayName).toBe(first.projectDisplayName);
  });

  it('falls back to the absolute path hash without git and never throws', () => {
    const repo = gitRepo(tempDir(), 'fallback');
    const emptyBin = join(tempDir(), 'bin');
    mkdirSync(emptyBin);
    const originalPath = process.env.PATH;
    process.env.PATH = emptyBin;
    try {
      const first = loadConfig({}, repo);
      const second = loadConfig({}, repo);

      expect(first.projectDisplayName).toBe('fallback');
      expect(first.projectId).toMatch(/^fallback-[0-9a-f]{8}$/);
      expect(first.projectId).toMatch(/^[a-z0-9._-]{1,64}$/);
      expect(second.projectId).toBe(first.projectId);
    } finally {
      if (originalPath === undefined) delete process.env.PATH;
      else process.env.PATH = originalPath;
    }
  });

  it('supports an explicit opt-in mapping from a legacy id to the resolved id', () => {
    const parent = tempDir();
    const dir = join(parent, 'legacy');
    mkdirSync(dir);
    const current = loadConfig({}, dir).projectId;

    expect(loadConfig({ MNEMORA_PROJECT_ID: 'backend' }, dir).projectId).toBe('backend');
    expect(
      loadConfig(
        { MNEMORA_PROJECT_ID: 'backend', MNEMORA_PROJECT_ID_ALIASES: `backend=${current}` },
        dir,
      ).projectId,
    ).toBe(current);
  });
});
