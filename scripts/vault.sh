#!/usr/bin/env bash
# Bitwarden add-on: the accounts the broker signs in to, local mode and access
# requests. See docs/bitwarden.md.
#
# Test hook: VAULT_HERMES_DATA_DIR replaces data/hermes. The add-on store
# follows ASSISTANT_DATA_ROOT (environment, then .env), as addon.sh does, so
# scripts/test-vault-sh.sh can run against temp folders.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/env.sh
source "${ROOT}/scripts/lib/env.sh"
# shellcheck source=lib/data-root.sh
source "${ROOT}/scripts/lib/data-root.sh"
# shellcheck source=lib/secret.sh
source "${ROOT}/scripts/lib/secret.sh"
# shellcheck source=lib/python.sh
source "${ROOT}/scripts/lib/python.sh"
# shellcheck source=lib/json-lines.sh
source "${ROOT}/scripts/lib/json-lines.sh"
# shellcheck source=lib/hermes_profiles.sh
source "${ROOT}/scripts/lib/hermes_profiles.sh"

# JSON lines and stderr text follow docs/extending.md#json-lines.
# shellcheck disable=SC2034  # read by lib/json-lines.sh
JL_PREFIX=vault
JL_JSON=0
jl_init

ENV_PATH="${ENV_FILE:-.env}"
# Mounted at /opt/data in hermes (docker-compose.yml).
HERMES_DATA_DIR="${VAULT_HERMES_DATA_DIR:-${ROOT}/data/hermes}"
PLUGINS_MARKER=.addon-plugins-changed
INIT_WAIT_SECONDS=600
# Regexes live in variables: bash 3.2 parses some unquoted ones in [[ =~ ]] differently.
# The contents of a JSON string as json.dumps writes it: no quote, backslash
# or control character except as an escape.
JSON_STR_RE='^([^"\\[:cntrl:]]|\\(["\\/bfnrt]|u[0-9A-Fa-f]{4}))*$'
EMAIL_RE='^[^@[:space:]]+@[^@[:space:]]+$'
URL_RE='^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[^[:space:]?#]*)?$'
ID_RE='^[A-Za-z0-9][A-Za-z0-9-]{0,63}$'
NO_SPACE_RE='^[^[:space:]]+$'
NO_CNTRL_RE='^[^[:cntrl:]]+$'
RETRY_RE='^[0-9]+$'

usage() {
  cat <<'EOF'
Usage: scripts/vault.sh <command> [options]

  init [--owner EMAIL]
        Local mode: Vaultwarden in this stack, the agent account, the
        organization "Assistant" and your Owner membership. EMAIL defaults to
        VAULT_OWNER_EMAIL. Re-running picks up after the last finished step.
  add --slug S --mode cloud|selfhosted [--region us|eu] [--url URL]
      [--scope folder:NAME|collection:ID|all] [--unlock stored|manual] [--force]
        An account on bitwarden.com or your own server. Asks for the API key
        (and, with stored unlock, the master password) in hidden prompts.
        --scope all also needs CONFIRM_SCOPE_ALL=1 in the environment.
  add --slug S [--replace] --json
        For Boundary's connect: {mode, region, url, scope, unlock, client_id,
        client_secret, master_password} on stdin, unlock manual by default,
        no --force or scope all. JSON lines out (docs/extending.md#json-lines);
        a failed check keeps nothing.
        --replace (addon.sh connect --force) replaces an existing account: its
        instance file and secrets stay as backups until the check passes, and
        a failed check puts them back.
  save-login --account SLUG --handle HANDLE --origin ORIGIN --identifier ID
      [--profile NAME] [--replace] --json
        Copy a login from a Hermes profile's local vault (the handle
        browser_vault create_login returned) into a Bitwarden account, for a
        client after its user approved the new login. ORIGIN and ID are what
        the user approved (vault.login_created); a login that no longer
        matches them is refused with login_changed. NAME defaults to default.
        --replace sets the password of a login already saved for the same
        username and origin. Hermes never runs this.
  unlock --slug S [--json]
                    Unlock a manual account in the broker (hidden prompt; with
                    --json, {master_password} on stdin and no prompt)
  lock --slug S [--json]
                    Lock a manual account
  sync [--json]     Re-read every unlocked account's items now
  status --json     The accounts, with state, error and retry_after, and the signer
  requests [--json] The agent's pending access requests
  remove --slug S [--json]
                    Forget an account: its instance file, secrets and bw data
  open              Open the local web vault
  backup DIR        Copy the local Vaultwarden, secrets, the local account and
                    the instance files to DIR
  restore DIR [--force]
                    Put a backup back; refuses to overwrite data without --force

  pre-up            Create the instance store's folder and bw/, broker/ and
                    secrets/ before docker compose up (make up runs it)
  prepare [--json]  pre-up whatever BITWARDEN_ENABLED says, then api-token
                    (addon.sh enable bitwarden runs it before compose up)
  api-token [--print]
                    Create the broker's API bearer token if it is missing, in
                    broker-api/api-token under the add-on's data dir (make
                    ensure-local runs it); --print writes the path
  reload-plugins    Ask the running gateway to reload its plugins for each
                    profile whose add-on login backends a bootstrap changed
                    (make up runs it through up-hook)

pre-up is silent while BITWARDEN_ENABLED is off; api-token runs either way,
because hermes mounts that folder whatever the add-on's state.
reload-plugins is silent while no profile is marked.
After add or remove: make up. make doctor shows each account's state.

Each account other than local is an instance in the add-on store,
<data root>/addons/bitwarden/instances/<slug>.json, which the broker reads.
add writes it (through scripts/lib/addon_store.py) before the broker restarts
and removes it when the sign-in fails; remove deletes it before the restart.
The client_id is secrets/<slug>/client_id. A slug starts with a lowercase
letter and has at most 31 of a-z, 0-9 and -.

Test hook: VAULT_HERMES_DATA_DIR replaces data/hermes.
EOF
}

# lib/secret.sh reports a failed write through warn (secret_file_fail).
WARN_LAST=""
warn() { WARN_LAST="$1"; return 0; }

# usage_error MESSAGE: a bad_input error line with --json, else the usage text
# and exit 2.
usage_error() {
  [[ "$JL_JSON" != 1 ]] || jl_fail bad_input "" "$1"
  usage >&2
  exit 2
}

lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }

# A regex, not a glob: bash 3.2 bracket ranges follow the locale.
valid_email() { [[ "$1" =~ $EMAIL_RE ]]; }

