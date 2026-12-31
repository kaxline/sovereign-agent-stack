# Changelog

Each release lists what a downstream install needs to know before moving its
pin: new services, required `.env` keys, new host requirements and upgrade
steps. Pin a tag, not a branch. See [docs/releasing.md](docs/releasing.md) for
how releases are cut and [docs/extending.md](docs/extending.md) for running
the stack under another app.

## v0.3.27 — 2026-12-31

### Breaking

- Hermes Agent v1.0.0 -> v1.1.2 and WebUI 0.52.786 -> 0.52.797. This includes
  v1.0.1's fix for a high-severity dashboard vulnerability
  (GHSA-jhq9-2fj9-wjvq).
- `browser_exec` now goes through Hermes' approval for whole scripts, as
  `execute_code` already did. With `approvals.mode: smart`, the default, the
  approval model reviews each script and you are asked when it doesn't
  approve; with `manual` you are asked each time. A chat in Hermes' own
  terminal UI isn't asked. The prompt is the usual
  approval request, with **once**, **deny**, **session** and **always**. The
  client gateway sends it as `session/request_permission`, and the runs API
  as `approval.request`.
- A turn with nobody to answer is refused `browser_exec`: cron jobs, `-q` runs
  (Kanban workers are one), webhooks, API requests without an approval channel,
  and turns Hermes starts itself when a Kanban task or background process ends.
  The stack's cron fence already leaves the browser out of cron jobs, so this
  affects a job whose own `enabled_toolsets` names it.
  In the profile, `approvals.cron_mode: approve` (cron jobs),
  `approvals.single_query_mode: approve` (`-q` runs and Kanban workers) or
  `approvals.unattended_mode: approve` (the others) allows it again, and also
  approves every other script and dangerous command in those turns.
- Terminal commands no longer see secrets that belong to Hermes, a plugin or an
  MCP server's headers. Name a variable in `terminal.env_passthrough` to let it
  through; Hermes refuses its own model provider keys there.
- The API server refuses `X-Hermes-Session-Key` on a request without the API
  key (403).
- A cron job whose own `enabled_toolsets` names no MCP server no longer gets
  every server on its profile. It gets the ones a job with no list gets, so
  mail, messages, calendars, homes and the other fenced servers stay out. To
  give it one, name every server it needs in its `enabled_toolsets`. The
  upgrade names the jobs that lose servers. A client with its own compose file
  mounts `compose/hermes/patch-cron-own-list-fence.py` at `/bootstrap`. The cron
  tool's description tells the model the new rule. See
  [docs/cron-fence.md](docs/cron-fence.md).
- OpenCode may use only the provider `local`. Compose sets
  `OPENCODE_CONFIG_CONTENT={"enabled_providers":["local"]}`, which also
  overrides a project's own `opencode.json`. Before, with
  `opencode.local.json` missing or unreadable, a coding task went to OpenCode's
  hosted provider at `opencode.ai`. To use others, name every provider in
  `OPENCODE_CONFIG_CONTENT` in `.env`; the upgrade writes the ones your
  `opencode.local.json` uses. See [docs/opencode.md](docs/opencode.md#model-providers).
- `scripts/setup.sh` and `make doctor` fail on a Docker Engine older than 25,
  where the containers already couldn't start. Podman isn't checked.

### Upgrade steps

- `upgrades/v0.3.27.sh`, which `scripts/upgrade.sh` runs, moves
  `HERMES_AGENT_IMAGE_TAG` from v1.0.0 to v1.1.2 and `HERMES_WEBUI_IMAGE_TAG`
  from 0.52.786 to 0.52.797; a tag of your own stays, with a notice. Before
  that, with the agent tag at v1.0.0 or unset, it stops `hermes-webui` and
  `hermes` and copies `data/hermes` to `data/hermes.bak-<date>-pre-v1.1.2`. A
  failed copy stops the upgrade. It then reloads Hermes and rebuilds
  `bitwarden-signin` (with `BITWARDEN_ENABLED`) and `client-gateway` (with
  `client-gateway` in `COMPOSE_PROFILES`). It also rebuilds `llm-proxy`,
  which changed in v0.3.22 without a rebuild: on an upgraded install, reloading
  key files could still end the wait set by `LLM_PROXY_AWAIT_PUSH`.
- To go back, stop `hermes-webui`, `client-gateway` and `hermes`, put that copy
  back as `data/hermes`, restore both tags and start again. Chats from after
  the upgrade are lost.
- The hook writes `OPENCODE_CONFIG_CONTENT` to `.env` when
  `opencode.local.json` uses a provider other than `local`. An
  `enabled_providers` list already in that file is kept as it is. A file the hook
  can't read gets a notice instead.
- Compose recreates `opencode` for its new environment variable, which ends a
  coding task that is running.
- The hook prints a notice for each cron job that loses MCP servers, with the
  servers' names.
- By hand: stop `hermes-webui` and `hermes`, make the copy, name any OpenCode
  providers besides `local` in `.env`, then
  `make hermes-upgrade AGENT=v1.1.2 WEBUI=0.52.797`, `make up` and
  `docker compose up -d --build llm-proxy`.

### Added

- The `home-assistant` add-on connects one or more Home Assistant installs,
  2026.12.2 or later, read-only unless you choose write access. It runs no
  container and is off by default. Its MCP servers are named `house-<slug>`;
  the bootstrap removes any server under the `house-` prefix that has no
  connected home. A client with its own compose file passes
  `HOME_ASSISTANT_ENABLED` to both Hermes bootstraps and mounts
  `<data root>/addons/home-assistant` at
  `/bootstrap/addon-data/home-assistant`, read-only. See
  [docs/home-assistant.md](docs/home-assistant.md).
- `home` is a new `permissions.reads` class, for the state of a home.
- A `check.py` can read a tool's error result with
  `server.call(..., allow_error=True)`.

### Changed

- New Hermes defaults that the stack leaves as they are: the next compaction
  summary is written in the background before a chat fills up, which sends extra
  model requests (`compression.prepare_ahead: false` turns it off); plugins
  update themselves daily (`hermes plugins auto-update off`); Hermes suggests
  cron jobs on its own (`cron.proactive: false`); a `/goal` pauses after 250
  turns instead of 20 (`goals.max_turns`).
- A chat with a history budget prepares no summary in the background and never
  has its stored tool results shortened.
- The overlays run on Hermes v1.0.0 and v1.1.2. `patch-tool-search-visible.py`
  does nothing on v1.1.2, where `tool_search` finds loaded tools itself.
- Removing the only MCP server on `platform_toolsets.cron` leaves cron jobs with
  no MCP server until the fence runs again, instead of every enabled one.
- `make doctor` reports an error when the running Hermes lacks the overlay that
  keeps cron jobs' own tool lists inside the fence.
- A hand-written `platform_toolsets.cron` naming a fenced server as
  `mcp-<server>` loses it, as the bare name already did.
- `scripts/addon.sh check` in a terminal also shows what write access would
  include, and `connect`, `check` and `access` show the `note` in a check's
  result. Counts are separated by semicolons.

### Fixed

- A profile's gateway could refuse to start for as long as the stack was up
  ("owner unknown (its record is gone)") when root owned
  `data/hermes/.local/state/hermes/gateway-locks`. `007-profile-ownership` now
  gives that folder to the user Hermes runs as on each boot.

## v0.3.26 — 2026-12-29

### Upgrade steps

`upgrades/v0.3.26.sh` does these when `scripts/upgrade.sh` crosses this
release:

- Moves the image pins listed under Changed in `.env`, where they still hold
  v0.3.25's values. A value of your own stays, with a notice.
- Backs up the services whose new version migrates its database on first start,
  forward only, each once and only while the service is still on an older
  image. It also does this after `docker compose down`, when only the data is
  left. A failed backup stops the upgrade.
  - n8n, stopped first: `data/backups/n8n-before-2.50.21-<date>.tar`
  - Vikunja's schema: `data/backups/vikunja-before-2.9.1-<date>.sql`
  - the local Vaultwarden's data folder, stopped first:
    `data/backups/vaultwarden-before-1.38.0-<date>.tar`
  - the local Twenty: `<TWENTY_DATA_DIR>/backups/twenty-before-v2.75.3-<date>.sql`
- Rebuilds the images whose behaviour changed, for the profiles
  `COMPOSE_PROFILES` lists: `web-browser`, `bitwarden-broker`, `opencode-mcp`,
  `email-indexer`, `email-mcp`, `email-outbox`, `mail-mcp` and `alias-mcp`.
- Reloads Hermes for the changed bootstrap, `007-profile-ownership` and the
  fabricated-result guard, with both bootstraps run in full.
- With the `automation` profile on, prints a notice about the n8n starter
  workflows. n8n keeps its own copy of them: `make n8n-reimport WORKFLOWS=1`
  replaces it, and any edits you made to those workflows.

`vikunja-proxy` has a new environment variable, so compose recreates it on the
next start. There is no new mount and no `.env` key to set. If you move the pin
without `scripts/upgrade.sh`, make the four backups yourself before the start.

If you share Vikunja projects by link with people you don't fully trust, delete
and recreate those links after the upgrade: before 2.9 any signed-in user could
read them, and a link already read keeps working.

If you ran `addon.sh enable vikunja` on an earlier release and got no server,
run `echo '{"local": true}' | ./scripts/addon.sh configure vikunja`, then
`./scripts/addon.sh enable vikunja --reinit`.

### Added

- `scripts/addon.sh connect` run in a terminal (without `--json` or
  `--endpoint`) asks for the values instead of reading JSON: it turns the
  add-on on if it is off, asks for each required instance setting and key with
  secrets hidden, and, when the instance has an access level to choose, asks
  whether the agent may make changes. Enter means read. It ends with a line
  naming the instance and its access level, for example
  `caldav work is connected with read access.` See
  [Connecting in a terminal](docs/extending.md#connecting-in-a-terminal).
- `connect` checks an instance from Hermes' networks before storing it, for
  every add-on with per-instance MCP servers and no `instances.connect` hook. A
  failed check stores nothing. The `done` line can carry `result`,
  `writeIncludes` (what write access includes, as `key`, `label` and `count`)
  and `"checked": false` (the add-on's own service was off). See
  [Checking a connection](docs/extending.md#checking-a-connection).
- `scripts/addon.sh check <short-id> --instance <slug> [--json]` runs that
  check on values from stdin or on a stored instance, and stores nothing.
- `scripts/addon.sh access <short-id> --instance <slug> read|write [--json]`
  stores an instance's access level and reloads Hermes; `write` runs the check
  first. See [Changing access](docs/extending.md#changing-access). `configure
  --instance` prints a note on stderr when its values set access, since it
  doesn't reload.
- Error names `no_mcp` (nothing answers MCP at the URL's path) and
  `check_failed` (the add-on's check failed) are shared by all host scripts.
- Add-on manifests: `instances.check` names a read tool or a `check.py` to run
  on connect; `*` in both `tools` and `writeTools` stands for every tool the
  server lists, for read/write identities only; `services` may be left out when
  every MCP server is at an address the person gives; and `mcp.pin` left out
  means every tool in `tools`. See [addons/README.md](addons/README.md).
- An instance's `secret` setting in an add-on manifest may be
  `"connectWrites": true`: the `instances.connect` hook writes that secret
  itself, so `addon.sh connect --force` keeps it. Actual's `session_token` is
  marked, and `addon.sh list --json` shows the field in the schema.
- `make doctor` checks the instances other stacks share with this one
  (`connect --endpoint`) for Actual, Twenty and Vikunja, whether or not the
  add-on is enabled: the entry in each Hermes profile, the stored credential,
  and that api-server doesn't hold the read/write one. It also checks every
  Vikunja instance instead of only `main`, and Actual's host ports: the
  `budget-share` profile, both fronts and their token files.

### Changed

- Image pins:

  | Service | From | To |
  |---|---|---|
  | n8n | 2.50.8 | 2.50.21 |
  | mcp-searxng | 2.13.0 | 2.15.1 |
  | Twenty | v2.71.0 | v2.75.3 |
  | postgres-mcp | 0.3.0 | 0.4.0 |
  | Vikunja | 2.8.0 | 2.9.1 |
  | Vaultwarden (by digest) | 1.37.5 | 1.38.0 |
  | nginx (`vikunja-proxy`, `vaultwarden-tls`) | 1.30.8 | 1.30.9 |
  | Bitwarden CLI | 2026.11.1 | 2026.11.2 |

  The broker and `web-browser` images also move to a newer `debian:trixie-slim`.
- `sql-mcp-ro` and `sql-mcp-rw` run with `--allowed-hosts` set to their service
  name, because postgres-mcp 0.4.0 answers 421 to any other `Host`. A client
  that reaches them under another name needs an override of `command`. A failed
  `execute_sql` is now an MCP tool error instead of ordinary text, and a `SET`
  no longer carries over to the next call.
- `bitwarden-setup` sends a client name and version with its Vaultwarden calls.
  Vaultwarden 1.38 refuses a sign-in without the version, so the broker image
  has to be rebuilt along with the new Vaultwarden; the upgrade script does.
- Hermes' `crm-*` servers list `get_workspace_schema`, because Twenty v2.75
  no longer lists `list_object_metadata_names`. Both stay in the add-on's tool
  list for remote workspaces on an older Twenty.
- Hermes' Vikunja servers list three more tools: `project_views_list`,
  `buckets_list` and, with write access, `task_bucket_update`. Vikunja 2.9
  lists them directly and its `find_action` no longer names them. Existing
  tokens keep working, so `todo.sh init` need not run again.
- `web_url_read` returns slightly different Markdown (code fences, list and
  table spacing), so character offsets saved from before don't line up.
- While the add-on is on, `addon.sh connect caldav` now stores nothing and
  fails when the calendar server refuses the URL, username or password
  (`login_refused`), can't be reached (`server_unreachable`), times out
  (`timeout`) or has an untrusted certificate (`certificate_untrusted`),
  instead of storing the account.
- `addon.sh connect caldav` in a terminal gives read access unless you answer
  `y`. JSON on stdin still gives the `default` and `browser` profiles all the
  tools unless it holds a `bind`.

### Security

- n8n, mcp-searxng and Twenty ran on Node.js 26 releases with CVE-2026-143945,
  memory corruption in `JSON.parse` that can run an attacker's code. The new
  images carry Node.js 26.15.1.
- Vikunja 2.9 fixes 26 advisories, one of them high: any signed-in user could
  read every link share on the server.
- postgres-mcp 0.4.0 closes several ways past restricted mode, which
  `sql-mcp-ro` uses. `agent_ro`'s grants denied writes all along.
- Vaultwarden 1.38.0 fixes two medium advisories (admin panel role changes and
  account recovery enrollment). nginx 1.30.9 fixes six CVEs.
- The `web-browser` service's agent client could attach any file in the
  browser's container to a page and read it back, including the viewer
  password, the credential client's token and Chromium's profile. The gateway
  now refuses `DOM.setFileInputFiles`, `Page.handleFileChooser`,
  `Input.dispatchDragEvent`, `PWA.*` and `Extensions.*` for that client, so the
  agent can't upload files through this browser. The service is off by default.
  If you run it, rebuild it: `docker compose up -d --build web-browser`. The
  [browser contract](docs/contracts/browser.md) lists these methods, so another
  browser provider has to refuse them too.
- The same client could have a page's download written to any folder the
  browser can write, over a file already there: `Browser.setDownloadBehavior`
  and `Page.setDownloadBehavior` take a path. The gateway now drops the path and
  forwards any behavior but `deny` as `default`, so downloads go to
  `/tmp/Downloads` in the container, which a restart clears. The calls still
  succeed, since Playwright's `connectOverCDP` needs them to. The `web-browser`
  rebuild above covers this too, and the browser contract asks the same of
  another provider.

### Fixed

- `addon.sh enable vikunja` on an install set up without `--todo` started no
  server, created no account and reported success. Until Vikunja's `init` has
  been recorded, it now starts the bundled server unless `{"local": false}` is
  stored, so store that first for remote instances only. An `init` that finds
  the server off is no longer recorded: its hook puts `"skipped": true` on the
  `done` line, which any `init` hook may do.
- `setup.sh --todo` left a stored `local` setting of `false`, so the next
  `addon.sh enable vikunja` turned the server off again.
- The n8n starter workflows "Search and Query" and "LightRAG Query" sent
  invalid JSON when a search result or question held a quote or newline, which
  two or more search results always did.
- With an extra mailbox and no domain set, a SimpleLogin alias whose mailbox
  update failed stayed, and the next `create` for that site reused it without
  the second mailbox. The new alias is now deleted before the error is
  returned.
- `addon.sh remove twenty --delete-data` and `disable twenty --purge` failed on
  Linux once Twenty had run, because its Postgres files belong to another user.
  A root container with only that directory mounted now empties it. This covers
  every add-on's data directories.
- `budget.sh access <slug> read|write` on a shared budget put `api-server` in
  its bind, which registered the budget for unattended sessions. It now leaves
  `api-server` as the stored bind has it, and refuses `write` for a budget
  shared read-only (`bad_input`). A budget whose access was already changed
  this way keeps the entry: disconnect it and connect it again, or send a
  `bind` without `api-server` with `addon.sh configure`.
- `addon.sh secret actual` for a shared budget printed this stack's own server
  token. It prints the credential the budget was connected with.
- `addon.sh connect actual --force` deleted the session token that the connect
  check had just stored, so the budget couldn't sign in. Replacing a shared
  instance with an ordinary one now also deletes the shared one's credentials.
- `crm.sh open`, `login-link` and `key`, and `todo.sh key`, refuse a workspace
  shared by another stack with `bad_input` and say so. `open` went to
  `localhost` and `key` asked for an owner login that could not work.
- `crm.sh key` without `--slug` answers `not_found` when no workspace is
  stored, and lists the stored ones when none is local. Both cases said
  "several workspaces" (`bad_input`).
- `todo.sh open` stops when `VIKUNJA_LOCAL_ENABLED` is off, as `budget.sh open`
  does.
- One email draft that hit an unexpected error stopped the outbox and blocked
  every draft behind it. It is now recorded as `failed` with a short reason,
  and the rest are saved. A reply to a message whose Subject decodes to more
  than one line, which was one such error, is saved with the Subject on one
  line.
- Removing the last email account, or one account while every other account was
  failing, left its messages in the index and in `email-mcp`'s answers. They
  leave on the next pass.
- Turning the email `attachments` setting on or off had no effect on messages
  already indexed. The first pass after turning it on reads each of them once
  more; turning it off clears the stored names.
- `mail_thread` returned the oldest 50 messages of a longer conversation and
  didn't say that newer ones existed. It returns the newest `limit`, still
  oldest first, with a new `more` key.
- Removing the newest indexed message moved the mail watermark back and woke
  the triage job for nothing. The watermark no longer goes down.
- A coding task that ran past `OPENCODE_MCP_TASK_TIMEOUT` was reported finished
  while OpenCode kept editing, so a follow-up prompt could reach a busy session
  and `coding-root.sh --apply` could recreate the container under it.
  `opencode-mcp` now stops the session and its subagents first and lists the
  task as running until they are idle, for 30 seconds at most.
- `make agent-create` run again for an existing agent, as when adding
  `WITH=buzz`, replaced an edited `SOUL.md` that mentions "Hermes Agent" with
  the template. It now replaces only a missing file or the default Hermes seeds.
- Hermes no longer discards a truthful "I've created <file>" reply. The guard
  against made-up results didn't look at the tools that ran earlier in the
  turn, so it told the model no tool was called and to call it again. It now
  accepts the claim when a tool that can change something returned without
  failing since the user's message. A request for a password is still
  re-prompted either way.
- `scripts/tool-eval.sh run all` stopped after the first case that ran and
  still reported a finished run.
- Restarting an unchanged stack ran the Hermes bootstrap in full again,
  because Hermes generates an `API_SERVER_KEY` in `data/hermes/.env` on boot
  and the bootstrap removed it and counted it as a change. The bootstrap now
  ignores that line and leaves it in place, so an unchanged run is skipped.
  The first start after this update, and the first few starts of a new install,
  still run in full. The bootstrap also no longer starts `hermes profile list`
  to see whether its profile exists. (#75)
- A new `hermes` container re-owned every file under `data/hermes/profiles/`
  twice, since v0.3.24: `007-profile-ownership` compared owners with the
  image's own user before Hermes switched it to `HERMES_UID` and `HERMES_GID`.
  It now compares with those ids, or `PUID` and `PGID`. (#76)
- The `web-browser` service restarted forever with `chromium devtools did not
  come up on 127.0.0.1:9221` when its `web_browser_profile` volume was new,
  because Docker made the volume root's and the service runs as
  `HERMES_UID:HERMES_GID`. The image now has a `/profile` that any user can
  write, and an empty volume takes its mode. It failed the same way when the
  container was recreated over a used profile, because Chromium's lock in the
  volume named the old container; the gateway now removes that lock before it
  starts Chromium. The service is off by default. If you run it, rebuild it:
  `docker compose up -d --build web-browser`. That also repairs an empty
  root-owned volume, and a profile with content is kept.
- `vikunja-proxy` answered 502 after `vikunja` was recreated at a new address,
  until the proxy was restarted. It now looks the name up again every 10
  seconds. `addons/vikunja/compose.yml` sets `NGINX_ENTRYPOINT_LOCAL_RESOLVERS`
  for this, so take it together with the template, and recreate the proxy if
  you run it: `docker compose up -d vikunja-proxy`.

## v0.3.25 — 2026-12-21

### Upgrade steps

`upgrades/v0.3.25.sh` does these when `scripts/upgrade.sh` crosses this
release:

- Rebuilds the images whose behaviour changed, for the profiles
  `COMPOSE_PROFILES` lists: `client-gateway`, `bitwarden-broker` and
  `bitwarden-signin`, `opencode-mcp`, and `detector`. The new broker container
  starts with every `manual` account locked, as after any broker restart: run
  `make vault-unlock SLUG=<slug>` for each.
- Reloads Hermes for the changed overlays (`create_login`, the vault prompts
  and the tool-calling eval trace), with both bootstraps run in full.

There is no data to convert, no new mount and no `.env` key to set.

### New optional `.env` keys

- `HERMES_EXTRA_WRITE_ROOTS` (empty) adds paths to `HERMES_WRITE_SAFE_ROOT` on
  `hermes`, in the same colon-prefixed form as `CODING_EXTRA_ROOTS`, so
  `write_file` and `patch` can write a folder that isn't a coding root, such as
  a client's folder project at its own host path. opencode-mcp,
  `coding_list_roots` and the environment hint's coding-root line don't read
  it. Clients can set it with `scripts/env.sh set`. Recreate `hermes` after
  changing it.

### Added

- `scripts/vault.sh save-login --account SLUG --handle HANDLE --origin ORIGIN
  --identifier ID [--profile NAME] [--replace] --json` copies a login that
  `browser_vault` `create_login` stored in a profile's local vault into a
  Bitwarden account, for a client after its user approved the new login. The
  login goes from `hermes` to the broker through a pipe and the broker's Unix
  socket (`POST /save-login`, with `python3 -m broker.save_login`); it never
  appears in an argument or the command's output. The item lands in the
  account's scope, and the folder is created if it doesn't exist yet. A login
  already saved for the same username and origin answers `already_saved` with
  its handle; `--replace` sets its password instead. `--origin` and
  `--identifier` are the values the user approved; a local login that no
  longer matches them is refused with `login_changed`. Hermes can't start a
  save: the broker has no TCP route for it. Not yet run against a real
  Bitwarden account. See `docs/bitwarden.md`.
- After `create_login` stores a login, the dashboard socket sends the client
  `vault.login_created`, `{session_id, profile, handle, origin, identifier, regenerated}`, with no
  password. Turns through the client gateway's session authority send no event.
- `certificate_untrusted` (exit 4) is a new shared error name: a server whose
  `https` certificate didn't verify, with the address and OpenSSL's reason in
  `message`. `crm.sh key` and `todo.sh key` report it where they answered
  `server_unreachable` before, and a hook's `error` line passes it through.
  `crm.sh connect`, `todo.sh connect`, `budget.sh connect` and
  `budget.sh budgets` report it too, with curl's reason (curl exit 60, or 51),
  so `scripts/addon.sh connect` for Twenty, Vikunja and Actual can now fail
  with it. A failed TLS handshake (curl exit 35) stays `server_unreachable`.
  `make doctor` names the certificate for such a Twenty workspace instead of
  reporting no answer.

### Fixed

- A fresh install could come up without `terminal.ssh_key` in a profile's
  `config.yaml`. Each `hermes` CLI call in the bootstrap started Hermes'
  detached default-plugin installer, which rewrote every profile's config
  while the bootstrap was still setting keys one at a time. Both bootstrap
  services now set `HERMES_DISABLE_LAZY_INSTALLS=1`; the `hermes` service
  still installs the default plugins when it starts. The new variable changes
  the bootstrap's inputs hash, so the first start after the upgrade runs the
  full bootstrap once, which writes a missing key back.
- With `STACK_PYTHON=host`, a host `python3` with no CA bundle of its own (the
  python.org build for macOS before its **Install Certificates** step) failed
  every `https` request, so `crm.sh key` on a hosted Twenty answered
  `server_unreachable`. `stack_python` now sets `SSL_CERT_FILE` to the system
  bundle for that run when it is unset and `SSL_CERT_DIR` is unset too. See
  `docs/extending.md`.
- `browser_vault` `enter_code` and `signin_fill` write a one-time code into one-character boxes
  by the same rule: a run of at least two visible boxes in one form, with no fewer boxes than the
  code has characters. `enter_code` used to need exactly as many boxes as characters and otherwise
  wrote the whole code into the first box; it now fills the first run's boxes and leaves extra
  boxes empty, and with no fitting run answers `no_field` unless the page has another code field.
  `signin_fill` now skips hidden boxes, and a first box marked `autocomplete=one-time-code` no
  longer takes the whole code. See `docs/bitwarden.md`.
- `browser_vault` `create_login` told the model that the site rejected "every generated password" when
  the user had typed the password the form refused. It now says the typed password does not fit the
  form and asks for another one.
- Ending a Bitwarden sign-in session waits up to 5 seconds for Chromium's
  crash handlers to exit before it deletes the browser profile. It returned
  right after killing them, while one could still be running.
- `coding_continue_task` in opencode-mcp checks for a running task on the session and
  registers the new task in one lock section. Two continues on one session can no longer
  both start a prompt.
- The client gateway's `initialize` lists `tool.generating` in
  `agentCapabilities._meta["io.github.kaxline.stack"].extensions`
  (`{"tool.generating": 1}`). It was `{}` although the gateway sends that
  notification. `compose/client-gateway/ACP.md` describes the field and says a
  client never sees Hermes `secret`, `sudo` and `vault.*` prompts: the gateway
  answers them with an empty value. `vault.capture_secret` gets the same answer
  instead of a "not handled" error; Hermes treats both as a decline.
- `upgrade.sh`, `backup.sh`, `sessions.sh` and `credentials.sh` print the
  `bad_input` JSON error line when an unknown option comes before `--json`
  (`upgrade.sh --bogus --json`); they printed plain text, or for `upgrade.sh`
  `error: unknown option` with no JSON line. `backup.sh` and `sessions.sh` also
  name the option when it is missing its value (`--dest needs a value`).
  Output for valid calls is unchanged.
- `has_compose_profile` (upgrade hooks, `hermes-upgrade.sh`, `corpus.sh` and
  others) reads an exported `COMPOSE_PROFILES` before `.env`, as compose does;
  it read `.env` only. New `compose_profiles` in `scripts/lib/env.sh` returns
  the effective list.
- `scripts/doctor.sh`'s `Profiles:` line shows the effective `COMPOSE_PROFILES`
  (exported variable, else `.env`, else `core`), the list its checks use; it
  showed `.env`'s value only.
- `make doctor`'s check for a cron job that can read mail alongside other
  tools now covers the IMAP email add-on's `email-mcp` server; it knew only
  `mail-mcp` and `messages-mcp`. The check runs when the `mail` or `messages`
  add-on is on.
- An add-on's `settings.env` that exists but can't be read now fails
  `addon.sh configure` and the detector. It used to count as empty, so
  `configure` could write the file again with only the settings in that call.
- The commented rate-limit block in `searxng/settings.yml` no longer opens a second
  `server:` key, which dropped `secret_key` when uncommented. Set `limiter: true` in the
  existing `server:` block and uncomment only `redis:`; `docs/searxng.md` says the same.
- The tool-calling eval now scores a native `web_search` with a query, or a
  `web_extract` with a URL, as the SearXNG tool it is rewritten to. The old
  rewrite events carried no eval id, so `web-fact` failed a model that called
  native `web_search` even when the rewrite worked. The `rewritten` result
  note is gone.

## v0.3.24 — 2026-12-15

### Breaking

- The add-on manifest no longer has `publisher`, `minStackVersion` or
  `maxStackVersion`, and `mcp.connectTimeout` (with `mcp.env.connectTimeout`)
  is optional. The validator refuses the three removed keys like any unknown
  top-level field (`manifest has unknown fields: ...`), so a third-party
  manifest that still sets them is skipped until they are deleted. No built-in
  add-on sets `connectTimeout` any more, so the `mcp-plan` and
  `instances-plan` `connect_timeout` and `connect` fields are empty; the
  fields stay in place for parsers. The Hermes bootstrap's
  `register_mcp_server`, `write_bearer_mcp_entry` and `write_headers_mcp_entry`
  lost their connect-timeout argument (it was never written). The
  `hermes` service no longer sets `LIGHTRAG_MCP_CONNECT_TIMEOUT`,
  `CALDAV_MCP_CONNECT_TIMEOUT`, `TWENTY_MCP_CONNECT_TIMEOUT`,
  `OPENCODE_MCP_CONNECT_TIMEOUT`, `SQL_MCP_CONNECT_TIMEOUT`,
  `VIKUNJA_MCP_CONNECT_TIMEOUT`, `MAIL_MCP_CONNECT_TIMEOUT`,
  `MAIL_DRAFTS_MCP_CONNECT_TIMEOUT`, `GPTR_MCP_CONNECT_TIMEOUT` or
  `MESSAGES_MCP_CONNECT_TIMEOUT`; setting them in `.env` has no effect (they
  had none on Hermes v1.0.0). `LLM_CONNECT_TIMEOUT` is unchanged.
- `HERMES_BROWSER_PROFILE_NAME` and `HERMES_API_PROFILE_NAME` are gone. The
  Hermes profiles are always `browser` and `api-server`; the bootstrap keys
  several settings on the name `browser`, so a rename dropped them. A value
  left in `.env` is ignored.
- The add-on manifest validator refuses a setting name, in `settings` or
  `instances.settings`, that does not start with a letter or holds anything
  but letters, digits, `-` and `_`, with `settings.<name>: name must start
  with a letter and hold only letters, digits, - and _`. `addon.sh configure`
  already refused such names, so the add-on loaded but could never be set up;
  it is now skipped as an invalid manifest. `addon_store.SETTING_NAME_RE` no
  longer accepts a name ending in a newline. No add-on in this repository is
  affected.
- Each built-in add-on's services, internal networks, volumes and secrets
  moved out of `docker-compose.yml` into `addons/<id>/compose.yml`, which
  `docker-compose.yml` includes with `project_directory: .`. Service,
  container, volume and network names, profiles, container paths and
  bind-mount sources are unchanged, and `docker compose -f docker-compose.yml`
  still loads the whole stack. The Hermes bootstraps, `hermes`, `hermes-webui`,
  `client-gateway`, `web-browser`, the core services and the networks `hermes`
  joins stay in `docker-compose.yml`. `x-hardened` and `x-mcp-health` are gone;
  services take that policy from `compose/base.yml` with `extends`. Anything
  that reads `docker-compose.yml` as text to find an add-on's service, volume
  or image pin must read the add-on's `compose.yml` too; the stack's own
  readers use `compose_files` in `scripts/lib/compose_text.py`. The
  `bitwarden_signin` volume and `bitwarden-signin`'s `security_opt` are now in
  `addons/bitwarden/compose.yml`. An override file (`-f`) still merges onto a
  moved service.
- The stack needs Docker Compose v2.20 or later (`include:` and
  `depends_on: required:`). `make doctor` and `setup.sh` fail below v2.20 and
  warn below v2.38.2, the oldest version the include layout was tested on.
- `scripts/lib/addon_manifest.py` now imports the `scripts/lib/addonspec`
  package from its own directory, and both Hermes bootstraps mount it at
  `/bootstrap/addonspec` beside `/bootstrap/addon_manifest.py`. A compose
  override or test that mounts `addon_manifest.py` on its own must mount
  `scripts/lib/addonspec` next to it, or every plan the bootstrap reads fails
  with `ModuleNotFoundError: No module named 'addonspec'`. Copies of
  `scripts/lib` need the whole folder. The CLI, the plan formats and
  `addon.sh` output are unchanged. Python code that imports `addon_manifest`
  gets the names in its `__all__`; `instances_view`, `client_url` and
  `rw_served` moved to the host-only `scripts/lib/addon_view.py`, and
  `compose_hermes_user` and `compose_oneshots` to
  `scripts/lib/compose_text.py`. `addon.sh instances` no longer repeats other
  add-ons' warnings on stderr.
- The add-on manifest validator refuses keys it doesn't know in more places.
  A manifest that loaded before can now fail with one of these errors, and
  `addon.sh` then skips the add-on as it does any invalid manifest:
  `manifest has unknown fields: <keys>` (a top-level key such as a
  misspelt `hook`), `services.<name> has unknown fields`, `mcp has unknown
  fields`, `settings.<name> has unknown fields` and
  `instances.settings.<name> has unknown fields`. A setting may have `type`,
  `label`, `optional`, `options`, `default`, `transient`, `flag` and `min`.
  `host` is now checked: `host has unknown fields`, `host must be an object`,
  `host.platform must be lowercase letters, digits and -`,
  `host.<install|uninstall|grantTarget|check> must be a non-empty string` and
  `host.grants must be a list of non-empty strings`. `min` must be an integer
  on an `int` setting, no greater than its `default`. Name, env-var, path,
  version and date fields no longer accept a value ending in a newline. Every
  built-in manifest passes.
- `compose/hermes/005-remap-hermes-uid.sh` is gone, along with its
  cont-init mount on `hermes`. It remapped the `hermes` user before the
  image's `01-hermes-setup` because `usermod -u` chowned the `/opt/data`
  bind, which fails on Docker Desktop's virtiofs (exit 12) on a freshly
  created container. Hermes v1.0.0's setup no longer chowns `/opt/data`
  there. A `HERMES_AGENT_IMAGE_TAG` of your own on v0.23.x can fail first
  boot on a new `hermes` container again; move to v1.0.0.
- The hermes bootstrap no longer removes `TWENTY_<SLUG>_KEY` lines from the
  Hermes profile `.env` files. Releases before 0.3.13 stored Twenty keys under
  that name; 0.3.13 and later use `CRM_<SLUG>_KEY`. An install upgrading
  from before 0.3.13 keeps the old lines, which nothing reads; delete them by
  hand.
- The mail indexer no longer upgrades a schema 1 index: it stops with
  "index schema 1 is not 2; delete … and re-run", as for any other schema. It
  also no longer reads the single `source` key that indexes kept before
  per-account sources, so an index that old doesn't notice an account moved
  to another source. Delete such an index and run the indexer again.
- `LIGHTRAG_BASE_IMAGE` no longer sets the LightRAG image. It was the
  v0.2.0 name for `LIGHTRAG_IMAGE`; rename it in `.env` if yours still has it.
- `scripts/corpus.sh ingest` needs LightRAG v1.5 or later. Against a server
  without `/documents/scan/status` it now stops with an error naming the
  version, where it used to wait on the track alone. The stack pins v1.5.8.
- The Hermes bootstrap's cron fence (`fence_mail_from_cron`) runs
  `compose/hermes/cron_fence.py`, which `hermes-api-bootstrap` and
  `hermes-browser-bootstrap` mount read-only at `/bootstrap/cron_fence.py`
  (AS-0058). An app that runs the bootstrap with its own mounts must add it;
  without it the bootstrap stops at the fence.
- The bootstrap's instance reconcile (`reconcile_addon_instance_servers`) runs
  `compose/hermes/instance_reconcile.py`, mounted read-only at
  `/bootstrap/instance_reconcile.py` in the same two services (AS-0058). An app
  with its own mounts must add it too; without it the bootstrap stops after
  registering add-on instances. Both modules import
  `/bootstrap/profile_config.py`. The config either writes is unchanged, and
  the bootstrap's inputs hash covers both, so the first start after upgrading
  runs the full bootstrap once.

### Upgrade steps

`upgrades/v0.3.24.sh` does these when `scripts/upgrade.sh` crosses this
release:

- Rebuilds the images whose source changed, for the profiles
  `COMPOSE_PROFILES` lists: `client-gateway`, `web-browser`,
  `bitwarden-broker` and `bitwarden-signin`, `opencode` and `opencode-mcp`,
  `lightrag-mcp`, `mail-mcp`, `email-indexer`, `email-mcp`, `email-outbox`
  and `messages-mcp`. Reloads Hermes for the new overlays and mounts.
- Removes from `.env` the `*_MCP_CONNECT_TIMEOUT` lines,
  `HERMES_BROWSER_PROFILE_NAME`, `HERMES_API_PROFILE_NAME` and
  `SEARXNG_URL=http://searxng:8080`. A profile name other than `browser` or
  `api-server` is reported as `needs_user` (`profile-name-browser` or
  `profile-name-api-server`): that profile's sessions stay in its old folder.
- Renames `LIGHTRAG_BASE_IMAGE` to `LIGHTRAG_IMAGE` when only the old name is
  set, and drops it with a notice when both are.
- Removes `TWENTY_<SLUG>_KEY` from a Hermes profile `.env` that also holds
  `CRM_<SLUG>_KEY`.
- Gives a notice for a `HERMES_AGENT_IMAGE_TAG` on v0.23.x, and for a compose
  override that sets volumes on `hermes` or a Hermes bootstrap, which must
  carry the new `/bootstrap` mounts if it replaces the list.

A schema 1 mail index is not checked: the indexer stops with the command to
rebuild it.

### New services

- `alias-mcp`, profile `email-alias`, off by default: the email-alias
  add-on's MCP server (`EMAIL_ALIAS_ENABLED`). See docs/email-aliases.md.

### Host requirements

- Docker Compose v2.20 or later. `setup.sh` and `make doctor` fail below it
  and warn below v2.38.2.

### Fixed

- The `web-browser` gateway refuses `Target.sendMessageToTarget` to the agent
  client, and lets `Target.attachToTarget`, and `Target.setAutoAttach` with
  `autoAttach: true`, through only with `flatten: true`. A non-flat session
  carried refused calls (`Network.getAllCookies`, `IO.read`, a `file:`
  navigation) inside a string the gateway didn't read. Hermes attaches
  flattened, so its browser tools are unaffected; another CDP client on the
  `stack` endpoint must do the same. The credential client's allowlist is
  unchanged.
- opencode-mcp resolves `.`, `..` and doubled slashes in a directory before
  matching it against the coding roots, and gives OpenCode the resolved path.
  `coding_start_task` accepted `<root>/../sibling` as inside the root and sent
  it on unchanged; it now answers `needs_access` for the resolved path.
- `crm.sh key` on a hosted Twenty with multi-workspace on: an owner of several
  workspaces got `ambiguous_workspace` from every call, because a hosted
  instance never stored `workspace_id`, and the sign-in sent the base address
  as its origin, which Twenty refuses for a workspace on its own subdomain. The
  owner sign-in now asks Twenty which workspace the instance's key belongs to
  and stores its `workspace_id` and own address (`workspace_url`), else picks
  the workspace whose address matches the instance's, and exchanges the login
  token with that workspace's own address. `ambiguous_workspace` remains when
  neither works, and its message says how many workspaces matched. Stored
  values that disagree with the key's answer are replaced. (#67, Boundary CR
  0060)
- Client gateway: `initialize` reports `agentInfo.version` as
  `<gateway>+acp.<schema>`, now `1.0.0+acp.1.31.0`, so a client can tell
  which gateway build it reached. It was always `dev`: the
  `CLIENT_GATEWAY_VERSION` variable it read was set nowhere, and the gateway
  no longer reads it. See "ACP pin" in `compose/client-gateway/ACP.md`.
- The hermes bootstrap's skip stamp now covers the web-browser token file, by
  mtime. After the token file was replaced by hand, the next start skipped the
  bootstrap and attended profiles kept the old `WEB_BROWSER_AGENT_TOKEN`.
- messages-mcp's `/watermark` answers 503 when its index can't be opened, as
  mail-mcp's does. It answered 200 `unavailable`, which the messages triage
  job took for a new watermark, so each index outage cost a model run or two.
  `mail-triage-cron.sh create` and `messages-triage-cron.sh create` now tell
  an image without the route (404) from one without an index (503, a warning)
  and from no answer, and `make doctor` reports a 503 as a warning.
- Flag values with spaces at either end (`FLAG=" 1 "`) mean the same to
  `addon.sh` as to the other scripts and the add-on manifest, and a value with
  a quote at one end only (`FLAG="1`) means the same to `sync-profiles.sh` as
  to `env_get`.
- `scripts/model-use.sh --preset` with no name prints the usage instead of
  failing on an unbound variable, and a preset name is matched literally.
- `scripts/backup.sh restore` removes its plan file when it fails or refuses.
- The client gateway exits 2 with a one-line message when
  `CLIENT_GATEWAY_LISTEN_PORT` is not a port number, and the Bitwarden broker
  exits 2 with "not starting" on a `BROWSER_PROVIDERS` it can't read. Both
  printed a traceback.
- The CRM skill names its tool as Hermes registers it
  (`mcp__crm_main__execute_tool`).
- The Buzz localhost proxy in `hermes` is now an s6 service
  (`buzz-localhost-proxy`) in place of the cont-init script
  `06-buzz-localhost-proxy`. s6 restarts it when it exits, where before a
  crash left Buzz loopback calls failing until hermes was recreated, and its
  output goes to `docker compose logs hermes` instead of
  `/var/log/buzz-localhost-proxy.log`. It runs as the `hermes` user. It stays
  down when Buzz is off or `BUZZ_RELAY_URL` is not a loopback URL.
- The Bitwarden sign-in signer accepts vault items whose URI is an IPv6
  literal such as `https://[::1]:8080`. Its origin check wrote the host
  without brackets, so every such item failed with `origin_mismatch`.
- The Bitwarden broker no longer marks an access request for an IP address
  done when an item on a different address ends with it: an item on
  `10.0.0.1` used to close a request for `0.0.1`. An address now matches only
  itself, as `bitwarden-setup seed` already did.
- `make vault-add` (the interactive `vault.sh add`) empties
  `bw/<slug>/` before writing, as `--json` already did. A `FORCE=1` run with
  a new API key for the same account used to keep the old `bw` login, so the
  broker reported the account signed in without trying the new key. An add
  whose check fails with `auth` now removes `bw/<slug>/` too. When
  `bw/<slug>/` belongs to another user, the add stops and prints the `chown`
  command to run.
- `make dashboard-open` signs its link with the handoff secret trimmed, as
  the dashboard reads it. A `.env` line for
  `HERMES_DASHBOARD_HANDOFF_SECRET` with a trailing space or a CRLF ending
  made every link land on the login page.
- `make hermes-upgrade` rebuilds `client-gateway` when `COMPOSE_PROFILES`
  lists `client-gateway`. The gateway is built from the agent image, and
  before this it kept running on the previous Hermes until something else
  rebuilt it.
- The hermes bootstrap adds the `messages` webhook route for every spelling
  of `MESSAGES_MCP_ENABLED` that turns the add-on on: `on`, mixed case such as
  `True`, and values with spaces at either end now count, as they already
  did for the MCP registration. `1`, `true` and `yes` behave as before.
- `make clean` prompts on Linux. Its confirmation used `read -p`, which
  dash (Debian and Ubuntu's `/bin/sh`) rejects, so it aborted every time.
- `scripts/addon-dirs.sh` creates the directories of an add-on whose short
  id starts with a digit (`x.1foo`), which the manifest validator and the
  instance store already accept. It skipped them before, so a compose
  bind source under that add-on's directory was missing.
- `setup.sh --ollama` points `LLM_MODEL`, `LIGHTRAG_LLM_MODEL` and
  `EMBEDDING_MODEL` at the `OLLAMA_CHAT_MODEL` and `OLLAMA_EMBED_MODEL` it
  keeps. With those set to other models before, `ollama-pull` fetched them
  while Hermes and LightRAG asked for `qwen2.5:7b-instruct` and
  `nomic-embed-text`.
- `scripts/sync-profiles.sh` exits 2 with its usage on an unknown or extra
  argument. A typo such as `--tabel` used to run the full sync, which
  rewrites `COMPOSE_PROFILES` and flag lines in `.env`. `--help` prints the
  usage.
- `crm.sh key` treats a workspace stored as local the same under any slug:
  it signs in as the `.env` owner, where a slug other than `main` used to
  need `TWENTY_OWNER_EMAIL` and `TWENTY_OWNER_PASSWORD`. Without `--slug` it
  uses `main`, else the only local workspace, as `open` and `login-link` do,
  instead of failing with "no workspace 'main'". `--owner-stdin` is now
  refused for any local workspace, not only `main`. `--slug main` behaves as
  before.
- `scripts/detector.sh` and `scripts/ssh-listener.sh` list every command in
  their usage. detector.sh's left out `check` and printed a blank line;
  ssh-listener.sh's left out `setup`. Both, and `addon.sh`, now take the
  usage from the header's command lines rather than a fixed line range.
- `scripts/tool-eval.sh run` and `score` decide which cases a gate lets run
  the same way: `core` always, any other gate when that profile is in
  `COMPOSE_PROFILES`. `run` used to know only `rag`, `coding` and
  `bitwarden`, so it skipped a case that `score` then scored.

### Changed

- A folder under `data/hermes/profiles/` counts as a profile by Hermes' own
  rule everywhere the stack looks: its name matches
  `[a-z0-9][a-z0-9_-]{0,63}` and is not `default`, it holds `config.yaml`,
  `.env`, `SOUL.md`, `profile.yaml`, `auth.json` or `state.db`, and
  `profiles/.deleted/<name>` does not exist. Before, each script had its own
  rule. On a healthy install nothing changes. A folder with none of those
  files (a `memories/` bind-mount target, a failed `hermes profile create`)
  no longer gets the bootstrap's config written into it, is not listed by
  `scripts/sessions.sh` and is refused as an import target
  (`profile_missing`); `019-pin-profile-gateways` and
  `scripts/gateway-topology.sh` no longer require `SOUL.md`. The rule is in
  `scripts/lib/hermes_profiles.sh` and `hermes_profiles.py`, which the
  `hermes` and bootstrap services mount at `/bootstrap/`; a compose override
  that replaces those services' volumes needs the new mounts.
- An untrusted MCP entry can list its read tools (Boundary CR 0059 R1):
  `mcp_servers.<name>.read_tools: [tool, ...]` on an entry with
  `trust: untrusted`. A call to a listed tool runs without the trust prompt,
  in chats and in cron runs; every other tool on the entry still asks, and is
  declined in cron as before. Names that match no tool the server registered
  are ignored, and the key does nothing on an entry that isn't untrusted. An
  entry without the key behaves as on Hermes v1.0.0, where every tool on an
  untrusted entry asks. `hermes config set` already accepts the key. Overlay
  `patch-mcp-read-tools.py`; re-test with `scripts/test-mcp-read-tools.py
  --image` on Hermes bumps. See "MCP approvals for untrusted servers" in
  `docs/extending.md`.
- New built-in add-on `email-alias` (`io.github.kaxline.stack.email-alias`,
  flag `EMAIL_ALIAS_ENABLED`, profile `email-alias`, off by default): connect
  SimpleLogin or addy.io accounts with `addon.sh connect email-alias`, and the
  agent gets `alias_create`, `alias_list` and `alias_disable` on
  `alias-<slug>`, one random alias per site it signs up to. Clients list,
  disable, enable and delete the stack's aliases with `scripts/alias.sh`.
  Only alias services on the internet are accepted. New error name
  `no_mailbox` for an `extra_mailbox` that is not verified on the account.
  See docs/email-aliases.md.
- `mcp.instances.headers` templates may name `choice` instance settings, and
  a header whose template is exactly `{setting:<name>}` for an `optional`
  setting is left out when that setting is empty, instead of turning the
  instance off.
- These services now run with a read-only root filesystem, all capabilities
  dropped, `no-new-privileges` and a `/tmp` tmpfs (the `hardened` block in
  `compose/base.yml`): `llm-proxy`, `search-gate`, `mcp-searxng`,
  `sql-mcp-ro`, `sql-mcp-rw`, `lightrag-mcp`, `opencode-mcp`, `gptr-mcp`,
  `caldav-mcp` and the four `actual-mcp-*` services. Each was started as a
  throwaway container with those settings and stayed up, but no research,
  query or budget call was run through it. A service that writes outside its
  volumes and `/tmp` fails now; an overlay that adds such a write needs a
  tmpfs or volume for it. `opencode-mcp` also runs as `nobody` instead of root
  (the image sets `USER nobody`; rebuild it). Services left as they were have
  their reason in a comment beside them and in
  `scripts/lib/hardening_exceptions.py`, and
  `scripts/test-compose-hardening.py` fails for a service that has neither.
- `scripts/lint.sh` runs shellcheck over every tracked `*.sh` file outside
  `scripts/lib/`, picking `-s sh` from the shebang, where it used to name five
  files by hand and tolerate failures in one of them. The baseline of files it
  skips is `SHELLCHECK_BASELINE`, and `scripts/test-lint-coverage.py` fails
  for a tracked shell file that is neither linted nor in it.
- Client gateway: a client that stops reading its socket no longer holds up
  the other clients watching the same session, or the turn, until the
  websocket ping closes it (about 40 s). Each connection now has its own
  queue of outgoing frames. When a session's update or request finds 1024
  frames waiting in it, the gateway closes that socket with code 1008 and
  reason `client too slow` and handles it as a dropped connection. Replies
  to the client's own requests, including a `session/load` replay, wait for
  room instead. See "Slow clients" in `compose/client-gateway/ACP.md`.
- `HERMES_PROJECTS_LIBRARY_ROOT` and `HERMES_PROJECTS_LIBRARY_DENYLIST` are no
  longer read. Nothing in the stack set them: the projects library is always
  `/opt/projects`, with no folder excluded by name.
- `setup.sh` and `sync-profiles.sh` no longer remove `hermes-webui` from
  `COMPOSE_PROFILES`. That was the profile's name before `core`; no compose
  profile has it now, so a value left in `.env` selects nothing.
- `scripts/dashboard-open.py` reads `HERMES_DASHBOARD_HANDOFF_SECRET` and
  `HERMES_DASHBOARD_PORT` from the environment instead of parsing `.env`
  itself. `make dashboard-open` fills them from `.env` with `env_get`, so it
  behaves as before; run the script directly only with both set.
- Bitwarden: an item whose password (or TOTP) comes back empty is refused as
  `no_password` (or `no_totp`, 422/400) by both the broker's `/fill` and its
  sign-in routes. `/fill` answered 400 `no_value` and sign-in 503
  `unavailable` before, so an agent was told to retry what no retry fixes.
  The agent's `account_locked` sentence from a sign-in now names the account
  (`make vault-unlock SLUG=<slug>`) when the call carries a handle, as fills
  already did. `docs/contracts/credentials.md` lists every broker error code
  with its status and routes.
- `scripts/vault.sh restore --force` says what it does: the Vaultwarden
  database is replaced, while `secrets/`, `local/` and the instance files are
  merged, so accounts added after the backup are kept. The refusal used to
  say `--force` would replace them. Behaviour is unchanged.
- `make doctor` no longer warns about `compose/bitwarden/accounts/*.env`
  files, and `bitwarden-setup local-init` no longer knows the `stack` step
  or `STACK_COLLECTION` in `local/state`. No current install writes either.
- `compose/postgres/service.env.example` is gone. Nothing read it, and its
  format differed from what `scripts/db.sh service-add` writes to
  `compose/postgres/services/<slug>.env`, which is the one template.
- `SEARXNG_URL` is gone from `.env.example`. Nothing read it: compose sets
  n8n's `SEARXNG_URL` to `http://searxng:8080` as a fixed value. A line
  left in an existing `.env` does nothing; to point the stack's searches
  elsewhere, set `WEB_SEARCH_URL`.
- Client gateway: when Hermes does not answer the MCP server lookup on
  `session/new` or `session/load`, every requested server is now listed in
  `_meta["io.github.kaxline.stack"].mcpServers.skipped` with the new reason
  `mcp_lookup_failed`. It used to say `mcp_server_not_registered`, which told
  a client to re-register or drop servers that were fine. A client that only
  knows the old reason should treat any other one as "state unknown".
- Client gateway: a dropped connection no longer interrupts its running
  turns, and the gateway now closes sessions it leaves behind. Before, a
  drop without `session/close` cancelled the connection's `session/prompt`,
  which interrupted the turn, and left the session and its Hermes runtime
  open until Hermes reaped it or the gateway restarted. Now the turn runs to
  the end (Hermes gets a deny for its approval requests), and a session
  closes once no connection watches it and no turn runs on it: at the drop,
  or when its last turn ends. `session/resume` now attaches the connection
  before calling Hermes, as `session/load` does, so a client that reconnects
  during that turn gets its permission requests. See "Session lifetime" in
  `compose/client-gateway/ACP.md`.
- `data-dir.sh migrate` now refuses while any service of the stack is
  running, not only hermes, hermes-webui, lightrag, n8n and gpt-researcher.
  hermes-worker, signal-cli and most other services mount the data root
  too. Stop the stack with `make down`, or pass `--force` as before.

## v0.3.23 — 2026-12-11

### Breaking

- OpenCode 1.19.6 -> 2.5.1. The OpenCode port (`OPENCODE_PORT`, default
  4096) now serves the 2.x API under `/api/...`, with replies wrapped in
  `{"data": ...}` and a new message shape. A client that called the 1.x
  routes (`/global/health`, `/session`, `/session/{id}/prompt_async`,
  `/session/status`) has to move to `/api/info`, `/api/session`,
  `/api/session/{id}/prompt` and `/api/session/active`. The `opencode`
  service runs `serve` instead of `web`, and the web UI on that port is the
  2.x one.
- `OPENCODE_SERVER_USERNAME` is gone from compose and `.env.example`, and the
  upgrade hook removes it from `.env`: 2.x always uses the username
  `opencode`. `OPENCODE_SERVER_PASSWORD` keeps its name.
- OpenCode 2 has no SSE client for MCP and skips an entry with
  `"type": "sse"` without an error. `gptr-mcp` now also serves streamable
  HTTP at `http://gptr-mcp:8000/mcp`, `opencode/opencode.json` points `gptr`
  there with `"type": "remote"`, and `setup.sh` moves the same entry in an
  existing `opencode/opencode.local.json`. Any other SSE server in that file
  gets a warning from setup and stays unreachable from OpenCode until it is
  pointed at a streamable HTTP endpoint. Hermes still connects to
  `gptr-mcp` over `/sse`.
- Hermes Agent v0.23.6 -> v1.0.0 and WebUI 0.52.777 -> 0.52.786. Hermes now
  asks before every tool on a `trust: untrusted` MCP server, reads included:
  it ignores `readOnlyHint` there. Calendars Boundary registers as untrusted
  (`calendar-<slug>`) and shared add-on instances now ask before queries too;
  a **session** or **always** answer stops the repeats for that tool. The
  prompt text says "readOnlyHint=true is ignored on untrusted servers".
- A turn Hermes started itself (cron jobs, Kanban workers, wake turns) is
  refused `gh pr merge`, `gh api` writes, `gh release` and `git push` to
  main/master or with `--all`/`--mirror`, under v1.0.0's default
  `approvals.cron_mode` and `unattended_mode` of `deny`. Feature-branch
  pushes still run. Nothing in the stack runs these; a cron job of your own
  that does now ends with a refusal.

### Upgrade steps

- A `mail-triage` or `messages-triage` job made before this release still
  uses `monitor_url` and keeps failing. The `upgrades/v0.3.23.sh` hook finds
  such a job in the default profile's `data/hermes/cron/jobs.json` (reading
  only its name, `monitor_url` and `monitor_script`) and reports it as
  `needs_user` (`mail-triage-monitor-script` or
  `messages-triage-monitor-script`). Run `make mail-triage-cron` or
  `make messages-triage-cron` again with your `SCHEDULE` and `DELIVER` to
  replace it; `make mail-triage-cron-show` shows `monitor_script` once it is
  current.
- `scripts/upgrade.sh` runs the `upgrades/v0.3.23.sh` hook. On its first
  start OpenCode 2 clears the event table in `opencode.db` and rewrites every
  session as a 2.x row, in the background and forward only. With OpenCode
  on (`OPENCODE_MCP_ENABLED`, or `coding` in `COMPOSE_PROFILES`), an
  `opencode_data` volume present and the `opencode` container made from a
  1.x image, the hook stops `opencode-mcp` and `opencode` and writes the
  volume to `data/backups/opencode-before-2.5.1-<date>.tar`; a failed backup,
  or a `docker compose config` that fails, stops the upgrade. It then
  rebuilds `opencode`, `opencode-mcp` when `OPENCODE_MCP_ENABLED` is on, and
  `gptr-mcp` when `GPTR_MCP_ENABLED` is on. A custom
  `OPENCODE_SERVER_USERNAME` gets a notice when the hook removes it. `GET /api/experimental/migration/v1` on the
  OpenCode port shows the conversion's progress. Outside `upgrade.sh`, stop
  `opencode`, make the same backup, run `scripts/setup.sh` for the `gptr`
  entry, then `docker compose build opencode opencode-mcp gptr-mcp` and
  `make up`.
- The same hook moves `HERMES_AGENT_IMAGE_TAG` from v0.23.6 (or unset) to
  v1.0.0 and `HERMES_WEBUI_IMAGE_TAG` from 0.52.777 to 0.52.786; a tag of
  your own stays, with a notice. Before that, with the tag at v0.23.6 or
  unset, it stops `hermes-webui` and `hermes` and copies `data/hermes` to
  `data/hermes.bak-<date>-pre-v1.0.0`. Upstream documents no way back from
  v1.0.0, so that copy is the rollback. It then reloads Hermes and rebuilds
  `bitwarden-signin` (with `BITWARDEN_ENABLED`) and `client-gateway` (with
  `client-gateway` in `COMPOSE_PROFILES`). By hand: stop hermes, make the
  copy, then `make hermes-upgrade AGENT=v1.0.0 WEBUI=0.52.786`.

### Changes

- The `mail-triage` and `messages-triage` cron jobs check their watermark
  with a script, `<name>-watermark.py` in the default profile's `scripts/`,
  instead of `monitor_url`. Since v0.23.6 Hermes refuses a `monitor_url` on a
  private address such as `http://mail-mcp:8000/watermark`, so a job made by
  `make mail-triage-cron` or `make messages-triage-cron` failed on every tick
  and never ran the model. `create` writes the script and `remove` deletes
  it.
- `opencode-mcp` speaks the 2.x API. A coding task that starts subagents,
  which run in the background since OpenCode 2.3, counts as running until
  the session's newest message is `idle`, it is not in
  `/api/session/active`, and no child session runs, for five seconds;
  without that check a
  task would end on the "launched a subagent" reply, with an empty diff.
  `coding_get_task_status` and `coding_get_task_result` add `outcome`
  (`succeeded`, `failed`, `interrupted`, or `timed_out` past
  `OPENCODE_MCP_TASK_TIMEOUT`), and a failed turn adds OpenCode's `error`.
  The result's `diff` is a list of 2.x file diffs (`file`, `patch`,
  `additions`, `deletions`, `status`), followed by each subagent's entries
  with `subagent_session_id`. The 1.x synchronous `/message` fallback is
  gone, and `coding_continue_task` refuses while another task still runs on
  the same session. See docs/opencode.md#when-a-task-is-done.
- v1.0.0's dashboard relays `/api/ws` to the profile's gateway by default
  (`dashboard.sessions: gateway`), whose `gateway.ready` carries
  `session_authority: true` and a different wire. The client gateway and
  Boundary speak the dashboard's own wire, so
  `compose/hermes/019-pin-profile-gateways.sh` writes
  `dashboard.sessions: legacy` into the default profile where the key is
  unset, and dashboard chats run in the dashboard process as before. With
  `gateway` set by hand the client gateway refuses the upstream and logs
  which key to set. See docs/hermes.md#dashboard-sessions-mode.
- v1.0.0 removed the per-subagent turn cap (`delegation.max_iterations` was
  250). The same script writes 250 into every profile where it is unset.
- v1.0.0 deprecated `connect_timeout` on an MCP server entry and logs a
  warning for each server that has one. The bootstraps no longer write it
  and remove it from the entries they write, so those servers get Hermes'
  built-in 60 s instead of the 30 s most of them had. The `*_MCP_CONNECT_TIMEOUT`
  variables and the manifests' `connectTimeout` no longer reach Hermes;
  `.env.example` drops its four lines. Entries an app writes itself, such as
  Boundary's `boundary` and `calendar-*`, keep theirs until the app stops
  writing it.

## v0.3.22 — 2026-12-11

### Breaking

- The deprecated n8n `postgres` service, its `n8n-postgres-legacy` profile
  and its `postgres_storage` volume are gone, along with the `POSTGRES_USER`,
  `POSTGRES_PASSWORD`, `POSTGRES_DB` and `POSTGRES_IMAGE` keys in
  `.env.example`; `setup.sh` no longer generates `POSTGRES_PASSWORD`. n8n has
  always run on SQLite, so nothing read them. Leftover keys in an existing
  `.env` are ignored. An overlay that still overrides `postgres` now defines
  an incomplete service and fails `docker compose config`: drop the override.
  `COMPOSE_PROFILES` that still names `n8n-postgres-legacy` starts nothing
  for it. This replaces the old
  `docker compose --profile n8n-postgres-legacy rm -sf postgres` step: if the
  container or the volume is still there, remove them with Docker, adding
  your `CONTAINER_PREFIX` to the container name and using your
  `COMPOSE_PROJECT_NAME` (default `assistant`) in the volume name:

  ```bash
  docker rm -f n8n-postgres
  docker volume rm assistant_postgres_storage
  ```

### Upgrade steps

- Hermes Agent v0.23.2 -> v0.23.6 and Hermes WebUI 0.52.702 -> 0.52.777. The
  `upgrades/v0.3.22.sh` hook moves `HERMES_AGENT_IMAGE_TAG` and
  `HERMES_WEBUI_IMAGE_TAG` when they still hold v0.3.21's values, and keeps
  any other value with a notice. v0.23.3 put conversation storage behind a
  storage interface and the store migrates forward on first start, so when the
  tag is unset or `v0.23.2` the hook stops `hermes-webui` and `hermes` and
  copies `data/hermes` to `data/hermes.bak-<date>-pre-v0.23.6` first; a failed
  copy stops the upgrade. It reloads Hermes, rebuilds `bitwarden-signin` when
  `BITWARDEN_ENABLED` is on and `client-gateway` when `COMPOSE_PROFILES` lists
  it (both are built from the agent image), and prints a notice to run the
  verification block in `docs/hermes-webui.md`. Outside `upgrade.sh`, run
  `make hermes-upgrade AGENT=v0.23.6 WEBUI=0.52.777` after the same backup.

- `scripts/upgrade.sh` runs the `upgrades/v0.3.22.sh` hook. `.env` lines
  override the compose defaults, so the hook moves `N8N_IMAGE`,
  `OLLAMA_IMAGE`, `SEARXNG_IMAGE`, `MCP_SEARXNG_IMAGE`, `VIKUNJA_PROXY_IMAGE`,
  `VAULTWARDEN_TLS_IMAGE`, `ACTUAL_SERVER_IMAGE` and `BUZZ_CLI_VERSION` when
  they still hold v0.3.21's value, and keeps any other value with a notice
  naming it. n8n migrates its database on first start, forward only: with
  `AUTOMATION_ENABLED` on and the n8n image about to change, the hook stops
  `n8n` and writes its `n8n_storage` volume to
  `data/backups/n8n-before-2.50.8-<date>.tar`, and a failed backup stops the
  upgrade. It rebuilds `bitwarden-broker` when `BITWARDEN_ENABLED` is on,
  `web-browser` when `WEB_BROWSER_ENABLED` is on, and `actual-mcp-rw` and
  `actual-mcp-ro` when `ACTUAL_MCP_ENABLED` is on. With
  `HERMES_BUZZ_ENABLED` on it prints a notice to run `make buzz-cli-install`;
  the installed Buzz CLI is not replaced on its own.

- LightRAG v1.5.7 -> v1.5.8. Its first start writes
  `rag_storage/config_storage_anchor.json` and, per workspace,
  `rag_storage/<workspace>/kv_workspace_config.json` holding the embedding
  model and dimension the stored vectors were written with. Upstream asks for
  a backup first, so while `rag_storage` holds files and no anchor, the
  `upgrades/v0.3.22.sh` hook stops `lightrag-mcp` and `lightrag` and copies
  `rag_storage` to `rag_storage.bak-<date>-pre-v1.5.8` beside it in the data
  root; a failed copy stops the upgrade. The Neo4j graph is not copied. The
  hook moves `LIGHTRAG_IMAGE` when it still holds v1.5.7 and keeps any other
  value with a notice. Keep the embedding server reachable for that first
  start: LightRAG embeds a probe to check the stored vectors against the
  configured model before it records them.

- Twenty (`crm` profile) v2.60.3 -> v2.71.0. The `upgrades/v0.3.22.sh` hook
  moves `TWENTY_IMAGE` when `.env` still holds `twentycrm/twenty:v2.60.3`.
  `twenty-server` migrates its database on first start and can't go back, so
  with `TWENTY_LOCAL_ENABLED` on and `twenty-server` not yet on the new image,
  the hook runs `pg_dump` against `twenty-db` (starting `twenty-db` alone if
  the stack is stopped) into
  `<TWENTY_DATA_DIR>/backups/twenty-before-v2.71.0-<date>.sql`, and a failed
  dump stops the upgrade. A restore also needs `TWENTY_ENCRYPTION_KEY` and
  `TWENTY_DB_PASSWORD` from the same `.env`. No `crm-init` step: the
  read-only role's per-object permissions carry over, including on the agent
  chat objects v2.66 renamed to `inbox*`. Outside `upgrade.sh`, dump the
  database before setting `TWENTY_IMAGE`, with `twenty-db` running:

  ```bash
  docker compose --profile crm exec -T twenty-db pg_dump -U twenty twenty > twenty-before-v2.71.0.sql
  ```

### Required `.env` keys

- `LIGHTRAG_WEBUI_PASSWORD` and `LIGHTRAG_TOKEN_SECRET` (profile `rag`).
  `setup.sh` generates both, so an upgrade through `scripts/install.sh` or
  `setup.sh` needs no step. Compose passes them to LightRAG as
  `AUTH_ACCOUNTS=admin:<password>` and `TOKEN_SECRET`. An empty password
  leaves `AUTH_ACCOUNTS` empty. A password without a token secret stops
  LightRAG from starting, and `make doctor` reports it.

### Changes

- With `skills.write_approval` on, cron runs, kanban tasks and the api_server
  and webhook platforms no longer get `skill_manage`, since nobody there can
  approve a staged skill write (Boundary CR 0055 R3). `skills_list` and
  `skill_view` stay; interactive chats keep `skill_manage`.
- On the ssh terminal backend the system prompt names the chat's working
  directory (`Current working directory: <path>`), the folder `session.cwd.set`
  gave or `terminal.cwd`, instead of telling the model to run `pwd`
  (Boundary CR 0056 R1, #62). After a chat moves to another folder, its next
  turn rebuilds the prompt so the line names the new one, on every backend;
  that turn misses the prompt cache once. Other remote backends (docker,
  modal) still get no line.
- **LightRAG** v1.5.7 -> v1.5.8. The WebUI no longer takes an API key: with
  `LIGHTRAG_API_KEY` set and no account, it shows only an "Account
  configuration required" page. It now asks you to sign in as `admin` with
  `LIGHTRAG_WEBUI_PASSWORD`. The API key still authorizes `X-API-Key` calls,
  which is how `lightrag-mcp`, n8n, `corpus.sh` and `kb-eval-fixture.sh`
  reach LightRAG, and `WHITELIST_PATHS=/health,/api/*` keeps the
  Ollama-compatible `/api/*` routes open as before. Changing the embedding
  model or dimension of a workspace that already holds vectors now stops
  LightRAG at startup instead of mixing vector spaces. A failed query answers
  HTTP 500 instead of a 200 with a failure status. `POST
  /documents/clear_cache` is gone; nothing in the stack called it. The five
  read-only `lightrag-mcp` tools work unchanged.
- A key typed into a skill's secret prompt no longer comes back whole in tool
  output when the agent's code prints it (Boundary CR 0057, #63). The overlay
  `patch-skill-key-redaction.py` registers the profile `.env` values of every
  variable the profile's skills declare for Hermes's exact-value redaction,
  so this holds right after the prompt and after a restart. Values Hermes
  judges too short or too common to scrub are left to the shape-based
  redaction, and a key the code changes before printing it (reversed,
  encoded) is not caught.
- Hermes Agent v0.23.6 and WebUI 0.52.777. v0.23.6 moves Feishu/Lark, QQ Bot,
  DingTalk and Weixin from core to plugins and removes the ByteRover and
  RetainDB memory providers. The overlays follow upstream's module moves
  (`tools.deferral`, `tools.calls`, `tools.mcp.*`, `approval.*`,
  `tools.toolsets`, `session_rules.turns`) and still apply to v0.23.2. Two
  behaviours changed upstream and the overlays keep the stack's: v0.23.6 only
  steers identical-call streaks and cycles instead of halting the turn, and
  the stale-replay halt now records its own halt; and a parked MCP server's
  probe interval now doubles after each failed probe, up to an hour, starting
  from its `parked_retry_interval`. New homes get upstream's config defaults
  (`_config_version` 56, `prompt_caching.cache_ttl` left to `auto`, no
  `qqbot` toolset) and the `hermes-mobile-app-connector` plugin, which v0.23.6
  installs and enables by default and which stays idle with no phone paired.

- Twenty v2.71.0. Checked on a throwaway 2.60.3 -> 2.71.0 upgrade and a
  fresh 2.71.0 install: the read-only role covers all 37 active objects, its
  tool catalog still lists only the 20 view and navigation-menu writes Twenty
  refuses, and a record made on 2.60.3 survives. `/mcp?mode=meta` now lists
  nine tools (new: `get_workspace_schema`, `search_records`) and bare `/mcp`
  47; the add-on's tool list keeps Hermes on the same seven as before.

- Client-visible, cron: on v0.23.6 a cron fire that a gate skipped ends with
  `end_reason: cron_suppressed` instead of `cron_skipped`. Upstream now titles
  and ends that session itself and the first end wins; the stack still hides
  it, so the default `session.list` leaves it out as before. A client that
  matches `cron_skipped` should accept both until every install runs v0.23.6.

- `scripts/sessions.sh` uses Hermes' storage interface on v0.23.3 and later,
  where `hermes_state.SessionDB` no longer has `import_sessions`, and
  `SessionDB` on older images. Output is unchanged.

- Client-visible, client gateway: `session/prompt` on a read-only cron
  session answers reason `session_read_only` instead of
  `history_budget_invalid`. `historyBudget: 0` on `session/new`, `load` or
  `resume` answers `history_budget_invalid` instead of `runtime_error` with
  `runtime_code` 4028; leave the field out when there is no budget.

- History budget: when building the history window fails, the turn's report
  keeps the session's `history_budget` instead of sending null.

- The Messages watcher no longer runs at full CPU while it backs off after a
  failed sync (for example before Full Disk Access is granted); it waits out
  the 60 seconds. The indexer updates chats in place, so the MCP no longer
  misses chats while a large pass is part way through.

- `messages.new` events now fit the forwarder's limits instead of being
  deleted by it. An unnamed chat's title lists participants up to 200
  characters and ends `and N more`; sender names are cut to 200 characters;
  `senders` keeps the first 50 and `message_ids` the newest 1,000, while
  `count` keeps the true number (capped at 10,000). Events under the limits
  are unchanged. The forwarder logs each file it rejects with the event type
  and the rule that failed, without message content.

- messages-mcp starts without the forwarder when `MESSAGES_WEBHOOK_URL` is set
  and the webhook secret is empty, logging `webhook secret empty: new-message
  alerts off`. It used to exit, and compose restarted it in a loop with no
  read MCP. A secret shorter than 16 bytes still stops it.

- llm-proxy: SIGHUP and `POST /admin/reload` no longer count as a push for a
  route that reads its key from a `*_FILE`. A route in `LLM_PROXY_AWAIT_PUSH`
  keeps answering 503 until an admin POST names it, and the reload still
  applies the new key.

- Client gateway: a `session/prompt` cancelled with `$/cancel_request` while it
  is queued behind another turn is now interrupted when Hermes starts it, and
  its approval and clarify requests are answered deny and cancelled without a
  `session/request_permission` or `elicitation/create` reaching any client.
  Before, Hermes ran it in full and a client's "allow" let its commands run.
  As with cancelling the running turn, the interrupt also ends the prompts
  queued behind it, with stop reason `cancelled`. A `session/load` or
  `session/resume` that fails, and `session/close`, no longer leave the
  session held in the gateway; the next load or prompt sets it up again.
  Nothing on the wire changed for prompts that are not cancelled.

- Client gateway: a malformed client frame no longer ends the connection. A
  request whose `id` is not a string, integer or null is answered
  `-32600` with reason `invalid_request` and `id: null`; a request whose
  `params` is not an object, or whose `method` is not a string, is answered
  `-32600` `invalid_request` with its `id`. A malformed notification and a
  `$/cancel_request` with a non-scalar `requestId` are dropped, and a client
  response whose `error` is not an object fails its request as `-32603`.
  Wrong-typed `prompt`, prompt blocks, `systemPrompt` and `mcpServers` entries are answered `-32602` `invalid_params` instead of
  `-32603` `internal_error`, with `CLIENT_GATEWAY_VALIDATE` off as in compose.
  A malformed permission or elicitation answer counts as deny or cancel.
  `session/cancel` now runs beside the frames that follow it, so a slow
  interrupt no longer holds up permission answers or new requests on the same
  socket. Well-formed traffic gets the same answers as before.

- Client gateway: `session/load` sends the history replay only to the
  connection that loads the session. Before, every connection already watching
  the session got the whole history again as `session/update` notifications,
  and a client that appends updates to its transcript showed it twice. The
  loading connection's replay is unchanged, and live updates still reach every
  watcher.

- Client gateway: when a `session/prompt` is cancelled with `$/cancel_request`,
  or its `prompt.submit` to Hermes times out (`runtime_timeout`), before Hermes
  answers the submit, the gateway asks Hermes with `session.resume` whether it
  holds the prompt. If Hermes is running it, it is interrupted and its updates
  are dropped; otherwise it is forgotten. The next `session/prompt` on the
  session waits for that answer. Before, the gateway always forgot the prompt,
  so a prompt Hermes did run streamed its updates to watchers and its
  completion ended the next prompt in its place. The cancelled or timed-out
  request gets the same error as before.

- `install-buzz-cli.sh` (`make buzz-cli-install`) checks the Buzz Desktop
  `.deb` against a SHA-256 table in the script and stops on a mismatch. A
  version with no entry is not downloaded: `BUZZ_CLI_DEB_SHA256` supplies the
  checksum, and `BUZZ_CLI_METHOD=auto` on arm64 builds from source as before.
  The cargo build stops when `BUZZ_CLI_GIT_REF` is not a ref of
  github.com/block/buzz or the build fails with `--locked`; it used to fall
  back to the default branch and an unlocked build.

- `crm.sh`, `budget.sh`, `todo.sh` and `vault.sh`: a refused slug's
  `bad_slug` message gives the whole rule, `slug 'X' must be a lowercase
  letter followed by at most 30 of a-z, 0-9 and -` (`--slug must be ...` when
  no slug was given), in place of four shorter wordings. The error name, exit
  status and line shape are unchanged. `budget.sh` keeps a trailing newline in
  a password it sends to the Actual server; it used to drop it.

- `--json` runs of `env.sh`, `backup.sh`, `upgrade.sh`, `sessions.sh`,
  `credentials.sh`, `coding-root.sh`, `budget.sh`, `crm.sh`, `todo.sh` and
  `vault.sh`: a run where a command fails before the done or error line (the
  `mkdir -p` of `todo.sh prepare`'s files folder or of `budget.sh connect`'s
  secrets folder, say) now ends with one `command_failed` line naming the
  command, where it used to end with no line. The exit status is the failed
  command's, as before. `env.sh set` or `unset` with the wrong number of
  arguments now prints a `bad_input` line (exit 2, as before) instead of only
  the usage text.

- The `web-browser` and `bitwarden-broker` images (and `bitwarden-setup`,
  which uses the broker's) build on `debian:trixie-slim` instead of
  `debian:bookworm-slim`, both pinned by digest. The browser's Chromium comes
  from Debian, and bookworm's had stopped at 150.0.7871.100; trixie's is
  156.0.8078.129. Python goes from 3.11 to 3.13 and `websockets` from 10.4 to
  15.0.1 in both images.
  The browser's CDP gateway now reads the client's path where websockets 15
  keeps it; with the old lookup it refused every client as `unknown client`.
- Image pins: n8n 2.48.7 → 2.50.8, Ollama 0.40.17 → 0.40.21, mcp-searxng
  2.11.0 → 2.13.0, nginx 1.30.7-alpine → 1.30.8-alpine (`vikunja-proxy`,
  `vaultwarden-tls`), Actual server 26.11.0 → 26.12.0 (by digest) with
  `@actual-app/api` and `@actual-app/core` 26.12.0 in `actual-mcp`, and
  `@modelcontextprotocol/sdk` 1.30.0 → 1.32.2 in `actual-mcp`.
- SearXNG 2026.10.24 → 2026.12.6. Since 2026.11 its wikipedia, wikidata
  and openstreetmap engines fail to load without `general.contact_url`
  (`SEARXNG_CONTACT_URL`), and log errors at every start. `searxng/settings.yml`
  marks the three `inactive: true`, so SearXNG skips them. They added no
  regular results here; the loss is the Wikipedia infobox that entity
  queries got, which mcp-searxng shows to agents. `setup.sh` rewrites
  `settings.local.yml` from the template; an app that mounts its own
  settings should set the three inactive too, or set a contact URL.
- Bitwarden CLI 2026.11.0 → 2026.11.1 in the broker image. Buzz CLI
  0.5.20 → 0.5.30 (`BUZZ_CLI_VERSION`), with its `.deb` checksum added to
  `install-buzz-cli.sh`.

## v0.3.21 — 2026-12-05

### Upgrade steps

- `git checkout v0.3.21 && scripts/setup.sh && scripts/upgrade.sh --from
  v0.3.20`, or `scripts/install.sh --version v0.3.21 --dir DIR`.
  `upgrade.sh` runs the `upgrades/v0.3.21.sh` hook, then starts the stack
  with the rebuilds and the Hermes reload it asks for.

- Vikunja keeps its account and tokens in the add-on store now. The start
  runs `./scripts/todo.sh migrate` (so do `make up`, `make ensure-local` and
  `make hermes-reload`) when `todo` is in `COMPOSE_PROFILES` or
  `VIKUNJA_LOCAL_ENABLED=1`. It moves `VIKUNJA_USERNAME`, `VIKUNJA_PASSWORD`,
  `VIKUNJA_MCP_TOKEN_RO` and `VIKUNJA_MCP_TOKEN_RW` from `.env` into instance
  `main` (`data/addons/vikunja/`), writes the proxy's login map and reloads a
  running `vikunja-proxy`, and sets the new `VIKUNJA_LOCAL_ENABLED` from
  `VIKUNJA_MCP_ENABLED`. It removes the four variables only once `main` holds
  both tokens and the password, and it is safe to repeat. Until `main` is
  stored, the bootstrap keeps the old `todos` entry, its pins and `TODOS_KEY`.
  When `.env` holds some of the four but not all, the hook reports
  `needs_user` `vikunja-main`: run `./scripts/todo.sh init`, then
  `make hermes-reload`. Without `upgrade.sh`: `./scripts/todo.sh migrate`,
  then `make hermes-reload`.

- The hook prints a notice when the install has Vikunja: Hermes' tools are
  `mcp__todos_main__*` now (see Breaking), so cron jobs, skills and prompts
  that name `mcp__todos__*` need the new names.

- With `ACTUAL_MCP_ENABLED` on, the hook rebuilds `actual-mcp-rw` and
  `actual-mcp-ro`, whose launcher now passes over shared budgets. With
  `EMAIL_ENABLED` or `EMAIL_DRAFTS_ENABLED` on, it rebuilds `email-indexer` or
  `email-outbox` for the mail config reader change. Without `upgrade.sh`:
  `docker compose up -d --build` with those services.

- If you run your own compose overrides for the bootstrap services or
  `vikunja-proxy`, add what the stack's `docker-compose.yml` now sets: the
  bootstrap services mount `${ASSISTANT_DATA_ROOT}/addons/vikunja` read-only at
  `/bootstrap/addon-data/vikunja` and take `VIKUNJA_LOCAL_ENABLED` (default
  `0`; when it is unset, instance `main` isn't registered), and
  `vikunja-proxy` mounts `${ASSISTANT_DATA_ROOT}/addons/vikunja/proxy`
  read-only at `/etc/nginx/vikunja`. The hook reports `needs_user`
  `vikunja-env-override` for an override (`COMPOSE_FILE` entries and
  `docker-compose.override.yml`) that still sets one of the removed
  `VIKUNJA_*` variables.

### Breaking

- Hermes' Vikunja server is `todos-main` now, not `todos`, so its tools are
  `mcp__todos_main__*`, and its key in each profile's `.env` is
  `TODOS_MAIN_KEY`, not `TODOS_KEY`. The bootstrap removes
  the old `todos` entry, its pinned tools and `TODOS_KEY` from every profile.

- `VIKUNJA_USERNAME`, `VIKUNJA_PASSWORD`, `VIKUNJA_MCP_TOKEN_RO`,
  `VIKUNJA_MCP_TOKEN_RW` and `VIKUNJA_MCP_URL` are gone from `.env`, the
  `.env.example` and the bootstrap services' environment. `VIKUNJA_USERNAME`
  is still read to pick the account `todo.sh init` adopts when Vikunja has
  several.

- Manifests: `mcp.auth` was removed; the validator says "mcp.auth was removed
  in 0.3.21; use mcp.instances.auth". `mcp.keywords` is allowed on an `mcp`
  entry with `instances` and applies to every server under its prefix.
  `addon_manifest.py mcp-plan` prints 11 fields per line, without the
  `keysrc`, `keyenv`, `header` and `scheme` columns; an adapter that reads it
  by position needs the shorter shape.

`budget.sh`, `crm.sh`, `todo.sh` and `vault.sh` follow one host script
protocol ([docs/extending.md#json-lines](docs/extending.md#json-lines)),
implemented in `scripts/lib/json-lines.sh`. A script that reads their `--json`
output needs these changes:

- `budget.sh budgets --json` prints one line,
  `{"phase":"done","budgets":[{"sync_id","name","encrypted"}]}`, in place of
  one `{"phase":"budget",...}` line per budget plus a bare done line.
- `budget.sh status --json` prints one line,
  `{"phase":"done","instances":[{"slug","access","state"}]}` (`"instances":[]`
  when none), in place of one `{"phase":"budget",...}` line per row.
- `vault.sh status --json` prints one line,
  `{"phase":"done","accounts":[...],"signer":"<state>"}`, in place of one line
  per account plus a `{"signer":...}` line. Rows keep their fields.
  `sync --json` prints `{"phase":"done","synced":[...]}` (plus `busy` and
  `reason` when set) in place of the broker's bare object, and
  `requests --json` prints `{"phase":"done","pending":[...],"recent":[...]}`.
  `prepare --json` ends with `{"phase":"done"}`; it printed nothing.
  `todo.sh prepare --json` and `migrate --json` end with
  `{"phase":"done"}` too.
- `crm.sh key create|revoke|list` and `todo.sh key create|revoke|list` take
  `--json`. `create --json` prints `{"phase":"done","id","token"}` (was
  `{"id","token"}`); without `--json` it prints the token alone on stdout.
  `list --json` prints `{"phase":"done","keys":[...]}` (was one line per key;
  entries are `{"id","name","revoked"}` for crm.sh and `{"id","name"}` for
  todo.sh); without `--json` it prints `id name` per line. `revoke --json`
  prints `{"phase":"done"}`. The `share.memberKeys` argvs in
  `addons/twenty/addon.json` and `addons/vikunja/addon.json` pass `--json`.
- Every error line is
  `{"phase":"error","error","step","message","logTail"}`: `step` is the setup
  step that failed, or `null`; `logTail` is an array, empty where the script
  keeps no log. Key command errors used the `{"error","message"}` shape on
  stdout and now use this one. A message is cut at 500 bytes, a tab in it
  becomes a space and other control characters are dropped.
- `setup` lines in `crm.sh` and `todo.sh` carry `step`. `todo.sh init --json`
  now prints setup lines (steps `migrate`, `account`, `tokens`, `store`,
  `proxy`) before its done line; `todo.sh connect` steps are
  `check-token-rw`, `check-token-ro`, `check-tools-ro` and `check-tools-rw`,
  and `crm.sh connect` steps are `check-key-rw`, `check-key-ro` and
  `check-tools`.
- Error renames: `bad_value` is `bad_input` (the `instances.errors` lists of
  Twenty and Vikunja are renamed too, so `addon.sh connect twenty|vikunja`
  with bad input exits 2, not 4); `bad_access` is `bad_input` (`budget.sh
  access`); `unreachable` is `server_unreachable`; `no_permission` is
  `no_access`; `failed` is `command_failed`; a missing instance in
  `todo.sh key` is `not_found`, not `bad_input`; `budget.sh` stdin that is
  unreadable or not an object is `bad_input`, not `not_found`.
- Exit codes follow the error name: 2 for `bad_input`, `bad_slug`, `exists`,
  `not_found`, `not_allowed` and `use_addon_sh`; 3 for `missing_settings`; 1
  for `busy` and `compose_failed`; 4 for every other name. Scripts that exited
  1 for other failures now exit 4 (or 2 or 3 for the names above), including
  usage errors. `coding-root.sh` `owner_mismatch`, `backup.sh`
  `stack_running` and `sessions.sh` `hermes_not_running` exit 4, not 1.
- Unknown commands and options under `--json` print a `bad_input` error line
  and exit 2 in `budget.sh`, `crm.sh`, `todo.sh` and `vault.sh`, wherever
  `--json` sits in the arguments. Each script rejects `--json` on commands
  that print no done line with `bad_input`, exit 2: `vault.sh` on `init`,
  `open`, `backup`, `restore`, `up-hook`, `pre-up`, `api-token`,
  `reload-plugins` and help; `budget.sh` on `open`, `ensure`, `connect-cli`,
  `disconnect-cli` and help; `crm.sh` on `add`, `remove`, `access`, `open`,
  `login-link`, `mode`, `ensure`, `grant-admin` and help; `todo.sh` on `open`
  and `ensure`. An option given without its value is `bad_input` in `crm.sh`,
  `todo.sh` and `vault.sh`.
- Without `--json`, a usage error (unknown command or option, no command) exits
  2 in all four scripts; `vault.sh` and `budget.sh` exited 1, and `todo.sh`
  with no command exited 0.
- Human-mode progress moved from stdout to stderr in the four scripts: `[crm]`,
  `[todo]`, `[vault]` and `[budget]` log lines, the `Connected` and
  `Disconnected` lines of `budget.sh` and `crm.sh`, and twenty_admin.py's
  progress lines under `crm.sh`. Warnings read `[PREFIX] warning: text`, and
  failures print `[PREFIX] ERROR: text`. Results (a token, a URL from `open`,
  `sync` and `requests` text) stay on stdout.

### New optional `.env` keys

- `VIKUNJA_LOCAL_ENABLED` (profile `todo`) runs the bundled Vikunja and
  `vikunja-proxy`; `VIKUNJA_MCP_ENABLED` (profile `todo-mcp`) registers
  instances and starts nothing. `setup.sh` sets the first from the second on
  an existing `.env`, and `--todo` sets both. The add-on's `local` setting
  (default true) owns the first flag once stored, so `addon.sh enable vikunja`
  starts the bundled server as before.

### Changes

- `setup.sh` writes `FLAG=0` for add-on flags that are absent from `.env`,
  from the manifests: `ACTUAL_HOST_PORTS_ENABLED`, `BITWARDEN_ENABLED`,
  `BITWARDEN_LOCAL_ENABLED`, `DETECTOR_ENABLED`, `DETECTOR_AGENT_ENABLED`,
  `EMAIL_ENABLED` and `EMAIL_DRAFTS_ENABLED` were not written before. If you
  added one of those profiles to `COMPOSE_PROFILES` by hand,
  `sync-profiles.sh` now warns that the profile is in `COMPOSE_PROFILES` but
  its flag is not 1. It removes nothing.

- The client gateway's `compose/client-gateway/ACP.md` now documents what
  `session/list` already does: it ignores `cwd` and `cursor`, returns no
  `nextCursor`, asks Hermes for 200 sessions and then hides every session whose
  stored source is not empty or `"boundary"` (a `session/new` `_meta` `source`
  sets it), so the reply can be short while more exist. `schema/stack.json` now describes the extensions the gateway sends:
  `tool.generating`, `title` on session setup `_meta`, `failureReason` and
  `type` in error data, and the response `_meta` keys `queued`, `usage`, `cwd`,
  `messagesOmitted`, `preview` and `messageCount`. Nothing on the wire changed.
- `data-dir.sh migrate <to>` copies from the root the stack uses: an exported
  `ASSISTANT_DATA_ROOT` when set, else the one in `.env`. It used to read
  `.env` only. `migrate <from> <to>` is unchanged.
- `messages_search` with `unread_only` counts only unread messages from other
  people, as `messages_status` and `messages_chats` do; before, unread event
  and unsent rows raised its `total` above `messages_status`'s `unread`.
- `messages_chats` and `messages_search` answer a negative `offset` with
  `{"error": "offset must be a non-negative integer"}`. Before,
  `messages_chats` returned chats from the end of the list and
  `messages_search` treated it as 0.
- `HERMES_KANBAN_GUARDS` now turns the kanban guards off for `false`, `no`
  and `off` as well as `0`, in any case and with surrounding spaces, like the
  stack's other flags. Before, only `0` did; any other value left them on.
  Unset or empty still means on.

- `make doctor` reports an empty or quoted-empty `BUZZ_PRIVATE_KEY` in a Buzz
  agent profile as needing a real key, as it already did for `CHANGE_ME`;
  before, `BUZZ_PRIVATE_KEY=""` passed.

- `agent-attach-buzz.sh` passes `BUZZ_RELAY_URL` to the hermes container
  unchanged when there is no host `buzz` binary, so it joins channels and sets
  the display name on the same Buzz community as the profile. It used to
  rewrite `localhost` and `127.0.0.1` to `host.docker.internal`, which Buzz
  treats as another community.

- `buzz-relay.sh status` and `start` check the port in `BUZZ_RELAY_URL`
  (3000 when it names none) instead of always 3000.

- `buzz-admin.sh` reads `DATABASE_URL`, `REDIS_URL`, `BUZZ_RELAY_PRIVATE_KEY`
  and `RELAY_URL` from the Buzz checkout's `.env` instead of sourcing the
  file, so other keys in it no longer reach `buzz-admin`. Export any other
  variable `buzz-admin` needs before running it.

- `addon.sh connect actual --instance <slug> --endpoint <url> --json`
  registers a budget another stack shares, as for Twenty (CR 0052 R1, #60).
  stdin takes `ro`, and `rw` for `write`; they are stored as
  `secrets/<slug>.endpoint_ro` and `endpoint_rw`, and the entry sends
  `Authorization: Bearer <key>`. A profile gets `rw` only where the
  instance's `bind` gives it `rw`, so pass `bind` for a write share.

- `connect --endpoint` accepts `bind` on stdin, for any add-on.

- An endpoint instance's stored `access` caps its level for every add-on, not
  only for add-ons whose `mcp.instances.access` reads a setting named
  `access`. Twenty's behaviour is unchanged.

- `addon.sh instances <id> --json` gives an endpoint instance its stored
  `access`, and `levels` follow the member's stored keys rather than the
  provider's share tokens.

- Actual's MCP launcher, `budget.sh status` and `make doctor` pass over shared
  budgets.

- Vikunja is an instance add-on like Twenty. Each instance is one Hermes
  server, `todos-<slug>`; the bundled Vikunja is instance `main`.
  `addon.sh connect vikunja --instance S` takes `url`, `access`, `local`,
  `token_ro` and `token_rw` as JSON on stdin, checks each token with an MCP
  `initialize` at `<url>/api/v2/mcp` and its tool list, and stores nothing on
  failure: `bad_input`, `local_mismatch`, `local_off`, `missing_token`,
  `login_refused`, `no_mcp`, `server_unreachable`, `timeout`,
  `ro_can_write` (the read-only token lists write tools) or `rw_cant_write`
  (the read/write token lists none). `disconnect` of `main` notes that the
  account and its lists stay on the bundled server.

- `vikunja-proxy` reads the login for `/login-local` from
  `data/addons/vikunja/proxy/login-map.conf`, mounted read-only, instead of
  from environment variables. `/login-local?instance=<slug>` selects a line;
  only the default and `main` have one, and an unknown value answers 503.

- Vikunja can be shared through Boundary: the manifest's `share` block maps
  `read` to `token_ro` and `write` to `token_rw` and forwards `POST` only,
  because Vikunja 2.8.0's MCP endpoint keeps no session, answers `GET` and
  `DELETE` with 405, and replies as `text/event-stream`.
  `todo.sh key create --name N --access read|write`, `key revoke --id ID` and
  `key list --name N` (each with `--slug S`, `--json` and, for a remote
  instance, `--owner-stdin`) manage one person's token, titled
  `member:N:ro` or `member:N:rw`. `revoke` refuses tokens whose title doesn't
  start with `member:`. Their output and errors follow the host script
  protocol (see Breaking).

- `make doctor` checks each profile's `todos-*` entries for a header that
  references `<NAME>_KEY` and the key in the profile's `.env`, warns on a
  leftover `todos` entry or `.env` variables `todo.sh migrate` should move,
  fails when `api-server` holds an instance's read/write token, and compares
  `VIKUNJA_LOCAL_ENABLED` with profile `todo` and `VIKUNJA_MCP_ENABLED` with
  `todo-mcp`.

- `bitwarden-setup admin-token` and `tls` without `--dir` name the directory
  they wrote to (`/local`, or `/local/tls`) when a write fails, instead of
  "None". Exit codes and other output are unchanged.

## v0.3.20 — 2026-12-03

### Upgrade steps

- `git checkout v0.3.20 && scripts/setup.sh && scripts/upgrade.sh --from
  v0.3.19`, or `scripts/install.sh --version v0.3.20 --dir DIR`.
  `upgrade.sh` runs the `upgrades/v0.3.20.sh` hook, then starts the stack
  with the rebuilds and the Hermes reload it asks for. No `.env` key changes.

- Both Hermes bootstraps run again on the start, for the new overlays (vault
  prompts on the dashboard socket, `tool_search` keywords, flat-args tool
  calls), the key file's move to `/bootstrap/profile.env`, and
  `dashboard.ws_ping_timeout`. Without `upgrade.sh`: `make hermes-reload`.

- With `client-gateway` in `COMPOSE_PROFILES`, the hook rebuilds
  `client-gateway` for its new upstream connection. Without `upgrade.sh`:
  `docker compose up -d --build client-gateway`. An app that starts the
  gateway some other way rebuilds it the same way.

- With `ACTUAL_MCP_ENABLED` on, the hook rebuilds the Actual MCP image so
  the launcher knows the `share` field and the loopback fronts. Without
  `upgrade.sh`: `docker compose up -d --build actual-mcp-rw actual-mcp-ro`.

- When `docker-compose.override.yml` or a file in `COMPOSE_FILE` still
  mounts the bootstrap key file at `/bootstrap/api-server.env` or
  `/bootstrap/browser.env`, or sets `BOOTSTRAP_API_ENV`, the hook reports
  `bootstrap-key-mount`: mount it at `/bootstrap/profile.env` instead (see
  Changes).

### Changes

- The client gateway opens its websocket to the Hermes dashboard on a new TCP
  connection instead of the login request's keep-alive connection. On the
  reused connection, uvicorn could close the websocket 5 s after it opened,
  ending a turn in progress with "Hermes restarted during the turn".
- Actual budgets can be shared from the host. `addon.sh configure actual
  '{"host_ports": true}'` then `enable` starts `actual-mcp-ro-share` and
  `actual-mcp-rw-share` on `127.0.0.1:ACTUAL_MCP_RO_PORT` and
  `ACTUAL_MCP_RW_PORT`; each answers 401 without its server's bearer token and
  forwards the rest to that server. The new `prepare` hook writes the tokens
  (`<data root>/addons/actual/share/{ro,rw}.token`, 0600) and picks free ports
  when `.env` sets none, never changing existing ones. `addon.sh list --json`
  reports `hostPorts` (port and token file per level), and `addon.sh secret
  actual --instance S --level ro|rw` prints a token. The fronts mount the
  `share/` folder read-only, so a missing token stops the front with an error
  line instead of Docker creating a folder; `make up` and `make ensure-local`
  (`budget.sh ensure`) create `share/` and, with the gate on, write missing
  tokens, which covers `configure` on an already enabled add-on. On Linux that
  needs the uid 1000 user, like the connected budgets' secrets. Setting
  `host_ports` to `false` takes effect at the next `enable`: until then the
  fronts keep running, `enable` or `disable` stops them, and `list --json`
  and `instances --json` already report them as off. The `Bearer` scheme name
  is case-insensitive. See [docs/budget.md](docs/budget.md#sharing-a-budget).

- An Actual instance can carry `share: "rw"` (`addon.sh configure actual
  --instance S '{"share": "rw"}'`, cleared with `null`): the read-write server
  serves that budget without any profile getting write access. `share` is a
  stack-owned instance field like `bind`, so a manifest may not declare a
  setting with that name, and it's refused on add-ons whose URL doesn't
  depend on the level (Twenty). `share: "rw"` makes the budget reachable
  read-write at `http://actual-mcp-rw:3000/<slug>/mcp` from inside `hermes`, so
  with `HERMES_TERMINAL_BACKEND=local` a profile with a shell tool can write to
  it with curl even though no profile is registered rw.

- `addon.sh instances --json` lines end with `urls`, `{"ro": ..., "rw": ...}`.
  For Twenty and endpoint instances both equal `url`, and nothing else in the
  line changes. For Actual each is that server's loopback front, `null` when
  not published, while `ACTUAL_HOST_PORTS_ENABLED` is off or, for `rw`, when
  the budget isn't served read-write; `url`
  is the entry for the instance's own level, so it is no longer always
  `null`.

- Manifests: `share.auth` (`{header, scheme, tokens}`, a token file per level
  for add-ons without `mcp.instances.auth`) and `share.listen` (the service
  whose published port serves each level). Actual now has a `share` block.

- `crm.sh key create|revoke|list --slug S --owner-stdin` reads the hosted
  workspace owner's login as one JSON object, `{"email": "...", "password":
  "..."}`, from stdin and ignores `TWENTY_OWNER_EMAIL` and
  `TWENTY_OWNER_PASSWORD`. The login reaches `twenty_admin.py` through a pipe,
  so it is never in a command line, a process environment or the helper
  container's environment. `--owner-stdin` with `--slug main`, an empty stdin,
  or anything other than that object is a `[crm] ERROR:` usage error, exit 1.
  Output and exit codes are otherwise those of the environment form, which
  still works.

- `scripts/status.sh --json` reports the container engine as
  `host.engine_kind`: `docker-desktop`, `docker-engine`, `podman-machine`,
  `podman-rootful`, `podman-rootless`, or `unknown` when the engine is down
  or can't be identified. See "Stack status" in
  [docs/extending.md](docs/extending.md).

- Todo lists (Vikunja): `projects_create` is pinned on the read/write
  profiles (`default`, `browser`), so an agent asked for a new project has the
  tool without a `tool_search`. `api-server`'s pins are unchanged.

- Todo lists (Vikunja): the `vikunja` service caps its database pool at 8
  open and 4 idle connections (`VIKUNJA_DATABASE_MAXOPENCONNECTIONS`,
  `VIKUNJA_DATABASE_MAXIDLECONNECTIONS`), below the `svc_vikunja` role's
  `CONNECTION LIMIT 10`. With the default pool of 100, Vikunja's hourly cron
  jobs went past the limit and the process exited with SQLSTATE 53300 at the
  top of every hour. Takes effect when `vikunja` is recreated.

- `tool_search` reads `mcp_servers.<name>.search_keywords`, a new overlay
  (`patch-tool-search-keywords.py`). The bootstrap writes it from an add-on
  manifest's new `mcp.keywords` field, a map from a tool-name glob to words.
  Vikunja's adds "vikunja" to every `todos` tool, "list" to the project tools
  and "add" and "new" to the create tools, so `vikunja create project` and
  `create a new list in vikunja` find `projects_create`. Takes effect on the
  next bootstrap and `hermes` recreate.

- An `mcp_servers` entry a client writes may carry `cron_fence`. `fenced`
  keeps the server out of cron jobs without their own `enabled_toolsets`,
  whatever its address, while chats keep it. `allowed` puts an entry at a
  fenced add-on's address into those jobs when the add-on sets the new
  `permissions.cronClientAllow`; CalDAV does, so a client can let one
  calendar into one agent's scheduled jobs. `allowed` is refused, with a log
  line, at mail and Messages addresses, on entries the stack registers and
  at other add-ons; any other value fences the server. It applies at the next
  bootstrap run or `scripts/cron-fence.sh`. Entries without the key behave as
  before. See "Servers you add and cron jobs" in docs/extending.md.

- `browser_vault` `create_login` and `capture_secret` now reach a client
  that sends `prompt.submit` on the dashboard socket (`/api/ws`), such as
  Boundary: the client gets the `vault.create_login` and
  `vault.capture_secret` server requests. Before, both returned
  `prompt_unavailable` in those chats, because the stack installed its
  prompts only on the session authority's turns. A `prompt_unavailable` now
  logs one line naming the check that refused (`no_slot`,
  `no_user_can_answer` or `no_callback`) with the session id and platform.

- `patch-history-budget.py` now installs `gateway_overlay_kit.py` beside
  `history_budget_hook.py`, as the client context, turn speaker and gateway
  liveness patches already do. An app with its own compose file that runs the
  history budget overlay without mounting `/bootstrap/gateway_overlay_kit.py`
  gets `source missing` from it. The wire contracts are unchanged.

- `hermes-browser-bootstrap` now `extends` `hermes-api-bootstrap` in
  `docker-compose.yml` and sets only the keys that differ, so an add-on flag
  or mount is written once. Both bootstraps read their API key file at
  `/bootstrap/profile.env` (`api-server.env` and `browser.env` on the host, as
  before); `/bootstrap/api-server.env`, `/bootstrap/browser.env` and the
  browser's `BOOTSTRAP_API_ENV` are gone. A compose override that mounts the
  key file at the old paths must move it to `/bootstrap/profile.env`.

- `.env.example` no longer lists `HERMES_API_URL` or the commented
  `LIGHTRAG_KV_STORAGE`, `LIGHTRAG_VECTOR_STORAGE` and
  `LIGHTRAG_DOC_STATUS_STORAGE` lines. Nothing read them, so setting them had
  no effect; an existing `.env` that has them keeps working.

- `.env.example` no longer lists `RETRIEVER` or `SEARX_URL`. Compose has
  always set both for GPT Researcher (`SEARX_URL` from `WEB_SEARCH_URL`), so
  setting them in `.env` had no effect; set `WEB_SEARCH_URL` instead. An
  existing `.env` that has them keeps working.

- `make doctor` and `credentials.sh` treat every placeholder `setup.sh`
  replaces (`change-me*`, `change_me*`, `n8n-local-*`) as unset. Before, a
  dashboard, database or Vikunja secret like `change_me_x` passed doctor, and
  `credentials.sh` returned it. `addon.sh` and the SearXNG secret now also
  regenerate `n8n-local-*` values.

- A `tool_call` entry that puts the tool name inside `arguments`
  (`{"calls": [{"arguments": {"name": "mcp__searxng__web_url_read", "url": ...}}]}`,
  with `arguments` as an object or a JSON string) now runs the named tool
  instead of failing with "tool_call calls[0] requires a 'name'". A bridge
  tool named this way is still refused.

- `addon_cli.py plan-remove` prints only the line form `addon.sh remove
  --delete-data` reads (`service`, `volume`, `schema`, `delete`, `kept` and
  `reload` lines). The JSON object and the `--lines` flag are gone; no stack
  script used the JSON form.

- A project's `sources.yaml` is read by the stack's own parser everywhere.
  The WebUI brief prefill in the `hermes` container used PyYAML when it was
  installed, so a file using YAML beyond the documented subset could give
  different sources there than `make project-index` on the host. See
  [docs/projects.md](docs/projects.md#extra-source-directories) for the
  subset.

- `make hermes-upgrade` runs the new `scripts/hermes-upgrade.sh`, with the
  same `AGENT=` and `WEBUI=` arguments. It now adds `HERMES_AGENT_IMAGE_TAG`
  or `HERMES_WEBUI_IMAGE_TAG` to `.env` when the line is missing; before,
  a missing line was left out and the pull used the compose default without
  saying so. `BITWARDEN_ENABLED` set to `true`, `yes` or `on` now also
  rebuilds `bitwarden-signin`, which only `1` did. Host `python3` is no
  longer needed for the upgrade.

- `scripts/setup.sh` no longer writes `SIGNAL_CLI_IMAGE` into `.env`. Without
  the key, the `signal-cli` service uses the compose default, which moves
  with each pin bump. An install that already has the line keeps it, and
  that value still overrides the default; delete the line to follow the
  compose pin.

- The `hermes` container writes `dashboard.ws_ping_timeout: 120` into the
  default profile's `config.yaml` where the key is unset (was Hermes' 20 s).
  A busy dashboard no longer closes client-gateway and Boundary websockets
  mid-turn. Takes effect on the next Hermes start. See
  [docs/hermes.md](docs/hermes.md#dashboard-websocket-ping).

- `make agent-create` and `scripts/agent-attach-buzz.sh` stop with an error
  naming `data/hermes/agents/registry.json` when that file is not valid JSON,
  and leave it as it is. They used to start a new empty registry, dropping
  every other agent's entry and Buzz pubkey. Registry writes now replace the
  file atomically.

- `make crm-add`, `make vault-add` and `make project-index` pass `--force`
  only for `FORCE=1`, as `make budget-connect` already did. Any non-empty
  value, `FORCE=0` included, used to force.

- `scripts/setup.sh` reads `TWENTY_MULTIWORKSPACE` with the same rule as
  `crm.sh` (`1`, `true`, `yes` or `on`, any case). `on` and `True` used to
  give `TWENTY_MULTIWORKSPACE_BOOL=false` from setup.sh and `true` from
  crm.sh.

- `make up` and `make ensure-local` create the hermes-worker SSH key
  (`compose/hermes/worker/ssh/id_ed25519`, which `terminal-ssh.yml` mounts)
  when it is missing. Only `scripts/setup.sh` used to create it.

- `scripts/sessions.sh --help` prints the whole JSON-lines description, from
  `renamed_ids` on, and the error codes; it stopped partway through.
  `scripts/backup.sh --help` now includes its `--plan` lines.

## v0.3.19 — 2026-11-25

### Upgrade steps

- `git checkout v0.3.19 && scripts/setup.sh && scripts/upgrade.sh --from
  v0.3.18`, or `scripts/install.sh --version v0.3.19 --dir DIR`.
  `upgrade.sh` runs the `upgrades/v0.3.19.sh` hook, then starts the stack
  with the rebuilds and the Hermes reload it asks for. No `.env` key changes.

- Both Hermes bootstraps run again on the start, for the new overlays (cron
  gated sessions, kanban hold, history task ids, `session.live_turns`) and
  because they now read `LLM_MODEL`. Without `upgrade.sh`: `make
  hermes-reload`.

- An app that runs the stack from its own compose file or scripts: mount
  `compose/hermes/gateway_overlay_kit.py` at
  `/bootstrap/gateway_overlay_kit.py` beside the other overlay files, or
  `patch-client-context.py`, `patch-turn-speaker.py` and
  `patch-gateway-liveness.py` exit 1 with `source missing`. Mount the new
  overlay files too: `stack_tool_aliases.py`, and `cron_gated_sessions.py`,
  `kanban_hold.py` and `history_task_ids.py` with their `patch-*.py`.
  `docker-compose.yml` lists them all. Drop `--hermes` from `setup.sh` calls: it
  now stops with "Unknown option".

- With OpenCode on (`OPENCODE_MCP_ENABLED`), the hook rebuilds `opencode`
  and `opencode-mcp`. `opencode` now drops to `HERMES_UID:HERMES_GID`, and
  its state volumes move from `/root` to `/home/opencode`; the new entrypoint
  hands them over on the first start and keeps their contents.
  `opencode-mcp` gains `GET /tasks`, which `coding-root.sh --apply` reads.
  On Linux the hook prints a notice: files OpenCode already wrote in a coding
  root stay root-owned, and `sudo chown -R "$(id -u):$(id -g)" DIR` for each
  coding root fixes them. Without `upgrade.sh`: `docker compose build
  opencode opencode-mcp`, then `make up`.

- With Bitwarden local mode on (`BITWARDEN_LOCAL_ENABLED`), the web vault
  moves from `http://localhost:8222` to `https://vaultwarden.localhost:8222`
  (or your `VAULTWARDEN_PORT`), and the hook prints a notice saying so. Its
  certificate comes from the local CA that `make vault-init` made. A CA
  whose name constraint isn't exactly `vaultwarden.localhost` and
  `vaultwarden.vault.internal`, which is every CA made before this release,
  gets `needs_user` `bitwarden-local-ca`: run `docker compose --profile
  bitwarden-tools run --rm bitwarden-setup tls --rotate`, then `docker
  compose restart vaultwarden-tls bitwarden-broker`, replace the CA your
  browser trusts with `data/addons/bitwarden/local/tls/ca.crt`
  ([docs/bitwarden.md](docs/bitwarden.md) has the macOS command), and open
  the new address. The hook reads the CA with the host's `openssl`; without
  it, the `needs_user` asks you to rotate only if the new address shows a
  certificate error. An install that never ran `make vault-init` has no CA
  and needs nothing.

### Changes

- `patch-client-context.py`, `patch-turn-speaker.py` and
  `patch-gateway-liveness.py` also install
  `compose/hermes/gateway_overlay_kit.py`, mounted at
  `/bootstrap/gateway_overlay_kit.py`. An app with its own compose file that
  mounts overlay files one by one needs that mount, or the three overlays
  exit 1 with `source missing`. Behaviour, error codes and capability flags
  are unchanged.
- The overlay cont-init scripts (`compose/hermes/03-*.sh` to `13-*.sh`) no
  longer name their patches. Each runs its group of
  `compose/hermes/overlays.list` through `compose/hermes/run-overlays.sh`, so
  Hermes needs two more mounts: `overlays.list` at `/bootstrap/overlays.list`
  and `run-overlays.sh` at `/bootstrap/run-overlays.sh`. An app with its own
  compose file that mounts overlay files one by one needs both, or every
  overlay is skipped with a `warn:` line in the boot log. The cont-init file
  names, the overlays and their order are unchanged.
- Synced coding roots (CR 0046 R1, R2): `scripts/coding-root.sh add
  --container-path PATH --id ID [--json]` creates
  `<data root>/coding-roots/ID/` and binds it at `PATH` on the terminal
  service and `opencode`, for a client that syncs a copy of its own folder to
  this host. `list --json` and `remove --id ID [--delete-folder] --json` go
  with it. The registry is `<data root>/coding-roots/roots.json`;
  `CODING_EXTRA_ROOTS` holds the container path. `backup.sh` leaves
  `coding-roots/` out. See docs/opencode.md#synced-roots.
- Applying a coding root change (CR 0046 R3): `--apply [--force]` on every
  `coding-root.sh add` and `remove` form recreates the terminal service,
  `hermes`, `opencode` and `opencode-mcp`. It first reads running coding tasks
  from `opencode-mcp`'s new `GET /tasks` and live chat turns from the new
  `session.live_turns` gateway method; when either is non-empty, or the tasks
  are unreadable, it stops with `busy` and writes nothing, unless `--force`.
  Live turns that can't be read (hermes stopped, or an image without the
  method) don't block; the JSON reports `liveTurns: null` and a
  `liveTurnsReason`. The `--json` done line adds `recreated`, `interrupted`
  and `liveTurnsReason`. The plain `add DIR` and `remove DIR` forms now print
  a done line with `--json`. Rebuild `opencode-mcp` (`docker compose build
  opencode-mcp`) before using `--apply`, or it reports `busy` (cannot read
  the tasks); recreate `hermes` so live turns are read.
  See docs/opencode.md#applying-a-root-change.
- Changes in a synced coding root (CR 0046 R4): `scripts/coding-root.sh
  changes --id ID [--since CURSOR] [--exclude-dir NAME]... --json` lists the
  files created, changed or deleted since a cursor, with size, mtime and
  SHA-256, and a new cursor; without `--since`, or with a cursor the stack no
  longer has (`"reset": true`), it lists every file. It is a scan, not a
  watcher: each call compares size, mtime, ctime and inode with the stored
  manifest and hashes only what moved. Manifests live in
  `<data root>/coding-roots/ID.manifest/`, the two newest kept. Symbolic
  links are listed with `link: true` and not followed. `add` now refuses IDs
  ending in `.manifest`. See docs/opencode.md#changes-in-a-synced-root.
- `session.live_turns` on the dashboard gateway (gateway liveness overlay):
  every live session with a turn in progress, as `session_id`, `status`,
  `turn_started_at` and `idle_s` only: no titles, previews or session keys. `gateway.capabilities` adds
  `session_live_turns: true`.
- `coding-root.sh` add and remove hold the config lock, and their errors exit
  2 (bad input) instead of 1. Its mount edits use the Hermes image's python3
  when the host has none.
- OpenCode runs as `HERMES_UID:HERMES_GID` instead of root. On a Linux host,
  files the coding agent wrote through OpenCode were owned by root, and the
  host user could not change or delete them without sudo. Its state volumes
  move from `/root` to `/home/opencode` inside the container and are handed to
  that uid on the first start, keeping their contents. Rebuild the
  image (`docker compose build opencode`). Files OpenCode already wrote stay
  root-owned; on Linux, `sudo chown -R "$(id -u):$(id -g)" DIR` for each
  coding root fixes them.
- `make coding-root-remove DIR=...` (`scripts/coding-root.sh remove DIR`)
  takes an extra coding root back out of `CODING_EXTRA_ROOTS` and the
  override's binds. The folder stays. Removing a path that isn't an extra root
  exits 0 and says so.
- The recreate command `coding-root.sh add` prints, and the `needs_access`
  hint, now include `hermes`. `CODING_EXTRA_ROOTS` feeds
  `HERMES_WRITE_SAFE_ROOT` on `hermes`, so without that recreate a new root
  stayed unwritable through Hermes' `write_file` and `patch`.
- Project indexes refresh themselves (#43). A generated `INDEX.md` (one with
  `.index-manifest.json` beside it) is rewritten by the WebUI brief prefill on
  a turn in that project when all its sources are inside the project, and by
  the new `scripts/project-index-refresh.sh`, which `scripts/up.sh` runs
  before each start. A client that starts the stack with `docker compose up`
  directly can run that script (`--json` prints one object with `refreshed`,
  `fresh`, `hand_written`, `failed`, and `error` when it couldn't run); it
  always exits 0. An `INDEX.md` without a manifest is now treated as
  hand-written: `make project-index` refuses to replace it (exit 3) unless
  given `FORCE=1`, `make project-index-check` reports it as not checked with
  exit 0, and nothing refreshes it. `make project-init` writes the first
  index, and the template no longer ships `INDEX.md`; a project still holding
  the old template's placeholder `INDEX.md` counts as generated and gets
  indexed on its next refresh. `make doctor` reports
  project indexes in one line and warns only when an index can't be built.
  New `scripts/project-index.py --refresh-all DIR` and `--check-all DIR`.
- The project indexer no longer walks into `node_modules/`, or into the
  `data/` folder of a checkout of this stack (`docker-compose.yml` beside
  `data/hermes/`). A `sources.yaml` that names a whole stack checkout as an
  extra source put Hermes state (cron output, logs, pastes) into `INDEX.md`,
  with each file's first heading. Such an index loses those rows on its next
  refresh.
- Bitwarden local mode: the web vault is now
  `https://vaultwarden.localhost:8222`, served by `vaultwarden-tls`, because
  the web vault bundled with Vaultwarden 1.37.5 refuses plain-HTTP servers,
  `localhost` included, and registering the owner failed with "Insecure URL
  not allowed". It has a name of its own so it shares no cookies with other
  apps on `localhost`. Vaultwarden no longer publishes a port, and its
  `DOMAIN` is the https address. The local CA and server certificate cover
  exactly `vaultwarden.vault.internal` and `vaultwarden.localhost`, and
  `make vault-init` prints how to trust the CA in the browser before you
  register, plus an `/etc/hosts` line when `vaultwarden.localhost` does not
  resolve to this machine. A CA for any other names is refused: run
  `docker compose --profile bitwarden-tools run --rm bitwarden-setup tls --rotate`,
  restart `vaultwarden-tls` and `bitwarden-broker`, and trust the new
  `ca.crt`.
- A fresh install no longer needs `docker compose run --rm hermes setup`.
  On an empty `data/hermes/` the bootstrap seeds the image's default config,
  and it now sets `model.provider: custom` on every profile and fills
  `model.default` from `LLM_MODEL` wherever it is still the image's
  placeholder (`anthropic/claude-opus-4.6` on v0.23.2). A model picked with
  `make model-use`, the wizard or by hand is kept. `hermes-api-bootstrap`
  and `hermes-browser-bootstrap` now receive `LLM_MODEL`. Installs that ran
  the wizard already have `provider: custom` and see no change.
- `POST /runs/{run_id}/terminate` on the kanban dashboard takes `hold:
  true`: one transaction moves the task to a sticky `blocked` and ends the
  run, then the worker is stopped, so the dispatcher can't start the task
  again before an operator unblocks it. The run ends with outcome `blocked`, and its
  metadata and the `blocked` event carry `operator_stop: true` and the
  reason. Without `hold`, terminate still returns the task to `ready`.
  (Boundary CR 0005 R2)
- `kanban_create` tool rows in `session.history` and resume transcripts
  carry `result: {"task_id": "t_…"}` when the call filed a task. No other
  tool row gets `result`. (Boundary CR 0005 R3)
- `bootstrap-buzz.sh` now writes the default `BUZZ_RELAY_URL` when `.env` has
  `BUZZ_RELAY_URL=""` (quoted empty). It used to keep the empty value.
- A cron fire that a gate skips (monitor output unchanged, `wakeAgent: false`,
  an empty payload, a blocked prompt) no longer leaves an empty, untitled
  session in `session.list`. Its session is titled like a finished run,
  hidden and ended with `end_reason: cron_skipped`; `include_hidden: true`
  still lists it. (Boundary CR 0033 R1)
- `prompt.submit` on a resumed session whose source is `cron` answers error
  4087 with the `cron_session_read_only` text and `error_surface`, and
  stores no message. (Boundary CR 0033 R2)
- `addon.sh run email status` prints one JSON object with `last_indexed`,
  the message count, each configured account's count and failure code from
  the last pass (4 or 5, else null) and the accounts left out of the passes
  with their reasons. It runs in `email-indexer` and reads the index
  read-only. (Boundary CR 0031 R1)
- `addon.sh run email mailboxes` prints `{"error","message"}` on stdout when
  it fails: `login_refused`, `password_missing`, `server_unreachable`,
  `server_error`, `bad_config` or `failed`. `addon.sh` still exits 4.
  `mail-index.py mailboxes --json-errors` prints the same, and `--account`
  logs in to that IMAP account only. (Boundary CR 0031 R2)
- A pass where every email account fails creates an empty index to record
  the failures when there's none yet, so a first pass with a refused password
  shows in `mail_status` as `failed_accounts`. `last_indexed` stays null.
- Twenty's manifest `share` block names `crm.sh key create`, `revoke` and
  `list` in `memberKeys` and sets `handout: true`, so a provider granting
  access mints a key per person and level. (Boundary CR 0025 R1, R3)
- `crm.sh key create --name N --access read|write`, `key revoke --id ID` and
  `key list --name N --json` mint, revoke and list one person's Twenty API key
  on the local instance (`--slug main`) or a hosted workspace (another slug,
  owner login from `TWENTY_OWNER_EMAIL` and `TWENTY_OWNER_PASSWORD`). `create`
  prints `{"id","token"}`; a failure is one `{"error","message"}` line and exit
  4 (`login_refused`, `ambiguous_workspace`, `no_permission`, `unreachable`,
  `no_role`, `not_found`, `failed`, `local_off`). `revoke` succeeds on a key
  that is already revoked. A local workspace under another slug also needs the
  owner variables and a running local Twenty. Boundary runs it directly. (Boundary CR 0025 R1, R3)
- `addon.sh instances <short-id> --json` prints each instance's MCP URL as the
  host reaches it, auth header and scheme, trust, and which of `ro` and `rw`
  have a key; `addon.sh secret <short-id> --instance <slug> --level ro|rw`
  prints one key, for add-ons with a `share` block only, and logs nothing.
  For a provider's sharing gateway on the host. (Boundary CR 0044 R2)
- Agent contract: `instances-plan` lines gain a fifteenth field, `trust`, which
  is `untrusted` for an instance whose stored trust is `untrusted` and empty
  otherwise; fields 1-14 are unchanged. The Hermes bootstrap sets
  `trust: untrusted` on that instance's `mcp_servers` entry, so Hermes asks
  before each call that is not read-only, and removes the key when the
  instance is trusted again. Instances without `trust` register as before.
  (Boundary CR 0044 R4)
- `addon.sh configure --instance` accepts `trust` (`trusted` or `untrusted`), a
  stack-owned instance field stored beside `bind`. Instances without it stay
  `trusted`. (Boundary CR 0044 R3)
- Add-on manifests take a `share` block (Boundary CR 0044 R1): the levels an
  instance can be shared at, the credential each uses, and the methods, path,
  query parameters and headers a provider's gateway may forward.
  `addon.sh list --json` includes it. Twenty declares one with `read` and
  `write`. Manifests may no longer declare an instance setting named `trust`
  or `endpoint`; no built-in add-on did. See `addons/README.md`.
- `addon.sh connect <short-id> --instance <slug> --endpoint <url>` registers an
  instance of an add-on with a `share` block by its MCP endpoint, without the
  add-on's connect hook or check. It replaces Boundary CR 0025 R2 (`crm.sh add
  --no-check`), which won't be built. An endpoint instance registers while the
  add-on is off, and `disconnect` skips the add-on's disconnect hook for it.
  A shared instance never reaches cron or the `api-server` profile unless its
  `bind` names `api-server`.
  (Boundary CR 0044 R3)
- `scripts/cron-fence.sh [--profile NAME]` reruns only the bootstrap's cron
  fence on a running install (Boundary CR 0036 R1). Run it after adding or
  removing MCP servers in a profile's `config.yaml`: until the fence runs
  again, an added server is missing from cron jobs without their own
  `enabled_toolsets`, and removing the only server on the pinned list gives
  those jobs every enabled server. Hermes needs no restart. See
  [docs/extending.md](docs/extending.md#servers-you-add-and-cron-jobs).
- The cron fence matches add-ons whose MCP entries come from instances by URL
  as well as name. Any entry at `http://caldav-mcp:8080/mcp` is now kept out of
  cron, so Boundary's `calendar-<slug>` entries leave cron jobs without their
  own `enabled_toolsets` at the next bootstrap run, as the stack's
  `caldav-<slug>` entries already did. A job that names one in its own
  `enabled_toolsets` still gets it.
- Hermes-side flags take the add-on manifest's spellings: `1`, `true`,
  `yes` or `on`, in any case, with spaces at either end ignored. The bootstrap
  (`WEB_BROWSER_ENABLED` and the other flags it reads), the Buzz relay proxy
  (`HERMES_BUZZ_ENABLED`) and `sync-profiles.sh` used to differ, so
  `WEB_BROWSER_ENABLED=on` added the web-browser profile but left
  `browser.cdp_url` unwritten, and `HERMES_BUZZ_ENABLED=on` skipped the relay
  proxy. `HERMES_BROWSER_AUTO_TITLE` also takes `on` and `off`. Values that
  were on stay on.
- `make mail-drafts`, `mail-drafts-watch` and `mail-drafts-doctor` take
  `MAIL_DRAFTS_DIR` from `.env`, as compose, `setup.sh` and `doctor.sh`
  already did. Before, they used `./data/mail-drafts` unless the variable was
  exported in the shell, so with a custom folder the host helper missed the
  drafts `mail-drafts-mcp` queued. A value in the shell or on make's command
  line still wins.
- `make doctor` warns about a `compose/postgres/services/<slug>.env` named
  `information_schema` or `pg_*`, which `db-provision` already skipped. Before,
  doctor only knew `agent` and `public` as reserved and reported those files as
  registered.
- `make doctor`'s Mail and Mail drafts sections word the flag lines as the
  other add-on sections do: `MAIL_MCP_ENABLED=1` and `MAIL_DRAFTS_ENABLED=1`
  where they printed the raw `.env` value (`=true`, say), and "is not 1" where
  they said "is off".
- An `ASSISTANT_DATA_ROOT` exported in the shell now wins over `.env` in every
  script and Makefile target, as it does in compose. Before, `backup.sh`,
  `corpus.sh`, `kb-eval-fixture.sh`, `project-index-refresh.sh` and the
  Makefile's data-root targets read `.env` only. Installs that don't export
  the variable see no change.
- `doctor.sh` expands a leading `~` in `MAIL_INDEX_DIR`, `MAIL_DRAFTS_DIR`,
  `MESSAGES_INDEX_DIR`, `MESSAGES_EVENTS_DIR`, `DB_DATA_DIR` and
  `TWENTY_DATA_DIR`, as `setup.sh` does, and prints those folders as absolute
  paths.
- `crm.sh key` on `main` and `crm.sh login-link` check the Twenty owner login
  as `crm.sh init` does. With both `TWENTY_PASSWORD` and
  `TWENTY_PASSWORD_FILE` in `.env`, they now stop with "set TWENTY_PASSWORD or
  TWENTY_PASSWORD_FILE in .env, not both" and exit 1; before, `key` used
  `TWENTY_PASSWORD`. A missing password file is reported as
  "TWENTY_PASSWORD_FILE (PATH) can't be read; run make crm-init" by both, and
  an empty one as "is empty" by `key` too. `crm.sh init --json` also prints
  the `[crm] server admin: running` and `done` lines on stderr, as plain mode
  does; its stdout is unchanged.
- `twenty_admin.py` no longer reads `TWENTY_GRANT_ADMIN_CMD`. Callers run
  `init --owner-only`, grant the owner server admin, then run `init`, as
  `crm.sh init` does.
- `setup.sh` no longer accepts `--hermes`, a no-op since `core` took over
  Hermes; passing it now stops with "Unknown option". Each add-on flag on
  `setup.sh` sets its `*_ENABLED` key, and `sync-profiles.sh` writes
  `COMPOSE_PROFILES` from those keys; the resulting profiles are unchanged.
- `make up`, `make ensure-local` and `scripts/up.sh` create a missing
  `compose/hermes/api-server.env` or `browser.env` with a generated
  `API_SERVER_KEY`, as `setup.sh` does, instead of copying the example and
  printing "set API_SERVER_KEY". A missing `searxng/settings.local.yml` gets
  `.env`'s `SEARXNG_SECRET` (a placeholder one is replaced in `.env`), and a
  missing `opencode/opencode.local.json` has its providers pointed at
  llm-proxy. Files that exist are left as they are.
- `scripts/data-dir.sh set` and `migrate` seed the data root's voice,
  projects and memory READMEs, `memory/INDEX.md` and the memory stubs with
  the same text `setup.sh` writes, from templates in `scripts/seed/`, instead
  of shorter versions of their own. `getting-started.md` in a new corpus's
  inputs folder now has one text from `setup.sh` and `corpus.sh create`,
  listing upload, `make corpus-ingest` and the n8n scan workflow. Files that
  exist are left as they are.

## v0.3.18 — 2026-11-21

### Upgrade steps

- `git checkout v0.3.18 && scripts/setup.sh && scripts/upgrade.sh --from
  v0.3.17`, or `scripts/install.sh --version v0.3.18 --dir DIR`.
  `upgrade.sh` runs the `upgrades/v0.3.18.sh` hook, which does the steps
  below that need no person, then starts the stack with the rebuilds and the
  Hermes reload it asks for. Each backup it makes is skipped when it already
  exists, and a backup that fails stops the upgrade before the start, so
  nothing has migrated.

- Hermes Agent v0.23.2 (from v0.23.1) and WebUI 0.52.702 (from 0.52.544).
  v0.23.2 fixes GHSA-p22p-9ph6-gmrh (High): Bot Desktop inside a `docker` or
  `ssh` terminal backend could pass values from its screen `env` file to
  processes on the agent machine. When `.env` sets
  `HERMES_AGENT_IMAGE_TAG=v0.23.1` or doesn't set it, the hook stops `hermes`
  and `hermes-webui`, copies `data/hermes` to
  `data/hermes.bak-<date>-pre-v0.23.2`, and moves both tags in `.env` that
  still hold the v0.23.1 / 0.52.544 values. A copy it can't make (files
  owned by root on Linux) stops the upgrade; make it yourself under that
  name and run the upgrade again. Both bootstraps run again on the start
  whatever the tag, for the overlay changes below. Then run the verification
  block in [docs/hermes-webui.md](docs/hermes-webui.md#verification); the
  hook prints a notice for it. `_config_version` stays at 53, so profiles
  are not migrated. The overlays still apply to v0.23.1, so an app that pins
  `HERMES_AGENT_IMAGE_TAG=v0.23.1` keeps working. Don't move to Agent v0.23.3
  yet: WebUI 0.52.702's release notes say it doesn't fully support v0.23.3's
  new conversation storage. Without `upgrade.sh`: back up `data/hermes` with
  `hermes` stopped, then `make hermes-upgrade AGENT=v0.23.2 WEBUI=0.52.702`.

- Image pins moved (see Changes). `.env` lines override the compose
  defaults, so the hook moves `SIGNAL_CLI_IMAGE` (setup.sh writes it),
  `N8N_IMAGE`, `MCP_SEARXNG_IMAGE`, `VIKUNJA_PROXY_IMAGE`,
  `VAULTWARDEN_TLS_IMAGE` and `OLLAMA_IMAGE` when they still hold
  v0.3.17's value. A value of your own stays, and the hook prints a notice
  naming it. n8n migrates its database on first start, forward only: with
  `AUTOMATION_ENABLED` on and the n8n image about to change, the hook stops
  `n8n` and writes its `n8n_storage` volume to
  `data/backups/n8n-before-2.48.7-<date>.tar` (tar run in place of n8n's
  entrypoint, so n8n doesn't start). It rebuilds `bitwarden-broker` (whose
  image `bitwarden-setup` shares) and `bitwarden-signin` when Bitwarden is
  on, and `opencode` when OpenCode is on.

- Twenty (`crm` profile) v2.55.0 → v2.60.3. Twenty migrates its database
  on the first start and can't go back. With `TWENTY_LOCAL_ENABLED` on, the
  hook dumps it to
  `<TWENTY_DATA_DIR>/backups/twenty-before-v2.60.3-<date>.sql` with
  `pg_dump`, starting `twenty-db` alone if it isn't running (its image
  doesn't change; `twenty-server`, which migrates, stays stopped). It skips
  the dump when that file exists or `twenty-server` already runs the new
  image, and stops the upgrade when the dump fails or comes back empty. Keep
  `TWENTY_ENCRYPTION_KEY` and `TWENTY_DB_PASSWORD` with the dump
  ([docs/crm.md](docs/crm.md#backup)). A `TWENTY_IMAGE` line that still says
  `twentycrm/twenty:v2.55.0` moves to v2.60.3. When a local workspace is
  stored, the hook reports `needs_user` `twenty-crm-init`: once the stack is
  up, run `make crm-init ROTATE=1` (it re-applies the read-only role's
  per-object permissions, see Changes, and mints new keys), then
  `make hermes-reload`.

### Changes

- The Hermes overlay scripts (`compose/hermes/patch-*.py`, apart from
  `patch-projects-library.py`) share `compose/hermes/overlay_patch.py`,
  mounted at `/bootstrap/overlay_patch.py`. An app with its own compose file
  that mounts the patch scripts one by one needs that mount and
  `/bootstrap/vault_prompt_slot.py`, or every overlay exits 1 at import.
  `patch-tool-call-flat-args` and `patch-tool-eval-trace` also install
  `compose/hermes/stack_tool_aliases.py`, mounted at
  `/bootstrap/stack_tool_aliases.py`; without that mount both exit 1 with
  `source missing`.
  Each overlay checks every anchor in every file it edits before writing
  any of them, so a moved anchor leaves Hermes as shipped.
- A missing anchor or target file exits 1 with one line,
  `[patch-NAME] anchor missing in FILE: expected …; not patched. Hermes image
  may have changed: update this patch.`, and the cont-init runner logs
  `warn: … exited 1`; the container still starts. These overlays used to
  print a skip or warn line and exit 0, so a failure now also adds the
  runner's `warn:` line: `tool-loop-notes`, `tool-loop-replay`,
  `searxng-pause-browser`, `guardrail-halt-stream`, `tool-search-visible`,
  `tool-search-always-include`, `browser-unresolvable-host`,
  `block-native-web-tools`, `tool-call-flat-args`,
  `ensure-send-message-tools`, `send-message-tool`,
  `cron-scheduler-delivery`, `browser-exec-hint`, `vault-create-login`,
  `vault-capture-secret` and the web rewrite part of `tool-eval-trace`.
  `bitwarden-signin` still exits 0 and keeps the part that applied
  (docs/hermes.md); its skip line now reads `[patch-bitwarden-signin]
  skipped: anchor missing …`.
- Applied and already-applied lines in the container log read
  `[patch-NAME] patched LABEL` and `[patch-NAME] already applied (LABEL)`;
  for example `patched: result hints in …` is now
  `[patch-browser-exec-hint] patched result hints`. On v0.23.1 and v0.23.2
  the patched files are the same as before, apart from the next item.
- `browser_vault` `create_login` and `capture_secret` install their prompts
  through one shared edit to `gateway/session_vault_prompt.py` (10 added
  lines, from 31) and `tools/vault_prompt_slot.py`. Their behaviour is
  unchanged.
- Overlay shapes for Hermes builds before v0.23.1 are removed: intent-ack's
  pre-v0.23 checks, the pre-v2026.9 loop in `text-tool-call-recovery` and
  `tool-eval-trace`, `cron-scheduler-delivery`'s older origin and Signal
  blocks and its `cron/scheduler.py` fallback, and `history-budget`'s
  `_make_agent` in `server.py`. The overlays apply to v0.23.1 and v0.23.2.
- `scripts/crm.sh`'s hook JSON lines (`connect`, `disconnect`, `init --json`)
  now escape quotes and backslashes in `message` instead of turning them into
  apostrophes. Other characters, fields and exit codes are unchanged.
- New SSH listener ([docs/ssh-listener.md](docs/ssh-listener.md)) for hosts
  a client can't reach on port 22. It runs as its own container, apart from
  the stack, and passes HyperDHT streams from allowed client keys to the
  host's sshd. Releases attach `ssh-listener.sh`, which sets it up on a host
  with no stack, and push its image to
  `ghcr.io/kaxline/sovereign-agent-stack/ssh-listener` for amd64 and arm64.
  The stack itself doesn't change.
- **OpenCode** 1.17.6 → 1.19.6, the last 1.x release, on its next
  `docker compose build opencode`. The `opencode` service now sets
  `OPENCODE_DISABLE_AUTOUPDATE=1`: 1.19.6 offers to download and install
  OpenCode 2, which converts sessions, so the Dockerfile's pin stays the only
  way to change version. The endpoints `opencode-mcp` calls answer as on
  1.17.6. OpenCode 2.x is held for a separate check.
- **mcp-searxng** 2.10.1 → 2.11.0. `searxng_web_search` with
  `categories="images"` and `result_detail="full"` now returns image
  results with their resolution and URLs; other output keeps its shape.
- **n8n** 2.47.4 → 2.48.7, the current `stable` tag. 2.48.3 fixed the
  2026-11-13 advisories, among them a custom instance role with
  user-management permissions taking over the owner account (high), and
  AWS Bedrock nodes skipping SSRF protection for custom endpoints.
- **Ollama** (`ollama` profile) 0.40.11 → 0.40.17. Since 0.40.14 the
  OpenAI-compatible endpoints keep a model's packaged sampling defaults when
  the client sends no `temperature` or `top_p`, instead of forcing 1.0, as
  `/api/chat` already did.
- **nginx** (`vikunja-proxy`, `vaultwarden-tls`) 1.30.6-alpine →
  1.30.7-alpine, for the 2026-11-18 security fixes (HTTP/2 flow-control
  overflow, use-after-free with `resolver`, and others).
- **Bitwarden CLI** (`bitwarden-broker`, `bitwarden-setup`) 2026.10.1 →
  2026.11.0. Bitwarden renamed the commercial-license zips in this release
  (`bw-linux-*` is now `bw-bit-linux-*`), so the Dockerfile's asset names
  change with the version and both SHA-256 digests. The next
  `docker compose --profile bitwarden build` picks it up.
- **signal-cli** `signal-cli-jre:v0-14-9-2` → `v0-14-10-1` (signal-cli
  0.14.10), to keep the client current with Signal's service. It fixes a race
  between stopping and starting the receive thread, accepts group invitations
  addressed to the PNI, and rotates the account's sender key when a group
  member leaves or is removed. The linked account store is read as before.
- **Twenty** v2.55.0 → v2.60.3. The upgrade jumps straight from 2.55 and
  migrated a test workspace with no failures; the server used about 815 MiB
  and the worker about 270 MiB after boot, inside the existing limits.
  `/mcp?mode=meta` still lists the same 7 tools on both keys (bare `/mcp`
  now lists 43).
- `make crm-init` now gives the Twenty read-only role a read-only
  permission on every active object, including those Twenty marks read-only
  in its own UI, and leaves read off only where the object disables it. It
  used to skip the UI-read-only objects, which on Twenty v2.60 let a
  read-only key update and delete `agentChatThreadTarget` rows. Existing
  workspaces pick this up on `make crm-init ROTATE=1`.
- `make crm-add`, `crm-remove` and `crm-access` run `scripts/addon.sh`
  (`connect twenty`, `disconnect twenty` and `configure twenty --instance`)
  and reload Hermes themselves, so no `make hermes-reload` follows them
  (`crm-add` still asks for one when it turns `TWENTY_MCP_ENABLED` on).
  `crm-add` and `crm-remove` print `[crm] Connected <slug>; Hermes entries:
  crm-<slug>` and `[crm] Disconnected <slug>`; a failure prints
  `[crm] ERROR: <message> (<error>)` with addon.sh's error name and exits with
  its code: 2 when addon.sh refuses the input (an unknown workspace, an
  access other than read or write), 4 when the connect hook refuses it.
  `crm-add` now refuses the local instance's URL while
  `TWENTY_LOCAL_ENABLED=0` (`local_off`), as `addon.sh connect` always did.
- `addon.sh connect twenty --force` replaces a stored workspace. The Twenty
  connect hook (`crm.sh connect`) used to refuse the `--replace` argument
  addon.sh passes it, so the replace failed.
- `patch-block-native-web-tools`, `patch-tool-call-flat-args` and
  `patch-cron-scheduler-delivery` no longer rewrite blocks that their builds
  from before v0.1.0 left in `/opt/hermes` (debug helpers, an alias map
  without the `coding_*` names, an older cron Signal block). Each now checks
  only its marker. A container still carrying one of those blocks keeps it
  until `make hermes-recreate`.
- Cron delivery to Signal reads `SIGNAL_HTTP_URL`, `SIGNAL_ACCOUNT`,
  `SIGNAL_HOME_CHANNEL` and `SIGNAL_HOME_CHANNEL_NAME` the way `send_message`
  does: from the owning profile's secret scope, falling back to the process
  env only where Hermes allows it. Before, cron read the process env first,
  so under `HERMES_GATEWAY_TOPOLOGY=multiplex` a profile's cron job could
  deliver through the launch profile's Signal account, and
  `SIGNAL_HOME_CHANNEL_NAME` set only in a profile's `.env` was ignored. Both
  overlays now install and call `compose/hermes/signal_env.py`, mounted at
  `/bootstrap/signal_env.py`; an app with its own compose file needs that
  mount, or both overlays exit 1 with `source missing` and cron and
  `send_message` lose Signal while the adapter is off. In standalone mode the only difference is
  that a value in the profile's `.env` now wins over a different value in
  the process env, as it already did for `send_message`.
- Hermes v0.23.2 overlay fixes. Each patch accepts the v0.23.1 and the
  v0.23.2 shape. `patch-digest-redaction`: the vault redaction registry moved
  to `agent/redact_vault_values.py`; the overlay patches it there and
  re-exports `register_vault_redaction_digest` and `vault_redaction_base` from
  `agent.redact`, where the broker-fill overlay imports them. Without this fix
  every `bwbroker:` fill would be refused as unavailable.
  `patch-mirror-exclude`: profile creation moved into
  `hermes_cli/profile_provision.py`; the `mirror_exclude` filter now runs in
  the `profiles.create` handler right after `provision_profile`.
  `patch-send-message-tool` and `patch-ensure-send-message-tools`:
  `tools/send_message_tool.py` moved to `gateway/outbound/send.py`, and
  `get_tool_definitions` now ends with a hosted-tool allowlist filter;
  `send_message` is added before that filter. Both overlays print `skip`
  rather than fail when an anchor is missing, so on v0.23.2 without this fix
  the agent would have lost `send_message` with no warning at container start.
  `scripts/test-send-message-tool.py` now checks the ensure overlay too.
- `browser_vault` `create_login` and `capture_secret` ask Hermes whether
  their own approval prompt can reach the user. On v0.23.2,
  `can_prompt_here` takes the prompt it is asked about; before, it always
  checked the unlock prompt, which a chat surface may not install.
- `corpus.sh` no longer overwrites a `corpora/registry.json` that is not
  valid JSON or not a `{"corpora": [...]}` object. It warns, reads the file as
  empty, and on its next write moves it to `registry.json.bad` before starting
  a new one. Before, depending on the command, it was either replaced
  silently, dropping the rows of other corpora, or the command stopped with a
  Python traceback.
- `addon.sh enable bitwarden` creates every folder `bitwarden-broker`
  bind-mounts before `docker compose up`, so the first enable on a fresh
  Podman install no longer fails (CR 0035). The add-on's new `prepare` hook
  runs `vault.sh prepare`, which creates `instances/` in the add-on store and
  `bw/`, `broker/`, `secrets/` and `broker-api/api-token` under
  `BITWARDEN_HOST_DATA_DIR`, whatever `BITWARDEN_ENABLED` says. Modes match
  `vault.sh pre-up`: `secrets/` 0711, the others 0700. A folder it can't
  create fails enable at step `prepare` with the add-on left off.
- `vault.sh add` without `--json` now waits for a manual-unlock account to
  sign in, as `add --json` does, instead of stopping at the broker's first
  `locked` row. A key Bitwarden refuses after that row is now removed with an
  auth error rather than kept as added. `vault.sh status --json` also lists an
  account whose slug is `refused` with its real state; it showed as
  `not_loaded` before.
- `scripts/setup.sh`, `crm.sh init`, `todo.sh init`, `budget.sh`, `db.sh
  service-add`, `vault.sh api-token` and `web-browser-secrets.sh` no longer
  need `openssl` on the host: every generated secret now comes from
  `scripts/lib/secret.sh`, which reads `/dev/urandom`. Formats and lengths
  are unchanged, and existing secrets are never rewritten. The broker API
  token and the browser-service tokens are now written to a temporary file and
  renamed into place, and `vault.sh api-token` stops with an error when a
  directory sits at the token's path instead of keeping it.
- The Buzz, Signal, corpus, KB-eval fixture, OpenCode smoke fixture and
  mail/messages triage cron scripts read `.env` through `scripts/lib/env.sh`
  instead of their own copies. Values follow its rules: the first `KEY=` line
  wins (the triage cron scripts used the last), and quotes are stripped only
  when they match at both ends.
- `messages-triage-cron.sh` accepts the same values for
  `MESSAGES_MCP_ENABLED` as the add-on manifests (`1`, `true`, `yes`, `on`, any
  case); it used to reject `on` and mixed case.
- `make neo4j-reset-password` runs `scripts/reset-neo4j-password.sh`, which
  sets the Neo4j user's password to `NEO4J_PASSWORD` in `.env` for a data
  volume created with another one. The script no longer sources `.env` as
  shell, and passes the password to `cypher-shell` as a parameter, so quotes
  in it no longer break the query.
- On macOS's `/bin/bash` (3.2), `make neo4j-reset-password` broke on any
  password with a `'` in it: the quoting left a stray backslash that closed the
  Cypher string early. It now quotes the same under bash 3.2 and 5.
- `make doctor` reports a running `neo4j` whose healthcheck fails. When it
  fails on auth, the line names `make neo4j-reset-password`
  ([knowledge bases](docs/knowledge-bases.md#neo4j-password-mismatch)). A
  healthy or stopped `neo4j` adds no line.
- `HERMES_BUZZ_ENABLED` and `HERMES_SIGNAL_ENABLED` accept the same values as
  the add-on manifests (`1`, `true`, `yes`, `on`, any case, spaces at either
  end ignored) in `sync-buzz-profile.sh`, `sync-signal-profile.sh` and
  `agent-create.sh`; `on` used to read as off.
- `scripts/budget.sh` honours an `ASSISTANT_DATA_ROOT` exported in its
  environment over the one in `.env`, as `crm.sh`, `addon.sh` and compose
  already did. The test-only `BUDGET_DATA_ROOT` is gone.
- `make doctor`'s CRM (Twenty) section looks for workspaces under the same data
  root as the rest of doctor. Before, it read `.env` itself, so a `~/` root or
  an exported `ASSISTANT_DATA_ROOT` sent it to the wrong directory and it
  reported no workspaces.
- `scripts/vault.sh restore` no longer looks for the `accounts/` folder of
  Bitwarden backups made before the instance store, and no longer prints a
  note telling you to connect those accounts again. It ignores the folder; it
  never restored from it.
- The Bitwarden broker and sign-in signer read the body of a request they
  refuse for an unknown route, a wrong method or a body over 64 KiB before
  they answer, up to 1 MiB. Before, a client still sending the body could get
  a broken pipe or a reset instead of the error reply. The broker already
  read it for an oversize body and for a request its TCP checks (token,
  Origin, Content-Type) refused.
- `scripts/setup.sh` and `make up` no longer write n8n's demo credentials to
  `n8n/demo-data/credentials/` on the host, so they no longer pull the n8n
  image or run Node for it. `n8n-import` has generated its own copy inside
  the container since v0.3.13, and nothing read the host files except the
  manual re-import. That is now `make n8n-reimport` (`WORKFLOWS=1` adds the
  starter workflows), which generates them in the container.
  `scripts/sync-n8n-credentials.sh` is replaced by `scripts/check-n8n-keys.sh`,
  which keeps only the check that stops `make up` when automation is on and
  a key is empty. `make doctor` no longer reports missing credential files,
  and reports an empty `LIGHTRAG_API_KEY` when automation is on.
  `N8N_NODE` is no longer read, so a `node` stub for
  `generate-n8n-credentials.js` is no longer called. Files an earlier release
  wrote under `n8n/demo-data/credentials/` stay gitignored and can be deleted.
- An invalid `HERMES_GATEWAY_TOPOLOGY` (anything but `standalone` or
  `multiplex`, ignoring case and surrounding spaces) now means `standalone`
  on the host as well as in the container, and the host scripts print a
  warning on stderr. Before, `scripts/lib/env.sh` ignored the bad value and
  fell back to `HERMES_PIN_STANDALONE_GATEWAYS`, so with that at `0`
  `make doctor`, `gateway-topology.sh` and `check-hermes-standalone.sh` said
  `multiplex` while the container ran standalone. Valid values and their
  output are unchanged. Inside the container, `gateway-compat-proxy` now reads
  the topology that `019-pin-profile-gateways` resolved, from
  `/run/hermes-gateway-topology`, instead of resolving it again.
- Client gateway: when Hermes doesn't answer a call made on a live session
  (`prompt.submit`, `session.cwd.set`) within 180 seconds, the client now gets
  the same error as for any other call, code -32603 with reason
  `runtime_timeout`. Before, the timeout escaped unmapped and the client got a
  generic internal error; for a `cwd` on `session/new` that failed the whole
  request instead of reporting `cwd: {"applied": false, "reason":
  "runtime_timeout"}`.

## v0.3.17 — 2026-11-20

### Upgrade steps

- `git checkout v0.3.17 && scripts/setup.sh && scripts/upgrade.sh --from
  v0.3.16`, or `scripts/install.sh --version v0.3.17 --dir DIR`.
  `upgrade.sh` runs the `upgrades/v0.3.17.sh` hook, which rebuilds
  `opencode-mcp` when OpenCode is on, removes the inline comments described
  under Changes from `.env`, and reports an old `bitwarden_signin` volume as
  `needs_user`. It then starts the stack through `scripts/up.sh`, which
  recreates `bitwarden-broker` and `hermes-webui` for their changed mounts
  and runs the full Hermes bootstrap once (see Changes).
- An app that adds its own compose file to drop `uid=` and `gid=` from the
  `bitwarden-broker` tmpfs or the `bitwarden_signin` volume on Podman can
  remove it once it pins this release.

### Changes

- `scripts/sessions.sh import` no longer fails a whole batch when a session's
  title is already in the target (CR 0039 R5). Hermes keeps titles unique, so
  one clash rolled back up to 500 sessions, and running the import again
  failed the same way. Such a session is now imported under its title plus
  ` (<last 12 characters of the id>)` and listed under the new `renamed` and
  `renamed_ids` fields of the profile line (`renamed` also in the done line).
  A batch that still raises is retried one session at a time.
- `scripts/sessions.sh` names the sessions it moves (CR 0039 R6). Each
  profile entry in an export's `manifest.json` lists its `session_ids`, and
  each import profile line adds `imported_ids` and `skipped_ids`, so with the
  existing error lists every id in the manifest is accounted for, including
  the sessions of a `profile_missing` profile.
- `make doctor` and the upgrade hooks read on/off flags with one rule, the
  add-on manifest's: `1`, `true`, `yes` or `on` in any case. Before, doctor
  took `on` only for `MAIL_MCP_ENABLED` and `MAIL_DRAFTS_ENABLED`, and took
  `True` (mixed case) only for those two, Signal, Buzz and OpenCode. So
  `HERMES_SIGNAL_ENABLED=on` or `VIKUNJA_MCP_ENABLED=True` now turn on doctor's
  Signal and Vikunja checks, as they already turned on the add-ons.
- `addon.sh enable twenty` generates `TWENTY_ENCRYPTION_KEY` and
  `TWENTY_DB_PASSWORD` when `.env` has none (CR 0043), and `enable vikunja`
  generates `VIKUNJA_SECRET`. Only `setup.sh` wrote them before, so on a
  stack whose `.env` predates v0.3.10 the local Twenty never started
  (`twenty-db` refused to initialise) and Vikunja logged everyone out on each
  restart. A value that is set, or whose `_FILE` form is set, is left alone.
  The new manifest field `generate` lists these secrets for any add-on.
- `scripts/env.sh` accepts `LIGHTRAG_LLM_*` and `EMBEDDING_*` (CR 0037 R6),
  the LightRAG and embedding model keys `setup.sh` writes beside `LLM_*`. A
  client that wrote them to `.env` directly can move them to `env.sh`, inside
  the config lock.
- `scripts/status.sh --json` prints its JSON with the container engine down
  or the Hermes image not pulled (CR 0037 R7). It used to run its JSON
  builder in the Hermes image whatever the engine's state, so it printed
  nothing and exited non-zero. It now uses the image only when the engine is
  up and has it, then the host's `python3` 3.9 or later, then awk, which
  needs no Python. With the engine up but neither the image nor `python3`,
  `engine` is true and every `state` is `unknown`. With the engine up and
  the image pulled, the output is unchanged.
- `make doctor` no longer needs `python3` on the host. Its Python checks use
  the host's `python3` when it works and otherwise run in the pinned Hermes
  image through `stack_python`, and its YAML checks share one reader,
  `scripts/lib/doctor_checks.py`. Doctor no longer prints
  `compose service env allowlists` and `terminal backend compose layouts`:
  those are repo tests, which `make test` and CI run, and without `python3`
  they were reported as failures. On a host with neither the image nor
  `python3`, doctor warns once and skips the checks that read Hermes config.
- The `bitwarden_signin` volume's options are `mode=1777,size=1m` (CR 0042
  R2), without `uid=` and `gid=`. Podman drops both from a local volume's
  options and mounts the tmpfs root-owned at 0700, so the signer could not
  create its socket. The signer still creates `signin.sock` mode 0600 as
  `HERMES_UID`, and the sticky bit stops another user from removing it. The
  volume's owner no longer follows `HERMES_UID`, so changing it no longer
  leaves an old owner behind. An existing `bitwarden_signin` volume keeps its
  old options until it is removed (`docker compose rm -sf bitwarden-signin
  bitwarden-broker`, then `docker volume rm` on the project's
  `bitwarden_signin` volume): compose asks before recreating it, and keeps
  the old one with no terminal. The upgrade hook reports an old volume as
  `needs_user` (`bitwarden-signin-volume`). On Docker the old
  volume still works. Its only contents are the socket, so removing it loses
  nothing. `context=` for SELinux is not set, because a kernel without SELinux
  refuses it; an app that adds it on Podman keeps doing so.
  `scripts/test-compose-tmpfs-options.py` now also checks the options of every
  named volume of type `tmpfs`.
- opencode-mcp: `coding_wait_for_task` returns once the task has finished.
  Before, waiting on a completed or failed task never returned, because the
  wait took the task lock twice and called another tool directly. opencode-mcp
  now keeps the 50 most recent finished tasks; for an older task,
  `coding_get_task_result` answers `unknown task_id`. Tool names and result
  shapes are unchanged. The upgrade hook rebuilds `opencode-mcp` when
  `OPENCODE_MCP_ENABLED` is on.
- `.env.example` puts its comments on their own line. Five values used to
  carry a trailing ` # comment` (`LLM_BINDING_API_KEY`, `NEO4J_URI`,
  `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `GPTR_MCP_URL`). Compose drops it, but
  `env_get` returns it as part of the value, so in a `.env` made from the old
  example `sync-n8n-credentials.sh` and `corpus.sh` read a `NEO4J_USERNAME`
  with the comment in it. The upgrade hook removes an unquoted trailing
  comment from those five keys, as compose reads them; quoted values are left
  alone. `scripts/test-env-sh.sh` fails on an inline comment in the example.
- Host scripts read `.env` through one reader, `env_get` in
  `scripts/lib/env.sh` (AS-0006): `setup.sh`, `up.sh`, `doctor.sh`, the
  data-root, coding-root, context-root and agent-create scripts, and the
  Makefile. The first `KEY=` line still wins. One pair of matching quotes is
  stripped (`"v"` or `'v'`); a value with a quote at one end only now keeps
  it, where the old readers removed it. Readers that stripped no quotes
  before now do, so a quoted `HERMES_AGENT_IMAGE_TAG`,
  `WEB_BROWSER_VIEWER_PORT` or `API_SERVER_KEY` reads the same as an unquoted
  one; doctor's `API_SERVER_KEY` length check no longer counts the quotes.
  The Makefile's data-root read used to delete every quote in the value.
- `make doctor` resolves `ASSISTANT_DATA_ROOT` once and uses that path in
  every section. With a root of `~` or `~/…` it used to warn that the root was
  missing and check the projects dir and corpus inputs under the repo
  (`./~/…`), and with an exported `ASSISTANT_DATA_ROOT` its data-root,
  projects and corpus lines read `.env` instead. The line formats are
  unchanged. `data-dir.sh`, `setup.sh --data-root`, `backup.sh` and the
  Makefile now share `expand_user_path` in `scripts/lib/data-root.sh`.
- `make coding-root-add` and `make context-root-add` quote a mount whose path
  contains a space, `#` or tab, as `make ensure-local` already did. A path
  with ` #` used to be written unquoted, and YAML read the rest of the line
  as a comment, so the bind pointed at the wrong host path. Other paths are
  written byte for byte as before. All three now share one editor,
  `scripts/lib/override_mounts.py`.
- `bitwarden-broker` starts on Podman (CR 0041). Its `/run/bitwarden-sync`
  tmpfs was `mode=0700,uid=…,gid=…`, and Podman refuses `uid=` and `gid=` on a
  service tmpfs, so `docker compose up` failed with `unknown mount option`
  before the broker was created; this has been the case since v0.3.14. The
  entry is now `mode=1777`. The broker still creates `sync.sock` mode 0600 as
  `HERMES_UID`, and the sticky bit stops another user from removing it. The
  broker is recreated on the next `make up`.
  `scripts/test-compose-tmpfs-options.py` now fails any service tmpfs option
  that Docker or Podman refuses.
- `addon.sh list` prints the error text when it skips an invalid add-on
  manifest, as `warning: skipping <id>: <message>`. It used to print the
  message wrapped in a Python list (`['...']`). The JSON on stdout is
  unchanged.
- Hermes no longer appends the `hermes-worker` host keys to
  `data/hermes/.ssh/known_hosts` on every container start. The start script
  now replaces the worker's entries with the fresh scan and leaves other
  hosts' entries alone; a failed scan changes nothing. An existing file with
  repeated worker lines is cleaned up on the next start.
- The project template (`sources.yaml`, `AGENTS.md`, `INDEX.md`) no longer
  says to run `docker compose up -d --force-recreate hermes` after
  `make context-root-add`. With the default ssh backend the bind lands on
  `hermes-worker`, so that command recreated the wrong container. The template
  now points at the recreate command `context-root-add` prints. Projects
  created earlier keep their old copy.
- WebUI chat no longer adds "INDEX.md may be out of date" on every turn for a
  project with `.txt` sources, hidden files or a custom `include`/`exclude`
  in `sources.yaml` (AS-0001). The prefill script now calls the same
  `catalog_is_fresh` check as `make project-index-check`, limited to sources
  inside the project. `hermes-webui` gains one read-only mount,
  `scripts/lib/project_sources.py` at `/bootstrap/project_sources.py`, and is
  recreated on the next `make up`.
- `docker-compose.yml` defines the add-on sidecars' hardening (`read_only`,
  `cap_drop`, `security_opt`, `tmpfs`) and their `:8000` `/health` check once,
  as the `x-hardened` and `x-mcp-health` anchors (AS-0011). Every service
  renders exactly as before; `docker compose config` output gains those two
  top-level `x-` keys, beside the existing `x-n8n` and `x-gptr`. No container
  is recreated.
- The Hermes bootstrap edits `config.yaml` through one helper,
  `compose/hermes/profile_config.py`, mounted read-only at
  `/bootstrap/profile_config.py` in `hermes-api-bootstrap` and
  `hermes-browser-bootstrap` (AS-0009). The config it writes is unchanged. The
  browser profile's Signal pin now writes atomically and accepts a config with
  a duplicate `platforms:` block, which made the old pin fail.
  `scripts/sync-signal-profile.sh` and `sync-buzz-profile.sh` pin their
  adapters through the same helper and now write atomically too. The
  bootstrap's inputs hash covers the helper, so the first start after
  upgrading runs the full bootstrap once.

## v0.3.16 — 2026-11-18

### Upgrade steps

- Upgrade with the new hook runner: `git checkout v0.3.16 && scripts/setup.sh
  && scripts/upgrade.sh --from v0.3.15`. On a host the app doesn't manage,
  `scripts/install.sh --version v0.3.16 --dir DIR` runs the same steps.
  Both are new in this release; see Changes.
- With `BITWARDEN_ENABLED=1`, `upgrades/v0.3.16.sh` rebuilds
  `bitwarden-broker`. The broker's image carries the whole sign-in API, and
  `make up` alone reuses the `bitwarden-broker:local` image it already has. A
  broker built before this release answers none of the `/signin/` routes, so
  every `browser_vault` sign-in action fails while `bitwarden-signin` reports
  `ready`, and `scripts/vault.sh status --json` shows `{"signer":"down"}`.
  `upgrade.sh` then starts the stack through `scripts/up.sh`, which writes the
  broker's new API token and recreates `bitwarden-broker` and `hermes`, both of
  which read it at start. Without `upgrade.sh`: `scripts/up.sh --build
  bitwarden-broker`.
- Bitwarden logins are no longer filled into the agent's own page unless you
  say so per item. Add a custom field `agent-in-page-fill` of type boolean,
  value true, to each Bitwarden item you want filled the old way; without it
  `browser_vault` `fill` and `enter_code` refuse that item with
  `sign_in_only`, and the agent signs in through the new `bitwarden-signin`
  browser instead. No existing item has the field, so every Bitwarden login
  changes path at this upgrade. The hook reports this as `needs_user`
  `bitwarden-in-page-fill`.
- The terminal service (`hermes-worker`, or `hermes` with
  `HERMES_TERMINAL_BACKEND=local`) and `hermes` are recreated with a new mount
  and environment hint (CR 0040 R1, under Changes). `upgrade.sh` does both: it
  starts the stack through `scripts/up.sh`, which writes `ASSISTANT_STACK_DIR`
  and then recreates them. An app that drives `docker compose` without
  `scripts/up.sh` sets `ASSISTANT_STACK_DIR` to the checkout's absolute path
  itself; unset, the mask lands on `/opt/assistant-stack/data` and hides
  nothing.

### New services

- `bitwarden-signin` (profile `bitwarden`) signs the agent in to a website
  without the password reaching it. It runs a Chromium of its own on its own
  network, with a read-only root, no capabilities, a 768 MB limit and a
  seccomp profile that lets Chromium's namespace sandbox start; it never runs
  with `--no-sandbox`. The broker reaches it over a Unix socket in the
  `bitwarden_signin` volume (mode 0600) and hands it the password or the
  current TOTP code only at the moment it is written into a field. The agent
  drives it through seven `browser_vault` actions (`sign_in`,
  `signin_snapshot`, `signin_click`, `signin_type`, `signin_fill`,
  `signin_finish` and `signin_cancel`), which return page snapshots with no
  input values, scrubbed of every password and code the session filled. On
  finish the broker copies the item's cookies and the page's `localStorage`
  and `sessionStorage` into the agent's tab, and the signer destroys its
  Chromium and profile. The agent's browser then holds the site's session and
  can read it; the password and the TOTP code never enter `hermes`. Identity
  provider cookies stay in the signer. One session runs at a time, and cron
  turns get no sign-in. `docs/bitwarden.md` has the whole path, including that
  the `signin` network has unrestricted egress by design. Compose creates its
  volume (`bitwarden_signin`) and network (`signin`); `make up` and
  `scripts/addon.sh enable bitwarden` build and start it. Its image is built
  `FROM` the pinned Hermes agent image, so the first `make up` after this
  upgrade builds it, and `make hermes-upgrade` rebuilds it on a Hermes bump
  while `BITWARDEN_ENABLED=1`.
- `web-browser` (profile `web-browser`, off by default): Debian's Chromium,
  headful on Xvfb in a container of its own, behind a CDP gateway that gives
  each client its own token and refuses whole-jar cookie and storage reads,
  `Fetch` beyond Hermes' dialog bridge, and `file:` or browser-internal URLs. A
  noVNC viewer on `127.0.0.1:6080` shows the screen for a sign-in by hand or a
  CAPTCHA; `make web-browser-viewer` prints the URL and the password's path.
  The browser interface it serves is
  [docs/contracts/browser.md](docs/contracts/browser.md). To use it, set
  `WEB_BROWSER_ENABLED=1`, run `make up`, then `make hermes-reload` so the
  profiles pick up `browser.cdp_url`. Left off, Hermes keeps the Chromium
  inside `hermes` or Boundary's browser, unchanged.

### New optional `.env` keys

- `WEB_BROWSER_ENABLED` (default 0) turns the browser service on.
- `WEB_BROWSER_VIEWER_PORT` (default 6080) is the host port for its noVNC
  viewer, published on `127.0.0.1` only. `WEB_BROWSER_MEM_LIMIT` (default 2g),
  `WEB_BROWSER_SCREEN` and `WEB_BROWSER_WINDOW` size the container and its
  screen.
- `BITWARDEN_ITEMS_SYNC_SECONDS` (default 60): how old the broker's local
  vault copy may be before `GET /items` syncs first. 0 syncs on every listing.
- `BITWARDEN_SIGNIN_IDLE_MINUTES` (default 5) ends an idle sign-in session;
  `BITWARDEN_SIGNIN_ACTION_SECONDS` (default 30) bounds one sign-in action.
- `ASSISTANT_STACK_DIR`: the checkout's absolute path, which the terminal
  backend's mask over `data/` needs. `scripts/sync-terminal-backend.sh`
  (run by `make ensure-local` and `scripts/up.sh`) writes it when unset or no
  longer a checkout, but not through a symlinked `.env`, so a worktree sharing
  main's `.env` leaves it pointing at main.
- `CALDAV_TZ` sets caldav-mcp's time zone without moving Hermes, the
  bootstraps or web-browser. Unset, it falls back to `TZ`, then UTC, so
  installs without it are unchanged. `scripts/env.sh` accepts it. See
  [docs/calendar.md](docs/calendar.md#how-it-works).

### Host requirements

- `scripts/install.sh` needs `tar`, `gzip`, `docker`, and `sha256sum` or
  `shasum`, plus `curl` unless given `--tarball`. It refuses Podman. Nothing
  else on the host changes; `setup.sh` and `make` call no new commands.

### Changes

Bitwarden sign-in:

- `sign_in` finds the site's login page rather than trusting the item's saved
  URI, which is often an invitation, a password reset or a deep link that
  opens no form. It tries the item's reusable URIs in stored order, then the
  site root, then `/login`, `/signin`, `/sign-in`, `/auth/login` and
  `/users/sign_in`, and keeps the first page holding a password or identifier
  field: at most six pages, each on an origin the item allows. A URI that
  looks single-use is never opened, since navigating to one can spend it: an
  invitation, reset, activation, verification or magic link, named in whole or
  in part by a path segment, or a token in the last path segment, a query
  parameter or the fragment. When no candidate holds a login form the last
  page comes back as a snapshot for the agent to carry on from. The signer
  gained one route for this, `POST /session/navigate`, which moves an open
  session to another allowed URL and starts no second browser.
- `browser_vault` `fill` and `enter_code` refuse a Bitwarden item that has no
  `agent-in-page-fill` custom field, with `sign_in_only`, and `list` marks
  those items `sign_in_only: true`. A second optional field,
  `agent-signin-idp` (origins separated by commas), lets a sign-in follow a
  redirect to an identity provider; nothing is filled and no session is handed
  over on those origins.
- A sign-in-only login refuses a `fill` with `sign_in_only` even when the
  broker has no way to reach the agent's browser. `_bwbroker_fill` used to run
  its tab and CDP checks first, so where those failed the agent was told to
  open the page and retry a fill, which a sign-in-only item can never satisfy.
  Seen live from a Boundary chat, where the agent tried `fill` twice and never
  reached `sign_in`. A login that is in-page fillable still gets the tab error.
- The refusal when a task has no supervised browser session no longer
  describes the call as a fill; `sign_in` goes through the same helper.
- `scripts/vault.sh status --json` ends with one more line,
  `{"signer":"<state>"}`: `ready`, `busy`, `sandbox_unavailable`, or `down`
  when the broker is not running or does not answer for it. Account lines are
  unchanged, so a client that reads them by key is unaffected. The broker's
  `GET /health` carries the same state, `python3 -m broker.cli signer` prints
  it, and `make doctor` reports it in the Bitwarden section.
- `addons/bitwarden/addon.json` lists `bitwarden-signin` among the add-on's
  services, so `addon.sh enable bitwarden` builds and starts it and `disable`
  stops it.

Bitwarden broker:

- The broker no longer shares the `hermes` container's network namespace. It
  joins three internal networks: `credentials`, which carries its API and
  which only `hermes` joins, `browser`, the route to the `web-browser`
  service, and `vault`, the route to the local Vaultwarden. A fourth network,
  `bitwarden-egress`, which only the broker joins, carries `bw login`,
  `unlock` and `sync` to Bitwarden's servers and, through
  `host.docker.internal` (`extra_hosts: host-gateway`), reaches Boundary's
  relay on the host. Recreating or restarting `hermes` now leaves the broker
  running, with its `manual` accounts still unlocked, and nothing has to
  follow `hermes` afterwards: `./scripts/vault.sh follow-hermes` is gone, as
  is the `make doctor` check for a broker in the wrong namespace.
- The broker's API takes a bearer token, from `broker-api/api-token` under the
  add-on's data dir. `make ensure-local` and `scripts/setup.sh` create it, and
  `hermes` mounts that one folder read-only so the plugin and the fill overlay
  can send it. The API no longer checks the `Host` header; it still refuses a
  request with an `Origin` header and a POST that is not `application/json`.
- A fill and a sign-in handover name a browser provider instead of a CDP port:
  `POST /fill`, `/signin/start` and `/signin/finish` take `browser`, a key of
  the broker's provider table, and the broker holds each provider's endpoint
  and its own token for it. `stack` is the `web-browser` service, `boundary`
  Boundary's relay, which writes its endpoint and token into
  `secrets/boundary.url` and `secrets/boundary.token` under the add-on's data
  dir. The endpoint Boundary writes must name `host.docker.internal` or
  `host.containers.internal`; any other host reads as `cdp_unavailable`, so
  the broker's egress never carries the token elsewhere. An unknown name is
  refused with `unknown_browser`. Before this a fill only worked in the
  Chromium inside `hermes`, so a Boundary chat could neither fill nor sign in.
- A fill reads the tab's URL with `Target.getTargetInfo` on the browser
  connection instead of the `/json/list` HTTP route, so a provider does not
  have to serve one.

Vault freshness:

- `GET /items` on the broker syncs the vault first when its local copy may be
  older than `BITWARDEN_ITEMS_SYNC_SECONDS`. Before this, an item added or
  changed in Bitwarden was invisible to the agent until the next
  `BITWARDEN_SYNC_MINUTES` tick, up to 10 minutes later. A listing inside the
  interval serves the copy it has, so the cost is one `bw sync` per turn at
  most.
- The agent's Bitwarden listing no longer comes back empty while the vault
  syncs. That sync takes ten seconds or more against a self-hosted server, and
  the Hermes-side backend gave the call five seconds and listed nothing when
  it ran out, so the first `browser_vault` `list` of a turn reported a vault
  with no logins, with nothing in any log. That route now gets 45 seconds, the
  deadline the sign-in actions already used.
- A read that finds no password for an item syncs that account once and reads
  again, instead of refusing on a copy that may be stale. This covers both
  `sign_in` and the opt-in in-page `fill`, which read the same local copy.
- A login whose password the agent's account cannot read refuses with the new
  code `no_password` (HTTP 422 on `/fill` and the sign-in routes), not
  `unavailable`. `unavailable` tells the agent to try again shortly, which is
  wrong for a permission: Bitwarden's per-collection Hide Passwords leaves the
  item and its username readable and the password not, and no retry clears
  it. The message names both that and an item saved without a password.
- `docker logs bitwarden-broker` carries a line per completed sync
  (`<account>: synced (1.2s)`), and one when a sync is skipped because another
  sync of that account is already running. A sync that worked used to log
  nothing, so a vault that had not synced could not be told from one that had.

Browser service:

- With `web-browser` on, the bootstraps point the attended profiles they
  manage (the default and `browser`) at it through `browser.cdp_url`, never
  the unattended `api-server` one, and put that client's token in each
  profile's `.env`. Only a value the stack wrote is replaced or removed; it
  records it in `.web-browser-cdp-url` beside `config.yaml`, so an endpoint
  Boundary or you set is left alone. With the service off, the next bootstrap
  run takes the stack's own value back out.
- `make ensure-local` (`scripts/up.sh --prepare`) creates the browser
  service's client tokens (`agent`, `credentials`, `viewer`) under
  `${ASSISTANT_DATA_ROOT}/web-browser/secrets`, through the new
  `scripts/web-browser-secrets.sh`, which `setup.sh` runs too. Before, only
  `setup.sh` wrote them, so an install set up before the browser service had
  none, and recreating `hermes` or `bitwarden-broker`, which bind-mount two of
  them, left Docker-created directories at those paths. `setup.sh` also wrote
  them under `WEB_BROWSER_DATA_DIR` (default `./data/web-browser`), which
  nothing mounts, so with `ASSISTANT_DATA_ROOT` set the containers never saw
  them. If a token path is already a directory, the script warns and names the
  `rmdir` to run with the stack stopped.

Hermes prompt and terminal (Boundary CR 0040 R1):

- `HERMES_ENVIRONMENT_HINT` says that the identity text at the top of the
  prompt is the profile's `SOUL.md`. Asked to show it, the agent quotes that
  text; asked to change it, the agent writes nothing and points the person to
  their client or to `data/hermes/profiles/<profile>/SOUL.md` on the host. The
  hint also says that `/opt/data` exists only in the `hermes` container, so
  with the ssh backend the file and terminal tools can't see it. Before this,
  agents denied that `SOUL.md` existed, looked for it under `/opt/data` on the
  worker, or overwrote another checkout's `SOUL.md` found through a coding
  root. CR 0040 R2 (a read-only copy of each `SOUL.md` in the worker) is not
  done: the prompt already carries the text.
- The terminal backend (`hermes-worker`, or `hermes` on the local backend)
  mounts the empty read-only `compose/hermes/worker/masked` over
  `$ASSISTANT_STACK_DIR/data`. When the repo sits under a coding root, the
  agent's file and terminal tools previously reached `state.db`, profile
  `.env` files and every `SOUL.md` through the host path. OpenCode's mounts
  are unchanged; shadow its secrets as before
  ([docs/opencode.md](docs/opencode.md#hiding-secrets-from-the-agent)).
  `make doctor` checks `ASSISTANT_STACK_DIR` and warns about any other stack
  checkout (a directory with `docker-compose.yml` and `data/hermes`) within
  four levels of a coding root.

Host scripts:

- Upgrade steps are hooks. `scripts/upgrade.sh --from VERSION [--json]` runs
  `upgrades/vX.Y.Z.sh` for every release after VERSION, starts the stack with
  the rebuilds and Hermes reload they ask for, and reports what only the user
  can do as `needs_user`. The v0.3.15 and v0.3.16 steps are hooks. See
  [docs/releasing.md](docs/releasing.md#upgrade-hooks).
- New `scripts/install.sh --version vX.Y.Z --dir DIR [--json]` installs a
  release on a host the app doesn't manage, or upgrades it there: checksum,
  backup, file swap, setup, upgrade hooks, start and doctor, with a rollback
  of the files when a step fails. Each pushed tag now gets a GitHub release
  with `sovereign-agent-stack-vX.Y.Z.tar.gz` and its `.sha256`
  (`.github/workflows/release.yml`). See
  [docs/extending.md](docs/extending.md#install-on-another-host).
- New `scripts/backup.sh` (`create`, `restore --from DIR`): archives the stack
  directory with its `.env` and local configs, `data/`, `ASSISTANT_DATA_ROOT`,
  each directory outside both that a compose bind mount takes from `.env`
  (`VIKUNJA_FILES_DIR`, `SIGNAL_CLI_DATA_DIR` and the like, not the mail and
  Messages indexes or OpenCode's workspace), and every named volume in
  `docker compose --profile '*' config` except caches, `neo4j_logs`,
  `bitwarden_signin`, `email_index` and `search_gate_data`, into
  `./backups/<timestamp>-<version>/` (`BACKUP_DIR` or `--dest` to change).
  It refuses while the stack runs unless given `--stop`. `--skip-volume NAME`
  (repeatable) leaves out one more volume, such as `ollama_data`, and the
  manifest and `done` line list it under `skipped`; `install.sh
  --skip-volume NAME` passes it to the backup an upgrade runs. Restore moves each
  data directory aside rather than deleting it, and restores parts outside the
  stack (`SIGNAL_CLI_DATA_DIR`, say) only with `--with-dirs`. See
  [docs/data-dir.md](docs/data-dir.md#backups).
- New `scripts/status.sh --json`: the stack's version, Hermes image pins, the
  host's OS, and each enabled service's state and published ports. Read-only,
  and it works with the stack stopped. See
  [docs/extending.md](docs/extending.md#stack-status).
- New `scripts/env.sh set|unset KEY [VALUE] [--json]` for the `.env` keys a
  client may change: `LLM_*` (not `LLM_PROXY_ADMIN_TOKEN`), `*_IMAGE`,
  `*_IMAGE_TAG`, `HERMES_TERMINAL_BACKEND`, `CODING_*`, `CONTEXT_*` and
  `CALDAV_TZ`. Add-on switches and `COMPOSE_PROFILES` are refused with
  `use_addon_sh`. See
  [docs/extending.md](docs/extending.md#client-writable-env-keys).
- New `scripts/credentials.sh --json` prints `HERMES_DASHBOARD_PASSWORD`,
  `HERMES_DASHBOARD_HANDOFF_SECRET`, `API_SERVER_KEY` and
  `LLM_PROXY_ADMIN_TOKEN` as one JSON object, with `null` for a missing value
  or a `change-me` placeholder. See
  [docs/extending.md](docs/extending.md#credentials).
- `scripts/sessions.sh export --dest DIR` and `import --from DIR` move chat
  history between installs (CR 0039 R1-R3). Export writes one JSON lines file
  per Hermes profile and a manifest; import loads each into the profile of the
  same name through Hermes' `SessionDB.import_sessions`, with session ids
  kept, while the gateway runs. A profile the target lacks is reported as
  `profile_missing`, never folded into another. `--json` prints counts and
  session ids only. Attachments and cached media are not carried. See
  [docs/sessions.md](docs/sessions.md).
- `make up` and `make ensure-local` run the new `scripts/up.sh`, so hosts
  without `make` can start the stack the same way.
- On Linux, `setup.sh` writes the caller's uid and gid to `HERMES_UID` and
  `HERMES_GID` when it creates `.env`. With the example's 1000 on a host whose
  user is not uid 1000, `hermes-api-bootstrap` could not write `data/hermes`
  and a fresh install stopped at its first start. An existing `.env` keeps its
  values; on Linux they must still equal the user who runs the stack.
- When a one-shot service such as a bootstrap exits non-zero during `up.sh`,
  the last 15 lines of its log follow Compose's error, so `install.sh`'s
  `logTail` carries the reason.
- `install.sh`, `status.sh` and `backup.sh` take no compose-file or project
  flags. The stack runs under its default project name with `.env` as its only
  config; a second copy sets `COMPOSE_PROJECT_NAME` and `COMPOSE_FILE` there
  ([docs/extending.md](docs/extending.md#run-a-second-copy)).
- The add-on lock (`data/addons/.lock`) names its holder's client, from
  `STACK_CLIENT`, and `STACK_LOCK_TIMEOUT=SECONDS` waits for a busy lock
  instead of failing at once. A `busy` error from `addon.sh` or `env.sh` adds
  `"holder":{"pid","client","since"}`. `scripts/env.sh` takes the same lock. A
  lock written by an older `addon.sh` (a bare PID) is still read. See
  [docs/extending.md](docs/extending.md#lock-and-rollback).
- `.env` writes are atomic. `upsert_env` and `remove_env`
  (`scripts/lib/env.sh`) write a temp file beside the target and rename it,
  for a new key as well as a changed one, and keep the file's mode and, for a
  symlinked `.env`, the link. The scripts that kept their own copies
  (`setup.sh`, `data-dir.sh`, `corpus.sh` and others) now use them; those
  appended a new key in place. Before, the temp file was in `$TMPDIR`, so on a
  host where `/tmp` is another filesystem the final `mv` was a copy that a
  stopped run could leave half written, and the file's mode became 0600.
- Twenty has an add-on-level `local` setting that owns `TWENTY_LOCAL_ENABLED`,
  as Actual's owns `ACTUAL_LOCAL_ENABLED`. `configure twenty` with
  `{"local": false}` followed by `enable twenty` stops twenty-server,
  twenty-worker, twenty-db and twenty-redis, syncs `COMPOSE_PROFILES` and
  keeps hosted workspaces registered. `disable twenty` then `enable twenty` no
  longer loses `TWENTY_LOCAL_ENABLED=1`. `setup.sh --crm` updates a stored
  setting, and `setup.sh --budget` now does the same for Actual's. See
  [docs/crm.md](docs/crm.md#turning-it-off).

## v0.3.15 — 2026-11-13

### Upgrade steps

- Run `make hermes-reload` once after moving the pin. It runs both bootstraps
  with `HERMES_BOOTSTRAP_FORCE=1`, which fences cron on agent profiles, writes
  the exact MCP tool allowlists and moves the todos token to `TODOS_KEY`, then
  recreates `hermes`, which applies the new guardrail halt-stream overlay.
  Without `make`: run `hermes-api-bootstrap` and `hermes-browser-bootstrap`
  with `HERMES_BOOTSTRAP_FORCE=1`, then `docker compose up -d
  --force-recreate hermes`. A `hermes` that is only restarted, not recreated,
  runs without the overlay.
- The bootstraps now write every stack-registered MCP entry's
  `tools.include` exactly (Messages, Actual and the other add-ons), so a
  hand-edited list on one of those entries is replaced on the next run. Drop
  such edits.
- Vikunja: the profile `.env` key for the todos token is now `TODOS_KEY`. The
  next bootstrap run with `VIKUNJA_MCP_ENABLED=1` writes it; the old
  `VIKUNJA_MCP_TOKEN` line stays and nothing reads it, so delete it. Anything
  outside the stack that read `VIKUNJA_MCP_TOKEN` from a profile `.env` must
  read `TODOS_KEY`. `make doctor` checks `TODOS_KEY`.
- OpenCode is on by default for an `.env` that has no `OPENCODE_MCP_ENABLED`
  line: `scripts/setup.sh` now writes 1 there, which needs
  `OPENCODE_WORKSPACE_HOST` and `OPENCODE_SERVER_PASSWORD`. To keep it off,
  set `OPENCODE_MCP_ENABLED=0` before running setup.
- Cron jobs no longer get the browser unless they ask. A Hermes cron job
  that browses and has no `enabled_toolsets` of its own loses `browser_exec`,
  `browser_cdp`, `browser_dialog` and `browser_vault` after the bootstraps
  run. Give such a job its own `enabled_toolsets` that includes `browser`,
  plus the other toolsets and MCP servers it needs.
- Cron jobs on agent profiles (`make agent-create`) are now fenced too. A job
  there with no `enabled_toolsets` of its own that reads mail or messages, or
  uses the browser or a fenced add-on, loses those tools after
  hermes-api-bootstrap runs. Give it its own `enabled_toolsets`.
- CalDAV accounts moved from `compose/caldav-mcp/accounts/<slug>.env` to the
  `caldav` add-on's store, and nothing reads the old files. Connect each one
  again with `scripts/addon.sh connect caldav --instance <slug>`, JSON on
  stdin with `url`, `username` and `password` (docs/calendar.md), then delete
  the old file; `make doctor` warns while one is left. There is no migration
  code: the add-on is experimental. Boundary's `calendar-<slug>` entries are
  not affected.

### Changes

- Fresh installs on Hermes v0.23.1 get their `api-server` and `browser`
  profiles again, and the first `make up` brings hermes up healthy. The
  bootstraps used to exit without a `config.yaml`, so hermes started first and
  its `memories/` bind mounts left empty `profiles/<name>/` directories, which
  `hermes profile create` refuses and Docker Desktop does not let anyone delete
  while the hermes container exists. Now the bootstraps seed `config.yaml`,
  `.env` and `SOUL.md` from the image as its first boot would, `setup.sh` no
  longer creates `data/hermes/profiles/api-server` and `profiles/browser`, and
  the bootstraps remove a profile directory that holds only empty directories.
  A directory with files in it stops the bootstrap with a message naming it.
  An install already stuck this way: `docker compose rm -sf hermes && make up`.
- `HERMES_API_SERVER_PORT` changes only the host port of the api-server
  gateway. hermes-api-bootstrap used it as the in-container port, so any value
  but 8643 left the gateway on a port the healthcheck never probes.
- Signal and Buzz are built-in add-ons (`addons/signal/addon.json`,
  `addons/buzz/addon.json`), so `addon.sh list`, `enable` and `disable` work
  on them. The flags (`HERMES_SIGNAL_ENABLED`, `HERMES_BUZZ_ENABLED`), every
  `SIGNAL_*` and `BUZZ_*` variable, and what lands in the Hermes profiles'
  `.env` and `config.yaml` files are unchanged. Neither has an MCP server.
  A new manifest field, `gateway: {platform, sync}`, names the Hermes chat
  platform and the host script that seeds or clears it
  (`scripts/sync-signal-profile.sh`, `scripts/sync-buzz-profile.sh`);
  `addon.sh enable` and `disable` run that script after writing the flag, and
  run it again when an enable rolls back. A gateway add-on may leave out
  `services`; Buzz has no container. `addon.sh` still doesn't recreate
  `hermes`, so run `make hermes-recreate` after enabling or disabling either
  one for the gateways to pick it up; both manifests say so in
  `postInstallMessage`. Signal declares `reads: ["messages", "contacts"]` and
  `sends: true`: the validator now allows reads together with sends on a
  gateway add-on that has no `mcp` entry, and still requires `cron: false`.
  Signal declares no `data` paths, so `remove --delete-data signal` never
  touches `SIGNAL_CLI_DATA_DIR`. `sync-profiles.sh` now adds and removes the
  `signal` compose profile (and a new `buzz` profile that no service uses)
  from the flag, recording it in `COMPOSE_PROFILES_MANAGED`;
  `sync-signal-profile.sh` no longer touches `COMPOSE_PROFILES`. One
  difference: an install that turns `HERMES_SIGNAL_ENABLED` off before any
  `make ensure-local` has run on this version keeps `signal` in
  `COMPOSE_PROFILES`, with a warning, because the profile was never recorded
  as managed. Remove it from `COMPOSE_PROFILES` by hand in that case. Neither
  port was tested on a live install.
- The Messages MCP is a built-in add-on (`addons/messages/addon.json`), so
  `addon.sh list`, `enable messages` and `disable messages` work on it. The
  flag (`MESSAGES_MCP_ENABLED`), the compose profile (`messages`), the server
  name (`messages`), the URL and timeout variables and the registered entries
  are unchanged: the bootstraps write the same `config.yaml` on every profile
  as before, with the flag on and off. The manifest declares
  `reads: ["messages"]`, `cron: false` and `sends: false`, registers on
  `default` (`rw`, with `messages_triage_batch`) and `browser` (`ro`, read
  tools only), never on `api-server`, and describes the Messages reader app
  and its Full Disk Access grant under `host`. `addon.sh enable messages`
  sets the flag, starts `messages-mcp` and reloads Hermes. It doesn't create
  `MESSAGES_WEBHOOK_SECRET` or `messages-index.toml`, or install the reader
  app: `setup.sh --messages` and [docs/messages.md](docs/messages.md) still
  cover those. The new-message webhook route stays in the bootstrap
  (`configure_messages_webhook`), keyed on the flag. `messages` is no longer a
  core MCP name, so the manifest's uniqueness check now keeps other add-ons off
  it. Messages hasn't been tested on a live install since v0.3.6, and this
  port wasn't tested live either.
- Fixed: a profile cloned from `default` (`browser`, `api-server`) kept
  default's longer `tools.include` for an MCP entry it registers with fewer
  tools, so with `MESSAGES_MCP_ENABLED=1` at a fresh install `browser` held
  `messages_triage_batch`, and an Actual budget bound `ro` on `browser` or
  `api-server` kept default's write tools there (its URL was the ro sidecar).
  The bootstraps now write every stack-registered MCP allowlist exactly, on
  fresh installs and re-runs, which also replaces a hand-edited
  `tools.include` on those entries. The next bootstrap run repairs an
  existing install. `scripts/test-addon-clone-tools.sh` covers it.
- The bootstraps' cron fence now keeps the `browser` toolset out of
  `platform_toolsets.cron` on every profile they run on, and pins that list
  even when no mail, messages or fenced add-on server is registered. The list
  names Hermes' cron toolsets one by one (`clarify`, `code_execution`, …,
  `web`) instead of `hermes-cron`, because that bundle includes the browser.
  A list the bootstrap wrote earlier is rewritten. A hand-written list loses
  `browser`, and a `hermes-cron` or `hermes-cli` in it is replaced by its
  toolsets without `browser`. Cron runs unattended, and the browser can drive
  signed-in sessions.
- The cron fence now runs on every profile under `data/hermes/profiles/`, not
  only the default profile, `api-server` and `browser`. Agents made with
  `make agent-create` were never fenced, so their cron jobs could reach mail,
  messages, fenced add-ons and the browser. hermes-api-bootstrap fences them
  on its next run; each profile adds about 1.6 seconds to a run that isn't
  skipped.
- New, opt-in: the client gateway (compose profile `client-gateway`), which
  serves ACP v1 over a WebSocket on `127.0.0.1:${CLIENT_GATEWAY_PORT:-8650}`
  at `/acp` (the built-in assistant) and `/acp/agents/<slug>`, backed by
  Hermes' dashboard `/api/ws`. It needs `CLIENT_API_TOKEN` (32 characters or
  more; `scripts/setup.sh` generates it) sent as `Authorization: Bearer` on the
  upgrade; a browser `Origin` must be listed in `CLIENT_API_ALLOWED_ORIGINS`.
  Phase 1 covers sessions, prompt turns, cancel, approvals and clarify; secret
  and vault prompts are declined until a later release. Nothing changes for
  clients on `/api/ws`, and Boundary has no step yet. ACP pin and versions:
  `compose/client-gateway/ACP.md`.
- CalDAV calendars are a built-in add-on (`addons/caldav/addon.json`, title
  "CalDAV calendars"), so `addon.sh list`, `enable caldav`, `connect caldav`
  and `disconnect caldav` work on them. The flag (`CALDAV_MCP_ENABLED`), the
  compose profile (`calendar`), the server names (`caldav-<slug>`), the
  `caldav-mcp` URL, the `X-Caldav-*` headers, the `CALDAV_<SLUG>_PASSWORD`
  keys and the tools on the default and browser profiles are unchanged.
  Three differences, all from the manifest's `permissions.reads:
  ["calendar"]`: `api-server` no longer gets the 8 read tools, cron jobs no
  longer get `caldav-*` (a job that names one in its own `enabled_toolsets`
  still does), and with the flag off the bootstrap removes `caldav-*` entries
  and their keys instead of leaving them. `CALDAV_MCP_URL` and
  `CALDAV_MCP_ACCOUNTS_DIR` are gone; the timeout variables stay.
  `setup.sh --calendar` and `make ensure-local` no longer create a
  placeholder account file.
- Add-on manifests: `mcp.instances.headers`, a map from header name to a
  template over instance settings with at most one `{secret:<name>}`, in
  place of `auth`. With it, `url` may be the same for every instance.
  `instances-plan` lines gain a fourteenth field, `headers`, and the add-on
  line's `keyenv` carries the key suffix of an entry with a secret header.
  `mcp-urls` lists an `mcp.instances` URL that has no placeholder. `caldav-`
  is no longer a core prefix.
- OpenCode is a built-in add-on (`addons/opencode/addon.json`), so
  `addon.sh list`, `enable opencode` and `disable opencode` work on it. The
  flag (`OPENCODE_MCP_ENABLED`), the compose profile (`coding`), the server
  name (`opencode`), its URL and timeout variables, the six pinned
  `coding_*` tools and the profiles that get it (default and browser, not
  api-server) are unchanged, and it stays in cron jobs. With the flag on, the
  bootstraps write the same `config.yaml` on default and browser as before.
  Three differences, all removals of `opencode` entries (the
  `tools.tool_search.always_include` pins stay, as before):
  - api-server no longer keeps the `opencode` entry it copied from default
    when the profile was created. The old code skipped registering it there
    but never removed the copy, so api-server sessions could call the coding
    tools.
  - Turning the flag off removes the entry from default and browser. Before,
    it stayed until removed by hand.
  - With the flag on, a profile keeps no entry other than `opencode` at
    `opencode-mcp`'s URL.

  `OPENCODE_WORKSPACE_HOST` and `OPENCODE_SERVER_PASSWORD` stay in `.env`, so
  `addon.sh enable opencode` doesn't check them; Compose still stops with its
  own message when either is empty. `opencode` is no longer on the validator's
  list of names core registers.
- OpenCode is on by default. `.env.example` has `OPENCODE_MCP_ENABLED=1`, and
  `scripts/setup.sh` writes 1 when `.env` has no `OPENCODE_MCP_ENABLED` line
  (it wrote 0). An `.env` that already sets the flag keeps its value. Setup
  already asked for `OPENCODE_WORKSPACE_HOST` and generated
  `OPENCODE_SERVER_PASSWORD` on every run.
- `BITWARDEN_LOCAL_ENABLED` (profile `vault`) moved from `sync-profiles.sh`'s
  own table into `addons/bitwarden/addon.json` as a gate, with `vaultwarden`
  and `vaultwarden-tls` as its services. `make up` and `sync-profiles.sh` turn
  the same profiles on and off as before, and an existing `COMPOSE_PROFILES`
  is left as it is; a sync that adds both `bitwarden` and `vault` now writes
  them in that order. `addon.sh disable bitwarden` now also sets
  `BITWARDEN_LOCAL_ENABLED=0` and stops both Vaultwarden services, and
  `enable` doesn't turn local mode back on.
- Vikunja todo lists are a built-in add-on (`addons/vikunja/addon.json`,
  title "Todo lists"), so `addon.sh list`, `enable vikunja` and `disable
  vikunja` work on them (Boundary CR 0032 R1 and R2). `enable` registers the
  schema, starts `vikunja` and `vikunja-proxy`, creates the account and both
  tokens, and reloads Hermes, with no `make`. The flag
  (`VIKUNJA_MCP_ENABLED`), the compose profile (`todo`), the server name
  (`todos`), its URL, the pins and which token each profile gets are
  unchanged. Two differences: the profile `.env` key that holds the token is
  now `TODOS_KEY` (was `VIKUNJA_MCP_TOKEN`, which is left in place and no
  longer read; `make doctor` checks `TODOS_KEY`), and the first `addon.sh enable vikunja` on an install set up
  with `make todo-init` runs `todo.sh init` once more, which replaces both
  tokens. The manifest declares `uses: postgres` and `exposesToAgent: true`:
  the SQL add-on's roles can read the `vikunja` schema.
- Add-on manifests: an `mcp` entry without `instances` may carry `auth`
  (`{header, scheme, env: {ro, rw}}`), naming the `.env` variable that holds
  each level's token. `mcp-plan` lines gain four fields (`keysrc`, `keyenv`,
  `header`, `scheme`) after `all_urls`.
- Add-on manifests: `hooks.prepare`, a script `addon.sh enable` runs on every
  enable before step `flags`. `enable --json` then starts with step
  `prepare`, and a failed prepare leaves the add-on as it was.
- Add-on manifests: `web` (`{service, path}`) names the page a person opens,
  and `addon.sh list --json` gains `web` on every add-on: null, or
  `{service, path, url}` with `url` built from the host port compose
  publishes for that service (null while its gate is off). Vikunja's is
  `http://localhost:3456/login-local`, signed in (Boundary CR 0032 R3);
  Twenty, Actual and n8n give their web apps at `/`.
- Add-on manifests: `data.schemas` lists shared-Postgres schemas, and
  `addon.sh remove --delete-data` drops each one with its `svc_<schema>`
  role, starting `postgres-db` for it when it isn't running. Vikunja declares
  `vikunja`, so removing its data now deletes the lists (Boundary CR 0032
  R4). `plan-remove` output gains `schemas`.
- `scripts/db.sh service-remove <slug> --yes` drops a service schema, its
  role and `compose/postgres/services/<slug>.env`, replacing the hand-run SQL
  in `docs/database.md`.
- `todo.sh prepare` and `todo.sh init` take `--json`: progress goes to stderr,
  and `init` ends with a `done` line naming the account and `todos`.
- The SQL MCP is a built-in add-on (`addons/sql/addon.json`), so
  `addon.sh list`, `enable sql` and `disable sql` work on it. The flag
  (`SQL_MCP_ENABLED`), the compose profile (`db`), the server name (`sql`),
  the URL and timeout variables and the registered entries are unchanged: the
  bootstraps write the same `config.yaml` on every profile as before, with the
  flag on and off. One difference: with the flag on, a profile keeps no entry
  other than `sql` at either sidecar's URL. Before, only `api-server` removed
  such entries, and only at `sql-mcp-rw`; a hand-added copy under another key
  is now removed on every profile.
- Add-on manifests: two `mcp` entries may share a `name` when their
  `mcp.profiles` have no profile in common. Before, names had to be unique
  within an add-on. `sql` is no longer on the validator's list of names core
  registers; the directory check keeps other add-ons off it instead.
- A tool-loop guardrail stop now reaches dashboard gateway clients as
  `message.delta` (Boundary CR 0029 R3). Upstream Hermes streams the stop
  note only to the CLI's display callback; the gateway's `message.delta`
  sender is a different callback, so the note arrived only as
  `message.complete.text`, and a client that builds the reply from deltas
  showed an empty turn. The new overlay `patch-guardrail-halt-stream.py`
  sends it to both, except while a `hold_stream` plugin holds the turn.
  Clients should still show `message.complete.text` when no delta arrived
  ([docs/hermes.md](docs/hermes.md#the-reply-a-client-shows)). That section
  as of v0.3.14 said a guardrail stop already streamed on this stack; it
  didn't, and the section is corrected.

## v0.3.14 — 2026-11-11

Not run on a live stack yet: the Bitwarden broker reading the instance store
(on Linux in particular), Actual budgets under per-instance `bind`, and the
detector add-on with a real provider key. Every test for them uses stubs.

### Upgrade steps

1. **Without `make`** (Boundary's start path, or a plain `docker compose
   up`): run `./scripts/addon-dirs.sh` before compose, in place of v0.3.13's
   `./scripts/crm.sh ensure` and `./scripts/budget.sh ensure`. It creates
   `<data root>/addons/<id>/{config,instances,secrets}` (0700) for every
   add-on, enabled or not, so the Hermes bootstraps' bind mounts of
   `addons/twenty` and `addons/actual/instances` find real directories. `make
   ensure-local` and `setup.sh` run it. The two `ensure` commands still work.
2. `compose/twenty/workspaces/<slug>.env` files are no longer read. Delete any
   left over, since they hold API keys, and add remote workspaces again with
   `make crm-add`. Boundary: stop reading and writing that folder before
   moving the pin.
3. LightRAG is registered on the default profile too, read-only with the same
   five tools as on `api-server` and `browser`. After the next bootstrap run
   with `LIGHTRAG_MCP_ENABLED=1`, any other entry at LightRAG's URL on
   default (a hand-made `lightrag-mcp`, for example) is removed. With the flag
   off, entries at that URL are removed from default as well. To keep
   LightRAG out of chat, run `./scripts/addon.sh disable lightrag`.
4. Add-on manifests outside this repo that use a removed field (below) fail
   validation and are skipped with a warning until the field is taken out.
5. Bitwarden: the secret files the stack secrets sync wrote (Twenty keys,
   Postgres service passwords, CalDAV passwords) stay where they are; edit them
   by hand from now on. Delete `TWENTY_SECRETS_DIR` from `.env`. Boundary
   never called the sync, so it needs no change.
6. Bitwarden: account files (`compose/bitwarden/accounts/<slug>.env`) are no
   longer read, and nothing migrates them. Connect each account again with
   `make vault-add FORCE=1` (the store already lists it, so plain
   `make vault-add` refuses with "exists") or from Boundary (disconnect it
   first if Boundary still lists it), then delete the folder; `make doctor` warns while it holds
   `.env` files. Accounts connected before this release are refused with
   `missing_client_id` until connected again. Local mode: run `make
   vault-init` again; it writes the local account from `local/state` without
   signing in. Boundary: `status --json` can now report `bad_slug` and
   `missing_client_id` as the `error` of a `refused` line.
7. Bitwarden on Linux: the broker and `bitwarden-setup` now run as
   `HERMES_UID:HERMES_GID`, which must equal your `id -u` and `id -g`. Before
   `make up`, give the Bitwarden data folder back to your user once:

   ```bash
   sudo chown -R "$(id -u):$(id -g)" data/addons/bitwarden
   ```

   with your `BITWARDEN_HOST_DATA_DIR` in place of `data/addons/bitwarden` if
   you set one. macOS (Docker Desktop) needs nothing. The old
   `<project>_bitwarden_sync` volume is unused; `docker volume rm` removes it.
8. Actual Budget: the single budget is gone, with no migration.
   `ACTUAL_BUDGET_FILE`, `ACTUAL_ACCESS` and `compose/actual/budget.env` are no
   longer read. Delete them, and a `budget` entry left in a Hermes profile's
   `mcp_servers`, and connect the budget again with `make budget-connect`.
   Connected budgets keep working, but each becomes read-only on every profile
   until `./scripts/budget.sh access <slug> write` gives it a `bind`. Their old
   `access` and `profile` fields in `instances/<slug>.json` are ignored.
   **Boundary must change before moving the pin:** connect no longer accepts
   `profile` or `access` (send `bind`, or call `budget.sh access` afterwards),
   `budget.sh access` and connect report `mcp: ["budget-<slug>"]` instead of
   `budget-<slug>-ro` and `budget-<slug>`, and a row's write access is read
   from `bind`.
9. Image pins moved for security fixes (see Changes). If `.env` sets
   `N8N_IMAGE`, `VIKUNJA_IMAGE` or `MCP_SEARXNG_IMAGE`, update it or delete
   the line. n8n 2.47.4 and Vikunja 2.8.0 migrate their databases on first
   start, forward only, so back up first: copy n8n's directory as in
   v0.3.3's step 13 (`docker compose --profile automation cp
   n8n:/home/node/.n8n ./n8n-before-2.47.4`), and run `./scripts/db.sh
   backup` for Vikunja's schema in the shared database.
   Existing Vikunja MCP tokens keep working, because Vikunja renames their
   stored permission keys during the upgrade. With `calendar` enabled, run
   `docker compose --profile calendar build caldav-mcp` before `up`.
10. Hermes Agent v0.23.1 (from v0.22.7); WebUI stays at 0.52.544, still the
   latest stable release. Back up `data/hermes` with `hermes` stopped, then run
   `make hermes-upgrade AGENT=v0.23.1 WEBUI=0.52.544` and the verification
   block in [docs/hermes-webui.md](docs/hermes-webui.md#verification). The
   first start migrates each profile's `config.yaml` from `_config_version`
   52 to 53; the bootstraps write nothing else different. The overlays still
   apply to v0.22.7, so an app that pins `HERMES_AGENT_IMAGE_TAG=v0.22.7`
   keeps working on this release. The stack never calls `hermes mcp serve`
   (now the `mcp-serve` plugin), names none of the merged Office skills, and
   leaves `plugins.auto_apply` at its default (off).
   Every `hermes` CLI call in the v0.23.1 container prints `install out of
   sync (pnpm: not installed or outdated)`. It comes from the upstream image's
   package check; the gateways, dashboard and WebUI ran normally with it.

### New services

- `detector` and `detector-mcp`, the AI text detector add-on (Boundary CR
  0030 R1–R2, [docs/detector.md](docs/detector.md)). Off by default; turn it
  on with `./scripts/addon.sh enable detector`. `detector` sends checked text
  to Pangram or GPTZero under the user's key and publishes
  `127.0.0.1:${DETECTOR_PORT:-8790}` for `POST /check`, which needs the bearer
  token in `data/addons/detector/secrets/http_token` (written by
  `enable`). The token is not in `.env`, so Hermes profiles never see it.
  `detector-mcp` starts only with the add-on's agent setting
  (`DETECTOR_AGENT_ENABLED`) and offers `check_text` on the default and
  browser profiles, never on `api-server` or in cron. `hermes` joins the new
  internal `detector-agent` network. Neither provider adapter has run against
  the real API; GPTZero's field names come from third-party descriptions.

### New optional `.env` keys

- `DETECTOR_ENABLED`, `DETECTOR_AGENT_ENABLED` (set by `addon.sh`) and
  `DETECTOR_PORT` (default 8790).

### Changes

- Twenty workspaces are registered at `<url>/mcp?mode=meta` (Boundary CR 0029
  R1). Since Twenty 2.56 bare `/mcp` lists every record tool and none of the
  catalog tools the stack pins; a hosted workspace listed 309. 2.55 answers
  `?mode=meta` with the same seven tools as before. The next bootstrap run
  rewrites existing `crm-<slug>` entries. `crm.sh connect` (and `crm-add`)
  lists the tools with one key and fails with a new error, `no_catalog`, when
  `get_tool_catalog`, `learn_tools` or `execute_tool` is missing; its message
  names the tool count and the missing tools. **Boundary:** `no_catalog` is a
  new `error` from `addon.sh connect twenty`. `make doctor` prints each
  workspace's tool count and whether the catalog tools are there.
- Pinned MCP tool names longer than 64 characters now match the shortened
  name Hermes registers (the first 55 characters, `_` and 8 hex digits of the
  name's SHA-256) (CR 0029 R2). Before, such a pin matched nothing. A Twenty
  slug of 28 or more characters hit this on `list_object_metadata_names`.
- [docs/hermes.md](docs/hermes.md#the-reply-a-client-shows) states which
  reply a gateway client shows: `message.complete.text` when no
  `message.delta` arrived, unless `response_previewed` is set (CR 0029 R3).
- Hermes v0.23.1 overlay fixes. Three anchors moved, and each patch now
  accepts both the v0.22.7 and the v0.23 shape. `patch-kanban-wake`:
  `_kb_poll_board` gained upstream's stray-delegate reclaim arguments.
  `patch-bitwarden-broker-fill`: `_fill_bound_page` takes `with_identifier`.
  On v0.23's `target='preview'` (Hermes Desktop's in-app browser) a
  `bwbroker:` fill refuses with `supervisor_required` rather than write into
  the managed browser's tab. `patch-intent-ack`: v0.23 already ignores tool
  results from earlier turns (#69778), so on v0.23 the overlay only raises
  the reply limit from 1,200 to 4,000 characters for a reply that opens with
  an ack. New `scripts/test-intent-ack.py`; until now that overlay had no
  test and failed only at container start, with a warning.
- Security pin bumps:
  - **n8n** 2.43.7 → 2.47.4, past the 2026-10-28 advisories fixed in 2.45.5
    and 2.46.1 (two of them high: workflow expression isolation, the
    GraphicsMagick config). Since 2.44, n8n refuses to create or update
    workflows that use deprecated nodes.
  - **Vikunja** 2.7.0 → 2.8.0, which carries the 41 security fixes from 2.7.1
    and 19 from 2.8.0. `todo.sh` now looks up bucket permission keys in
    `/api/v1/routes`, because 2.7.1 renamed them and 2.8.0 rejects the old
    names when minting tokens. `views_buckets_tasks` changed meaning: it was
    the POST that moves a task and is now the GET that lists bucket tasks.
    Checked against throwaway 2.7.0 and 2.8.0 servers, including tokens
    minted on 2.7.0 and then upgraded.
  - **Vaultwarden** 1.37.4 → 1.37.5 (digest-pinned), for two medium
    advisories (website icons, which the stack turns off, and emergency
    access). 1.37.5 refuses to start on invalid config values.
  - **mcp-searxng** 2.7.0 → 2.10.1. Images before 2.8.1 bundle a Node runtime
    with a high-severity Brotli decoder advisory. The later releases only add
    options.
  - **caldav-mcp** 0.1.1 → 0.2.1 (`gelse/caldav-mcp` at `d95eaec`). Fixes
    `caldav_update_event` failing with "Internal error" when it changes start
    or end. 0.2.0's breaking credential change applies only when `CALDAV_URL`
    is set on the server, and the stack sends credentials as headers.
- Manifests take an optional `store` block (Boundary CR 0027 R4). Its one
  field, `store.dataLeaves`, says what leaves this Mac and where it goes, and
  `validate` requires it when `permissions.egress` includes `internet`. Every
  built-in add-on with `internet` has one. `addon.sh list --json` now returns
  `description` and `store` on each entry (R5), `store` as `{}` when a
  manifest has none. R1–R3 (category, keywords, example questions) are not
  done.
- The `email` add-on has now had its first run on a real IMAP account
  (INBOX, a ten-day `since` window): `run email mailboxes` listed the
  mailboxes and the first pass indexed every message in scope with none
  unreadable or failed. The "not tested on a real account" note under
  v0.3.13 and "IMAP login and TLS" under v0.3.6 no longer apply. Drafts
  (`APPEND` to a real Drafts mailbox) and Proton through Bridge still
  haven't had a real run.
- Boundary's dashboard contract has now run on a live stack under
  `multiplex`: over `/api/ws` (9119), `session.create` and `prompt.submit`
  ran turns to `message.complete`, `turn.heartbeat` arrived every 30 s
  during a two-and-a-half-minute turn and stopped at `message.complete`,
  and `session.live_status` reported `working` mid-turn and `idle` after.
  The "Boundary under `multiplex`" note under v0.3.6 no longer applies,
  apart from the upstream `.env` read on the event loop it describes,
  which v0.22.7 still has. The dashboard's own Chat page runs the terminal
  UI over `/api/pty` and never receives turn events on `/api/ws`, so test
  this contract with a client of `/api/ws`, not by watching that page.
- `addon.sh enable`, `run` and hooks that run in a compose service now run
  `docker compose build --quiet` on their services first. Before, a service
  built from this repo (`email-indexer`, `email-mcp`, `email-drafts-mcp`,
  `email-outbox`, among others) kept running whatever image was built first,
  so an install that had built it before an update ran old code: `run email
  mailboxes` failed with ``accounts[0] needs a non-empty `mailboxes` list``
  on an account without mailboxes. An unchanged build is a cache hit. A
  failed build is `compose_failed` at step `start` (`enable`) or exit 4
  (`run`); the step names and their order are unchanged.
- Per-instance binding: an instance file may hold `bind`, a map from Hermes
  profile to `ro` or `rw` that replaces the manifest's `mcp.profiles` for that
  instance. `addon.sh connect` and `configure --instance` take it in the JSON
  on stdin, `check-instance` validates it, and `list --json` shows it. `rw` is
  refused on `api-server`, and an add-on that reads personal data may not name
  `api-server`.
- `mcp.instances` URLs may use `{access}` (`ro` or `rw`, the profile's level)
  and `{slug}`; `auth` and `access` are optional. An entry without `auth` is
  registered with its tool list, less `writeTools` at `ro`. instances-plan
  lines gain a thirteenth field, `tools`. With `permissions.cron` `"ro"`, each
  instance's `rw` URL is fenced out of cron.
- Actual Budget registers through `mcp.instances`: one `budget-<slug>` entry
  per budget and profile, at `actual-mcp-ro` or `actual-mcp-rw` by level.
  Budgets now reach `api-server` read-only, as Twenty's workspaces do. The
  read/write server serves a budget only when its `bind` gives some profile
  `rw`. A budget on the local server stays registered while
  `ACTUAL_LOCAL_ENABLED` is off; its calls fail until the server is back.
  `scripts/lib/actual_rows.py` and the bootstrap's Actual row code are gone.
- Fixed: on Linux, `addon.sh enable` checked `HERMES_UID` and `HERMES_GID`,
  and created the add-on's store directories, only for add-ons whose
  manifest declares `mounts`. It now does both whenever an add-on service
  runs as `HERMES_UID` in `docker-compose.yml`, which covers Bitwarden's
  broker and email-local's servers. `plan-enable` reports those services as
  `hermesUser`.
- Fixed: `addon.sh connect bitwarden --force` failed, because `vault.sh add`
  refused the `--replace` the hook gets. `vault.sh add --replace --json` now
  replaces the account, keeping the old instance file and secrets as backups
  until the new key signs in and putting them back if it doesn't.
- Removed the `mcp.service` `{ro, rw}` map and `mcp.env.access`, whose only
  user was Actual's single budget.
- `budget.sh`: removed `init` without `--server-only` (and `--rotate`), `add`,
  `check`, `remove` and `access read|write` without a slug, with `make
  budget-init`, `budget-add` and `budget-remove`. `make budget-access` is now
  `SLUG=<slug> ACCESS=read|write`. `status --json` lines drop `profile` and the
  `bad_access` state; `access` is derived from `bind`. `open` serves the
  bundled server only. The actual-mcp containers no longer mount
  `/app/.env`, and `/mcp`, `/sse` and `/messages` on them answer 404.

- Removed manifest fields, unused by any built-in add-on or replaced:
  `onToggle` (and `addon.sh`'s `recreate` step), `services.<name>.volumes`
  (use `data.volumes`), `services.<name>.oneshot`, `mcp.unmanaged`, and the
  `upgrade`, `backup` and `restore` hooks (`hooks.init` stays). A manifest
  that still has one is refused with a message naming the field.
  `addon_cli.py toggle-script` is gone.
- A service is now a one-shot when another compose service depends on it
  with `condition: service_completed_successfully` in `docker-compose.yml`;
  `addon.sh enable` and `remove` read that instead of the manifest.
  `addon.sh list --json` still reports `oneshot` per service. n8n's
  `n8n-import` is the only add-on one-shot.
- The validator accepts built-in manifests only: the packaged-add-on rules
  (image digests, `official` and `community` feeds and their refusals) are
  gone from the code and stay in the spec as design. `validate()` no longer
  takes a source argument.
- `addon.sh list --json`'s `hooks` no longer lists `backup` or `restore`.
  The `done` line's `restart` is always `[]`.
- The email-imap image (`email-indexer`, `email-outbox`) builds from
  `compose/email-imap/` instead of the repo root, and imports nothing from
  `scripts/lib`. The mail library moved from `scripts/lib/` to
  `compose/email-imap/lib/` (`mail_*.py`, `mail_*.js`, `jxa.py`,
  `email_addon.py`), and `mail-index.py` and `mail-drafts.py` to
  `compose/email-imap/`. `scripts/mail-index.py` and `scripts/mail-drafts.py`
  still work and run the moved files. Paths inside the image are unchanged.
  A compose override that sets `build.dockerfile:
  compose/email-imap/Dockerfile` for these services must drop it.

- New `scripts/addon-dirs.sh` creates every add-on's store directories; no
  add-on script has to run before core starts.
- Removed `crm.sh migrate`, the workspace-file import that `crm.sh ensure`,
  `init`, `add`, `remove`, `access`, `login-link` and `open` ran, and `make
  doctor`'s warnings about leftover workspace files.
  `compose/twenty/workspace.env.example` and `compose/twenty/workspaces/` are
  gone from the repo; the folder stays gitignored.
- Removed the Bitwarden stack secrets sync: `make secrets-sync`,
  `vault.sh secrets-sync`, the `bitwarden-secrets-sync` service and the
  broker's `GET /secrets` route on its Unix socket (the socket still takes
  manual unlocks). `make up` no longer runs a sync. Local mode no longer
  creates the "Stack secrets" collection; existing ones stay in Vaultwarden.
  `TWENTY_SECRETS_DIR` and
  `compose/twenty/no-secrets/` are gone. The Bitwarden manifest drops
  `hooks.backup` and `hooks.restore`; `vault.sh backup` and `restore` are
  unchanged.
- The Bitwarden broker reads its accounts from the add-on instance store,
  `<data root>/addons/bitwarden/instances/<slug>.json`, mounted read-only at
  `/store/instances` (`BITWARDEN_INSTANCES_DIR`), with each API key's
  `client_id` in `secrets/<slug>/client_id`. The slug rule is the store's in
  the broker, `bitwarden-setup` and `vault.sh`. `vault.sh add` writes the
  instance file through `scripts/lib/addon_store.py` before it restarts the
  broker and removes it on a failed sign-in; `remove` deletes it before the
  restart. Terminal add and remove no longer call `addon.sh configure`, and
  `make up` no longer records account files in the store. The local account
  is `broker/local-account.json` plus `secrets/local/client_id`, outside the
  store. Removed: the account-file parser, `BITWARDEN_ACCOUNTS_DIR`,
  `VAULT_ACCOUNTS_DIR`, `VAULT_ADDON_SH`, `VAULT_ADDON_STORE`, the
  `compose/bitwarden/accounts` mounts and `make doctor`'s
  `BW_SECRETS_ITEM_SCOPE` warning. `vault.sh backup` copies the instance
  files and the local account in place of the account files.
- `bitwarden-broker` and `bitwarden-setup` run as `HERMES_UID:HERMES_GID`
  instead of uid 10001, so on Linux they read the store's 0700 `instances/`
  as the host user does. The manual-unlock socket's folder,
  `/run/bitwarden-sync`, is a tmpfs owned by that user; the `bitwarden_sync`
  volume is gone. `vault.sh` no longer reaches files through
  `bitwarden-setup` or prints `chown 10001` hints: a path it cannot use stops
  it with the chown below.

## v0.3.13 — 2026-11-10

Every add-on manifest field added in this release is experimental: `gates`, `commands`, `mounts`, `instances` and `mcp.instances`,
`mcp.unmanaged`, the lifecycle fields (`services.<name>.oneshot`, `hooks`,
`instances.connect`, `instances.disconnect`, `instances.errors`,
`instances.optional`, `transient`, `onToggle`, `data`, `backup`), and the
`result` and `retryAfter` fields of hook lines. A later 0.3.x patch may
rename or reshape them.

### Upgrade steps

1. `make up`. It recreates `hermes` once on every install, whether or not
   you use the new `email` add-on: `hermes` joins the internal `email`
   network, and `BITWARDEN_ENABLED` left its environment (see "Turning
   Bitwarden on or off" under Changes). The `email` network stays empty while
   the add-on is off. Both Hermes bootstraps re-run once, because their
   environment gains the `EMAIL_*`, `LIGHTRAG_MCP_*TIMEOUT`,
   `TWENTY_MCP_*TIMEOUT`, `ACTUAL_BUDGET_FILE` and `ACTUAL_LOCAL_ENABLED` keys
   and new mounts. The same run:
   - creates `data/addons/actual/{instances,secrets}` and
     `data/addons/twenty/{instances,secrets}` (0700) through `make
     ensure-local`;
   - imports any `compose/twenty/workspaces/<slug>.env` into
     `data/addons/twenty/` and renames it `<slug>.env.migrated` (step 4);
   - records accounts added with `vault.sh add` before this release in the
     add-on store, so Boundary can disconnect them. An account whose slug does
     not start with a letter or is longer than 31 characters stays out of the
     store, and `make up` says so;
   - runs `./scripts/vault.sh reload-plugins`.
2. With Bitwarden enabled, rebuild the broker image, since `make up` and
   `addon.sh enable` don't rebuild it: `docker compose --profile core
   --profile bitwarden build bitwarden-broker`, then `./scripts/vault.sh
   follow-hermes`. An image built before 2026-11-09 has no `broker.cli`, and
   every `vault.sh` command that asks the broker for account state fails with
   it.
3. With Actual enabled, rebuild the locally built MCP image, since `make up`
   doesn't rebuild it: `docker compose up -d --build actual-mcp-rw
   actual-mcp-ro`. The old image has no session-token sign-in and no
   launcher, so connected budgets get no MCP server until it is rebuilt.
4. Twenty's workspaces move to the add-on store:
   1. `make up` (or `./scripts/crm.sh migrate`) imports the workspace files.
      Values lose surrounding whitespace, and of a repeated key the last line
      counts, as the old bootstrap read it. A file with an invalid name,
      whitespace inside a key or a URL with `user:password@` is skipped with a
      message and stays in place; fix it and run `./scripts/crm.sh migrate`
      again. `make doctor` lists the files still waiting, and `crm.sh init`
      refuses while one for its slug, or one on the local instance, is left.
      If `crm.sh ensure` warns that it can't set the store to 0700, `chown` it
      to your user as the warning says.
   2. `make hermes-reload` (a bootstrap run) rewrites the profile `.env`
      lines: `TWENTY_<SLUG>_KEY` becomes `CRM_<SLUG>_KEY`.
   3. With Bitwarden's `twenty/<slug>/key-ro` and `key-rw` items, run `make
      secrets-sync` after the migration; the items now update the files in
      `data/addons/twenty/secrets/`, not the old workspace files.
5. **Without `make`** (Boundary's start path, or a plain `docker compose
   up`):
   - Run `./scripts/crm.sh ensure` and `./scripts/budget.sh ensure` (or `make
     ensure-local`) before compose. Until then Hermes registers no `crm-*`
     entry, the Twenty workspace files are not migrated, and on Linux Docker
     creates the missing bind-mount directories owned by root.
   - After running the bootstraps, run `./scripts/vault.sh reload-plugins`.
   - After recreating `hermes` with `BITWARDEN_ENABLED=1`, run
     `./scripts/vault.sh follow-hermes`, as for any recreate.
6. A checkout used as the compose project directory needs
   `scripts/lib/actual_rows.py` (mounted by both bootstraps),
   `scripts/generate-n8n-credentials.js` (mounted by `n8n-import`) and
   `compose/email-imap/` (the build context of the email add-on's image).
7. Compose overlays: the bootstraps' `/bootstrap/twenty-workspaces` mount and
   `TWENTY_WORKSPACES_DIR` are gone, replaced by
   `/bootstrap/addon-data/twenty` and `ADDON_DATA_DIR`.
   `bitwarden-secrets-sync`'s `/targets/twenty-workspaces` became
   `/targets/twenty-keys`. An overlay that moved the old paths now adds a
   mount nothing reads; point it at the new container path. No path in the
   stable list in [docs/extending.md](docs/extending.md#add-or-change-mounts)
   changed.
8. A hand-added MCP key on the default profile (or on browser) at the GPT
   Researcher or Actual Budget URL is removed on the next bootstrap while that
   add-on is enabled. The stack's own keys stay: `gptr`, and `budget` while
   `ACTUAL_BUDGET_FILE` names a budget file (without one, `budget` is dropped
   too). Connected budgets' `budget-<slug>` entries are on their own URLs and
   are not affected. Point your key at a different URL, or use the stack's
   key. See "Other MCP keys at an add-on's URL are dropped" under Changes.
9. `LIGHTRAG_MCP_TIMEOUT`, `LIGHTRAG_MCP_CONNECT_TIMEOUT`,
   `TWENTY_MCP_TIMEOUT` and `TWENTY_MCP_CONNECT_TIMEOUT` set in `.env` now
   take effect. Compose did not pass them to the bootstraps before, so the
   defaults (120 and 30 seconds for LightRAG, 60 and 30 for Twenty) applied
   whatever `.env` said. Check any values you set.
10. **Boundary:** Bitwarden access requests are approved by moving the login
    into the agent's folder or collection in a Bitwarden app; `make
    vault-grant`, `vault.sh grant` and `bitwarden-setup grant` are gone. The
    release reply drops `returned`, which v0.3.12 shipped, and is now
    `{"released": true}`. See "`make vault-grant` and `vault.sh grant` are
    gone" under Changes.

### New services

All are off by default. `scripts/addon.sh enable email` turns them on; see
[docs/email.md](docs/email.md).

- `email-indexer` and `email-mcp` (profile `email`, flag `EMAIL_ENABLED`):
  index IMAP accounts read-only and serve the index over MCP as `email`.
- `email-outbox` and `email-drafts-mcp` (profile `email-drafts`, flag
  `EMAIL_DRAFTS_ENABLED`): queue drafts over MCP as `email-drafts` and save
  them to each account's Drafts mailbox over IMAP. Nothing is sent.

`email-indexer` and `email-outbox` build the image
`${IMAGE_PREFIX:-assistant}-email-imap:local` from
`compose/email-imap/Dockerfile` on first use; `email-mcp` and
`email-drafts-mcp` reuse the `mail-mcp` and `mail-drafts-mcp` images. New
networks: `email` (internal; `hermes`, `email-mcp`, `email-drafts-mcp`) and
`email-egress` (`email-indexer`, `email-outbox`). New volumes: `email_index`
and `email_drafts`.

The new compose profile `crm-mcp` selects no service; `TWENTY_MCP_ENABLED=1`
adds it to `COMPOSE_PROFILES`.

### New optional `.env` keys

Defaults keep the previous behaviour. `setup.sh` fills in none of them.

- `EMAIL_ENABLED=0`, `EMAIL_DRAFTS_ENABLED=0` (commented out in
  `.env.example`): start the `email` and `email-drafts` profiles.
  `scripts/addon.sh enable email` and the add-on's `drafts` setting set
  them; accounts, settings and passwords live under `data/addons/email/`.
- `TWENTY_MCP_TIMEOUT=60`, `TWENTY_MCP_CONNECT_TIMEOUT=30` (no line in
  `.env.example`): seconds Hermes waits for a call and for the first
  connection on every `crm-*` server.

### Changes

#### Connected Actual budgets
- **`addon.sh connect actual --instance <slug>`** connects a budget on the
  bundled or a remote Actual server (stdin keys `server`, `sync_id`,
  `session_token` or `password`, `encryption_password`, `profile`, `access`).
  The add-on must be enabled first: `connect` on a disabled add-on stores the
  budget, but Hermes registers no entry for it. `make budget-connect SLUG=...
  URL=... [ACCESS=write] [SYNC_ID=...]` asks for the passwords without echo,
  pipes the JSON to it and refuses while `ACTUAL_MCP_ENABLED` is off; `make
  budget-disconnect SLUG=...` removes the budget. Both print `[budget]` lines.
  Only the session token is stored, under `data/addons/actual/secrets/`; the
  password is used once. A slug starts with a letter, then up to 30 of
  `a-z`, `0-9` and `-`. Only the `default` Hermes profile is supported
  (`browser` mirrors it).
- **New `budget.sh` commands:** `budgets --json`, `status [--slug] --json`,
  `access <slug> read|write --json`, `init --server-only` (the manifest's init
  hook), `connect` and `disconnect` (its hooks) and `ensure`, which `make
  ensure-local` runs to create `data/addons/actual/{instances,secrets}` (0700).
  `actual-admin.mjs` signs in with `ACTUAL_SESSION_TOKEN` and exits 5
  (`no_access`) or 6 (`unreachable`). `make doctor` shows each connected
  budget's state.
- **Launcher in the `actual-mcp` containers:** one child per connected budget
  at `/<slug>/mcp`. It polls the store every 2 s, restarts a child when any of
  its files change and deletes its cache on every stop. `/mcp` is unchanged.
- **New mounts:** both MCP containers mount `data/addons/actual` read-only at
  `/budgets`, and the Hermes bootstraps mount `data/addons/actual/instances`
  read-only. Without `make`, run `./scripts/budget.sh ensure` before compose,
  or on Linux Docker creates the directories owned by root.
- **Hermes entries:** `budget-<slug>-ro` for every connected budget and
  `budget-<slug>` for `write` ones, on `default` and `browser`. The cron fence
  now matches add-on services by scheme, host and port, so `budget-<slug>`
  stays out of cron.
- **The single `budget` entry** registers only while `ACTUAL_BUDGET_FILE` names
  a budget file. `make budget-remove` keeps `ACTUAL_MCP_ENABLED=1` while any
  connected budget exists.
- **Manifest:** the `local` setting owns `ACTUAL_LOCAL_ENABLED`, and the
  manifest gains `instances` settings and hooks (with `optional: true`, so
  `addon.sh enable actual` works before any budget is connected), `data` paths
  and volumes, and the error names `bad_access`, `encryption_password` and
  `unknown_profile`. `addon.sh disable actual` now sets
  `ACTUAL_LOCAL_ENABLED=0` and stops `actual-server`; `addon.sh enable actual`
  turns it back on when `local` is stored. When the flag is on and `local`
  isn't stored (a v0.3.12 install that set `ACTUAL_LOCAL_ENABLED=1` by hand),
  `disable` stores `local` as true first, so the next `enable` restores it.
  This holds for every add-on whose bool setting owns a gate flag.
  `make budget-*` commands are unaffected.
- **Replacing a connection:** `make budget-connect ... FORCE=1` passes
  `--force` to `addon.sh connect`, which runs `budget.sh connect --slug <slug>
  --replace --json`. The hook makes the same checks as for a new connection and
  overwrites the secret files only if they pass.
- **First budget in `enable`'s result:** `budget.sh init --server-only --json`
  adds `"result": {"sync_id": ..., "name": ...}` to its `done` line when the
  server has exactly one budget afterwards (`sync_id` and `name` stay at the
  top level). With several or none there is no `result`.
- **Local budgets while the local server is off:** with `ACTUAL_LOCAL_ENABLED`
  off, the Hermes bootstraps skip rows whose server is `local` and drop their
  entries; remote rows are unaffected. Both bootstrap services now get
  `ACTUAL_LOCAL_ENABLED`, so toggling it re-runs the registration (this
  recreates the two one-shot bootstrap services once on the next `up`).
  `budget.sh status` reports such rows as `server_off`, and `make doctor`
  warns with the steps to turn the server back on.
- **The init hook** (`budget.sh init --server-only`) does nothing while
  `ACTUAL_LOCAL_ENABLED` is off, so `addon.sh enable actual` works on a
  remote-only install. Turning the bundled server on later takes `addon.sh
  enable actual --reinit` to set it up. On a v0.3.12 local install,
  `server: "local"` signs in with the password in `compose/actual/budget.env`
  and copies it to `data/addons/actual/secrets/server_password`.
- **Limits:** on Linux the host user must be uid 1000 (`HERMES_UID`, the
  default), because the MCP containers read the mode-600 secret files as uid
  1000; `budget.sh connect` refuses another uid with `not_found`, and `make
  doctor` flags it. A password change on an Actual server, or turning OpenID on, ends every
  connected budget's session; `budget.sh status` shows `token_expired` until
  each is reconnected. A write made in the seconds between a good sync and the
  background push can still be stranded if the session ends right then.
- Not run on a live stack yet.

#### Other changes

- **`sync-profiles.sh` is faster.** It reads `.env` once, and every add-on
  manifest in one `awk` run, instead of running `grep` and `sed` per flag and
  per key. That is about 15 processes per run instead of about 180, and 0.04 s
  instead of about 0.6 s on macOS. `make up` and every `addon.sh enable` and
  `disable` run it. Its output and `.env` changes are unchanged, with one
  exception. For a `.env` that does not end in a newline, `upsert_env` appends
  the next key onto the last line, as before. The old script then re-read the
  merged line and acted on the wrong value, and the new one uses the value the
  file started with.
- **`addon.sh connect --force` and hook results** (CR 0026 R7). `connect
  <short-id> --instance <slug> --force` replaces an existing instance: the
  `connect` hook gets `--slug <slug> --replace --json`, and only after it
  passes is the instance rewritten from the new values alone, so settings left
  out fall back to their defaults and stored secrets left out are deleted. A
  failed hook leaves the old instance untouched. The `done` line then has
  `"replaced":true`; `--force` on an unknown slug is a plain connect. An
  `init` or `connect` hook's `done` line may carry a `result` object, which
  `enable` or `connect` passes on as `result` in its own `done` line, keeping
  string, number and bool values only. See the addon.sh section of
  `docs/extending.md`.
- **Bitwarden accounts from Boundary.** `addon.sh connect bitwarden --instance
  S --json` and `disconnect` call `vault.sh add --json` and `remove --json`.
  `status --json`, `unlock --json`, `lock --json` and `sync --json` give Boundary
  the account states and the unlock and sync actions; see the Boundary section
  of `docs/bitwarden.md`. Connect restarts the broker, and disconnect restarts
  it when it is running; a restart locks the other `manual` accounts, and the
  done message names them. A disconnect retried after a failed restart ends
  with `done` and drops the store entry. New slugs start
  with a letter and have at most 31 characters. `make vault-add` and
  `make vault-remove` keep the add-on store's entries in step.
- **The broker signs in `manual` accounts at start.** They stay locked; a wrong
  API key shows as `login_refused` at once. `bw` stays signed in across broker
  restarts, so the start sign-in checks the key only the first time and does
  not catch a key revoked later. `GET /accounts` gains `logged_in` and
  `retry_after`.
- **`make vault-grant` and `vault.sh grant` are gone.** Approve a request by
  moving the login into the agent's folder or collection in a Bitwarden app;
  the next sync marks the pending request done. `bitwarden_release_access`
  denylists the login and no longer moves it out of the agent's folder or
  collection, so you move it in a Bitwarden app. The broker never lists or
  fills a denylisted login meanwhile, and the next sync that no longer finds it
  in scope drops the denylist entry. `vault.sh requests --json` (and
  `GET /requests`) returns `pending` and `recent` and no longer has an
  `unreturned` key. The release reply is `{"released": true}` without
  `returned`, and `bitwarden-setup` has no `grant` command, `--site` or
  `--item`. `python3 -m broker.cli requests` has no `--tsv`.
- **`addon.sh` relays `retryAfter`.** A hook's error line may carry a positive
  integer `retryAfter` (seconds); the add-on's error line then has the same
  field, for any add-on.
- **Mail.app email is a built-in add-on** (`addons/email-local/addon.json`),
  a manifest over the existing `mail-mcp` and `mail-drafts-mcp` services.
  Nothing an install sets changes: the flags `MAIL_MCP_ENABLED` and
  `MAIL_DRAFTS_ENABLED`, the profiles `mail` and `mail-drafts`, the MCP names
  `mail` and `drafts`, the `MAIL_*_URL` and timeout overrides, and the host
  apps and their install. The bootstrap registers both servers through the
  add-on path instead of its own functions, so `addon.sh list --json` now
  includes `email-local` with `platform: macos`.
- **New `email` add-on** (`addons/email/addon.json`): read-only email over
  IMAP accounts, configured through `scripts/addon.sh` with no host helper.
  Four services: `email-indexer` and `email-outbox` (profiles `email` and
  `email-drafts`) hold the account passwords as files under
  `data/addons/email/secrets/` and join only the new `email-egress` network;
  `email-mcp` and `email-drafts-mcp` hold no password and join only the new
  internal `email` network, which `hermes` also joins. Flags are
  `EMAIL_ENABLED` and the gate `EMAIL_DRAFTS_ENABLED` (set by the `drafts`
  setting). The index and the drafts queue live in the named volumes
  `email_index` and `email_drafts`, which `disable email --purge` deletes. MCP
  names are `email` and `email-drafts`, never offered to `api-server` or cron.
  `security = "plain"` is allowed only for `localhost`, `127.0.0.1`,
  `host.docker.internal` and `greenmail`; Proton Bridge goes through
  `host.docker.internal`. A multi-line PEM `tls_ca` can be stored, because the
  add-on has no connect hook. Not tested on a real account yet; see
  [docs/email.md](docs/email.md#first-real-run-email). An account without
  `mailboxes`, or with a setting the indexer refuses, is skipped with a
  log line naming its slug while the other accounts run.
- **One IMAP account failing no longer stops the others** (`email` and
  `email-local`'s IMAP source). A refused or missing password, or a server
  that can't be reached, is logged as before; the pass then indexes the other
  accounts and keeps the failed account's rows. `mail-index.py run` prints the
  counts with `"failed": {"<id>": 4}` (or 5) and exits 4 or 5 as before. Under
  `run --every`, the pass's JSON line now has the counts and `failed` beside
  the `"error"` key, where it used to be `{"error": "4"}` alone. The mail
  MCP's error before the first pass now reads "no index yet; the indexer
  hasn't completed a pass".
- **`mail_status` has `failed_accounts`** (`{"<id>": 4}` or 5) for the
  accounts the last pass couldn't read, cleared once a pass reads them. A pass
  where every account fails no longer creates the index or moves
  `last_indexed`.
- **`scripts/addon.sh` lets an exported `ASSISTANT_DATA_ROOT` win over
  `.env`**, as compose and `crm.sh` already did. Before, an exported value was
  ignored when `.env` set one.
- **The drafts watcher rejects an unreadable queue file** (status `rejected`,
  reason "unreadable request") and moves on to the next request, where it used
  to stop on it. This applies to `mail-drafts` on the host, so `email-local`
  too, as well as `email-outbox`.
- **`MAIL_MCP_ENABLED` and `MAIL_DRAFTS_ENABLED` accept `on` and any case**
  (`1`, `true`, `yes`, `on`), in the bootstrap, `make doctor` and
  `mail-triage-cron.sh`. `sync-profiles.sh` already started the containers
  for these values; before, Hermes then left the servers unregistered for
  `True` or `on`.
- **The cron fence also fences by name and configured URL for mail.** Besides
  any server on `mail-mcp:8000` or `mail-drafts-mcp:8000`, cron jobs now lose
  servers named `mail` or `drafts` and servers on the configured
  `MAIL_MCP_URL` or `MAIL_DRAFTS_MCP_URL`.
- **Twenty CRM is a built-in add-on** (`addons/twenty/addon.json`). Boundary can
  move Twenty onto `scripts/addon.sh`: instances are workspaces, with `url`,
  `access`, `local` and two secret keys, and the manifest's connect and
  disconnect hooks call `crm.sh connect` and `crm.sh disconnect`.
  `TWENTY_MCP_ENABLED=1` now also puts `crm-mcp` in `COMPOSE_PROFILES`; the
  profile selects no service. The manifest declares `permissions.cron: true`,
  which is what the stack did before 0.3.13 too: cron jobs keep the `crm-*`
  entries, and a job on the default profile uses a write workspace's
  read/write key.
- **Twenty can be enabled before any workspace exists.** The manifest's
  `instances` block sets `optional: true`, so `addon.sh enable twenty` no
  longer stops with `missing_settings` / `instances:workspace`. Its init hook
  still migrates leftover `compose/twenty/workspaces/*.env` files.
- **Twenty's hook error names** for Boundary: `crm.sh connect` ends with
  `local_mismatch`, `local_off`, `missing_key` or `bad_value` (listed in
  `instances.errors`), or with the shared names `bad_slug`, `login_refused`,
  `no_access`, `timeout` and `server_unreachable`. `crm.sh init --json`
  ends with `bad_slug`, `server_unreachable` or `command_failed`.
- **`crm.sh add` and `remove` output:** the stdout lines name the store
  file, `<data root>/addons/twenty/instances/<slug>.json` as an absolute
  path, instead of `compose/twenty/workspaces/<slug>.env`; renaming a
  leftover workspace file is reported on stderr. `add` now refuses a key with
  whitespace, a quote, a backslash or a control character, and a URL with
  `user:password@` before the host. Exit codes are unchanged.
- **Workspaces moved out of `compose/twenty/workspaces/`** into the add-on
  store `data/addons/twenty/` (`instances/<slug>.json`,
  `secrets/<slug>.key_ro` and `.key_rw`). `crm.sh migrate` imports the old
  files and renames them `.env.migrated`; `make ensure-local` and `crm.sh`
  `init`, `add`, `remove`, `access`, `login-link` and `open` run it.
  `crm.sh add`, `remove` and `access` write the store.
  `compose/twenty/workspace.env.example` is the legacy format and only
  documents what `migrate` reads.
- **Profile `.env` key names changed:** the Hermes bootstrap stores each
  workspace key as `CRM_<SLUG>_KEY`, not `TWENTY_<SLUG>_KEY`, and removes the
  old lines. `config.yaml` references the new name.
- **Bitwarden's Twenty key items write the store.** `twenty/<slug>/key-ro`
  and `key-rw` replace the whole file `secrets/<slug>.key_ro` / `.key_rw`
  under `data/addons/twenty/` instead of lines in a workspace file. A value
  with whitespace or a control character is refused, and a missing file is
  never created. The sync service mounts only that `secrets` folder.
- **`make doctor` reads the store** for Twenty: workspaces, keys present per
  access level (no values printed), and a warning for each workspace file not
  yet migrated, with the reason when it cannot be.
- **`TWENTY_MCP_TIMEOUT` and `TWENTY_MCP_CONNECT_TIMEOUT`** from `.env` now
  reach both Hermes bootstrap services and set the timeouts of every `crm-*`
  server.
- **`mcp.instances` in manifests** (experimental, built-in add-ons): one `mcp_servers`
  entry per stored instance, with the key picked by access. See
  [addons/README.md](addons/README.md).
- **LightRAG is a built-in add-on** (CR 0022 R2): `addons/lightrag/addon.json`
  replaces the hand-written registration in the api-server bootstrap. The
  entry key is still `lightrag`, with the same five read tools and pins, on
  the api-server and browser profiles only. The default profile is left
  alone (`mcp.unmanaged`, below). `scripts/addon.sh enable|disable lightrag`
  sets `LIGHTRAG_MCP_ENABLED` and the `rag` profile and starts or stops
  `lightrag` and `lightrag-mcp`. `disable` also stops Neo4j unless
  `NEO4J_ENABLED` is on or another active profile starts it; `rag_storage/`,
  `inputs/` and the `neo4j_data` volume are kept. `lightrag`
  now appears in `scripts/addon.sh list` and `list --json`.
  `LIGHTRAG_MCP_TIMEOUT` and `LIGHTRAG_MCP_CONNECT_TIMEOUT` in `.env` now
  reach the bootstrap. Compose did not pass them before, so they were
  ignored and the defaults of 120 and 30 seconds applied. An install that
  set them now gets those values. See
  [docs/knowledge-bases.md](docs/knowledge-bases.md).
- **n8n is a built-in add-on** (CR 0020 R10): `addons/n8n/addon.json`.
  `scripts/addon.sh enable|disable n8n` sets `AUTOMATION_ENABLED` as before;
  `enable` runs `n8n-import`, then starts `n8n` and `gpt-researcher`, and
  `disable` stops those three. `gpt-researcher` belongs to n8n.
  `disable n8n` leaves `gptr-mcp` running, since the GPT Researcher add-on
  owns it. With `GPTR_MCP_ENABLED=0` it stays up only until it is
  stopped or recreated, since `automation` was its last active profile;
  `scripts/addon.sh enable gptr` keeps it. `remove n8n --delete-data` (or `disable n8n --purge`) deletes the
  `n8n_storage` and `gptr_outputs` volumes, so the SQLite database with its
  workflows, credentials and execution history is gone. Back up
  `N8N_ENCRYPTION_KEY` with the volume. `n8n` appears in `addon.sh list`;
  the `AUTOMATION_ENABLED` row left `sync-profiles.sh`'s table for the
  manifest's `builtin` block. See [docs/n8n.md](docs/n8n.md).
- **`n8n-import` generates the demo credentials itself.** On the first start
  (no `database.sqlite` yet) it runs the generator in the n8n container from
  `N8N_ENCRYPTION_KEY`, `LIGHTRAG_API_KEY`, `NEO4J_USERNAME` and
  `NEO4J_PASSWORD`, and imports from `/tmp/n8n-credentials`. It no longer
  reads `n8n/demo-data/credentials/` on the host, so enabling n8n needs no
  host-side step. It exits 1 and names `N8N_ENCRYPTION_KEY` or
  `LIGHTRAG_API_KEY` if either is empty. Only `n8n-import` gets the
  LightRAG and Neo4j keys; the `n8n` service doesn't.
- **`postInstallMessage` in `addon.sh list --json`** (additive): an object gets
  the key `postInstallMessage` only when its manifest has a non-empty one
  (n8n does). Other objects are unchanged. The validator now refuses a
  `postInstallMessage` that is not a non-empty string.
- **`mcp.unmanaged`** (experimental, built-in manifests only): a list of
  Hermes profile names on which bootstrap neither registers, drops nor pins
  the add-on's MCP entry. For a fixed entry, the parked-retry setting still
  applies to an existing entry at the add-on's URL on every profile, default
  included. An `mcp.instances` entry has no fixed URL, so on an unmanaged
  profile it gets no parked retry either.
- **Other MCP keys at an add-on's URL are dropped**: after bootstrap registers
  an add-on's MCP server on a profile, it removes every other key at the same
  URL on that profile, whatever its tool filter. For LightRAG this removes an
  unfiltered `lightrag-mcp` copy cloned from default into api-server or
  browser. For GPT Researcher (default, browser) and Actual Budget (default,
  browser, api-server) it also applies to the default profile, which is the
  user's own config: a key you added by hand on default at the GPT Researcher
  or Actual URL is now removed in favor of the stack's key. With an add-on's
  flag off, bootstrap drops every key at its URL on those profiles the same
  way.
- **An invalid add-on manifest fails closed**: if a built-in manifest does
  not validate (a typo, non-canonical JSON), bootstrap still removes every
  MCP key at the URL the manifest names from the profiles it covers, instead
  of leaving them as they were. `mcp.unmanaged` profiles are still skipped. A
  manifest whose URL cannot be worked out is skipped with a warning, as
  before.
- **Add-on manifest fields** (experimental): a built-in manifest can declare
  `gates` (further flag-to-profile rows for `sync-profiles.sh`), `mcp` as a
  list with per-entry `title` and `when`, `instances`, `commands`,
  `services.<name>.when`, `mounts` and `volumes`, and settings that take the
  types `list` and `date`, `optional: true`, and `flag` (a gate flag) on a
  bool. Services that list `mounts` get the add-on's `config/`, `instances/`
  and `secrets/` directories under `/run/addon/`. See
  [addons/README.md](addons/README.md).
- **`scripts/addon.sh`** lists, configures, enables, disables and runs
  commands of built-in add-ons, with settings, instances and secrets stored
  under `data/addons/<short-id>/`. `list --json` includes each add-on's
  settings schema for building a settings form. See
  [docs/extending.md](docs/extending.md#add-ons-scriptsaddonsh). Field
  names may change between patch releases while the stack is in 0.3.x.
- **`scripts/addon.sh` lifecycle** (experimental). New subcommands
  `connect <id> --instance <slug>`, `disconnect` and `remove <id>
  --delete-data`, plus `disable --purge`, `enable --reinit` and `--json` on
  `enable`, `disable`, `connect`, `disconnect` and `remove`. With `--json`,
  stdout is one JSON object per line (`pull`, `setup`, then one `done` or
  `error`); `list --json [--sizes]` adds per-service image, memory in bytes
  and download size. A lock (`data/addons/.lock`) makes a second change fail
  with `busy`, and a failed `enable` restores the flags. `remove` keeps
  paths outside `./data` and `ASSISTANT_DATA_ROOT`, stack data and paths
  behind a symlink, and reports each as `kept`. `disable --purge` does the
  same work as `remove --delete-data` after disabling: it removes the
  containers, the `data.volumes` volumes and the `data.paths` directories,
  with the same `kept` rules. A `--purge` failure in step `delete` is
  reported as `compose_failed` (exit 1) when `docker compose rm` or `docker
  volume rm` fails, and as `command_failed` (exit 4) when deleting a path
  fails. Every
  `--json` run ends with exactly one `done` or `error` line, including an
  invalid data root (`command_failed`, exit 1) and an unexpected exit
  (`command_failed`, exit 4, after the rollback). A hook's relayed lines are
  limited to `setup` and `pull`. The `init` hook's `mcp` names join
  `enable`'s `done.mcp`, and a hook's `done` `message` (from `init`,
  `connect` or `disconnect`) is copied to the run's `done` line. A locked run deletes any
  `data/addons/.staging.*` file a killed `connect` left. `addon.sh` does not
  wait for MCP servers: Boundary checks the names in the `done` line's `mcp`
  in `mcp.servers.status`. See
  [docs/extending.md](docs/extending.md#add-ons-scriptsaddonsh).
- **Add-on lifecycle manifest fields** (experimental): `services.<name>.oneshot`,
  `hooks`, `instances.connect`, `instances.disconnect`, `instances.errors`,
  `instances.optional`, `transient` on a secret instance setting (the value
  goes to the connect hook and is never stored), `onToggle`, `data` and
  `backup`. `services.<name>.volumes` becomes `data.volumes`; both are
  accepted in this patch and the old form is refused from the next.
- **Add-on reload.** `addon.sh` reloads Hermes by running both bootstraps
  with `HERMES_BOOTSTRAP_FORCE=1` and then `scripts/vault.sh reload-plugins`.
  It no longer recreates `hermes`, so plugin changes such as Bitwarden's tools
  reach new sessions only.
- **Bitwarden's `backup` and `restore` hooks** moved from plain strings to
  the `script` form (`{"script": ["scripts/vault.sh", "backup"]}`).
- Boundary can move Actual Budget onto `addon.sh` once its manifest has
  `hooks.init`, `instances.connect` and `data`.
- **Turning Bitwarden on or off no longer recreates `hermes`.** The
  `bwbroker` plugin is installed into `/opt/hermes/plugins/bwbroker` on
  every start, and `BITWARDEN_ENABLED` is no longer in the `hermes`
  service's environment; it still reaches both bootstraps, which turn the
  plugin on or off per profile as before. When a bootstrap changes a
  profile's add-on login backends it leaves `.addon-plugins-changed` in that
  profile's home. The new `./scripts/vault.sh reload-plugins`, which
  `make up` runs, sends the running gateway Hermes' `reload-plugins`
  control verb for each marked profile and clears the marker once the
  gateway answers. New sessions get or lose the Bitwarden tools; open
  sessions keep theirs. A caller that runs the bootstraps without `make up`
  runs `./scripts/vault.sh reload-plugins` after them. When no gateway
  answers, the marker stays and `make restart` applies the change.
- **Tests.** `make hermes-image-test` runs all 35 tests with checks inside
  the pinned Hermes image; run it after a Hermes bump. With
  `HERMES_IMAGE_REQUIRED=1` a missing image fails a test instead of
  skipping it. `make actual-mcp-test` runs the vendored actual-mcp unit tests
  in a new `test` stage of its Dockerfile; the release image is unchanged.
  `scripts/addon.sh` no longer forks per `.env` line when reading flags,
  which took about 0.6 s per read on a `.env` copied from `.env.example`
  (`list`, `enable` and `disable` read them).
- **`make test`.** `scripts/run-tests.py` runs every test listed in
  `scripts/tests.manifest`, several at a time, with a log per test under
  `.test-runs/`. Tags in the manifest say what a test needs (Docker, macOS,
  the Hermes image), so tests this machine can't run are listed as skipped
  rather than passing silently; `--strict` makes a skip fail. CI runs the
  tests tagged `ci` through it in one step, and `make hermes-image-test`,
  `bitwarden-test` and the other multi-test targets use it too. A test that
  skips as a whole now exits 77 instead of 0. `test-messages-webhook-config.py`
  runs in the pinned Hermes image instead of the running `hermes` container,
  and `test-messages-mcp-container.py` builds a per-run image tag that it
  removes afterwards.

#### Fixes

- **Bitwarden: `vault.sh` found no broker.** `vault.sh` and `make doctor` ran
  `docker compose --profile bitwarden …`, which replaces `COMPOSE_PROFILES`
  and drops `core`. `bitwarden-broker` depends on `hermes`, which is in
  `core`, so compose rejected the project, and every command reported
  `broker_down` or exited 1 while the broker was running. Boundary's connect
  failed the same way. The scripts now pass the profiles `COMPOSE_PROFILES`
  enables plus `bitwarden`, and the commands they print add `--profile core`.
- **Compose tests ignore local settings.** The compose config tests load
  only `docker-compose.yml` and render with `ASSISTANT_DATA_ROOT=./data`.
  `test-bitwarden-compose-config.py` and `test-actual-compose.sh` failed on
  an install whose `docker-compose.override.yml` adds `hermes-worker` binds
  or whose `.env` moves the data root.
- **Actual Budget: ended sessions fail the call.** After the Actual server
  password changed or the MCP server's session ended (deleted, or the user
  disabled), `actual-mcp-rw` and `actual-mcp-ro` kept answering from their
  loaded copy: reads were stale, and writes were reported as saved but never
  reached the server. Now the sync before each call notices this, the call
  fails, and nothing is written locally. The next call signs in again, so a
  password install whose session merely expired recovers on its own; it keeps
  failing only when the password changed, with `Actual sign-in failed
  (<reason>). If it keeps failing, reconnect it with make budget-remove and
  make budget-init (local server) or make budget-add URL=<server> FORCE=1
  (remote server).` Removed access, a budget deleted on the server, and a
  budget reset in the Actual web app, re-keyed or otherwise changed on the
  server fail the same way, each with its own message. An unreachable server
  still answers from the loaded copy, as before. Verified against a throwaway
  `actual-server` 26.11.0 (deleted session and password change), not on a
  live stack. A write in the few seconds between a good sync and the
  background push can still miss the server if the session ends in that
  window; it stays in the local cache.

## v0.3.12 — 2026-11-09

### Upgrade steps

1. `docker compose up -d`. It recreates `hermes` once, with both add-ons
   off: `hermes` joins two new internal networks, `vault` and `budget`, and
   gets new overlay mounts. The network `vault` stays empty while Bitwarden's
   local mode is off. Both bootstrap services run in full once, because
   their environment gains `TWENTY_LOCAL_ENABLED`, `ACTUAL_MCP_ENABLED`,
   `ACTUAL_ACCESS` and `BITWARDEN_ENABLED`, and the bootstrap script and the
   add-on manifests changed. With both add-ons off no new service starts and
   the bootstraps write nothing for them.
2. A checkout used as the compose project directory needs `addons/` and
   `scripts/lib/addon_manifest.py`, which both bootstraps now mount.
3. **Boundary:** with `BITWARDEN_ENABLED=1`, a `hermes` recreate that Boundary
   drives itself must be followed by `docker compose --profile bitwarden up -d
   --no-deps bitwarden-broker` (or `./scripts/vault.sh follow-hermes`). See
   the Bitwarden entry under Changes. Boundary should also add its
   `vault.create_login` card before moving its pin (CR 0024 R1, below).

### New services

All are off by default.

- `actual-mcp-rw` and `actual-mcp-ro` (profile `budget`): the Actual Budget
  MCP servers, built from the vendored giorgiobrullo/actual-mcp. Started by
  `ACTUAL_MCP_ENABLED=1`.
- `actual-server` (profile `budget-local`,
  `actualbudget/actual-server:26.11.0`, pinned by digest): a local Actual
  server. Started by `ACTUAL_LOCAL_ENABLED=1`.
- `bitwarden-broker` (profile `bitwarden`): runs `bw`, holds every account's
  session key and fills pages over CDP. It shares `hermes`' network namespace
  and listens on `127.0.0.1:8099` there. The image builds from
  `compose/bitwarden-broker/` on first use. Started by `BITWARDEN_ENABLED=1`.
- `bitwarden-setup` and `bitwarden-secrets-sync` (profile `bitwarden-tools`):
  one-shots that the `make vault-*` and `make secrets-sync` targets start.
- `vaultwarden` (`vaultwarden/server:1.37.4`, pinned by digest) and
  `vaultwarden-tls` (profile `vault`): Bitwarden's local mode. Started by
  `BITWARDEN_LOCAL_ENABLED=1`.

New networks: `budget`, `vault` (internal; `hermes`, `vaultwarden-tls`,
`bitwarden-setup`), `vault-backend` (internal), `vault-host` and
`bitwarden-setup`. New volume: `bitwarden_sync`.

### New optional `.env` keys

Defaults keep the previous behaviour. `setup.sh --budget` fills in the Actual
keys; see [docs/budget.md](docs/budget.md) and
[docs/bitwarden.md](docs/bitwarden.md#settings).

- `ACTUAL_MCP_ENABLED=0`, `ACTUAL_LOCAL_ENABLED=0`: start the `budget` and
  `budget-local` profiles.
- `ACTUAL_ACCESS=` (empty): `read` limits every profile to `actual-mcp-ro`;
  `write` or empty keeps the manifest's levels; any other value registers no
  budget tools.
- `ACTUAL_PORT=5006`, `ACTUAL_DATA_DIR=` (empty means `./data/actual/server`),
  `ACTUAL_BUDGET_FILE=` (host path to the budget file; empty mounts a
  placeholder and every tool call fails), `ACTUAL_SERVER_IMAGE` (commented
  out). `ACTUAL_ADMIN_TIMEOUT_S` is read from the environment and has no
  line in `.env.example`.
- `BITWARDEN_ENABLED=0`: starts `bitwarden-broker` and registers its login
  backend.
- `BITWARDEN_LOCAL_ENABLED=0`: starts `vaultwarden` and `vaultwarden-tls`
  (wired in `sync-profiles.sh` by hand, as Twenty's is).
- `BITWARDEN_SYNC_MINUTES=10`, `BITWARDEN_IDLE_LOCK_MINUTES=0`: the broker's
  `bw sync` interval (must be above 0) and the idle lock for `manual`
  accounts.
- `BITWARDEN_HOST_DATA_DIR=./data/addons/bitwarden`: `bw/`, `broker/`,
  `secrets/`, `local/` and `vaultwarden/`. Not moved by `ASSISTANT_DATA_ROOT`.
- `VAULTWARDEN_PORT=8222` (bound to `127.0.0.1`),
  `VAULTWARDEN_TLS_IMAGE=nginx:1.30.6-alpine`.
- `VAULT_OWNER_EMAIL`: your address for `make vault-init`.
- `TWENTY_SECRETS_DIR`: the folder holding `TWENTY_ENCRYPTION_KEY_FILE` and
  `TWENTY_DB_PASSWORD_FILE`, so `make secrets-sync` can write them. Unset, it
  mounts the empty `compose/twenty/no-secrets/`.

`BW_CLI_VERSION` (2026.10.1) is a build argument in
`compose/bitwarden-broker/Dockerfile`, next to the per-architecture SHA-256
digests; it is not read from `.env`.

### Changes

- **Bitwarden add-on** (experimental): Hermes signs in to websites with
  logins kept in Bitwarden cloud (US or EU), a self-hosted Bitwarden or
  Vaultwarden, or a local Vaultwarden, and `make secrets-sync` writes stack
  secrets from Bitwarden into the existing secret files. See
  [docs/bitwarden.md](docs/bitwarden.md).
  - The broker and `hermes`. Compose restarts `bitwarden-broker` with
    `hermes` (`depends_on` with `restart: true`), but a recreate of `hermes`
    alone leaves it in the removed container's namespace, where `docker
    compose restart bitwarden-broker` fails. The recovery is `docker compose
    --profile bitwarden up -d --no-deps bitwarden-broker`; `make
    hermes-reload`, the new `make hermes-recreate`, `make restart` and the
    scripts that recreate `hermes` run it through `./scripts/vault.sh
    follow-hermes`, and `make doctor` flags a broker in the wrong namespace.
  - New commands: `make vault-init`, `vault-add`, `vault-unlock`, `vault-lock`,
    `vault-sync`, `vault-requests`, `vault-grant`, `vault-remove`,
    `vault-open` and `secrets-sync`, all through `scripts/vault.sh`, which also
    has `requests --json`, `backup DIR` and `restore DIR`. `make up` now runs
    `scripts/vault.sh up-hook` after `docker compose up -d`; it returns at
    once while `BITWARDEN_ENABLED` is off. `make doctor` gains a Bitwarden
    section when either flag is on or an account file exists.
  - Hermes. With the flag on, the new cont-init
    `14-install-bwbroker-plugin.sh` copies the `bwbroker` plugin into
    `/opt/hermes/plugins/bwbroker` (removed again when the flag is off), and
    both bootstraps add `bwbroker` to `plugins.enabled` and set
    `vault.bwbroker.enabled: true` on `default` and `browser`, never
    `api-server`. They write `vault.bitwarden.enabled: false` on every
    profile they manage, `api-server` included, so Hermes' own `bw:` backend
    stays off, and list the plugin's
    `bitwarden` toolset in `known_plugin_toolsets.cron` so cron jobs don't get
    it unless a job names it in its own `enabled_toolsets`. Turning the flag off removes the plugin entries and leaves
    `vault.bitwarden.enabled: false` in place. The plugin adds
    `bitwarden_request_access` and `bitwarden_release_access`; its backend
    lists nothing and refuses fills in cron turns, including `delegate_task`
    children of a cron job. `browser_vault` `save_login` still saves into
    Hermes' local vault on these profiles.
  - Two overlays, mounted and applied on every install and inert until the
    add-on fills something: `patch-digest-redaction.py` scrubs broker-filled
    values from model output by digest (raw, base64, hex, percent-encoded
    and reversed forms), and `patch-bitwarden-broker-fill.py` routes fills and
    `enter_code` of `bwbroker:` handles to the broker. `docker compose up -d`
    recreates `hermes` for the new mounts.
  - Manifests. `addon_manifest.py` accepts the `credentials` read class (with
    the `reads` rules: `cron` false, `sends` false, no `api-server`) and a
    `vaultBackend` block (`name`, `plugin`, `toolset`, `tools`, `profiles`;
    built-in and official sources only; `vault`, `op` and `bw` reserved), and
    has a `vault-plan` command next to `mcp-plan`. `cron_fence_toolsets` fences
    a vault add-on's plugin toolset from cron. `addons/bitwarden/addon.json` is
    the first manifest with a `vaultBackend`.
  - Deviation from the design spec: the plugin is a directory,
    `compose/hermes/plugins/bwbroker/` (`plugin.yaml` and `__init__.py`), with
    the backend module `compose/hermes/bitwarden_broker_backend.py` copied
    beside it, because Hermes loads plugins as directories and accepts a
    login backend only from a bundled plugin. `vaultBackend.plugin` names the
    directory.
  - `compose/bitwarden/accounts/` is gitignored; account files are mode 600.
  - Checked against a throwaway Vaultwarden 1.37.4 with `bw` 2026.10.1
    (`scripts/test-vw-register.py`). The organization steps on bitwarden.com
    and setup for accounts with two-step login, new-device verification or
    Argon2id are not checked or handled. Linux hosts are not tested.
  - A live check on macOS ran `vault.sh` init, grant, sync, secrets-sync,
    backup and restore against a scratch Vaultwarden 1.37.4 with real `bw`,
    and a `bwbroker:` list, fill and release in-process in the pinned Hermes
    image against headless Chromium, with no password in any tool result or
    log. Not covered: a model-driven sign-in turn, bitwarden.com, Linux.
  - The `browser-login` skill (1.6.0) tells the model to fill `bwbroker:`
    handles like any other, to relay a locked account's `make vault-unlock`,
    and to call `bitwarden_request_access` once when a login is in Bitwarden
    but not in its scope.
- **`browser-signup` skill (CR 0024 R3)**: covers creating an account. The
  model asks for the identifier and profile fields first, asks before
  ticking terms boxes, calls `create_login` on the password step, uses
  `enter_code` or asks the user for verification, stops at a CAPTCHA, and
  uses `capture_secret` for a key the site shows. `browser-login` (1.5.0)
  points to it. Three tool-eval cases check it, and the scorer gains
  `allow_tools` for `pass_none` cases and `max_calls` (`browser_exec=4`).
  With no `new-password` marks, `create_login` now picks the form that
  looks most like a sign-up instead of the first form with a password field.
- **`browser_vault` `capture_secret` and `vault.take` (CR 0024 R2)**: on a page
  that shows a new API key, the model calls `browser_vault` with
  `action: capture_secret`, a `name` and a `destination`. Hermes finds the
  value itself and asks the viewer through a new `vault.capture_secret`
  server request (`{origin, site, name, destination, last4, replaces,
  capture_id}`; answer `"approve"` or `""`). `env` saves it to the profile
  `.env`. `viewer` keeps it encrypted under `capture_id` until the client
  calls the new `vault.take {id}` RPC, which returns `{name, origin, value}`
  once. This replaces the CR's `secret.deliver` frame, which would have gone
  to every attached viewer. The value is redacted from later tool output.
  A `selector` that names an editable password input is refused
  (`password_field`), as the page scan already skipped one.
  See "Capturing keys from a page" in `docs/hermes.md`.
- **`browser_vault` `create_login` (CR 0024 R1)**: on a sign-up form, the
  model calls `browser_vault` with `action: create_login` and the
  `identifier` the user chose. Hermes asks the viewer through a new
  `vault.create_login` server request (`{origin, site, identifier,
  regenerate}`; answer `{"generate": true}`, `{"password": "..."}` or `""`),
  generates a password from the fields' `minlength`, `maxlength`,
  `passwordrules` and `pattern`, fills every new-password field of the form
  and stores a `login` item for the page's origin. The password never
  appears in the result. Calling it with the returned `handle` replaces the
  password. A client that does not handle the request leaves the model waiting
  180 seconds, then reports `save_declined`; Boundary should add its card
  before moving its pin. See "Creating logins on sign-up forms" in `docs/hermes.md`.
- **Vault guidance names the `browser_vault` actions**: the `browser-login`
  skill (1.4.0), the save-login next step and the password-in-chat nudge
  named `browser_vault_fill`, `browser_vault_save_login` and the other
  `browser_vault_*` tools, which Hermes v0.22 replaced with one
  `browser_vault` tool taking an `action`. They now name the actions. Eval
  traces and `last-run.json` record vault calls as `browser_vault.<action>`,
  and `browser-login-save-first` expects `browser_vault.save_login`.
- **browser_exec hints at `.value` assignments**: when code sets an input's
  `.value` inside `js()` or `cdp()`, the result gains a `hint` saying React-style
  forms don't see the change and to use `fill_input` instead, reloading first if
  the field was already set that way. Code that uses the native value setter
  gets no hint.
- **Actual Budget add-on** (experimental): Hermes reads and edits an Actual
  Budget file through `actual-mcp-rw` and `actual-mcp-ro`, against the local
  `actual-server` or a remote server. Setup is `./scripts/setup.sh --budget`,
  `make budget-init` (local) or `make budget-add URL=...` (remote); `make
  budget-open`, `make budget-remove` and `make budget-access
  ACCESS=read|write` do the rest, and `make doctor` has a Budget block. A
  `budget` skill tells Hermes to look up ids, treat amounts as cents and
  confirm deletes, bulk edits and category moves. The read-only instance
  serves `api-server`; default and `browser` get the read/write instance
  unless `ACTUAL_ACCESS=read`. A read/write entry is kept out of cron. See
  [docs/budget.md](docs/budget.md). **The add-on has not been checked on a
  live stack**; only the offline tests against stubs have run.
- **Manifest extensions** the Actual add-on needs (the format is still
  experimental):
  - `mcp.service` may be a map `{"ro": ..., "rw": ...}` that gives each
    access level its own service. A map `mcp.service` ignores `mcp.env.url`.
  - `mcp.writeTools` lists tools that `tools` and `pins` leave out for a
    profile on the read-only service.
  - `mcp.env.access` names a variable that caps access: `read` turns
    read/write into read-only, `write` or empty changes nothing, any other
    value gives the profile no entry.
  - `permissions.cron` accepts `"ro"`: cron keeps the read-only entry and
    loses the read/write one.
- **`addon_manifest.py mcp-plan` has an 11th field**, `all_urls`: every URL
  the add-on can register, space-separated and sorted, so the bootstrap can
  drop the ones a profile must not have. A caller that splits the line on `|`
  must accept the extra field.
- **GPT Researcher is registered from a manifest**: `addons/gptr/addon.json`
  now holds its flag, profile, tools, pins and profile list, and
  `sync-profiles.sh` and both bootstraps read it instead of their own copies.
  The written config is unchanged (checked against v0.22.7 with the flag on
  and off), and `GPTR_MCP_URL`, `GPTR_MCP_TIMEOUT` and
  `GPTR_MCP_CONNECT_TIMEOUT` still override it. The manifest format is
  experimental. See [addons/README.md](addons/README.md).
- **Add-ons stay out of cron unless their manifest allows it**: the cron
  tool list that keeps mail and messages away from cron jobs now also leaves
  out every add-on whose `permissions.cron` isn't `true`. GPT Researcher sets
  it, so nothing changes for it. A job that names an add-on in its own
  `enabled_toolsets` still gets it.
- **`crm.sh access` changes a workspace's access** (CR 0023 R1):
  `./scripts/crm.sh access --slug S read|write` (`make crm-access`) sets
  `TWENTY_ACCESS` in that workspace file. It refuses `read` when the file has
  no `TWENTY_KEY_RO` and `write` when it has no `TWENTY_KEY_RW`, and works for
  local and remote workspaces. `crm init --rotate` now rewrites only the lines
  it owns (`TWENTY_URL`, `TWENTY_WORKSPACE_URL`, `TWENTY_WORKSPACE_ID` and the
  two keys) and keeps every other line, so `TWENTY_ACCESS` survives a
  rotation. An app that rewrote the access line after each `crm init` can
  call `crm.sh access` instead and drop the rewrite.
- **Local workspaces aren't registered while the local instance is off**
  (CR 0023 R2): with `TWENTY_MCP_ENABLED=1` and `TWENTY_LOCAL_ENABLED=0`, both
  bootstraps skip workspace files whose `TWENTY_URL` is
  `http://twenty-server:3000` and drop their `crm-*` entries and keys. Remote
  workspaces stay. `make doctor` reports the skip, and warns when a stale
  entry is still registered. An app that renamed `main.env` to `main.env.off`
  to turn the local instance off can drop the rename.
- **`crm.sh login-link` and a signed-in `make crm-open`** (CR 0023 R4):
  `./scripts/crm.sh login-link [--slug S]` signs in as the local owner and
  prints `<TWENTY_WORKSPACE_URL>verify?loginToken=<token>` as the only line on
  stdout, with progress and errors on stderr. Twenty accepts the token for 15
  minutes (`LOGIN_TOKEN_EXPIRES_IN`). Remote workspaces are refused.
  `make crm-open` uses it for local workspaces and falls back to the sign-in
  page. An app that called `signIn` itself with the owner's password can run
  this instead.

## v0.3.11 — 2026-11-06

### New optional `.env` keys

- `HERMES_WEB_SEARCH_MODE`: `private` (default), `private-first`,
  `keyless-first` or `keyless`. Chooses whether Hermes' `searxng_web_search`
  and `web_url_read` are answered by SearXNG, by Hermes' keyless ring (Exa,
  Parallel, Firecrawl, Keenable), or by one with the other as fallback. Unset
  keeps today's behaviour. See
  [docs/searxng.md](docs/searxng.md#search-modes).

### Upgrade steps

1. `docker compose up -d`. It recreates `hermes` for the new overlay mounts
   and reruns both bootstrap services. With `automation` or `searxng-prod`
   on, it also recreates `n8n` and `valkey`, which get healthchecks.
2. On a host whose uid isn't 1000, `docker compose restart hermes` so the
   worker key is copied again with the right owner. An app that chowns
   `/var/lib/hermes-worker-key/id_ed25519` after each `up` (the CR 0021
   fallback) can drop that step once it pins this release.

### Host requirements

- **Removed: `python3` and `node`.** `setup.sh`, `crm.sh init` and `todo.sh
  init` now need only bash, the base system's tools and the container
  engine. Their Python runs in the pinned Hermes image as the calling user,
  with the repo mounted at its own host path; the n8n credentials step runs
  Node in the n8n image (`N8N_IMAGE`). The first run may pull the Hermes
  image before `make up` does. An app that checked for `python3` or the
  Command Line Tools before running setup can drop that check, and one that
  stubbed `node` can drop the stub. `STACK_PYTHON=host` and `N8N_NODE=host`
  use the host's tools instead. Other scripts, such as `make doctor`, still
  need host `python3`. See [docs/extending.md](docs/extending.md#host-tools).
  Checked by running `setup.sh --non-interactive --todo --crm`, `crm.sh init`
  and `todo.sh init` on a fresh throwaway stack with `python3`, `node` and
  `make` removed from `PATH`.

### Changes

- **Turning LightRAG off removes its MCP entry** (CR 0022 R1): with
  `LIGHTRAG_MCP_ENABLED=0`, the api-server and browser bootstraps now remove
  every MCP entry pointing at `LIGHTRAG_MCP_URL`. That covers `lightrag` and
  the unfiltered `lightrag-mcp` copy a profile cloned from default. Before,
  both stayed in the config and Hermes kept retrying a server that wasn't
  running. Other servers on the profile are kept. The flag is part of the
  bootstrap's input hash, so changing it and starting the bootstrap services
  is enough; `HERMES_BOOTSTRAP_FORCE` isn't needed. The default profile isn't
  touched, since the bootstrap never registers LightRAG there. A
  `lightrag-mcp` entry added there by hand stays until the user removes it.
  Checked on a throwaway stack with Hermes v0.22.7. Both bootstrap services
  first ran with the flag on, and an unfiltered `lightrag-mcp` entry was then
  added to each profile. A rerun with the flag off removed `lightrag` and
  `lightrag-mcp` from both profiles and kept `boundary` and `searxng`.
  Turning the flag back on without `HERMES_BOOTSTRAP_FORCE` registered
  LightRAG again.
- **The SSH worker key belongs to the remapped hermes user** (CR 0021 R1):
  `09-install-worker-key` read `HERMES_UID` under `#!/bin/sh`, where s6
  gives cont-init scripts no environment, so it always chowned the key and
  `/opt/data/.ssh` to 1000:1000. With `HERMES_UID=501`, hermes then could
  read neither the key nor `known_hosts`, and every terminal and file tool
  call over ssh failed. The script now takes the owner from `id -u hermes`,
  which stage2 and `005-remap-hermes-uid` have already set, and runs under
  `with-contenv`. `11-warmup-uv-cache` also moves to `with-contenv`; its
  `UV_CACHE_DIR` default matched compose, so nothing changed there. Checked
  in throwaway containers with `HERMES_UID=501 HERMES_GID=20`: before, the
  key was owned by `1000 1000` and ssh to a worker failed host-key
  verification; after, it is owned by `501 20` and ssh exits 0.
- **`crm.sh init` grants server admin between two passes**: the Twenty setup
  container has no docker CLI, so `twenty_admin.py --owner-only` creates or
  signs in to the owner, `crm.sh` runs the SQL grant, and a second pass signs
  in again and does the rest. Both passes are safe to repeat, so a run that
  stops partway resumes. `twenty_admin.py` still runs the grant itself when
  `TWENTY_GRANT_ADMIN_CMD` is set.
- **Healthchecks for `n8n` and `valkey`**: `n8n` answers `/healthz`, and
  `valkey` answers `PING`. Every long-running service in an optional
  profile now has one.
- **Neo4j has its own profile**: `NEO4J_ENABLED=1` (or `setup.sh --neo4j`)
  starts Neo4j without LightRAG, under the new `neo4j` profile. `rag` still
  starts Neo4j, so installs that run `rag` see no change. The container keeps
  the name `lightrag-neo4j` and its volumes. `NEO4J_PASSWORD` and
  `LIGHTRAG_API_KEY` are no longer required by `docker-compose.yml` on
  installs without `rag` or `neo4j`. Instead, `make ensure-local` (and so
  `make up`) stops with an error when either profile is on and a key it needs
  is empty, and `make doctor` checks them. A downstream overlay that listed
  `profiles: ["rag"]` on a service of its own that needs Neo4j can switch to
  `neo4j`.
- **A browser URL that doesn't exist says so**: `browser_exec` blocks a URL
  whose hostname has no DNS record, but reported it as "Blocked: URL targets a
  private or internal address". A turn that guessed a nonexistent government
  URL read that as the browser being restricted and went back to searxng. The
  new `patch-browser-unresolvable-host.py` overlay names the hostname and says
  the address is probably wrong. The URL is still blocked, and private
  targets keep the old text. `docker compose up -d` recreates `hermes` for
  the new mount.
- **A paused searxng server points Hermes at browser search**: after 3
  failed calls in a row, Hermes's MCP circuit breaker pauses a server for 60
  seconds and told the model only to "use a different approach". A turn kept
  calling `searxng_web_search` through the pause until
  `same_tool_failure_halt` stopped it. The new
  `patch-searxng-pause-browser.py` overlay adds to searxng's pause error how
  to search on Bing with `browser_exec`, and not to call searxng tools until
  the pause ends. No `.env` change; `docker compose up -d` recreates
  `hermes` for the new mount.
- **A refused page read points Hermes at the browser**: searxng's
  `web_url_read` is a plain fetch, so bot-protected sites answer it with
  403, 429 or a 503 challenge, and pages built with JavaScript come back
  empty. A research turn kept retrying it and searching for other copies of
  the same pages, and each refusal counted toward searxng's circuit breaker.
  The new `patch-blocked-fetch-hint.py` overlay recognizes those results and
  adds a note, outside the untrusted-data wrapper, to open the URL with
  `browser_exec` and not to try to get past a CAPTCHA. No `.env` change;
  `docker compose up -d` recreates `hermes` for the new mounts.
- **Compaction keeps what tool results said**: Hermes pruned old tool
  results to one-line stubs (`[web_url_read] (11,104 chars result)`) before
  handing the window to the summarizer, so a research turn came out of
  compaction with sizes but no facts and re-read the same pages. The new
  `patch-compaction-tool-facts.py` overlay feeds the summarizer the original
  bodies (newest first, up to 4,000 chars each and 60,000 in total) and adds
  a `## Findings` section that lists each fact with its source URL and each
  source that failed. The stored transcript is unchanged. No `.env` change;
  `docker compose up -d` recreates `hermes` for the new mounts.

CI: runs `test-crm-sh.sh` and the new `test-no-host-python.sh`. The new
`test-cont-init-env.py` (CR 0021 R2) fails when a script mounted into
`/etc/cont-init.d` reads a variable its service's `environment` sets and
doesn't start with `#!/command/with-contenv`; reverting R1 fails it.
`docs/releasing.md` adds a shellcheck 0.9.0 run, the version CI installs, after
v0.3.10's lint-only CI failure. Test-only.

## v0.3.10 — 2026-11-05

### Upgrade steps

1. Hermes Agent v0.22.7 and WebUI 0.52.544 (from v0.22.5 and 0.52.492). The
   overlays no longer apply to v0.22.5. Back up `data/hermes` with `hermes`
   stopped, then run `make hermes-upgrade AGENT=v0.22.7 WEBUI=0.52.544` and
   the verification block in
   [docs/hermes-webui.md](docs/hermes-webui.md#verification). An app that
   sets its own image tags must move both together.
2. `docker compose up -d`. The `08-warmup-agent-browser` mount is gone from
   `hermes`, so compose recreates it.
3. With the `search-gate` profile on, `docker compose up -d --build
   search-gate`. The gate's code is baked into its image, and `make up`
   doesn't rebuild it.
4. `./scripts/setup.sh` (or `make ensure-local`), then `docker compose up -d`.
   Nothing new starts: the Twenty flags are written as `0`. The first start
   runs the full bootstrap once, because both bootstraps get new
   `TWENTY_*` environment variables and a new read-only mount,
   `compose/twenty/workspaces`.
5. To run Twenty locally: `./scripts/setup.sh --crm`, `make up`,
   `make crm-init`, `make hermes-reload`. To connect a Twenty you already
   run: `make crm-add SLUG=name URL=https://…`, then `make hermes-reload`.

### New services

- `crm` profile, switched by `TWENTY_LOCAL_ENABLED`: `twenty-server`
  (`127.0.0.1:${TWENTY_PORT:-3000}`, MCP at `http://twenty-server:3000/mcp`),
  `twenty-worker`, `twenty-db` (Postgres 16) and `twenty-redis`, on a new
  internal `crm` network. Image `twentycrm/twenty:v2.55.0` (1.12 GB). About
  1.8 GiB of RAM idle. Every container has a memory reservation, a memory
  limit measured under load and a healthcheck.

### New optional `.env` keys

- `SEARCH_GATE_FALLBACK_URL` (default unset): a remote SearXNG on another IP.
  Each of its engines stands in for the local engine of the same name while
  that one is cooling down after a block or used up for the day, alongside
  the local engines that still work; one with no local twin is used only
  while no local engine is usable. `SEARCH_GATE_FALLBACK_ENGINES` (default:
  the local list) picks its engines and `SEARCH_GATE_FALLBACK_AUTH`
  (`user:password`) sends HTTP basic auth. Unset, the gate behaves as before. See
  [docs/searxng.md](docs/searxng.md#fallback-instance).

- `TWENTY_LOCAL_ENABLED`, `TWENTY_MCP_ENABLED`, `TWENTY_MULTIWORKSPACE`
  (default `0`), and `TWENTY_MULTIWORKSPACE_BOOL`, derived from the last one.
- `TWENTY_ENCRYPTION_KEY` and `TWENTY_DB_PASSWORD`, generated by `setup.sh`
  on every install and never replaced. `TWENTY_ENCRYPTION_KEY_FILE` and
  `TWENTY_DB_PASSWORD_FILE` read them from files instead, so they don't show
  in `docker inspect`.
- `TWENTY_PORT`, `TWENTY_IMAGE`, `TWENTY_DATA_DIR`, and `TWENTY_USERNAME` /
  `TWENTY_PASSWORD` (written by `make crm-init`). `TWENTY_PASSWORD_FILE` keeps
  the owner password in a file instead of `.env`.
- In workspace files, `TWENTY_ACCESS=read|write` (default `write`) picks the
  key the dashboard and WebUI profiles get. `api-server` is always read-only.

### Changes

- **Hermes stops turns that re-run calls for results they already have**: the
  new `patch-tool-loop-replay.py` overlay counts, per turn, each call that
  repeats an earlier call's tool and arguments and returns a result already
  seen. The second adds a note to the result; with
  `HERMES_TOOL_LOOP_HARD_STOP` on (the default), the third ends the turn with
  `stale_replay_halt`. Upstream's guards missed a 9-call `browser_exec`
  rotation that ran for about 30 minutes, because they only catch cycles of
  up to 4 calls whose results match on every lap. Short alternating loops now
  stop sooner too: an A,B,A,B loop with unchanged results halts on its
  seventh call instead of its tenth. No `.env` change.
- **Naver enabled**: `searxng/settings.yml` turns on SearXNG's `naver`
  engine, and the gate's default `SEARCH_GATE_ENGINES` becomes
  `bing:10,google cse:20,naver:20`. In tests from one residential IP it
  answered every English query, and gave on-topic pages for full-sentence
  queries where Bing didn't. Run `./scripts/setup.sh` to rewrite
  `settings.local.yml` from the template (`make ensure-local` only creates it
  when missing), then `docker compose up -d --force-recreate searxng`. A
  `.env` that sets `SEARCH_GATE_ENGINES` keeps its own list; add `naver:20`
  to it, then `docker compose up -d search-gate`. An app that mounts its own SearXNG settings without `naver`,
  or a fallback instance without it when `SEARCH_GATE_FALLBACK_ENGINES` is
  unset, should set `SEARCH_GATE_ENGINES` to the old value; otherwise the
  gate cools `naver` down after each failure.
- **n8n setup only runs with `automation`**: `docker-compose.yml` no
  longer requires `N8N_ENCRYPTION_KEY` and `N8N_USER_MANAGEMENT_JWT_SECRET`.
  Compose filled them in for every service, so a `.env` without them failed
  every `docker compose` command, even with n8n off. `setup.sh` no longer
  requires Node, and runs the n8n credentials generator only when
  `automation` is on. The new `scripts/sync-n8n-credentials.sh` does that
  step and runs from `make ensure-local` (and so `make up`). With
  `automation` on, it writes the credentials if none exist and stops with an
  error if either key or `LIGHTRAG_API_KEY` is empty. `make doctor` checks
  both keys and the credential files when `automation` is on. Installs that
  use n8n behave as before. An app that runs `docker compose` without `make
  up` gets no error for a missing key; n8n then starts without the key the
  demo credentials were encrypted with.
- **Per-model request defaults**: `llm-proxy` adds request fields per model id
  from `model-defaults/local.json` (gitignored) to chat, completions and
  responses requests that leave them unset. A tested Qwen3.6-35B-A3B example
  ships in `model-defaults/examples/`; `make model-defaults-add
  EXAMPLE=qwen3.6-35b-a3b` installs it. With no `local.json`, requests are
  unchanged. Compose now mounts `./model-defaults` into `llm-proxy` and sets
  `LLM_PROXY_MODEL_DEFAULTS_FILE`, so `docker compose up -d` recreates it; an
  app with its own compose file can set the variable empty to keep the old
  behavior. New `GET /admin/model-defaults`; `/admin/upstreams` is unchanged.
  `LLM_DEFAULT_MAX_TOKENS` is now applied per upstream attempt, after the
  model's fields, with the same result for requests that use no model
  defaults. The SIGHUP log line reads `SIGHUP reloaded:` instead of
  `SIGHUP reloaded key files:`. See [docs/model-defaults.md](docs/model-defaults.md).
- **Search query wording**: `HERMES_ENVIRONMENT_HINT` now tells the agent to
  write `searxng_web_search` queries as 2-6 keywords instead of sentences, to
  retry once with different keywords when results don't match, and not to
  resend a query the search gate answered as busy. Hermes changes no query
  itself, and long sentence-style queries got unrelated results from `bing`.
  The hint is part of the `hermes` environment, so `docker compose up -d`
  recreates `hermes`.
- **Search gate status**: `GET /status` has a top-level `fallback_active`
  and an `upstream` (`local` or `fallback`) on each engine. Fallback engines
  are named `fallback:<engine>` in `/status`, `/blocks`, the `gate.engine`
  field of results and the log.
- **Browser tools**: Hermes v0.22.7 removed `browser_navigate`,
  `browser_snapshot`, `browser_click`, `browser_type`, `browser_press`,
  `browser_scroll`, `browser_back`, `browser_console`, `browser_get_images`,
  `browser_vision` and the `agent-browser` CLI. `browser_exec` drives the
  Chromium build now shipped in the image under `/opt/hermes/tools`. The
  boot-time agent-browser install, its doctor check and the EACCES hint in
  `patch-browser-exec-hint` are removed; `doctor.sh` checks that the `hermes`
  user can run the image's Chromium instead. The `browser-login` skill
  (1.3.0) and the `browser-login-save-first` eval case use `browser_exec`
  only.
- **MCP trust-gate approvals**: v0.22.7 adds its own redacted argument block
  to the prompt and remembers `session` / `always` answers per server and
  tool. `patch-mcp-trust-details` now adds only the `mcp` field, which stays
  as documented in [docs/extending.md](docs/extending.md#mcp-approvals-for-untrusted-servers).
  Changes a client sees: `command` carries Hermes' argument block instead of
  the one-line summary, and `choices` is `once`, `session`, `always`, `deny`
  (still `once`, `deny` past the spend limit).
- **uv cache warmup**: v0.22.7 ships no `uvx` and runs browser-harness from
  its own venv, so `11-warmup-uv-cache` only prepares the shared
  `hermes_uv_cache` volume now and no longer logs a failed warmup.
  `UV_CACHE_DIR` and `HERMES_UV_CACHE_DIR` are unchanged.
- **Control socket**: v0.22.7 falls back to a temp-dir socket on its own when
  `$HERMES_HOME` refuses one, but through `tempfile.gettempdir()`, which is
  virtiofs here. `patch-control-socket-tmp` still binds under `/tmp`; only
  its client-path anchor moved.
- **Twenty CRM**: Each workspace, local or remote, is one file in
  `compose/twenty/workspaces/` and one MCP server in Hermes, `crm-<slug>`.
  `api-server` gets the workspace's read-only key or no entry at all; the
  dashboard and WebUI profiles get the read/write key. `make crm-init` creates
  the local owner account, workspace, two roles and two keys without prompts.
  On Twenty v2.55 the role-wide setting left junction objects such as
  `noteTarget` writable, so the read-only role also gets an explicit read-only
  permission on every object. `make crm-mode MULTI=1` switches the local
  instance to one workspace per subdomain (`<slug>.localhost`). `make crm-add`
  checks each remote key over MCP before saving it and asks nothing when the
  keys are in the environment; `make crm-remove` forgets a workspace. A new `crm`
  skill tells Hermes how to reach records, and `make doctor` checks each
  workspace's key over MCP. See [docs/crm.md](docs/crm.md).
- **New MCP servers without recreating Hermes** (CR 0020 R4, checked live
  on v0.22.7): after the bootstrap services write a new `crm-main` entry,
  the running Hermes connects it within about a second. A default-profile
  session that was open before Twenty existed called a `crm-main` tool on
  its next turn, with no restart and no `reload.mcp`. `reload.mcp` with
  `confirm: true` answered `mcp_servers_unavailable` ("did not connect:
  boundary") because another configured server, Boundary's, was down. The
  error names those servers even when the new one connected, so a caller
  should check `mcp.servers.status` for its own server instead of
  treating the error as failure. `make hermes-reload`, which recreates
  Hermes, still works.
- **MCP tool pins for servers with a hyphen in their name**: Hermes names
  tools `mcp__<server>__<tool>` with `-` turned into `_`, so pins for
  `caldav-<slug>` and `crm-<slug>` servers never matched, and those tools
  stayed behind tool search. They are now pinned under Hermes' names.
  Removing a CRM workspace also removes its pins.

CI: `test-sync-n8n-credentials.sh` and `test-twenty-compose.sh` pass
shellcheck (SC2016, SC2059, SC2329). Test-only.

## v0.3.9 — 2026-11-04

### Upgrade steps

1. `./scripts/setup.sh` (or `make ensure-local`), then `docker compose up -d`.
   The sync writes the new keys below without changing which profiles run. If
   a profile is in `COMPOSE_PROFILES` while its flag is `0`, it keeps running
   and the sync prints a warning naming the flag.
2. The first start runs the full bootstrap once, because both bootstraps get
   new `GPTR_MCP_*` environment variables.
3. An overlay that writes `COMPOSE_PROFILES` itself should set the matching
   `*_ENABLED` flags too. To give Hermes deep research, set
   `GPTR_MCP_ENABLED=1` before step 1.

### New services

- `research` profile: starts the existing `gptr-mcp` service alone, without
  n8n or the `gpt-researcher` REST service, and publishes no port. Switched by
  `GPTR_MCP_ENABLED`. `gptr-mcp` also stays in `automation`.

### New optional `.env` keys

- `AUTOMATION_ENABLED`, `OLLAMA_ENABLED`, `SEARXNG_PROD_ENABLED`,
  `SEARCH_GATE_ENABLED`: switches for the `automation`, `ollama`,
  `searxng-prod` and `search-gate` profiles. When missing, each is written as
  `1` if its profile is already on and `0` otherwise.
- `COMPOSE_PROFILES_MANAGED`: profiles the sync added from a flag. Written by
  the sync; an overlay should not set it.
- `GPTR_MCP_ENABLED` (default `0`): `1` starts `gptr-mcp` through the new
  `research` profile and registers it in Hermes. `GPTR_MCP_TIMEOUT` (default
  `900`) is how long Hermes waits for one call.

### Changes

`COMPOSE_PROFILES` now follows the `*_ENABLED` flags. `scripts/sync-profiles.sh`
runs from `make ensure-local` and at the end of `setup.sh`. A flag set to `1`
adds its profile; a flag set to `0` removes the profile if the sync added or
adopted it. Profiles without a flag (`core`, `n8n-postgres-legacy`, an
overlay's own) are left as they are. An overlay that writes `COMPOSE_PROFILES`
itself should set the matching flags too, or a flag at `0` leaves the profile
running with a warning on every sync. `make services` lists each flag and its
profile's state, and `make up` prints the profiles it starts.

GPT Researcher for Hermes. Hermes never registered `gptr-mcp` before, so chats
had no deep research tools. The new `research` profile starts `gptr-mcp` alone
(no n8n, no REST service, no published port), and `setup.sh --research` or
`GPTR_MCP_ENABLED=1` turns it on. The bootstraps register `mcp_servers.gptr`
on the default and browser profiles with five tools and drop it from
api-server. `gptr-mcp` also stays in `automation`, so `automation` installs
see no change unless they set the flag. Both bootstraps get four new
`GPTR_MCP_*` environment variables, so the first start after upgrading runs
the full bootstrap once. See
[docs/gpt-researcher.md](docs/gpt-researcher.md).

CI: `scripts/test-bootstrap-stamp.sh` uses an if-block for the skipped-run
spawn check, which CI's shellcheck flagged as SC2015 on v0.3.8. Test-only.

## v0.3.8 — 2026-11-03

### Upgrade steps

1. `docker compose up -d`. It recreates `hermes` and both profile bootstraps.
   The first start after upgrading runs the full bootstrap once (about 45 s);
   later starts skip it. Sessions with a cached agent keep the old tool-loop
   setting until the gateway restarts.
2. An overlay that runs `hermes-browser-bootstrap` on its own should set
   `HERMES_BOOTSTRAP_SHARED=1` on it, or the default profile and the other
   profiles are no longer configured.
3. Starting `hermes` alone with `docker compose up hermes` no longer starts
   its MCP sidecars. Start them by name, or use `docker compose up`.

### New optional `.env` keys

- `MCP_PARKED_RETRY_INTERVAL` (default `15`): seconds between probes of a
  parked stack MCP server. Empty keeps Hermes' 300 s.
- `HERMES_BOOTSTRAP_FORCE` (default `0`): `1` runs the full bootstrap even
  when nothing has changed. `make hermes-reload` sets it.

### Host requirements

- Docker Engine 25 or later, for `start_interval` on the `hermes` and
  `hermes-webui` healthchecks.

### Changes

Startup (Boundary CR 0019). On a five-profile stack with Hermes v0.22.5,
`hermes` used to start 31.6 s after `docker compose up`, behind both
bootstraps and the neo4j, lightrag, lightrag-mcp chain. It now starts at
8.2 s and turns healthy at 32.9 s, when the api-server gateway answers.

- **The profile bootstraps skip their work when nothing has changed** since
  the last complete run (R1). They compare their inputs and the config files
  they write with stamps in `data/hermes/.bootstrap-stamps/`; any difference
  runs the full bootstrap. See
  [docs/hermes.md](docs/hermes.md#when-the-bootstrap-runs). A skipped run
  takes 0.5 s.
- **A full bootstrap batches its `hermes config set` keys** in one Python
  process: about 2 CLI calls per launch instead of about 200. The two
  bootstraps took 174 s each; a full run now takes 20 s and 13 s.
- **`hermes-browser-bootstrap` configures the `browser` profile only.**
  `hermes-api-bootstrap`, which runs first, keeps the default profile and the
  sweep over every profile.
- **`hermes` turns healthy only once the api-server gateway answers** `/health`
  on 8643 as well as the dashboard on 9119. The gateway binds after startup
  MCP discovery, and the old check reported healthy about 27 s before chats
  worked.
- **A server down at startup no longer costs every profile Hermes' 3 initial
  connect attempts.** Once one profile has parked it after them, other
  profiles with the same name and target park it after one attempt for
  120 s. With Boundary's MCP server closed, startup discovery took 30 s and
  now takes 9 s. See
  [docs/extending.md](docs/extending.md#mcp-servers-your-app-hosts).
- **`hermes` no longer waits for its MCP sidecars** (R3): `lightrag-mcp`,
  `mcp-searxng`, `caldav-mcp`, `opencode-mcp`, `sql-mcp-ro`, `sql-mcp-rw` and
  `vikunja` are gone from its `depends_on`. A sidecar still booting parks,
  and the bootstrap now sets `parked_retry_interval` on every MCP entry that
  points at a sidecar, so its tools return within about 15 s of it coming
  up. See [docs/hermes.md](docs/hermes.md#what-hermes-waits-for-at-start).
- **A new cont-init step, `007-profile-ownership`, runs before the image's
  `01-hermes-setup`.** It removes sockets left at `gateway.sock` and
  `home/.config/browser-harness/runtime/*.sock`, where nothing binds them
  since those sockets moved to `/tmp`, and chowns the files under
  `profiles/` that are not hermes's. Either kind made `01-hermes-setup` run
  `chown -R` over all of `profiles/` on every boot, which took 55 s while the
  rest of the stack was starting.

Other changes:

- **Tool loops stop on every profile.** The bootstrap sets
  `tool_loop_guardrails.hard_stop_enabled=true`, so a turn ends after 5
  repeats of the same tool call or cycle of calls, including on `api_server`,
  where Hermes defaults to warn-only. Set `HERMES_TOOL_LOOP_HARD_STOP=false`
  to keep warn-only. Tool-loop warnings now follow the
  `<untrusted_tool_result>` wrapper rather than sitting inside it.
- **The `neo4j` healthcheck reads its credentials from `NEO4J_AUTH`** inside
  the container, so the password no longer appears in the probe command that
  `docker inspect` and `docker events` print. It is still in the container's
  environment.

## v0.3.7 — 2026-10-30

### Upgrade steps

1. `docker compose up -d --build llm-proxy`. The proxy code is baked into
   its image. With no fallbacks configured, routing, timeouts and errors are
   as before.

### New optional `.env` keys

- `LLM_PROXY_FALLBACKS_FILE` (default empty): container path of a JSON file
  of fallback upstreams for `chat` and `lightrag`. See
  [docs/extending.md](docs/extending.md#fallback-upstreams).
- `LLM_CONNECT_TIMEOUT` (default `10`): longest wait to connect to an
  upstream that has a fallback after it. The last upstream still waits up to
  `LLM_TIMEOUT`.

### Changes

- **Host scripts run under macOS `/bin/bash` 3.2 again.** `setup.sh` failed in
  `sync-buzz-profile.sh` from v0.3.6, and at the n8n credentials step because
  bash 3.2 reads nothing from `source <(...)`. `todo.sh` has not parsed under
  3.2 since v0.3.3, which stopped `make ensure-local`, `make up` and
  `setup.sh --todo`. `make bash32-test` and a macOS CI job now cover these. An
  install that set `HERMES_BUZZ_PROFILES=,` to work around the first failure
  can drop it. These runs use a stub `docker`, not a live stack.
- **`sync-buzz-profile.sh` does nothing on a stack that has not configured
  Buzz**: with `HERMES_BUZZ_ENABLED` off and `HERMES_BUZZ_PROFILES` and
  `BUZZ_RELAY_URL` empty, it no longer starts a Hermes container or writes
  `platforms.buzz.enabled: false` to the `browser` and `api-server` configs.
  Pins already written stay in place.
- **llm-proxy fallback upstreams**: `chat` and `lightrag` can each carry an
  ordered `fallbacks` list of `{url, api_key, model?}`, set through
  `POST /admin/upstreams` or `LLM_PROXY_FALLBACKS_FILE`. The proxy tries the
  next one when an upstream is unreachable or answers 429, 500, 502, 503 or
  504, never after a header timeout or once a response has started. `embed`
  refuses fallbacks with a 400. `GET /admin/upstreams` gains a `fallbacks`
  field on `chat` and `lightrag`, with `api_key_set` and no keys, and
  `POST /admin/reload` lists `chat.fallbacks` and `lightrag.fallbacks` when
  it re-read the file.
- **llm-proxy** responses carry `X-LLM-Proxy-Upstream: <route>;<index>`
  (0 = primary) unless the upstream sent that header itself. Request log
  lines gain the status and serving upstream
  (`POST /v1/chat/completions 200 upstream=chat;1`), and each attempt the
  proxy moved past is logged with its host and reason.

## v0.3.6 — 2026-10-28

### Not tested on a real install yet

Each of these passes its automated tests but has not had a run on a live
stack with real data. All three are opt-in; a stack that keeps the defaults
is not affected.

- **Boundary under `multiplex`.** WebUI chat, Signal delivery and the ssh
  terminal have run under the multiplexed gateway. Not yet run: a chat over
  the dashboard's `/api/ws` (9119), and `turn.heartbeat` /
  `session.live_status` during a long turn. Known upstream issue under
  `multiplex`: Hermes reads each profile's `.env` on the gateway's event loop
  for every `/p/<profile>/` request, and on Docker Desktop's file sharing a
  read sometimes takes one to several seconds. While one is pending, every
  profile's API waits and the WebUI can report the agent as not responding.
  `standalone` is not affected.
- **Messages.** The indexer, reader app, MCP and alerts have run only
  against a synthetic Messages store. Not yet run: the first real run in
  [docs/messages.md](docs/messages.md#first-real-run), including a new
  message reaching the webhook on 8646 under `multiplex`.
- **IMAP login and TLS.** Tested against GreenMail only. Not yet run: the
  first run on a real IMAP account in [docs/email.md](docs/email.md).

### Upgrade steps

1. `docker compose up -d`. `hermes` gets three new mounts and new
   environment variables, and both profile bootstraps get the topology
   variables, so compose recreates them. The topology stays `standalone`, so
   ports and processes are as before.
2. Optional, for iMessage/SMS: `./scripts/setup.sh --messages`, fill in
   `messages-index.toml`, build and install the reader app
   (`imessage/macos/build.sh`, `imessage/macos/install.sh --config …`) and
   grant it Full Disk Access, `make up`, `make hermes-reload`,
   `make messages-triage-cron`. See [docs/messages.md](docs/messages.md).
   Re-running setup without `--messages` adds `MESSAGES_MCP_ENABLED=0` and
   starts nothing. With messages off, the bootstraps remove any `messages`
   webhook route they added.

### New services

- `messages-mcp` (new **`messages`** profile, off by default): read-only MCP
  over the host-built Messages index plus a forwarder for the host watcher's
  new-message events, built locally from `imessage/` (`python:3.11-slim`,
  `mcp==1.30.0`). Mounts `MESSAGES_INDEX_DIR` read-only and
  `MESSAGES_EVENTS_DIR`. No host port, read-only root filesystem, all
  capabilities dropped, `no-new-privileges`, runs as `HERMES_UID:HERMES_GID`.
  Forwards events to the default profile's webhook listener on
  `MESSAGES_WEBHOOK_PORT` inside the compose network.

### New optional `.env` keys

- `HERMES_GATEWAY_TOPOLOGY` (default `standalone`): `multiplex` runs one
  Hermes gateway for every profile, as upstream intends. Switch with
  `./scripts/gateway-topology.sh multiplex|standalone`, which backs up
  `data/hermes` first. Unset, `HERMES_PIN_STANDALONE_GATEWAYS=0` still means
  `multiplex`.
- `MESSAGES_MCP_ENABLED` (default `0`): `1` registers `mcp_servers.messages`
  on the default and browser profiles and the `messages` webhook route on
  default. `setup.sh --messages` sets it.
- `MESSAGES_INDEX_DIR` / `MESSAGES_INDEX_FILE` (default `./data/messages` /
  `index.sqlite`): the host index, mounted read-only into `messages-mcp`.
- `MESSAGES_EVENTS_DIR` (default `./data/messages-events`): the host
  watcher's outbox, mounted into `messages-mcp`.
- `MESSAGES_WEBHOOK_SECRET` (default empty; `setup.sh --messages` generates
  it): shared by the forwarder and the webhook route. Empty turns new-message
  alerts off.
- `MESSAGES_WEBHOOK_PORT` (default `8646`): the default profile's webhook
  listener inside the `hermes` container (not published).
- `MESSAGES_MCP_URL` (default `http://messages-mcp:8000/mcp`),
  `MESSAGES_MCP_TIMEOUT` / `MESSAGES_MCP_CONNECT_TIMEOUT` (default `60` /
  `30`): endpoint and Hermes MCP timeouts for `messages`.

### Changes

- **IMAP login**: the IMAP source and IMAP drafts use AUTHENTICATE PLAIN
  when the server offers it, and LOGIN otherwise, never both on one
  connection. Passwords with non-ASCII characters now work on servers that
  offer AUTHENTICATE PLAIN. A server that disables LOGIN and doesn't offer
  AUTHENTICATE PLAIN, or a non-ASCII password over LOGIN, fails as a refused
  login (exit code 4, `imap_login_refused`) instead of crashing.
  `make mail-imap-test` now also covers TLS with `tls_ca`, STARTTLS, and the
  Keychain handoff through both mail apps, built against a throwaway keychain
  file (`MAIL_APPS_KEYCHAIN`, for tests).
- docs/email.md's first run on a real IMAP account now starts from a
  terminal with `password_env`, then checks the Keychain password through
  the installed reader app. Before, it had you run `make mail-index-doctor`
  after storing the password in the Keychain, which a terminal run can't
  read.
- **Messages MCP and alerts**: the bootstraps register `mcp_servers.messages`
  on the default and `browser` profiles, never `api-server`.
  `messages_triage_batch` is listed only on default. With
  `MESSAGES_WEBHOOK_SECRET` set, they enable the default profile's webhook
  platform (only if it was off, recorded in `.messages-webhook.json`) with a
  `messages` route that fires the `messages-triage` cron job. Routes you added
  are kept. The route works under both gateway topologies: the default
  profile's gateway opens the webhook listener in `standalone`, and the one
  multiplexed gateway does in `multiplex`. `make messages-triage-cron`
  creates that job with the messages tools only. The cron fence and
  `make doctor`'s cron check now cover `messages` as well as mail.
- **iMessage indexer**: deleted rows (unsent messages, chats that left the
  scope) are overwritten in the index file and dropped from the full-text
  index, and long runs commit every 500 changed rows so an interrupted first
  run resumes.
- **Multiplexed gateway, opt-in.** Under `multiplex` the API of each profile
  is at `http://localhost:8642/p/<profile>/v1`, with that profile's own key.
  Port 8643 (api-server) and the in-network 8644 (browser) keep working
  through `gateway-compat-proxy`, an s6 service in `hermes` that streams
  responses and passes WebSocket upgrades through, so Boundary, n8n and the
  WebUI need no change. The default profile gets its own `API_SERVER_KEY` in
  `data/hermes/.env`, and named profiles that never ran a gateway are parked
  once. Hermes rejects profile keys under 16 characters on `/p/<profile>/`;
  `make doctor` checks both. Details in
  [docs/hermes.md](docs/hermes.md#gateway-topology); the new base URL for apps
  is in [docs/extending.md](docs/extending.md#api-base-urls).
- `POST /v1/mcp/servers/{name}/reconnect` wakes parked connections in the
  answering process at once and adds `woken` (their count) to the 202 body.
- `HERMES_BUZZ_ENABLED=0` now turns Buzz off on the `HERMES_BUZZ_PROFILES`
  agent profiles too (keys kept). Before, their adapters kept running and
  retrying an absent relay, which under `multiplex` shares the process with
  every profile.
- WebUI turns can use `send_message` again (Signal delivery). Hermes v0.22
  dropped it from `hermes-cli` on `api_server`; the browser bootstrap now
  names it.
  Its description now tells the model that `target='signal'` works even
  though Signal is not a connected platform on the browser profile.
- The ssh terminal backend works again. Hermes puts temp files, and with
  them OpenSSH's ControlMaster socket, under `data/hermes/.../cache/scratch`,
  where Docker Desktop's file sharing cannot create the socket. `hermes`
  now sets `TMPDIR=/tmp`.
- `make gateway-preflight` runs Hermes' multiplex migration preflight against
  a temporary copy of the Hermes home and changes nothing.
- `make hermes-upgrade` refuses an agent tag that no longer supports
  `gateway.standalone` while the topology is `standalone`. On such
  an image ports 8643 and 8644 would stop answering.
- The WebUI's `send_message` reads `SIGNAL_*` from the calling profile's
  `.env` before the container environment. No change today, since both hold
  the same values; it keeps a multiplexed gateway from using another
  profile's Signal account.

## v0.3.5 — 2026-10-26

### Upgrade steps

1. `./scripts/setup.sh` to generate `HERMES_DASHBOARD_HANDOFF_SECRET`.
2. `docker compose up -d`. Six new mounts and one new environment variable
   on `hermes`, so compose recreates it. `mcp-searxng` is recreated too, for
   its new `SEARXNG_TIMEOUT_MS`.

### New services

- `search-gate` (profile `search-gate`, opt-in): a proxy in front of SearXNG
  that sends each query to one engine, paces each engine, moves a query to
  the next engine when one blocks, and caches results in the
  `search_gate_data` volume. A search that waits longer than
  `SEARCH_GATE_MAX_WAIT` gets no results and a `search-gate` entry in
  `unresponsive_engines`, and runs later for the cache. Off by default:
  clients keep calling `searxng` until `WEB_SEARCH_URL` points at the gate.
  Vendored from lead-gen, checked by `scripts/test-search-gate.py`. Details
  are in [docs/searxng.md](docs/searxng.md#search-gate).

### New optional `.env` keys

- `HERMES_DASHBOARD_HANDOFF_SECRET` (default empty): signs one-time sign-in
  links for the dashboard. `setup.sh` fills it in. Empty keeps
  `/auth/handoff` off (404).
- `WEB_SEARCH_URL` (default `http://searxng:8080`): the SearXNG-compatible
  base URL that `mcp-searxng`, `gpt-researcher` and `gptr-mcp` search
  through. Set it to `http://search-gate:8080` together with the
  `search-gate` profile.
- `SEARCH_GATE_ENGINES` (default `bing:10,google cse:20`),
  `SEARCH_GATE_MAX_WAIT` (default `15`), `SEARCH_GATE_TTL` (default `86400`)
  and `SEARCH_GATE_EMPTY_TTL` (default `3600`): the search gate's engines and
  pacing, how long a search waits, and cache lifetimes.
- `SEARXNG_TIMEOUT_MS` (default `20000`, image default `10000`): how long
  `mcp-searxng` waits for a search.

### Changes

- **Dashboard sign-in links**: `GET /auth/handoff?code=…` signs a browser in
  from a single-use code that expires within 60 seconds, HMAC-signed with
  `HERMES_DASHBOARD_HANDOFF_SECRET`, and redirects to the code's `next`.
  Password sign-in at `/login` is unchanged. `make dashboard-open NEXT=/kanban`
  mints a link from `.env` and opens it. Code format and redirects are in
  [docs/extending.md](docs/extending.md#sign-in-links).
- **Kanban task links**: `/kanban?task=<id>[&board=<slug>]` opens that task's
  drawer and scrolls its card into view.
- **Dashboard without its navigation**: `?embed=1` hides the dashboard's
  sidebar and headers for the rest of the tab, until `?embed=0`.
- All three are overlays on Hermes v0.22.5 (`patch-dashboard-board.py`,
  `patch-dashboard-handoff.py`, cont-init `13-patch-dashboard`), checked by
  `scripts/test-dashboard-handoff.py`.
- **Speaker names**: `speaker` (`{id, display_name}`) on `prompt.submit`
  names who answers a turn. Its assistant rows carry
  `display_metadata.speaker` in `session.history`, and later turns send those
  rows to the model with a `[speaker: …]` first line. Refused while a turn
  runs (`4085`). `gateway.capabilities` reports `turn_speaker`. An overlay on
  Hermes v0.22.5 (`patch-turn-speaker.py`), checked by
  `scripts/test-turn-speaker.py`. Details are in
  [docs/hermes.md](docs/hermes.md#speaker-names).
- `scripts/test-hosted-rooms.py` checks that upstream hosted rooms
  (`groups.*`) run each member in its own profile.
- **Compose before v5**: `docker compose` on Compose 2.x failed with
  `services.hermes conflicts with imported resource` since v0.1.0. The hermes
  side of each terminal backend moved from `compose/hermes/terminal-*.yml` to
  `docker-compose.hermes-terminal.yml`, which `hermes` extends; the fragments
  keep only `hermes-worker`. The resolved config is unchanged, so nothing is
  recreated.
- **OpenCode image**: `compose/opencode` builds from OpenCode 1.17.6 instead
  of `latest`. An install that built from a newer `latest` moves back to
  1.17.6 on its next build unless it passes `--build-arg OPENCODE_VERSION=…`.
- **`~/` paths**: `setup.sh --data-root ~/…`, `data-dir.sh`, `doctor.sh` and
  the Buzz scripts turned `~/foo` into `$HOME/~/foo`. They now expand it to
  `$HOME/foo`.

## v0.3.4 — 2026-10-25

### Upgrade steps

1. `docker compose up -d`. Three new mounts on `hermes` (`kanban_wake.py`,
   `patch-kanban-wake.py`, `005-remap-hermes-uid`), so compose recreates it.
   With this release the recreated container finishes setup on its first
   boot; no `docker compose restart hermes` is needed afterwards.
2. Hermes Agent v0.22.5 and WebUI 0.52.492 (from v0.22.2 and 0.52.458).
   The overlays no longer apply to v0.22.2. Back up `data/hermes` with
   `hermes` stopped, then run `make hermes-upgrade AGENT=v0.22.5 WEBUI=0.52.492`
   and the verification block in
   [docs/hermes-webui.md](docs/hermes-webui.md#verification). An app that
   sets its own image tags must move both together.
3. With the default ssh terminal backend: `docker compose build hermes-worker`,
   then `docker compose up -d --force-recreate hermes-worker hermes`. The
   rebuilt worker has new SSH host keys, and `hermes` adds them to its
   `known_hosts` only when it starts.

### Changes

- **Hermes v0.22.5 / WebUI 0.52.492**: WebUI 0.52.492 fixes pressing Enter on
  **Deny**, **Allow session** or **Always allow** in a tool approval, which ran
  **Allow once**. Overlay changes for v0.22.5:
  - `patch-history-budget`: the agent-build hook moved with `_make_agent` to
    `tui_gateway/agent_factory.py`. The `history_budget` wire contract and
    error `4028` are unchanged.
  - `patch-mcp-trust-details`: upstream moved the trust-gate prompt into
    `_ask_for_call` and added per-chat spend limits. Arguments still reach
    the approval entry under `mcp`; a spend-limit prompt now carries them
    too, and the summary in the prompt text follows the spend-limit notice.
  - `patch-send-message-tool`: the agent-callable `send_message` was skipped
    on v0.22.5 because its anchor moved. It registers again, and
    `scripts/test-send-message-tool.py` fails if any part of the patch skips.
  - `patch-control-socket-tmp`: v0.22.3 refuses a control socket whose
    directory is not private and accepts a pointer only to
    `hermes-gw-<hash>/control.sock`. The socket moved to
    `/tmp/hermes-gw-<hash>/control.sock`, and `gateway run --replace`
    discovery skips `$HERMES_HOME/gateway.sock` as the client already did.
    `scripts/test-hermes-topology.py` checks this and the
    `019-pin-profile-gateways` pins.
  - `sessions.auto_prune` now defaults to `false` upstream. The
    `019-pin-profile-gateways` pin still writes `false`, which also keeps
    upstream's low-disk prune prompt from appearing.
- **Hermes first boot**: a newly created `hermes` container stopped its
  setup halfway. The image's `01-hermes-setup` runs
  `usermod -u "$HERMES_UID" hermes`, which updates `/etc/passwd` and then fails
  (exit 12) chowning the home directory, the `data/hermes` bind on Docker
  Desktop. The script stops there, so the hermes group stayed 10000 and
  `API_SERVER_KEY` generation and the skills sync were skipped until a restart.
  Every pin move that recreates the container hit this. A new cont-init,
  `005-remap-hermes-uid`, sets the uid and gid before `01-hermes-setup` by
  editing `/etc/passwd` and running `groupmod`, so `usermod` is never called.
  Nothing under `data/hermes` is chowned; ownership on the host is unchanged.
- **Hermes gateway (overlay)**: a dashboard session claims the kanban events
  of tasks it filed before a context compression rotated its key. They used
  to wait forever, even across resumes. The `gave_up` notification, which is
  also the turn that wakes the filing session, says whether a retry can help,
  carries up to 500 characters of the error and names the tools that repair
  the task. See [docs/extending.md](docs/extending.md#telling-the-session-that-filed-a-task).
- **mcp-searxng** 1.15.0 → 2.7.0. Hermes and OpenCode connect, list the same
  four tools and run `searxng_web_search` and `web_url_read` unchanged. A
  client of your own that posts to `http://mcp-searxng:3000/mcp` must now send
  `Content-Type: application/json` (otherwise HTTP 415), and a sessionless
  request must also send `MCP-Protocol-Version`.
- **SearXNG** 2026.8.11-e8e710e42 → 2026.10.24-ef0ec03da. The existing
  `searxng/settings.local.yml` works as is.
- **Ollama** (`ollama` profile) 0.11.11 → 0.40.11. `ollama-pull`, `/api/embed`,
  `/api/chat` and `/v1/chat/completions` behave as before on freshly pulled
  models. The arm64 image is 4.3 GB.
- **hermes-worker** base image alpine:3.21 → 3.24. The worker now has
  Python 3.14 (was 3.12), git 2.54, OpenSSH 10.3 and ripgrep 15.1, so
  `execute_code` runs on Python 3.14. `bash -l`, GNU tar `--no-overwrite-dir`,
  env persistence between commands and key login from `hermes` work as before.

## v0.3.3 — 2026-10-20

### Upgrade steps

1. Re-run `./scripts/setup.sh` over the existing `.env` and `data/`. It adds
   `VIKUNJA_MCP_ENABLED=0` and generates `VIKUNJA_SECRET`. Nothing new starts
   until you opt in with `--todo`.
2. `docker compose up -d`. The `hermes` system prompt (one sentence on where
   living todos live), both bootstrap services' environments, the new
   overlay mounts and `HERMES_TURN_HEARTBEAT_S` change, so compose recreates
   `hermes`.
3. Optional, for todo lists: `./scripts/setup.sh --todo`, `make up`,
   `make todo-init`, re-run `hermes-api-bootstrap` and
   `hermes-browser-bootstrap`, restart `hermes`. See [docs/todo.md](docs/todo.md).
4. Dashboard clients that send `profile` on `prompt.submit`: make sure it
   names the session's own profile, or drop it. A different profile used to
   be ignored silently and is now an error (see Changes).
5. Optional, for mail: `./scripts/setup.sh --mail`, fill in
   `mail-index.toml`, `make mail-index-doctor`, `make mail-index`, `make up`,
   re-run `hermes-api-bootstrap` and `hermes-browser-bootstrap`, restart
   `hermes`. See [docs/email.md](docs/email.md). Re-running setup without
   `--mail` adds `MAIL_MCP_ENABLED=0` and starts nothing.
6. Optional, for email drafts: `./scripts/setup.sh --mail-drafts`, `make up`,
   re-run both bootstrap services, restart `hermes`, and keep
   `make mail-drafts-watch` running on the host. Re-running setup without
   `--mail-drafts` adds `MAIL_DRAFTS_ENABLED=0` and starts nothing.
7. With mail or drafts enabled: rebuild the locally built mail images, since
   `make up` doesn't rebuild them: `docker compose up -d --build mail-mcp`
   (and `mail-drafts-mcp` with drafts). An old `mail-mcp` has no
   `/watermark`, and `mail-triage` then fails on every tick. Then re-run both
   bootstrap services and recreate `hermes`, then `make doctor`. Cron jobs without their own tool list stop
   getting the mail tools; doctor lists any job that still can read mail
   alongside other tools.
8. `docker compose up -d --build llm-proxy` for the new output and total-time
   limits (the proxy is a locally built image), then re-run both bootstrap
   services so every profile gets `model.max_tokens`. Profiles your app
   creates later need it written too (docs/extending.md).
9. With mail enabled, for the mail index's schema 2: first
   `docker compose up -d --build mail-mcp` (the new image reads schema 1 and
   2; the old one refuses 2), then `make mail-apps` and reinstall the reader
   (and drafts) app, then run `make mail-index` once. The run upgrades the
   index in place: ids are kept and nothing is fetched again, so
   `mail-triage` carries on where it was. Drafts requests queued before the
   upgrade still work.
10. Hermes Agent v0.22.2 and WebUI 0.52.458 (from v2026.9.14 and 0.52.113).
    `setup.sh` does not change image tags in an existing `.env`, and the
    overlays no longer apply to calendar-tagged agent images, so a `.env`
    left on `v2026.9.14` starts without them (`make doctor` fails on it).
    Back up `data/hermes` first (with `hermes` stopped). Then run `make hermes-upgrade AGENT=v0.22.2 WEBUI=0.52.458` (pulls both
    images, re-runs both bootstraps, recreates `hermes` and `hermes-webui`)
    and the verification block in [docs/hermes-webui.md](docs/hermes-webui.md#verification).
    An app that sets its own image tags must move both together.
11. Image pins moved (see Changes). `setup.sh` never rewrites an image key
    that is already in `.env`, so update `VIKUNJA_PROXY_IMAGE` or
    `SIGNAL_CLI_IMAGE` if you have set them, or delete the line to take the
    new default. Delete `CALDAV_MCP_IMAGE`: `caldav-mcp` is now built from
    source (see Changes), and an override that sets `platform: linux/amd64`
    on it can go. Then `docker compose up -d`.
12. With `rag` enabled, LightRAG moves from v1.4.9.3 to v1.5.7 (update
    `LIGHTRAG_IMAGE` if it is in `.env`). Back up `rag_storage` and the
    `neo4j_data` volume first. On a Linux host the new entrypoint runs
    `chown -R 1000:1000` on the mounted `rag_storage` and `inputs` before
    dropping to uid 1000, so those host directories change owner. To keep
    them owned by your uid, set `user:` on `lightrag` in an override; the
    entrypoint then skips the chown, and the directories must be writable by
    that uid. Rebuild `lightrag-mcp` too (`docker compose up -d --build
    lightrag-mcp`); without it `get_documents` gets a 405 from v1.5.7.
13. With `automation` enabled, n8n moves from 1.107.4 to 2.43.7 (update
    `N8N_IMAGE` if it is in `.env`). n8n migrates its database on first
    start and the migration only goes forward, so back it up before moving
    the pin. n8n keeps its workflows and credentials in SQLite in the
    `n8n_storage` volume, next to the `config` file that holds its
    encryption key (see item 14). Copy the whole directory:

    ```bash
    docker compose --profile automation stop n8n
    docker compose --profile automation cp n8n:/home/node/.n8n ./n8n-before-2.43.7
    ```

    Then `docker compose up -d`. Workflows you imported yourself that read
    `$env` stop working (see Behaviour changes).
14. With `automation`, n8n's store does not move. n8n has always kept its
    workflows, credentials and owner account in SQLite on `n8n_storage`,
    and still does. Before `docker compose up -d`, an overlay that binds n8n's
    `/home/node/.n8n` elsewhere must bind `n8n-import`'s to the same
    place, or `n8n-import` checks and seeds a store n8n never reads. Drop
    any override of the `postgres` service once your installs are on this
    release; it is deprecated and will be removed. After `up`, remove the
    old container with
    `docker compose --profile n8n-postgres-legacy rm -sf postgres`. Its
    `postgres_storage` volume holds only the demo data `n8n-import`
    seeded; delete it when you no longer want it. Existing installs never
    got the starter workflows in n8n; to add them, see
    [docs/n8n.md](docs/n8n.md#upgrading-an-existing-install).
15. `docker compose up -d` recreates `hermes` for the two kanban overlays
    (five mounts and `HERMES_KANBAN_GUARDS`). A client that files kanban
    tasks with `workspace_kind="worktree"` or `"dir"` should be ready for
    `kanban_create` and `POST /tasks` to refuse them (see Behaviour changes).

### New services

- `vikunja` (new **`todo`** profile, off by default): [Vikunja](https://vikunja.io)
  2.7.0 (AGPL-3.0) with its built-in MCP server. No host port. It joins
  `default` and the internal `db` network and keeps its data in
  schema `vikunja` of the shared Postgres. `todo` is added to
  `x-db-profiles`, so it starts `postgres-db`, `db-provision`, and the SQL MCP
  sidecars too. The SQL MCP is still registered only with `SQL_MCP_ENABLED=1`.
- `vikunja-proxy` (`todo` profile): `nginx:1.29.1-alpine` on `127.0.0.1:3456`
  in front of `vikunja`. Passes everything through and serves `/login-local`,
  which signs the browser in as the stack-managed account. About 4 MiB of RAM,
  capped at half a CPU.
- `mail-mcp` (new **`mail`** profile, off by default): read-only MCP over
  the host-built mail index, built locally from `compose/mail-mcp`
  (`python:3.11-slim`, `mcp==1.30.0`). No host port. Mounts only
  `MAIL_INDEX_DIR`, read-only, with a read-only root filesystem, all
  capabilities dropped and `no-new-privileges`. Runs as `HERMES_UID:HERMES_GID`.
- `mail-drafts-mcp` (new **`mail-drafts`** profile, off by default): MCP with
  `mail_draft_create` and `mail_draft_status`, built locally from
  `compose/mail-drafts-mcp` (`python:3.11-slim`, `mcp==1.30.0`). It only
  queues requests in `MAIL_DRAFTS_DIR`; it doesn't mount the mail index and
  can't send. No host port, read-only root filesystem, all capabilities
  dropped, `no-new-privileges`, runs as `HERMES_UID:HERMES_GID`.

### Required `.env` keys

Only with `todo` enabled.

- `VIKUNJA_SECRET`: `setup.sh` generates it for every install. If it is empty,
  Vikunja picks a new one each start and everyone is logged out.
- `VIKUNJA_MCP_TOKEN_RW` and `VIKUNJA_MCP_TOKEN_RO`: written by
  `make todo-init`. Without them the bootstrap logs a warning and registers
  nothing.
- `VIKUNJA_USERNAME` and `VIKUNJA_PASSWORD`: written by `make todo-init`.
  Without them `/login-local` shows an error and asks you to run it.

### New optional `.env` keys

| Key | Default | Purpose |
|---|---|---|
| `VIKUNJA_MCP_ENABLED` | `0` | `1` registers `mcp_servers.todos` on Hermes. `setup.sh --todo` sets it |
| `VIKUNJA_PORT` | `3456` | Loopback host port for the web UI |
| `VIKUNJA_PUBLIC_URL` | `http://localhost:${VIKUNJA_PORT}/` | Base URL in Vikunja's links and MCP page |
| `VIKUNJA_ENABLE_REGISTRATION` | `false` | Allow sign-up from the web UI |
| `VIKUNJA_SESSION_TTL` | `315360000` | Sign-in lifetime in seconds (10 years) |
| `VIKUNJA_PROXY_IMAGE` | `nginx:1.29.1-alpine` | `vikunja-proxy` image |
| `VIKUNJA_FILES_DIR` | `./data/vikunja/files` | Attachments bind mount |
| `VIKUNJA_IMAGE` | `vikunja/vikunja:2.7.0` | Vikunja image (MCP needs 2.7.0+) |
| `VIKUNJA_MCP_URL` | `http://vikunja:3456/api/v2/mcp` | Endpoint the bootstrap registers |
| `VIKUNJA_MCP_TIMEOUT` / `VIKUNJA_MCP_CONNECT_TIMEOUT` | `60` / `30` | Hermes MCP timeouts for `vikunja` |
| `MAIL_MCP_ENABLED` | `0` | `1` registers `mcp_servers.mail` on the default and browser profiles. `setup.sh --mail` sets it |
| `MAIL_INDEX_DIR` | `./data/mail` | Host folder holding the index; mounted read-only into `mail-mcp` |
| `MAIL_INDEX_FILE` | `index.sqlite` | Index file name inside `MAIL_INDEX_DIR` |
| `MAIL_MCP_URL` | `http://mail-mcp:8000/mcp` | Endpoint the bootstrap registers |
| `MAIL_MCP_TIMEOUT` / `MAIL_MCP_CONNECT_TIMEOUT` | `60` / `30` | Hermes MCP timeouts for `mail` |
| `MAIL_DRAFTS_ENABLED` | `0` | `1` registers `mcp_servers.drafts` on the default and browser profiles. `setup.sh --mail-drafts` sets it |
| `MAIL_DRAFTS_DIR` | `./data/mail-drafts` | Host folder for queued requests and their status; mounted into `mail-drafts-mcp` |
| `MAIL_DRAFTS_MCP_URL` | `http://mail-drafts-mcp:8000/mcp` | Endpoint the bootstrap registers |
| `MAIL_DRAFTS_MCP_TIMEOUT` / `MAIL_DRAFTS_MCP_CONNECT_TIMEOUT` | `60` / `30` | Hermes MCP timeouts for `drafts` |
| `LLM_DEFAULT_MAX_TOKENS` | `16384` | llm-proxy adds `max_tokens` to chat/completions requests that set no output limit. `0` = off |
| `LLM_STREAM_MAX_SECONDS` | `3600` | Longest one llm-proxy request may take, start to finish. `0` = no limit |
| `HERMES_MAX_TOKENS` | `16384` | `model.max_tokens` bootstrap writes to proxy profiles that have none. `0` = write nothing |
| `HERMES_PIN_STANDALONE_GATEWAYS` | `1` | `0` stops writing `gateway.standalone: true` into named profiles at `hermes` start (see Behaviour changes) |
| `HERMES_PIN_SESSIONS_KEEP` | `1` | `0` stops writing `sessions.auto_prune: false` into profiles at `hermes` start |
| `HERMES_KANBAN_GUARDS` | `1` | `0` turns off the kanban guards overlay: no workspace check at filing, the two-strike limit for every workspace error, no creator comment |

### Behaviour changes

These change defaults, to stop a model that never stops generating (a local
model ran one reply for 13 hours with no `max_tokens`; every timeout watched
only for silence). Set the keys above to `0` to get the old behaviour back.

- llm-proxy adds `max_tokens: 16384` to generation requests on the chat and
  LightRAG routes that set none of `max_tokens`, `max_completion_tokens` or
  `max_output_tokens`. A request with its own limit is unchanged.
- llm-proxy drops any request still running after 3600s, the same way as an
  idle stream (dead connection, upstream closed).
- Bootstrap sets `model.max_tokens=16384` on every proxy profile that has no
  value. Existing values, including `browser`'s 1024, are kept.
- **n8n 2.x blocks `$env` in workflow expressions** by default
  (`N8N_BLOCK_ENV_ACCESS_IN_NODE=true`), and this stack leaves it on. A
  `GPTR_URL` set in `.env` no longer reaches n8n; edit the URL in the
  workflow instead.

Hermes v0.22 changes two defaults that this stack sets back:

- **One gateway per profile.** v0.22 runs a single gateway that serves every
  profile and moves each profile's API server to `/p/<profile>/` on the
  default listener. The new cont-init `019-pin-profile-gateways` writes
  `gateway.standalone: true` into each named profile's `config.yaml` where the
  key is unset, before the image's reconciler runs. `api-server` stays on 8643
  and `browser` on 8644, a profile that ran a gateway still runs its own, and
  a profile that never ran one stays idle. Upstream marks `gateway.standalone`
  as temporary; see [docs/hermes.md](docs/hermes.md#gateway-topology).
- **Sessions are kept.** v0.22 deletes ended sessions inactive for 90 days on
  startup (`sessions.auto_prune: true`). The same script writes
  `sessions.auto_prune: false` into every profile where the key is unset. The
  `api-server` and `browser` profiles already had it; the default profile and
  agent profiles such as Buzz employees did not, and pruned under v2026.9.14
  too. A value set by hand is kept.

n8n's store:

- **n8n's Postgres is no longer started.** The `postgres` service (container
  `n8n-postgres`) moves from the `automation` profile to
  `n8n-postgres-legacy`. n8n never read it: the `n8n` service's environment
  list replaced the `x-n8n` anchor's, so the `DB_*` settings only reached
  `n8n-import`. `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` and
  `POSTGRES_IMAGE` are only used by that legacy service.
- **`n8n-import` seeds n8n's SQLite store**, and only when
  `database.sqlite` does not exist yet. It used to seed Postgres whenever
  Postgres had no workflows, and n8n never saw the result. A fresh install
  now gets the six starter workflows and both demo credentials in n8n.

n8n's environment:

- **n8n no longer sends diagnostics or shows the personalization survey.**
  The `n8n` service now merges the `x-n8n` anchor's environment instead of
  replacing it, so it gets `N8N_DIAGNOSTICS_ENABLED=false` and
  `N8N_PERSONALIZATION_ENABLED=false`, which only `n8n-import` had before.
  n8n also gets `LIGHTRAG_URL`, `NEO4J_HTTP_URL` and `SEARXNG_URL` for
  workflows to read. `docker compose up -d` recreates `n8n`. To turn
  diagnostics back on, set `N8N_DIAGNOSTICS_ENABLED: "true"` on `n8n` in a
  compose override file.

Kanban workspaces (overlay, `patch-kanban-guards.py`; `HERMES_KANBAN_GUARDS=0`
restores upstream behaviour):

- **Filing refuses a workspace the dispatcher can't build.** `create_task`
  now runs the spawn-time workspace checks once the project is resolved, so
  `kanban_create` returns a tool error and the dashboard's `POST /tasks` a
  400, and no task is filed. It refuses `worktree` with no path, no project
  and no board `default_workdir`; a path that isn't absolute or isn't in a
  git repo; and a repo, target or git dir this container can't write to. It
  refuses `dir` with no path, or one under a directory it can't write to.
  With the SSH terminal backend `/opt/projects` is read-only in `hermes`, so
  `worktree` tasks on those repos, including tasks linked to a project
  there, are now refused when filed instead of giving up later. `scratch` is unchanged.
- **A workspace error that can't heal gives up on the first claim.** A
  missing path, a path that isn't absolute or isn't in a git repo, or a
  repo the container can't write to blocks the task straight away. The block is sticky, so only an unblock releases
  it. The `gave_up` payload has `"retryable": false`, as does the give-up
  for a revoked credential or missing model (`terminal_provider`). Other
  give-ups have no `retryable` key and still use the failure limit.
- **A give-up comments on the creator task.** When a task filed by another
  task's worker gives up, the creator task gets a comment from
  `kanban-dispatcher` naming the task and its error.

### Changes

- **MCP trust approvals show the call** (`patch-mcp-trust-details.py`). When
  a write-capable tool on a `trust: untrusted` server asks for approval, the
  approval entry carries `mcp: {server, tool, arguments, tool_call_id}`, and
  the prompt text adds a one-line argument summary. Arguments are redacted
  and capped before they are stored, since `approval.pending` replays the
  entry as stored. Such approvals offer only `once` and `deny`: the gate
  accepted `session` and `always` as a single approval and remembered
  neither. Two different calls to one tool no longer share a prompt. With
  identical text, the second used to wait on the first and adopt its deny.
  See [docs/extending.md](docs/extending.md#mcp-approvals-for-untrusted-servers).
- **`profiles.create` takes `mirror_exclude`** (`patch-mirror-exclude.py`),
  glob patterns for keys the mirrored `.env` leaves out, so an agent created
  without calendar access holds no CalDAV password. Without it, nothing
  changes. See [docs/extending.md](docs/extending.md#keys-a-new-profile-leaves-out).
- **Gateway-registered calendars** are a supported path. The bootstrap
  removes only `caldav-*` entries, so calendars an app registers through
  the gateway under another prefix keep their entry and `.env` key on every
  bootstrap run. Documented in
  [docs/calendar.md](docs/calendar.md#calendars-registered-by-other-clients).
  `make calendar-test` runs the CalDAV bootstrap checks and both overlay
  tests.
- **n8n**: `n8n` and `n8n-import` set `DB_TYPE=sqlite` and both mount
  `n8n_storage` at `/home/node/.n8n`. `n8n-import` no longer depends on
  `postgres`, and checks for the database file instead of running
  `n8n list:workflow`, so a `docker compose up` that restarts it next to a
  running n8n never opens the live database.
- **n8n**: `scripts/generate-n8n-credentials.js` writes credentials n8n can
  decrypt. It base64-encoded the OpenSSL envelope in pieces, and n8n
  rejected both demo credentials with "Decrypted credentials data is not
  valid JSON". Re-run `./scripts/setup.sh` (or the script) to regenerate
  them.
- **Hermes v0.22.2 / WebUI 0.52.458**: Hermes Agent tags moved from calendar
  versions (`v2026.9.14`) to semver (`v0.21.6`, `v0.22.0`, `v0.22.2`). A semver
  tag is newer than every calendar tag. The overlays were re-anchored to
  v0.22.2:
  - Re-anchored: `patch-fabricated-result`, `patch-history-budget`,
    `patch-mcp-wake`, `patch-send-message-tool`, `patch-tool-search-visible`,
    `patch-tool-search-always-include`, and the WebUI
    `patch-webui-projects-library` (now wraps `load_workspaces` instead of
    rewriting it). `history_budget` now declares its contract fields at
    install time like the client-context overlay; its wire contract and
    error code `4028` are unchanged. The `POST /v1/mcp/servers/{name}/reconnect`
    contract is unchanged; `mcp_wake.py` reads YAML through `hermes_yaml`,
    because the v0.22 image has no PyYAML and the endpoint would otherwise
    fail on every call. `tool_search` no longer reports curated-deferred core
    tools (`cronjob_manage`, `todo_list`, `session_search`) as already active.
  - Dropped, covered upstream: `patch-reasoning-only-tool-markup` (v0.22
    promotes reasoning to the answer only on trusted routes; this stack's
    llm-proxy route re-prompts, checked by
    `scripts/test-reasoning-promotion-gate.py`),
    `patch-cron-default-deliver-signal` (v0.22 delivers a WebUI cron job with
    no origin to the Signal home channel), `patch-agent-browser-npx` (v0.22
    has no npx path; `08-warmup-agent-browser` still installs the CLI),
    `patch-webui-persisted-count` (fixed in WebUI #7672).
  - Dropped, dead: `patch-openrouter-empty-stream`. Its retry and message
    edits had not applied since v2026.9.
  - New overlay `patch-control-socket-tmp` (with `HERMES_CONTROL_SOCKET_IN_TMP=1`
    on `hermes`) binds the v0.22 gateway control socket on `/tmp`. On
    `data/hermes` (virtiofs) the socket cannot be connected to, and every
    per-profile gateway restarted in a loop.
  - The bootstrap scripts, `sync-buzz-profile.sh` and
    `scripts/lib/hermes-yaml.sh` fall back to `hermes_yaml` when PyYAML is
    missing, as it is in v0.22.
  - `make doctor` fails when `HERMES_AGENT_IMAGE_TAG` is a calendar tag, and no
    longer looks for the cron-default-deliver marker.
- **Image pins**: security and client-age bumps. `vikunja-proxy` moves from
  `nginx:1.29.1-alpine` (an end-of-life mainline release) to
  `nginx:1.30.6-alpine`. `signal-cli` moves from `signal-cli-jre:v0-14-7-2`
  to `v0-14-9-2`, ahead of Signal retiring older clients; the linked account
  store is read as before.
- **caldav-mcp** 0.1.1, built locally. Compose builds upstream's v0.1.1
  commit with upstream's Dockerfile and tags it
  `${IMAGE_PREFIX:-assistant}-caldav-mcp:0.1.1`, so the `calendar` profile
  runs natively on Apple Silicon. Upstream publishes linux/amd64 only. The
  old default, `ghcr.io/gelse/caldav-mcp:v0.1.0`, is not a published tag
  (upstream tags have no `v`), so that pin never pulled. `CALDAV_MCP_IMAGE`
  is no longer read. The first `up` with `calendar` fetches the source from
  GitHub.
- **LightRAG** v1.4.9.3 → v1.5.7, for the advisories fixed in 1.5.3–1.5.7
  (guest-token auth bypass, Cypher injection, upload path traversal). The
  server runs as uid 1000 instead of root. Without an API key, `/health`
  now returns only status fields (`status`, `core_version`,
  `pipeline_busy` and the like); `configuration`, queue and worker details
  need `X-API-Key`. The compose healthcheck and the `check_lightrag_health`
  MCP tool still pass. Entity and relation deletes moved from
  `/documents/delete_entity` and `/documents/delete_relation` to
  `/graph/entity/delete` and `/graph/relation/delete`.
- **lightrag-mcp**: `delete_by_entities`, `delete_by_doc_ids`,
  `create_entities`, `edit_entities`, `create_relations`, `edit_relations`
  and `merge_entities` call routes LightRAG does not serve (`/entities/…`,
  `/relations/…`, `/merge`, `DELETE /documents/{id}`), on v1.4.9.3 and
  v1.5.7 alike. LightRAG answers 404 and lightrag_mcp 0.1.1 reports
  `"status": "success"` with a `null` result. `insert_document` gets a 400
  from `POST /documents/text` on v1.5.7 and also reports `"status":
  "success"`, with `"None"` as the result. Queries, uploads and health work.
- **lightrag-mcp**: LightRAG v1.5 no longer serves `GET /documents` (405),
  so the image patches `get_documents` to page through
  `POST /documents/paginated`. The tool name and its output,
  `{"statuses": {"<status>": [doc, ...]}}`, are unchanged. Documents carry
  v1.5's fields (`track_id`, `error_msg`, with `error` copied from it), and
  statuses include v1.5's `parsing` and `analyzing`. Rebuild with
  `docker compose up -d --build lightrag-mcp`.
- **n8n** 1.107.4 → 2.43.7, past the advisories filed against 1.107.4.
  The bundled `WfGptrResearch01` workflow calls
  `http://gpt-researcher:8000/report/` directly instead of
  `{{ $env.GPTR_URL }}`, and `GPTR_URL` is no longer passed to `n8n` or
  listed in `.env.example`. n8n 2.x calls the workflow toggle **Publish**
  instead of **Activate**; the docs say publish.
- **Hermes bootstrap**: registers `mcp_servers.todos` (named for what users
  call it; an earlier `mcp_servers.vikunja` entry is removed) with an
  `Authorization: Bearer ${VIKUNJA_MCP_TOKEN}` header. The read-only token goes
  to `api-server`, the read/write token to default and `browser`, each into
  that profile's `.env`. With the profile off or the token missing, it removes
  the entry and the token.
- **`living-todos` skill**: uses the Vikunja tools when they are listed, and
  the markdown file otherwise. The Hermes system prompt says the same.
- **`make todo-init`** (`scripts/todo.sh`): asks nothing. It creates the
  Vikunja account (or adopts the only existing one) with a generated password
  kept in `.env`, mints both tokens, and recreates `vikunja-proxy`.
  Re-running it rotates the tokens. An adopted account's old password stops
  working. Both tokens add kanban on top of Vikunja's *Typed* preset: both
  read project views and buckets, and the read/write token also creates,
  renames and deletes buckets and moves tasks between them. Tokens minted
  before this change have no bucket access; re-run `make todo-init`, both
  bootstrap services, and restart `hermes`.
- **`make hermes-reload`**: runs both Hermes profile bootstraps and recreates
  `hermes`, the three steps most config changes need. `make hermes-upgrade`
  uses it, and the docs, `make doctor` hints, and `make todo-init` point to it.
- **`make todo-open`**: opens `http://localhost:3456/login-local`, signed in.
- **`make ensure-local` / `make up`**: with `todo` in `COMPOSE_PROFILES`,
  writes `compose/postgres/services/vikunja.env` if it is missing.
- **`make doctor`**: a todo section (profile, secret, database login, tokens,
  per-profile registration, `api-server` not holding the read/write token,
  container and HTTP health) and a port check for 3456.
- **Hermes kanban (overlay)**: `PATCH /tasks/{id}` takes `workspace_kind`,
  `workspace_path`, `clear_workspace_path` and `project_id` while the task
  isn't running (409 while it runs, 400 for a workspace that can't be built,
  and then none of the PATCH is applied). The task keeps its id, runs,
  comments and links, and an `edited` event records the old and new values.
  New orchestrator-only tools `kanban_update` (the same change) and
  `kanban_archive` (refuses a running task) sit beside `kanban_unblock` in
  the `kanban` toolset. Clients that don't send the fields see no change. See
  [docs/extending.md](docs/extending.md#changing-a-tasks-workspace).
- **Hermes gateway (overlay)**: while a turn runs, the gateway sends a
  `turn.heartbeat` event every 30 s (`HERMES_TURN_HEARTBEAT_S`, `0` for off)
  with `status`, `turn_started_at` and `idle_s`, and never after
  `message.complete`. New `session.live_status` returns one session's
  `status`, `running`, `turn_started_at` and `idle_s` by `session_id` or
  `session_key`, without a database read; a session that is not live answers
  `idle`. `gateway.capabilities` advertises both. Clients that ignore them see
  no change. See [docs/hermes.md](docs/hermes.md#turn-liveness).
- **Hermes gateway (overlay)**: `session.create`, `session.resume` and
  `prompt.submit` take an optional `context` string. Session context is added
  to the system prompt. Turn context is added to that turn's model input. The
  user's message and `session.history` stay as typed. Errors are `4080`
  (invalid), `4082` (a turn is running) and `4083` (isolated compute-host
  turns). `gateway.capabilities` advertises `client_context` and
  `prompt_profile_check`. Clients that leave the field out see no change. See
  [docs/hermes.md](docs/hermes.md#client-context).
- **Hermes gateway (overlay)**: `prompt.submit` with a `profile` that differs
  from the session's profile now fails with `4081` and
  `data.session_profile`. It used to be accepted and ignored: the turn ran on
  the session's profile. A matching or omitted `profile` behaves as before.
- **Mail indexer** (host-side, opt-in): `scripts/mail-index.py` indexes the
  accounts, mailboxes and date window named in a `mail-index.toml` config
  (copy `mail-index.toml.example`) into a local SQLite file with full-text
  search. By default it reads through Mail.app scripting, which needs the
  Automation permission for Mail and not Full Disk Access. With
  `source = "store"` it reads a snapshot of Mail's files instead, which is
  faster but needs Full Disk Access and a `store` path (there's no default).
  It never writes to Mail and prints counts and timings only. Bodies and
  attachment names are separate opt-ins. Exit code 4 means macOS refused the
  permission; 5 means a call to Mail failed or timed out. `make mail-index`,
  `make mail-index-doctor`, `make mail-index-mailboxes`,
  `make mail-index-test`, `make mail-script-test` (needs node). See
  [docs/email.md](docs/email.md).
- **Mail MCP** (`mail` profile): `mail_status`, `mail_search`, `mail_get` and
  `mail_thread` over the index. Every result carries a notice that message
  text is untrusted, and bodies come between markers that a message can't
  forge. Registered on the default and browser profiles only. With the
  profile off, or on `api-server`, the bootstrap removes any entry pointing
  at it. `make doctor` gets a mail section (profile, flag, index present,
  folder mode, per-profile registration, `api-server` not registered).
  `make mail-mcp-test`.
- **Mail drafts** (`mail-drafts` profile): Hermes can queue email drafts, and
  `scripts/mail-drafts.py` on the host saves them to Mail's Drafts through
  scripting. Nothing is ever sent; you send drafts from Mail. Replies thread
  through Mail's own reply. Requests are checked twice (in the container and
  on the host): plain addresses only, at most 20 recipients, one-line
  subjects, no attachments, a sender only from your own Mail accounts, and
  at most 20 drafts an hour. Registered on the default and browser profiles
  only. `make mail-drafts`, `make mail-drafts-watch`,
  `make mail-drafts-doctor`, `make mail-drafts-test`; `make doctor` gets a
  drafts section.
- **Mail helper apps** (macOS, opt-in): `make mail-apps` builds
  *Assistant Mail Reader* and *Assistant Mail Drafts*, each a small signed
  app carrying only its own helper's scripts, so each holds its own
  Automation permission (and Full Disk Access only for the reader, only with
  `source = "store"`) instead of your terminal or `python3`.
  `macos/mail-apps/install.sh` copies one to `~/Applications` and loads a
  LaunchAgent: the reader every 15 minutes, the drafts helper continuously.
  Needs `swiftc` and Python 3.11+. `make mail-apps-test`. Build output goes
  to the gitignored `build/`.
- **Mail MCP**: `mail_search` takes `after_id`, `mail_status` reports
  `newest_id`, and `GET /watermark` returns `newest_id=<n>`, which changes
  only when newer mail is indexed and holds no message content.
- **Mail triage cron** (opt-in): `make mail-triage-cron` creates a
  `mail-triage` Hermes cron job on the default profile with the mail tools
  only, which runs only when newer mail is indexed (`--monitor-url` on the
  watermark) and reports to Signal when `SIGNAL_HOME_CHANNEL` is set.
  `make mail-triage-cron-show`, `make mail-triage-cron-remove`,
  `make mail-cron-test`. See [docs/email.md](docs/email.md#proactive-review-cron).
- **Hermes bootstrap**: while mail or drafts is registered on a profile, the
  bootstraps set `platform_toolsets.cron` to `hermes-cron` plus every other
  MCP server, so cron jobs without their own tool list no longer get the mail
  tools. They keep everything else. A `platform_toolsets.cron` you wrote is
  kept, minus mail and drafts. The list is removed again when mail and drafts
  are both off. MCP servers added by hand reach cron jobs after the next
  bootstrap run. `make doctor` flags any cron job that can read mail
  alongside other tools.
- **Mail indexer**: deleted text is overwritten. The index turns on SQLite's
  `secure_delete` and FTS5's `secure-delete` (SQLite 3.42+), so a message
  that leaves scope, or a body blanked by turning `bodies` off, is gone from
  the file at once. It's compacted once for older indexes, after removals on
  older SQLite, and when over a quarter of it is free space. `run` reports
  `compacted`.
- **Mail indexer**: in `mailboxes` patterns, `*` now matches within one
  level and `**` matches any depth. `*` used to match nested mailboxes too,
  so a config using `*` or `Name/*` may index fewer mailboxes; use `**` to
  keep them. `run` and `doctor` report `mailboxes_missing` for exact names
  that weren't found.
- **Mail indexer (script source)**: mailboxes are looked up by path instead
  of walking the account's whole mailbox tree for every lookup, and accounts
  whose `mailboxes` are all exact names aren't listed at all. On accounts
  with many mailboxes this removes tens of seconds per run and per batch of
  50 messages. The drafts helper's reply lookup gets the same change.
- **Mail indexer**: saves progress every 50 messages, so a long first run
  that's cut short resumes on the next run instead of starting over.
- **Mail providers**: sources are now chosen per account
  (`[[accounts]] source = …`), and one index can mix them. See
  [docs/email.md](docs/email.md#providers).
  - Index schema 2 numbers messages itself, counting up and never reusing
    an id, and keeps each source's own id as `source_id`. `newest_id` and
    `after_id` now mean "indexed after" across every account. Results gain a
    `reply_ref`, which `mail_draft_create` takes as `reply_to`; the older
    `{id, account, mailbox}` form still works.
  - New `imap` source (opt-in): reads an IMAP account with `EXAMINE` and
    `BODY.PEEK[]`, so nothing on the server changes. The password lives in
    the Keychain (`macos/mail-apps/install.sh password <id>`) and the mail
    apps' launcher hands it to the helper on stdin; terminal runs use
    `password_env`. Proton works through Proton Mail Bridge.
  - Drafts for IMAP accounts are appended to the account's Drafts folder
    (`mail-drafts.py --config`, `--no-mail-app` without Mail.app). Still no
    way to send.
  - Message bodies are stored with LF line endings whatever the source.
  - `make mail-imap-test` checks the IMAP source and drafts against a
    throwaway GreenMail server (`greenmail/standalone:2.1.3`, pulled from
    Docker Hub on first run) loaded with the synthetic mail. It's skipped
    when Docker isn't running.
- **Docs**: [docs/email.md](docs/email.md) records the design for giving Hermes
  read access to Apple Mail, why scripting Mail.app is the default over Full
  Disk Access, and a survey of existing Apple Mail MCP servers.
  `scripts/make-synthetic-mail.py` writes a fake Mail store for developing
  the reader, and `make synthetic-mail-test` checks it.
- **iMessage indexer** (host-side, not wired into Hermes yet): `imessage/`
  holds a self-contained, stdlib-only reader for Messages.app history.
  `make messages-index` reads `chat.db` read-only into a scoped SQLite + FTS
  index; `make messages-index-doctor` and `make messages-index-chats` help
  write `messages-index.toml` (gitignored; template in
  `imessage/messages-index.toml.example`). It needs Full Disk Access and has
  been tested only against synthetic data. `make messages-index-test` runs
  its tests. See [imessage/README.md](imessage/README.md).
- **iMessage watcher and app** (host-side, not wired into Hermes yet):
  `make messages-watch` keeps the index current and, with a `[notify]`
  table, raises metadata-only new-message events to an outbox folder or a
  signed HTTP endpoint (Hermes generic-webhook HMAC V2). `make messages-app`
  builds *Assistant Messages Reader*, a sealed macOS app that holds Full Disk
  Access instead of your terminal, and `imessage/macos/install.sh` loads a
  LaunchAgent that runs the watcher. New host requirement only if you use
  it: grant the app Full Disk Access. Tests: `make messages-watch-test`,
  `make messages-app-test`.
- **Tests**: `imessage/make-synthetic-messages.py` writes a fake Messages.app
  store (`chat.db`, attachments, Contacts) for developing the iMessage reader,
  and `make synthetic-messages-test` checks it. See
  [imessage/README.md](imessage/README.md#synthetic-store).
- **Docs**: [docs/messages.md](docs/messages.md) records the design for giving
  Hermes read access to iMessage history and new-message events, and the
  open-source readers evaluated for it. Nothing reads messages yet.
- **Docs**: [docs/hermes.md](docs/hermes.md#platform-hints) documents
  `agent.platform_hints.<source>` for clients whose `source` has no built-in
  hint, and corrects the claim that `profile` works per turn.

## v0.3.2 — 2026-10-11

### Upgrade steps

1. Re-run `./scripts/setup.sh` over the existing `.env` and `data/`. It adds
   `SQL_MCP_ENABLED=0` and generates the three `DB_*_PASSWORD` keys. Nothing
   new starts until you opt in with `--db`.
2. `docker compose up -d`. The `hermes` system prompt, mounts, and networks
   (it joins a new internal `db` network beside `default`, even with `db`
   off) and the `opencode-mcp` environment change, so compose recreates both.
   Compose creates the `hermes_uv_cache` volume and the `db` network. An
   override that sets `networks:` on `hermes` must keep `default` and `db`.
3. Optional: delete the old per-profile uv caches, which nothing reads any
   more (several hundred MB each):
   `rm -rf data/hermes/home/.cache/uv data/hermes/profiles/*/home/.cache/uv`.
4. Optional, to use the shared database: `./scripts/setup.sh --db`, `make up`,
   re-run `hermes-api-bootstrap` and `hermes-browser-bootstrap`, restart
   `hermes`. See [docs/database.md](docs/database.md).

### New services

All in the new **`db`** profile, off by default. They are separate from n8n's
`postgres` (`automation`), which is unchanged.

- `postgres-db`: shared Postgres 18 with one database and a schema per owner.
  No host port.
- `db-provision`: one-shot role, schema, and grant reconciliation on every
  `up`.
- `sql-mcp-ro` / `sql-mcp-rw`: [postgres-mcp](https://github.com/crystaldba/postgres-mcp)
  0.3.0 as `agent_ro` (restricted mode) and `agent_rw`. Hermes registers ro on
  `api-server` and rw on the default and `browser` profiles.

### Required `.env` keys

Only with `db` enabled. `setup.sh` fills all three for every install.

- `DB_ADMIN_PASSWORD`, `DB_AGENT_RO_PASSWORD`, `DB_AGENT_RW_PASSWORD`. If
  they are empty, `postgres-db` refuses to initialise and `db-provision`
  exits non-zero. Compose does not fail on them, because it parses the
  service with the profile off.

### New optional `.env` keys

| Key | Default | Purpose |
|---|---|---|
| `CODING_ROOTS_APP_MANAGED` | empty | `1`: the `needs_access` hint says the app will ask for access instead of naming `make coding-root-add` |
| `CONTEXT_ROOTS_APP_MANAGED` | empty | `1`: the Hermes prompt says the app will ask for a missing context root instead of naming `make context-root-add` |
| `HERMES_UV_CACHE_DIR` | `hermes_uv_cache` | Host path to use for the shared uv cache instead of the named volume |
| `CODING_PATH_ALIASES` | empty | `;`-separated `hermes-path=host-path` pairs for project folders that are also host folders |
| `SQL_MCP_ENABLED` | `0` | `1` registers the shared-database SQL MCP on Hermes. `setup.sh --db` sets it |
| `DB_NAME` | `assistant` | Shared database name (`db` profile) |
| `DB_DATA_DIR` | `./data/db` | Shared Postgres bind mount |
| `DB_BACKUP_DIR` | `./data/db-backups` | `make db-backup` output |
| `DB_IMAGE` | `postgres:18-alpine` | Shared Postgres image |
| `SQL_MCP_IMAGE` | `crystaldba/postgres-mcp:0.3.0` | SQL MCP sidecar image |
| `SQL_MCP_RO_URL` / `SQL_MCP_RW_URL` | `http://sql-mcp-{ro,rw}:8000/sse` | Endpoints the bootstrap registers |
| `SQL_MCP_TIMEOUT` / `SQL_MCP_CONNECT_TIMEOUT` | `60` / `30` | Hermes MCP timeouts for `sql` |

### Changes

- **opencode-mcp**: `coding_start_task` translates a path listed in
  `CODING_PATH_ALIASES` (or a path under it) to its host path before
  checking the roots, and `coding_list_roots` returns the pairs as `aliases`.
  An alias does not grant access. See
  [docs/opencode.md](docs/opencode.md#project-folder-aliases).
- **opencode-mcp**: the default `needs_access` hint names `hermes-worker`
  (or `hermes` on the local backend) as the container to recreate, instead
  of `hermes`.
- **Hermes**: the system prompt no longer repeats the `make coding-root-add`
  steps. It tells the model to follow the `needs_access` hint, so the hint is
  the one source for that text. It lists the alias pairs when
  `CODING_PATH_ALIASES` is set.
- **Hermes**: the `delegate-coding` skill (1.3.0) follows the `needs_access`
  hint. When the hint says the app will ask, the model names the folder in
  one sentence and ends the turn. It uses the alias pairs for "this project"
  instead of matching folder names against the roots.
- **Hermes**: `POST /v1/mcp/servers/{name}/reconnect` on the API server
  (8643, API key) wakes a parked MCP server in every profile within about a
  second. It returns `202`, or `404` when no profile configures the name. It
  never restarts a connected server. See
  [docs/extending.md](docs/extending.md#mcp-servers-your-app-hosts).
- **Hermes**: `mcp_servers.<name>.parked_retry_interval` (seconds, floor 10)
  sets how often a parked server is tried again. Unset keeps Hermes' 300 s.
  An app that hosts its own MCP server should set it, and
  `keepalive_interval`, to about 15.
- **Hermes**: every profile shares one uv cache on the new `hermes_uv_cache`
  volume (`UV_CACHE_DIR=/opt/uv-cache`), and a start-up script warms it with
  browser-use in the background. `browser_exec` ran the browser-use CLI with
  `uvx` from a cache under each profile's home on `data/hermes`, which took
  about a minute per call on Docker Desktop. It now takes about a second.
- **model-use**: writes every Hermes profile in one container run instead
  of 15 `hermes config set` calls, so a switch takes a couple of seconds.
  It now updates every profile under `data/hermes/profiles/`, not only the
  default, `browser` and `api-server`, so profiles from `make agent-create`
  follow the stack model. A profile whose `model.base_url` is not
  `llm-proxy` keeps its model.
- **model-sync**: `make model-sync` (`scripts/model-use.sh --sync`) copies
  `LLM_MODEL` from `.env` to Hermes and OpenCode, for when `.env` was edited
  by hand.
- **Database**: grants enforce the boundaries. `agent_ro` reads every schema.
  `agent_rw` also creates and writes in schema `agent`. Each integration's
  `svc_<slug>` role (`make db-service-add NAME=<slug>`) owns and migrates only
  its own schema. `public.data_catalog` lists every schema, table, and column
  with its `COMMENT ON` text.
- **Hermes**: new `database` skill. `mcp_servers.sql` exposes five tools
  (`list_schemas`, `list_objects`, `get_object_details`, `execute_sql`,
  `explain_query`). With `SQL_MCP_ENABLED=0` the bootstrap removes earlier
  `sql` registrations.
- **Make**: `db-backup` (`pg_dump -Fc`, mode 600), `db-service-add`,
  `db-psql`. `make doctor` gains a shared-database section, including a probe
  that `agent_ro` cannot write.
- **Compose**: an `x-db-profiles` anchor lists the profiles that start the
  database. An integration appends its own profile there.

## v0.3.1 — 2026-10-07

### Upgrade steps

1. Re-run `./scripts/setup.sh` over the existing `.env` and `data/`. No
   `.env` changes.
2. `docker compose up -d`. The `hermes` service gains three read-only
   `/bootstrap` mounts, so compose recreates it and cont-init applies the new
   overlays.

### Changes

- **Hermes**: a reply that is only reasoning and contains a malformed tool
  call (often just `</parameter></function></tool_call>`) is re-prompted
  instead of shown as the answer. Hermes v2026.9 started showing such
  reasoning as the final reply, and v2026.8 re-prompted. A model that keeps
  doing it is re-prompted at most twice per turn, then Hermes behaves as
  before. Reasoning-only replies without tool-call tags are unchanged. See
  `compose/hermes/patch-reasoning-only-tool-markup.py`.
- **Hermes**: a `browser_exec` result gains a `hint` field when the code
  imported the browser helpers from a module that does not exist, or ran and
  printed nothing. Results that print output are unchanged.
- **Hermes**: the `browser-login` skill (1.2.0) covers the browser-use
  backend, where `browser_exec` and the vault tools are the only browser
  tools, with working sign-in code. It lists the form's inputs before typing,
  and says what to do when a login was saved from a page without the form.
- **Hermes**: when `browser_vault_save_login` stores a login but the page has
  no form to fill, its `next` now says to open the sign-in form and call
  `browser_vault_fill` with the returned handle.
- **Hermes**: a reply that asks the user for a password in chat is re-prompted
  toward the vault tools instead of shown (at most twice per turn, shared
  with the fabricated-result check).
- **Gateway contract**: `session.create` and `session.resume` declare
  `history_budget`, and `message.complete` / `session.context_breakdown`
  declare `history_budget`, `history_tokens`, `history_first_row_id` and
  `history_summarised`. Hermes v2026.9 refused `history_budget` with `4000`
  and logged a contract warning for the reply fields.

### Behaviour changes

- **`history_budget` takes effect.** On v2026.9.14 the gateway refused it, so
  a client that retries without it (Boundary does) ran every session with no
  budget. Sessions that ask for a budget now get a windowed prompt and the
  `history_*` horizon fields.
- **`browser_exec` prints a trailing expression.** Code that ends in a bare
  expression (`js(...)`, `page_info()`) returns its value when it is not
  `None`, as a Python prompt does. Code ending in `print(...)` or a statement
  is unchanged.

## v0.3.0 — 2026-10-06

### Upgrade steps

1. Re-run `./scripts/setup.sh` over the existing `.env` and `data/`.
2. `docker compose up -d --build llm-proxy`. The proxy code is baked into the
   locally built `${IMAGE_PREFIX}-llm-proxy:local` image, so a plain `up -d`
   keeps the old proxy.
3. `docker compose up -d`. The Hermes bootstraps run again and set the new
   stale-stream timeout and auto-title settings on every profile.
4. Optional: delete `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `FAST_LLM`,
   `SMART_LLM`, `STRATEGIC_LLM` and `EMBEDDING` from `.env` (see below).

### New optional `.env` keys

| Key | Default | Purpose |
|---|---|---|
| `LLM_STREAM_IDLE_TIMEOUT` | `LLM_TIMEOUT` | Longest silent gap in a streamed reply before llm-proxy drops it |
| `HERMES_STREAM_RETRIES` | `1` | Hermes reconnects per failed stream (was Hermes' default, 2) |
| `HERMES_PROXY_STALE_TIMEOUT` | 300 local / 180 cloud | `agent.local_stream_stale_timeout` on every bootstrapped profile (was 900) |
| `HERMES_BROWSER_AUTO_TITLE` | `auto` | WebUI auto-titling: off for a local upstream, on for a cloud one |
| `LLM_PROXY_AWAIT_PUSH` | empty | llm-proxy routes that answer 503 until an admin push names them |

### Removed `.env` keys

`setup.sh --ollama` no longer writes `OPENAI_BASE_URL`, `OPENAI_API_KEY`,
`FAST_LLM`, `SMART_LLM`, `STRATEGIC_LLM` or `EMBEDDING`, and `.env.example`
no longer lists them. Compose sets them for `gpt-researcher` from `LLM_MODEL`
and `EMBEDDING_MODEL` and never read them from `.env`. You can delete them
from an existing `.env`.

### Behaviour changes

These change defaults. Set the keys above to get the old behaviour back.

- Hermes reconnects a failed stream once instead of twice.
- Bootstrap sets `agent.local_stream_stale_timeout` on every Hermes profile
  that it points at llm-proxy (default, `api-server`, `browser`, and any
  custom profile), sized from `LLM_BINDING_HOST`. Upstreams pushed later through the admin API are not
  seen; re-run the bootstraps after changing it.
- With a local upstream, the `browser` profile stops auto-titling sessions.
  The title call used the same model and ran ahead of the reply.

### Changes

- **llm-proxy** admin responses (`GET`/`POST /admin/upstreams`) gain a
  per-route `pushed` flag and a top-level `proxy` object with `boot_id` and
  `started_at`. `boot_id` changes on every start, so an admin client can tell
  the proxy restarted. Existing fields are unchanged.
- **llm-proxy** can hold routes until an admin client pushes them
  (`LLM_PROXY_AWAIT_PUSH`). A held route answers `503` with the reason
  instead of reaching the upstream without a key. Off by default.
- **docs/extending.md** documents starting the proxy with no key, the admin
  API as a stable interface, and the Hermes settings a downstream app should
  keep if it writes profile config itself.
- **llm-proxy** forwards each upstream chunk as it arrives. It used to hold
  small SSE events until 8 KB had collected, so a slow model looked stalled.
- **llm-proxy** drops the client connection when the upstream fails after the
  reply has started. It used to write a `502` status line into the middle of
  the chunked body. Failures before the reply starts are still a plain `502`.
- **llm-proxy** closes the upstream request when the client disconnects, even
  during prefill when nothing is being written. A dropped request no longer
  keeps a model server that runs one request at a time busy.

## v0.2.0 — 2026-10-06

### Upgrade steps

1. Re-run `./scripts/setup.sh` over the existing `.env` and `data/`.
2. If you overrode `lightrag` to use the published image, you can drop that
   override. If your `.env` sets `LIGHTRAG_BASE_IMAGE`, it still works. The
   new name is `LIGHTRAG_IMAGE`.
3. `docker compose up -d`. `lightrag` switches from the locally built
   `assistant-lightrag:local` to `ghcr.io/hkuds/lightrag:v1.4.9.3`, which is
   pulled on first start. You can then remove `assistant-lightrag:local`.

### Host requirements

- **python3 3.9 or newer** is now checked by `setup.sh` (it was already used,
  without a check). On macOS without the Command Line Tools, `/usr/bin/python3`
  is a stub. Run `xcode-select --install` or install Python first.
- **ssh-keygen** is now checked by `setup.sh` (used since v0.1.0 for the worker key).

### New optional `.env` keys

All default to the previous behaviour.

| Key | Default | Purpose |
|---|---|---|
| `CONTAINER_PREFIX` | empty | Prefix for every `container_name` |
| `IMAGE_PREFIX` | `assistant` | Built images are `${IMAGE_PREFIX}-<service>:local` |
| `NEO4J_HTTP_HOST_PORT` | `7474` | Host port for the Neo4j browser |
| `NEO4J_BOLT_HOST_PORT` | `7687` | Host port for Neo4j Bolt |
| `N8N_HOST_PORT` | `5678` | Host port for n8n (also used in `WEBHOOK_URL`) |
| `LIGHTRAG_IMAGE` | `ghcr.io/hkuds/lightrag:v1.4.9.3` | Replaces `LIGHTRAG_BASE_IMAGE` |
| `LLM_BINDING_API_KEY_FILE` | empty | Read the chat key from a file |
| `LIGHTRAG_LLM_BINDING_API_KEY_FILE` | empty | Read the LightRAG extraction key from a file |
| `EMBEDDING_BINDING_API_KEY_FILE` | empty | Read the embedding key from a file |

### Changes

- **llm-proxy** reads keys from `*_API_KEY_FILE` when set, and re-reads them on
  `SIGHUP` or `POST /admin/reload`. You can rotate a key without recreating the
  container, and it stays out of `docker inspect`.
- **LightRAG** runs the published image. The local patch build no longer
  built against v1.4.9.3.
- **Signal and Buzz profile syncs** edit `config.yaml` through the Hermes image
  instead of `docker compose exec hermes`. They now work before the first start
  and under any compose project name. They no longer append a second
  `platforms:` key, and they merge the duplicate keys left by earlier runs.
- **`make doctor`** fails when a nested `/opt/projects/<slug>` bind on `hermes`
  has no host folder.
- **`reset-neo4j-password.sh`** finds Neo4j through compose instead of by
  container name.
- **Docs:** new `docs/extending.md` covers second copies, overlay mounts,
  stable container paths, worker mounts and key rotation.

## v0.1.0 — 2026-10-06 (commit 259fd1f)

The first tagged release. It covers the work since `edf2465`.

### New services

| Service | Profile | Notes |
|---|---|---|
| `llm-proxy` | `core` | Holds the real model keys. Every client calls it with the placeholder `local-llm`. Admin API on `127.0.0.1:${LLM_PROXY_ADMIN_PORT:-4001}`. |
| `hermes-worker` | `core` | SSH target for Hermes shell and file tools when `HERMES_TERMINAL_BACKEND=ssh` (the default). Defined in `compose/hermes/terminal-ssh.yml`. |
| `opencode-mcp` | `coding` | Lets Hermes delegate `coding_*` tasks to OpenCode. |
| `caldav-mcp` | `calendar` | CalDAV calendars over MCP, with multiple accounts. |
| `signal-cli` | `signal` | Linked-device Signal for Hermes. |

### Required `.env` keys

`setup.sh` fills in any of these that are missing. It generates the secrets and prompts for or defaults `OPENCODE_WORKSPACE_HOST`.

- `LLM_PROXY_ADMIN_TOKEN`
- `LIGHTRAG_API_KEY`
- `OPENCODE_SERVER_PASSWORD`, `OPENCODE_WORKSPACE_HOST`
- `HERMES_DASHBOARD_PASSWORD`, `HERMES_DASHBOARD_AUTH_SECRET` (already required before)

### Host requirements

- `ssh-keygen`, to create the worker key under `compose/hermes/worker/ssh/`.
- `python3` (3.9+), for the setup and sync scripts.

### Notable changes

- Hermes shell and file tools run on `hermes-worker` by default. Hermes mounts
  `/opt/projects` read-only. Project folders and coding or context roots
  belong on the worker.
- `ASSISTANT_DATA_ROOT` moves projects, voice, memory and LightRAG inputs
  outside the repo.
- `sources.yaml` project registry, plus `CODING_EXTRA_ROOTS` and `CONTEXT_EXTRA_ROOTS`.
- Independent agents replace Buzz employees.
- Browser-harness sockets moved off the `data/hermes` bind mount.
