#!/bin/sh
# scripts/addon.sh against the fixture add-on in scripts/fixtures/addons-cli,
# in a scratch ROOT with host python3 and stub docker and make that log their
# argv. Runs addon.sh under /bin/bash when it exists (bash 3.2 on macOS).
#
#   sh scripts/test-addon-cli.sh
set -eu

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${REPO}/scripts/lib/testkit.sh"
BASH_UNDER_TEST=bash
[ -x /bin/bash ] && BASH_UNDER_TEST=/bin/bash

# The physical path: addon.sh resolves the data root through symlinks
# (/var -> /private/var on macOS), and the python3 guard below compares paths.
tmp="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$tmp"' EXIT
root="${tmp}/stack"
mkdir -p "${tmp}/bin" "${tmp}/out"
testkit_addon_stack "$root" scripts/sync-profiles.sh scripts/fixture-init.sh scripts/fixture-prepare.sh scripts/fixture-connect.sh
cp -R "${REPO}/addons" "${root}/addons"
# addon_cli.py reads one-shots from the docker-compose.yml beside scripts/.
cp "${REPO}/scripts/fixtures/addons-cli/docker-compose.yml" "${root}/docker-compose.yml"
cp "${REPO}/.env.example" "${root}/.env"
printf 'COMPOSE_PROJECT_NAME=fixtureproj\n' >> "${root}/.env"

# docker and make stubs: log argv, one call per line. DOCKER_FAIL=1 makes
# `docker compose run` exit 7. DOCKER_FAIL_UP=1 makes `compose up` print a
# quote, a backslash, a 10,000-character line and an ANSI escape, then exit 1.
# DOCKER_SLEEP_UP=1 makes `compose up` write its PID to SLEEP_PID and sleep.
# DOCKER_FAIL_PULL=1 makes `compose --progress json pull` exit 1.
# DOCKER_UP_DELAY=N makes `compose up` sleep N seconds first.
# DOCKER_FAIL_RUN=N makes `docker compose run` exit N after printing a line.
# DOCKER_FAIL_ONESHOT=1 makes `compose up --no-deps --exit-code-from` exit 1.
# `ps -q` prints a container id when STUB_PG_RUNNING=1 (postgres-db running).
# `compose build` prints a line on stdout; DOCKER_FAIL_BUILD=1 makes it print
# "failed to solve: boom" on stderr and exit 1.
# `compose ps -a --format json` prints the file PS_ANSWER names, if any.
# `compose logs` prints one line naming the service.
# `compose config --services` prints the file CONFIG_SERVICES names, if any.
# STUB_LS_DIR=DIR makes `compose up` log `ls: ` and the names in DIR.
# DOCKER_FAIL_BOOTSTRAP=1 makes `compose run ... hermes-api-bootstrap` exit 1.
# `compose --profile * config --format json` prints scripts/fixtures/compose-config.json;
# DOCKER_FAIL_CONFIG=1 makes it exit 1. `manifest inspect --verbose` prints
# scripts/fixtures/manifest-inspect-verbose.json. `version --format` prints STUB_PLATFORM
# (default linux/arm64). With STUB_ENV_LOG set, each call also appends one line there:
# its argv, then COMPOSE_PROJECT_NAME and COMPOSE_PROFILES as the stub sees them.
cat > "${tmp}/bin/docker" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "${STUB_LOG}"
[ -n "${STUB_ENV_LOG:-}" ] && printf '%s | COMPOSE_PROJECT_NAME=%s COMPOSE_PROFILES=%s\n' "$*" "${COMPOSE_PROJECT_NAME-<unset>}" "${COMPOSE_PROFILES-<unset>}" >> "${STUB_ENV_LOG}"
if [ "$1 $2 $3 $4" = "compose up --no-deps --exit-code-from" ] && [ "${DOCKER_FAIL_ONESHOT:-0}" = 1 ]; then
  echo "seed failed: no such table"
  exit 1
fi
if [ "$1 $2 $3 $4 $5 $6" = "compose --profile * config --format json" ]; then
  [ "${DOCKER_FAIL_CONFIG:-0}" = 1 ] && { echo "config failed" >&2; exit 1; }
  cat "${COMPOSE_CONFIG_FILE:-${FIXTURES}/compose-config.json}"
  exit 0
fi
if [ "$1 $2 $3" = "manifest inspect --verbose" ]; then
  cat "${FIXTURES}/manifest-inspect-verbose.json"
  exit 0
fi
if [ "$1" = version ]; then
  echo "${STUB_PLATFORM:-linux/arm64}"
  exit 0
fi
if [ "$1 $2 $3" = "run --rm --user" ]; then
  [ "${DOCKER_FAIL_ROOT:-0}" = 1 ] && exit 1
  if [ -n "${STUB_ROOT_EMPTIES:-}" ]; then
    chmod -R u+rwx "$STUB_ROOT_EMPTIES"
    find "$STUB_ROOT_EMPTIES" -mindepth 1 -delete
  fi
  exit 0
fi
if [ "$1 $2" = "ps -q" ]; then
  [ "${STUB_PG_RUNNING:-0}" = 1 ] && echo 0123456789ab
  exit 0
fi
if [ "$1 $2 $3 $4" = "compose ps -a --format" ]; then
  [ -n "${PS_ANSWER:-}" ] && cat "$PS_ANSWER"
  exit 0
fi
if [ "$1 $2 $3" = "compose config --services" ]; then
  [ -n "${CONFIG_SERVICES:-}" ] && cat "$CONFIG_SERVICES"
  exit 0
fi
if [ "${DOCKER_FAIL_BOOTSTRAP:-0}" = 1 ] && [ "$1 $2" = "compose run" ]; then
  case "$*" in *hermes-api-bootstrap*) echo "bootstrap failed"; exit 1 ;; esac
fi
if [ "$1 $2" = "compose build" ]; then
  echo "build progress on stdout"
  if [ "${DOCKER_FAIL_BUILD:-0}" = 1 ]; then
    echo "failed to solve: boom" >&2
    exit 1
  fi
  exit 0
fi
if [ "$1 $2" = "compose logs" ]; then
  eval "last=\${$#}"
  echo "log line from $last"
  exit 0
fi
if [ "$1 $2" = "compose up" ]; then
  [ -n "${STUB_LS_DIR:-}" ] && echo "ls: $(ls "$STUB_LS_DIR" | tr '\n' ' ')" >> "${STUB_LOG}"
  [ -n "${DOCKER_UP_DELAY:-}" ] && sleep "$DOCKER_UP_DELAY"
  if [ "${DOCKER_SLEEP_UP:-0}" = 1 ]; then
    echo $$ > "${SLEEP_PID}"
    exec sleep 30
  fi
  if [ "${DOCKER_FAIL_UP:-0}" = 1 ] && [ "$3" = "-d" ]; then
    printf '%s\n' 'boom "quoted" \ back'
    printf '%010000d\n' 0
    printf 'colour \033[31mred\033[0m\tend\n'
    exit 1
  fi
fi
if [ "$1 $2 $3 $4" = "compose --progress json pull" ]; then
  if [ "${DOCKER_FAIL_PULL:-0}" = 1 ]; then
    echo '{"id":"Image example/x:1","status":"Error","text":"pull access denied"}' >&2
    exit 1
  fi
  echo '{"id":"Image example/x:1","status":"Working","text":"Pulling"}' >&2
  echo '{"id":"Image example/x:1","status":"Done","text":"Pulled"}' >&2
fi
if [ -n "${DOCKER_FAIL_RUN:-}" ] && [ "$1 $2" = "compose run" ]; then
  echo "init container failing"
  exit "$DOCKER_FAIL_RUN"
fi
if [ "${DOCKER_FAIL:-0}" = 1 ] && [ "$1 $2" = "compose run" ]; then
  echo "container output before failing"
  exit 7
fi
[ "$1 $2" = "compose run" ] && echo "container says hello"
exit 0
EOF
# uname stub: STUB_UNAME picks the answer (default Darwin, so a Linux CI user
# id other than 1000 doesn't trip the HERMES_UID check).
cat > "${tmp}/bin/uname" <<'UNAME_EOF'
#!/bin/sh
echo "${STUB_UNAME:-Darwin}"
UNAME_EOF
cat > "${tmp}/bin/make" <<'EOF'
#!/bin/sh
printf 'make %s\n' "$*" >> "${STUB_LOG}"
exit 0
EOF
chmod +x "${tmp}/bin/docker" "${tmp}/bin/make" "${tmp}/bin/uname"
# scripts/vault.sh stub: logs its argv; VAULT_FAIL=1 makes it exit 1. The real
# one lives in the repo and is never run here.
cat > "${root}/scripts/vault.sh" <<'VAULT_EOF'
#!/bin/sh
printf 'vault.sh %s\n' "$*" >> "${STUB_LOG}"
[ "${VAULT_FAIL:-0}" = 1 ] && { echo "reload-plugins failed"; exit 1; }
exit 0
VAULT_EOF
chmod +x "${root}/scripts/vault.sh"
# scripts/db.sh stub: logs its argv; DB_SH_FAIL=1 makes it exit 1.
cat > "${root}/scripts/db.sh" <<'DB_EOF'
#!/bin/sh
printf 'db.sh %s\n' "$*" >> "${STUB_LOG}"
[ "${DB_SH_FAIL:-0}" = 1 ] && { echo "[db] ERROR: drop failed"; exit 1; }
exit 0
DB_EOF
chmod +x "${root}/scripts/db.sh"