# One value from FILE_TEXT (see load_file), without sourcing anything: CR,
# surrounding spaces and one pair of quotes dropped, as the broker's parser does.
text_get() {
  local v
  v="$(printf '%s\n' "$FILE_TEXT" | grep -E "^[[:space:]]*${1}[[:space:]]*=" | head -1 | cut -d= -f2- || true)"
  v="${v%$'\r'}"
  v="$(printf '%s' "$v" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
  case "$v" in
    \"*\") v="${v#\"}"; v="${v%\"}" ;;
    \'*\') v="${v#\'}"; v="${v%\'}" ;;
  esac
  printf '%s' "$v"
}

# json_get KEY TEXT: the raw contents of KEY's string value in TEXT, a JSON
# object, escapes kept, so it can go back between quotes as JSON. Empty when
# the key is missing or not a string.
json_get() {
  local v
  v="$(jl_line_get --json "$2" "$1")"
  case "$v" in
    \"*\") v="${v:1:${#v}-2}" ;;
    *) v="" ;;
  esac
  [[ "$v" =~ $JSON_STR_RE ]] || v=""
  printf '%s' "$v"
}

data_dir() {
  resolve_data_root_path "${BITWARDEN_HOST_DATA_DIR:-$(env_get BITWARDEN_HOST_DATA_DIR ./data/addons/bitwarden)}"
}

# ASSISTANT_DATA_ROOT from the environment wins over .env, as it does for
# compose and addon.sh.
data_root() { resolve_data_root_path; }

# The add-on store's folder; the broker mounts its instances/ read-only.
store_dir() { printf '%s/addons/bitwarden' "$(data_root)"; }

instance_file() { printf '%s/instances/%s.json' "$(store_dir)" "$1"; }

# The local account (make vault-init), outside the store.
local_account_file() { printf '%s/broker/local-account.json' "$(data_dir)"; }

need_account() {
  [[ -f "$(instance_file "$1")" ]] || jl_fail not_found "" "no account '$1' in the add-on store — make vault-add"
}

# --- JSON lines (--json) ---

# members_of_object: the JSON object on stdin as the members of a done line
# (no braces). A key named phase is dropped. Fails when stdin is not an object.
members_of_object() {
  stack_python -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(1)
if not isinstance(d, dict):
    sys.exit(1)
d.pop("phase", None)
sys.stdout.write(json.dumps(d, separators=(",", ":"))[1:-1])
'
}

# --- Docker ---------------------------------------------------------------

broker_running() {
  command -v docker >/dev/null 2>&1 || return 1
  svc_running bitwarden-broker bitwarden
}

require_broker() {
  broker_running || jl_die "the Bitwarden broker is not running — set BITWARDEN_ENABLED=1, then make up"
}

broker_exec() { compose_with_profile bitwarden exec -T bitwarden-broker "$@"; }
broker_cli() { broker_exec python3 -m broker.cli "$@"; }

# bitwarden-setup takes the terminal for its hidden prompts (tty: true in compose).
setup_run() { docker compose --profile bitwarden-tools run --rm bitwarden-setup "$@"; }

# --- The broker's account rows ---------------------------------------------
#
# `broker.cli accounts` prints one tab-separated row per account,
#   slug  mode  scope  state  error_class  logged_in  retry_after
# with "-" for an empty cell and an empty retry_after for none, then one
# "refused  <file>: <reason>  <cause>" row per instance file it refused. A
# refused row has three cells, so an account whose slug is "refused" is still
# read as an account. Only the functions below know the column order.

ACCOUNTS=""
# load_accounts: ACCOUNTS from the broker, returning broker.cli's status.
load_accounts() { ACCOUNTS="$(broker_cli accounts 2>/dev/null)"; }

# account_row SLUG: sets A_STATE, A_CLASS (empty for none), A_LOGGED (1 or 0)
# and A_RETRY from SLUG's row in ACCOUNTS. Returns 1, with all four empty, when
# ACCOUNTS has no row for SLUG.
A_STATE=""
A_CLASS=""
A_LOGGED=""
A_RETRY=""
account_row() {
  local c
  while IFS=$'\t' read -r -a c; do
    [[ "${#c[@]}" -gt 3 && "${c[0]}" == "$1" ]] || continue
    A_STATE="${c[3]}"
    A_CLASS="${c[4]:-}"
    A_LOGGED="${c[5]:-}"
    A_RETRY="${c[6]:-}"
    [[ "$A_CLASS" != - ]] || A_CLASS=""
    return 0
  done <<< "$ACCOUNTS"
  A_STATE=""; A_CLASS=""; A_LOGGED=""; A_RETRY=""
  return 1
}

# account_slugs: the slug of each account row in ACCOUNTS, one per line.
account_slugs() {
  local c
  while IFS=$'\t' read -r -a c; do
    [[ "${#c[@]}" -gt 3 ]] && printf '%s\n' "${c[0]}"
  done <<< "$ACCOUNTS"
  return 0
}

# refused_cause FILE: the cause the broker gave for refusing instance file
# FILE, bad_file when it gave none; nothing when it did not refuse FILE.
refused_cause() {
  local c
  while IFS=$'\t' read -r -a c; do
    [[ "${#c[@]}" -gt 1 && "${#c[@]}" -le 3 && "${c[0]}" == refused && "${c[1]%%:*}" == "$1" ]] || continue
    printf '%s' "${c[2]:-bad_file}"
    return 0
  done <<< "$ACCOUNTS"
  return 0
}

# True unless the running broker's account list leaves out the slug; a list
# that cannot be read counts as holding it.
broker_may_hold() {
  load_accounts || return 0
  account_row "$1"
}

# A recreate, not a restart: a restart keeps the network namespace of the
# hermes container the broker was created with, which is gone once hermes has
# been recreated, and the broker then stays exited.
restart_broker() {
  compose_with_profile bitwarden up -d --no-deps --force-recreate bitwarden-broker >/dev/null
}

# Polls until the broker answers or VAULT_BROKER_WAIT seconds pass.
wait_for_broker() {
  local wait="${VAULT_BROKER_WAIT:-60}" start
  start="$(date +%s)"
  until broker_cli accounts >/dev/null 2>&1; do
    (( $(date +%s) - start < wait )) || return 1
    sleep 2
  done
}

# wait_for_account SLUG UNLOCK: polls the broker in this shell (so a signal
# stops it within one poll) until SLUG has signed in: out of "locked" for
# stored unlock (stored accounts unlock at start), logged_in or out of "locked"
# for manual. account_row's A_* hold the last poll's row. Returns 1 when
# VAULT_BROKER_WAIT seconds pass first.
wait_for_account() {
  local slug="$1" unlock="$2" wait="${VAULT_BROKER_WAIT:-60}" start
  start="$(date +%s)"
  while :; do
    load_accounts || true
    if account_row "$slug"; then
      if [[ "$A_STATE" != locked ]] || [[ "$unlock" == manual && "$A_LOGGED" == 1 ]]; then
        return 0
      fi
    fi
    [[ $(( $(date +%s) - start )) -lt "$wait" ]] || return 1
    sleep 2
  done
}

# --- Files ----------------------------------------------------------------
#
# The containers run as HERMES_UID:HERMES_GID, the host user, so every file
# under BITWARDEN_HOST_DATA_DIR and the instance store is yours. A folder an
# earlier version gave to uid 10001, or one Docker made as root, stops the run
# with the chown that fixes it. An unreadable file is never taken as empty.

FILE_TEXT=""
LOADED=""

# The one-time fix for Bitwarden data the host user cannot reach.
# shellcheck disable=SC2016  # printed for the user to run
own_fix() { printf 'sudo chown -R "$(id -u):$(id -g)" %s' "$(data_dir)"; }

# Sets FILE_TEXT to PATH's contents. With "optional", a missing file is empty;
# otherwise a file that cannot be read stops the run. Call it in this shell,
# not in $(...).
load_file() {
  local path="$1" optional="${2:-}" parent
  [[ "$path" == "$LOADED" ]] && return 0
  parent="$(dirname "$path")"
  if [[ -r "$path" ]]; then
    FILE_TEXT="$(cat "$path")"
  elif [[ ! -e "$path" && ( ! -e "$parent" || -x "$parent" ) ]]; then
    [[ -n "$optional" ]] || jl_die "no such file: ${path}"
    FILE_TEXT=""
  else
    FILE_TEXT=""
    LOADED=""
    jl_die "cannot read ${path}; it belongs to another user. Run once: $(own_fix)"
  fi
  LOADED="$path"
}

# Operations in secrets/<slug>/, run with sh. $1 is the folder. Values come on
# stdin, so they never appear in any process's argv.
# shellcheck disable=SC2016  # expanded by the sh that runs it
SECRET_WRITE='umask 077; t="$1/.$2.tmp"; cat > "$t" && chmod 600 "$t" && mv -f "$t" "$1/$2"'
# shellcheck disable=SC2016  # expanded by the sh that runs it
SECRET_RM='rm -f "$1/$2"'
# shellcheck disable=SC2016  # expanded by the sh that runs it
SECRET_BACKUP='for n in client_id client_secret master_password; do
  if [ -f "$1/$n" ]; then cp -p "$1/$n" "$1/$n.bak" || exit 1; fi
done'
# shellcheck disable=SC2016  # expanded by the sh that runs it
SECRET_RESTORE='for n in client_id client_secret master_password; do
  if [ -f "$1/$n.bak" ]; then mv -f "$1/$n.bak" "$1/$n"; else rm -f "$1/$n"; fi
done'
# shellcheck disable=SC2016  # expanded by the sh that runs it
SECRET_DROP_BACKUP='rm -f "$1/client_id.bak" "$1/client_secret.bak" "$1/master_password.bak"'

slug_op() {
  local slug="$1" script="$2" sdir
  shift 2
  sdir="$(data_dir)/secrets/${slug}"
  [[ -w "$sdir" && -x "$sdir" ]] || jl_die "cannot write ${sdir}; it belongs to another user. Run once: $(own_fix)"
  sh -c "$script" sh "$sdir" "$@"
}

# Writes VALUE to secrets/<slug>/NAME, mode 600.
write_secret() {
  printf '%s\n' "$3" | slug_op "$1" "$SECRET_WRITE" "$2"
}

# Removes secrets/<slug>/ and what is in it.
remove_secrets() {
  local sdir
  sdir="$(data_dir)/secrets/$1"
  [[ -d "$sdir" ]] || return 0
  rm -rf "${sdir:?}" 2>/dev/null || true
  [[ ! -e "$sdir" ]] || jl_log "Could not remove ${sdir}; run once: $(own_fix), then remove it"
}

# Sets a mode only on a path you own.
chmod_own() {
  [[ -O "$2" ]] && chmod "$1" "$2"
  return 0
}

# Creates the data folders before any container starts, so Docker does not
# create them root-owned. Prints the folders it created.
ensure_dirs() {
  local data="$1" d
  shift
  for d in "$@"; do
    if [[ -e "${data}/${d}" && ! -d "${data}/${d}" ]]; then
      jl_die "${data}/${d} exists and is not a folder"
    fi
    if [[ ! -d "${data}/${d}" ]]; then
      (umask 077 && mkdir -p "${data}/${d}") 2>/dev/null \
        || jl_die "could not create ${data}/${d}; run once: $(own_fix)"
      printf '%s\n' "${data}/${d}"
    fi
  done
}

# The broker bind-mounts the store's instances/; created here (mode 700, as
# scripts/addon-dirs.sh makes it) so Docker does not create it root-owned.
ensure_store_dir() {
  local d
  d="$(store_dir)/instances"
  [[ -d "$d" ]] && return 0
  (umask 077 && mkdir -p "$d") || jl_die "could not create ${d}"
}

# --- The add-on store -------------------------------------------------------
#
# The broker reads each account from instances/<slug>.json in the add-on
# store. addon.sh connect runs add --json before it writes that file, and the
# broker restart in add needs it, so add writes it here through
# scripts/lib/addon_store.py (apply_instance, with the manifest's validation),
# and addon.sh's configure step then writes the same values. remove and a
# failed add delete it with rm: the add-on stores no secret per instance, so
# that is all remove_instance would do. --json mode never calls addon.sh:
# connect and disconnect hold the add-on lock while their hook runs.

# store_values MODE SERVER SCOPE UNLOCK: the instance values as one JSON
# object. A cloud server gives region us or eu, a selfhosted one url.
store_values() {
  local out
  out="{\"mode\":$(jl_value "$1")"
  case "$1" in
    cloud)
      case "$2" in
        https://vault.bitwarden.com) out="${out},\"region\":\"us\"" ;;
        https://vault.bitwarden.eu) out="${out},\"region\":\"eu\"" ;;
      esac
      ;;
    selfhosted) out="${out},\"url\":$(jl_value "$2")" ;;
  esac
  out="${out},\"scope\":$(jl_value "$3"),\"unlock\":$(jl_value "$4")"
  printf '%s}' "$out"
}

# argv: repo, data root, slug, values. Exit 3: addon_store refused a value.
STORE_WRITE_PY='
import json
import sys
from pathlib import Path

repo, data_root, slug, values = sys.argv[1:5]
sys.path.insert(0, str(Path(repo) / "scripts" / "lib"))
import addon_store

manifest = json.loads((Path(repo) / "addons" / "bitwarden" / "addon.json").read_text(encoding="utf-8"))
try:
    addon_store.apply_instance(manifest, Path(data_root), slug, json.loads(values), replace=True)
