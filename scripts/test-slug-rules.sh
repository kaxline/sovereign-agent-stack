#!/usr/bin/env bash
# The instance slug rule and the add-on short-id rule are written out in more
# than one place; every copy has to agree on one list of good and bad values.
#
# Instance slug: addon_manifest.SLUG_RE (addon_store re-exports it),
# valid_slug in scripts/lib/env.sh, and SLUG_RE in the Bitwarden broker's
# accounts.py, which builds in its own context.
# Short id (an add-on id's last dot-separated part): the last part of
# addon_manifest.ID_RE, addon_store.addon_dir, addon_cli's add-on directory
# check, and scripts/addon-dirs.sh.
# The shared-Postgres schema slug has its own test, scripts/test-db-slug.sh.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
# shellcheck source=lib/env.sh
. "${ROOT}/scripts/lib/env.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# A valid value with a trailing newline; command substitution would drop it.
nl="$(printf 'a\nx')"
nl="${nl%x}"

# --- instance slug ------------------------------------------------------------
slug31="a$(printf '%030d' 0)"
slug_good=(a main my-budget-2 a9-x a- a--b "$slug31")
slug_bad=("" 1a 9lives -a Main A a_b "a b" a.b a/b "${slug31}0" "$nl" "a$(printf '\t')")

for s in "${slug_good[@]}"; do valid_slug "$s" || fail "valid_slug refuses '${s}'"; done
for s in "${slug_bad[@]}"; do ! valid_slug "$s" || fail "valid_slug accepts '${s}'"; done
echo "ok: valid_slug"

# --- short id -------------------------------------------------------------------
short_good=(a todo 1foo 9 a1 a- a-b 0-x)
short_bad=("" -a Zed Bq a_b "a b" a/b a.)

# --- Python copies ----------------------------------------------------------------
# Each copy gets every value; the script prints `copy: value` for each one
# whose verdict differs from the list it came from. The short-id copies get
# the trailing-newline value only where they anchor with \Z: ID_RE anchors
# with $, which lets a trailing newline through.
python3 - "$ROOT" "${#slug_good[@]}" "${slug_good[@]}" "${slug_bad[@]}" \
  -- "${#short_good[@]}" "${short_good[@]}" "${short_bad[@]}" "$nl" > "${tmp}/py" << 'EOF'
import importlib.util
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root / "scripts" / "lib"))
import addon_cli  # noqa: E402
import addon_manifest as am  # noqa: E402
import addon_store  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "broker_accounts", root / "compose" / "bitwarden-broker" / "broker" / "accounts.py")
broker = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = broker
spec.loader.exec_module(broker)

args = sys.argv[2:]
cut = args.index("--")
slugs, shorts = args[:cut], args[cut + 1:]
n_slug, n_short = int(slugs[0]), int(shorts[0])
slugs, shorts = slugs[1:], shorts[1:]
nl = shorts[-1]
shorts = shorts[:-1]


def raises(fn, exc) -> bool:
    try:
        fn()
    except exc:
        return True
    return False


slug_copies = {
    "addon_manifest.SLUG_RE": lambda s: bool(am.SLUG_RE.match(s)),
    "addon_store.SLUG_RE": lambda s: bool(addon_store.SLUG_RE.match(s)),
    "broker accounts.SLUG_RE": lambda s: bool(broker.SLUG_RE.match(s)),
}
short_copies = {
    "addon_manifest.ID_RE": lambda s: bool(am.ID_RE.match("x." + s)) and am.short_id("x." + s) == s,
    "addon_store.addon_dir": lambda s: not raises(
        lambda: addon_store.addon_dir(Path("/nonexistent"), {"id": "x." + s}), addon_store.InputError),
    "addon_cli add-on directory": lambda s: not raises(
        lambda: addon_cli._own_sid({"id": "x." + s}, s), addon_cli.Fail),
}
backslash_z = {"addon_store.addon_dir", "addon_cli add-on directory"}

for values, n, copies in ((slugs, n_slug, slug_copies), (shorts, n_short, short_copies)):
    for i, v in enumerate(values):
        for name, ok in copies.items():
            if ok(v) != (i < n):
                print(f"{name}: {v!r}")
for name in backslash_z:
    if short_copies[name](nl):
        print(f"{name}: {nl!r}")
EOF
[ ! -s "${tmp}/py" ] || fail "Python copies disagree with the lists: $(tr '\n' ';' < "${tmp}/py")"
echo "ok: Python copies"

# --- addon-dirs.sh ----------------------------------------------------------------
# One manifest per value, in a directory named by index; a short id is
# accepted when addon-dirs.sh creates its config directory.
#
# Known disagreements, as short ids, that this test reports without failing.
# The list must only shrink.
addon_dirs_expected_fail=(1foo 9 0-x)

mkdir -p "${tmp}/addons" "${tmp}/root"
i=0
for s in "${short_good[@]}" "${short_bad[@]}"; do
  mkdir -p "${tmp}/addons/d${i}"
  printf '{\n  "id": "x.%s"\n}\n' "$s" > "${tmp}/addons/d${i}/addon.json"
  i=$((i + 1))
done
ADDONS_DIR="${tmp}/addons" ASSISTANT_DATA_ROOT="${tmp}/root" \
  bash "${ROOT}/scripts/addon-dirs.sh" 2> /dev/null

expected_fail() {
  local e
  for e in ${addon_dirs_expected_fail[@]+"${addon_dirs_expected_fail[@]}"}; do
    [ "$e" != "$1" ] || return 0
  done
  return 1
}
for s in "${short_good[@]}"; do
  if [ -d "${tmp}/root/addons/${s}/config" ]; then
    ! expected_fail "$s" || fail "addon-dirs.sh now accepts '${s}'; remove it from addon_dirs_expected_fail"
  elif expected_fail "$s"; then
    echo "known: addon-dirs.sh refuses '${s}'"
  else
    fail "addon-dirs.sh refuses '${s}'"
  fi
done
for s in "${short_bad[@]}"; do
  [ -z "$s" ] && continue
  [ ! -e "${tmp}/root/addons/${s}" ] || fail "addon-dirs.sh accepts '${s}'"
done
made="$(find "${tmp}/root/addons" -mindepth 1 -maxdepth 1 | wc -l | tr -d ' ')"
want=$((${#short_good[@]} - ${#addon_dirs_expected_fail[@]}))
[ "$made" -eq "$want" ] || fail "addon-dirs.sh made ${made} add-on directories, want ${want}"
echo "ok: addon-dirs.sh"