# Guard: addon_cli.py runs in the Hermes container in production, which mounts
# only the repo, the data root and ADDONS_DIR (${tmp}/dataroot is the data root
# of the ASSISTANT_DATA_ROOT case). A python3 shim fails any
# addon_cli.py call that has an argument naming an existing path elsewhere (a
# host temp file, say). TMPDIR is outside the scratch root for the same reason.
real_python3="$(command -v python3)"
cat > "${tmp}/bin/python3" <<GUARD_EOF
#!/bin/sh
case "\$*" in
  *addon_cli.py*)
    skip=0
    for a in "\$@"; do
      if [ "\$skip" = 1 ]; then skip=0; continue; fi
      case "\$a" in
        --addons-dir | --data-root) skip=1; continue ;;
        "${root}" | "${root}"/* | "${REPO}"/* | "${tmp}/dataroot"/*) continue ;;
        /*) ;;
        *) continue ;;
      esac
      if [ -e "\$a" ]; then echo "error: host path passed to addon_cli.py: \$a" >&2; exit 99; fi
    done
    ;;
esac
exec "${real_python3}" "\$@"
GUARD_EOF
chmod +x "${tmp}/bin/python3"
mkdir -p "${tmp}/hosttmp"
export TMPDIR="${tmp}/hosttmp"
export PATH="${tmp}/bin:${PATH}"
export STACK_PYTHON=host
export FIXTURES="${REPO}/scripts/fixtures"
export ADDONS_DIR="${REPO}/scripts/fixtures/addons-cli"
export STUB_LOG="${tmp}/stub.log"
: > "$STUB_LOG"
unset ASSISTANT_DATA_ROOT COMPOSE_PROJECT_NAME 2>/dev/null || true

n=0

# addon [args...] < stdin: runs addon.sh, output to out/N, exit code to $rc.
addon() {
  n=$((n + 1))
  out="${tmp}/out/${n}"
  rc=0
  "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" "$@" > "$out" 2>&1 || rc=$?
}
# addon_in JSON [args...]: addon with JSON on stdin. A pipe would run addon in
# a subshell and lose $rc.
addon_in() {
  printf '%s' "$1" > "${tmp}/stdin"
  shift
  addon "$@" < "${tmp}/stdin"
}
# addon_json [args...]: addon with stdout alone in $out and stderr in $err.
addon_json() {
  n=$((n + 1))
  out="${tmp}/out/${n}"
  err="${tmp}/out/${n}.err"
  rc=0
  "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" "$@" < /dev/null > "$out" 2> "$err" || rc=$?
}
# json_ok FILE PHASE [EXPR]: every line of FILE is a JSON object, the last
# line's phase is PHASE, and the Python expression EXPR holds over `lines`
# (the parsed objects), `last` and `steps` ((step, status) of setup lines).
json_ok() {
  python3 -c 'import json, os, sys
lines = [json.loads(l) for l in open(sys.argv[1]).read().splitlines()]
assert lines and all(isinstance(l, dict) for l in lines)
last = lines[-1]
steps = [(l["step"], l["status"]) for l in lines if l["phase"] == "setup"]
assert last["phase"] == sys.argv[2]
sys.exit(0 if eval(sys.argv[3]) else 1)' "$1" "$2" "${3:-True}" 2> /dev/null
}
# check NAME EXPR-STATUS: ok or FAIL with the output file shown.
check() {
  if [ "$2" = 0 ]; then ok "$1"; else bad "$1"; sed 's/^/    /' "$out"; fi
}
expect_rc() {
  if [ "$rc" = "$2" ]; then ok "$1"; else bad "$1: exit ${rc}, want $2"; sed 's/^/    /' "$out"; fi
}
envval() { grep -E "^$1=" "${root}/.env" | tail -1 | cut -d= -f2- || true; }
logged() { grep -qF -- "$1" "$STUB_LOG"; }
# built_before CALL SERVICE: the stub log line right before the first line starting
# with CALL is `compose build --quiet` naming SERVICE first.
built_before() {
  python3 -c 'import sys
log = open(sys.argv[1]).read().splitlines()
at = [i for i, l in enumerate(log) if l.startswith(sys.argv[2])]
sys.exit(0 if at and at[0] > 0 and log[at[0] - 1].startswith("compose build --quiet " + sys.argv[3]) else 1)' "$STUB_LOG" "$1" "$2"
}
# reloaded: the log holds the forced bootstraps in order, then reload-plugins,
# and no make or recreate.
reloaded() {
  python3 -c 'import sys
log = open(sys.argv[1]).read().splitlines()
want = ["compose run --rm -e HERMES_BOOTSTRAP_FORCE=1 hermes-api-bootstrap",
        "compose run --rm --no-deps -e HERMES_BOOTSTRAP_FORCE=1 hermes-browser-bootstrap",
        "vault.sh reload-plugins"]
at = [log.index(w) if w in log else -1 for w in want]
sys.exit(0 if -1 not in at and at == sorted(at)
         and not any(l.startswith("make") or "--force-recreate" in l for l in log) else 1)' "$STUB_LOG"
}

if [ ! -f "${root}/scripts/addon.sh" ]; then
  echo "FAIL: scripts/addon.sh: not found"
  exit 1
fi

# env_flags_json and truthy read bool words in any case, ends trimmed, under
# the bash in use.
mkdir -p "${tmp}/flags"
printf 'A_ENABLED=TRUE\nB_ENABLED="Off"\nC_ENABLED=yes\nD_ENABLED=\nE_URL=http://x\nA_ENABLED=0\nF=On\nG_ENABLED=" on "\n' \
  > "${tmp}/flags/.env"
# shellcheck disable=SC2016 # the script runs under $BASH_UNDER_TEST
got="$(cd "${tmp}/flags" && "$BASH_UNDER_TEST" -c 'set -euo pipefail
eval "$(sed -n -e "/^bool_word() /,/^}$/p" -e "/^truthy() /,/^}$/p" -e "/^env_flags_json() /,/^}$/p" "$1")"
command -v env_flags_json >/dev/null && command -v truthy >/dev/null || exit 3
printf "%s " "$(env_flags_json)"
for v in ON True 1 yes " 1 " off FALSE 0 "" maybe " no "; do truthy "$v" && printf 1 || printf 0; done' _ "${root}/scripts/addon.sh" 2>&1)" || true
want='{"A_ENABLED":"1","B_ENABLED":"0","C_ENABLED":"1","D_ENABLED":"0","F":"1","G_ENABLED":"1"} 11111000000'
if [ "$got" = "$want" ]; then
  ok "bool words in any case, padded or not, map to flags, first .env line wins"
else
  bad "bool words in any case map to flags: got '${got}', want '${want}'"
fi

addon_in '{"interval": 600}' configure fixture
expect_rc "configure top-level settings" 0
if [ -f "${root}/data/addons/fixture/config/settings.env" ] && [ ! -e "${root}/data/addons/fixture/settings.env" ]; then
  ok "settings.env is written under config/"
else
  bad "settings.env is written under config/"
fi

# usage_err ARGS...: addon.sh with stderr alone in err, exit code in $rc.
usage_err() {
  rc=0
  "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" "$@" < /dev/null > /dev/null 2> "${tmp}/err" || rc=$?
}
for args in "configure fixture --bogus" "list" "run fixture" "disable fixture --nope" "enable"; do
  # shellcheck disable=SC2086
  usage_err $args
  first="$(head -n 1 "${tmp}/err")"
  case "$first" in
    "error: usage: "*) ok "usage error for '${args}' starts with error: usage:" ;;
    *) bad "usage error for '${args}' starts with error: usage:: got '${first}'" ;;
  esac
  if [ "$rc" = 2 ]; then ok "usage error for '${args}' exits 2"; else bad "usage error for '${args}' exits 2: got ${rc}"; fi
done

addon_in '{"host":"h","password":"s3cr3t-value"}' configure fixture --instance work
expect_rc "configure an instance" 0
if [ -f "${root}/data/addons/fixture/instances/work.json" ]; then ok "instance file written"; else bad "instance file written"; fi

addon_in '{"host":"h2"}' configure fixture --instance other
addon configure fixture --instance other --remove < /dev/null
expect_rc "remove an instance" 0
if [ ! -e "${root}/data/addons/fixture/instances/other.json" ]; then ok "removed instance file is gone"; else bad "removed instance file is gone"; fi

addon enable fixture
expect_rc "enable with a missing setting exits 3" 3
if grep -q token "$out"; then ok "enable names the missing setting"; else bad "enable names the missing setting"; sed 's/^/    /' "$out"; fi
if [ "$(envval FIXTURE_ADDON_ENABLED)" != 1 ]; then ok "failed enable leaves the flag off"; else bad "failed enable leaves the flag off"; fi

addon_in '{"token":"tok3n-value"}' configure fixture
expect_rc "configure the missing secret" 0

: > "$STUB_LOG"
addon enable fixture
expect_rc "enable once settings are complete" 0
if [ "$(envval FIXTURE_ADDON_ENABLED)" = 1 ]; then ok "enable sets the flag"; else bad "enable sets the flag"; fi
if logged "compose up -d --wait fixture-worker"; then ok "enable starts the service"; else bad "enable starts the service"; cat "$STUB_LOG"; fi
if logged "compose run --rm --no-deps -T fixture-worker fixture-seed-init --json"; then ok "the first enable runs the init hook"; else bad "the first enable runs the init hook"; cat "$STUB_LOG"; fi
if [ "$(mode_of "${root}/data/addons/fixture/state.json")" = 600 ] \
  && python3 -c 'import json,sys; i=json.load(open(sys.argv[1]))["init"]; sys.exit(0 if i["version"]=="1.0.0" and i["at"].endswith("Z") else 1)' "${root}/data/addons/fixture/state.json"; then
  ok "enable records init in state.json"
else
  bad "enable records init in state.json"
fi
if logged "compose up -d --wait fixture-worker fixture-extra"; then bad "gated service stays off while its gate is 0"; else ok "gated service stays off while its gate is 0"; fi
if reloaded; then ok "enable reloads hermes with the bootstraps and reload-plugins"; else bad "enable reloads hermes with the bootstraps and reload-plugins"; cat "$STUB_LOG"; fi

addon_in '{"extra": true}' configure fixture
expect_rc "configure a gate setting" 0
if [ "$(envval FIXTURE_EXTRA_ENABLED)" = 1 ]; then ok "gate flag written to .env"; else bad "gate flag written to .env"; fi
: > "$STUB_LOG"
addon enable fixture
if logged "fixture-seed-init"; then bad "a second enable does not run init again"; else ok "a second enable does not run init again"; fi
if logged "compose up -d --wait fixture-worker fixture-extra"; then ok "enable starts gated service when its gate is 1"; else bad "enable starts gated service when its gate is 1"; cat "$STUB_LOG"; fi

addon list --json
expect_rc "list --json" 0
if python3 -m json.tool "$out" > /dev/null; then ok "list output is JSON"; else bad "list output is JSON"; sed 's/^/    /' "$out"; fi
if python3 -c 'import json,sys; a=json.load(open(sys.argv[1])); f=[x for x in a if x["shortId"]=="fixture"][0]; sys.exit(0 if f["enabled"] and f["instances"]["work"]["password"]=={"set": True} else 1)' "$out"; then
  ok "list shows the fixture enabled with its instance"
else
  bad "list shows the fixture enabled with its instance"
fi
if python3 -c 'import json,sys; a=json.load(open(sys.argv[1])); f=[x for x in a if x["shortId"]=="fixture"][0]; m=json.load(open(sys.argv[2])); sys.exit(0 if f["schema"]=={"settings": m["settings"], "instances": m["instances"]} else 1)' "$out" "${ADDONS_DIR}/fixture/addon.json"; then
  ok "list carries the fixture's settings schema"
else
  bad "list carries the fixture's settings schema"
fi

# Per-service figures: stdout is the catalog alone; warnings go to stderr.
svc_expr='f=[x for x in json.load(open(sys.argv[1])) if x["shortId"]=="fixture"][0]; s={v["key"]: v for v in f["services"]}; '
addon_json list --json
expect_rc "list --json with services" 0
if python3 -c "import json,sys; ${svc_expr}sys.exit(0 if s['worker']['image']=='busybox:1.36' and s['worker']['memory']=={'reservation':268435456,'limit':1073741824} and s['extra']['memory']=={'reservation':None,'limit':536870912} and s['seed']['oneshot'] is True and s['seed']['memory']=={'reservation':None,'limit':None} and all('downloadSize' not in v for v in s.values()) else 1)" "$out"; then
  ok "list carries each service's image and memory, no downloadSize without --sizes"
else
  bad "list carries each service's image and memory, no downloadSize without --sizes"; cat "$out"
fi
if logged "manifest inspect"; then bad "list without --sizes does not inspect manifests"; else ok "list without --sizes does not inspect manifests"; fi
: > "$STUB_LOG"
addon_json list --json --sizes
expect_rc "list --json --sizes" 0
if python3 -c "import json,sys; ${svc_expr}sys.exit(0 if all(v['downloadSize']==1896265 for v in s.values()) else 1)" "$out"; then
  ok "list --sizes adds downloadSize for the server's platform"
else
  bad "list --sizes adds downloadSize for the server's platform"; cat "$out" "$err"
fi
if [ "$(grep -c '^manifest inspect --verbose busybox:1.36$' "$STUB_LOG")" = 1 ]; then ok "list --sizes inspects each distinct image once"; else bad "list --sizes inspects each distinct image once"; cat "$STUB_LOG"; fi
if [ -n "$(find "${root}/data/addons" -maxdepth 1 -name '.sizes.*')" ]; then bad "list --sizes removes its scratch directory"; else ok "list --sizes removes its scratch directory"; fi
STUB_PLATFORM=linux/mips64 addon_json list --json --sizes
expect_rc "list --sizes on a platform the manifest lacks" 0
if python3 -c "import json,sys; ${svc_expr}sys.exit(0 if all('downloadSize' not in v for v in s.values()) else 1)" "$out"; then
  ok "list --sizes leaves downloadSize out when the platform is not found"
else
  bad "list --sizes leaves downloadSize out when the platform is not found"
fi
export DOCKER_FAIL_CONFIG=1; addon_json list --json; unset DOCKER_FAIL_CONFIG
expect_rc "list --json with compose config failing" 0
if python3 -c "import json,sys; ${svc_expr}sys.exit(0 if s['worker']['image'] is None and s['worker']['memory']=={'reservation':None,'limit':None} else 1)" "$out" && [ "$(grep -c '^warning:' "$err")" = 1 ]; then
  ok "list still prints the catalog with one warning when compose config fails"
else
  bad "list still prints the catalog with one warning when compose config fails"; cat "$out" "$err"
fi

: > "$STUB_LOG"
addon run fixture sync --instance work
expect_rc "run an instance command" 0
if logged "compose run --rm --no-deps -T fixture-worker fixture-sync --once --account work"; then ok "run passes argv and --account"; else bad "run passes argv and --account"; cat "$STUB_LOG"; fi
if grep -q "container says hello" "$out"; then ok "run prints the container's output"; else bad "run prints the container's output"; fi
addon run fixture status
if logged "compose run --rm --no-deps -T fixture-worker fixture-status two words"; then ok "run without instance appends no --account"; else bad "run without instance appends no --account"; fi
addon run fixture sync
expect_rc "instance command without --instance exits 2" 2
addon run fixture sync --instance nobody
expect_rc "unknown instance exits 2" 2
addon run fixture nope
expect_rc "unknown command exits 2" 2
DOCKER_FAIL=1 addon run fixture status
unset DOCKER_FAIL
expect_rc "failing container exits 4" 4

addon enable nosuch
expect_rc "unknown short id exits 2" 2

addon_in '{' configure fixture
expect_rc "invalid JSON exits 2" 2
addon_in '{"bogus": 1}' configure fixture
expect_rc "unknown setting exits 2" 2
addon_in '{"interval": "s3cr3t-value"}' configure fixture
expect_rc "wrong type exits 2" 2
if grep -q interval "$out"; then ok "type error names the setting"; else bad "type error names the setting"; fi

: > "$STUB_LOG"
addon disable fixture
expect_rc "disable" 0
if [ "$(envval FIXTURE_ADDON_ENABLED)" = 0 ] && [ "$(envval FIXTURE_EXTRA_ENABLED)" = 0 ]; then
  ok "disable sets the flag and gate flags to 0"
else
  bad "disable sets the flag and gate flags to 0"
fi
if logged "compose stop fixture-worker fixture-extra"; then ok "disable stops every service"; else bad "disable stops every service"; cat "$STUB_LOG"; fi
if reloaded; then ok "disable reloads hermes with the bootstraps and reload-plugins"; else bad "disable reloads hermes with the bootstraps and reload-plugins"; cat "$STUB_LOG"; fi
if [ -f "${root}/data/addons/fixture/secrets/token" ]; then ok "disable keeps the data"; else bad "disable keeps the data"; fi
if logged "volume rm"; then bad "disable without --purge removes no volume"; else ok "disable without --purge removes no volume"; fi

# configure while disabled stores a gate setting but leaves .env alone.
addon_in '{"extra": true}' configure fixture
expect_rc "configure a gate setting while disabled" 0
if [ "$(envval FIXTURE_EXTRA_ENABLED)" = 0 ] && [ "$(envval FIXTURE_ADDON_ENABLED)" = 0 ]; then
  ok "configure while disabled leaves the gate flags in .env"
else
  bad "configure while disabled leaves the gate flags in .env: extra=$(envval FIXTURE_EXTRA_ENABLED)"
fi

# Enabling again restores the gate from the stored setting.
: > "$STUB_LOG"
addon enable fixture
if [ "$(envval FIXTURE_EXTRA_ENABLED)" = 1 ] && logged "fixture-extra"; then
  ok "enable restores a gate from its stored setting"
else
  bad "enable restores a gate from its stored setting"
fi

# A gate flag set by hand in .env with its setting never stored (v0.3.12's
# ACTUAL_LOCAL_ENABLED): disable stores the setting as true, so enable
# restores the flag.
settings_env="${root}/data/addons/fixture/config/settings.env"
unstore_extra() {
  grep -v '^ADDON_FIXTURE_EXTRA=' "$settings_env" > "${settings_env}.new" || true
  mv "${settings_env}.new" "$settings_env"
}
unstore_extra
addon disable fixture
expect_rc "disable with a hand-set gate flag" 0
if grep -qx 'ADDON_FIXTURE_EXTRA=1' "$settings_env" && [ "$(envval FIXTURE_EXTRA_ENABLED)" = 0 ]; then
  ok "disable stores a hand-set gate's setting as true, then zeroes the flag"
else
  bad "disable stores a hand-set gate's setting as true, then zeroes the flag: $(cat "$settings_env")"
fi
addon enable fixture
if [ "$(envval FIXTURE_EXTRA_ENABLED)" = 1 ]; then
  ok "enable restores a hand-set gate after disable"
else
  bad "enable restores a hand-set gate after disable"
fi
# Off by hand and not stored: disable stores nothing, enable leaves it off.
unstore_extra
python3 - "${root}/.env" <<'PY2'
import sys
p = sys.argv[1]
lines = open(p).read().splitlines()
open(p, "w").write("\n".join("FIXTURE_EXTRA_ENABLED=0" if l.startswith("FIXTURE_EXTRA_ENABLED=") else l for l in lines) + "\n")
PY2
addon disable fixture
if grep -q '^ADDON_FIXTURE_EXTRA=' "$settings_env"; then
  bad "disable stores nothing for a gate flag that is off"
else
  ok "disable stores nothing for a gate flag that is off"
fi
addon enable fixture
if [ "$(envval FIXTURE_EXTRA_ENABLED)" = 0 ]; then ok "enable leaves an unstored, off gate off"; else bad "enable leaves an unstored, off gate off"; fi
# Back to the state the tests below expect: extra stored and on.
addon_in '{"extra": true}' configure fixture
addon enable fixture
if [ "$(envval FIXTURE_EXTRA_ENABLED)" = 1 ]; then ok "extra back on"; else bad "extra back on"; fi

# --json output, the lock and rollback. The fixture is enabled here.
ENABLE_STEPS='[("flags","running"),("flags","done"),("start","running"),("start","done"),("start","running"),("start","done"),("reload","running"),("reload","done")]'
: > "$STUB_LOG"
addon_json disable fixture --json
expect_rc "disable --json" 0
r=0; json_ok "$out" "done" 'steps == [("flags","running"),("flags","done"),("stop","running"),("stop","done"),("reload","running"),("reload","done")] and last == {"phase":"done","id":"fixture","action":"disable","restart":[],"mcp":[]}' || r=1
check "disable --json prints flags, stop and reload, then done" "$r"

: > "$STUB_LOG"
addon_json enable --json fixture
expect_rc "enable --json" 0
r=0; json_ok "$out" "done" "steps == ${ENABLE_STEPS} and last == {'phase':'done','id':'fixture','action':'enable','restart':[],'mcp':[]}" || r=1
check "enable --json prints flags, start and reload, then done" "$r"
r=0; json_ok "$out" "done" '[l["service"] for l in lines if l["phase"] == "pull" and l.get("status") == "done"] == ["fixture-worker", "fixture-extra", "fixture-seed"]' || r=1
check "enable --json prints a pull done line per service it starts" "$r"
if [ "$(grep -n 'pull' "$STUB_LOG" | head -1 | cut -d: -f1)" = 1 ] && logged "compose --progress json pull --policy missing --ignore-buildable fixture-worker"; then
  ok "enable --json pulls missing images before anything else"
else
  bad "enable --json pulls missing images before anything else"; cat "$STUB_LOG"
fi

# One-shots run before the wait and are left out of it.
addon disable fixture
: > "$STUB_LOG"
addon_json enable fixture --json
n_seed="$(grep -n 'compose up --no-deps --exit-code-from fixture-seed fixture-seed' "$STUB_LOG" | head -1 | cut -d: -f1)"
n_wait="$(grep -n 'compose up -d --wait fixture-worker' "$STUB_LOG" | head -1 | cut -d: -f1)"
if [ -n "$n_seed" ] && [ -n "$n_wait" ] && [ "$n_seed" -lt "$n_wait" ] && ! grep -F 'up -d --wait' "$STUB_LOG" | grep -qF fixture-seed; then
  ok "enable runs the one-shot before the wait and leaves it out of it"
else
  bad "enable runs the one-shot before the wait and leaves it out of it"; cat "$STUB_LOG"
fi
r=0; json_ok "$out" "done" '[(l["step"], l.get("target")) for l in lines if l["phase"] == "setup" and l["step"] == "start" and l["status"] == "running"] == [("start", "fixture-seed"), ("start", None)]' || r=1
check "the one-shot start step names its service" "$r"

# Services built from this repo are rebuilt before each start, run and hook,
# so a checkout never runs an image older than its source.
if built_before "compose up --no-deps --exit-code-from fixture-seed fixture-seed" fixture-seed; then ok "enable builds the one-shot before running it"; else bad "enable builds the one-shot before running it"; cat "$STUB_LOG"; fi
if built_before "compose up -d --wait fixture-worker" fixture-worker; then ok "enable builds the services before starting them"; else bad "enable builds the services before starting them"; cat "$STUB_LOG"; fi
if grep -q "build progress" "$out"; then bad "build output stays out of enable --json stdout"; else ok "build output stays out of enable --json stdout"; fi
: > "$STUB_LOG"
addon_json run fixture sync --instance work
expect_rc "run with a build first" 0
if built_before "compose run --rm --no-deps -T fixture-worker fixture-sync" fixture-worker; then ok "run builds the service first"; else bad "run builds the service first"; cat "$STUB_LOG"; fi
if grep -q "build progress" "$out" "$err"; then bad "a build that passes prints nothing"; cat "$out" "$err"; else ok "a build that passes prints nothing"; fi
: > "$STUB_LOG"
DOCKER_FAIL_BUILD=1 addon_json run fixture status
unset DOCKER_FAIL_BUILD
expect_rc "a failed build stops run with exit 4" 4
if logged "fixture-status"; then bad "run doesn't start a container after a failed build"; else ok "run doesn't start a container after a failed build"; fi
if grep -q "failed to solve: boom" "$err" && ! grep -q "failed to solve" "$out"; then ok "run shows the build error on stderr"; else bad "run shows the build error on stderr"; cat "$out" "$err"; fi
addon disable fixture
: > "$STUB_LOG"
DOCKER_FAIL_BUILD=1 addon_json enable fixture --json
unset DOCKER_FAIL_BUILD
expect_rc "a failed build fails enable" 1
r=0; json_ok "$out" "error" 'last["error"] == "compose_failed" and last["step"] == "start" and "build" in last["message"] and last.get("rolledBack") is True and any("failed to solve: boom" in t for t in last.get("logTail", []))' || r=1
check "a failed build is compose_failed at start, rolled back, with the build error" "$r"
if logged "compose up"; then bad "enable starts nothing after a failed build"; cat "$STUB_LOG"; else ok "enable starts nothing after a failed build"; fi
addon_json enable fixture --json
expect_rc "enable again once the build passes" 0

# A one-shot that exits non-zero stops enable before the wait.
addon disable fixture
cp "${root}/.env" "${tmp}/env.before"
: > "$STUB_LOG"
DOCKER_FAIL_ONESHOT=1 addon_json enable fixture --json
unset DOCKER_FAIL_ONESHOT
expect_rc "enable --json with a failing one-shot exits 1" 1
r=0; json_ok "$out" error 'last["error"] == "compose_failed" and last["step"] == "start" and last["target"] == "fixture-seed" and last.get("rolledBack") is True and "seed failed: no such table" in last["logTail"]' || r=1
check "a failing one-shot is compose_failed at step start with its target" "$r"
if ! logged "up -d --wait"; then ok "a failing one-shot never reaches the wait"; else bad "a failing one-shot never reaches the wait"; cat "$STUB_LOG"; fi
if cmp -s "${root}/.env" "${tmp}/env.before"; then ok "a failing one-shot rolls back .env"; else bad "a failing one-shot rolls back .env"; fi

# The wait fails; ps shows which container exited (n8n-import blamed on n8n).
cat > "${tmp}/ps-array.json" <<'PSEOF'
[{"Service":"fixture-worker","State":"created","ExitCode":0},{"Service":"fixture-seed","State":"exited","ExitCode":1}]
PSEOF
: > "$STUB_LOG"
PS_ANSWER="${tmp}/ps-array.json" DOCKER_FAIL_UP=1 addon_json enable fixture --json
unset PS_ANSWER DOCKER_FAIL_UP
expect_rc "enable --json with the wait failing exits 1" 1
r=0; json_ok "$out" error 'last["error"] == "compose_failed" and last["step"] == "start" and last["target"] == "fixture-seed" and last["logTail"] == ["log line from fixture-seed"]' || r=1
check "a failed wait reports the exited container and its logs" "$r"
if logged "compose logs --no-color --tail 20 fixture-seed" && logged "compose ps -a --format json"; then ok "a failed wait asks ps and logs"; else bad "a failed wait asks ps and logs"; cat "$STUB_LOG"; fi

# The init hook: --reinit, a failing hook, a script hook and error names.
STATE="${root}/data/addons/fixture/state.json"
addon disable fixture
: > "$STUB_LOG"
addon_json enable fixture --reinit --json
expect_rc "enable --reinit --json" 0
if logged "compose run --rm --no-deps -T fixture-worker fixture-seed-init --json"; then ok "--reinit runs init again"; else bad "--reinit runs init again"; cat "$STUB_LOG"; fi
if built_before "compose run --rm --no-deps -T fixture-worker fixture-seed-init" fixture-worker; then ok "a service hook is built before it runs"; else bad "a service hook is built before it runs"; cat "$STUB_LOG"; fi
r=0; json_ok "$out" "done" 'steps == [("flags","running"),("flags","done"),("start","running"),("start","done"),("start","running"),("start","done"),("init","running"),("init","done"),("reload","running"),("reload","done")]' || r=1
check "init is a step between start and reload" "$r"
addon_json enable fixture --json
if [ "$(grep -c fixture-seed-init "$STUB_LOG")" = 1 ]; then ok "enable without --reinit skips a recorded init"; else bad "enable without --reinit skips a recorded init"; cat "$STUB_LOG"; fi
r=0; json_ok "$out" "done" '("init","running") not in steps' || r=1
check "a skipped init prints no init step" "$r"

addon disable fixture
cp "$STATE" "${tmp}/state.before"
DOCKER_FAIL_RUN=5 addon_json enable fixture --reinit --json
unset DOCKER_FAIL_RUN
expect_rc "--reinit with a failing hook exits 4" 4
if cmp -s "$STATE" "${tmp}/state.before"; then ok "a failed --reinit keeps the recorded init"; else bad "a failed --reinit keeps the recorded init"; fi
rm -f "$STATE"
cp "${root}/.env" "${tmp}/env.before"
: > "$STUB_LOG"
DOCKER_FAIL_RUN=5 addon_json enable fixture --json
unset DOCKER_FAIL_RUN
expect_rc "a failing init hook exits 4" 4
r=0; json_ok "$out" error 'last["error"] == "command_failed" and last["step"] == "init" and last.get("rolledBack") is True and ("init","error") in steps and "init container failing" in last["logTail"]' || r=1
check "a failing init is command_failed at step init and rolls back" "$r"
if cmp -s "${root}/.env" "${tmp}/env.before" && [ ! -e "$STATE" ]; then ok "a failed init restores .env and records nothing"; else bad "a failed init restores .env and records nothing"; fi
: > "$STUB_LOG"
addon_json enable fixture --json
expect_rc "enable after a failed init" 0
if logged "fixture-seed-init" && [ -f "$STATE" ]; then ok "a failed init runs again on the next enable"; else bad "a failed init runs again on the next enable"; fi

# A corrupt state.json fails enable (command_failed) and is left alone.
addon disable fixture
printf '{broken' > "$STATE"
addon_json enable fixture --json
expect_rc "a corrupt state.json fails enable with 4" 4
r=0; json_ok "$out" error 'last["error"] == "command_failed" and last["step"] == "init" and last.get("rolledBack") is True and ("init","done") not in steps' || r=1
check "a corrupt state.json is command_failed at step init" "$r"
if [ "$(cat "$STATE")" = '{broken' ]; then ok "a corrupt state.json is not overwritten"; else bad "a corrupt state.json is not overwritten"; fi
rm -f "$STATE"
addon_json enable fixture --json

# A script hook, from a second fixture (it has one required instance).
addon_in '{"host":"h"}' configure hooked --instance main
: > "$STUB_LOG"
addon_json enable hooked --json
expect_rc "enable with a script init hook" 0
r=0; json_ok "$out" "done" 'steps == [("prepare","running"),("prepare","done"),("flags","running"),("flags","done"),("start","running"),("start","done"),("init","running"),("init","running"),("init","done"),("reload","running"),("reload","done")] and last == {"phase":"done","id":"hooked","action":"enable","restart":[],"mcp":[],"account":"main"} and [l["phase"] for l in lines].count("done") == 1' || r=1
check "a script hook's done line gives the account, once" "$r"
r=0; json_ok "$out" "done" '[i for i, l in enumerate(lines) if l.get("message") == "creating budget"] == [[i for i, l in enumerate(lines) if l.get("step") == "init" and l.get("status") == "running"][0] + 1] and lines[[i for i, l in enumerate(lines) if l.get("message") == "creating budget"][0]]["step"] == "init"' || r=1
check "the hook's progress line sits inside the init step with step set" "$r"
if logged "compose run --rm --no-deps -T"; then bad "a script hook does not use compose run"; else ok "a script hook does not use compose run"; fi
if logged "prepare --json flag=" && ! logged "prepare --json flag=1"; then ok "prepare runs with --json before step flags"; else bad "prepare runs with --json before step flags"; cat "$STUB_LOG"; fi
addon disable hooked
# prepare runs on every enable, init only on the first.
: > "$STUB_LOG"
addon_json enable hooked --json
if logged "prepare --json" && ! grep -q 'fixture-init' "$STUB_LOG"; then ok "a second enable runs prepare again"; else bad "a second enable runs prepare again"; cat "$STUB_LOG"; fi
addon disable hooked
# A failed prepare changes nothing: the flag stays off and nothing starts.
: > "$STUB_LOG"
FIXTURE_PREPARE_FAIL=1 addon_json enable hooked --json
# An assignment before a function call outlives it in sh.
unset FIXTURE_PREPARE_FAIL
expect_rc "a failed prepare exits 4" 4
r=0; json_ok "$out" error 'last["step"] == "prepare" and last["message"] == "prepare says no" and ("flags","running") not in steps' || r=1
check "a failed prepare is an error at step prepare, before flags" "$r"
if [ "$(envval HOOKED_ADDON_ENABLED)" != 1 ] && ! logged "compose up"; then ok "a failed prepare leaves the flag off and starts nothing"; else bad "a failed prepare leaves the flag off and starts nothing"; cat "$STUB_LOG"; fi
for mode in exit5 error; do
  rm -f "${root}/data/addons/hooked/state.json"
  case "$mode" in
    exit5) FIXTURE_INIT_MODE=exit5 addon_json enable hooked --json; want_err=command_failed ;;
    error) FIXTURE_INIT_MODE=error FIXTURE_INIT_ERROR=bad_slug addon_json enable hooked --json; want_err=bad_slug ;;
  esac
  expect_rc "script hook ${mode} exits 4" 4
  r=0; json_ok "$out" error "last['error'] == '${want_err}' and last['step'] == 'init' and last.get('rolledBack') is True" || r=1
  check "script hook ${mode} is ${want_err} at step init" "$r"
  if [ ! -e "${root}/data/addons/hooked/state.json" ]; then ok "script hook ${mode} records no init"; else bad "script hook ${mode} records no init"; fi
done
FIXTURE_INIT_MODE=error FIXTURE_INIT_ERROR=weird_thing addon_json enable hooked --json
r=0; json_ok "$out" error 'last["error"] == "command_failed" and "weird_thing" in last["message"] and "hook says no" in last["message"]' || r=1
check "an unlisted hook error becomes command_failed with its name in the message" "$r"
# An error name in instances.errors passes through.
FIXTURE_INIT_MODE=error FIXTURE_INIT_ERROR=encryption_password addon_json enable hooked --json
expect_rc "a hook error listed in instances.errors exits 4" 4
r=0; json_ok "$out" error 'last["error"] == "encryption_password" and last["step"] == "init" and last["message"] == "hook says no" and steps[-1] == ("init","error")' || r=1
check "a listed hook error passes through unchanged" "$r"
# An error line fails the step even when the hook exits 0, and init never shows done.
FIXTURE_INIT_MODE=error0 FIXTURE_INIT_ERROR=bad_slug addon_json enable hooked --json
expect_rc "an error line with exit 0 still fails" 4
r=0; json_ok "$out" error 'last["error"] == "bad_slug" and ("init","done") not in steps and ("init","error") in steps' || r=1
check "an error line with exit 0 shows init error, not done" "$r"
unset FIXTURE_INIT_MODE FIXTURE_INIT_ERROR 2> /dev/null || true
# A done line with "skipped" isn't recorded, so the next enable runs init again.
rm -f "${root}/data/addons/hooked/state.json"
FIXTURE_DONE_EXTRA=',"skipped":true' addon_json enable hooked --json
unset FIXTURE_DONE_EXTRA
expect_rc "enable with a skipped init" 0
if [ ! -e "${root}/data/addons/hooked/state.json" ]; then ok "a skipped init is not recorded"; else bad "a skipped init is not recorded"; fi
addon_json enable hooked --json
if [ -e "${root}/data/addons/hooked/state.json" ]; then ok "the next enable runs init and records it"; else bad "the next enable runs init and records it"; fi
rm -f "${root}/data/addons/hooked/state.json"
addon disable hooked

# Vikunja's local setting defaults to true and setup.sh seeds its gate as 0.
vikunja_plan() {
  python3 "${REPO}/scripts/lib/addon_cli.py" --addons-dir "${REPO}/addons" --data-root "${tmp}/vdata" "$@" 2>&1
}
vikunja_gate() { vikunja_plan plan-enable vikunja | sed -n 's/^flag VIKUNJA_LOCAL_ENABLED //p'; }
if [ "$(vikunja_gate)" = 1 ]; then ok "a first enable vikunja turns the bundled server on"; else bad "a first enable vikunja turns the bundled server on"; fi
vikunja_plan mark-init vikunja < /dev/null
if [ -z "$(vikunja_gate)" ]; then ok "after init, an unstored local setting leaves the flag alone"; else bad "after init, an unstored local setting leaves the flag alone"; fi
rm -rf "${tmp}/vdata"
printf '{"local":false}' | vikunja_plan configure vikunja --flags '{}' > /dev/null
if [ "$(vikunja_gate)" = 0 ]; then ok "a stored local=false keeps the bundled server off"; else bad "a stored local=false keeps the bundled server off"; fi
rm -rf "${tmp}/vdata"
vikunja_plan plan-enable twenty > "${tmp}/twenty.plan"
if grep -q '^flag TWENTY_MCP_ENABLED 1' "${tmp}/twenty.plan" && ! grep -q '^flag TWENTY_LOCAL_ENABLED' "${tmp}/twenty.plan"; then
  ok "a first enable twenty leaves TWENTY_LOCAL_ENABLED alone"
else
  bad "a first enable twenty leaves TWENTY_LOCAL_ENABLED alone"
fi

# connect and disconnect. hooked has connect and disconnect script hooks
# (scripts/fixture-connect.sh logs "fixture-connect MODE ARGV" to STUB_LOG);
# fixture has none.
# addon_json_in JSON [args...]: addon_json with JSON on stdin.
addon_json_in() {
  printf '%s' "$1" > "${tmp}/stdin"
  shift
  n=$((n + 1))
  out="${tmp}/out/${n}"
  err="${tmp}/out/${n}.err"
  rc=0
  "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" "$@" < "${tmp}/stdin" > "$out" 2> "$err" || rc=$?
}
# no_staging NAME: no .staging.* file is left in data/addons.
no_staging() {
  if [ -n "$(find "${root}/data/addons" -maxdepth 1 -name '.staging.*')" ]; then bad "no staging file after ${1}"; else ok "no staging file after ${1}"; fi
}
HOOKED="${root}/data/addons/hooked"
: > "$STUB_LOG"
addon_json_in '{"bogus":1}' connect hooked --instance work --json
expect_rc "connect with an unknown setting exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "bad_input"' || r=1
check "connect with an unknown setting is bad_input" "$r"
if logged "fixture-connect"; then bad "bad_input is found before the hook runs"; else ok "bad_input is found before the hook runs"; fi
no_staging "bad_input"

: > "$STUB_LOG"
addon_json_in '{"host":"refuse.example.com","password":"s3cr3t-value\"x"}' connect hooked --instance work --json
expect_rc "a refused connect exits 4" 4
r=0; json_ok "$out" error 'last["error"] == "login_refused" and last["step"] == "check" and last["message"] == "refused" and ("check","error") in steps and ("register","running") not in steps' || r=1
check "a refused connect is login_refused at step check" "$r"
r=0; json_ok "$out" error 'any("[redacted]" in t for t in last["logTail"]) and not any("s3cr3t" in t for t in last["logTail"]) and any("refuse.example.com" in t for t in last["logTail"])' || r=1
check "a refused connect's logTail shows [redacted] in place of the password" "$r"
if [ ! -e "${HOOKED}/instances/work.json" ] && [ -z "$(find "${HOOKED}" -path '*/secrets/work.*' 2> /dev/null)" ]; then ok "a refused connect writes no instance"; else bad "a refused connect writes no instance"; fi
no_staging "a refused connect"

