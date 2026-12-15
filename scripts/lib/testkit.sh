# Pass/fail and bootstrap helpers for the shell tests in scripts/. POSIX sh,
# and safe under /bin/bash 3.2. Source it after `set -eu`:
#
#   . "${ROOT}/scripts/lib/testkit.sh"
#
# A failure prints `FAIL <message>` to stderr, as scripts/lib/testkit.py does.

# SIGTERM (run-tests.py stopping a test) becomes `exit 143`, so the test's EXIT
# trap still cleans up. bash runs EXIT traps on a fatal signal, but dash, which
# is /bin/sh on Debian and Ubuntu, does not. A test may replace this trap.
trap 'exit 143' TERM

# compose_cat ROOT: the text of every compose file that defines the stack's
# services, docker-compose.yml then addons/<id>/compose.yml in id order (the
# list scripts/lib/compose_text.py's compose_files gives).
compose_cat() {
  cat "$1/docker-compose.yml"
  for _compose_f in "$1"/addons/*/compose.yml; do
    if [ -f "$_compose_f" ]; then printf '\n'; cat "$_compose_f"; fi
  done
}

# fail MESSAGE: report and exit 1.
fail() {
  printf 'FAIL %s\n' "$1" >&2
  exit 1
}

# A test that should report every check before it stops counts its failures
# instead of exiting on the first one:
#
#   [ "$got" = "$want" ] && ok "MESSAGE" || bad "MESSAGE (got $got)"
#   ...
#   finish "OK name"
#
# ok MESSAGE prints `ok: MESSAGE` to stdout. bad MESSAGE prints
# `FAIL MESSAGE` to stderr and adds one to tk_failed. A bad inside a subshell
# (a pipeline into `while`, $(...)) can't reach the counter, so call it from
# the test's own shell.
tk_failed=0
ok() {
  printf 'ok: %s\n' "$1"
}
bad() {
  printf 'FAIL %s\n' "$1" >&2
  tk_failed=$((tk_failed + 1))
}

# finish [MESSAGE]: exits 1 with `N check(s) failed` on stderr when bad ran,
# as testkit.py's Checks.finish does; otherwise prints MESSAGE, if given, and
# returns 0 so the test can go on.
finish() {
  if [ "$tk_failed" -gt 0 ]; then
    printf '%s check(s) failed\n' "$tk_failed" >&2
    exit 1
  fi
  if [ "$#" -gt 0 ]; then printf '%s\n' "$1"; fi
}

# mode_of PATH: PATH's permission bits in octal, such as 600. GNU stat first,
# then BSD stat (macOS).
mode_of() {
  stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"
}

# soft_skip MESSAGE: leaves out a check this machine can't run (a missing tool
# or image) with a `skip: MESSAGE` line, and the test goes on. Under
# `run-tests.py --strict`, which sets TESTS_STRICT=1, it fails instead, so a
# CI job can't pass without the check. A skip that is fine even then prints
# its own line ending in `# strict-ok: REASON` (see scripts/tests.manifest).
soft_skip() {
  if [ "${TESTS_STRICT:-}" = 1 ]; then
    fail "skipped under --strict: $1"
  fi
  printf 'skip: %s\n' "$1"
}

# fn_source FILE NAME: prints the definition of shell function NAME in FILE,
# from `NAME() {` at the start of a line to the first `}` line. Fails when
# FILE has no such function.
fn_source() {
  # The range is built in a variable: bash 3.2 (macOS /bin/sh) brace-expands
  # {/,/^} inside a quoted "$(sed ...)" that nests a second quoted string.
  _tk_range='/^'"$2"'() {/,/^}/p'
  _tk_src="$(sed -n "$_tk_range" "$1")"
  [ -n "$_tk_src" ] || fail "$2 missing from $1"
  printf '%s\n' "$_tk_src"
}

# load_fns FILE NAME...: defines each named function from FILE in this shell,
# so a test can call the real code (usually the bootstrap's). Fails when one
# is missing.
load_fns() {
  _tk_file="$1"
  shift
  for _tk_fn in "$@"; do
    # fn_source reports a missing function, but its exit only leaves the
    # $(...) subshell, so exit here too.
    _tk_def="$(fn_source "$_tk_file" "$_tk_fn")" || exit 1
    eval "$_tk_def"
    command -v "$_tk_fn" >/dev/null 2>&1 || fail "$_tk_fn missing from $_tk_file"
  done
}

# assert_json_lines FILE [done|error]: every line of FILE is a JSON object
# whose "phase" is setup, pull, done or error, with exactly one done or error
# line and it last. With the second argument, that last line's phase must
# equal it. Fails otherwise. Uses the host python3.
assert_json_lines() {
  _tk_msg="$(python3 -c '
import json, sys
lines = open(sys.argv[1]).read().split("\n")
if lines and lines[-1] == "":
    lines.pop()
if not lines:
    print("no lines"); sys.exit(1)
final = 0
for n, line in enumerate(lines, 1):
    try:
        o = json.loads(line)
    except ValueError:
        print("line %d is not JSON: %s" % (n, line)); sys.exit(1)
    if not isinstance(o, dict) or not isinstance(o.get("phase"), str):
        print("line %d has no string phase: %s" % (n, line)); sys.exit(1)
    if o["phase"] not in ("setup", "pull", "done", "error"):
        print("line %d has phase %s" % (n, o["phase"])); sys.exit(1)
    if o["phase"] in ("done", "error"):
        final += 1
        if n != len(lines):
            print("line %d is %s but is not last" % (n, o["phase"])); sys.exit(1)
if final != 1:
    print("want one done or error line, got %d" % final); sys.exit(1)
want = sys.argv[2] if len(sys.argv) > 2 else ""
if want and json.loads(lines[-1])["phase"] != want:
    print("last line is %s, want %s" % (json.loads(lines[-1])["phase"], want)); sys.exit(1)
' "$1" "${2:-}")" || fail "assert_json_lines $1: ${_tk_msg}"
}

# registration_harness [ADDON...]: sets up a test of the bootstrap's add-on MCP
# registration. It loads register_addon_mcp_servers and the plan functions it
# calls from compose/hermes/bootstrap-api-profile.sh, and stubs every writer
# they reach. ADDONS_DIR is a temp folder holding only the named add-ons'
# manifests, or the repo's addons/ when none is named. REG_TMP is the temp
# folder; the test removes it in its own EXIT trap.
#
# Each stubbed call is recorded on its own line, an empty profile as default:
#   register:PROFILE:KEY:TITLE:URL:TIMEOUT:TOOLS
#   bearer:PROFILE:KEY:URL:ENV_KEY:TIMEOUT:HEADER SCHEME
#   headers:PROFILE:KEY:URL:TIMEOUT:HEADERS:TOOLS
#   drop:PROFILE:KEY:URL                (KEY empty: any entry at URL)
#   set:PROFILE:PATH=VALUE
#   pin:PROFILE:KEY:TOOLS
#   env:PROFILE:NAME=VALUE  unenv:PROFILE:NAME
#   trust:PROFILE:KEY:VALUE  reconcile:PROFILE:ARGS
#   kw:PROFILE:KEY:JSON                 (only with REG_KEYWORDS=1)
#
# `run PROFILE` calls register_addon_mcp_servers. `got [ERE]` puts the lines
# recorded since the last `got` in $calls, keeping only lines matching ERE
# when given. The stubs write to a file because the bootstrap reads its plan
# in a pipeline, whose subshell can't set the test's variables.
registration_harness() {
  REG_TMP="$(mktemp -d)"
  ADDON_MANIFEST_PY="${ROOT}/scripts/lib/addon_manifest.py"
  if [ "$#" -gt 0 ]; then
    ADDONS_DIR="${REG_TMP}/addons"
    for _tk_addon in "$@"; do
      mkdir -p "${ADDONS_DIR}/${_tk_addon}"
      cp "${ROOT}/addons/${_tk_addon}/addon.json" "${ADDONS_DIR}/${_tk_addon}/addon.json" \
        || fail "addons/${_tk_addon}/addon.json not found"
    done
  else
    ADDONS_DIR="${ROOT}/addons"
  fi
  : > "${REG_TMP}/record"
  load_fns "${ROOT}/compose/hermes/bootstrap-api-profile.sh" \
    addon_mcp_plan addon_mcp_pin_args register_addon_mcp_servers mcp_tool_name

  log() { :; }
  _tk_rec() { printf '%s\n' "$1" >> "${REG_TMP}/record"; }
  profile_env_file() { printf '%s/env/%s.env\n' "$REG_TMP" "${1:-default}"; }
  caldav_profile_env_file() { profile_env_file "$@"; }
  register_mcp_server() {
    _tk_rec "register:${1:-default}:$2:$3:$4:$5:$(shift 5; echo "$*")"
  }
  write_bearer_mcp_entry() {
    _tk_rec "bearer:${1:-default}:$2:$3:$4:$5:${6:-} ${7:-}"
  }
  write_headers_mcp_entry() {
    _tk_rec "headers:${1:-default}:$2:$3:$4:$5:$(shift 5; echo "$*")"
  }
  drop_mcp_entries_for_url() { _tk_rec "drop:${1:-default}:$2:$3"; }
  hermes_config_set() { _tk_rec "set:${1:-default}:$2=$3"; }
  pin_mcp_tools() { _tk_rec "pin:${1:-default}:$2:$(shift 2; echo "$*")"; }
  upsert_env() { _tk_rec "env:$(basename "$1" .env):$2=$3"; }
  remove_env_key() { _tk_rec "unenv:$(basename "$1" .env):$2"; }
  set_mcp_trust() { _tk_rec "trust:${1:-default}:$2:$3"; }
  reconcile_addon_instance_servers() { _tk_rec "reconcile:${1:-default}:$(shift; echo "$*")"; }
  write_mcp_search_keywords() {
    [ "${REG_KEYWORDS:-0}" = 1 ] || return 0
    _tk_rec "kw:${1:-default}:$2:$3"
  }
  run() { register_addon_mcp_servers "$1" > /dev/null; }
  got() {
    calls="$(cat "${REG_TMP}/record")"
    : > "${REG_TMP}/record"
    if [ -n "${1:-}" ]; then
      calls="$(printf '%s\n' "$calls" | grep -E "$1" || true)"
    fi
  }
}

# expect_calls MESSAGE [LINE...]: fails with MESSAGE unless $calls (from
# `got`) is exactly LINE..., in order. No LINE means nothing was recorded.
expect_calls() {
  _tk_msg="$1"
  shift
  _tk_want=""
  for _tk_line in "$@"; do
    _tk_want="${_tk_want}${_tk_want:+
}${_tk_line}"
  done
  [ "$calls" = "$_tk_want" ] || fail "${_tk_msg}; got: $(printf '%s' "$calls" | tr '\n' ';')"
}

# testkit_stack DIR SCRIPT [EXTRA...]: makes DIR a scratch stack root that
# holds SCRIPT (a path from the repo root, such as scripts/addon.sh) and each
# EXTRA (a file or folder, also from the repo root), with what they need in
# turn: every file a shell file sources, every .../scripts/*.py or
# .../scripts/lib/*.py path it names (a scripts/lib file may name a sibling
# as /NAME.py), and every scripts/lib module a Python file imports. Scripts a
# shell file only runs are not followed; pass them as EXTRA. Everything keeps
# its path. Fails when a file is missing or a source line can't be resolved.
# The repo root is $REPO, else $ROOT. Uses the host python3.
testkit_stack() {
  _tk_repo="${REPO:-${ROOT:-}}"
  [ -n "$_tk_repo" ] || fail "testkit_stack: set REPO or ROOT to the repo root"
  mkdir -p "$1" || fail "testkit_stack: cannot create $1"
  _tk_msg="$(python3 -c '
import ast, os, re, shutil, sys

repo, dest = sys.argv[1], sys.argv[2]
LIB = "scripts/lib"
# A source command at the start of a line or after ; && || then do.
SOURCE = re.compile(r"(?:^|;|&&|\|\||\bthen|\bdo)\s*(?:source|\.)\s+(\S.*)")
SH_NAME = re.compile(r"/([A-Za-z0-9_.-]+\.sh)\b")
PY = re.compile(r"/scripts/((?:lib/)?[A-Za-z0-9_-]+\.py)\b")
LIB_PY = re.compile(r"/([A-Za-z0-9_]+\.py)\b")
todo, seen = [], set()

def need(rel, why):
    if not os.path.exists(os.path.join(repo, rel)):
        print("%s not found (needed by %s)" % (rel, why)); sys.exit(1)
    todo.append(rel)

def imports(rel, text):
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            mods = [node.module]
        else:
            continue
        for mod in mods:
            top = LIB + "/" + mod.split(".")[0]
            if os.path.isfile(os.path.join(repo, top + ".py")):
                need(top + ".py", rel)
            elif os.path.isdir(os.path.join(repo, top)):
                need(top, rel)

def sources(rel, text):
    in_lib = os.path.dirname(rel) == LIB
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = SOURCE.search(line)
        if m:
            arg, name = m.group(1), SH_NAME.search(m.group(1))
            if name and "scripts/lib/" in arg:
                need(LIB + "/" + name.group(1), rel)
            elif name and arg.lstrip("\"").startswith("$(dirname"):
                need(os.path.dirname(rel) + "/" + name.group(1), rel)
            else:
                print("%s: cannot resolve source %s" % (rel, arg)); sys.exit(1)
        for name in PY.findall(line):
            need("scripts/" + name, rel)
        if in_lib:
            for name in LIB_PY.findall(line):
                if os.path.isfile(os.path.join(repo, LIB, name)):
                    need(LIB + "/" + name, rel)

for rel in sys.argv[3:]:
    need(rel, "the test")
while todo:
    rel = todo.pop()
    if rel in seen:
        continue
    seen.add(rel)
    path = os.path.join(repo, rel)
    if os.path.isdir(path):
        for base, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                if f.endswith(".py"):
                    todo.append(os.path.relpath(os.path.join(base, f), repo))
        continue
    text = open(path, encoding="utf-8").read()
    if rel.endswith(".sh"):
        sources(rel, text)
    elif rel.endswith(".py"):
        imports(rel, text)
for rel in sorted(seen):
    src, dst = os.path.join(repo, rel), os.path.join(dest, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
    else:
        shutil.copy2(src, dst)
' "$_tk_repo" "$@")" || fail "testkit_stack: ${_tk_msg}"
}

# testkit_addon_stack DIR [EXTRA...]: testkit_stack for scripts/addon.sh. The
# test adds its own addons/ folder, compose file and stubs.
testkit_addon_stack() {
  _tk_dir="$1"
  shift
  testkit_stack "$_tk_dir" scripts/addon.sh "$@"
}
