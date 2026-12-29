# Built-in add-ons

Each directory holds the `addon.json` manifest of one optional service and,
when the add-on runs containers of its own, the `compose.yml` that defines
them (see [Compose files](#compose-files)). The directory is named after the
last segment of the manifest's `id`. The format is experimental while the
stack is in 0.3.x, and field names can change between patch releases, with a
changelog entry. The add-ons so far are GPT Researcher (`gptr/`), Actual
Budget (`actual/`), Bitwarden (`bitwarden/`), Twenty CRM (`twenty/`),
LightRAG (`lightrag/`), n8n (`n8n/`), Email on this Mac (`email-local/`: the
Mail.app `mail` and `drafts` servers) and Email over IMAP (`email/`:
containers that hold the account passwords, registered as `email` and
`email-drafts`); both email add-ons are described in
[docs/email.md](../docs/email.md). The AI text detector (`detector/`) is
described in [docs/detector.md](../docs/detector.md). The SQL MCP (`sql/`)
is described in [docs/database.md](../docs/database.md), CalDAV calendars
(`caldav/`) in [docs/calendar.md](../docs/calendar.md), Email aliases
(`email-alias/`) in [docs/email-aliases.md](../docs/email-aliases.md) and
OpenCode (`opencode/`) in [docs/opencode.md](../docs/opencode.md). Home
Assistant (`home-assistant/`), which runs no container, is described in
[docs/home-assistant.md](../docs/home-assistant.md). Messages
(`messages/`) is described in [docs/messages.md](../docs/messages.md); its
new-message webhook route is still set by the bootstrap's
`configure_messages_webhook`, keyed on `MESSAGES_MCP_ENABLED`, because no
other add-on needs a webhook yet. Signal (`signal/`) and Buzz (`buzz/`) are
Hermes chat platforms rather than MCP servers, described in
[docs/signal.md](../docs/signal.md) and [docs/buzz.md](../docs/buzz.md).

What reads a manifest:

- `scripts/sync-profiles.sh` takes the `builtin` block (`flag`, `profile`,
  `seed`) as one more row of its flag-to-profile table.
- Both `hermes-*-bootstrap` services mount this directory,
  `scripts/lib/addon_manifest.py` and the `scripts/lib/addonspec` package it
  imports, and register the `mcp` block on each
  profile listed in `mcp.profiles` while the flag is on. A profile left out
  gets no entry, and turning the flag off drops the entries. `mcp` is
  optional: Bitwarden, n8n, Signal and Buzz have none.

Optional fields beyond the basics, checked by `addon_manifest.py validate`
(`scripts/lib/addonspec/validate.py`) except where noted:

- `gateway`: `{platform, sync}` for an add-on that switches a Hermes chat
  platform instead of (or besides) registering an MCP server. `platform` is
  the Hermes platform name (`platforms.<platform>` in a profile's
  `config.yaml`); nothing reads it yet besides the validator. `sync` is a
  host script, `scripts/<name>.sh` with no arguments, that reads the flags
  from `.env` and seeds or clears the platform's variables in the Hermes
  profiles. `addon.sh enable` and `disable` run it after writing the flags
  and before `sync-profiles.sh`, and again after an enable rolls the flags
  back; it must be safe to re-run, and a non-zero exit fails the step
  `flags`. `make ensure-local` and `setup.sh` run the two existing scripts by
  name. `addon.sh` doesn't recreate `hermes`, so the gateways pick the change
  up at the next `make hermes-recreate`. A manifest with `gateway` may leave
  out `services` (Buzz runs in `hermes` and has no container). So may an
  add-on whose `mcp` entries all have `instances` with a `url` that starts
  with `{setting:`, since every server is at an address the person gives;
  `enable` and `disable` then start and stop no container. An add-on
  that reads personal data may send only when it has a `gateway` and no `mcp`
  entry, so the agent gets no tool over the store it reads; it still needs
  `cron: false`. Signal and Buzz use it.
- `postInstallMessage`: a non-empty string of Markdown. `addon.sh list --json`
  passes it through as `postInstallMessage`; nothing else reads it, and the
  key is absent from the listing when the manifest has none.
- `store`: display facts for Boundary's add-on store, passed through by
  `addon.sh list --json` as `store` (`{}` when the manifest has none), beside
  `description`. Its one field so far is `dataLeaves`, a sentence saying what
  leaves this Mac and where it goes; it is required when
  `permissions.egress` includes `internet`. Unknown keys are refused.
- `gates`: a list of `{flag, profile, seed}` for built-in add-ons, each one
  more flag-to-profile row after `builtin`, so a second flag can switch on
  part of an add-on. A gate flag must differ from `builtin.flag` and from the
  other gates. Bitwarden's `BITWARDEN_LOCAL_ENABLED` (profile `vault`, the
  local Vaultwarden) is one. Keys appear in the order `flag`, `profile`, `seed`, one per
  line, because `sync-profiles.sh` reads them line by line with `sed`.
- `mcp`: one object or a non-empty list of them. Each entry may set its own
  `title` and `when: {"gate": FLAG}`; the entry is registered while that gate
  flag is on, else while `builtin.flag` is on. Two entries may share a name
  only when their `mcp.profiles` have no profile in common, so each profile
  gets one entry under that name; SQL uses this to register `sql` at
  `sql-mcp-ro` on `api-server` and at `sql-mcp-rw` elsewhere. Each entry needs
  its own service: two entries may not name the same service key, because the
  bootstrap drops stale registrations by URL.
  `service` is one service key; the `{ro, rw}` map and `env.access` were
  removed in 0.3.15 (use `mcp.instances` with `{access}` in its `url`). On every profile in `profiles`
  the bootstrap registers the entry and removes any other entry at the same
  URL; on every other profile it removes entries at that URL.
- `mcp.pin`: the tools Hermes keeps in the prompt instead of behind
  `tool_search`. Left out, it is every name in `tools` except `*`, so a
  manifest lists `pin` only to pin fewer. `[]` pins nothing.
- `*` in `tools`: every tool the server lists, for an entry with `instances`
  only and only as the whole string (`script__*` is refused). `writeTools`
  must hold `*` too, so a read level never gets it, and `pin` may not.
- `writeTools`: an entry with `instances`, or with a profile at `ro`, keeps at
  least one tool outside it, because an empty read list leaves Hermes
  unfiltered.
- `mcp.auth` was removed in 0.3.21. The validator refuses it with "mcp.auth
  was removed in 0.3.21; use mcp.instances.auth".
- `mcp.keywords`: a map from a tool-name glob (`*`, `projects_*`) to a list of
  lowercase words. On an entry with `instances` it applies to every server
  whose name is the prefix plus a valid slug. The bootstrap writes
  it to `mcp_servers.<name>.search_keywords`, and `tool_search` adds the words
  to each matching tool's search text (`patch-tool-search-keywords.py`), so a
  query naming the product or a word people use for it finds tools whose
  descriptions don't say it. Each glob must match one of `tools`. Vikunja uses
  it, on its `todos-{slug}` instances.
- `mcp.instances`: an `mcp` entry that registers one
  server per instance in the add-on's store, instead of one fixed server. It
  has no `service`, `path` or `name`. Its fields, besides the usual
  `transport`, `timeout`, `env`, `tools`, `pin`,
  `writeTools` and `profiles`:
  - `name`: a prefix, then `{slug}` once, such as `crm-{slug}`. The prefix may
    not be a core server name or prefix. The bootstrap drops every entry under
    the prefix that has no instance, so no add-on's fixed `mcp.name` may start
    with another add-on's instance prefix, and two instance prefixes may not
    start with one another.
  - `url`: a template. `{setting:<name>}` names a `url` or `string` instance
    setting, `{access}` becomes `ro` or `rw` (the profile's level, below) and
    `{slug}` the instance's slug. It needs `{slug}` or a setting, so each
    instance has its own URL: `{setting:url}/mcp` (Twenty),
    `http://actual-mcp-{access}:3000/{slug}/mcp` (Actual).
  - A profile's level is `ro` or `rw`: the instance's `bind` when it has one
    (below), else `mcp.profiles`. A profile it leaves out gets no entry.
  - `access` (optional): `{setting:<name>}` naming a `choice` instance setting
    whose `options` are only `read` and `write`. `read` caps the level at `ro`.
  - `auth` (optional): `{header, scheme, secret: {ro, rw}}`. `secret` names two
    `secret` instance settings, and the level picks one. The bootstrap writes
    that key into the profile's `.env` as `<NAME>_KEY`, with `-` turned into
    `_` and the name uppercased (`CRM_SALES_EU_KEY`), and the header carries
    `<scheme> ${<NAME>_KEY}`. A profile whose key is missing gets no entry.
    Without `auth` the entry takes no key, and the bootstrap writes
    `tools.include`: `tools` less `writeTools` at `ro`.
  - `headers` (optional, not with `auth`): a map from header name to a
    template. `{setting:<name>}` names a `url`, `string` or `choice` instance
    setting and is filled verbatim. A header whose whole template is
    `{setting:<name>}` for an `optional` setting is left out when that
    setting is empty, and the instance still registers; `{secret:<name>}`, at most once across all
    headers, names a stored `secret` instance setting (not `transient`). The
    bootstrap writes that secret into the profile's `.env` as
    `<NAME>_<SETTING>` (`caldav-work-cal` and `password` give
    `CALDAV_WORK_CAL_PASSWORD`) and the header carries `${<NAME>_<SETTING>}`.
    It replaces the entry's headers and writes `tools.include` as without
    `auth`. An instance whose secret file is missing, or whose header would be
    empty or hold a control character, gets no entry. When a header names a
    setting, `url` may be the same for every instance; `mcp-urls` then lists
    it. CalDAV uses it: one `caldav-mcp` URL, the account in `X-Caldav-*`
    headers.
  - `gate` (optional): `{setting, flag}`. An instance whose bool `setting` is
    true registers only while `flag` (`builtin.flag` or a gate) is on.
  With `auth` the bootstrap writes no `tools.include`, and `tools` only bounds
  what `pin` and `writeTools` may name; the key's role is the boundary. Of
  `env` it reads `timeout`; `env.url` is ignored.
  The entry needs a top-level `instances` block that declares the settings it
  names. Removing an instance drops its entries and keys on the next
  bootstrap. Twenty, Actual, CalDAV and Vikunja use it.
- `permissions.cron` and `permissions.sends` are `false` when left out, so
  manifests write them only when they aren't. `addon.sh list --json` shows
  both either way.
- `instances.check`: what to try on an instance's values besides listing the
  server's tools. It is `{"tool": <name>, "arguments": {...}}` (`arguments`
  optional), a tool in `mcp.tools` and not in `writeTools`, or
  `{"script": "check.py"}`, the file `addons/<id>/check.py`. It needs an `mcp`
  entry with `instances` and is refused beside `instances.connect`, whose hook
  replaces the check. `addon.sh connect` and `addon.sh check` run it (see
  [Checking a connection](../docs/extending.md#checking-a-connection)). A
  `check.py` defines `check(server, values)`; `scripts/lib/addon_probe.py` says
  what `server` offers and what the function returns.
- `bind`, per instance: an instance file may hold `bind`, a map from profile to
  `ro` or `rw` that replaces `mcp.profiles` for that instance. It is the
  stack's, not a setting: no schema may declare it, and `addon.sh connect` and
  `configure --instance` take it in the JSON on stdin beside the values. A
  profile it names must be in the entry's `mcp.profiles`; it may raise `ro` to
  `rw`, except on `api-server`, which may only be `ro`, and an add-on that
  reads personal data may not name `api-server` at all. `{}` gives the
  instance to no profile. `addon.sh list --json` shows each instance's
  `bind`.
  `trust` and `endpoint` are reserved the same way for shared instances (CR
  0044), so no schema may declare a setting with either name.
- `share`: whether a provider may share one instance with a Circle through
  Boundary's gateway (CR 0044). An add-on without it can't be shared.
  `{"levels", "forward", "memberKeys", "handout"}`:
  - `levels` maps `read` (required) and optionally `write` to a key of
    `mcp.instances.auth.secret`, the credential the gateway puts on a request
    at that level. An add-on needs an mcp entry with `instances.auth` to
    declare `share`.
  - `forward` is what the gateway may pass on: `methods` (must include
    `POST`; `GET` and `DELETE` are allowed for servers that keep sessions),
    `path` (empty, or a path from `/` under the instance's MCP endpoint, with
    no `..` segment), `query` (the parameter names kept) and
    `headers.request` and `headers.response` (header names passed each way).
  - `memberKeys`, optional: `create` and `revoke` (both required) and `list`,
    each the argv of a `scripts/<name>.sh` that Boundary runs directly to
    manage one person's credential. They are not hooks, so a token never goes
    through the hook pipeline.
  - `handout`, optional, default `false`: whether a member may hold a
    credential `memberKeys` created.

  `addon.sh list --json` includes the block for an add-on that has one. Twenty
  shares `read` and `write`, forwarding `POST` with `mode` kept. Vikunja shares
  `read` and `write` too, forwarding `POST` only, with `memberKeys` run through
  `scripts/todo.sh key`.
- `services.<name>.when`: `{"gate": FLAG}`, so the service starts only while
  that gate flag is on. `mounts` maps `secrets`, `config` and `instances` to
  `ro` or `rw`; they mount the directories `data/addons/<short-id>/secrets`,
  `config` (which holds `settings.env`) and `instances` at
  `/run/addon/secrets`, `/run/addon/config` and `/run/addon/instances`. The
  compose service must declare exactly those mounts, with sources written as
  `${ASSISTANT_DATA_ROOT:-./data}/addons/<short-id>/<name>`;
  `scripts/test-addon-manifests.py` checks this, `validate` does not. A
  service that mounts `secrets` may not be an `mcp` service.
  A service that another compose service depends on with
  `condition: service_completed_successfully` (written out in that service's
  `depends_on`, not through a YAML merge key) runs to completion:
  `addon.sh enable` runs it with `up --exit-code-from` before the other
  services. The manifest doesn't mark it.
- `settings`: each setting has a `type` (`string`, `int`, `bool`, `choice`,
  `port`, `secret`, `url`, `path`, `list`, `date`), an optional `default`,
  `label` and `optional`, and on an `int` setting `min`, an integer the
  `default` may not be below. `addon.sh configure` does not check values
  against `min`; it is there for a settings form. A setting with neither `default` nor
  `optional: true` is required, and `addon.sh enable` refuses while one has no
  value. A `secret` setting may not have a `default`. A `bool` setting may
  name a `flag`, which must be a gate flag, not `builtin.flag`. A setting
  name starts with a letter and holds only letters, digits, `-` and `_`;
  `addon.sh configure` takes no other name. Two names that
  differ only by case, `-` or `_` are refused, because they share one
  `settings.env` key.
- `instances`: `{name, settings}`, a settings schema stored once per instance
  slug. `flag` is not allowed inside it, and the name and default rules above
  apply. `addon.sh enable` also needs at least one instance, and reports
  `instances:<name>` in `missing` until there is one, unless
  `instances.optional` is `true`. A `secret` instance setting
  may set `transient: true`: `addon.sh connect` passes the value to the
  `instances.connect` hook and never stores it. It needs that hook.
  `instances.connect` and `instances.disconnect` are hooks (below), and
  `instances.errors` lists the error names those hooks may report besides
  the shared ones.
  Twenty sets `optional`, so it can be enabled before any workspace is connected.
- `commands`: `{<name>: {service, instance, argv}}`. `addon.sh run` runs
  `argv` in the named service, and appends `--account <slug>` when `instance`
  is true. An add-on that reads personal data may not run a command in an MCP
  service.
- `hooks`: `prepare` and `init`, each `{"script": [argv]}` (`scripts/<name>.sh`
  plus arguments, run on the host) or `{"command": <name>}` (an entry of
  `commands` with `instance: false`). `prepare` must be a script. `addon.sh
  enable` runs `prepare` every time, before it sets the flag or starts
  anything, so it must be safe to re-run; it runs `init` once, after the
  services start. `connect` and `disconnect` come from `instances`.
  A host script sources `scripts/lib/json-lines.sh` and follows the protocol in
  [docs/extending.md#json-lines](../docs/extending.md#json-lines).
- `data`: `{"paths": [{"env", "default"}], "volumes": [<compose volume>],
  "schemas": [<schema>]}`. `addon.sh remove --delete-data` deletes them. A
  path's `default` is `./data/...` and must be a bind-mount source in
  `docker-compose.yml` or an add-on's `compose.yml`, or its parent. A schema is one in the shared Postgres,
  dropped with its `svc_<schema>` role by `scripts/db.sh service-remove`; it
  needs `uses: ["postgres"]`, and no two add-ons may declare the same one.
- `web`: `{"service", "path"}`, the page a person opens. `service` is a key
  of `services` that has a `port`. `addon.sh list --json` resolves it to
  `web.url`, `http://localhost:<host port><path>`, from the port compose
  publishes for that container port. Vikunja, Twenty, Actual and n8n set it.
- `backup`: `{"secrets": [<env name>], "recommended": [<env name>]}`, listed
  by `addon.sh list --json` for callers that offer a backup.
- `generate`: `[{"env", "encoding", "bytes"}]`, secrets `addon.sh enable`
  writes to `.env` at step `flags`. `encoding` is `hex` or `base64` and
  `bytes` 16 to 64, read from `/dev/urandom`. An entry is written only when
  its value is empty or a `change-me` placeholder and its `<env>_FILE` is
  unset, so a set value is never replaced; a failed enable keeps what it
  wrote. Twenty and Vikunja use it for stacks whose `.env` predates their
  `setup.sh` lines.
- `host`: a part that runs on the host instead of in Docker, with
  `platform`, `install`, `uninstall`, `grants`, `grantTarget` and `check`.
  `addon.sh list --json` reports `platform` (`any` when there is no `host`);
  nothing installs the host part.
  `email-local` uses it for the Mail.app helper apps and `messages` for the
  Messages reader app.

`scripts/addon.sh` reads these; see [docs/extending.md](../docs/extending.md#add-ons-scriptsaddonsh).

`sync-profiles.sh` runs on a first install without host python3 and reads the
`builtin` block with `sed`, so manifests must stay in canonical layout:
`json.dumps(manifest, indent=2, ensure_ascii=False)` plus a newline. Check a
change with:

```bash
python3 scripts/test-addon-manifests.py
```

It validates every manifest, including the personal-data rules (an add-on
that reads mail or messages may not run in cron or register on `api-server`,
and may send only as a `gateway` add-on with no `mcp` entry), and checks each
one against the compose files and `sync-profiles.sh`.
`sh scripts/test-addon-gateway.sh` runs `addon.sh enable` and `disable` on
Signal and Buzz with stub docker and synthetic values.

The bootstraps fence add-on MCP servers out of cron jobs with the same
`platform_toolsets.cron` list that keeps mail and messages out (see
[docs/email.md](../docs/email.md)). `permissions.cron` decides what stays in
cron: `true` keeps every entry, `mcp.instances` entries included; `"ro"`
keeps `mcp.instances` entries at the level of the profile the job runs on,
and fences each instance's `rw` URL when the `url` has `{access}` (Actual),
so a job never gets write tools; `false` or a missing field fences them
all. Twenty sets
`true`, so a cron job on the default profile gets a write workspace's
read/write key. A manifest that fails validation is still fenced by its
`mcp.name` and by the name of each stored instance.
`permissions.cronClientAllow: true` (CalDAV) lets a client mark its own entry
at the add-on's address `cron_fence: allowed`, so cron jobs get it; it needs
`cron` false and is refused on an add-on that sends or reads mail, messages or
credentials (see
[docs/extending.md](../docs/extending.md#servers-you-add-and-cron-jobs)). If
`addon_manifest.py` can't be loaded, the list written on the last run is
kept. `sh scripts/test-addon-cron-fence.sh` runs the fence in the Hermes
image.

## Compose files

An add-on's services, the networks only they join, and their volumes and
secrets go in `addons/<id>/compose.yml`. `docker-compose.yml` includes it
with `project_directory: .`, so relative paths in it resolve against the repo
root. Write the include entry as `  - path: ./addons/<id>/compose.yml` in id
order; `test-addon-manifests.py` checks the list against the folders, and
`compose_files` in `scripts/lib/compose_text.py` reads the same set.

What Hermes needs of an add-on stays in `docker-compose.yml`: the
bootstraps' env pass-through and store mounts, the networks `hermes` joins,
and `hermes`' `depends_on`. Compose before v5 refuses a service defined both
in an included file and in `docker-compose.yml`, so each service lives in one
file; change another file's service from an override file (`-f`). YAML
anchors don't reach across files, so shared policy comes from
`compose/base.yml` with `extends: {file: ./compose/base.yml, service:
hardened}` (or `mcp-sidecar`). `sql/` has no compose file: its sidecars use
the core Postgres in `docker-compose.yml`. Buzz runs no containers.