: > "$STUB_LOG"
addon_json_in '{"host":"good.example.com","password":"s3cr3t-value\nline2"}' connect hooked --instance work --json
expect_rc "a multi-line secret exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "bad_input" and "password" in last["message"]' || r=1
check "a multi-line secret is bad_input naming the setting" "$r"
if logged "fixture-connect"; then bad "a multi-line secret is refused before the hook runs"; else ok "a multi-line secret is refused before the hook runs"; fi
addon_in '{"host":"h","password":"s3cr3t-value\rline2"}' configure hooked --instance multi
expect_rc "configure --instance refuses a secret with CR when the add-on has a connect hook" 2
if [ ! -e "${root}/data/addons/hooked/instances/multi.json" ]; then ok "a refused multi-line secret writes no instance"; else bad "a refused multi-line secret writes no instance"; fi
addon_in '{"host":"h","password":"s3cr3t-value\rline2"}' configure fixture --instance multi
expect_rc "configure --instance accepts a multi-line secret without a connect hook" 0
rm -f "${root}/data/addons/fixture/instances/multi.json" "${root}/data/addons/fixture/secrets/multi."*

FIXTURE_CONNECT_MODE=exit1 addon_json_in '{"host":"good.example.com"}' connect hooked --instance work --json
unset FIXTURE_CONNECT_MODE
expect_rc "a connect hook exiting 1 with no error line exits 4" 4
r=0; json_ok "$out" error 'last["error"] == "command_failed" and last["step"] == "check" and "status 1" in last["message"] and ("register","running") not in steps' || r=1
check "a connect hook exiting 1 with no error line is command_failed at step check" "$r"
if [ ! -e "${HOOKED}/instances/work.json" ]; then ok "a connect hook exiting 1 writes no instance"; else bad "a connect hook exiting 1 writes no instance"; fi

FIXTURE_CONNECT_ERROR=encryption_password addon_json_in '{"host":"good.example.com"}' connect hooked --instance work --json
unset FIXTURE_CONNECT_ERROR
expect_rc "a listed connect error exits 4" 4
r=0; json_ok "$out" error 'last["error"] == "encryption_password" and last["step"] == "check"' || r=1
check "a connect error in instances.errors passes through" "$r"
FIXTURE_CONNECT_ERROR=weird addon_json_in '{"host":"good.example.com"}' connect hooked --instance work --json
unset FIXTURE_CONNECT_ERROR
expect_rc "an unlisted connect error exits 4" 4
r=0; json_ok "$out" error 'last["error"] == "command_failed" and "weird" in last["message"] and last["step"] == "check"' || r=1
check "an unlisted connect error becomes command_failed naming it" "$r"
for v in 120 '"soon"' true 0 -5 1.5; do
  FIXTURE_CONNECT_ERROR=encryption_password FIXTURE_CONNECT_RETRY="$v" addon_json_in '{"host":"good.example.com"}' connect hooked --instance work --json
  if [ "$v" = 120 ]; then
    r=0; json_ok "$out" error 'last["error"] == "encryption_password" and last["retryAfter"] == 120' || r=1
    check "a hook's retryAfter 120 is relayed on the error line" "$r"
  else
    r=0; json_ok "$out" error '"retryAfter" not in last' || r=1
    check "a hook's retryAfter ${v} is dropped" "$r"
  fi
done
unset FIXTURE_CONNECT_ERROR FIXTURE_CONNECT_RETRY
if [ ! -e "${HOOKED}/instances/work.json" ]; then ok "a failed connect hook writes no instance"; else bad "a failed connect hook writes no instance"; fi
no_staging "a failed connect hook"

FIXTURE_CONNECT_MODE=stderr_error addon_json_in '{"host":"good.example.com"}' connect hooked --instance work --json
unset FIXTURE_CONNECT_MODE
expect_rc "an error line on the hook's stderr is not the result" 0
r=0; json_ok "$out" "done" 'not any(l.get("message") == "on stderr" for l in lines)' || r=1
check "an error line on the hook's stderr is neither relayed nor the result" "$r"
addon disconnect hooked --instance work

: > "$STUB_LOG"
addon_json_in '{"host":"good.example.com","password":"s3cr3t-value"}' connect hooked --instance work --json
expect_rc "connect with a hook" 0
r=0; json_ok "$out" "done" '[s for s in steps if s[1] != "running"] == [("check","done"),("register","done"),("reload","done")] and ("check","running") in steps and last == {"phase":"done","id":"hooked","action":"connect","restart":[],"mcp":["fixture-work"],"account":"work"}' || r=1
check "connect prints check, register and reload, then done with account and mcp" "$r"
r=0; json_ok "$out" "done" 'any(l.get("message") == "checking login" and l["step"] == "check" for l in lines)' || r=1
check "connect relays the hook's progress line inside step check" "$r"
if logged "fixture-connect connect --slug work --json"; then ok "connect runs the hook with --slug work --json"; else bad "connect runs the hook with --slug work --json"; cat "$STUB_LOG"; fi
if [ -f "${HOOKED}/instances/work.json" ]; then ok "connect registers the instance"; else bad "connect registers the instance"; fi
if logged "fixture-connect stdin-password"; then ok "connect passes a transient password to the hook on stdin"; else bad "connect passes a transient password to the hook on stdin"; cat "$STUB_LOG"; fi
if [ ! -e "${HOOKED}/secrets/work.password" ] && ! grep -q password "${HOOKED}/instances/work.json" && ! grep -r -q s3cr3t-value "${HOOKED}"; then ok "a transient password is stored nowhere under data/addons/hooked"; else bad "a transient password is stored nowhere under data/addons/hooked"; fi
addon list --json
if python3 -c 'import json,sys; t=open(sys.argv[1]).read(); a=json.loads(t[t.index("\n[")+1:] if not t.startswith("[") else t); h=[x for x in a if x["shortId"]=="hooked"][0]; sys.exit(0 if h["schema"]["instances"]["settings"]["password"].get("transient") is True and "password" not in h["instances"]["work"] and not [m for m in h["missing"] if "password" in m] else 1)' "$out"; then ok "list shows the transient password in the schema only, never set or unset"; else bad "list shows the transient password in the schema only, never set or unset"; sed 's/^/    /' "$out"; fi
if reloaded; then ok "connect reloads hermes without a recreate"; else bad "connect reloads hermes without a recreate"; cat "$STUB_LOG"; fi
no_staging "a good connect"

: > "$STUB_LOG"
addon_json_in '{"host":"good.example.com","password":"s3cr3t-value"}' connect hooked --instance work --json
expect_rc "a second connect of the same slug exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "exists"' || r=1
check "a second connect of the same slug is exists" "$r"
if logged "fixture-connect"; then bad "exists is found before the hook runs"; else ok "exists is found before the hook runs"; fi
no_staging "exists"
# connect --force (CR 0026 R7a) replaces an existing instance once its hook passes.
FIXTURE_CONNECT_ERROR=encryption_password addon_json_in '{"password":"s3cr3t-value"}' connect hooked --instance work --force --json
unset FIXTURE_CONNECT_ERROR
expect_rc "a failed connect --force exits 4" 4
if python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])) == {"host":"good.example.com"} else 1)' "${HOOKED}/instances/work.json"; then ok "a failed connect --force keeps the old instance"; else bad "a failed connect --force keeps the old instance"; fi
: > "$STUB_LOG"
addon_json_in '{"password":"s3cr3t-value"}' connect hooked --instance work --force --json
expect_rc "connect --force over an existing slug" 0
r=0; json_ok "$out" "done" 'last == {"phase":"done","id":"hooked","action":"connect","restart":[],"mcp":["fixture-work"],"account":"work","replaced":True}' || r=1
check "connect --force's done line has replaced" "$r"
if logged "fixture-connect connect --slug work --replace --json"; then ok "connect --force runs the hook with --replace"; else bad "connect --force runs the hook with --replace"; cat "$STUB_LOG"; fi
if python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])) == {} else 1)' "${HOOKED}/instances/work.json"; then ok "connect --force drops a setting left out"; else bad "connect --force drops a setting left out"; cat "${HOOKED}/instances/work.json"; fi
no_staging "connect --force"
addon_json disconnect hooked --instance work --force --json
expect_rc "disconnect --force is a usage error" 2

: > "$STUB_LOG"
addon_json_in '{"host":"h3","password":"s3cr3t-value"}' connect fixture --instance plain --json
expect_rc "connect without a hook" 0
r=0; json_ok "$out" "done" 'steps == [("register","running"),("register","done"),("reload","running"),("reload","done")] and last == {"phase":"done","id":"fixture","action":"connect","restart":[],"mcp":[]}' || r=1
check "connect without a hook prints register and reload, no check" "$r"
if [ -f "${root}/data/addons/fixture/instances/plain.json" ]; then ok "connect without a hook writes the instance"; else bad "connect without a hook writes the instance"; fi
no_staging "a connect without a hook"

addon_in '{"host":"h4","password":"s3cr3t-value"}' connect fixture --instance human
expect_rc "connect without --json" 0
if [ -f "${root}/data/addons/fixture/instances/human.json" ] && ! grep -q '^{' "$out"; then ok "connect without --json writes the instance and prints no JSON"; else bad "connect without --json writes the instance and prints no JSON"; sed 's/^/    /' "$out"; fi

