import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { basename, resolve } from 'node:path';

export const PROJECT_ID_MAX_LENGTH = 64;
export const PROJECT_ID_HASH_LENGTH = 8;

const GIT_TIMEOUT_MS = 2000;
const GIT_MAX_BUFFER = 64 * 1024;

export interface ProjectIdentity {
  readonly projectId: string;
  readonly displayName: string;
}

export interface ProjectIdOptions {
  readonly runGit?: (cwd: string, args: readonly string[]) => string | null;
}

export function sanitizeProjectId(raw: string): string {
  const replaced = raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, '-')
    .replace(/^-+/, '')
    .replace(/-+$/, '');
  const bounded = replaced.slice(0, PROJECT_ID_MAX_LENGTH).replace(/-+$/, '');
  if (bounded === '' || bounded === '.' || bounded === '..') return 'project';
  return bounded;
}

function defaultRunGit(cwd: string, args: readonly string[]): string | null {
  try {
    const output = execFileSync('git', ['-C', cwd, ...args], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
      timeout: GIT_TIMEOUT_MS,
      maxBuffer: GIT_MAX_BUFFER,
      windowsHide: true,
    });
    const trimmed = String(output).trim();
    return trimmed === '' ? null : trimmed;
  } catch {
    // Missing git, a non-repository cwd, a restricted PATH or a timeout all
    // fall back to the absolute-path hash. Project id resolution never throws.
    return null;
  }
}

function stripTrailingRepoMarkers(path: string): string {
  return path.replace(/\/+$/, '').replace(/\.git$/i, '');
}

export function normalizeRemoteUrl(raw: string): string {
  const trimmed = raw.trim();
  if (trimmed === '') return '';

  let candidate = trimmed;
  if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(candidate)) {
    const scp = /^(?:[^@/\s]+@)?([^:/\s]+):(.+)$/.exec(candidate);
    if (scp !== null && !/^[a-zA-Z]:[\\/]/.test(candidate)) {
      const host = scp[1] ?? '';
      const path = scp[2] ?? '';
      candidate = `ssh://${host}${path.startsWith('/') ? '' : '/'}${path}`;
    }
  }

  try {
    const parsed = new URL(candidate);
    if (parsed.protocol === 'file:') {
      return stripTrailingRepoMarkers(parsed.pathname);
    }
    let port = parsed.port;
    if (
      (parsed.protocol === 'ssh:' && port === '22') ||
      (parsed.protocol === 'https:' && port === '443') ||
      (parsed.protocol === 'http:' && port === '80') ||
      (parsed.protocol === 'git:' && port === '9418')
    ) {
      port = '';
    }
    const host = parsed.hostname.toLowerCase();
    const portSuffix = port === '' ? '' : `:${port}`;
    return `${host}${portSuffix}${stripTrailingRepoMarkers(parsed.pathname)}`;
  } catch {
    return stripTrailingRepoMarkers(candidate);
  }
}

function shortHash(source: string): string {
  return createHash('sha256').update(source).digest('hex').slice(0, PROJECT_ID_HASH_LENGTH);
}

function derivedProjectId(displayName: string, hash: string): string {
  const base = sanitizeProjectId(displayName);
  const maxPrefix = PROJECT_ID_MAX_LENGTH - PROJECT_ID_HASH_LENGTH - 1;
  const prefix = base.slice(0, maxPrefix).replace(/-+$/, '') || 'project';
  return sanitizeProjectId(`${prefix}-${hash}`);
}

/**
 * Derives a stable project id from the git root plus a short hash of the
 * normalized origin remote, or of the absolute root/cwd path when there is no
 * remote or no git repository. The human-readable folder name is returned
 * separately as `displayName`; it is never used as the identity by itself.
 */
export function deriveProjectIdentity(
  cwd: string,
  options: ProjectIdOptions = {},
): ProjectIdentity {
  const runGit = options.runGit ?? defaultRunGit;
  const absoluteCwd = resolve(cwd);
  const gitRootRaw = runGit(absoluteCwd, ['rev-parse', '--show-toplevel']);
  const gitRoot = gitRootRaw === null ? null : resolve(gitRootRaw);
  const root = gitRoot ?? absoluteCwd;
  const rootName = basename(root);
  const displayName = rootName === '' ? root : rootName;

  let hashSource: string;
  if (gitRoot !== null) {
    const rawRemote = runGit(absoluteCwd, ['remote', 'get-url', 'origin']);
    const remote = rawRemote === null ? '' : normalizeRemoteUrl(rawRemote);
    hashSource = remote === '' ? `root:${gitRoot}` : `remote:${remote}`;
  } else {
    hashSource = `path:${absoluteCwd}`;
  }

  return {
    projectId: derivedProjectId(displayName, shortHash(hashSource)),
    displayName,
  };
}

/**

 * Returns the absolute Git repository root of `cwd`, or null when `cwd` is
 * outside a Git repository or git is unavailable. Used by the autonomous code
 * index (S11, W9) to decide which root a person may authorize.
 */
export function resolveGitRoot(
  cwd: string,
  runGit: (cwd: string, args: readonly string[]) => string | null = defaultRunGit,
): string | null {
  const absoluteCwd = resolve(cwd);
  const raw = runGit(absoluteCwd, ['rev-parse', '--show-toplevel']);
  if (raw === null) return null;
  const resolved = resolve(raw);
  return resolved === '' ? null : resolved;
}

/**
 * Parses the opt-in legacy id mapping, e.g.
 * `MNEMORA_PROJECT_ID_ALIASES="backend=backend-1a2b3c4d,api=api-5e6f7a8b"`.
 */
export function parseProjectIdAliases(raw: string | undefined): ReadonlyMap<string, string> {
  const aliases = new Map<string, string>();
  if (raw === undefined) return aliases;
  for (const entry of raw.split(/[,\n;]+/)) {
    const separator = entry.indexOf('=');
    if (separator <= 0) continue;
    const from = entry.slice(0, separator).trim();
    const to = entry.slice(separator + 1).trim();
    if (from === '' || to === '') continue;
    aliases.set(sanitizeProjectId(from), sanitizeProjectId(to));
  }
  return aliases;
}

/**
 * Resolves the adapter's effective project id.
 *
 * - An explicit `MNEMORA_PROJECT_ID` setting wins over automatic derivation.
 * - Otherwise the id comes from `deriveProjectIdentity`.
 * - `MNEMORA_PROJECT_ID_ALIASES` is an opt-in mapping from a legacy basename id
 *   to the resolved id. It only changes which id the adapter uses for new
 *   requests. It never rewrites, renames, deletes or copies stored data:
 *   memories, code registrations, capture events and verdicts already stored
 *   under the legacy id stay under that id until the operator migrates them
 *   explicitly.
 */
export function resolveProjectIdentity(
  env: Record<string, string | undefined>,
  cwd: string,
  options: ProjectIdOptions = {},
): ProjectIdentity {
  const explicitRaw = env.MNEMORA_PROJECT_ID?.trim();
  const resolved =
    explicitRaw !== undefined && explicitRaw !== ''
      ? { projectId: sanitizeProjectId(explicitRaw), displayName: explicitRaw }
      : deriveProjectIdentity(cwd, options);
  const aliases = parseProjectIdAliases(env.MNEMORA_PROJECT_ID_ALIASES);
  const mapped = aliases.get(resolved.projectId);
  return mapped === undefined ? resolved : { ...resolved, projectId: mapped };
}