except addon_store.InputError as exc:
    print(f"addon_store: {exc}", file=sys.stderr)
    sys.exit(3)
'

# store_write SLUG VALUES: instances/SLUG.json holds VALUES and nothing else.
store_write() {
  local root
  root="$(data_root)"
  stack_python --mount "$root" - "$ROOT" "$root" "$1" "$2" <<< "$STORE_WRITE_PY" \
    || jl_die "could not write $(instance_file "$1") through scripts/lib/addon_store.py"
}

# --- add ------------------------------------------------------------------

# Reads one line from stdin without echo into REPLY_SECRET.
REPLY_SECRET=""
ask_hidden() {
  REPLY_SECRET=""
  printf '%s' "$1" >&2
  IFS= read -rs REPLY_SECRET || { printf '\n' >&2; jl_fail bad_input "" "no input for: ${1%: }"; }
  printf '\n' >&2
  REPLY_SECRET="${REPLY_SECRET%$'\r'}"
}

UNLOCK_WARNING="With stored unlock the broker keeps this account's master password, which opens the whole vault; \
the scope only limits what the broker lists and fills. A collection: scope with a separate member account \
lets Bitwarden enforce the limit instead (docs/bitwarden.md)."

# add --json reads {mode, region, url, scope, unlock, client_id,
# client_secret, master_password} from stdin and never prompts, changes .env
# or offers bitwarden-setup. scope defaults to folder:Agent and unlock to manual.
# Any outcome but a sign-in the broker confirms removes what it wrote.
cmd_add() {
  local slug="" mode="" region="" url="" scope="folder:Agent" unlock="stored" force="" replace=""
  [[ "$JL_JSON" != 1 ]] || unlock=manual
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --json) shift ;;
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --mode | --region | --url | --scope | --unlock)
        [[ "$JL_JSON" != 1 ]] || jl_fail bad_input "" "add --json reads $1 from stdin"
        jl_need_value "$@"
        case "$1" in
          --mode) mode="$2" ;;
          --region) region="$2" ;;
          --url) url="$2" ;;
          --scope) scope="$2" ;;
          --unlock) unlock="$2" ;;
        esac
        shift 2
        ;;
      --force)
        [[ "$JL_JSON" != 1 ]] || jl_fail bad_input "" "--force does not work with --json; use --replace"
        force=1; shift ;;
      --replace)
        [[ "$JL_JSON" == 1 ]] || jl_fail bad_input "" "--replace is for add --json; use --force"
        replace=1; shift ;;
      *) jl_fail bad_input "" "unknown option for add: $1" ;;
    esac
  done
  jl_need_slug "$slug"
  [[ "$slug" != local ]] || jl_fail bad_input "" "the slug local belongs to make vault-init"
  local in_mode="" in_region="" in_url="" in_scope="" in_unlock="" in_client_id="" in_client_secret="" in_master_password=""
  if [[ "$JL_JSON" == 1 ]]; then
    jl_read_input mode region url scope unlock client_id client_secret master_password
    mode="$in_mode"
    region="$in_region"
    url="$in_url"
    [[ -z "$in_scope" ]] || scope="$in_scope"
    [[ -z "$in_unlock" ]] || unlock="$in_unlock"
  fi
  local server
  case "$mode" in
    cloud)
      [[ -z "$url" ]] || jl_fail bad_input "" "--url is for --mode selfhosted; cloud takes --region us or eu"
      case "$(lower "$region")" in
        "" | us) server="https://vault.bitwarden.com" ;;
        eu) server="https://vault.bitwarden.eu" ;;
        *) jl_fail bad_input "" "--region must be us or eu" ;;
      esac
      ;;
    selfhosted)
      [[ -z "$region" ]] || jl_fail bad_input "" "--region is for --mode cloud"
      while [[ "$url" == */ ]]; do url="${url%/}"; done
      [[ "$url" =~ $URL_RE ]] \
        || jl_fail bad_input "" "--url must be an https:// URL with no user, query or fragment"
      server="$url"
      ;;
    local) jl_fail bad_input "" "local accounts come from make vault-init" ;;
    *) jl_fail bad_input "" "--mode must be cloud or selfhosted" ;;
  esac
  case "$scope" in
    all)
      [[ "$JL_JSON" != 1 ]] \
        || jl_fail bad_input "" "scope all lets the agent reach every item in the vault; it is only available from make vault-add with CONFIRM_SCOPE_ALL=1"
      # A separate variable: make vault-add SCOPE=all exports SCOPE, so SCOPE itself confirms nothing.
      [[ "${CONFIRM_SCOPE_ALL:-}" == 1 ]] \
        || jl_fail bad_input "" "--scope all lets the agent reach every item in the vault; set CONFIRM_SCOPE_ALL=1 (make vault-add SCOPE=all CONFIRM_SCOPE_ALL=1) to confirm"
      ;;
    folder:*)
      local name="${scope#folder:}"
      [[ -n "$name" && "$name" != " "* && "$name" != *" " ]] || jl_fail bad_input "" "--scope folder:NAME needs a name without spaces at either end"
      [[ "$name" != *\"* && "$name" =~ $NO_CNTRL_RE ]] || jl_fail bad_input "" "the folder name must not contain \" or control characters"
      ;;
    collection:*)
      [[ "${scope#collection:}" =~ $ID_RE ]] || jl_fail bad_input "" "--scope collection:ID needs a Bitwarden collection id"
      ;;
    *) jl_fail bad_input "" "--scope must be folder:<name>, collection:<id> or all" ;;
  esac
  case "$unlock" in
    stored | manual) ;;
    *) jl_fail bad_input "" "--unlock must be stored or manual" ;;
  esac
  local file
  file="$(instance_file "$slug")"
  if [[ "$JL_JSON" == 1 && -e "$file" && -z "$replace" ]]; then
    jl_fail exists "" "an account named ${slug} exists"
  fi
  if [[ -e "$file" && -z "$force" && -z "$replace" ]]; then
    jl_fail exists "" "${file} exists; pass --force (make vault-add FORCE=1) to replace it"
  fi

  local client_id secret="" password=""
  if [[ "$JL_JSON" == 1 ]]; then
    client_id="$in_client_id"
    secret="$in_client_secret"
    [[ "$unlock" == stored ]] && password="$in_master_password"
    in_client_id=""
    in_client_secret=""
    in_master_password=""
  else
    jl_log "The agent signs in with this account's personal API key (web vault: Settings > Security > Keys > API key)."
    ask_hidden "client_id: "
    client_id="$REPLY_SECRET"
  fi
  [[ "$client_id" =~ $NO_SPACE_RE ]] || jl_fail bad_input "" "the client_id must not be empty or contain spaces"
  if [[ "$JL_JSON" != 1 ]]; then
    ask_hidden "client_secret: "
    secret="$REPLY_SECRET"
  fi
  [[ -n "$secret" ]] || jl_fail bad_input "" "the client_secret must not be empty"
  if [[ "$unlock" == stored ]]; then
    if [[ "$JL_JSON" != 1 ]]; then
      ask_hidden "Master password (stored for the broker): "
      password="$REPLY_SECRET"
    fi
    [[ -n "$password" ]] || jl_fail bad_input "" "the master password must not be empty with --unlock stored"
  fi
  REPLY_SECRET=""
  if [[ "$unlock" == stored && "$scope" != collection:* ]]; then
    jl_log "Warning: ${UNLOCK_WARNING}"
  fi
  [[ "$JL_JSON" != 1 ]] || require_broker_json
  empty_bw_dir "$slug"
  [[ "$JL_JSON" != 1 ]] || jl_setup write running ',"message":"writing the instance file and secrets"'

  local data sdir new
  data="$(data_dir)"
  ADD_SLUG="$slug"
  jl_on_exit add_cleanup
  trap 'exit 130' INT TERM
  [[ -d "${data}/secrets/${slug}" ]] || ADD_NEW_SDIR="${data}/secrets/${slug}"
  new="$(ensure_dirs "$data" bw broker secrets "secrets/${slug}")"
  if printf '%s\n' "$new" | grep -qxF "${data}/secrets"; then
    chmod_own 711 "${data}/secrets"
  fi
  if [[ -e "$file" ]]; then
    # --force: the old instance file and secrets stay as backups until the check
    # passes. Backups left by an earlier FORCE=1 that was never checked (the
    # broker was down) hold the last account known to work, so they stay.
    if [[ ! -e "$(instance_backup "$slug")" ]]; then
      cp -p "$file" "$(instance_backup "$slug")"
      slug_op "$slug" "$SECRET_BACKUP" < /dev/null || jl_die "could not back up secrets/${slug}/"
    else
      jl_log "Keeping the backups of ${slug} from an earlier make vault-add FORCE=1 that was not checked yet"
    fi
    ADD_STAGE=backed
  fi
  write_secret "$slug" client_id "$client_id"
  write_secret "$slug" client_secret "$secret"
  if [[ "$unlock" == stored ]]; then
    write_secret "$slug" master_password "$password"
  else
    slug_op "$slug" "$SECRET_RM" master_password < /dev/null
  fi
  secret=""
  password=""

  # Before the broker restart: the broker reads the account from this file.
  ensure_store_dir
  ADD_WRITING=1
  store_write "$slug" "$(store_values "$mode" "$server" "$scope" "$unlock")"
  [[ "$ADD_STAGE" == backed ]] && ADD_STAGE=replaced || ADD_STAGE=written
  jl_log "Wrote ${file} and secrets/${slug}/"
  if [[ "$JL_JSON" == 1 ]]; then
    jl_setup write "done"
    check_account_json "$slug" "$unlock"
    return 0
  fi
  if ! env_true BITWARDEN_ENABLED; then
    upsert_env "$ENV_PATH" BITWARDEN_ENABLED 1
    jl_log "Set BITWARDEN_ENABLED=1"
  fi

  if [[ "$scope" != all ]]; then
    offer_setup "$slug" "$scope"
  fi
  check_account "$slug" "$unlock"
  ADD_STAGE=finished
}