: > "$STUB_LOG"
addon_json disconnect hooked --instance work --json
expect_rc "disconnect with a hook" 0
r=0; json_ok "$out" "done" '[s for s in steps if s[1] != "running"] == [("check","done"),("register","done"),("reload","done")] and last == {"phase":"done","id":"hooked","action":"disconnect","restart":[],"mcp":[]}' || r=1
check "disconnect prints check, register and reload, then done" "$r"
if logged "fixture-connect disconnect --slug work --json"; then ok "disconnect runs the hook with --slug work --json"; else bad "disconnect runs the hook with --slug work --json"; cat "$STUB_LOG"; fi
if [ ! -e "${HOOKED}/instances/work.json" ] && [ ! -e "${HOOKED}/secrets/work.password" ]; then ok "disconnect removes the instance and its secrets"; else bad "disconnect removes the instance and its secrets"; fi
: > "$STUB_LOG"
addon_json_in '{"host":"good.example.com"}' connect hooked --instance work --force --json
expect_rc "connect --force on an unknown slug" 0
r=0; json_ok "$out" "done" '"replaced" not in last and last["account"] == "work"' || r=1
check "connect --force on an unknown slug is a plain connect" "$r"
if logged "fixture-connect connect --slug work --json"; then ok "connect --force on an unknown slug runs the hook without --replace"; else bad "connect --force on an unknown slug runs the hook without --replace"; cat "$STUB_LOG"; fi
addon disconnect hooked --instance work
: > "$STUB_LOG"
addon_json disconnect hooked --instance work --json
expect_rc "disconnect of an unknown slug exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "not_found"' || r=1
check "disconnect of an unknown slug is not_found" "$r"
if logged "fixture-connect"; then bad "not_found is found before the hook runs"; else ok "not_found is found before the hook runs"; fi
addon_json disconnect fixture --instance plain --json
r=0; json_ok "$out" "done" 'steps == [("register","running"),("register","done"),("reload","running"),("reload","done")]' || r=1
check "disconnect without a hook prints register and reload" "$r"
addon disconnect fixture --instance human
if [ ! -e "${root}/data/addons/fixture/instances/human.json" ]; then ok "disconnect without --json removes the instance"; else bad "disconnect without --json removes the instance"; fi
addon_json disconnect hooked --json
expect_rc "disconnect without --instance exits 2" 2

# log-tail --redact and redact directly.
mkdir -p "${root}/data/addons"
printf '%s' '{"host":"h","password":"ab\"cd"}' > "${root}/data/addons/.redact-test"
out="${tmp}/out/log-tail-redact"
printf 'x ab"cd y\n{"password":"ab\\"cd"}\nhost h\n' | python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" log-tail --redact "${root}/data/addons/.redact-test" --sid hooked > "$out" 2>&1 || true
if [ "$(cat "$out")" = '["x [redacted] y","{\"password\":\"[redacted]\"}","host h"]' ]; then ok "log-tail --redact replaces a secret value and its JSON form"; else bad "log-tail --redact replaces a secret value and its JSON form"; sed 's/^/    /' "$out"; fi
rm -f "${root}/data/addons/.redact-test"

