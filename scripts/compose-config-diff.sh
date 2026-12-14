#!/usr/bin/env bash
# Usage: scripts/compose-config-diff.sh [REF]   (default REF: main)
#
# Diffs `docker compose config --format json` between REF and the working
# tree, for ci.yml's profile matrix, every profile, the local terminal backend
# and .env without its N8N_* keys (docker-compose.yml alone, as in CI), and for
# .env's own profiles with docker-compose.override.yml (as `make up` runs). AS-0161 moves
# services between compose files; every move must leave this diff empty.
#
# REF is extracted with git archive into a temporary folder, and the working
# tree's gitignored local files (.env, docker-compose.override.yml and the
# local configs under compose/, searxng/, opencode/ and model-defaults/) are
# linked into it, so both sides render with the same values. The repo path
# becomes <ROOT> and environment values become short hashes, so the output
# shows no secrets. Top-level x- keys (YAML anchors' holders) are left out:
# Compose echoes them but runs nothing from them. Exits 1 when any case differs.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
root=$PWD
ref=${1:-main}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/ref" "$tmp/out"
git archive "$ref" | tar -x -C "$tmp/ref"
git ls-files --others --ignored --exclude-standard \
  | grep -E '^(\.env$|docker-compose\.override\.yml$|(compose|searxng|opencode|model-defaults)/)' \
  | grep -v __pycache__ \
  | while IFS= read -r f; do
      mkdir -p "$tmp/ref/$(dirname "$f")"
      ln -s "$root/$f" "$tmp/ref/$f"
    done
grep -v '^N8N_' .env > "$tmp/no-n8n.env"

normalize() {  # DIR: stdin JSON -> stdout, with DIR as <ROOT> and env values hashed
  python3 -c '
import hashlib, json, sys
root = sys.argv[1]
def walk(v):
    if isinstance(v, dict):
        return {k: walk(x) for k, x in v.items()}
    if isinstance(v, list):
        return [walk(x) for x in v]
    if isinstance(v, str):
        return v.replace(root, "<ROOT>")
    return v
cfg = {k: v for k, v in walk(json.load(sys.stdin)).items() if not k.startswith("x-")}
for svc in (cfg.get("services") or {}).values():
    env = svc.get("environment") or {}
    for k, x in env.items():
        env[k] = None if x is None else "sha1:" + hashlib.sha1(str(x).encode()).hexdigest()[:10]
json.dump(cfg, sys.stdout, indent=1, sort_keys=True)
print()
' "$1"
}

render() {  # DIR LABEL ENV... -- ARGS...
  local dir=$1 label=$2; shift 2
  local envs=()
  while [ "$1" != "--" ]; do envs+=("$1"); shift; done
  shift
  local json
  json=$(cd "$dir" && env ${envs[@]+"${envs[@]}"} docker compose -p assistant "$@" config --format json) \
    || { echo "FAIL docker compose config ($label) in $dir" >&2; exit 2; }
  normalize "$dir" <<< "$json"
}

cases=(
  "core|COMPOSE_PROFILES=core"
  "core,rag|COMPOSE_PROFILES=core,rag"
  "core,calendar|COMPOSE_PROFILES=core,calendar"
  "core,todo|COMPOSE_PROFILES=core,todo"
  "core,rag,automation,coding|COMPOSE_PROFILES=core,rag,automation,coding"
  "core,ollama|COMPOSE_PROFILES=core,ollama"
  "core,research|COMPOSE_PROFILES=core,research"
  "core,crm|COMPOSE_PROFILES=core,crm"
  "core,bitwarden|COMPOSE_PROFILES=core,bitwarden"
  "core,budget|COMPOSE_PROFILES=core,budget"
  "core,budget,budget-local|COMPOSE_PROFILES=core,budget,budget-local"
  "ci-all|COMPOSE_PROFILES=core,rag,calendar,automation,coding,ollama,searxng-prod,search-gate,db,todo,crm"
  "all|COMPOSE_PROFILES=*"
  "env-profiles|"
  "local-backend|HERMES_TERMINAL_BACKEND=local COMPOSE_PROFILES=core"
)
status=0
for entry in "${cases[@]}"; do
  label=${entry%%|*}
  read -r -a envs <<< "${entry#*|}"
  # Only env-profiles loads docker-compose.override.yml, as `make up` does;
  # the rest render docker-compose.yml alone, as ci.yml does.
  files=(-f docker-compose.yml)
  [ "$label" = env-profiles ] && files=()
  render "$tmp/ref" "$label" ${envs[@]+"${envs[@]}"} -- ${files[@]+"${files[@]}"} > "$tmp/out/a.json"
  render "$root" "$label" ${envs[@]+"${envs[@]}"} -- ${files[@]+"${files[@]}"} > "$tmp/out/b.json"
  if diff -u --label "$ref ($label)" --label "worktree ($label)" "$tmp/out/a.json" "$tmp/out/b.json"; then
    echo "same: $label"
  else
    status=1
  fi
done
label=no-n8n
render "$tmp/ref" "$label" COMPOSE_PROFILES=core -- -f docker-compose.yml --env-file "$tmp/no-n8n.env" > "$tmp/out/a.json"
render "$root" "$label" COMPOSE_PROFILES=core -- -f docker-compose.yml --env-file "$tmp/no-n8n.env" > "$tmp/out/b.json"
if diff -u --label "$ref ($label)" --label "worktree ($label)" "$tmp/out/a.json" "$tmp/out/b.json"; then
  echo "same: $label"
else
  status=1
fi
exit $status