ADD_SLUG=""
ADD_STAGE=""
ADD_NEW_SDIR=""
# 1 from the start of the instance file write: a run stopped during it may
# have written the file.
ADD_WRITING=0
# 1 once add recreated the broker with the new instance file.
ADD_RESTARTED=0

# add --force keeps the old instance file here until the check passes. A dot
# name: neither the broker nor the store lists it.
instance_backup() { printf '%s/instances/.%s.json.bak' "$(store_dir)" "$1"; }

# The old instance file and secrets back in place (add --force failed).
restore_backup() {
  local file bak
  file="$(instance_file "$1")"
  bak="$(instance_backup "$1")"
  if [[ -e "$bak" ]]; then
    mv -f "$bak" "$file"
  else
    rm -f "$file"
  fi
  slug_op "$1" "$SECRET_RESTORE" < /dev/null || jl_log "Could not restore secrets/$1/ from its .bak files"
}

drop_backup() {
  rm -f "$(instance_backup "$1")"
  slug_op "$1" "$SECRET_DROP_BACKUP" < /dev/null || true
}

# Exit cleanup of add (jl_on_exit): a run stopped before the instance file was written leaves
# no new secrets folder and no instance file, and a --force stopped before the
# check passed (bitwarden-setup failing, say) puts the old files back. With --json, any exit before the check passed (an error,
# SIGTERM) removes the instance file, secrets/<slug>/ and bw/<slug>/.
add_cleanup() {
  if [[ "$JL_JSON" == 1 ]]; then
    [[ "$ADD_STAGE" == finished ]] || add_rollback "$ADD_SLUG"
    return 0
  fi
  case "$ADD_STAGE" in
    backed | replaced) restore_backup "$ADD_SLUG" ;;
    "")
      [[ "$ADD_WRITING" != 1 ]] || rm -f "$(instance_file "$ADD_SLUG")"
      [[ -z "$ADD_NEW_SDIR" ]] || remove_secrets "$ADD_SLUG"
      ;;
  esac
}

# bw/<slug>/ holds the bw CLI's login. bw login --apikey takes an existing
# login as success, so a leftover one would skip the check of the new key.
empty_bw_dir() {
  remove_bw_dir "$1" \
    || jl_fail command_failed "" "could not empty $(data_dir)/bw/$1; run once: $(own_fix), then connect again"
}

# Removes bw/<slug>/ and returns 0 only once it is confirmed gone; 1 when a
# bw/ the host cannot search (left by uid 10001 or root) hides whether it is.
remove_bw_dir() {
  local bw d
  bw="$(data_dir)/bw"
  d="${bw}/$1"
  [[ -e "$bw" || -L "$bw" ]] || return 0
  [[ -d "$bw" && -x "$bw" ]] || return 1
  [[ -e "$d" || -L "$d" ]] || return 0
  rm -rf "${d:?}" 2>/dev/null || true
  [[ ! -e "$d" && ! -L "$d" ]]
}

# add failed its check (or, with --json, was stopped): the instance file, secrets/<slug>/ and
# bw/<slug>/ go (with --replace, the old instance file and secrets come back
# instead), and a broker that loaded the account is recreated without it.
# bw/<slug>/ goes last: until the recreate, the old broker may still write
# its sign-in there.
add_rollback() {
  local slug="$1" stage="$ADD_STAGE"
  ADD_STAGE=finished
  [[ -n "$slug" ]] || return 0
  case "$stage" in
    backed | replaced)
      # --replace: the old instance file and secrets go back in place.
      restore_backup "$slug"
      ;;
    *)
      rm -f "$(instance_file "$slug")" || true
      remove_secrets "$slug" || true
      ;;
  esac
  if [[ "$ADD_RESTARTED" == 1 ]]; then
    ADD_RESTARTED=0
    restart_broker 2>/dev/null || jl_log "The broker did not restart; it holds ${slug} until make up"
  fi
  remove_bw_dir "$slug" \
    || jl_log "Could not remove $(data_dir)/bw/${slug}; run once: $(own_fix), then remove it"
  return 0
}

# The public error name for a broker account's error_class, or nothing for none. add --json and
# status --json both report it (docs/bitwarden.md).
public_error_code() {
  case "$1" in
    auth) printf login_refused ;;
    network) printf server_unreachable ;;
    rate_limited) printf rate_limited ;;
    unknown) printf unknown ;;
  esac
}

# add --json: recreate the broker so it signs in with the new key, and keep
# the account only when it has: unlocked (stored unlock), or locked with
# logged_in=1 and no error (manual). Anything else rolls back and ends with an
# error line.
check_account_json() {
  local slug="$1" unlock="$2" wait="${VAULT_BROKER_WAIT:-60}" timed_out=0 kept="nothing was kept" kept_s="Nothing was kept"
  case "$ADD_STAGE" in
    backed | replaced)
      kept="the previous account is back in place"
      kept_s="The previous account is back in place"
      ;;
  esac
  jl_setup check running ',"message":"the broker is signing in"'
  ADD_RESTARTED=1
  if ! restart_broker; then
    add_rollback "$slug"
    jl_fail command_failed "" "the broker did not restart (docker compose --profile core --profile bitwarden up -d --no-deps bitwarden-broker); ${kept}"
  fi
  wait_for_account "$slug" "$unlock" || timed_out=1
  if [[ "$timed_out" == 0 && -z "$A_CLASS" ]]; then
    if [[ "$unlock" == stored && "$A_STATE" == unlocked ]] \
      || [[ "$unlock" == manual && "$A_STATE" == locked && "$A_LOGGED" == 1 ]]; then
      [[ "$ADD_STAGE" != replaced ]] || drop_backup "$slug"
      ADD_STAGE=finished
      jl_setup check "done"
      LOCKED_MANUAL=""
      note_locked_manual "$slug"
      local msg
      if [[ "$unlock" == stored ]]; then
        msg="${slug} is signed in and unlocked."
      else
        msg="${slug} is signed in and stays locked until you unlock it."
      fi
      [[ -z "$LOCKED_MANUAL" ]] || msg="${msg} $(locked_sentence)"
      jl_done "\"account\":$(jl_value "$slug"),\"message\":$(jl_str "$msg")"
      return 0
    fi
  fi
  add_rollback "$slug"
  # public_error_code's "unknown" is not one of add's error names, so it falls through to
  # command_failed below, with the class in the message.
  case "$(public_error_code "$A_CLASS")" in
    login_refused) jl_fail login_refused "" "Bitwarden refused the API key or master password for ${slug}; ${kept}" ;;
    server_unreachable) jl_fail server_unreachable "" "the broker could not reach the Bitwarden server for ${slug}; ${kept}" ;;
    rate_limited)
      if [[ "$A_RETRY" =~ $RETRY_RE ]] && (( 10#$A_RETRY > 0 )); then
        jl_fail rate_limited "" "Bitwarden is limiting sign-ins for ${slug}; try again in $((10#$A_RETRY)) s. ${kept_s}" "" ",\"retryAfter\":$((10#$A_RETRY))"
      fi
      jl_fail rate_limited "" "Bitwarden is limiting sign-ins for ${slug}; try again later. ${kept_s}"
      ;;
  esac
  if [[ "$timed_out" == 1 ]]; then
    jl_fail timeout "" "the broker did not finish signing in to ${slug} within ${wait} s; ${kept}"
  fi
  jl_fail command_failed "" "the broker reports ${slug} as ${A_STATE:-not loaded}${A_CLASS:+ (${A_CLASS})}; ${kept}"
}

# Creating the folder or collection and moving items into it need your own
# master password, so they run in bitwarden-setup (spec: Setup and seeding).
offer_setup() {
  local slug="$1" scope="$2" extra=""
  [[ "$scope" == collection:* ]] && extra=" --agent-email AGENT_EMAIL [--org ORG_ID]"
  if [[ ! -t 0 || ! -t 1 ]]; then
    jl_log "If ${scope} does not exist yet, create it and choose its items with bitwarden-setup:"
    jl_log "  docker compose run --rm bitwarden-setup create --slug ${slug} --email YOUR_EMAIL${extra}"
    jl_log "  docker compose run --rm bitwarden-setup seed --slug ${slug} --email YOUR_EMAIL"
    return 0
  fi
  local answer email agent="" org=""
  printf 'Create %s if it does not exist yet, and choose the items the agent can use, with bitwarden-setup? It asks for your own master password. [y/N] ' "$scope" >&2
  IFS= read -r answer || answer=""
  case "$(lower "$answer")" in y | yes) ;; *) return 0 ;; esac
  printf 'Your Bitwarden email: ' >&2
  IFS= read -r email
  valid_email "$email" || jl_die "not an email address: ${email}" bad_input
  local args=(create --slug "$slug" --email "$email")
  if [[ "$scope" == collection:* ]]; then
    printf "The agent member account's email: " >&2
    IFS= read -r agent
    valid_email "$agent" || jl_die "not an email address: ${agent}" bad_input
    printf 'Organization id (only when the collection does not exist yet; Enter to skip): ' >&2
    IFS= read -r org
    args+=(--agent-email "$agent")
    [[ -z "$org" ]] || args+=(--org "$org")
  fi
  if ! setup_run "${args[@]}"; then
    [[ "$ADD_STAGE" != replaced ]] \
      || jl_die "bitwarden-setup create failed; the previous account is back. make vault-add FORCE=1 again when ready"
    jl_die "bitwarden-setup create failed; the account is kept, run it again when ready"
  fi
  setup_run seed --slug "$slug" --email "$email" || jl_log "bitwarden-setup seed stopped; move items into the agent's folder or collection in a Bitwarden app"
}