# plan-hook and mark-init directly.
plan_hook() { python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" plan-hook "$@" 2>&1; }
rm -f "$STATE"
if [ "$(plan_hook fixture init)" = "service fixture-worker
fixture-seed-init
--json" ]; then ok "plan-hook prints service, argv and --json"; else bad "plan-hook prints service, argv and --json"; fi
if [ "$(plan_hook hooked init)" = "script
scripts/fixture-init.sh
budget
--json" ]; then ok "plan-hook prints script and its argv"; else bad "plan-hook prints script and its argv"; fi
python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" mark-init fixture < /dev/null
if [ -z "$(plan_hook fixture init)" ] && [ -n "$(plan_hook fixture init --reinit)" ]; then ok "plan-hook skips a recorded init unless --reinit"; else bad "plan-hook skips a recorded init unless --reinit"; fi
if [ -z "$(plan_hook toggled init)" ]; then ok "plan-hook prints nothing for an absent hook"; else bad "plan-hook prints nothing for an absent hook"; fi
case "$(plan_hook fixture upgrade)" in *"unknown hook"*) ok "plan-hook refuses the removed upgrade hook" ;; *) bad "plan-hook refuses the removed upgrade hook" ;; esac
if [ -z "$(plan_hook fixture connect --slug work)" ]; then ok "plan-hook prints nothing for a connect hook the manifest lacks"; else bad "plan-hook prints nothing for a connect hook the manifest lacks"; fi
if plan_hook fixture connect > /dev/null; then bad "connect needs --slug"; else ok "connect needs --slug"; fi
addon disable fixture
addon disable hooked

# With no container exited non-zero there is no target; logTail is the up output.
printf '%s\n%s\n' '{"Service":"fixture-worker","State":"running","ExitCode":0}' '{"Service":"fixture-seed","State":"exited","ExitCode":0}' > "${tmp}/ps-lines.json"
PS_ANSWER="${tmp}/ps-lines.json" DOCKER_FAIL_UP=1 addon_json enable fixture --json
unset PS_ANSWER DOCKER_FAIL_UP
r=0; json_ok "$out" error '"target" not in last and "boom" in " ".join(last["logTail"])' || r=1
check "a failed wait with no failed container has no target" "$r"

# failed-container reads an array or one object per line, one-shots first.
r=0
[ "$(printf '%s' '[{"Service":"a","State":"exited","ExitCode":2},{"Service":"b","State":"exited","ExitCode":3}]' | python3 "${REPO}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "$tmp" failed-container b,a)" = b ] || r=1
[ "$(printf '%s\n%s\n' '{"Service":"a","State":"exited","ExitCode":0}' '{"Service":"b","State":"exited","ExitCode":3}' | python3 "${REPO}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "$tmp" failed-container a,b)" = b ] || r=1
[ -z "$(printf '' | python3 "${REPO}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "$tmp" failed-container a,b)" ] || r=1
if [ "$r" = 0 ]; then ok "failed-container handles both ps formats and orders by the list"; else bad "failed-container handles both ps formats and orders by the list"; fi

addon disable fixture
cp "${root}/.env" "${tmp}/env.before"
: > "$STUB_LOG"
# /bin/sh keeps an assignment made before a function call, hence the unsets.
DOCKER_FAIL_UP=1 addon_json enable fixture --json
unset DOCKER_FAIL_UP
expect_rc "enable --json with compose up failing exits 1" 1
r=0; json_ok "$out" error 'last["error"] == "compose_failed" and last["step"] == "start" and last.get("rolledBack") is True' || r=1
check "a failed start is compose_failed at step start, rolled back" "$r"
# The quotes and backslash are the data, not shell quoting.
# shellcheck disable=SC2089
EXPECT='boom "quoted" \ back'
# shellcheck disable=SC2090
export EXPECT
r=0; json_ok "$out" error 'os.environ["EXPECT"] in last["logTail"] and all(len(t) <= 500 for t in last["logTail"]) and "0" * 500 in last["logTail"] and "colour [31mred[0m end" in last["logTail"]' || r=1
check "logTail keeps the quote and backslash, cuts the long line and drops escapes" "$r"
if cmp -s "${root}/.env" "${tmp}/env.before"; then ok "rollback restores .env"; else bad "rollback restores .env"; diff "${tmp}/env.before" "${root}/.env" | sed 's/^/    /'; fi
if logged "compose stop fixture-worker fixture-extra fixture-seed"; then ok "rollback stops the services of an add-on that was off"; else bad "rollback stops the services of an add-on that was off"; cat "$STUB_LOG"; fi

DOCKER_FAIL_UP=1 addon_json enable fixture
unset DOCKER_FAIL_UP
expect_rc "enable with compose up failing exits 1" 1
if [ ! -s "$out" ] && grep -q '^error: ' "$err"; then ok "a failed enable without --json prints error: on stderr only"; else bad "a failed enable without --json prints error: on stderr only"; sed 's/^/    /' "$out" "$err"; fi
if [ "$(envval FIXTURE_ADDON_ENABLED)" = 0 ]; then ok "a failed enable without --json rolls back"; else bad "a failed enable without --json rolls back"; fi

: > "$STUB_LOG"
DOCKER_FAIL_PULL=1 addon_json enable fixture --json
unset DOCKER_FAIL_PULL
expect_rc "enable --json with the pull failing exits 1" 1
r=0; json_ok "$out" error 'last["error"] == "compose_failed" and last["step"] == "pull" and "rolledBack" not in last' || r=1
check "a failed pull is compose_failed at step pull" "$r"
if cmp -s "${root}/.env" "${tmp}/env.before" && ! logged "compose up"; then ok "a failed pull changes nothing"; else bad "a failed pull changes nothing"; cat "$STUB_LOG"; fi

lock="${root}/data/addons/.lock"
guard="${lock}.takeover"
# lock_target: the PID the lock symlink names, or nothing.
lock_target() { readlink "$lock" 2> /dev/null || true; }
ln -s $$ "$lock"
addon_json enable fixture --json
expect_rc "enable while another change holds the lock exits 1" 1
r=0; json_ok "$out" error 'last["error"] == "busy"' || r=1
check "a held lock is busy" "$r"
if cmp -s "${root}/.env" "${tmp}/env.before" && [ "$(lock_target)" = $$ ]; then
  ok "busy leaves .env and the lock alone"
else
  bad "busy leaves .env and the lock alone"
fi
addon_in '{"interval": 600}' configure fixture
expect_rc "configure while the lock is held exits 1" 1
rm -f "$lock"
ln -s 999999 "$lock"
mkdir "$guard"
addon enable fixture
expect_rc "a dead owner's lock is busy while another takeover holds the guard" 1
if [ "$(lock_target)" = 999999 ] && [ -d "$guard" ]; then ok "a held guard leaves the lock and guard alone"; else bad "a held guard leaves the lock and guard alone"; fi
touch -t 202001010000 "$guard"
addon enable fixture
expect_rc "a guard older than 10 seconds is cleared and the dead owner's lock taken over" 0
if [ ! -e "$lock" ] && [ ! -L "$lock" ] && [ ! -e "$guard" ]; then ok "enable releases the lock and the guard"; else bad "enable releases the lock and the guard"; find "${root}/data/addons" -maxdepth 1 | sed 's/^/    /'; fi
addon disable fixture

# Two takeovers of the same dead owner's lock at once: one gets past it, the
# other is busy.
ln -s 999999 "$lock"
DOCKER_UP_DELAY=1; export DOCKER_UP_DELAY
"$BASH_UNDER_TEST" "${root}/scripts/addon.sh" enable fixture < /dev/null > "${tmp}/out/race1" 2>&1 &
p1=$!
"$BASH_UNDER_TEST" "${root}/scripts/addon.sh" enable fixture < /dev/null > "${tmp}/out/race2" 2>&1 &
p2=$!
rc1=0; wait "$p1" || rc1=$?
rc2=0; wait "$p2" || rc2=$?
unset DOCKER_UP_DELAY
if { [ "$rc1" = 0 ] && [ "$rc2" = 1 ] && grep -q 'another add-on change is running' "${tmp}/out/race2"; } \
  || { [ "$rc1" = 1 ] && [ "$rc2" = 0 ] && grep -q 'another add-on change is running' "${tmp}/out/race1"; }; then
  ok "of two concurrent takeovers one runs and the other is busy"
else
  bad "of two concurrent takeovers one runs and the other is busy: exits ${rc1} and ${rc2}"; sed 's/^/    /' "${tmp}/out/race1" "${tmp}/out/race2"
fi
if [ ! -L "$lock" ] && [ ! -e "$guard" ]; then ok "concurrent takeovers leave no lock or guard"; else bad "concurrent takeovers leave no lock or guard"; fi
addon disable fixture

: > "$STUB_LOG"
export SLEEP_PID="${tmp}/sleep.pid"
rm -f "$SLEEP_PID"
DOCKER_SLEEP_UP=1 "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" enable fixture --json < /dev/null > "${tmp}/out/term" 2> "${tmp}/out/term.err" &
apid=$!
i=0
while [ ! -s "$SLEEP_PID" ] && [ "$i" -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
kill -TERM "$apid" 2> /dev/null || true
rc=0; wait "$apid" || rc=$?
out="${tmp}/out/term"
if [ ! -e "$lock" ] && [ "$(envval FIXTURE_ADDON_ENABLED)" = 0 ]; then
  ok "SIGTERM during start rolls back and releases the lock"
else
  bad "SIGTERM during start rolls back and releases the lock"; sed 's/^/    /' "$out"
fi
r=0; json_ok "$out" error 'last["step"] == "start" and last.get("rolledBack") is True' || r=1
check "SIGTERM ends with an error line" "$r"
if [ -s "$SLEEP_PID" ] && ! kill -0 "$(cat "$SLEEP_PID")" 2>/dev/null; then ok "SIGTERM stops the running compose call"; else bad "SIGTERM stops the running compose call"; fi

# json_str under the C locale: a cut never splits a UTF-8 sequence, and C1
# controls are dropped as clean_line drops them.
events_c() {
  # shellcheck disable=SC2016 # expanded by the inner bash
  env -u LC_ALL -u LC_CTYPE LANG= "$BASH_UNDER_TEST" -c '. "$1"; json_str "$2"' _ "${REPO}/scripts/lib/addon-events.sh" "$1"
}
long_e="a$(python3 -c 'print("\u00e9" * 600, end="")')"
out="${tmp}/out/json-str"
events_c "$long_e" > "$out" 2>&1 || true
if python3 -c 'import json, sys; t = json.loads(open(sys.argv[1], "rb").read().decode("utf-8")); sys.exit(0 if t.startswith("a\u00e9") and set(t[1:]) == {"\u00e9"} and len(t.encode()) <= 500 else 1)' "$out" 2> /dev/null; then
  ok "json_str cuts 600 x e-acute without splitting a UTF-8 sequence"
else
  bad "json_str cuts 600 x e-acute without splitting a UTF-8 sequence"
fi
events_c "$(printf 'x\302\205y\033z')" > "$out" 2>&1 || true
if [ "$(cat "$out")" = '"xyz"' ]; then ok "json_str drops C1 and ASCII controls"; else bad "json_str drops C1 and ASCII controls"; sed 's/^/    /' "$out"; fi
events_c "$(printf 'a\377b\303(c\355\240\200d\303\251')" > "$out" 2>&1 || true
if python3 -c 'import json, sys; t = json.loads(open(sys.argv[1], "rb").read().decode("utf-8")); sys.exit(0 if t == "a\ufffdb\ufffd(c\ufffd\ufffd\ufffdd\u00e9" else 1)' "$out" 2> /dev/null; then
  ok "json_str replaces invalid UTF-8 bytes with U+FFFD"
else
  bad "json_str replaces invalid UTF-8 bytes with U+FFFD"; sed 's/^/    /' "$out"
fi

cli_host() { python3 "${REPO}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "$tmp" "$@"; }
out="${tmp}/out/pull-events"
cli_host pull-events bb < "${REPO}/scripts/fixtures/compose-progress-pull.jsonl" > "$out" 2>&1 || true
r=0; json_ok "$out" pull 'last == {"phase":"pull","service":"bb","status":"done"} and any(l.get("total") == 1896265 for l in lines)' || r=1
check "pull-events reads compose progress and ends with done per service" "$r"
out="${tmp}/out/log-tail"
printf 'one\ntwo\tx\nthree\n' | cli_host log-tail --lines 2 > "$out" 2>&1 || true
if [ "$(cat "$out")" = '["two x","three"]' ]; then ok "log-tail prints the last lines as a JSON array"; else bad "log-tail prints the last lines as a JSON array"; sed 's/^/    /' "$out"; fi

addon enable fixture

for f in "${root}/.env" "$STUB_LOG" "${tmp}"/out/*; do
  if grep -q -e s3cr3t-value -e tok3n-value "$f"; then bad "secret value appears in ${f#"${tmp}/"}"; fi
done
grep -r -q -e s3cr3t-value -e tok3n-value "${root}/.env" "$STUB_LOG" "${tmp}/out" || ok "no secret value in .env, stub logs or output"
# Under the scratch root, a secret value may sit only in data/addons/<id>/secrets.
leaks="$(grep -r -l -e s3cr3t-value -e tok3n-value "$root" "${tmp}/hosttmp" 2> /dev/null | grep -v -E "^${root}/data/addons/[^/]+/secrets/" || true)"
if [ -z "$leaks" ]; then ok "no secret value in any file outside data/addons/<id>/secrets"; else bad "secret value in: ${leaks}"; fi

# A failure inside addon_cli.py is one error line, exit 1, no traceback.
mkdir -p "${root}/data/readonly"
: > "${root}/data/readonly/file"
chmod 500 "${root}/data/readonly"
n=$((n + 1)); out="${tmp}/out/${n}"; rc=0
python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" \
  delete-path "${root}/data/readonly/file" --repo "$root" --sid fixture > "$out" 2>&1 || rc=$?
chmod 700 "${root}/data/readonly"
rm -rf "${root}/data/readonly"
expect_rc "an unexpected failure exits 1" 1
if [ "$(wc -l < "$out" | tr -d ' ')" = 1 ] && grep -q '^error: PermissionError: ' "$out"; then
  ok "an unexpected failure is one error line"
else
  bad "an unexpected failure is one error line"; sed 's/^/    /' "$out"
fi
mkdir -p "${root}/data/addons/fixture/locked"
: > "${root}/data/addons/fixture/locked/file"
chmod 500 "${root}/data/addons/fixture/locked"
addon disable fixture --purge
chmod 700 "${root}/data/addons/fixture/locked"
expect_rc "a purge that cannot delete exits 4 (command_failed)" 4
if grep -q "^error: can't delete .*: permission denied" "$out" && ! grep -q Traceback "$out"; then
  ok "a purge that cannot delete names the path"
else
  bad "a purge that cannot delete names the path"; sed 's/^/    /' "$out"
fi

: > "$STUB_LOG"
addon disable fixture --purge
expect_rc "disable --purge" 0
if [ ! -e "${root}/data/addons/fixture" ]; then ok "--purge removes data/addons/fixture"; else bad "--purge removes data/addons/fixture"; fi
if logged "volume rm fixtureproj_fixture_cache"; then ok "--purge removes the declared volume"; else bad "--purge removes the declared volume"; cat "$STUB_LOG"; fi
if [ -d "${root}/data/addons" ]; then ok "--purge leaves data/addons"; else bad "--purge leaves data/addons"; fi

mkdir -p "${root}/data/addons/keep"
addon disable .. --purge
expect_rc "disable .. --purge exits 2" 2
addon disable "" --purge
expect_rc "disable with an empty short id exits 2" 2
if [ -d "${root}/data/addons/keep" ] && [ -f "${root}/.env" ]; then ok "a bad short id deletes nothing"; else bad "a bad short id deletes nothing"; fi

addon frobnicate fixture
expect_rc "unknown subcommand exits 2" 2

# Reload failures, done.mcp and the stop of unused `uses` services.
: > "$STUB_LOG"
VAULT_FAIL=1 addon_json enable hooked --json
unset VAULT_FAIL
expect_rc "a failing reload-plugins exits 4" 4
r=0; json_ok "$out" error 'last["error"] == "command_failed" and last["step"] == "reload" and last.get("rolledBack") is True' || r=1
check "a failing reload-plugins is command_failed at step reload, rolled back" "$r"
if [ "$(envval HOOKED_ADDON_ENABLED)" != 1 ]; then ok "a failing reload-plugins restores the flag"; else bad "a failing reload-plugins restores the flag"; fi

: > "$STUB_LOG"
DOCKER_FAIL_BOOTSTRAP=1 addon_json enable hooked --json
unset DOCKER_FAIL_BOOTSTRAP
expect_rc "a failing bootstrap exits 1" 1
r=0; json_ok "$out" error 'last["error"] == "compose_failed" and last["step"] == "reload" and last.get("rolledBack") is True' || r=1
check "a failing bootstrap is compose_failed at step reload" "$r"
if logged "vault.sh"; then bad "a failing bootstrap skips reload-plugins"; else ok "a failing bootstrap skips reload-plugins"; fi

: > "$STUB_LOG"
addon_json enable toggled --json
expect_rc "enable toggled" 0
r=0; json_ok "$out" "done" 'last == {"phase":"done","id":"toggled","action":"enable","restart":[],"mcp":["toggled-mcp"]}' || r=1
check "enable reports the mcp name and an empty restart" "$r"
if logged "force-recreate"; then bad "enable recreates nothing"; cat "$STUB_LOG"; else ok "enable recreates nothing"; fi

# uses: disable stops neo4j only when no active profile keeps it in the config.
printf 'toggled-worker\nneo4j\n' > "${tmp}/services-with"
printf 'toggled-worker\nhermes\n' > "${tmp}/services-without"
: > "$STUB_LOG"
CONFIG_SERVICES="${tmp}/services-with" addon_json disable toggled --json
r=0; json_ok "$out" "done" 'last == {"phase":"done","id":"toggled","action":"disable","restart":[],"mcp":[]}' || r=1
check "disable reports no mcp and an empty restart" "$r"
if logged "compose stop neo4j"; then bad "disable leaves a uses service that config still lists"; else ok "disable leaves a uses service that config still lists"; fi
if logged "compose stop toggled-worker"; then ok "disable stops the add-on's own service"; else bad "disable stops the add-on's own service"; fi
addon enable toggled
: > "$STUB_LOG"
CONFIG_SERVICES="${tmp}/services-without" addon_json disable toggled --json
if logged "compose stop neo4j"; then ok "disable stops a uses service that config no longer lists"; else bad "disable stops a uses service that config no longer lists"; cat "$STUB_LOG"; fi
r=0; json_ok "$out" "done" 'any(l.get("step") == "stop" and l.get("target") == "neo4j" for l in lines)' || r=1
check "the uses stop names its target" "$r"
addon enable toggled
: > "$STUB_LOG"
addon disable fixture
if logged "neo4j"; then bad "an add-on without uses stops no stack service"; else ok "an add-on without uses stops no stack service"; fi

# A uses name with no compose mapping is never stopped.
printf 'pguser-worker\n' > "${tmp}/services-none"
addon enable pguser
: > "$STUB_LOG"
CONFIG_SERVICES="${tmp}/services-none" addon_json disable pguser --json
expect_rc "disable pguser" 0
if logged "compose stop pguser-worker" && ! logged "postgres"; then ok "an unmapped uses name is never stopped"; else bad "an unmapped uses name is never stopped"; cat "$STUB_LOG"; fi

# data.schemas: remove drops each schema with db.sh service-remove, starting
# postgres-db for it (and stopping it after) only when it isn't running.
at() { grep -n -x -- "$1" "$STUB_LOG" | head -1 | cut -d: -f1; }
: > "$STUB_LOG"
addon_json remove pguser --delete-data --json
expect_rc "remove pguser --delete-data" 0
r=0; json_ok "$out" "done" '[l.get("target") for l in lines if l["phase"] == "setup" and l["status"] == "done" and l["step"] == "delete"][:4] == [None, "postgres-db", "pguser_db", "postgres-db"]' || r=1
check "remove prints delete steps for postgres-db and the schema" "$r"
a="$(at 'compose rm -f -s pguser-worker')"; b="$(at 'compose up -d --wait postgres-db')"
c="$(at 'db.sh service-remove pguser_db --yes')"; d="$(at 'compose stop postgres-db')"
if [ -n "$a" ] && [ -n "$b" ] && [ -n "$c" ] && [ -n "$d" ] && [ "$a" -lt "$b" ] && [ "$b" -lt "$c" ] && [ "$c" -lt "$d" ]; then
  ok "remove stops the services, starts postgres-db, drops the schema, stops postgres-db"
else bad "remove stops the services, starts postgres-db, drops the schema, stops postgres-db"; cat "$STUB_LOG"; fi
: > "$STUB_LOG"
STUB_PG_RUNNING=1 addon_json remove pguser --delete-data --json
expect_rc "remove pguser with postgres-db running" 0
if logged "db.sh service-remove pguser_db --yes" && ! logged "compose up -d --wait postgres-db" && ! logged "compose stop postgres-db"; then
  ok "a running postgres-db is left as it was"
else bad "a running postgres-db is left as it was"; cat "$STUB_LOG"; fi
: > "$STUB_LOG"
DB_SH_FAIL=1 addon_json remove pguser --delete-data --json
expect_rc "remove pguser when the drop fails" 4
r=0; json_ok "$out" "error" 'last.get("error") == "command_failed" and last.get("step") == "delete" and last.get("target") == "pguser_db"' || r=1
check "a failed drop is an error at step delete naming the schema" "$r"
unset DB_SH_FAIL STUB_PG_RUNNING

# remove --delete-data. Every path these checks delete is under $root, except
# for the ASSISTANT_DATA_ROOT case under ${tmp}/dataroot. The `/` and `..`
# cases run remove only after plan-remove has reported the path as kept.
export TEST_ROOT="$root" TEST_TMP="$tmp"
set_env() {
  grep -v -E "^$1=" "${root}/.env" > "${tmp}/env.new" || true
  printf '%s=%s\n' "$1" "$2" >> "${tmp}/env.new"
  mv "${tmp}/env.new" "${root}/.env"
}
unset_env() {
  grep -v -E "^$1=" "${root}/.env" > "${tmp}/env.new" || true
  mv "${tmp}/env.new" "${root}/.env"
}
# plan_remove ENV_JSON FLAGS_JSON: plan-remove fixture, its output in $out.
plan_remove() {
  n=$((n + 1))
  out="${tmp}/out/${n}"
  python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" \
    plan-remove fixture --env "$1" --flags "$2" --repo "$root" > "$out" 2>&1 || true
}
# plan_is EXPR: EXPR holds for $out's plan-remove lines read into p, a dict of
# services, volumes, schemas and delete lists, kept [{path, reason}] and reload.
plan_is() { python3 -c 'import os, sys
p = {"services": [], "volumes": [], "schemas": [], "delete": [], "kept": [], "reload": False}
for line in open(sys.argv[1]).read().splitlines():
    kind, _, rest = line.partition(" ")
    if kind == "reload":
        p["reload"] = True
    elif kind == "kept":
        reason, _, path = rest.partition("\t")
        p["kept"].append({"path": path, "reason": reason})
    else:
        {"service": p["services"], "volume": p["volumes"], "schema": p["schemas"], "delete": p["delete"]}[kind].append(rest)
r, t = os.environ["TEST_ROOT"], os.environ["TEST_TMP"]
sys.exit(0 if eval(sys.argv[2]) else 1)' "$out" "$1" 2> /dev/null; }
seed_data() {
  mkdir -p "${root}/data/fixture/sub" "${root}/data/addons/fixture/secrets" "${root}/data/other"
  : > "${root}/data/fixture/sub/file"
  : > "${root}/data/addons/fixture/secrets/token"
  : > "${root}/data/other/keep"
}
addon disable fixture
unset FIXTURE_DATA_DIR
unset_env FIXTURE_DATA_DIR

n=$((n + 1)); out="${tmp}/out/${n}"
python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" data-envs fixture > "$out" 2>&1 || true
if grep -qx FIXTURE_DATA_DIR "$out"; then ok "data-envs names the env of each data path"; else bad "data-envs names the env of each data path"; sed 's/^/    /' "$out"; fi
plan_remove '{}' '{}'
r=0; plan_is 'p == {"services": ["fixture-seed", "fixture-worker", "fixture-extra"], "volumes": ["fixture_cache"], "schemas": [], "delete": [r + "/data/fixture", r + "/data/addons/fixture"], "kept": [], "reload": False}' || r=1
check "plan-remove lists services, volumes and the paths to delete" "$r"
plan_remove '{}' '{"FIXTURE_ADDON_ENABLED":"1"}'
if grep -q '^error: .*enabled' "$out"; then ok "plan-remove refuses an enabled add-on"; else bad "plan-remove refuses an enabled add-on"; sed 's/^/    /' "$out"; fi

seed_data
mkdir -p "${tmp}/outside-in"
: > "${tmp}/outside-in/file"
ln -s "${tmp}/outside-in" "${root}/data/fixture/link"
: > "$STUB_LOG"
addon_json remove fixture --delete-data --json
expect_rc "remove fixture --delete-data" 0
r=0; json_ok "$out" "done" 'last == {"phase":"done","id":"fixture","action":"remove","restart":[],"mcp":[]} and [l.get("target") for l in lines if l["phase"] == "setup" and l["status"] == "done" and l["step"] == "delete"] == [None, "fixture_cache", os.environ["TEST_ROOT"] + "/data/fixture", os.environ["TEST_ROOT"] + "/data/addons/fixture"]' || r=1
check "remove prints a delete step for the services, each volume and each path" "$r"
if [ ! -e "${root}/data/fixture" ] && [ ! -e "${root}/data/addons/fixture" ]; then ok "remove deletes data/fixture and data/addons/fixture"; else bad "remove deletes data/fixture and data/addons/fixture"; fi
if [ -f "${root}/data/other/keep" ] && [ -d "${root}/data/addons" ]; then ok "remove leaves the rest of data/"; else bad "remove leaves the rest of data/"; fi
if [ -f "${tmp}/outside-in/file" ]; then ok "remove does not follow a symlink inside a deleted directory"; else bad "remove does not follow a symlink inside a deleted directory"; fi
rm_at="$(grep -n -x 'compose rm -f -s fixture-seed fixture-worker fixture-extra' "$STUB_LOG" | head -1 | cut -d: -f1 || true)"
vol_at="$(grep -n -x 'volume rm fixtureproj_fixture_cache' "$STUB_LOG" | head -1 | cut -d: -f1 || true)"
if [ -n "$rm_at" ] && [ -n "$vol_at" ] && [ "$rm_at" -lt "$vol_at" ]; then ok "remove runs compose rm -f -s before volume rm"; else bad "remove runs compose rm -f -s before volume rm"; cat "$STUB_LOG"; fi

# Values that point at or above the data directory are kept.
for v in / .. ./data; do
  case "$v" in
    /) want="/"; reason="outside the data directory" ;;
    ..) want="$tmp"; reason="outside the data directory" ;;
    *) want="${root}/data"; reason="is the data directory" ;;
  esac
  set_env FIXTURE_DATA_DIR "$v"
  seed_data
  plan_remove "{\"FIXTURE_DATA_DIR\":\"${v}\"}" '{}'
  if ! WANT="$want" REASON="$reason" plan_is 'p["kept"] == [{"path": os.environ["WANT"], "reason": os.environ["REASON"]}] and p["delete"] == [r + "/data/addons/fixture"]'; then
    bad "FIXTURE_DATA_DIR=${v} is kept by plan-remove (remove not run)"; sed 's/^/    /' "$out"
    continue
  fi
  addon_json remove fixture --delete-data --json
  expect_rc "remove with FIXTURE_DATA_DIR=${v}" 0
  r=0; WANT="$want" REASON="$reason" json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["WANT"],"reason":os.environ["REASON"]} in lines' || r=1
  check "FIXTURE_DATA_DIR=${v} is reported as kept: ${reason}" "$r"
  if [ ! -e "${root}/data/addons/fixture" ] && [ -f "${root}/data/fixture/sub/file" ] && [ -f "${root}/data/other/keep" ] \
    && [ -f "${root}/.env" ] && [ -f "${tmp}/outside-in/file" ]; then
    ok "FIXTURE_DATA_DIR=${v} deletes only data/addons/fixture"
  else
    bad "FIXTURE_DATA_DIR=${v} deletes only data/addons/fixture"
  fi
done
unset_env FIXTURE_DATA_DIR

# data/fixture as a symlink to a directory outside the scratch root.
rm -rf "${root}/data/fixture"
mkdir -p "${tmp}/outside-link"
: > "${tmp}/outside-link/file"
ln -s "${tmp}/outside-link" "${root}/data/fixture"
addon_json remove fixture --delete-data --json
expect_rc "remove with data/fixture a symlink" 0
if [ ! -L "${root}/data/fixture" ] && [ ! -e "${root}/data/fixture" ] && [ -f "${tmp}/outside-link/file" ]; then
  ok "a symlinked data path is unlinked, not followed"
else
  bad "a symlinked data path is unlinked, not followed"
fi

# A path under a symlinked directory is kept.
mkdir -p "${tmp}/outside-behind/sub"
: > "${tmp}/outside-behind/sub/file"
ln -s "${tmp}/outside-behind" "${root}/data/lnk"
set_env FIXTURE_DATA_DIR ./data/lnk/sub
addon_json remove fixture --delete-data --json
r=0; json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["TEST_ROOT"] + "/data/lnk/sub","reason":"behind a symlink"} in lines' || r=1
check "a path behind a symlink is kept" "$r"
if [ -f "${tmp}/outside-behind/sub/file" ] && [ -L "${root}/data/lnk" ]; then ok "a path behind a symlink is not deleted"; else bad "a path behind a symlink is not deleted"; fi
rm -f "${root}/data/lnk"

# Hermes state and data/addons are kept.
mkdir -p "${root}/data/hermes"
: > "${root}/data/hermes/keep"
for v in ./data/hermes ./data/addons; do
  set_env FIXTURE_DATA_DIR "$v"
  seed_data
  addon_json remove fixture --delete-data --json
  r=0; WANT="${root}/${v#./}" json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["WANT"],"reason":"holds stack data"} in lines' || r=1
  check "FIXTURE_DATA_DIR=${v} is kept as stack data" "$r"
done
if [ -f "${root}/data/hermes/keep" ] && [ -d "${root}/data/addons" ]; then ok "data/hermes and data/addons survive"; else bad "data/hermes and data/addons survive"; fi

# The user-data directories of data-root.sh are kept.
set_env FIXTURE_DATA_DIR ./data/memory
mkdir -p "${root}/data/memory"
: > "${root}/data/memory/keep"
addon_json remove fixture --delete-data --json
r=0; json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["TEST_ROOT"] + "/data/memory","reason":"holds stack data"} in lines' || r=1
check "FIXTURE_DATA_DIR=./data/memory is kept as stack data" "$r"
if [ -f "${root}/data/memory/keep" ]; then ok "data/memory survives"; else bad "data/memory survives"; fi
unset_env FIXTURE_DATA_DIR

# A protected directory that is a symlink: its target is kept too.
for pair in hermes:state memory:mem2; do
  link="${pair%%:*}"
  dest="${pair#*:}"
  rm -rf "${root}/data/${link}"
  mkdir -p "${root}/data/${dest}"
  : > "${root}/data/${dest}/keep"
  ln -s "$dest" "${root}/data/${link}"
  set_env FIXTURE_DATA_DIR "./data/${dest}"
  addon_json remove fixture --delete-data --json
  r=0; WANT="${root}/data/${dest}" json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["WANT"],"reason":"holds stack data"} in lines' || r=1
  check "with data/${link} -> ${dest}, ./data/${dest} is kept as stack data" "$r"
  if [ -f "${root}/data/${dest}/keep" ]; then ok "data/${dest} survives"; else bad "data/${dest} survives"; fi
  rm -f "${root}/data/${link}"
  if [ -d "${root}/data/${dest}" ]; then mv "${root}/data/${dest}" "${root}/data/${link}"; else mkdir -p "${root}/data/${link}"; fi
done
unset_env FIXTURE_DATA_DIR

# A leading ~ is expanded as compose does, so the kept path is the real one.
mkdir -p "${tmp}/home"
# shellcheck disable=SC2088 # a literal ~, for addon.sh to expand
set_env FIXTURE_DATA_DIR '~/addon-data'
HOME="${tmp}/home" addon_json remove fixture --delete-data --json
r=0; json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["TEST_TMP"] + "/home/addon-data","reason":"outside the data directory"} in lines' || r=1
check "a ~ path is expanded and kept as outside" "$r"
unset_env FIXTURE_DATA_DIR

# ./data as a symlink: Hermes state named by its physical path is kept.
mv "${root}/data" "${root}/physdata"
ln -s physdata "${root}/data"
mkdir -p "${root}/physdata/hermes"
: > "${root}/physdata/hermes/keep"
set_env FIXTURE_DATA_DIR "${root}/physdata/hermes"
addon_json remove fixture --delete-data --json
r=0; json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["TEST_ROOT"] + "/physdata/hermes","reason":"holds stack data"} in lines' || r=1
check "with ./data a symlink, the physical hermes directory is kept" "$r"
if [ -f "${root}/physdata/hermes/keep" ]; then ok "the physical hermes directory survives"; else bad "the physical hermes directory survives"; sed 's/^/    /' "$out" "$err"; fi
set_env FIXTURE_DATA_DIR ./data/hermes
addon_json remove fixture --delete-data --json
r=0; json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["TEST_ROOT"] + "/data/hermes","reason":"holds stack data"} in lines' || r=1
check "with ./data a symlink, ./data/hermes is kept" "$r"
unset_env FIXTURE_DATA_DIR
rm "${root}/data"
mv "${root}/physdata" "${root}/data"

# The caller's environment comes before .env.
set_env FIXTURE_DATA_DIR ./data/fixture
seed_data
mkdir -p "${root}/data/alt"
: > "${root}/data/alt/file"
FIXTURE_DATA_DIR=./data/alt addon_json remove fixture --delete-data --json
unset FIXTURE_DATA_DIR
if [ ! -e "${root}/data/alt" ] && [ -f "${root}/data/fixture/sub/file" ]; then ok "the environment's FIXTURE_DATA_DIR wins over .env"; else bad "the environment's FIXTURE_DATA_DIR wins over .env"; fi
unset_env FIXTURE_DATA_DIR

# A quote and a backslash in the value survive the trip to plan-remove; a
# control character is refused before anything is deleted.
seed_data
mkdir -p "${root}/data/q\"b\\s"
set_env FIXTURE_DATA_DIR './data/q"b\s'
addon_json remove fixture --delete-data --json
if [ "$rc" = 0 ] && [ ! -e "${root}/data/q\"b\\s" ] && [ -f "${root}/data/fixture/sub/file" ]; then
  ok "a path with a quote and a backslash is deleted"
else
  bad "a path with a quote and a backslash is deleted"; sed 's/^/    /' "$out" "$err"
fi
unset_env FIXTURE_DATA_DIR
seed_data
FIXTURE_DATA_DIR="$(printf './data/a\tb')" addon_json remove fixture --delete-data --json
unset FIXTURE_DATA_DIR
r=0; json_ok "$out" error 'last["error"] == "bad_input"' || r=1
if [ "$rc" = 2 ] && [ "$r" = 0 ] && [ -f "${root}/data/addons/fixture/secrets/token" ]; then
  ok "a control character in a data path is bad_input and deletes nothing"
else
  bad "a control character in a data path is bad_input and deletes nothing"; sed 's/^/    /' "$out"
fi

# A path another enabled add-on declares is kept.
seed_data
set_env SHARER_ADDON_ENABLED 1
addon_json remove fixture --delete-data --json
r=0; json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["TEST_ROOT"] + "/data/fixture","reason":"used by sharer"} in lines' || r=1
check "a path an enabled add-on declares is kept, used by sharer" "$r"
if [ -f "${root}/data/fixture/sub/file" ] && [ ! -e "${root}/data/addons/fixture" ]; then ok "the shared path survives"; else bad "the shared path survives"; fi
set_env SHARER_ADDON_ENABLED 0
addon_json remove fixture --delete-data --json
if [ ! -e "${root}/data/fixture" ]; then ok "a disabled add-on's declaration keeps nothing"; else bad "a disabled add-on's declaration keeps nothing"; fi
unset_env SHARER_ADDON_ENABLED

# ASSISTANT_DATA_ROOT outside the repo is an allowed root too.
mkdir -p "${tmp}/dataroot/fixture" "${tmp}/dataroot/addons/fixture"
: > "${tmp}/dataroot/fixture/file"
set_env ASSISTANT_DATA_ROOT "${tmp}/dataroot"
set_env FIXTURE_DATA_DIR "${tmp}/dataroot/fixture"
addon_json remove fixture --delete-data --json
expect_rc "remove under ASSISTANT_DATA_ROOT" 0
if [ ! -e "${tmp}/dataroot/fixture" ] && [ ! -e "${tmp}/dataroot/addons/fixture" ] && [ -d "${tmp}/dataroot/addons" ]; then
  ok "remove deletes paths under ASSISTANT_DATA_ROOT"
else
  bad "remove deletes paths under ASSISTANT_DATA_ROOT"; sed 's/^/    /' "$out" "$err"
fi
set_env FIXTURE_DATA_DIR "${tmp}/dataroot"
addon_json remove fixture --delete-data --json
r=0; json_ok "$out" "done" '{"phase":"setup","step":"delete","status":"done","kept":os.environ["TEST_TMP"] + "/dataroot","reason":"is the data directory"} in lines' || r=1
check "ASSISTANT_DATA_ROOT itself is kept" "$r"
unset_env FIXTURE_DATA_DIR
unset_env ASSISTANT_DATA_ROOT

# An exported ASSISTANT_DATA_ROOT wins over .env, as it does for compose.
mkdir -p "${tmp}/dataroot/from-env" "${tmp}/dataroot/exported"
set_env ASSISTANT_DATA_ROOT "${tmp}/dataroot/from-env"
printf '%s' '{"host":"h"}' > "${tmp}/stdin"
n=$((n + 1)); out="${tmp}/out/${n}"; rc=0
ASSISTANT_DATA_ROOT="${tmp}/dataroot/exported" "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" \
  configure fixture --instance envwins < "${tmp}/stdin" > "$out" 2>&1 || rc=$?
expect_rc "configure with an exported ASSISTANT_DATA_ROOT" 0
if [ -f "${tmp}/dataroot/exported/addons/fixture/instances/envwins.json" ] \
  && [ ! -e "${tmp}/dataroot/from-env/addons/fixture" ]; then
  ok "an exported ASSISTANT_DATA_ROOT wins over .env"
else
  bad "an exported ASSISTANT_DATA_ROOT wins over .env"; sed 's/^/    /' "$out"
fi
unset_env ASSISTANT_DATA_ROOT
rm -rf "${tmp}/dataroot/from-env" "${tmp}/dataroot/exported"

# Refusals.
seed_data
set_env FIXTURE_ADDON_ENABLED 1
: > "$STUB_LOG"
addon_json remove fixture --delete-data --json
expect_rc "remove while enabled exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "bad_input"' || r=1
check "remove while enabled is bad_input" "$r"
if [ -f "${root}/data/addons/fixture/secrets/token" ] && ! logged "compose rm"; then ok "remove while enabled deletes nothing"; else bad "remove while enabled deletes nothing"; fi
set_env FIXTURE_ADDON_ENABLED 0
addon remove fixture
expect_rc "remove without --delete-data exits 2" 2
addon remove
expect_rc "remove without a short id exits 2" 2
addon remove fixture --delete-data --force
expect_rc "remove with an unknown option exits 2" 2
addon remove .. --delete-data
expect_rc "remove .. exits 2" 2
if [ -f "${root}/data/addons/fixture/secrets/token" ]; then ok "refused removes delete nothing"; else bad "refused removes delete nothing"; fi

# delete-path checks again what it is given.
mkdir -p "${root}/data/hermes" "${root}/data/fixture"
: > "${root}/data/hermes/keep"
for p in "${root}/data" "${root}/data/hermes" "${root}/data/fixture/../hermes" "${root}/data/addons"; do
  r=0
  python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" \
    delete-path "$p" --repo "$root" --sid fixture > /dev/null 2>&1 || r=$?
  if [ "$r" = 2 ]; then ok "delete-path refuses ${p#"${root}/"}"; else bad "delete-path refuses ${p#"${root}/"}: exit ${r}, want 2"; fi
done
mkdir -p "${root}/data/addons/other"
r=0
python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" \
  delete-path "${root}/data/addons/other" --repo "$root" --sid fixture > /dev/null 2>&1 || r=$?
if [ "$r" = 2 ] && [ -d "${root}/data/addons/other" ]; then ok "delete-path allows only data/addons/<its sid>"; else bad "delete-path allows only data/addons/<its sid>: exit ${r}"; fi
rmdir "${root}/data/addons/other"
if [ -f "${root}/data/hermes/keep" ] && [ -d "${root}/data/fixture" ]; then ok "a refused delete-path deletes nothing"; else bad "a refused delete-path deletes nothing"; fi

# Files another user owns: a directory the caller can't write stands in for
# Postgres's. The docker stub plays the root container.
if [ "$(id -u)" = 0 ]; then
  echo "skip: root can delete anything  # strict-ok: needs a non-root user"
else
  seed_data
  chmod 500 "${root}/data/fixture/sub"
  : > "$STUB_LOG"
  STUB_ROOT_EMPTIES="${root}/data/fixture" addon_json remove fixture --delete-data --json
  unset STUB_ROOT_EMPTIES
  expect_rc "remove with files of another user" 0
  if [ ! -e "${root}/data/fixture" ]; then ok "remove deletes files of another user"; else bad "remove deletes files of another user"; fi
  if [ "$(grep -c '^run --rm --user 0:0' "$STUB_LOG")" = 1 ] \
    && logged "--network none --mount type=bind,source=${root}/data/fixture,target=/data --entrypoint find"; then
    ok "one root container ran, with only that directory mounted"
  else
    bad "one root container ran, with only that directory mounted"; cat "$STUB_LOG"
  fi
  seed_data
  chmod 500 "${root}/data/fixture/sub"
  DOCKER_FAIL_ROOT=1 addon_json remove fixture --delete-data --json
  unset DOCKER_FAIL_ROOT
  expect_rc "remove when the root container fails exits 4" 4
  r=0; json_ok "$out" error 'last["error"] == "command_failed" and last["step"] == "delete" and last["target"] == os.environ["TEST_ROOT"] + "/data/fixture"' || r=1
  check "a failed root container is command_failed at step delete" "$r"
  chmod 700 "${root}/data/fixture/sub"
fi

# disable --purge: one lock, one done line with action disable.
seed_data
addon_json disable fixture --purge --json
expect_rc "disable --purge --json" 0
r=0; json_ok "$out" "done" 'last["action"] == "disable" and sum(l["phase"] == "done" for l in lines) == 1 and ("delete","done") in steps' || r=1
check "disable --purge prints one done line, action disable" "$r"
if [ ! -e "${root}/data/fixture" ] && [ ! -e "${root}/data/addons/fixture" ]; then ok "disable --purge deletes the data paths"; else bad "disable --purge deletes the data paths"; fi

# Mount sources: enable creates them before compose starts anything. The
# mounted fixture has no required settings, so enable gets as far as `up`.
: > "$STUB_LOG"
STUB_LS_DIR="${root}/data/addons/mounted" addon enable mounted
expect_rc "enable mounted" 0
if logged "ls: config instances secrets "; then ok "enable creates config, instances and secrets before compose up"; else bad "enable creates config, instances and secrets before compose up"; cat "$STUB_LOG"; fi
if [ "$(mode_of "${root}/data/addons/mounted/secrets")" = 700 ]; then ok "the prepared secrets directory is 0700"; else bad "the prepared secrets directory is 0700"; fi

# HERMES_UID/GID on Linux: refused before any flag is written.
setenv() { sed "s/^$1=.*/$1=$2/" "${root}/.env" > "${root}/.env.new" && mv "${root}/.env.new" "${root}/.env"; }
addon_in '{"token":"tok3n-value","interval":60}' configure fixture
addon_in '{"host":"h","password":"s3cr3t-value"}' configure fixture --instance work
before="$(envval FIXTURE_ADDON_ENABLED)"
setenv HERMES_UID 4242
STUB_UNAME=Linux addon_json enable fixture --json
expect_rc "enable on Linux with a wrong HERMES_UID exits 2" 2
r=0; json_ok "$out" "error" 'last["error"] == "bad_input" and last["message"].startswith("HERMES_UID 4242 is not your user id ") and last["message"].endswith("; set HERMES_UID and HERMES_GID in .env") and steps == []' || r=1
check "the HERMES_UID refusal is bad_input with no steps" "$r"
if [ "$(envval FIXTURE_ADDON_ENABLED)" = "$before" ]; then ok "the refused enable leaves the flag alone"; else bad "the refused enable leaves the flag alone"; fi
setenv HERMES_UID "$(id -u)"
setenv HERMES_GID 4243
STUB_UNAME=Linux addon_json enable fixture --json
expect_rc "enable on Linux with a wrong HERMES_GID exits 2" 2
if grep -q 'HERMES_GID 4243 is not your user id' "$out"; then ok "the HERMES_GID refusal names the id"; else bad "the HERMES_GID refusal names the id"; fi
STUB_UNAME=Darwin addon_json enable fixture --json
expect_rc "the same ids are fine off Linux" 0
setenv HERMES_GID "$(id -g)"
STUB_UNAME=Linux addon_json enable fixture --json
expect_rc "matching ids pass on Linux" 0
# A service that runs as HERMES_UID in compose, with no manifest mounts
# (Bitwarden's broker, email-local's servers), gets the same check, and its
# store is created first.
addon disable toggled
rm -rf "${root}/data/addons/toggled"
setenv HERMES_UID 4242
STUB_UNAME=Linux addon_json enable toggled --json
expect_rc "enable of a HERMES_UID service on Linux with a wrong HERMES_UID exits 2" 2
if grep -q 'HERMES_UID 4242 is not your user id' "$out"; then ok "a HERMES_UID service without mounts is checked"; else bad "a HERMES_UID service without mounts is checked"; fi
if [ -d "${root}/data/addons/toggled/instances" ]; then ok "its store is prepared"; else bad "its store is prepared"; fi
setenv HERMES_UID "$(id -u)"
STUB_UNAME=Linux addon_json enable toggled --json
expect_rc "a HERMES_UID service passes with matching ids" 0

# A gated service whose gate is off is stopped after the start step.
addon_in '{"extra": false}' configure fixture
: > "$STUB_LOG"
addon enable fixture
expect_rc "enable with the gate off" 0
if logged "compose stop fixture-extra"; then ok "enable stops a gated service whose gate is off"; else bad "enable stops a gated service whose gate is off"; cat "$STUB_LOG"; fi
addon_json enable fixture --json
r=0; json_ok "$out" "done" '[s for s in steps if s[0] == "stop"] == [("stop","running"),("stop","done")] and steps.index(("stop","done")) < steps.index(("reload","running"))' || r=1
check "the stop step comes after start and before reload" "$r"
addon_in '{"extra": true}' configure fixture
: > "$STUB_LOG"
addon enable fixture
if logged "compose stop"; then bad "enable stops nothing when the gate is on"; cat "$STUB_LOG"; else ok "enable stops nothing when the gate is on"; fi

# The compose project and profiles reach every docker call as the caller set
# them. sync-profiles.sh rewrites COMPOSE_PROFILES in .env, not in the caller's
# environment, so the exported value stays. list --json alone adds --profile '*'.
export STUB_ENV_LOG="${tmp}/env.log"
: > "$STUB_ENV_LOG"
: > "$STUB_LOG"
export COMPOSE_PROJECT_NAME=callerproj COMPOSE_PROFILES=core,fixture
addon_json enable fixture --json
expect_rc "pass-through: enable" 0
addon_json_in '{"host":"h","password":"pw-value"}' connect fixture --instance passthru --json
expect_rc "pass-through: connect" 0
addon_json disconnect fixture --instance passthru --json
expect_rc "pass-through: disconnect" 0
addon_json disable fixture --purge --json
expect_rc "pass-through: disable --purge" 0
addon_json list --json
expect_rc "pass-through: list" 0
unset COMPOSE_PROJECT_NAME COMPOSE_PROFILES
unset STUB_ENV_LOG
want_env=' | COMPOSE_PROJECT_NAME=callerproj COMPOSE_PROFILES=core,fixture'
bad_env="$(grep -v -F -- "$want_env" "${tmp}/env.log" || true)"
if [ -z "$bad_env" ] && [ -s "${tmp}/env.log" ]; then ok "every docker call sees the caller's COMPOSE_PROJECT_NAME and COMPOSE_PROFILES"; else bad "every docker call sees the caller's COMPOSE_PROJECT_NAME and COMPOSE_PROFILES"; printf '%s\n' "$bad_env"; fi
for want in "compose run --rm -e HERMES_BOOTSTRAP_FORCE=1 hermes-api-bootstrap" "compose run --rm --no-deps -e HERMES_BOOTSTRAP_FORCE=1 hermes-browser-bootstrap"; do
  if grep -qxF -- "${want}${want_env}" "${tmp}/env.log"; then ok "pass-through: ${want##* }"; else bad "pass-through: ${want##* }"; fi
done
if grep -qxF -- "compose --profile * config --format json${want_env}" "${tmp}/env.log"; then ok "list runs config with --profile '*' and the same environment"; else bad "list runs config with --profile '*' and the same environment"; fi
if grep -qxF -- "volume rm callerproj_fixture_cache${want_env}" "${tmp}/env.log"; then ok "volume rm uses the caller's project name"; else bad "volume rm uses the caller's project name"; cat "${tmp}/env.log"; fi

# Every --json run ends with one error line, even before ev_init's usual
# failures. An invalid data root is command_failed and keeps exit 1.
set_env ASSISTANT_DATA_ROOT "${root}/data/hermes"
addon_json enable fixture --json
expect_rc "an invalid data root exits 1" 1
r=0; json_ok "$out" error 'len(lines) == 1 and last["error"] == "command_failed" and last["step"] is None and "data/hermes" in last["message"]' || r=1
check "an invalid data root under --json is one command_failed error line" "$r"
if grep -q '^error: ASSISTANT_DATA_ROOT must not be ./data/hermes' "$err"; then ok "an invalid data root names the problem on stderr"; else bad "an invalid data root names the problem on stderr"; sed 's/^/    /' "$err"; fi
addon list --json
expect_rc "list with an invalid data root still exits 1" 1
unset_env ASSISTANT_DATA_ROOT

# An unexpected exit (set -e) while enable's rollback is armed rolls back and
# prints a command_failed error line. The mktemp stub fails the hook's raw log.
cat > "${tmp}/bin/mktemp" <<'MKTEMP_EOF'
#!/bin/sh
if [ -n "${MKTEMP_FAIL:-}" ]; then
  case "$*" in *"/${MKTEMP_FAIL}."*) exit 1 ;; esac
fi
exec /usr/bin/mktemp "$@"
MKTEMP_EOF
chmod +x "${tmp}/bin/mktemp"
addon_in '{"token":"tok3n-value","interval":600}' configure fixture
addon_in '{"host":"h","password":"s3cr3t-value"}' configure fixture --instance work
addon disable fixture
cp "${root}/.env" "${tmp}/env.before"
export MKTEMP_FAIL=hook
addon_json enable fixture --reinit --json
expect_rc "an unexpected exit during enable exits 4" 4
r=0; json_ok "$out" error 'last["error"] == "command_failed" and last.get("rolledBack") is True and [l["phase"] for l in lines].count("error") == 1' || r=1
check "an unexpected exit during enable is one command_failed error line with rolledBack" "$r"
if cmp -s "${root}/.env" "${tmp}/env.before"; then ok "an unexpected exit during enable restores .env"; else bad "an unexpected exit during enable restores .env"; diff "${tmp}/env.before" "${root}/.env" | sed 's/^/    /'; fi
if [ ! -e "${root}/data/addons/.lock" ]; then ok "an unexpected exit releases the lock"; else bad "an unexpected exit releases the lock"; fi
addon enable fixture --reinit
expect_rc "an unexpected exit during enable without --json exits 4" 4
if grep -q '^error: ' "$out" && ! grep -q '^{' "$out"; then ok "without --json the unexpected exit prints error: and no JSON"; else bad "without --json the unexpected exit prints error: and no JSON"; sed 's/^/    /' "$out"; fi
unset MKTEMP_FAIL
rm -f "${tmp}/bin/mktemp"

# A staging file a killed connect left behind is removed by the next locked run.
mkdir -p "${root}/data/addons"
printf '{"password":"left-over"}' > "${root}/data/addons/.staging.Killed1"
addon_json disconnect hooked --instance nobody --json
expect_rc "a locked run with a left-over staging file" 2
no_staging "a locked run (left-over staging file)"

# A hook's done line: init's mcp names join enable's (each once, in order),
# and a string message from init, connect or disconnect reaches the done line,
# cleaned and redacted.
# shellcheck disable=SC2089,SC2090 # literal JSON text the fixture hook prints
export FIXTURE_DONE_EXTRA=',"mcp":["hooked-a","hooked-b","hooked-a"],"message":"created\tbudget\u001b[0m"'
addon_json enable hooked --reinit --json
unset FIXTURE_DONE_EXTRA
expect_rc "enable with an init hook reporting mcp and message" 0
r=0; json_ok "$out" "done" 'last["mcp"] == ["hooked-a","hooked-b"] and last["message"] == "created budget[0m" and last["account"] == "main"' || r=1
check "enable's done line carries the init hook's mcp names once each and its cleaned message" "$r"
# shellcheck disable=SC2089,SC2090 # literal JSON text the fixture hook prints
export FIXTURE_DONE_EXTRA=',"message":"signed in with s3cr3t-value"'
addon_json_in '{"host":"good.example.com","password":"s3cr3t-value"}' connect hooked --instance work --json
unset FIXTURE_DONE_EXTRA
expect_rc "connect with a hook message" 0
r=0; json_ok "$out" "done" 'last["message"] == "signed in with [redacted]" and last["mcp"] == ["fixture-work"]' || r=1
check "connect's done line carries the hook's message, redacted" "$r"
# shellcheck disable=SC2089,SC2090 # literal JSON text the fixture hook prints
export FIXTURE_DONE_EXTRA=',"message":"signed out"'
addon_json disconnect hooked --instance work --json
unset FIXTURE_DONE_EXTRA
expect_rc "disconnect with a hook message" 0
r=0; json_ok "$out" "done" 'last == {"phase":"done","id":"hooked","action":"disconnect","restart":[],"mcp":[],"message":"signed out"}' || r=1
check "disconnect's done line carries the hook's message" "$r"
# A hook's done line may carry "result" (CR 0026 R7b): kept are string,
# number and bool values under name-like keys, at most 32 of them.
# shellcheck disable=SC2089,SC2090 # literal JSON text the fixture hook prints
export FIXTURE_DONE_EXTRA=',"result":{"sync_id":"b-1","name":"Home\tbudget\u001b","count":3,"ratio":0.5,"ok":true,"nested":{"a":1},"list":[1],"nil":null,"Bad-Key":"x"}'
addon_json enable hooked --reinit --json
unset FIXTURE_DONE_EXTRA
expect_rc "enable with an init hook reporting a result" 0
r=0; json_ok "$out" "done" 'last["result"] == {"sync_id":"b-1","name":"Home budget","count":3,"ratio":0.5,"ok":True}' || r=1
check "enable's done line carries the init hook's result, filtered" "$r"
addon_json enable hooked --json
r=0; json_ok "$out" "done" '"result" not in last' || r=1
check "enable without an init run has no result" "$r"
# shellcheck disable=SC2089,SC2090 # literal JSON text the fixture hook prints
export FIXTURE_DONE_EXTRA=',"result":{"token":"s3cr3t-value","n":1}'
addon_json_in '{"host":"good.example.com","password":"s3cr3t-value"}' connect hooked --instance work --json
unset FIXTURE_DONE_EXTRA
expect_rc "connect with a hook result" 0
r=0; json_ok "$out" "done" 'last["result"] == {"token":"[redacted]","n":1}' || r=1
check "connect's done line carries the hook's result, redacted" "$r"
# shellcheck disable=SC2089,SC2090 # literal JSON text the fixture hook prints
export FIXTURE_DONE_EXTRA=',"result":{"gone":"x"}'
addon_json disconnect hooked --instance work --json
unset FIXTURE_DONE_EXTRA
r=0; json_ok "$out" "done" '"result" not in last' || r=1
check "disconnect's done line has no result" "$r"
hook_result() { python3 "${root}/scripts/lib/addon_cli.py" --addons-dir "$ADDONS_DIR" --data-root "${root}/data" hook-result hooked "$@" 2>&1 | sed -n 7p; }
if [ -z "$(printf '%s\n' '{"phase":"done","result":{"a":"x"}}' '{"phase":"error","error":"bad_slug"}' | hook_result 0)" ]; then ok "an error drops the result"; else bad "an error drops the result"; fi
if [ -z "$(printf '%s\n' '{"phase":"done","result":{"a":"x"}}' | hook_result 3)" ]; then ok "a non-zero exit drops the result"; else bad "a non-zero exit drops the result"; fi
if [ -z "$(printf '%s\n' '{"phase":"done","result":["a"]}' '{"phase":"done","result":{"n":NaN,"m":Infinity}}' | hook_result 0)" ]; then ok "a non-object result and non-finite numbers are dropped"; else bad "a non-object result and non-finite numbers are dropped"; fi
many="$(python3 -c 'import json; print(json.dumps({"phase":"done","result":{f"k{i}":i for i in range(40)}}))')"
if [ "$(printf '%s\n' "$many" | hook_result 0 | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')" = 32 ]; then ok "a result keeps at most 32 keys"; else bad "a result keeps at most 32 keys"; fi

# The built-in n8n add-on (CR 0020 R10), from the real addons/ directory.
# gpt-researcher belongs to it; gptr-mcp belongs to the GPT Researcher add-on
# and is never named.
saved_addons_dir="$ADDONS_DIR"
export ADDONS_DIR="${root}/addons"
# n8n-import is a one-shot because n8n depends on it in the real compose file.
cp "${REPO}/docker-compose.yml" "${root}/docker-compose.yml"
: > "$STUB_LOG"
addon_json enable n8n --json
expect_rc "enable n8n" 0
r=0; json_ok "$out" "done" 'last == {"phase":"done","id":"n8n","action":"enable","restart":[],"mcp":[]}' || r=1
check "enable n8n --json ends in done with no restart and no mcp" "$r"
n_imp="$(grep -n -x 'compose up --no-deps --exit-code-from n8n-import n8n-import' "$STUB_LOG" | head -1 | cut -d: -f1 || true)"
n_up="$(grep -n 'compose up -d --wait' "$STUB_LOG" | head -1 | cut -d: -f1 || true)"
if [ -n "$n_imp" ] && [ -n "$n_up" ] && [ "$n_imp" -lt "$n_up" ] \
  && grep 'compose up -d --wait' "$STUB_LOG" | grep -qw n8n \
  && grep 'compose up -d --wait' "$STUB_LOG" | grep -qw gpt-researcher \
  && ! grep 'up -d --wait' "$STUB_LOG" | grep -qF n8n-import; then
  ok "enable n8n runs n8n-import as a one-shot, then waits for n8n and gpt-researcher"
else
  bad "enable n8n runs n8n-import as a one-shot, then waits for n8n and gpt-researcher"; cat "$STUB_LOG"
fi
if logged gptr-mcp; then bad "enable n8n never names gptr-mcp"; cat "$STUB_LOG"; else ok "enable n8n never names gptr-mcp"; fi
if [ "$(envval AUTOMATION_ENABLED)" = 1 ]; then ok "enable n8n sets AUTOMATION_ENABLED=1"; else bad "enable n8n sets AUTOMATION_ENABLED=1"; fi

# Twenty's hooks name scripts/crm.sh, which validation needs to exist; list
# runs no hook, so an empty file stands in.
: > "${root}/scripts/crm.sh"
addon_json list --json
expect_rc "list --json over the real add-ons" 0
rm -f "${root}/scripts/crm.sh"
if python3 -c 'import json,sys; a={x["shortId"]: x for x in json.load(open(sys.argv[1]))}; sys.exit(0 if a["n8n"].get("postInstallMessage") == "Open http://localhost:5678 and create the owner account." and "postInstallMessage" not in a["gptr"] else 1)' "$out"; then
  ok "list --json carries n8n's postInstallMessage and none for an add-on without one"
else
  bad "list --json carries n8n's postInstallMessage and none for an add-on without one"
fi
if python3 -c 'import json,sys; a={x["shortId"]: x for x in json.load(open(sys.argv[1]))}; sys.exit(0 if a["twenty"].get("share", {}).get("levels", {}).get("read") == "ro" and "share" not in a["gptr"] else 1)' "$out"; then
  ok "list --json carries Twenty's share block and none for an add-on without one"
else
  bad "list --json carries Twenty's share block and none for an add-on without one"
fi

# Disabling n8n stops its three containers and leaves gptr-mcp running.
: > "$STUB_LOG"
addon_json disable n8n --json
expect_rc "disable n8n" 0
stop_line="$(grep -E '^compose stop ' "$STUB_LOG" | grep -vE 'neo4j' || true)"
for svc in n8n n8n-import gpt-researcher; do
  if printf '%s\n' "$stop_line" | grep -qw -- "$svc"; then ok "disable n8n stops $svc"; else bad "disable n8n stops $svc"; cat "$STUB_LOG"; fi
done
if logged gptr-mcp; then bad "disable n8n leaves gptr-mcp alone"; cat "$STUB_LOG"; else ok "disable n8n leaves gptr-mcp alone"; fi
if logged "stop searxng" || logged "stop search-gate"; then bad "disable n8n stops no search service"; else ok "disable n8n stops no search service"; fi
if [ "$(envval AUTOMATION_ENABLED)" = 0 ]; then ok "disable n8n sets AUTOMATION_ENABLED=0"; else bad "disable n8n sets AUTOMATION_ENABLED=0"; fi

# remove --delete-data: the three containers, then the two named volumes, one
# delete line per volume.
grep -vE '^N8N_(ENCRYPTION_KEY|USER_MANAGEMENT_JWT_SECRET)=' "${root}/.env" > "${root}/.env.new"
printf 'N8N_ENCRYPTION_KEY=n8n-key-fixture\nN8N_USER_MANAGEMENT_JWT_SECRET=n8n-jwt-fixture\n' >> "${root}/.env.new"
mv "${root}/.env.new" "${root}/.env"
: > "$STUB_LOG"
addon_json remove n8n --delete-data --json
expect_rc "remove n8n --delete-data" 0
# setup.sh generated these; a restored n8n_storage opens only with the same key.
if [ "$(envval N8N_ENCRYPTION_KEY) $(envval N8N_USER_MANAGEMENT_JWT_SECRET)" = "n8n-key-fixture n8n-jwt-fixture" ]; then ok "remove n8n --delete-data keeps its secrets in .env"; else bad "remove n8n --delete-data keeps its secrets in .env"; fi
r=0; json_ok "$out" "done" '[l.get("target") for l in lines if l["phase"] == "setup" and l["status"] == "done" and l["step"] == "delete"][:3] == [None, "n8n_storage", "gptr_outputs"]' || r=1
check "remove n8n prints a delete step for the containers, then one per volume" "$r"
rm_at="$(grep -n -x 'compose rm -f -s n8n-import n8n gpt-researcher' "$STUB_LOG" | head -1 | cut -d: -f1 || true)"
v1="$(grep -n -x 'volume rm fixtureproj_n8n_storage' "$STUB_LOG" | head -1 | cut -d: -f1 || true)"
v2="$(grep -n -x 'volume rm fixtureproj_gptr_outputs' "$STUB_LOG" | head -1 | cut -d: -f1 || true)"
if [ -n "$rm_at" ] && [ -n "$v1" ] && [ -n "$v2" ] && [ "$rm_at" -lt "$v1" ] && [ "$v1" -lt "$v2" ]; then
  ok "remove n8n removes the three containers, then each volume"
else
  bad "remove n8n removes the three containers, then each volume"; cat "$STUB_LOG"
fi
if logged gptr-mcp; then bad "remove n8n never names gptr-mcp"; else ok "remove n8n never names gptr-mcp"; fi
# connect --endpoint (CR 0044 R3), against the real Twenty manifest. A crm.sh
# stub logs every call: neither connect nor disconnect of an endpoint instance
# may run it.
cat > "${root}/scripts/crm.sh" <<'CRM_EOF'
#!/bin/sh
printf 'crm.sh %s\n' "$*" >> "${STUB_LOG}"
CRM_EOF
chmod +x "${root}/scripts/crm.sh"
TW_STORE="${root}/data/addons/twenty"
EP_JSON='{"access":"read","trust":"untrusted","ro":"ro-endpoint-secret"}'
: > "$STUB_LOG"
addon_json_in "$EP_JSON" connect twenty --instance shared-a --endpoint http://host.docker.internal:45123 --json
expect_rc "connect --endpoint" 0
r=0; json_ok "$out" "done" 'steps == [("register","running"),("register","done"),("reload","running"),("reload","done")] and last == {"phase":"done","id":"twenty","action":"connect","restart":[],"mcp":[]}' || r=1
check "connect --endpoint prints register and reload, no check, then done" "$r"
if python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])) == {"endpoint":"http://host.docker.internal:45123","access":"read","trust":"untrusted"} else 1)' "${TW_STORE}/instances/shared-a.json" \
  && [ -f "${TW_STORE}/secrets/shared-a.key_ro" ]; then ok "connect --endpoint writes the instance and its key"; else bad "connect --endpoint writes the instance and its key"; fi
