# shellcheck shell=bash
# The connect and disconnect hooks crm.sh and todo.sh give addon.sh: option
# parsing, the disconnect hook itself, and the parts of connect both run on
# the values on stdin (the sanity and local checks, and each key's MCP
# probe). Product names, error names and messages come from the caller, so
# each script's protocol lines stay its own. budget.sh has its own hook_args.
#
# Source after json-lines.sh, env.sh and mcp-probe.sh. The caller sets STORE
# (the add-on's directory in the data root).
#
# bash 3.2 compatible.

# hook_parse SCRIPT CMD NOTE ARGS...: "--slug SLUG --json", and for connect
# --replace (addon.sh connect --force, which changes nothing in the hook).
# Sets HOOK_SLUG. Without --json the run ends with bad_input and a message
# that the command is addon.sh's hook; NOTE is added to its end.
hook_parse() {
  local script="$1" cmd="$2" note="$3" json=""
  shift 3
  HOOK_SLUG=""
  [[ "$cmd" != connect ]] || note=", values on stdin${note}"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --slug) jl_need_value "$@"; HOOK_SLUG="$2"; shift 2 ;;
      --json) json=1; shift ;;
      --replace) [[ "$cmd" == connect ]] || jl_die "unknown option for ${cmd}: $1" bad_input; shift ;;
      *) jl_die "unknown option for ${cmd}: $1" bad_input ;;
    esac
  done
  [[ -n "$json" ]] || jl_die "${cmd} is addon.sh's hook: ${script} ${cmd} --slug S --json${note}" bad_input
  jl_need_slug "$HOOK_SLUG"
}

# disconnect_hook SCRIPT NOTE MESSAGE ARGS...: addon.sh's disconnect hook,
# which removes the instance files afterwards. The done line carries MESSAGE
# when the instance is on the bundled server, which keeps its data. NOTE is
# hook_parse's.
disconnect_hook() {
  local script="$1" note="$2" message="$3"
  shift 3
  hook_parse "$script" disconnect "$note" "$@"
  # Read straight from the file (addon_store writes json.dumps(indent=2)), so
  # an unreadable store can't fail the hook.
  if [[ "$(jl_get --json "${STORE}/instances/${HOOK_SLUG}.json" local)" == true ]]; then
    jl_done "\"account\":$(jl_value "$HOOK_SLUG"),\"message\":$(jl_str "$message")"
  else
    jl_done "\"account\":$(jl_value "$HOOK_SLUG")"
  fi
}

# connect_values PARSED: reads the helper's "name<TAB>value" lines for
# connect's stdin into CV_URL, CV_ACCESS, CV_LOCAL (1 or 0), CV_HAS_RO,
# CV_HAS_RW and CV_WRITE_TOOLS, and checks them. An "error" line, an unusable
# url or access, or a local that is not a bool ends the run with bad_input.
connect_values() {
  local name value
  CV_URL="" CV_ACCESS="" CV_LOCAL="" CV_HAS_RO="" CV_HAS_RW="" CV_WRITE_TOOLS=""
  while IFS="$(printf '\t')" read -r name value; do
    case "$name" in
      error) jl_fail bad_input "" "$value" ;;
      url) CV_URL="$value" ;;
      access) CV_ACCESS="$value" ;;
      local) CV_LOCAL="$value" ;;
      has_ro) CV_HAS_RO="$value" ;;
      has_rw) CV_HAS_RW="$value" ;;
      write_tools) CV_WRITE_TOOLS="$value" ;;
    esac
  done <<EOF
$1
EOF
  [[ "$CV_URL" != - && -n "$CV_URL" ]] || jl_fail bad_input "" "url must be an http(s) URL"
  [[ "$CV_ACCESS" != - && -n "$CV_ACCESS" ]] || jl_fail bad_input "" "access must be read or write"
  [[ "$CV_LOCAL" != bad ]] || jl_fail bad_input "" "local must be true or false"
  [[ "$CV_LOCAL" == 1 ]] || CV_LOCAL=0
}

# connect_local_checks URL LOCAL_URL SERVER FLAG SECRET: after
# connect_values, with URL normalized. local and the URL must agree, the
# bundled server (SERVER, e.g. "the local instance") must be on (FLAG in
# .env), and the access needs its SECRET (key or token): missing_SECRET
# otherwise.
connect_local_checks() {
  local url="$1" local_url="$2" server="$3" flag="$4" secret="$5" is_local_url=0
  [[ "$url" != "$local_url" ]] || is_local_url=1
  if [[ "$CV_LOCAL" == 1 && "$is_local_url" == 0 ]]; then
    jl_fail local_mismatch "" "local is true, but the URL isn't ${local_url}"
  fi
  if [[ "$CV_LOCAL" == 0 && "$is_local_url" == 1 ]]; then
    jl_fail local_mismatch "" "${local_url} is ${server}; send local: true"
  fi
  if [[ "$CV_LOCAL" == 1 ]] && ! env_true "$flag"; then
    jl_fail local_off "" "${server} is off (${flag}=0)"
  fi
  if [[ "$CV_ACCESS" == write && "$CV_HAS_RW" != 1 ]]; then
    jl_fail "missing_${secret}" "" "write access needs ${secret}_rw"
  fi
  if [[ "$CV_ACCESS" == read && "$CV_HAS_RO" != 1 ]]; then
    jl_fail "missing_${secret}" "" "read access needs ${secret}_ro"
  fi
}

# connect_probe PRODUCT URL CHECK DIR SECRET PATH SHOWN [ARM]: an MCP
# initialize against CHECK+PATH (mcp_status; an empty PATH is its default)
# with each of DIR/SECRET_rw and DIR/SECRET_ro that exists, as a
# check-SECRET-rw or check-SECRET-ro step. Messages name PRODUCT and the
# address as URL+SHOWN. ARM, when given, is a function called as ARM CODE
# KIND for any status but 200, 401 and a certificate that didn't verify,
# before the shared ones; it ends the run for the codes it handles and
# returns otherwise.
connect_probe() {
  local product="$1" url="$2" check="$3" dir="$4" secret="$5" path="$6" shown="$7" arm="${8:-}"
  local kind code
  for kind in "${secret}_rw" "${secret}_ro"; do
    [[ -f "${dir}/${kind}" ]] || continue
    JL_STEP="check-${kind//_/-}"
    jl_setup "$JL_STEP" running ",\"message\":$(jl_str "${kind}: checking")"
    code="$(mcp_status "$check" "${dir}/${kind}" "$path")"
    case "$code" in
      200) jl_setup "$JL_STEP" "done" ",\"message\":$(jl_str "${kind}: ${product} accepts it")"; continue ;;
      401) jl_fail login_refused "$JL_STEP" "${product} rejects ${kind} (HTTP 401)" ;;
      certificate\ *) jl_fail certificate_untrusted "$JL_STEP" "can't verify the certificate of ${product} at ${url}: ${code#certificate }" ;;
    esac
    [[ -z "$arm" ]] || "$arm" "$code" "$kind"
    case "$code" in
      timeout) jl_fail timeout "$JL_STEP" "no answer from ${url}${shown} within ${MCP_PROBE_TIMEOUT} seconds" ;;
      000) jl_fail server_unreachable "$JL_STEP" "no answer from ${url}${shown}; check the URL" ;;
      *) jl_fail server_unreachable "$JL_STEP" "${url}${shown} answered HTTP ${code} for ${kind}" ;;
    esac
  done
}
