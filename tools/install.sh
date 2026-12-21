#!/usr/bin/env bash
# Mnemora installer and read-only doctor (S14).
# Usage: tools/install.sh [install] [--no-pi]
#        tools/install.sh doctor
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

MODE="install"
NO_PI=0

usage() {
  cat <<'EOF'
Usage:
  tools/install.sh [--no-pi]   Install backend, workspace deps and Pi adapter (default)
  tools/install.sh doctor      Read-only verification of the installation

Options:
  --no-pi      Skip registering the Pi adapter with `pi install`
  -h, --help   Show this help
EOF
}

for arg in "$@"; do
  case "$arg" in
    install) MODE="install" ;;
    doctor) MODE="doctor" ;;
    --no-pi) NO_PI=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      printf 'error: unknown argument: %s\n' "$arg" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ "$MODE" = "doctor" ] && [ "$NO_PI" -eq 1 ]; then
  printf 'error: --no-pi only applies to install\n' >&2
  exit 2
fi

install_mode() {
  local missing=0
  local node_ok=1

  if ! command -v uv >/dev/null 2>&1; then
    printf 'error: uv not found on PATH. Install uv: https://docs.astral.sh/uv/getting-started/installation/\n' >&2
    missing=1
  fi

  if ! command -v node >/dev/null 2>&1; then
    printf 'error: node not found on PATH. Install Node.js 22 or newer: https://nodejs.org/en/download\n' >&2
    missing=1
    node_ok=0
  fi

  if [ "$node_ok" -eq 1 ] && [ -f "$REPO_ROOT/package.json" ]; then
    local engines_node required_major node_version current_major
    engines_node="$(node -e '
const fs = require("node:fs");
let pkg = {};
try {
  pkg = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
} catch {
  process.exit(0);
}
process.stdout.write((pkg.engines && pkg.engines.node) || "");
' "$REPO_ROOT/package.json")"
    required_major="$(printf '%s' "$engines_node" | grep -oE '[0-9]+' | head -n 1 || true)"
    if [ -n "$required_major" ]; then
      node_version="$(node --version)"
      current_major="${node_version#v}"
      current_major="${current_major%%.*}"
      if [ "$current_major" -lt "$required_major" ]; then
        printf 'error: node %s is older than the declared engines.node %s. Install Node.js %s or newer: https://nodejs.org/en/download\n' \
          "$node_version" "$engines_node" "$required_major" >&2
        missing=1
      fi
    fi
  fi

  if ! command -v pnpm >/dev/null 2>&1; then
    printf 'error: pnpm not found on PATH. Install pnpm: https://pnpm.io/installation (or run: corepack enable)\n' >&2
    missing=1
  fi

  if [ "$missing" -ne 0 ]; then
    printf 'error: prerequisites missing; no install step was executed.\n' >&2
    exit 1
  fi

  printf '==> backend: uv sync --frozen\n'
  (cd "$REPO_ROOT/backend" && uv sync --frozen)

  printf '==> workspace: pnpm install --frozen-lockfile\n'
  (cd "$REPO_ROOT" && pnpm install --frozen-lockfile)

  if [ "$NO_PI" -eq 1 ]; then
    printf '==> pi: skipped (--no-pi)\n'
  elif ! command -v pi >/dev/null 2>&1; then
    printf '==> pi: skipped (pi not found on PATH); install Pi, then run: pi install ./integrations/pi-adapter\n'
  else
    printf '==> pi: pi install ./integrations/pi-adapter\n'
    (cd "$REPO_ROOT" && pi install ./integrations/pi-adapter)
  fi

  cat <<'EOF'

Install complete. Next steps:
  - Environment: MNEMORA_URL (default http://127.0.0.1:8000) and, only if your
    backend uses one, MNEMORA_API_TOKEN. Never commit tokens to the repository.
  - Launch `pi`: for a loopback MNEMORA_URL the adapter starts the backend from
    backend/.venv on demand and the backend self-stops after its idle timeout.
  - Inside Pi, run /mnemora:status to confirm the connection.
  - Verify with `make doctor`; configuration and troubleshooting: docs/pi-adapter.md.
EOF
}

doctor_mode() {
  local failures=0

  report_ok() { printf 'OK   %s\n' "$1"; }
  report_fail() {
    printf 'FAIL %s\n' "$1"
    failures=$((failures + 1))
  }

  # 1. Backend entrypoint runs.
  local python_bin="$REPO_ROOT/backend/.venv/bin/python"
  if [ ! -x "$python_bin" ]; then
    report_fail "backend: $python_bin is missing or not executable (run: make install)"
  else
    local help_output
    if help_output="$(cd "$REPO_ROOT/backend" && "$python_bin" -m mnemora.serve --help 2>&1)"; then
      report_ok "backend: python -m mnemora.serve --help"
    else
      report_fail "backend: python -m mnemora.serve --help failed: ${help_output%%$'\n'*}"
    fi
  fi

  # 2. Adapter entry and its relative import graph resolve (fast, no typecheck).
  if ! command -v node >/dev/null 2>&1; then
    report_fail "adapter: node not found on PATH"
  else
    local adapter_output
    if adapter_output="$(node -e '
const fs = require("node:fs");
const path = require("node:path");
const root = process.argv[1];
const dir = path.join(root, "integrations", "pi-adapter");
let pkg;
try {
  pkg = JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));
} catch {
  console.log("cannot read integrations/pi-adapter/package.json");
  process.exit(1);
}
const entries = [
  ...(pkg.pi && Array.isArray(pkg.pi.extensions) ? pkg.pi.extensions : []),
  pkg.exports && pkg.exports["."],
].filter((v, i, a) => typeof v === "string" && a.indexOf(v) === i);
if (entries.length === 0) {
  console.log("adapter package declares no entry");
  process.exit(1);
}
const candidates = (base) => {
  if (/\.(js|mjs|cjs)$/.test(base)) {
    return [base, base.replace(/\.(js|mjs|cjs)$/, ".ts")];
  }
  if (path.extname(base)) return [base];
  return [base, base + ".ts", base + ".js", base + ".mjs", base + ".json", path.join(base, "index.ts"), path.join(base, "index.js")];
};
const seen = new Set();
const missing = [];
const visit = (file) => {
  if (seen.has(file)) return;
  seen.add(file);
  const src = fs.readFileSync(file, "utf8");
  for (const m of src.matchAll(/(?:from|import|export)\s*["\x27]([^"\x27]+)["\x27]/g)) {
    const spec = m[1];
    if (!spec.startsWith(".")) continue;
    const base = path.resolve(path.dirname(file), spec);
    const hit = candidates(base).find((c) => fs.existsSync(c) && fs.statSync(c).isFile());
    if (!hit) {
      missing.push(spec + " from " + path.relative(root, file));
      continue;
    }
    if (/\.(ts|js|mjs)$/.test(hit)) visit(hit);
  }
};
for (const entry of entries) {
  const hit = candidates(path.resolve(dir, entry)).find((c) => fs.existsSync(c));
  if (!hit) {
    missing.push(entry);
    continue;
  }
  if (/\.(ts|js|mjs)$/.test(hit)) visit(hit);
}
if (seen.size === 0 || missing.length > 0) {
  console.log("unresolved imports: " + (missing.join(", ") || "no entry module"));
  process.exit(1);
}
' "$REPO_ROOT" 2>&1)"; then
      report_ok "adapter: extension entry and relative imports resolve"
    else
      report_fail "adapter: ${adapter_output:-module graph did not resolve}"
    fi
  fi

  # 3. Pi registration (read-only; never prints other settings).
  local settings_file="${HOME}/.pi/agent/settings.json"
  if [ ! -f "$settings_file" ]; then
    report_fail "pi: @mnemora/pi-adapter not registered ($settings_file not found; run: pi install ./integrations/pi-adapter)"
  elif ! command -v node >/dev/null 2>&1; then
    report_fail "pi: cannot inspect $settings_file without node"
  else
    local pi_output pi_status
    if pi_output="$(node -e '
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const file = process.argv[1];
const repoRoot = process.argv[2];
let text;
try {
  text = fs.readFileSync(file, "utf8");
} catch {
  process.exit(2);
}
let settings;
try {
  settings = JSON.parse(text);
} catch {
  process.exit(5);
}
const canon = (p) => {
  try {
    return fs.realpathSync(p);
  } catch {
    return path.resolve(p);
  }
};
const sources = [];
for (const field of ["packages", "extensions"]) {
  const list = settings && Array.isArray(settings[field]) ? settings[field] : [];
  for (const item of list) {
    if (typeof item === "string") sources.push(item);
    else if (item && typeof item === "object" && typeof item.source === "string") sources.push(item.source);
  }
}
const settingsDir = path.dirname(file);
const resolved = sources.map((raw) => {
  let p = raw;
  if (p === "~") p = os.homedir();
  else if (p.startsWith("~/")) p = path.join(os.homedir(), p.slice(2));
  if (!path.isAbsolute(p)) p = path.resolve(settingsDir, p);
  return canon(p);
});
const adapterDir = path.join(repoRoot, "integrations", "pi-adapter");
const targets = new Set([
  canon(adapterDir),
  canon(path.join(adapterDir, "src", "index.ts")),
]);
if (resolved.some((p) => targets.has(p))) process.exit(0);
const mismatch = resolved.find((p) => /(^|[\\/])pi-adapter([\\/]|$)/.test(p));
if (mismatch) {
  console.log(mismatch);
  process.exit(3);
}
process.exit(4);
' "$settings_file" "$REPO_ROOT" 2>&1)"; then
      pi_status=0
    else
      pi_status=$?
    fi
    if [ "$pi_status" -eq 0 ]; then
      report_ok "pi: @mnemora/pi-adapter registered in $settings_file"
    elif [ "$pi_status" -eq 2 ]; then
      report_fail "pi: $settings_file is not readable (check file permissions)"
    elif [ "$pi_status" -eq 5 ]; then
      report_fail "pi: ~/.pi/agent/settings.json is not valid JSON"
    elif [ "$pi_status" -eq 3 ]; then
      report_fail "pi: @mnemora/pi-adapter registered at ${pi_output:-a different path} does not match this repository ($REPO_ROOT/integrations/pi-adapter) (run: pi install ./integrations/pi-adapter)"
    else
      report_fail "pi: @mnemora/pi-adapter not registered in $settings_file (run: pi install ./integrations/pi-adapter)"
    fi
  fi

  # 4. Loopback port is free or already serving Mnemora /health.
  if ! command -v node >/dev/null 2>&1; then
    report_fail "port: cannot probe (node not found on PATH)"
  else
    local port_output
    if port_output="$(node -e '
const raw = process.env.MNEMORA_URL || "http://127.0.0.1:8000";
let base = null;
try {
  base = new URL(raw);
} catch {
  base = null;
}
const loopback =
  base !== null &&
  base.protocol === "http:" &&
  ["127.0.0.1", "localhost", "[::1]"].includes(base.hostname);
const note = loopback
  ? ""
  : " (MNEMORA_URL is not a loopback http URL; port check uses 127.0.0.1:8000 instead)";
if (!loopback) base = new URL("http://127.0.0.1:8000");
const health = new URL("/health", base);
(async () => {
  try {
    const res = await fetch(health, { signal: AbortSignal.timeout(1500) });
    let body = null;
    try {
      body = await res.json();
    } catch {}
    const isMnemora =
      res.ok &&
      body &&
      body.status === "ok" &&
      typeof body.version === "string" &&
      typeof body.uptime_seconds === "number";
    if (isMnemora) {
      console.log(base.host + " already serving Mnemora /health" + note);
      process.exit(0);
    }
    console.log(base.host + " is in use by a service that is not Mnemora /health" + note);
    process.exit(3);
  } catch (err) {
    const code = (err && err.cause && err.cause.code) || "";
    if (code === "ECONNREFUSED") {
      console.log(base.host + " is free" + note);
      process.exit(0);
    }
    console.log("cannot probe " + health.origin + ": " + (code || err.message) + note);
    process.exit(3);
  }
})();
' 2>&1)"; then
      report_ok "port: $port_output"
    else
      report_fail "port: ${port_output:-probe failed}"
    fi
  fi

  if [ "$failures" -ne 0 ]; then
    printf '\n%d check(s) failed.\n' "$failures"
    exit 1
  fi
  printf '\nAll checks passed.\n'
}

if [ "$MODE" = "doctor" ]; then
  doctor_mode
else
  install_mode
fi