if logged crm.sh; then bad "connect --endpoint never runs crm.sh"; cat "$STUB_LOG"; else ok "connect --endpoint never runs crm.sh"; fi
if grep -q ro-endpoint-secret "$out" "$err"; then bad "connect --endpoint prints no key value"; else ok "connect --endpoint prints no key value"; fi
no_staging "connect --endpoint"
addon_json_in "$EP_JSON" connect twenty --instance shared-a --endpoint http://host.docker.internal:45123 --json
expect_rc "connect --endpoint over an existing slug exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "exists"' || r=1
check "connect --endpoint over an existing slug is exists" "$r"
addon_json_in "$EP_JSON" connect twenty --instance shared-a --endpoint http://host.docker.internal:45124 --force --json
expect_rc "connect --endpoint --force" 0
r=0; json_ok "$out" "done" 'last["replaced"] is True' || r=1
check "connect --endpoint --force's done line has replaced" "$r"
if grep -q 45124 "${TW_STORE}/instances/shared-a.json"; then ok "connect --endpoint --force rewrites the endpoint"; else bad "connect --endpoint --force rewrites the endpoint"; fi
addon_json_in "$EP_JSON" connect gptr --instance shared-a --endpoint http://host.docker.internal:45123 --json
expect_rc "connect --endpoint on an add-on without share exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "bad_input"' || r=1
check "connect --endpoint on an add-on without share is bad_input" "$r"
addon_json_in "$EP_JSON" connect twenty --instance shared-b --endpoint 'http://u:p@h:1' --json
expect_rc "connect --endpoint with a user name exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "bad_input"' || r=1
check "connect --endpoint with a user name is bad_input" "$r"
if [ ! -e "${TW_STORE}/instances/shared-b.json" ]; then ok "a refused endpoint writes no instance"; else bad "a refused endpoint writes no instance"; fi
addon_json_in '{"ro":"ro-default-secret"}' connect twenty --instance shared-d --endpoint http://host.docker.internal:45125 --json
expect_rc "connect --endpoint with no access exits 0" 0
if python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d["access"]=="read" else 1)' "${TW_STORE}/instances/shared-d.json"; then ok "connect --endpoint defaults access to read"; else bad "connect --endpoint defaults access to read"; fi
addon_json_in '{"access":"write","ro":"ro-x-secret"}' connect twenty --instance shared-e --endpoint http://host.docker.internal:45126 --json
expect_rc "connect --endpoint write with no rw exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "bad_input"' || r=1
check "connect --endpoint write with no rw is bad_input" "$r"
addon_json_in '{"trust":"maybe","ro":"ro-x-secret"}' connect twenty --instance shared-e --endpoint http://host.docker.internal:45126 --json
expect_rc "connect --endpoint with trust maybe exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "bad_input"' || r=1
check "connect --endpoint with trust maybe is bad_input" "$r"
rm -f "${TW_STORE}/instances/shared-d.json" "${TW_STORE}"/secrets/shared-d.*
: > "$STUB_LOG"
addon_json disconnect twenty --instance shared-a --json
expect_rc "disconnect an endpoint instance" 0
r=0; json_ok "$out" "done" 'steps == [("register","running"),("register","done"),("reload","running"),("reload","done")] and last["action"] == "disconnect"' || r=1
check "disconnect of an endpoint instance prints register and reload, no check" "$r"
if [ ! -e "${TW_STORE}/instances/shared-a.json" ] && [ -z "$(find "${TW_STORE}" -path '*/secrets/shared-a.*' 2> /dev/null)" ]; then ok "disconnect removes the endpoint instance and its keys"; else bad "disconnect removes the endpoint instance and its keys"; fi
if logged crm.sh; then bad "disconnect of an endpoint instance skips crm.sh disconnect"; cat "$STUB_LOG"; else ok "disconnect of an endpoint instance skips crm.sh disconnect"; fi

