#!/usr/bin/env bash
# A host script must not define a function that a library it sources already
# defines: the script's copy silently wins and the two drift apart.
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
echo "ok"
