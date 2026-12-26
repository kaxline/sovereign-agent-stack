#!/bin/sh
# shellcheck disable=SC2015  # "A && B || fail" is the check: fail runs when either test is false
# scripts/lib/testkit.sh and testkit.py: the helpers every other test uses.
#
#   sh scripts/test-testkit.sh
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# The checks below need their own reporting, since they test `fail` itself.
bad() {
  printf 'FAIL %s\n' "$1" >&2
  exit 1
}

cat > "${tmp}/src.sh" <<'EOF'
greet() {
  printf 'hi %s\n' "$1"
}

other() { :; }
EOF

# A small repo for testkit_stack: main.sh sources a.sh, which sources b.sh
# beside it (after ||), and names m.py, which imports n.py and the package
# pkg. b.sh names its sibling sib.py.
# unused.sh is only in a comment.
mkdir -p "${tmp}/repo/scripts/lib/pkg/__pycache__" "${tmp}/repo/scripts/extras"
cat > "${tmp}/repo/scripts/main.sh" <<'EOF'
# source "${ROOT}/scripts/lib/unused.sh"
source "${ROOT}/scripts/lib/a.sh"
python3 "${ROOT}/scripts/lib/m.py"
echo "run python3 scripts/not-copied.py"
EOF
cat > "${tmp}/repo/scripts/lib/a.sh" <<'EOF'
declare -F b_fn > /dev/null || . "$(dirname "${BASH_SOURCE[0]}")/b.sh"
EOF
cat > "${tmp}/repo/scripts/lib/b.sh" <<'EOF'
B_PY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/sib.py"
EOF
printf '' > "${tmp}/repo/scripts/lib/sib.py"
printf ':\n' > "${tmp}/repo/scripts/lib/unused.sh"
printf 'import os\nimport n\nfrom pkg.x import y\n' > "${tmp}/repo/scripts/lib/m.py"
printf 'from . import x\n' > "${tmp}/repo/scripts/lib/n.py"
printf '' > "${tmp}/repo/scripts/lib/pkg/__init__.py"
printf 'y = 1\n' > "${tmp}/repo/scripts/lib/pkg/x.py"
printf '' > "${tmp}/repo/scripts/lib/pkg/__pycache__/x.pyc"
printf 'x\n' > "${tmp}/repo/scripts/extra.txt"
printf 'x\n' > "${tmp}/repo/scripts/extras/one.txt"
cat > "${tmp}/repo/scripts/broken.sh" <<'EOF'
source "${ROOT}/scripts/lib/gone.sh"
EOF
# own.sh names files by its own folder and scripts/lib programs from the root.
cat > "${tmp}/repo/scripts/own.sh" <<'EOF'
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib/unused.sh"
python3 - < "${SCRIPT_DIR}/lib/sib.py"
stack_python scripts/lib/n.py || awk -f scripts/lib/p.awk
EOF
printf '' > "${tmp}/repo/scripts/lib/p.awk"
own_want="./scripts/lib/n.py
./scripts/lib/p.awk
./scripts/lib/sib.py
./scripts/lib/unused.sh
./scripts/own.sh"
printf 'source ./elsewhere.sh\n' > "${tmp}/repo/scripts/odd.sh"
stack_want="./scripts/extra.txt
./scripts/extras/one.txt
./scripts/lib/a.sh
./scripts/lib/b.sh
./scripts/lib/m.py
./scripts/lib/n.py
./scripts/lib/pkg/__init__.py
./scripts/lib/pkg/x.py
./scripts/lib/sib.py
./scripts/main.sh"

# run SHELL SCRIPT: runs SCRIPT with testkit.sh sourced; sets out and rc.
run() {
  rc=0
  out="$("$1" -c "ROOT='${ROOT}'; . '${ROOT}/scripts/lib/testkit.sh'; $2" 2>&1)" || rc=$?
}

