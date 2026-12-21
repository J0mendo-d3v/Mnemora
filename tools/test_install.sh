#!/usr/bin/env bash
# Shell-level tests for tools/install.sh (S14).
# Isolated temp HOME, temp repo copy and fake uv/pnpm/pi shims on PATH.
set -euo pipefail

ROOT="$(cd "${BASH_SOURCE[0]%/*}/.." && pwd -P)"
SCRIPT="$ROOT/tools/install.sh"
REAL_NODE="$(command -v node)"

TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT

fail() {
  printf 'not ok - %s\n' "$*" >&2
  exit 1
}
ok() {
  printf 'ok - %s\n' "$*"
}
assert_contains() { # file needle label
  grep -Fq -- "$2" "$1" || {
    cat "$1" >&2
    fail "$3 (missing: $2)"
  }
}
assert_not_contains() { # file needle label
  if grep -Fq -- "$2" "$1"; then
    cat "$1" >&2
    fail "$3 (unexpected: $2)"
  fi
}

write_shim() { # dir name
  local dir="$1" name="$2"
  cat > "$dir/$name" <<EOF
#!/usr/bin/env bash
printf '%s|%s|%s\n' "$name" "\${PWD}" "\$*" >> "\${INSTALL_TEST_LOG}"
exit 0
EOF
  chmod +x "$dir/$name"
}

make_env() { # dir tools...
  local dir="$1"
  shift
  mkdir -p "$dir"
  ln -sf "$REAL_NODE" "$dir/node"
  local tool
  for tool in "$@"; do write_shim "$dir" "$tool"; done
}

make_repo() { # dir [engines_json]; prints physical path
  local dir="$1" engines="${2:-}"
  mkdir -p "$dir/tools" "$dir/backend" "$dir/integrations/pi-adapter/src"
  cp "$SCRIPT" "$dir/tools/install.sh"
  chmod +x "$dir/tools/install.sh"
  if [ -n "$engines" ]; then
    printf '{"name":"mnemora","private":true,"engines":%s}\n' "$engines" > "$dir/package.json"
  else
    printf '{"name":"mnemora","private":true}\n' > "$dir/package.json"
  fi
  printf '{"name":"@mnemora/pi-adapter","pi":{"extensions":["./src/index.ts"]},"exports":{".":"./src/index.ts"}}\n' \
    > "$dir/integrations/pi-adapter/package.json"
  printf "import { helper } from './helper';\nexport default function adapter(): void {\n  helper();\n}\n" \
    > "$dir/integrations/pi-adapter/src/index.ts"
  printf 'export function helper(): void {}\n' > "$dir/integrations/pi-adapter/src/helper.ts"
  (cd "$dir" && pwd -P)
}

free_port() {
  node -e '
const net = require("node:net");
const s = net.createServer();
s.listen(0, "127.0.0.1", () => {
  process.stdout.write(String(s.address().port));
  s.close();
});
'
}

run_script() { # repo out log envdir home mnemon_url args...
  local repo="$1" out="$2" log="$3" envdir="$4" home="$5" url="$6"
  shift 6
  if HOME="$home" INSTALL_TEST_LOG="$log" MNEMORA_URL="$url" PATH="$envdir:/usr/bin:/bin" \
    "$repo/tools/install.sh" "$@" > "$out" 2>&1; then
    RUN_STATUS=0
  else
    RUN_STATUS=$?
  fi
}

# 1. All prerequisites present: uv sync --frozen, pnpm install, pi install in order.
repo="$(make_repo "$TEST_ROOT/repo_all")"
env_all="$TEST_ROOT/env_all"
make_env "$env_all" uv pnpm pi
home_all="$TEST_ROOT/home_all"
mkdir -p "$home_all"
out="$TEST_ROOT/out_all"
log="$TEST_ROOT/log_all"
: > "$log"
run_script "$repo" "$out" "$log" "$env_all" "$home_all" ""
expected="$TEST_ROOT/expected_all"
printf 'uv|%s/backend|sync --frozen\npnpm|%s|install --frozen-lockfile\npi|%s|install ./integrations/pi-adapter\n' \
  "$repo" "$repo" "$repo" > "$expected"
[ "$RUN_STATUS" -eq 0 ] || {
  cat "$out" >&2
  fail "install with all prerequisites present exited $RUN_STATUS"
}
diff -u "$expected" "$log" || fail "install steps or order differ"
assert_contains "$out" "/mnemora:status" "next steps mention the status command"
assert_contains "$out" "MNEMORA_URL" "next steps mention env vars"
ok "install runs uv sync --frozen, pnpm install and pi install in order"

# 2. Second run is idempotent.
run_script "$repo" "$out" "$log" "$env_all" "$home_all" ""
[ "$RUN_STATUS" -eq 0 ] || {
  cat "$out" >&2
  fail "second install run exited $RUN_STATUS"
}
cat "$expected" "$expected" > "$TEST_ROOT/expected_twice"
diff -u "$TEST_ROOT/expected_twice" "$log" || fail "second install run repeated unexpected steps"
ok "second install run is idempotent"

: > "$log"
# 3. Missing uv: exit 1 naming uv and where to get it, nothing executed.
repo_nouv="$(make_repo "$TEST_ROOT/repo_nouv")"
env_nouv="$TEST_ROOT/env_nouv"
make_env "$env_nouv" pnpm pi
run_script "$repo_nouv" "$out" "$log" "$env_nouv" "$home_all" ""
[ "$RUN_STATUS" -eq 1 ] || fail "missing uv exited $RUN_STATUS, expected 1"
assert_contains "$out" "uv" "missing uv message names uv"
assert_contains "$out" "https://docs.astral.sh/uv" "missing uv message says where to get it"
[ ! -s "$log" ] || fail "missing uv still executed installers: $(cat "$log")"
ok "missing uv fails with an actionable message and runs nothing"

: > "$log"
# 4. Missing pi: backend and pnpm still installed, skip notice printed.
repo_nopi="$(make_repo "$TEST_ROOT/repo_nopi")"
env_nopi="$TEST_ROOT/env_nopi"
make_env "$env_nopi" uv pnpm
run_script "$repo_nopi" "$out" "$log" "$env_nopi" "$home_all" ""
[ "$RUN_STATUS" -eq 0 ] || {
  cat "$out" >&2
  fail "missing pi exited $RUN_STATUS, expected 0"
}
printf 'uv|%s/backend|sync --frozen\npnpm|%s|install --frozen-lockfile\n' "$repo_nopi" "$repo_nopi" > "$expected"
diff -u "$expected" "$log" || fail "missing pi changed backend/pnpm steps"
assert_contains "$out" "skip" "missing pi prints a skip notice"
assert_contains "$out" "pi install ./integrations/pi-adapter" "skip notice hints how to install the adapter"
ok "missing pi skips the Pi step with a notice"

: > "$log"
# 5. --no-pi skips the Pi step even when pi is available.
run_script "$repo" "$out" "$log" "$env_all" "$home_all" "" --no-pi
[ "$RUN_STATUS" -eq 0 ] || {
  cat "$out" >&2
  fail "--no-pi exited $RUN_STATUS, expected 0"
}
printf 'uv|%s/backend|sync --frozen\npnpm|%s|install --frozen-lockfile\n' "$repo" "$repo" > "$expected"
diff -u "$expected" "$log" || fail "--no-pi still ran pi install"
assert_contains "$out" "skip" "--no-pi prints a skip notice"
ok "--no-pi skips the Pi install"

# 6. doctor FAIL (exit 1) when backend/.venv is absent.
repo_doctor_fail="$(make_repo "$TEST_ROOT/repo_doctor_fail")"
env_doctor="$TEST_ROOT/env_doctor"
make_env "$env_doctor"
port="$(free_port)"
run_script "$repo_doctor_fail" "$out" "$log" "$env_doctor" "$home_all" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 1 ] || fail "doctor with missing venv exited $RUN_STATUS, expected 1"
grep -q '^FAIL backend' "$out" || {
  cat "$out" >&2
  fail "doctor missing venv did not report FAIL backend"
}
ok "doctor reports FAIL and exits 1 when backend/.venv is absent"

# 7. doctor OK (exit 0) with a healthy simulated tree.
repo_doctor_ok="$(make_repo "$TEST_ROOT/repo_doctor_ok")"
mkdir -p "$repo_doctor_ok/backend/.venv/bin"
cat > "$repo_doctor_ok/backend/.venv/bin/python" <<'EOF'
#!/usr/bin/env bash
if [ "$*" = "-m mnemora.serve --help" ]; then
  echo "usage: mnemora.serve [-h] [--host HOST] [--port PORT]"
  exit 0
fi
exit 1
EOF
chmod +x "$repo_doctor_ok/backend/.venv/bin/python"
home_doctor="$TEST_ROOT/home_doctor"
mkdir -p "$home_doctor/.pi/agent"
printf '{"packages":["%s/integrations/pi-adapter"],"defaultModel":"sentinel-model"}\n' \
  "$repo_doctor_ok" > "$home_doctor/.pi/agent/settings.json"
port="$(free_port)"
run_script "$repo_doctor_ok" "$out" "$log" "$env_doctor" "$home_doctor" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 0 ] || {
  cat "$out" >&2
  fail "doctor healthy tree exited $RUN_STATUS, expected 0"
}
assert_contains "$out" "OK   backend" "doctor OK backend"
assert_contains "$out" "OK   adapter" "doctor OK adapter"
assert_contains "$out" "OK   pi" "doctor OK pi registration"
assert_contains "$out" "OK   port" "doctor OK port"
assert_not_contains "$out" "FAIL" "doctor healthy tree reports no FAIL"
assert_not_contains "$out" "sentinel-model" "doctor never prints other Pi settings"
ok "doctor passes and exits 0 on a healthy tree"

: > "$log"
# 8. Declared engines.node below the running node version fails actionably.
repo_engines="$(make_repo "$TEST_ROOT/repo_engines" '{"node":">=99"}')"
run_script "$repo_engines" "$out" "$log" "$env_all" "$home_all" ""
[ "$RUN_STATUS" -eq 1 ] || fail "old node exited $RUN_STATUS, expected 1"
assert_contains "$out" "engines.node" "old node message names engines.node"
[ ! -s "$log" ] || fail "old node still executed installers"
ok "declared engines.node minimum is enforced"

printf 'all install tests passed\n'