# With the broker up, restart it so it loads the new instance, and report what it
# makes of the credentials. An auth error removes what add wrote.
check_account() {
  local slug="$1" unlock="$2" state class
  if ! broker_running; then
    jl_log "The broker checks the API key when it starts: make up, then make doctor"
    if [[ "$ADD_STAGE" == replaced ]]; then
      jl_log "The previous instance file is kept as $(instance_backup "$slug") (and secrets/${slug}/*.bak) until a check passes; make vault-add FORCE=1 again keeps them"
      ADD_STAGE=finished
    fi
    return 0
  fi
  jl_log "Restarting the broker so it loads ${slug}"
  ADD_RESTARTED=1
  restart_broker
  wait_for_account "$slug" "$unlock" || true
  # The row's own "-" for no error class, as these messages have always shown it.
  state="$A_STATE"
  class="${A_CLASS:--}"
  note_locked_manual "$slug"
  case "$state" in
    unlocked) jl_log "${slug}: signed in and unlocked" ;;
    locked)
      if [[ "$unlock" == manual ]]; then
        jl_log "${slug}: added; it stays locked until make vault-unlock SLUG=${slug}"
      else
        jl_log "${slug}: still locked; make doctor shows whether the unlock finished"
      fi
      ;;
    error)
      if [[ "$class" == auth ]]; then
        local kept="nothing was kept"
        [[ "$ADD_STAGE" != replaced ]] || kept="the previous instance file and secrets are back"
        add_rollback "$slug"
        jl_die "Bitwarden refused the API key or master password for ${slug} (auth); ${kept}"
      fi
      jl_log "${slug}: the broker reports an error (${class}); make doctor"
      ;;
    offline) jl_log "${slug}: the server is not reachable from the broker (${class}); make doctor" ;;
    *) jl_log "${slug}: the broker has not loaded it; make doctor shows why" ;;
  esac
  if [[ "$ADD_STAGE" == replaced ]]; then
    drop_backup "$slug"
    ADD_STAGE=written
  fi
}

# After a broker restart: the manual accounts it locked, except SKIP. Each is
# logged and added to LOCKED_MANUAL (space-separated). local uses stored unlock.
LOCKED_MANUAL=""
# The sentence for a done message that names LOCKED_MANUAL.
locked_sentence() {
  local names="${LOCKED_MANUAL# }"
  printf 'The broker restart locked %s; unlock them again.' "${names// /, }"
}
note_locked_manual() {
  local skip="$1" s
  load_accounts || true
  while IFS= read -r s; do
    [[ -n "$s" && "$s" != "$skip" && "$s" != local ]] || continue
    account_row "$s" && [[ "$A_STATE" == locked ]] || continue
    if [[ "$(instance_unlock "$s")" == manual ]]; then
      jl_log "${s} is locked after the restart: make vault-unlock SLUG=${s}"
      LOCKED_MANUAL="${LOCKED_MANUAL} ${s}"
    fi
  done <<< "$(account_slugs)"
  return 0
}

# --- unlock, lock, sync, requests, grant -----------------------------------

# The unlock of instance SLUG: its unlock value, manual when it has none (the
# manifest's default), empty when there is no instance file.
instance_unlock() {
  local f v
  f="$(instance_file "$1")"
  [[ -r "$f" ]] || return 0
  v="$(json_get unlock "$(cat "$f")")"
  printf '%s' "${v:-manual}"
}

need_manual() {
  jl_need_slug "$1"
  [[ "$1" != local ]] || jl_fail bad_input "" "local uses stored unlock; the broker unlocks it by itself"
  [[ -f "$(instance_file "$1")" ]] \
    || jl_fail not_found "" "no account '$1' in the add-on store — make vault-add"
  [[ "$(instance_unlock "$1")" == manual ]] \
    || jl_fail bad_input "" "$1 uses stored unlock; the broker unlocks it by itself"
}

# require_broker for --json: the broker_down error line.
require_broker_json() {
  broker_running || jl_fail broker_down "" "the Bitwarden broker is not running"
}

# save-login: one local login out of a Hermes profile's vault into a Bitwarden account. The export
# (compose/hermes/vault_export_login.py in hermes) pipes straight into broker.save_login, which
# posts it over the broker's Unix socket, so the password is never in this script's variables,
# argv or output. Only the broker's value-free answer is read back.
HANDLE_RE='^vault_[0-9a-f]{12}$'
cmd_save_login() {
  local slug="" handle="" profile=default replace="" origin="" identifier=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --account) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --origin) jl_need_value "$@"; origin="$2"; shift 2 ;;
      --identifier) jl_need_value "$@"; identifier="$2"; shift 2 ;;
      --handle) jl_need_value "$@"; handle="$2"; shift 2 ;;
      --profile) jl_need_value "$@"; profile="$2"; shift 2 ;;
      --replace) replace=1; shift ;;
      --json) shift ;;
      *) jl_die "unknown option for save-login: $1" bad_input ;;
    esac
  done
  [[ "$JL_JSON" == 1 ]] || jl_fail bad_input "" "save-login is for clients; pass --json"
  jl_need_slug "$slug"
  [[ "$handle" =~ $HANDLE_RE ]] || jl_fail bad_input "" "--handle must be a local vault handle (vault_ and 12 hex characters)"
  [[ -n "$origin" && -n "$identifier" ]] \
    || jl_fail bad_input "" "--origin and --identifier are required: the values the user approved (vault.login_created)"
  local home=/opt/data
  if [[ "$profile" != default ]]; then
    hermes_profile_is_live "${HERMES_DATA_DIR}/profiles/${profile}" \
      || jl_fail bad_input "" "no Hermes profile named ${profile}"
    home="/opt/data/profiles/${profile}"
  fi
  [[ "$slug" == local || -f "$(instance_file "$slug")" ]] \
    || jl_fail not_found "" "no account '${slug}' in the add-on store — make vault-add"
  require_broker_json
  svc_running hermes || jl_fail command_failed "" "hermes is not running — make up"
  local answer rcs export_rc save_rc
  answer="$(docker compose exec -T -u hermes -e "HERMES_HOME=${home}" hermes /opt/hermes/.venv/bin/python - "$handle" \
      < "${ROOT}/compose/hermes/vault_export_login.py" 2>/dev/null \
    | broker_exec python3 -m broker.save_login "$slug" --expect-origin "$origin" --expect-identifier "$identifier" \
        ${replace:+--replace} 2>/dev/null; echo "rcs=${PIPESTATUS[*]}")" || true
  rcs="${answer##*rcs=}"
  answer="${answer%rcs=*}"
  export_rc="${rcs%% *}"
  save_rc="${rcs##* }"
  case "$export_rc" in
    0) ;;
    3) jl_fail unknown_handle "" "profile ${profile} has no local login ${handle}" ;;
    *) jl_fail command_failed "" "could not read ${handle} from profile ${profile}'s local vault; make doctor" ;;
  esac
  local saved
  case "$save_rc" in
    0)
      saved="$(jl_line_get "$answer" handle)"
      [[ "$saved" == "bwbroker:${slug}/"* ]] || jl_fail command_failed "" "the broker's answer had no handle"
      jl_done "\"account\":$(jl_str "$slug"),\"origin\":$(jl_value "$origin"),\"identifier\":$(jl_value "$identifier"),\"handle\":$(jl_str "$saved"),\"created\":$([[ "$(jl_line_get "$answer" created)" == true ]] && echo true || echo false)"
      ;;
    2) jl_fail account_locked "" "${slug} is locked — make vault-unlock SLUG=${slug}" ;;
    3) jl_fail not_found "" "the broker has no account ${slug}; it reads the instance store when it starts (make up)" ;;
    4)
      saved="$(jl_line_get "$answer" handle)"
      [[ "$saved" == "bwbroker:${slug}/"* ]] || saved=""
      jl_fail already_saved "" "${slug} already has this login; pass --replace to set its password" "" \
        "${saved:+,\"handle\":$(jl_str "$saved")}"
      ;;
    5) jl_fail command_failed "" "the broker refused the login from ${handle}" ;;
    6) jl_fail login_changed "" "${handle} no longer matches the origin and identifier the user approved; nothing was saved" ;;
    *) jl_fail unavailable "" "the broker could not save the login to ${slug}; make doctor" ;;
  esac
}

# unlock --json reads {"master_password"} from stdin and makes one attempt.
cmd_unlock() {
  local slug=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --json) shift ;;
      *) jl_die "unknown option for unlock: $1" bad_input ;;
    esac
  done
  need_manual "$slug"
  if [[ "$JL_JSON" == 1 ]]; then
    local in_master_password=""
    jl_read_input master_password
    [[ -n "$in_master_password" ]] || jl_fail bad_input "" "master_password is empty"
    require_broker_json
    local jrc=0
    printf '%s\n' "$in_master_password" | broker_exec python3 -m broker.unlock "$slug" >/dev/null 2>&1 || jrc=$?
    in_master_password=""
    case "$jrc" in
      0) jl_done ""; return 0 ;;
      2) jl_fail login_refused "" "the master password was refused" ;;
      3) jl_fail not_found "" "the broker has no manual account ${slug}; it reads the instance store when it starts (make up)" ;;
      *) jl_fail command_failed "" "the broker could not unlock ${slug}; make doctor" ;;
    esac
  fi
  require_broker
  local tries=1 rc password
  [[ -t 0 ]] && tries=3
  for _ in $(seq 1 "$tries"); do
    ask_hidden "Master password for ${slug}: "
    password="$REPLY_SECRET"
    REPLY_SECRET=""
    [[ -n "$password" ]] || jl_die "no password entered" bad_input
    rc=0
    printf '%s\n' "$password" | broker_exec python3 -m broker.unlock "$slug" >/dev/null 2>&1 || rc=$?
    password=""
    case "$rc" in
      0) jl_log "${slug} is unlocked until the broker restarts or make vault-lock SLUG=${slug}"; return 0 ;;
      2) jl_log "Wrong master password." ;;
      3) jl_die "the broker has no manual account ${slug}; it reads the instance store when it starts (make up)" not_found ;;
      *) jl_die "the broker could not unlock ${slug}; make doctor" ;;
    esac
  done
  jl_die "${slug} is still locked"
}