# --endpoint with no value is a missing value, not an unknown option.
addon connect twenty --instance shared-g --endpoint
expect_rc "connect --endpoint with no value exits 2" 2
if grep -q -- "--endpoint needs a URL" "$out"; then ok "connect --endpoint with no value says it needs a URL"; else bad "connect --endpoint with no value says it needs a URL"; cat "$out"; fi
addon disable twenty --endpoint x
expect_rc "--endpoint on another command is an unknown option" 2
# remove --delete-data reloads Hermes when an endpoint instance goes with the
# data, or it stays registered.
addon_json_in "$EP_JSON" connect twenty --instance shared-f --endpoint http://host.docker.internal:45127 --json
expect_rc "connect an endpoint instance before remove" 0
: > "$STUB_LOG"
addon_json remove twenty --delete-data --json
expect_rc "remove twenty --delete-data with an endpoint instance" 0
if reloaded; then ok "remove --delete-data reloads hermes after deleting an endpoint instance"; else bad "remove --delete-data reloads hermes after deleting an endpoint instance"; cat "$STUB_LOG"; fi
if [ ! -e "${TW_STORE}/instances/shared-f.json" ]; then ok "remove --delete-data deletes the endpoint instance"; else bad "remove --delete-data deletes the endpoint instance"; fi
: > "$STUB_LOG"
addon_json remove twenty --delete-data --json
expect_rc "remove twenty --delete-data with no instance" 0
if reloaded; then bad "remove --delete-data with no endpoint instance doesn't reload"; else ok "remove --delete-data with no endpoint instance doesn't reload"; fi
: > "$STUB_LOG"

# instances and secret (CR 0044 R2), against the real Twenty manifest. Synthetic
# keys: neither command may print one except `secret` itself.
cp "${root}/.env" "${tmp}/env.before-instances"
grep -v '^TWENTY_MCP_ENABLED=' "${tmp}/env.before-instances" > "${root}/.env"
printf 'TWENTY_MCP_ENABLED=1\n' >> "${root}/.env"
mkdir -p "${TW_STORE}/instances" "${TW_STORE}/secrets"
printf '%s' '{"url":"https://crm.example.com","access":"write","local":false}' > "${TW_STORE}/instances/hosted.json"
printf '%s' '{"url":"https://ro.example.com","access":"read","local":false}' > "${TW_STORE}/instances/rdonly.json"
printf '%s' 'synthetic-rw-key-hosted' > "${TW_STORE}/secrets/hosted.key_rw"
printf '%s' 'synthetic-ro-key-hosted' > "${TW_STORE}/secrets/hosted.key_ro"
printf '%s' 'synthetic-ro-key-rdonly' > "${TW_STORE}/secrets/rdonly.key_ro"
: > "$STUB_LOG"
addon_json instances twenty --json
expect_rc "instances --json" 0
r=0; python3 -c 'import json,sys
rows = {}
for l in open(sys.argv[1]).read().splitlines():
    d = json.loads(l); rows[d["slug"]] = d
h, ro = rows["hosted"], rows["rdonly"]
sys.exit(0 if (sorted(rows) == ["hosted", "rdonly"] and h["url"] == "https://crm.example.com/mcp?mode=meta"
  and h["header"] == "Authorization" and h["scheme"] == "Bearer" and h["levels"] == {"ro": True, "rw": True}
  and h["on"] is True and h["trust"] == "trusted" and h["endpoint"] is False and h["access"] == "write"
  and ro["levels"] == {"ro": True, "rw": False} and ro["access"] == "read") else 1)' "$out" || r=1
check "instances --json prints one object per instance with url, header, scheme and levels" "$r"
if grep -q synthetic- "$out" "$err"; then bad "instances --json never prints a key"; else ok "instances --json never prints a key"; fi
if grep -q 'compose --profile \* config --format json' "$STUB_LOG"; then ok "instances reads compose config"; else bad "instances reads compose config"; cat "$STUB_LOG"; fi
printf '%s' '{"url":"http://nas:8080","access":"read","local":false}' > "${TW_STORE}/instances/nas.json"
addon_json instances twenty --json
if grep -q '"url":"http://nas:8080/mcp?mode=meta"' "$out"; then ok "instances leaves a dotless non-compose host unchanged"; else bad "instances leaves a dotless non-compose host unchanged"; cat "$out"; fi
export DOCKER_FAIL_CONFIG=1; addon_json instances twenty --json; unset DOCKER_FAIL_CONFIG
if grep -q '"slug":"nas".*"url":null' "$out"; then ok "instances gives null for a dotless host when compose config fails"; else bad "instances gives null for a dotless host when compose config fails"; cat "$out"; fi
rm -f "${TW_STORE}/instances/nas.json"
addon_json instances twenty
expect_rc "instances without --json is a usage error" 2
addon_json instances gptr --json
expect_rc "instances for an add-on without instances prints nothing and exits 0" 0
if [ ! -s "$out" ]; then ok "instances for an add-on without instances is empty"; else bad "instances for an add-on without instances is empty"; fi