for sh in sh bash; do
  command -v "$sh" >/dev/null 2>&1 || continue

  run "$sh" "fail 'it broke'; echo after"
  [ "$rc" = 1 ] && [ "$out" = "FAIL it broke" ] || bad "$sh: fail prints FAIL and exits 1 (rc=$rc, out=$out)"

  run "$sh" "load_fns '${tmp}/src.sh' greet; greet you"
  [ "$rc" = 0 ] && [ "$out" = "hi you" ] || bad "$sh: load_fns defines the function (rc=$rc, out=$out)"

  run "$sh" "load_fns '${tmp}/src.sh' greet nope; echo after"
  [ "$rc" = 1 ] && [ "$out" = "FAIL nope missing from ${tmp}/src.sh" ] \
    || bad "$sh: load_fns fails on a missing function (rc=$rc, out=$out)"

  run "$sh" "ok first; bad second; bad third; echo ran on; finish 'all good'; echo after"
  [ "$rc" = 1 ] && [ "$out" = "ok: first
FAIL second
FAIL third
ran on
2 check(s) failed" ] || bad "$sh: bad counts, finish exits 1 with the count (rc=$rc, out=$out)"

  run "$sh" "ok first; finish 'all good'; finish; echo next"
  [ "$rc" = 0 ] && [ "$out" = "ok: first
all good
next" ] || bad "$sh: finish returns 0 with no bad (rc=$rc, out=$out)"

  run "$sh" "bad quiet 2>/dev/null; finish 2>/dev/null"
  [ "$rc" = 1 ] && [ -z "$out" ] || bad "$sh: bad and finish report on stderr (rc=$rc, out=$out)"

  run "$sh" "f='${tmp}/mode'; : > \"\$f\"; chmod 640 \"\$f\"; mode_of \"\$f\""
  [ "$rc" = 0 ] && [ "$out" = 640 ] || bad "$sh: mode_of prints the octal mode (rc=$rc, out=$out)"

  run "$sh" "REPO='${tmp}/repo'; testkit_stack '${tmp}/stack-${sh}' scripts/main.sh scripts/extra.txt scripts/extras; cd '${tmp}/stack-${sh}' && find . -type f | sort"
  [ "$rc" = 0 ] && [ "$out" = "$stack_want" ] || bad "$sh: testkit_stack copies the script, its sources and imports, and the extras (rc=$rc, out=$out)"

  run "$sh" "REPO='${tmp}/repo'; testkit_stack '${tmp}/own-${sh}' scripts/own.sh; cd '${tmp}/own-${sh}' && find . -type f | sort"
  [ "$rc" = 0 ] && [ "$out" = "$own_want" ] || bad "$sh: testkit_stack follows \$SCRIPT_DIR and scripts/lib programs (rc=$rc, out=$out)"

  run "$sh" "ROOT='${tmp}/repo'; testkit_stack '${tmp}/stack2-${sh}' scripts/broken.sh; echo after"
  [ "$rc" = 1 ] && [ "$out" = "FAIL testkit_stack: scripts/lib/gone.sh not found (needed by scripts/broken.sh)" ] \
    || bad "$sh: testkit_stack fails on a missing sourced file (rc=$rc, out=$out)"

  run "$sh" "ROOT='${tmp}/repo'; testkit_stack '${tmp}/stack3-${sh}' scripts/odd.sh; echo after"
  [ "$rc" = 1 ] && [ "$out" = "FAIL testkit_stack: scripts/odd.sh: cannot resolve source ./elsewhere.sh" ] \
    || bad "$sh: testkit_stack fails on a source line it can't resolve (rc=$rc, out=$out)"

  run "$sh" "fn_source '${tmp}/src.sh' greet"
  [ "$rc" = 0 ] && [ "$(printf '%s\n' "$out" | head -1)" = "greet() {" ] && [ "$(printf '%s\n' "$out" | wc -l | tr -d ' ')" = 3 ] \
    || bad "$sh: fn_source prints the function (rc=$rc, out=$out)"
done

# testkit.py: run CODE; sets out and rc.
py() {
  rc=0
  out="$(python3 -c "import sys; sys.path.insert(0, '${ROOT}/scripts/lib'); import testkit as tk; $1" 2>&1)" || rc=$?
}

py "tk.expect(True, 'x'); print('after')"
[ "$rc" = 0 ] && [ "$out" = after ] || bad "py: expect passes a true condition (rc=$rc, out=$out)"
py "tk.expect(0, 'zero'); print('after')"
[ "$rc" = 1 ] && [ "$out" = "FAIL zero" ] || bad "py: expect fails a false condition and stops (rc=$rc, out=$out)"
py "tk.testkit_stack('${tmp}/py-stack', 'scripts/lib/corpus_registry.py'); print('after')"
[ "$rc" = 0 ] && [ "$out" = after ] && [ -f "${tmp}/py-stack/scripts/lib/atomic_write.py" ] \
  || bad "py: testkit_stack copies a file and its imports (rc=$rc, out=$out)"
py "tk.testkit_stack('${tmp}/py-stack', 'scripts/gone.sh'); print('after')"
[ "$rc" = 1 ] && [ "$out" = "FAIL testkit_stack: scripts/gone.sh not found (needed by the test)" ] \
  || bad "py: testkit_stack fails on a missing file (rc=$rc, out=$out)"
py "import io; sys.stderr = io.StringIO(); tk.fail('loud')"
[ "$rc" = 1 ] && [ "$out" = "FAIL loud" ] || bad "py: fail reaches the terminal while stderr is captured (rc=$rc, out=$out)"
py "c = tk.Checks(); c.expect(1, 'a'); c.finish('all good'); print('next part')"
[ "$rc" = 0 ] && [ "$out" = "all good
next part" ] || bad "py: Checks.finish passes and returns with no failures (rc=$rc, out=$out)"
py "c = tk.Checks(); c.expect(0, 'a'); c.fail('b'); print('ran on'); c.finish()"
[ "$rc" = 1 ] && [ "$out" = "FAIL a
FAIL b
ran on
2 check(s) failed" ] || bad "py: Checks keeps going and finish fails (rc=$rc, out=$out)"

echo "OK testkit"