cmd_lock() {
  local slug=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      --json) shift ;;
      *) jl_die "unknown option for lock: $1" bad_input ;;
    esac
  done
  need_manual "$slug"
  if [[ "$JL_JSON" == 1 ]]; then
    require_broker_json
  else
    require_broker
  fi
  local rc=0
  broker_exec python3 -m broker.unlock --lock "$slug" >/dev/null 2>&1 || rc=$?
  case "$rc" in
    0) if [[ "$JL_JSON" == 1 ]]; then jl_done ""; else jl_log "${slug} is locked"; fi ;;
    3) jl_fail not_found "" "the broker has no manual account ${slug}" ;;
    *) jl_fail command_failed "" "the broker could not lock ${slug}; make doctor" ;;
  esac
}

# sync --json: the broker's reply (synced, and busy or reason when it sets
# them) as the members of the done line.
cmd_sync() {
  if [[ $# -eq 1 && "$1" == --json ]]; then
    require_broker_json
    local reply members
    reply="$(broker_cli sync --json)" || jl_fail command_failed "" "the broker could not sync; make doctor"
    members="$(printf '%s' "$reply" | members_of_object)" \
      || jl_fail command_failed "" "the broker's sync reply is not a JSON object"
    jl_done "$members"
    return 0
  fi
  [[ $# -eq 0 ]] || jl_die "sync takes no options" bad_input
  require_broker
  broker_cli sync
}

# status --json: the done line's accounts array, sorted by slug, for Boundary:
# each instance file in the add-on store, and local when make vault-init wrote
# broker/local-account.json. An account the broker refused (or that cannot be
# read, or whose file name breaks the slug rule) is
# {"file","slug","state":"refused","error"} with error bad_file, bad_slug or
# missing_client_id; slug is null when the file name gives none.
#
# The done line's signer member carries the sign-in signer's state from the
# broker: ready, busy, sandbox_unavailable, or down when the broker is not
# running, does not answer or reports anything else.
cmd_status() {
  local json=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --json) json=1; shift ;;
      *) usage_error "unknown option '${1}'; run vault.sh --help" ;;
    esac
  done
  [[ "$json" == 1 ]] || usage_error "status needs --json; run vault.sh --help"
  local up=0
  if broker_running && load_accounts; then
    up=1
  fi
  local list="" f lf
  for f in "$(store_dir)"/instances/*.json; do
    [[ -e "$f" ]] || continue
    f="$(basename "$f")"
    list="${list}${f%.json}"$'\t'"${f}"$'\n'
  done
  lf="$(local_account_file)"
  if [[ -e "$lf" ]]; then
    list="${list}local"$'\t'"broker/local-account.json"$'\n'
  fi
  local slug name sj cause text mode scope unlock st ec retry err rows="" row
  while IFS=$'\t' read -r slug name; do
    [[ -n "$slug" ]] || continue
    cause=""
    sj="$(jl_value "$slug")"
    if [[ "$name" == */* ]]; then
      # load_file dies on a file it cannot read, so a subshell that prints no
      # error line.
      if ! text="$(JL_JSON=0 load_file "$lf" optional 2>/dev/null && printf '%s' "$FILE_TEXT")"; then
        cause=bad_file
      elif [[ -z "$text" ]]; then
        continue
      fi
      mode=local
      unlock=stored
    elif ! valid_slug "$slug" || [[ "$slug" == local ]]; then
      cause=bad_slug
      sj=null
    elif [[ ! -r "$(store_dir)/instances/${name}" ]]; then
      cause=bad_file
    else
      text="$(cat "$(store_dir)/instances/${name}")"
      mode="$(json_get mode "$text")"
      unlock="$(json_get unlock "$text")"
      [[ -n "$unlock" ]] || unlock=manual
    fi
    if [[ -z "$cause" && "$up" == 1 ]]; then
      cause="$(refused_cause "$name")"
      case "$cause" in
        "" | bad_file | bad_slug | missing_client_id) ;;
        *) cause=bad_file ;;
      esac
    fi
    if [[ -n "$cause" ]]; then
      rows="${rows:+${rows},}{\"file\":$(jl_value "$name"),\"slug\":${sj},\"state\":\"refused\",\"error\":\"${cause}\"}"
      continue
    fi
    scope="$(json_get scope "$text")"
    [[ -n "$scope" ]] || scope="folder:Agent"
    if [[ "$up" == 1 ]] && account_row "$slug"; then
      st="$A_STATE"; ec="$A_CLASS"; retry="$A_RETRY"
      err="$(public_error_code "$ec")"
      if [[ -n "$err" ]]; then err="\"${err}\""; else err=null; fi
      if [[ "$retry" =~ $RETRY_RE ]]; then :; else retry=null; fi
    else
      st=offline; retry=null
      if [[ "$up" == 1 ]]; then err='"not_loaded"'; else err='"broker_down"'; fi
    fi
    # mode, scope and unlock are JSON string contents already (json_get).
    row="{\"slug\":${sj},\"mode\":\"${mode}\",\"scope\":\"${scope}\",\"unlock\":\"${unlock}\",\"state\":$(jl_value "$st"),\"error\":${err},\"retry_after\":${retry}}"
    rows="${rows:+${rows},}${row}"
  done <<< "$(printf '%s' "$list" | LC_ALL=C sort -t $'\t' -k1,1)"
  local signer=down
  if [[ "$up" == 1 ]]; then
    signer="$(broker_cli signer 2>/dev/null || true)"
    case "$signer" in
      ready | busy | sandbox_unavailable) ;;
      *) signer=down ;;
    esac
  fi
  jl_done "\"accounts\":[${rows}],\"signer\":\"${signer}\""
  return 0
}

# requests --json: the broker's pending and recent lists as the members of
# the done line.
cmd_requests() {
  local json=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --json) json=1; shift ;;
      *) jl_die "unknown option for requests: $1" bad_input ;;
    esac
  done
  if [[ "$json" == 1 ]]; then
    require_broker_json
    local reply members
    reply="$(broker_cli requests --json)" || jl_fail command_failed "" "the broker could not list the requests; make doctor"
    members="$(printf '%s' "$reply" | members_of_object)" \
      || jl_fail command_failed "" "the broker's requests reply is not a JSON object"
    jl_done "$members"
  else
    require_broker
    broker_cli requests
  fi
}

# A value from local/state, which local-init writes; empty when there is none.
# Call it in this shell, then read STATE_VALUE.
STATE_VALUE=""
state_get() {
  load_file "$(data_dir)/local/state" optional
  STATE_VALUE="$(text_get "$1")"
}

# --- remove, open -----------------------------------------------------------

REVOKE_REMINDER="The API key still exists in Bitwarden; revoke it there (Settings > Security > Keys) if you are done with it"

# remove --json: the same removal, ending with a done line whose message is
# the revoke reminder.
cmd_remove() {
  local slug=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --json) shift ;;
      --slug) jl_need_value "$@"; slug="$2"; shift 2 ;;
      *) jl_fail bad_input "" "unknown option for remove: $1" ;;
    esac
  done
  jl_need_slug "$slug"
  [[ "$slug" != local ]] \
    || jl_fail bad_input "" "the local account is part of make vault-init; BITWARDEN_LOCAL_ENABLED=0 and make up turn local mode off"
  # --json with no instance file: removes what is left and ends with done.
  local data had_file=1
  data="$(data_dir)"
  if [[ ! -f "$(instance_file "$slug")" ]]; then
    [[ "$JL_JSON" == 1 ]] || need_account "$slug"
    had_file=0
  fi
  # Aside before the restart, so the broker no longer loads the account. A
  # failed restart (or any exit before the end) puts it back: the store still
  # lists the account, and addon.sh disconnect's retry runs this again, finds
  # the secrets gone and ends with done.
  if [[ "$had_file" == 1 ]]; then
    REMOVE_SLUG="$slug"
    jl_on_exit remove_cleanup
    trap 'exit 130' INT TERM
    mv -f "$(instance_file "$slug")" "$(instance_aside "$slug")"
  fi
  rm -f "$(instance_backup "$slug")"
  remove_secrets "$slug"
  if [[ "$had_file" == 1 ]]; then
    jl_log "Removed ${slug}: its instance file and secrets"
  else
    jl_log "${slug} has no instance file; removing its secrets and bw/${slug} if they are left"
  fi
  if broker_running && { [[ "$had_file" == 1 ]] || broker_may_hold "$slug"; }; then
    if [[ "$JL_JSON" == 1 ]]; then
      if ! restart_broker; then
        remove_bw_dir "$slug" \
          || jl_log "Could not remove ${data}/bw/${slug}; run once: $(own_fix), then remove it"
        jl_fail command_failed "" "removed the secrets of ${slug}, but the broker did not restart; disconnect ${slug} again to finish"
      fi
    else
      restart_broker || jl_die "removed the secrets of ${slug}, but the broker did not restart; make vault-remove SLUG=${slug} again finishes"
    fi
    jl_log "Restarted the broker, which no longer holds ${slug}"
    note_locked_manual "$slug"
  fi
  rm -f "$(instance_aside "$slug")"
  REMOVE_SLUG=""
  # After the restart, so the broker no longer writes there.
  remove_bw_dir "$slug" \
    || jl_log "Could not remove ${data}/bw/${slug}; run once: $(own_fix), then remove it"
  jl_log "$REVOKE_REMINDER"
  if [[ "$JL_JSON" == 1 ]]; then
    local msg="${REVOKE_REMINDER}."
    [[ "$had_file" == 1 ]] || msg="${slug} had no instance file; removed its secrets and bw/${slug} if they were left. ${msg}"
    [[ -z "$LOCKED_MANUAL" ]] || msg="${msg} $(locked_sentence)"
    jl_done "\"account\":$(jl_value "$slug"),\"message\":$(jl_str "$msg")"
  fi
}

