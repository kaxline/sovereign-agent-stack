#!/usr/bin/env bash
# A host script must not define a function that a library it sources already
# defines: the script's copy silently wins and the two drift apart. Nor may any
# script or lib define a copy of lib/env.sh's default log, warn or die.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

bad=""
for script in budget.sh crm.sh todo.sh vault.sh; do
  file="${ROOT}/scripts/${script}"
  [ -f "$file" ] || continue
  libs="$(sed -n 's/.*source=lib\/\([A-Za-z0-9_.-]*\.sh\).*/\1/p' "$file" | sort -u)"
  for lib in $libs; do
    [ -f "${ROOT}/scripts/lib/${lib}" ] || continue
    fns="$(sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)() *{.*/\1/p' "${ROOT}/scripts/lib/${lib}")"
    while IFS= read -r fn; do
      [ -n "$fn" ] || continue
      if grep -q "^${fn}() *{" "$file"; then
        bad="${bad}${script}: ${fn} (also in lib/${lib})
"
      fi
    done <<EOF2
${fns}
EOF2
  done
done
[ -z "$bad" ] || fail "scripts redefine library functions:
${bad}"

# lib/env.sh's defaults, as `NAME() { ... }`, from its
# `declare -F NAME > /dev/null || NAME() { ... }` lines.
defaults="$(sed -n 's/^declare -F [a-z]* > \/dev\/null || \([a-z]*() {.*\)$/\1/p' "${ROOT}/scripts/lib/env.sh")"
[ "$(printf '%s\n' "$defaults" | grep -c .)" -eq 3 ] || fail "expected 3 defaults in lib/env.sh, got:
${defaults}"
copies="$(cd "$ROOT" && files=(scripts/*.sh scripts/lib/*.sh upgrades/*.sh) \
  && printf '%s\n' "$defaults" | grep -nF -f - "${files[@]}" | grep -v '^scripts/lib/env\.sh:' || true)"
[ -z "$copies" ] || fail "scripts copy lib/env.sh's log, warn or die; source it instead:
${copies}"
echo "ok"
