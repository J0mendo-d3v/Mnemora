#!/usr/bin/env bash
# Shell-level tests for tools/install.sh (S14).
# Isolated temp HOME, temp repo copy and fake uv/pnpm/pi shims on PATH.
set -euo pipefail

ROOT="$(cd "${BASH_SOURCE[0]%/*}/.." && pwd -P)"
SCRIPT="$ROOT/tools/install.sh"
REAL_NODE="$(command -v node)"
REAL_PYTHON="$(command -v python3)"

TEST_ROOT="$(mktemp -d)"

# Hermetic PATH for install.sh: only this script's utils plus the per-case shim dir.
SYSTEM_BIN="$TEST_ROOT/system_bin"
mkdir -p "$SYSTEM_BIN"
for util in bash cat dirname grep head; do
  util_path="$(command -v "$util")" || {
    printf 'missing required test utility: %s\n' "$util" >&2
    exit 1
  }
  ln -s "$util_path" "$SYSTEM_BIN/$util"
done

SERVER_PIDS=()
cleanup() {
  local pid
  for pid in "${SERVER_PIDS[@]+"${SERVER_PIDS[@]}"}"; do
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  done
  rm -rf "$TEST_ROOT"
}
trap cleanup EXIT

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

cat > "$TEST_ROOT/fake_http.py" <<'PY'
import json
import pathlib
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

mode, ready_file = sys.argv[1], sys.argv[2]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if mode == "mnemora" and self.path == "/health":
            body = json.dumps(
                {"status": "ok", "version": "0.0.0-test", "uptime_seconds": 1.0}
            ).encode()
            self.send_response(200)
        elif mode == "other":
            body = b'{"status":"other"}'
            self.send_response(200)
        else:
            body = b"not found"
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
pathlib.Path(ready_file).write_text(str(server.server_address[1]))
server.serve_forever()
PY

start_fake_server() { # mode; sets FAKE_PORT
  local mode="$1"
  local ready="$TEST_ROOT/fake_ready_${mode}_$$_${#SERVER_PIDS[@]}"
  "$REAL_PYTHON" "$TEST_ROOT/fake_http.py" "$mode" "$ready" &
  SERVER_PIDS+=("$!")
  local i
  for i in {1..100}; do
    [ -s "$ready" ] && break
    sleep 0.05
  done
  [ -s "$ready" ] || fail "fake $mode server did not start"
  FAKE_PORT="$(cat "$ready")"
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

make_healthy_repo() { # dir; prints physical repo path
  local repo
  repo="$(make_repo "$1")"
  mkdir -p "$repo/backend/.venv/bin"
  cat > "$repo/backend/.venv/bin/python" <<'EOF'
#!/usr/bin/env bash
if [ "$*" = "-m mnemora.serve --help" ]; then
  echo "usage: mnemora.serve [-h] [--host HOST] [--port PORT]"
  exit 0
fi
exit 1
EOF
  chmod +x "$repo/backend/.venv/bin/python"
  printf '%s\n' "$repo"
}

write_settings() { # home content
  mkdir -p "$1/.pi/agent"
  printf '%s\n' "$2" > "$1/.pi/agent/settings.json"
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
  if HOME="$home" INSTALL_TEST_LOG="$log" MNEMORA_URL="$url" PATH="$envdir:$SYSTEM_BIN" \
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
repo_doctor_ok="$(make_healthy_repo "$TEST_ROOT/repo_doctor_ok")"
home_doctor="$TEST_ROOT/home_doctor"
write_settings "$home_doctor" \
  "{\"packages\":[\"$repo_doctor_ok/integrations/pi-adapter\"],\"defaultModel\":\"sentinel-model\"}"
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

# 8. doctor FAIL when Pi is not registered / settings missing.
repo_pi_missing="$(make_healthy_repo "$TEST_ROOT/repo_pi_missing")"
home_pi_missing="$TEST_ROOT/home_pi_missing"
write_settings "$home_pi_missing" '{"packages":["/some/other-extension"],"defaultModel":"sentinel-model"}'
port="$(free_port)"
run_script "$repo_pi_missing" "$out" "$log" "$env_doctor" "$home_pi_missing" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 1 ] || {
  cat "$out" >&2
  fail "doctor with unregistered Pi exited $RUN_STATUS, expected 1"
}
grep -q '^FAIL pi:' "$out" || {
  cat "$out" >&2
  fail "doctor unregistered Pi did not report FAIL pi"
}
assert_contains "$out" "not registered" "doctor unregistered Pi says not registered"
assert_not_contains "$out" "sentinel-model" "doctor never prints other Pi settings"
ok "doctor reports FAIL and exits 1 when Pi is not registered"

home_pi_missing_file="$TEST_ROOT/home_pi_missing_file"
mkdir -p "$home_pi_missing_file"
run_script "$repo_pi_missing" "$out" "$log" "$env_doctor" "$home_pi_missing_file" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 1 ] || {
  cat "$out" >&2
  fail "doctor with missing settings exited $RUN_STATUS, expected 1"
}
grep -q '^FAIL pi:' "$out" || {
  cat "$out" >&2
  fail "doctor missing settings did not report FAIL pi"
}
assert_contains "$out" "not registered" "doctor missing settings says not registered"
ok "doctor reports FAIL and exits 1 when settings.json is missing"

# 9. doctor OK with object-form Pi registration resolved relative to settings dir.
home_pi_object="$TEST_ROOT/home_pi_object"
repo_pi_object="$(make_healthy_repo "$home_pi_object/repo")"
write_settings "$home_pi_object" \
  '{"packages":[{"source":"../../repo/integrations/pi-adapter","autoload":false}],"extensions":[]}'
port="$(free_port)"
run_script "$repo_pi_object" "$out" "$log" "$env_doctor" "$home_pi_object" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 0 ] || {
  cat "$out" >&2
  fail "doctor object-form registration exited $RUN_STATUS, expected 0"
}
assert_contains "$out" "OK   pi" "doctor accepts object-form Pi registration"
assert_not_contains "$out" "FAIL" "doctor object-form registration reports no FAIL"
ok "doctor accepts object-form Pi registration with a relative source path"

# 10. doctor FAIL when Pi registers a different clone/path.
repo_pi_other="$(make_healthy_repo "$TEST_ROOT/repo_pi_other")"
other_clone="$(make_repo "$TEST_ROOT/other_clone")"
home_pi_other="$TEST_ROOT/home_pi_other"
write_settings "$home_pi_other" "{\"packages\":[\"$other_clone/integrations/pi-adapter\"]}"
port="$(free_port)"
run_script "$repo_pi_other" "$out" "$log" "$env_doctor" "$home_pi_other" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 1 ] || {
  cat "$out" >&2
  fail "doctor different-clone registration exited $RUN_STATUS, expected 1"
}
grep -q '^FAIL pi:' "$out" || {
  cat "$out" >&2
  fail "doctor different-clone registration did not report FAIL pi"
}
assert_contains "$out" "does not match" "doctor different-clone registration names mismatch"
assert_contains "$out" "$other_clone/integrations/pi-adapter" "doctor mismatch names registered path"
assert_contains "$out" "$repo_pi_other/integrations/pi-adapter" "doctor mismatch names this repository adapter"
ok "doctor rejects a registration pointing at a different clone"

# 11. doctor FAIL with distinct invalid JSON message.
repo_pi_invalid="$(make_healthy_repo "$TEST_ROOT/repo_pi_invalid")"
home_pi_invalid="$TEST_ROOT/home_pi_invalid"
mkdir -p "$home_pi_invalid/.pi/agent"
printf '{"packages": [\n' > "$home_pi_invalid/.pi/agent/settings.json"
port="$(free_port)"
run_script "$repo_pi_invalid" "$out" "$log" "$env_doctor" "$home_pi_invalid" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 1 ] || {
  cat "$out" >&2
  fail "doctor invalid JSON exited $RUN_STATUS, expected 1"
}
assert_contains "$out" "FAIL pi: ~/.pi/agent/settings.json is not valid JSON" "doctor invalid JSON message"
assert_not_contains "$out" "not registered" "doctor invalid JSON is distinct from not registered"
ok "doctor reports invalid settings.json distinctly from not registered"

# 11b. doctor FAIL with a distinct unreadable-permissions message (root ignores modes).
if [ "$(id -u)" -eq 0 ]; then
  printf 'skip - doctor unreadable settings.json permissions (running as root)\n'
else
  repo_pi_unreadable="$(make_healthy_repo "$TEST_ROOT/repo_pi_unreadable")"
  home_pi_unreadable="$TEST_ROOT/home_pi_unreadable"
  write_settings "$home_pi_unreadable" \
    "{\"packages\":[\"$repo_pi_unreadable/integrations/pi-adapter\"],\"defaultModel\":\"sentinel-model\"}"
  chmod 000 "$home_pi_unreadable/.pi/agent/settings.json"
  port="$(free_port)"
  run_script "$repo_pi_unreadable" "$out" "$log" "$env_doctor" "$home_pi_unreadable" "http://127.0.0.1:$port" doctor
  chmod 600 "$home_pi_unreadable/.pi/agent/settings.json"
  [ "$RUN_STATUS" -eq 1 ] || {
    cat "$out" >&2
    fail "doctor unreadable settings exited $RUN_STATUS, expected 1"
  }
  assert_contains "$out" \
    "FAIL pi: $home_pi_unreadable/.pi/agent/settings.json is not readable (check file permissions)" \
    "doctor unreadable settings message"
  assert_not_contains "$out" "not valid JSON" "doctor unreadable settings is distinct from invalid JSON"
  assert_not_contains "$out" "not registered" "doctor unreadable settings is distinct from not registered"
  assert_not_contains "$out" "sentinel-model" "doctor never prints other Pi settings"
  ok "doctor reports unreadable settings.json distinctly from invalid JSON and not registered"
fi

# 12. doctor FAIL when the port is held by a non-Mnemora service.
start_fake_server other
other_service_port="$FAKE_PORT"
repo_port_other="$(make_healthy_repo "$TEST_ROOT/repo_port_other")"
home_port_other="$TEST_ROOT/home_port_other"
write_settings "$home_port_other" "{\"packages\":[\"$repo_port_other/integrations/pi-adapter\"]}"
run_script "$repo_port_other" "$out" "$log" "$env_doctor" "$home_port_other" "http://127.0.0.1:$other_service_port" doctor
[ "$RUN_STATUS" -eq 1 ] || {
  cat "$out" >&2
  fail "doctor non-Mnemora port exited $RUN_STATUS, expected 1"
}
grep -q '^FAIL port:' "$out" || {
  cat "$out" >&2
  fail "doctor non-Mnemora port did not report FAIL port"
}
assert_contains "$out" "not Mnemora" "doctor non-Mnemora port message"
ok "doctor reports FAIL and exits 1 when the port is held by a non-Mnemora service"

# 13. doctor OK when the port serves Mnemora /health.
start_fake_server mnemora
mnemora_port="$FAKE_PORT"
run_script "$repo_port_other" "$out" "$log" "$env_doctor" "$home_port_other" "http://127.0.0.1:$mnemora_port" doctor
[ "$RUN_STATUS" -eq 0 ] || {
  cat "$out" >&2
  fail "doctor Mnemora port exited $RUN_STATUS, expected 0"
}
assert_contains "$out" "OK   port" "doctor Mnemora port OK"
assert_contains "$out" "already serving Mnemora /health" "doctor Mnemora port message"
ok "doctor passes when the port serves Mnemora /health"

# 14. doctor FAIL when an adapter relative import is unresolved.
repo_import_missing="$(make_healthy_repo "$TEST_ROOT/repo_import_missing")"
printf "import { missing } from './missing';\nexport default function adapter(): void {\n  missing();\n}\n" \
  > "$repo_import_missing/integrations/pi-adapter/src/index.ts"
home_import_missing="$TEST_ROOT/home_import_missing"
write_settings "$home_import_missing" "{\"packages\":[\"$repo_import_missing/integrations/pi-adapter\"]}"
port="$(free_port)"
run_script "$repo_import_missing" "$out" "$log" "$env_doctor" "$home_import_missing" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 1 ] || {
  cat "$out" >&2
  fail "doctor unresolved import exited $RUN_STATUS, expected 1"
}
grep -q '^FAIL adapter:' "$out" || {
  cat "$out" >&2
  fail "doctor unresolved import did not report FAIL adapter"
}
assert_contains "$out" "unresolved imports" "doctor unresolved import message"
ok "doctor reports FAIL and exits 1 when an adapter relative import is unresolved"

# 15. doctor OK when adapter imports ./helper.js backed by helper.ts.
repo_import_js="$(make_healthy_repo "$TEST_ROOT/repo_import_js")"
printf "import { helper } from './helper.js';\nexport default function adapter(): void {\n  helper();\n}\n" \
  > "$repo_import_js/integrations/pi-adapter/src/index.ts"
home_import_js="$TEST_ROOT/home_import_js"
write_settings "$home_import_js" "{\"packages\":[\"$repo_import_js/integrations/pi-adapter\"]}"
port="$(free_port)"
run_script "$repo_import_js" "$out" "$log" "$env_doctor" "$home_import_js" "http://127.0.0.1:$port" doctor
[ "$RUN_STATUS" -eq 0 ] || {
  cat "$out" >&2
  fail "doctor .js->.ts import exited $RUN_STATUS, expected 0"
}
assert_contains "$out" "OK   adapter" "doctor .js->.ts import OK"
assert_not_contains "$out" "FAIL" "doctor .js->.ts import reports no FAIL"
ok "doctor resolves ESM-style .js imports to .ts sources"

# 16. doctor prints an explicit fallback note for non-loopback/non-http MNEMORA_URL.
repo_url_note="$(make_healthy_repo "$TEST_ROOT/repo_url_note")"
home_url_note="$TEST_ROOT/home_url_note"
write_settings "$home_url_note" "{\"packages\":[\"$repo_url_note/integrations/pi-adapter\"]}"
for bad_url in "http://example.invalid:9999" "https://127.0.0.1:9999"; do
  run_script "$repo_url_note" "$out" "$log" "$env_doctor" "$home_url_note" "$bad_url" doctor
  assert_contains "$out" "port check uses 127.0.0.1:8000 instead" "doctor fallback note for $bad_url"
done
ok "doctor prints an explicit loopback port fallback note"

: > "$log"
# 17. Declared engines.node below the running node version fails actionably.
repo_engines="$(make_repo "$TEST_ROOT/repo_engines" '{"node":">=99"}')"
run_script "$repo_engines" "$out" "$log" "$env_all" "$home_all" ""
[ "$RUN_STATUS" -eq 1 ] || fail "old node exited $RUN_STATUS, expected 1"
assert_contains "$out" "engines.node" "old node message names engines.node"
[ ! -s "$log" ] || fail "old node still executed installers"
ok "declared engines.node minimum is enforced"

printf 'all install tests passed\n'