# remove moves the instance file here while the broker restarts. A dot name:
# neither the broker nor the store lists it.
instance_aside() { printf '%s/instances/.%s.json.removing' "$(store_dir)" "$1"; }
REMOVE_SLUG=""
# Exit cleanup of remove (jl_on_exit): an instance file still aside goes back.
remove_cleanup() {
  [[ -n "$REMOVE_SLUG" ]] || return 0
  [[ ! -e "$(instance_aside "$REMOVE_SLUG")" ]] \
    || mv -f "$(instance_aside "$REMOVE_SLUG")" "$(instance_file "$REMOVE_SLUG")"
  return 0
}

# The web vault's name in the browser: its own, so it shares no cookies with
# other localhost apps. setup/tls.py BROWSER_NAME.
BROWSER_HOST=vaultwarden.localhost

# HTTPS through vaultwarden-tls: the web vault refuses plain-HTTP servers, localhost included.
local_url() { printf 'https://%s:%s' "$BROWSER_HOST" "$(env_get VAULTWARDEN_PORT 8222)"; }

# The addresses the host's resolver gives for $1, one per line; nothing when it
# gives none or there is no way to ask it.
resolve_host() {
  if command -v getent >/dev/null 2>&1; then
    getent ahosts "$1" 2>/dev/null | awk '{ print $1 }'
  elif command -v dscacheutil >/dev/null 2>&1; then
    dscacheutil -q host -a name "$1" 2>/dev/null | awk '/_address:/ { print $2 }'
  fi
  return 0
}

# The /etc/hosts line to add when BROWSER_HOST does not resolve to loopback only.
# A system setting, so vault.sh prints it and never runs it.
hosts_hint() {
  local addrs
  addrs="$(resolve_host "$BROWSER_HOST" | sort -u)"
  if [[ -n "$addrs" ]] && ! printf '%s\n' "$addrs" | grep -qvE '^(127\.|::1$)'; then
    return 0
  fi
  jl_log "${BROWSER_HOST} does not resolve to this machine, so your browser cannot reach $(local_url). Add it to /etc/hosts once:"
  jl_log "  echo '127.0.0.1 ${BROWSER_HOST}' | sudo tee -a /etc/hosts"
}

# How to trust the local CA in the browser, which the user does once before
# registering. A security setting, so vault.sh prints it and never runs it.
trust_hint() {
  local ca
  ca="$(data_dir)/secrets/local/tls/ca.crt"
  jl_log "Before you open $(local_url), trust the local CA in your browser once. It covers only vaultwarden.vault.internal and ${BROWSER_HOST}."
  if [[ "$(uname -s)" == Darwin ]]; then
    jl_log "  security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db '${ca}'"
    jl_log "  (Safari, Chrome and other browsers that use the macOS keychain; Firefox imports it under Settings > Privacy & Security > View Certificates > Authorities.)"
  else
    jl_log "  Import ${ca} as a certificate authority in your browser's certificate settings."
  fi
}

cmd_open() {
  [[ $# -eq 0 ]] || jl_die "open takes no options" bad_input
  env_true BITWARDEN_LOCAL_ENABLED \
    || jl_die "local mode is off (BITWARDEN_LOCAL_ENABLED=0); make vault-init sets it up"
  local url
  url="$(local_url)"
  if command -v open >/dev/null 2>&1; then
    open "$url"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1
  else
    printf '%s\n' "$url"
  fi
}

# Every folder the broker mounts exists before compose starts it: on Linux,
# Docker would create a missing one as root, which HERMES_UID cannot write, and
# Podman refuses to start the broker (CR 0035). broker-api/ is api-token's.
broker_dirs() {
  ensure_store_dir
  local data new
  data="$(data_dir)"
  new="$(ensure_dirs "$data" bw broker secrets)"
  if printf '%s\n' "$new" | grep -qxF "${data}/secrets"; then
    chmod_own 711 "${data}/secrets"
  fi
}

# Run by make up before docker compose up. Silent while BITWARDEN_ENABLED is off.
cmd_pre_up() {
  env_true BITWARDEN_ENABLED || return 0
  broker_dirs
}

# The add-on's prepare hook: addon.sh enable runs it before it writes
# BITWARDEN_ENABLED, so it does not read the flag. Creates what the broker
# mounts from the add-on's data dir, the API token included.
cmd_prepare() {
  local a
  for a in "$@"; do
    [[ "$a" == --json ]] || usage_error "unknown option '${a}'; run vault.sh --help"
  done
  broker_dirs
  cmd_api_token
  jl_done ""
}

# The bearer token for the broker's API, in its own folder under the add-on's
# data dir: the broker reads it, and hermes mounts that one folder read-only, so
# the plugin can send it without seeing any other secret. Created whatever
# BITWARDEN_ENABLED says, because hermes mounts it on the core profile and
# compose refuses to start a service whose bind-mount source is missing.
# make ensure-local (and so make up) and scripts/setup.sh run this.
cmd_api_token() {
  local file
  file="$(data_dir)/broker-api/api-token"
  # shellcheck disable=SC2034 # read by lib/secret.sh
  SECRET_FILE_FIX="run once: $(own_fix)"
  ensure_secret_file "$file" warn || jl_die "$WARN_LAST"
  [[ "$SECRET_FILE_CREATED" == 0 ]] || jl_log "Created the broker API token (${file})"
  if [[ "${1:-}" == "--print" ]]; then printf '%s\n' "$file"; fi
}

# The bootstraps leave $PLUGINS_MARKER in a profile's home when they change its
# add-on login backends (bootstrap-api-profile.sh register_addon_vault_backends).
# Turning the add-on on or off does not recreate hermes, so the running gateway
# is asked to reload its plugins for each marked profile, through Hermes' own
# reload-plugins control verb. Tools reach new sessions; open ones keep theirs.
# A marker stays until a reload succeeds. With hermes stopped there is nothing
# to reload: it loads the config when it starts, and the marker is cleared later.
# plugins_marked NAME DIR: sets cmd_reload_plugins' found when DIR has the marker.
plugins_marked() {
  [[ -e "$2/$PLUGINS_MARKER" ]] && found=1
  return 0
}

cmd_reload_plugins() {
  local found=""
  [[ -e "$HERMES_DATA_DIR/$PLUGINS_MARKER" ]] && found=1
  hermes_each_live_profile "$HERMES_DATA_DIR" plugins_marked
  [[ -n "$found" ]] || return 0
  command -v docker >/dev/null 2>&1 || return 0
  svc_running hermes || return 0
  local result
  if ! result="$(docker compose exec -T hermes /opt/hermes/.venv/bin/python - "$PLUGINS_MARKER" <<'PY' 2>&1
import os
import sys
from pathlib import Path

sys.path.insert(0, "/opt/hermes")
from gateway.control_socket import reload_gateway_plugins
sys.path.insert(0, "/bootstrap")
from hermes_profiles import live_homes

marker = sys.argv[1]
root = Path(os.environ.get("HERMES_HOME") or "/opt/data")
for name, home in live_homes(root):
    flag = home / marker
    if not flag.exists():
        continue
    answer = reload_gateway_plugins(home)
    if answer is None and home != root:  # a profile the multiplexer serves
        answer = reload_gateway_plugins(root, profile_home=home)
    if answer and answer.get("reloaded"):
        flag.unlink()
        print(f"ok\t{name}")
    else:
        print(f"fail\t{name}\t{(answer or {}).get('error') or 'no gateway answered'}")
PY
)"; then
    jl_log "Could not ask the gateway to reload its plugins; make restart applies the add-on change"
    return 0
  fi
  local status name reason
  while IFS=$'\t' read -r status name reason; do
    case "$status" in
      ok) jl_log "Reloaded plugins for the ${name} profile" ;;
      fail) jl_log "The gateway did not reload plugins for ${name} (${reason}); make restart applies the add-on change" ;;
    esac
  done <<< "$result"
}

# Run by make up after docker compose up.
cmd_up_hook() {
  cmd_reload_plugins
}

# --- init -------------------------------------------------------------------

cmd_init() {
  local owner="" wait="$INIT_WAIT_SECONDS"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --owner) jl_need_value "$@"; owner="$2"; shift 2 ;;
      *) jl_die "unknown option for init: $1" bad_input ;;
    esac
  done
  local data new
  data="$(data_dir)"
  # Step 1 of the order: every bind-mount source exists before any container runs.
  ensure_store_dir
  new="$(ensure_dirs "$data" bw broker secrets secrets/local secrets/local/tls \
    local local/tls local/tls/server local/vaultwarden)"
  ensure_dirs "$data" vaultwarden >/dev/null
  # Only a secrets/ this run made: one that exists keeps its mode.
  if printf '%s\n' "$new" | grep -qxF "${data}/secrets"; then
    chmod_own 711 "${data}/secrets"
  fi

  hosts_hint

  local step recorded
  state_get STEP
  step="$STATE_VALUE"
  state_get OWNER_EMAIL
  recorded="$(lower "$STATE_VALUE")"
  if ! env_true BITWARDEN_LOCAL_ENABLED; then
    upsert_env "$ENV_PATH" BITWARDEN_LOCAL_ENABLED 1
    jl_log "Set BITWARDEN_LOCAL_ENABLED=1"
  fi
  if [[ "$step" == role ]]; then
    jl_log "Local mode is already set up for ${recorded:-its owner}."
    local lf
    lf="$(local_account_file)"
    # A repair: when the local account's files were removed after setup, local-init writes
    # them again from local/state without signing in.
    if [[ -n "$recorded" ]] && { [[ ! -e "$lf" ]] || [[ ! -e "$(data_dir)/secrets/local/client_id" ]]; }; then
      setup_run local-init --owner "$recorded" --signup-url "$(local_url)" \
        || jl_die "bitwarden-setup local-init could not write the local account; make vault-init again retries it"
    fi
    finish_init
    return 0
  fi

  [[ -n "$owner" ]] || owner="${VAULT_OWNER_EMAIL:-$(env_get VAULT_OWNER_EMAIL)}"
  [[ -n "$owner" ]] || owner="$recorded"
  if [[ -z "$owner" ]]; then
    [[ -t 0 ]] || jl_die "pass --owner or set VAULT_OWNER_EMAIL: the address you will sign in to the web vault with" bad_input
    printf 'Your email address for the web vault (it becomes the organization Owner): ' >&2
    IFS= read -r owner
  fi
  owner="$(lower "$owner")"
  valid_email "$owner" || jl_die "not an email address: ${owner}" bad_input
  if [[ -n "$recorded" && "$owner" != "$recorded" ]]; then
    jl_die "make vault-init already invited ${recorded}; run it with VAULT_OWNER_EMAIL=${recorded}"
  fi
  docker info >/dev/null 2>&1 || jl_die "Docker daemon is not running"

  local url
  url="$(local_url)"
  if [[ "$step" != confirmed ]]; then
    setup_run tls || jl_die "bitwarden-setup tls failed"
    setup_run admin-token || jl_die "bitwarden-setup admin-token failed"
  fi
  jl_log "Starting the local Vaultwarden"
  docker compose --profile vault up -d --wait vaultwarden vaultwarden-tls \
    || jl_die "Vaultwarden did not become healthy — docker compose logs vaultwarden vaultwarden-tls"

  if [[ "$step" != confirmed ]]; then
    trust_hint
    local rc=0
    setup_run local-init --owner "$owner" --signup-url "$url" --wait "$wait" || rc=$?
    case "$rc" in
      0) ;;
      4) jl_die "Register ${owner} at ${url}, then run make vault-init again; it picks up from here" ;;
      *) jl_die "bitwarden-setup local-init stopped (see above); make vault-init again picks up from the last finished step" ;;
    esac
  fi

  jl_log "Last step: you sign in once so the agent account becomes a plain User with access to the Agent collection only"
  setup_run role --slug local --email "$owner" \
    || jl_die "bitwarden-setup role failed; make vault-init again retries this step"
  jl_log "Local mode is set up."
  finish_init
}

