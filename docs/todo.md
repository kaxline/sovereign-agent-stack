# Todo lists (Vikunja)

Opt-in todo lists for you and Hermes. [Vikunja](https://vikunja.io) gives you
a web app (lists, kanban, Gantt, mobile apps, CalDAV) and serves its own MCP
endpoint, so Hermes reads and edits the same tasks you see. Its data lives in
the [shared Postgres](database.md) in a schema of its own.

Run the bundled Vikunja (the **`todo`** compose profile,
`./scripts/setup.sh --todo`), connect a Vikunja you already have, or both.
The bundled one starts the shared Postgres too, and does not need `--db`.
Every Vikunja is an instance of the add-on and becomes one MCP server in
Hermes, named `todos-<name>`. The bundled one is the instance `main`, so its
server is `todos-main`.

## Quick path

```bash
./scripts/setup.sh --todo
make up
make todo-init        # account with a generated password + Hermes' two tokens
make hermes-reload
make doctor
make todo-open        # the web app, already signed in
```

Or, without `make` (the route Boundary takes), one command does the setup,
the account, the tokens and the Hermes reload:

```bash
./scripts/addon.sh enable vikunja
```

There is no password to choose or remember. `make todo-open` opens
**[http://localhost:3456/login-local](http://localhost:3456/login-local)**,
which signs the browser in and keeps it signed in; bookmark it. In WebUI:
*Add "renew passport" to my todo list, due Friday.* Then in a new chat:
*What's on my todo list?*

## How it works

| Piece | Role |
|---|---|
| `vikunja` | [Vikunja](https://github.com/go-vikunja/vikunja) 2.8 (AGPL-3.0). No host port. MCP at `http://vikunja:3456/api/v2/mcp`, Streamable HTTP with a bearer token |
| `vikunja-proxy` | nginx in front of Vikunja on `127.0.0.1:${VIKUNJA_PORT}` (default 3456). Passes everything through and adds `/login-local` (`compose/vikunja-proxy/`). About 4 MiB of RAM, capped at half a CPU, well under a millisecond per request |
| Schema `vikunja` | Owned by role `svc_vikunja` in the shared database. `compose/postgres/services/vikunja.env` holds its login (gitignored, written by `setup.sh --todo`) |
| `VIKUNJA_FILES_DIR` | Task attachments, default `./data/vikunja/files` |
| `data/addons/vikunja/` | The add-on's store: `instances/<slug>.json`, `secrets/<slug>.token_ro`, `<slug>.token_rw` and, for `main`, `main.account_password` (mode 600), and `proxy/login-map.conf` for `vikunja-proxy`. `make todo-init` writes instance `main`; `addon.sh connect` writes the others |
| `make todo-init` | Creates the account (or adopts the only existing one) with a generated password, mints two API tokens, and stores all of it in instance `main` |
| `addons/vikunja/addon.json` | The add-on manifest. `addon.sh enable vikunja` runs `todo.sh prepare` (hook `prepare`), starts both containers and runs `todo.sh init` once (hook `init`) |
| Hermes bootstrap | Registers `mcp_servers.todos-<slug>` for each stored instance when `VIKUNJA_MCP_ENABLED=1`, through the manifest's `mcp.instances`. Tools show up as `mcp__todos_main__tasks_list` and so on |
| `living-todos` skill | Routes "add to my todo list" to Vikunja when its tools are present, and to the markdown file otherwise (`compose/hermes/skills/living-todos/`) |

### Two tokens, enforced by Vikunja

Each instance holds up to two API tokens, `token_ro` and `token_rw`. The
instance's `access` (`read` or `write`) decides which levels Hermes gets.

| Hermes profile | Used by | Token | Tools |
|---|---|---|---|
| `api-server` | unattended API / n8n / Boundary | `token_ro` | 14 on 2.9.1: list and read tasks, projects, labels, comments, assignees; list project views and kanban buckets, and a bucket's tasks via `find_action`. No `users_search` |
| default | dashboard, CLI | `token_rw` | 30 on 2.9.1: the above plus `users_search`, create, update, delete, and moving tasks between buckets; also create, rename and delete buckets via `find_action` |
| `browser` | Hermes WebUI | `token_rw` | same as default |

Vikunja filters the tool list by the token's scopes and refuses any call
outside them, including through its `find_action` / `do_action` meta-tools.
So the boundary sits in Vikunja, and Hermes needs no tool allowlist. The
read/write token gets the same scopes as the *Typed* preset on Vikunja's
Settings → MCP page (tasks, projects, labels, comments, assignees, user
search), plus kanban: reading project views, and reading and writing their
buckets (`buckets_*`, `task_bucket_update`). The read-only token gets the read
half of each. Neither can create, change or delete views. Neither has access
to account settings, webhooks, sharing, or teams.

Bootstrap writes each instance's token for that profile's level into the
profile's `.env` under `data/hermes/` as `<NAME>_KEY`, where `<NAME>` is the
server name in capitals with `-` as `_` (`TODOS_MAIN_KEY` for `todos-main`,
`TODOS_TEAM_KEY` for `todos-team`). `config.yaml` carries only the reference:

```yaml
mcp_servers:
  todos-main:
    url: http://vikunja:3456/api/v2/mcp
    headers:
      Authorization: Bearer ${TODOS_MAIN_KEY}
```

An instance whose token for a profile's level is missing gets no entry on
that profile, with the reason in the bootstrap log. `api-server` gets an entry
only when the instance has a read-only token. `make doctor` fails when
`api-server` holds an instance's read/write token.

Pinned (always visible) tools: `tasks_list`, `tasks_read`, `projects_list`,
plus `tasks_create`, `tasks_update` and `projects_create` on the read/write
profiles. The rest are found through tool search. The manifest's
`mcp.keywords` apply to every instance's server. They add "vikunja" to every
tool's search text, "list" to the project tools, and "add" and "new" to the
create tools, so a search for "add a label in vikunja" finds `labels_create`.

### Signing in without a password

Vikunja has no login-free mode, so the stack manages one account for you.
`make todo-init` gives it a random password and stores the account in instance
`main` (`data/addons/vikunja/`). It also writes the login body to
`data/addons/vikunja/proxy/login-map.conf`, which `vikunja-proxy` mounts
read-only. Without that file, or for an instance with no line in it,
`/login-local/session` answers 503.

1. `/login-local` is a small page on Vikunja's own origin. It first tries to
   renew from the browser's existing Vikunja refresh cookie, so a browser
   that signed in before reuses its session.
2. Otherwise it fetches `/login-local/session`. The proxy turns that into a
   login with the body from the map (the password never reaches the browser).
   `/login-local?instance=<slug>` picks the map line for that instance; today
   the map holds only the default line and `main`, so any other value gets the
   503. Vikunja answers with a session token and a refresh cookie that lasts
   `VIKUNJA_SESSION_TTL` (10 years).
3. The page stores the token where Vikunja's web app expects it and opens
   your lists.

What this means: **anything that can reach `127.0.0.1:3456` on this machine
is signed in as that account.** That is the point for a personal, local todo
list. The port is loopback-only, so other devices on your network cannot reach
it. The proxy also refuses `/login-local` when:

- the request is for a host name other than `localhost`, `127.0.0.1`, or
  `[::1]`, which blocks DNS-rebinding pages;
- a page on another site, or another localhost port, fetches the session
  endpoint (`Sec-Fetch-Site`). It also strips CORS headers, so no other page
  can read the response.

Vikunja's sign-up form stays off (`VIKUNJA_ENABLE_REGISTRATION=false`). An
account you made earlier by hand is adopted if it is the only one: `make
todo-init` replaces its password with a generated one, and the old password
stops working. With several accounts, set `VIKUNJA_USERNAME` in `.env` to pick
one before the first `make todo-init`; once instance `main` stores an account,
it uses that one. The normal sign-in form at `/login` still works; the password
is the file `data/addons/vikunja/secrets/main.account_password`.

### What users see

Users and the agent call it their **todo list**. The engine's name stays out
of the way:

- Hermes' tools are `mcp__todos_main__*` (and `mcp__todos_<name>__*` for other
  instances), and the `living-todos` skill tells the
  agent to say "your todo list", to call Vikunja's projects "lists" and its
  buckets "columns", and to name Vikunja only when the user asks what powers it.
- Commands and the profile are `todo`: `setup.sh --todo`, `make todo-init`,
  `make todo-open`.
- The web app keeps Vikunja's own name and logo. Rebranding it would mean
  modifying an AGPL program and presenting it as something it isn't (see
  [License](#license)), so the stack doesn't.

The `VIKUNJA_*` settings, the `vikunja` container, and its schema keep the
engine's name. They're internal, and naming them after the engine keeps them
clear for anyone debugging.

## Tokens

`make todo-init` is safe to re-run. It deletes the tokens it made before
(titles `assistant-hermes-rw` and `assistant-hermes-ro`), mints new ones, and
updates instance `main`. Run `make hermes-reload` afterwards.

- **Rotate:** `make todo-init`, then `make hermes-reload`.
- **Revoke:** delete the token under Settings → API Tokens in Vikunja.
  Hermes' calls then fail with 401 until you run `make todo-init` again.

Tokens expire in 2099. Vikunja requires an expiry date.

## Instances

`scripts/addon.sh instances vikunja --json` lists them. `main` is the bundled
server (`http://vikunja:3456`, `local: true`, both tokens, the managed
account). Any other instance is a Vikunja you reach by URL.

### Connect another Vikunja

Create an API token in that Vikunja (Settings → API Tokens) with the
permissions of the level it is for (see [Two tokens](#two-tokens-enforced-by-vikunja)).
Then connect it:

```bash
./scripts/addon.sh connect vikunja --instance team
```

In a terminal `connect` turns the add-on on if it is off and asks for the URL
and the two tokens (not echoed; Enter skips one). With both tokens it then asks
`Let the agent make changes? [y/N]`, and Enter means `read`. With only the
read-only token the access is `read`; with only the read/write token, answering
no stores nothing. A script passes one JSON object on stdin instead, and is
asked nothing:

```bash
./scripts/addon.sh connect vikunja --instance team < team.json
```

```json
{"url": "https://todos.example.com", "access": "write",
 "token_ro": "<read-only token>", "token_rw": "<read/write token>"}
```

Delete `team.json` afterwards; it holds the tokens.

The slug (`team`) names the server `todos-team` and its key `TODOS_TEAM_KEY`.
`access: "write"` needs `token_rw` and `access: "read"` needs `token_ro`; the
other token is optional. `url` is the Vikunja's address without
`/api/v2/mcp` (a trailing slash or that path is dropped). `--force` replaces a
stored instance, and `./scripts/addon.sh disconnect vikunja --instance team`
removes one, with its tokens.

`connect` checks each token with an MCP `initialize` at `<url>/api/v2/mcp`,
then lists the tools each token can call, and stores nothing unless every
check passes. It fails with one of these:

| Error | Meaning |
|---|---|
| `bad_slug` | The slug isn't a lowercase letter followed by at most 30 of a-z, 0-9 and - |
| `bad_input` | The URL isn't `http(s)` or holds a user name or password before the host; `access` isn't `read` or `write`; `local` isn't true or false; a token has whitespace or control characters; `account` or `account_password` was sent (`todo.sh init` sets those); or the slug `main` was sent without `local: true` |
| `local_mismatch` | `local: true` with a URL other than `http://vikunja:3456`, or that URL without `local: true` |
| `local_off` | `local: true` while `VIKUNJA_LOCAL_ENABLED=0` |
| `missing_token` | `access` needs a token that wasn't sent |
| `login_refused` | Vikunja answered 401 to a token |
| `no_mcp` | The URL answered 404 or 405 at `/api/v2/mcp` (Vikunja older than 2.7.0), or the tool list couldn't be read |
| `server_unreachable` | No answer, or an unexpected HTTP status |
| `certificate_untrusted` | The server's `https` certificate didn't verify; the message names the address and curl's reason |
| `timeout` | No answer within 20 seconds |
| `ro_can_write` | `token_ro` lists write tools; it needs read-only permissions |
| `rw_cant_write` | `token_rw` lists none of the write tools; it needs write permissions |

`addon.sh disconnect` for the bundled instance removes only the registration:
the account and its lists stay on the bundled Vikunja.

### Upgrading from 0.3.20 and earlier

Before 0.3.21 the account and tokens lived in `.env`
(`VIKUNJA_USERNAME`, `VIKUNJA_PASSWORD`, `VIKUNJA_MCP_TOKEN_RO` and
`VIKUNJA_MCP_TOKEN_RW`) and Hermes registered one server, `todos`, keyed by
`TODOS_KEY`. `./scripts/todo.sh migrate` moves the four variables into
instance `main`, writes the login map, and sets the new
`VIKUNJA_LOCAL_ENABLED` from `VIKUNJA_MCP_ENABLED`. It removes the variables
from `.env` only once `main` holds both tokens and the password, logs what it
moved without printing a value, and is safe to repeat. `make up`,
`make ensure-local` and `make hermes-reload` run it through `todo.sh ensure`
and `prepare` when `todo` is in `COMPOSE_PROFILES` (or
`VIKUNJA_LOCAL_ENABLED=1`), and `todo.sh init` runs it too. When it writes the
login map it reloads a running `vikunja-proxy`. Then run `make hermes-reload`:
the bootstrap registers `todos-main`, and removes the old `todos` entry, its
pinned tools and `TODOS_KEY` from each profile. It keeps them while no
`todos-<name>` server is registered for the profile, so a bare
`docker compose up` before migrate leaves Hermes' todo tools working. Clients that name `todos` or
`mcp__todos__*` tools need the new names (`todos-main`, `mcp__todos_main__*`).

A downstream compose override for the bootstrap services or `vikunja-proxy`
needs three additions that the compose files now carry (the bootstrap
services in `docker-compose.yml`, `vikunja-proxy` in `addons/vikunja/compose.yml`):

- the bootstrap services mount `${ASSISTANT_DATA_ROOT}/addons/vikunja`
  read-only at `/bootstrap/addon-data/vikunja`;
- the bootstrap services take `VIKUNJA_LOCAL_ENABLED` (default `0`; when it is
  unset, instance `main` isn't registered);
- `vikunja-proxy` mounts `${ASSISTANT_DATA_ROOT}/addons/vikunja/proxy`
  read-only at `/etc/nginx/vikunja`.

## Sharing and member keys

The manifest's `share` block lets a provider such as Boundary share an
instance with other people. `read` maps to `token_ro` and `write` to
`token_rw`. Only `POST` is forwarded: Vikunja 2.8.0's MCP endpoint keeps no
session, answers `GET` and `DELETE` with 405, and replies to `POST` as
`text/event-stream`.

`todo.sh key` manages one person's API token on a Vikunja, for Boundary:

```bash
./scripts/todo.sh key create --name NAME --access read|write [--slug S [--owner-stdin]] [--json]
./scripts/todo.sh key revoke --id ID [--slug S [--owner-stdin]] [--json]
./scripts/todo.sh key list --name NAME [--slug S [--owner-stdin]] [--json]
```

With `--json`, `todo.sh` follows the [host script rules](extending.md#json-lines):
stdout holds one `done` or `error` line, and progress goes to stderr.

```json
{"phase":"done","id":"12","token":"..."}
{"phase":"done"}
{"phase":"done","keys":[{"id":"12","name":"alice"}]}
```

`create` returns the first line, `revoke` the second and `list` the third.
Without `--json`, `create` prints the token alone, `list` prints `id name` per
token and `revoke` prints nothing. The token appears nowhere else.

`create` makes a token titled `member:<name>:ro` or `member:<name>:rw`, with
the permissions and expiry of Hermes' own token for that level. `NAME` is 1 to
64 letters, digits, `.`, `_` or `-`. `revoke` deletes by id and refuses any
token whose title doesn't start with `member:`, so Hermes' own tokens can't be
removed through it; an id that doesn't qualify is `not_found`. `list` returns
the tokens titled exactly `member:<name>:ro` or `member:<name>:rw`.

Without `--slug`, the command signs in to `main` with the stored account.
`--slug` names another local instance (same sign-in) or a remote one; a remote
Vikunja needs `--owner-stdin` and `{"username": "...", "password": "..."}` on
stdin, and without it the command fails with `bad_input`.

A failure is the `error` line from the shared rules, or without `--json` a
`[todo] ERROR:` line on stderr, with the exit code the rules give for the name.
`todo.sh` uses the shared names `bad_input`, `bad_slug`, `not_found`,
`login_refused`, `timeout`, `server_unreachable`, `certificate_untrusted`
(`key` and `connect`), `missing_settings` and `command_failed`, plus these add-on names:

- `local_off`: the instance is the bundled server and `VIKUNJA_LOCAL_ENABLED`
  is 0, Docker isn't running, or `vikunja-proxy` isn't up.
- `local_mismatch`, `missing_token`, `no_mcp`, `ro_can_write` and
  `rw_cant_write`: the `connect` hook's checks, under
  [Connect another Vikunja](#connect-another-vikunja).

`todo.sh init --json` reports the steps `migrate`, `account`, `tokens`,
`store` and `proxy`. `connect` reports `check-token-rw`, `check-token-ro`,
`check-tools-ro` and `check-tools-rw`, for the tokens that were sent.

## Your existing markdown list

Before Vikunja, the `living-todos` skill kept the list in
`data/projects/project-todo-list/README.md`. Once Hermes has the Vikunja
tools, it stops writing that file. Nothing moves on its own. To bring the
open items over, ask in WebUI: *Move my markdown todo list into Vikunja.* The
skill creates one task per open `- [ ]` item and leaves the file in place.

## Querying tasks with SQL

The `vikunja` schema is readable by `agent_ro` and `agent_rw` like any
integration schema, so with `--db` on Hermes can join tasks with other data
(`vikunja.tasks`, `vikunja.projects`). Writes go through the MCP tools, not
SQL. Vikunja owns its tables, and `agent_rw` cannot write them.

## Settings

| `.env` key | Default | Meaning |
|---|---|---|
| `VIKUNJA_PORT` | `3456` | Host port for the web UI (loopback only) |
| `VIKUNJA_PUBLIC_URL` | `http://localhost:${VIKUNJA_PORT}/` | Base URL Vikunja puts in links and on its MCP page |
| `VIKUNJA_SECRET` | generated | Signs login sessions. Empty means a new one each start, which logs everyone out |
| `VIKUNJA_ENABLE_REGISTRATION` | `false` | Allow sign-up from the web UI |
| `VIKUNJA_USERNAME` | empty | Picks the account `make todo-init` adopts when Vikunja has several. Instance `main` stores the account afterwards |
| `VIKUNJA_SESSION_TTL` | `315360000` (10 years) | How long a sign-in lasts (Vikunja's `service.jwtttllong`) |
| `VIKUNJA_FILES_DIR` | `./data/vikunja/files` | Attachments. Not moved by `ASSISTANT_DATA_ROOT` |
| `VIKUNJA_LOCAL_ENABLED` | `0` | `1` runs the bundled Vikunja and `vikunja-proxy` (profile `todo`). While `0`, Hermes gets no entry for a local instance. The add-on's `local` setting (default true) owns it once stored: change it with `scripts/addon.sh configure vikunja` and `enable vikunja`. `setup.sh --todo` sets it |
| `VIKUNJA_MCP_ENABLED` | `0` | `1` registers every stored instance on Hermes (profile `todo-mcp`, which starts nothing). `setup.sh --todo` sets it |
| `VIKUNJA_MCP_TIMEOUT` | `60` | Seconds Hermes waits for a call |
| `VIKUNJA_IMAGE` | `vikunja/vikunja:2.9.1` | MCP needs 2.7.0 or later |
| `VIKUNJA_PROXY_IMAGE` | `nginx:1.30.9-alpine` | The loopback proxy |

## Backup

Tasks are in the shared database, so `make db-backup` covers them.
Attachments are files under `VIKUNJA_FILES_DIR`; copy that directory too.

## Turning it off

Set `VIKUNJA_MCP_ENABLED=0`, then run `make ensure-local` (which removes the
`todo-mcp` profile) and `make hermes-reload`, or run `./scripts/addon.sh
disable vikunja`. The bootstrap drops each `todos-<slug>` entry and its key
from the profiles. The schema and its data stay in Postgres.

To run the bundled server no longer and keep Hermes connected to remote
instances, store the setting and enable the add-on again:

```bash
echo '{"local": false}' | ./scripts/addon.sh configure vikunja
```

```bash
./scripts/addon.sh enable vikunja
```

This sets `VIKUNJA_LOCAL_ENABLED=0`, removes the `todo` profile from
`COMPOSE_PROFILES`, stops both containers and reloads Hermes. While the flag is
0, Hermes gets no entry for `main`. Send `{"local": true}` the same way to turn
the server back on. For remote instances only, run the first command before the
first `enable`, which otherwise starts the bundled server.

`./scripts/addon.sh remove vikunja --delete-data`, while the add-on is off,
deletes the lists: it drops the `vikunja` schema and role
(`db.sh service-remove`), deletes `compose/postgres/services/vikunja.env`,
the files directory and `data/addons/vikunja`. The next `enable` starts with
an empty account; that `enable` runs `init` again, which stores a new account
and tokens in instance `main`.

## Troubleshooting

| Symptom | Check |
|---|---|
| `vikunja` restarts with `permission denied` on `/app/vikunja/files` | The files directory must belong to `HERMES_UID`:`HERMES_GID`. `./scripts/todo.sh prepare` creates it, and Docker creates it as root if it gets there first |
| `vikunja` logs `password authentication failed for user "svc_vikunja"` | `docker compose run --rm db-provision`, then `docker compose restart vikunja`. `make doctor` checks `services/vikunja.env` |
| Hermes reports a 401 from `todos-main` (or another `todos-<name>`) | The token was revoked or rotated. Run `make todo-init` again, then `make hermes-reload` |
| Hermes still writes the markdown file | `todos-main` is missing from `hermes mcp list` for that profile. Re-run the bootstrap for that profile and restart `hermes` |
| Logged out after every restart | `VIKUNJA_SECRET` is empty. Run `scripts/addon.sh enable vikunja` or `./scripts/setup.sh` |
| `/login-local` says automatic sign-in failed | `make todo-init` has not run. Run it; it recreates `vikunja-proxy`, which reads the login map only when nginx starts |
| `/login-local` returns 403 | Open it as `localhost` or `127.0.0.1`, not another host name |

## Building another UI on it

Vikunja has no switch to turn off its web app, but you don't need one. The
web app is a client of the same REST API, which any other UI can use:

- OpenAPI: `http://localhost:3456/api/v2/openapi.json`, browsable at
  `/api/v2/docs` (v1: `/api/v1/docs.json`)
- Auth: a scoped API token (Settings → API Tokens, or `PUT /api/v1/tokens`
  as `scripts/todo.sh` does), sent as `Authorization: Bearer <token>`
- Live updates: the `/api/v2/ws` WebSocket
- CORS allows `localhost` and `127.0.0.1` on any port by default. Any other
  origin (a desktop app's custom scheme, say) has to be listed in Vikunja's
  `cors.origins`, which this stack does not set yet
- CalDAV tasks (VTODO) at `/dav/` for clients that speak it

## License

Vikunja is licensed [AGPL-3.0-or-later](https://github.com/go-vikunja/vikunja/blob/main/LICENSE).
This stack runs the unmodified upstream image (`VIKUNJA_IMAGE`, default
`vikunja/vikunja:2.9.1`), which Docker pulls from Docker Hub. Its source is the
matching tag at <https://github.com/go-vikunja/vikunja>. The repo's own files
for this profile are MIT, like the rest of the repo, because they are separate
programs that only use Vikunja's HTTP API:
`compose/vikunja-proxy/`, `scripts/todo.sh`, and the bootstrap, skill, and
doctor changes.

Two rules keep it that way (see [CONTRIBUTING.md](../CONTRIBUTING.md#third-party-code)):

- **Don't patch Vikunja.** No overlay files mounted into the `vikunja`
  container, no rebuilt image. A modified Vikunja that people use over a
  network must offer its source under AGPL §13, and the patch files would be
  AGPL rather than MIT. Change behaviour from outside, through the API or the
  proxy.
- **Don't copy Vikunja source** (Go or frontend code) into this repo. Using its
  API, endpoint names, and documented settings is fine.

Anyone who ships the Vikunja image or binary themselves (an installer that
bundles it, or a mirrored registry) is distributing AGPL software. They must
include its license and point to the matching source. Pulling it from upstream
at run time, as this stack does, needs neither. The AGPL covers Vikunja only,
not a separate app that uses its API.

The Vikunja name and logo belong to the Vikunja project. Refer to it by name;
don't present it as part of this stack.