: > "$STUB_LOG"
rc=0
"$BASH_UNDER_TEST" "${root}/scripts/addon.sh" secret twenty --instance hosted --level rw < /dev/null > "${tmp}/sec.out" 2> "${tmp}/sec.err" || rc=$?
if [ "$rc" = 0 ] && [ "$(cat "${tmp}/sec.out")" = synthetic-rw-key-hosted ] && [ "$(wc -c < "${tmp}/sec.out" | tr -d ' ')" = 23 ]; then ok "secret prints the key with no newline"; else bad "secret prints the key with no newline: rc=$rc"; fi
if [ ! -s "${tmp}/sec.err" ]; then ok "secret writes nothing to stderr"; else bad "secret writes nothing to stderr"; fi
# sec_refused LABEL ARGS...: exit 2, empty stdout, a reason on stderr, no key text.
sec_refused() {
  label="$1"
  shift
  rc=0
  "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" secret "$@" < /dev/null > "${tmp}/sec.out" 2> "${tmp}/sec.err" || rc=$?
  if [ "$rc" = 2 ] && [ ! -s "${tmp}/sec.out" ] && [ -s "${tmp}/sec.err" ] && ! grep -q synthetic- "${tmp}/sec.err"; then ok "secret refuses ${label}"; else bad "secret refuses ${label}: rc=$rc"; cat "${tmp}/sec.out" "${tmp}/sec.err"; fi
}
sec_refused "a level with no key" twenty --instance rdonly --level rw
sec_refused "an unknown slug" twenty --instance nosuch --level ro
sec_refused "an add-on without share" gptr --instance hosted --level ro
sec_refused "a bad level" twenty --instance hosted --level admin
sec_refused "a bad slug" twenty --instance '../hosted' --level ro
if grep -q synthetic- "$STUB_LOG"; then bad "secret never reaches the docker log"; else ok "secret never reaches the docker log"; fi
if grep -rq synthetic- "${root}/data/addons/.log" "${root}/data/addons/"*.log 2> /dev/null; then bad "secret leaves no value in the add-on logs"; else ok "secret leaves no value in the add-on logs"; fi
cp "${tmp}/env.before-instances" "${root}/.env"
rm -f "${TW_STORE}/instances/hosted.json" "${TW_STORE}/instances/rdonly.json" "${TW_STORE}"/secrets/hosted.* "${TW_STORE}/secrets/rdonly.key_ro"

# share, urls and token secrets (Actual), against the real Actual manifest.
AC_STORE="${root}/data/addons/actual"
mkdir -p "${AC_STORE}/instances" "${AC_STORE}/share"
# Validation needs the hook script to exist; no hook runs here.
: > "${root}/scripts/budget.sh"
cp "${root}/.env" "${tmp}/env.before-actual"
printf 'ACTUAL_MCP_ENABLED=1\nACTUAL_HOST_PORTS_ENABLED=1\n' >> "${root}/.env"
printf '%s' '{"server":"https://actual.example.com","sync_id":"sync-a"}' > "${AC_STORE}/instances/bud.json"
printf '%s' '{"server":"https://actual.example.com","sync_id":"sync-b","bind":{"default":"rw"}}' > "${AC_STORE}/instances/wr.json"
printf '%s\n' 'synthetic-ro-token' > "${AC_STORE}/share/ro.token"
cat > "${tmp}/compose-actual.json" << 'JSON'
{"services": {
  "actual-mcp-ro-share": {"image": "x", "ports": [{"target": 3000, "published": "5007", "host_ip": "127.0.0.1"}]},
  "actual-mcp-rw-share": {"image": "x", "ports": [{"target": 3000, "published": "5008", "host_ip": "127.0.0.1"}]},
  "actual-mcp-ro": {"image": "x"}, "actual-mcp-rw": {"image": "x"}}}
JSON
export COMPOSE_CONFIG_FILE="${tmp}/compose-actual.json"
# The copied .env may already have ACTUAL_* lines and the first line for a
# name wins, so the lines are rewritten rather than appended to.
set_actual_env() { # ACTUAL_HOST_PORTS_ENABLED value
  sed -i.bak -e "s/^ACTUAL_HOST_PORTS_ENABLED=.*/ACTUAL_HOST_PORTS_ENABLED=$1/" -e 's/^ACTUAL_MCP_ENABLED=.*/ACTUAL_MCP_ENABLED=1/' "${root}/.env" && rm -f "${root}/.env.bak"
}
set_actual_env 1
addon_json instances actual --json
expect_rc "instances actual --json" 0
r=0; python3 -c 'import json,sys
rows = {}
for l in open(sys.argv[1]).read().splitlines():
    d = json.loads(l); rows[d["slug"]] = d
b, w = rows["bud"], rows["wr"]
sys.exit(0 if (b["urls"] == {"ro": "http://127.0.0.1:5007/bud/mcp", "rw": None} and b["url"] == b["urls"]["ro"]
  and w["urls"] == {"ro": "http://127.0.0.1:5007/wr/mcp", "rw": "http://127.0.0.1:5008/wr/mcp"} and w["url"] == w["urls"]["rw"]
  and b["header"] == "Authorization" and b["scheme"] == "Bearer"
  and b["levels"] == {"ro": True, "rw": False} and w["levels"] == {"ro": True, "rw": False}) else 1)' "$out" || r=1
check "instances actual --json gives per-level host URLs, share.auth header and token levels" "$r"
if grep -q synthetic- "$out" "$err"; then bad "instances actual --json never prints a token"; else ok "instances actual --json never prints a token"; fi
addon_json instances twenty --json
if python3 -c 'import json,sys
for l in open(sys.argv[1]).read().splitlines():
    d = json.loads(l)
    assert d["urls"] == {"ro": d["url"], "rw": d["url"]}' "$out"; then ok "instances twenty --json: urls equal url at both levels"; else bad "instances twenty --json: urls equal url at both levels"; fi

# hostPorts in list --json: on while the gate flag is 1, null while 0, absent
# for an add-on without share.listen; token files are named, never read. The
# copied .env already has ACTUAL_* lines, and the first line for a name wins,
# so the lines are rewritten rather than appended to.
set_actual_env 1
addon_json list --json
expect_rc "list --json with Actual's host ports on" 0
r=0; python3 -c 'import json,sys,os
a = {x["shortId"]: x for x in json.load(open(sys.argv[1]))}
store = os.path.realpath(sys.argv[2])
hp = a["actual"]["hostPorts"]
sys.exit(0 if (hp == {"ro": {"port": 5007, "tokenFile": store + "/share/ro.token"},
                      "rw": {"port": 5008, "tokenFile": store + "/share/rw.token"}}
               and "hostPorts" not in a["twenty"] and "hostPorts" not in a["gptr"]) else 1)' "$out" "$AC_STORE" || r=1
check "list --json gives Actual's hostPorts and none for add-ons without share.listen" "$r"
r=0; python3 -c 'import json,sys
a = {x["shortId"]: x for x in json.load(open(sys.argv[1]))}
sys.exit(0 if a["actual"]["share"]["listenSetting"] == "host_ports"
         and "listenSetting" not in a["twenty"]["share"] else 1)' "$out" || r=1
check "list --json names Actual's listenSetting (CR 0053)" "$r"
if grep -q synthetic- "$out" "$err"; then bad "list --json never prints a token"; else ok "list --json never prints a token"; fi
set_actual_env 0
addon_json list --json
r=0; python3 -c 'import json,sys
a = {x["shortId"]: x for x in json.load(open(sys.argv[1]))}
sys.exit(0 if "hostPorts" in a["actual"] and a["actual"]["hostPorts"] is None else 1)' "$out" || r=1
check "list --json gives hostPorts null while ACTUAL_HOST_PORTS_ENABLED is 0" "$r"
# The compose config still publishes the fronts (--profile '*'), but with the
# gate at 0 nothing serves those ports.
addon_json instances actual --json
r=0; python3 -c 'import json,sys
rows = [json.loads(l) for l in open(sys.argv[1]).read().splitlines()]
sys.exit(0 if rows and all(d["url"] is None and d["urls"] == {"ro": None, "rw": None}
                           and d["levels"] == {"ro": False, "rw": False} for d in rows) else 1)' "$out" || r=1
check "instances actual --json gives null URLs and no levels while the gate is 0" "$r"
set_actual_env 1

sec_run() {
  rc=0
  "$BASH_UNDER_TEST" "${root}/scripts/addon.sh" secret "$@" < /dev/null > "${tmp}/sec.out" 2> "${tmp}/sec.err" || rc=$?
}
sec_run actual --instance bud --level ro
if [ "$rc" = 0 ] && [ "$(cat "${tmp}/sec.out")" = synthetic-ro-token ] && [ "$(wc -c < "${tmp}/sec.out" | tr -d ' ')" = 18 ]; then ok "secret actual prints the ro token with no newline"; else bad "secret actual prints the ro token with no newline: rc=$rc"; fi
sec_run actual --instance bud --level rw
if [ "$rc" = 2 ] && [ ! -s "${tmp}/sec.out" ]; then ok "secret actual refuses a level whose token file is missing or not served"; else bad "secret actual refuses a missing token: rc=$rc"; fi
printf '%s' 'synthetic-rw-token' > "${AC_STORE}/share/rw.token"
sec_run actual --instance bud --level rw
if [ "$rc" = 2 ] && [ ! -s "${tmp}/sec.out" ]; then ok "secret actual refuses rw for a budget not served on rw"; else bad "secret actual refuses rw for a budget not served on rw: rc=$rc"; fi
sec_run actual --instance wr --level rw
if [ "$rc" = 0 ] && [ "$(cat "${tmp}/sec.out")" = synthetic-rw-token ]; then ok "secret actual prints the rw token for a budget bound rw"; else bad "secret actual prints the rw token for a budget bound rw: rc=$rc"; fi
sec_run actual --instance nosuch --level ro
if [ "$rc" = 2 ] && [ ! -s "${tmp}/sec.out" ]; then ok "secret actual refuses an unknown slug"; else bad "secret actual refuses an unknown slug: rc=$rc"; fi

addon_in '{"share":"rw"}' configure actual --instance bud
expect_rc "configure actual --instance share rw" 0
if python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("share") == "rw" else 1)' "${AC_STORE}/instances/bud.json"; then ok "configure stores share rw"; else bad "configure stores share rw"; fi
addon_json instances actual --json
if python3 -c 'import json,sys
rows = {json.loads(l)["slug"]: json.loads(l) for l in open(sys.argv[1]).read().splitlines()}
b = rows["bud"]
sys.exit(0 if b["urls"]["rw"] == "http://127.0.0.1:5008/bud/mcp" and b["levels"]["rw"] is True and b["url"] == b["urls"]["ro"] else 1)' "$out"; then ok "share rw serves the budget on the rw listener"; else bad "share rw serves the budget on the rw listener"; cat "$out"; fi
sec_run actual --instance bud --level rw
if [ "$rc" = 0 ] && [ "$(cat "${tmp}/sec.out")" = synthetic-rw-token ]; then ok "secret actual prints the rw token once share is rw"; else bad "secret actual prints the rw token once share is rw: rc=$rc"; fi
addon_in '{"share":null}' configure actual --instance bud
expect_rc "configure actual --instance share null" 0
if python3 -c 'import json,sys; sys.exit(0 if "share" not in json.load(open(sys.argv[1])) and json.load(open(sys.argv[1]))["sync_id"] == "sync-a" else 1)' "${AC_STORE}/instances/bud.json"; then ok "configure share null removes the field and keeps the rest"; else bad "configure share null removes the field and keeps the rest"; fi
addon_in '{"share":"ro"}' configure actual --instance bud
expect_rc "configure actual share ro is refused" 2
printf '%s' '{"url":"https://crm.example.com","access":"write","local":false}' > "${TW_STORE}/instances/tw.json"
addon_in '{"share":"rw"}' configure twenty --instance tw
expect_rc "configure twenty share rw is refused" 2
r=0; grep -q "share" "$out" || r=1
check "the refusal names share" "$r"
addon_in '{"share":null}' configure twenty --instance tw
expect_rc "configure twenty share null is refused too" 2
rm -f "${TW_STORE}/instances/tw.json"
unset COMPOSE_CONFIG_FILE
cp "${tmp}/env.before-actual" "${root}/.env"
rm -rf "${AC_STORE}"
rm -f "${root}/scripts/budget.sh"

# connect --endpoint for Actual (CR 0052 R1): share.auth names the header, the
# credentials go to secrets/<slug>.endpoint_ro and endpoint_rw, and Actual's
# budget.sh hook never runs. The add-on is not enabled.
cat > "${root}/scripts/budget.sh" <<'BUDGET_EOF'
#!/bin/sh
printf 'budget.sh %s\n' "$*" >> "${STUB_LOG}"
BUDGET_EOF
chmod +x "${root}/scripts/budget.sh"
export COMPOSE_CONFIG_FILE="${tmp}/compose-actual.json"
: > "$STUB_LOG"
addon_json_in '{"access":"read","trust":"untrusted","ro":"synthetic-ep-ro"}' connect actual --instance shared-a --endpoint http://host.docker.internal:45123 --json
expect_rc "connect actual --endpoint with Actual not enabled" 0
r=0; json_ok "$out" "done" 'steps == [("register","running"),("register","done"),("reload","running"),("reload","done")] and last["action"] == "connect"' || r=1
check "connect actual --endpoint prints register and reload, then done" "$r"
if python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])) == {"endpoint":"http://host.docker.internal:45123","access":"read","trust":"untrusted"} else 1)' "${AC_STORE}/instances/shared-a.json" \
  && [ "$(cat "${AC_STORE}/secrets/shared-a.endpoint_ro")" = synthetic-ep-ro ]; then ok "connect actual --endpoint writes the instance and endpoint_ro"; else bad "connect actual --endpoint writes the instance and endpoint_ro"; fi
if logged budget.sh; then bad "connect actual --endpoint never runs budget.sh"; cat "$STUB_LOG"; else ok "connect actual --endpoint never runs budget.sh"; fi
no_staging "connect actual --endpoint"
plan="$(python3 "${REPO}/scripts/lib/addon_manifest.py" instances-plan "${root}/addons" "${root}/data/addons" default 2>&1 || true)"
r=0; printf '%s\n' "$plan" | grep -q '^budget-shared-a|[^|]*|1|http://host.docker.internal:45123|BUDGET_SHARED_A_KEY|[^|]*shared-a.endpoint_ro|.*|Authorization|Bearer|.*|untrusted$' || r=1
check "the plan registers budget-shared-a at the endpoint with Bearer and untrusted" "$r"
# secret on a shared budget prints its own credential, never this stack's token.
mkdir -p "${AC_STORE}/share"
printf 'synthetic-own-token' > "${AC_STORE}/share/ro.token"
sec_run actual --instance shared-a --level ro
if [ "$rc" = 0 ] && [ "$(cat "${tmp}/sec.out")" = synthetic-ep-ro ]; then ok "secret actual on a shared budget prints its own ro credential"; else bad "secret actual on a shared budget prints its own ro credential: rc=$rc"; fi
sec_run actual --instance shared-a --level rw
if [ "$rc" = 2 ] && [ ! -s "${tmp}/sec.out" ]; then ok "secret actual on a read-only share has no rw key"; else bad "secret actual on a read-only share has no rw key: rc=$rc"; fi
rm -rf "${AC_STORE}/share"
addon_json_in '{"access":"write","ro":"synthetic-ep-ro"}' connect actual --instance shared-b --endpoint http://host.docker.internal:45124 --json
expect_rc "connect actual --endpoint write without rw exits 2" 2
r=0; json_ok "$out" error 'last["error"] == "bad_input"' || r=1
check "connect actual --endpoint write without rw is bad_input" "$r"
addon_json_in '{"access":"write","ro":"synthetic-ep-ro","rw":"synthetic-ep-rw","bind":{"default":"rw","browser":"rw"}}' connect actual --instance shared-b --endpoint http://host.docker.internal:45124 --json
expect_rc "connect actual --endpoint write with rw and a bind" 0
plan="$(python3 "${REPO}/scripts/lib/addon_manifest.py" instances-plan "${root}/addons" "${root}/data/addons" default 2>&1 || true)"
r=0; printf '%s\n' "$plan" | grep -q '^budget-shared-b|[^|]*|1|http://host.docker.internal:45124|BUDGET_SHARED_B_KEY|[^|]*shared-b.endpoint_rw|' || r=1
check "a write endpoint bound rw registers with the rw credential" "$r"
if printf '%s\n' "$plan" | grep -q synthetic-; then bad "the plan's lines hold no credential"; else ok "the plan's lines hold no credential"; fi
addon_json_in '{"access":"read","ro":"synthetic-ep-ro","bind":{"nobody":"rw"}}' connect actual --instance shared-c --endpoint http://host.docker.internal:45125 --json
expect_rc "connect actual --endpoint with a bad bind exits 2" 2
addon_json instances actual --json
expect_rc "instances actual --json with endpoint instances" 0
r=0; python3 -c 'import json,sys
rows = {json.loads(l)["slug"]: json.loads(l) for l in open(sys.argv[1]).read().splitlines()}
a, b = rows["shared-a"], rows["shared-b"]
sys.exit(0 if (a["endpoint"] is True and a["urls"] == {"ro": a["url"], "rw": a["url"]} and a["url"] == "http://127.0.0.1:45123"
  and a["access"] == "read" and a["levels"] == {"ro": True, "rw": False}
  and b["access"] == "write" and b["levels"] == {"ro": True, "rw": True} and b["header"] == "Authorization") else 1)' "$out" || r=1
check "instances actual --json lists the endpoint instances with urls equal to url, access and levels" "$r"
if grep -rq synthetic-ep "$out" "$err" "${root}/data/addons/"*.log "${root}/data/addons/.log" 2> /dev/null; then bad "no credential reaches the output or the add-on logs"; else ok "no credential reaches the output or the add-on logs"; fi
: > "$STUB_LOG"
addon_json disconnect actual --instance shared-a --json
expect_rc "disconnect actual endpoint instance" 0
if [ ! -e "${AC_STORE}/instances/shared-a.json" ] && [ -z "$(find "${AC_STORE}" -path '*/secrets/shared-a.*' 2> /dev/null)" ]; then ok "disconnect removes the Actual endpoint instance and its credentials"; else bad "disconnect removes the Actual endpoint instance and its credentials"; fi
if logged budget.sh; then bad "disconnect of an Actual endpoint skips budget.sh"; cat "$STUB_LOG"; else ok "disconnect of an Actual endpoint skips budget.sh"; fi
unset COMPOSE_CONFIG_FILE
rm -rf "${AC_STORE}"
rm -f "${root}/scripts/budget.sh"

# The built-in home-assistant add-on runs no service: enabling and disabling it
# set the flag and reload Hermes, and start, build and stop nothing.
export ADDONS_DIR="${root}/addons"
for action in enable disable; do
  : > "$STUB_LOG"
  addon_json "$action" home-assistant --json
  expect_rc "$action home-assistant" 0
  if grep -Eq '^compose (.* )?(up|build|stop)( |$)' "$STUB_LOG"; then
    bad "$action home-assistant makes no compose up, build or stop call"; cat "$STUB_LOG"
  else
    ok "$action home-assistant makes no compose up, build or stop call"
  fi
  if reloaded; then ok "$action home-assistant reloads hermes"; else bad "$action home-assistant reloads hermes"; cat "$STUB_LOG"; fi
  want=1
  [ "$action" = enable ] || want=0
  if [ "$(envval HOME_ASSISTANT_ENABLED)" = "$want" ]; then ok "$action sets HOME_ASSISTANT_ENABLED=$want"; else bad "$action sets HOME_ASSISTANT_ENABLED=$want"; fi
done

export ADDONS_DIR="$saved_addons_dir"
cp "${REPO}/scripts/fixtures/addons-cli/docker-compose.yml" "${root}/docker-compose.yml"

finish "all addon.sh checks passed"