finish_init() {
  if ! env_true BITWARDEN_ENABLED; then
    upsert_env "$ENV_PATH" BITWARDEN_ENABLED 1
    jl_log "Set BITWARDEN_ENABLED=1"
  fi
  jl_log "The local Vaultwarden holds what you store in local mode, and nothing else has a copy unless you back it up: scripts/vault.sh backup DIR."
  jl_log "Web vault: $(local_url) (make vault-open). Next: make up"
}

# --- backup and restore -------------------------------------------------------

vaultwarden_cid() {
  command -v docker >/dev/null 2>&1 || return 0
  docker compose --profile vault ps --status running -q vaultwarden 2>/dev/null | head -1
}

# The sqlite3 online backup of db.sqlite3 into DEST/db.sqlite3.
backup_db() {
  local vw="$1" dest="$2" cid image
  cid="$(vaultwarden_cid)"
  image="$(env_get IMAGE_PREFIX assistant)-bitwarden-broker:local"
  local script='import os, sqlite3
src = sqlite3.connect("file:/data/db.sqlite3?mode=ro", uri=True)
dst = sqlite3.connect("/backup/db.sqlite3")
src.backup(dst)
dst.close(); src.close()
os.chmod("/backup/db.sqlite3", 0o600)
os.chown("/backup/db.sqlite3", int(os.environ["OWNER_UID"]), int(os.environ["OWNER_GID"]))'
  if [[ -n "$cid" ]]; then
    # In a container that shares Vaultwarden's mounts, so sqlite's locks are
    # the ones Vaultwarden takes.
    docker run --rm --network none --user 0:0 --volumes-from "$cid" -v "${dest}:/backup" \
      -e OWNER_UID="$(id -u)" -e OWNER_GID="$(id -g)" --entrypoint python3 "$image" -c "$script"
  elif command -v sqlite3 >/dev/null 2>&1; then
    (cd "$dest" && sqlite3 "${vw}/db.sqlite3" ".backup db.sqlite3")
    chmod 600 "${dest}/db.sqlite3"
  else
    docker run --rm --network none --user 0:0 -v "${vw}:/data" -v "${dest}:/backup" \
      -e OWNER_UID="$(id -u)" -e OWNER_GID="$(id -g)" --entrypoint python3 "$image" -c "$script"
  fi
}

cmd_backup() {
  local dir="${1:-}"
  [[ -n "$dir" && $# -eq 1 ]] || jl_die "usage: scripts/vault.sh backup DIR" bad_input
  if [[ -d "$dir" && -n "$(ls -A "$dir" 2>/dev/null)" ]]; then
    jl_die "${dir} is not empty; back up into a new folder" bad_input
  fi
  (umask 077 && mkdir -p "$dir")
  dir="$(cd "$dir" && pwd -P)"
  local data vw f
  data="$(data_dir)"
  vw="${data}/vaultwarden"
  mkdir -p "${dir}/vaultwarden"
  if [[ -f "${vw}/db.sqlite3" ]]; then
    backup_db "$vw" "${dir}/vaultwarden" || jl_die "the database backup failed"
    for f in "${vw}"/rsa_key* "${vw}/config.json"; do
      [[ -e "$f" ]] && cp -p "$f" "${dir}/vaultwarden/"
    done
    for f in attachments sends; do
      [[ -d "${vw}/${f}" ]] && cp -Rp "${vw}/${f}" "${dir}/vaultwarden/"
    done
  else
    jl_log "No local Vaultwarden database; copying the secrets, the local account and the instance files only"
  fi
  for f in secrets local; do
    [[ -d "${data}/${f}" ]] && cp -Rp "${data}/${f}" "${dir}/"
  done
  if [[ -f "$(local_account_file)" ]]; then
    (umask 077 && mkdir -p "${dir}/broker")
    cp -p "$(local_account_file)" "${dir}/broker/"
  fi
  [[ -d "$(store_dir)/instances" ]] && cp -Rp "$(store_dir)/instances" "${dir}/instances"
  jl_log "Backed up to ${dir}. It holds master passwords and API keys; keep it as safe as the vault."
}

cmd_restore() {
  local dir="" force=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --force) force=1; shift ;;
      -*) jl_die "unknown option for restore: $1" bad_input ;;
      *) [[ -z "$dir" ]] || jl_die "usage: scripts/vault.sh restore DIR [--force]" bad_input; dir="$1"; shift ;;
    esac
  done
  [[ -n "$dir" ]] || jl_die "usage: scripts/vault.sh restore DIR [--force]" bad_input
  [[ -d "${dir}/vaultwarden" || -d "${dir}/secrets" ]] || jl_die "${dir} is not a scripts/vault.sh backup" bad_input
  [[ -z "$(vaultwarden_cid)" ]] \
    || jl_die "stop Vaultwarden first: docker compose stop vaultwarden vaultwarden-tls"
  local data vw existing="" f
  data="$(data_dir)"
  vw="${data}/vaultwarden"
  [[ -e "${vw}/db.sqlite3" ]] && existing="${existing} vaultwarden/db.sqlite3"
  [[ -n "$(ls -A "${data}/secrets" 2>/dev/null)" ]] && existing="${existing} secrets/"
  [[ -n "$(ls -A "${data}/local" 2>/dev/null)" ]] && existing="${existing} local/"
  [[ -e "$(local_account_file)" ]] && existing="${existing} broker/local-account.json"
  [[ -n "$(ls -A "$(store_dir)/instances" 2>/dev/null)" ]] && existing="${existing} instances/"
  if [[ -n "$existing" && -z "$force" ]]; then
    jl_die "restoring would overwrite${existing}; pass --force to restore anyway: the database is replaced, while secrets/, local/ and instances/ are merged, so accounts added after the backup are kept" exists
  fi
  mkdir -p "$vw"
  if [[ -f "${dir}/vaultwarden/db.sqlite3" ]]; then
    rm -f "${vw}/db.sqlite3" "${vw}/db.sqlite3-wal" "${vw}/db.sqlite3-shm"
    for f in "${dir}"/vaultwarden/*; do
      [[ -e "$f" ]] || continue
      rm -rf "${vw:?}/$(basename "$f")"
      cp -Rp "$f" "${vw}/"
    done
  fi
  for f in secrets local; do
    if [[ -d "${dir}/${f}" ]]; then
      (umask 077 && mkdir -p "${data}/${f}")
      cp -Rp "${dir}/${f}/." "${data}/${f}/"
    fi
  done
  if [[ -f "${dir}/broker/local-account.json" ]]; then
    (umask 077 && mkdir -p "${data}/broker")
    cp -p "${dir}/broker/local-account.json" "${data}/broker/"
  fi
  if [[ -d "${dir}/instances" ]]; then
    ensure_store_dir
    cp -Rp "${dir}/instances/." "$(store_dir)/instances/"
  fi
  # secrets/, local/ and instances/ were merged, not replaced: an account added after the backup is
  # still there, and the broker loads it even though the restored database may not hold its user.
  jl_log "Restored from ${dir}. Accounts added since the backup are kept. Next: make up"
}

jl_scan_json "$@"
# Commands that print no done line reject --json.
jl_reject_json vault.sh "${1:-}" init open backup restore up-hook pre-up api-token reload-plugins help -h --help

case "${1:-}" in
  init) shift; cmd_init "$@" ;;
  add) shift; cmd_add "$@" ;;
  unlock) shift; cmd_unlock "$@" ;;
  save-login) shift; cmd_save_login "$@" ;;
  lock) shift; cmd_lock "$@" ;;
  sync) shift; cmd_sync "$@" ;;
  status) shift; cmd_status "$@" ;;
  requests) shift; cmd_requests "$@" ;;
  remove) shift; cmd_remove "$@" ;;
  open) shift; cmd_open "$@" ;;
  up-hook) cmd_up_hook ;;
  pre-up) cmd_pre_up ;;
  prepare) shift; cmd_prepare "$@" ;;
  api-token) shift; cmd_api_token "$@" ;;
  reload-plugins) cmd_reload_plugins ;;
  backup) shift; cmd_backup "$@" ;;
  restore) shift; cmd_restore "$@" ;;
  -h | --help | help) usage ;;
  *) usage_error "unknown command '${1:-}'; run vault.sh --help" ;;
esac
