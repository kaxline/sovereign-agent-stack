# Extending the stack downstream

How another app can run this stack under its own names, ports and data paths,
and which parts of the compose files it can rely on across upgrades.

Pin a release tag, not a branch. [CHANGELOG.md](../CHANGELOG.md) lists each
release's new services, required `.env` keys and new host requirements.
[contracts/](contracts/README.md) describes each category the stack is built
from (models, tools, agent, credentials, secrets, storage, search) as an
interface and its current implementation.

## Host tools

`scripts/setup.sh`, `scripts/crm.sh init` and `scripts/todo.sh init` need
bash, the tools macOS and Linux ship in `/bin` and `/usr/bin` (`grep`, `sed`,
`awk`, `curl`, `od`, `base64`, `ssh-keygen`), and the container engine. They need
no `python3`, `node` or `make` on the host: their Python runs in the pinned
Hermes image, which is pulled anyway, so the first such step may spend a few
minutes pulling. Run the scripts with `bash` directly, as the `make` targets do.

The stack needs Docker Compose v2.20 or later, for `include:` and
`depends_on: required:`. It was tested on v2.38.2 and later. `make doctor`
and `scripts/setup.sh` fail below v2.20 and warn below v2.38.2. With Docker,
they also fail when the Docker Engine is older than 25, which refuses the
`start_interval` of the stack's health checks. Podman isn't checked.

Each container runs as the calling user, with the repo mounted at its own host
path. `STACK_PYTHON=host` runs the host's `python3` instead, for development,
tests and clients that run the scripts on the host. When that `python3`'s
OpenSSL has no CA file and no non-empty CA folder, and neither `SSL_CERT_FILE`
nor `SSL_CERT_DIR` is set, the run gets `SSL_CERT_FILE` set to the system
bundle (`/etc/ssl/cert.pem` on macOS; on Linux the first of
`/etc/ssl/certs/ca-certificates.crt`, `/etc/pki/tls/certs/ca-bundle.crt` and
`/etc/ssl/cert.pem` that exists). The python.org build for macOS is one such
`python3` until its **Install Certificates** command has run.
`scripts/test-no-host-python.sh`
checks the first-run scripts for host `python3` and `node` calls, and runs the
container path with them removed from `PATH`.

`make doctor` and `scripts/project-index-refresh.sh` (which `scripts/up.sh`
runs before each start) use the host's `python3` when it works, since the
project-index checks walk source trees and are slow through bind mounts, and
otherwise run in the pinned image. Other scripts still use the host's `python3`: `coding-root.sh` and
`context-root.sh`, the mail and Messages tools, Buzz agent management, and
the eval and corpus scripts.

## Run a second copy

Docker container names and image tags are global. Set these in the copy's
`.env`. Both `docker compose` and every setup script read them from there:

| Key | Default | Effect |
|---|---|---|
| `COMPOSE_PROJECT_NAME` | repo folder name | Network, volume and default container names |
| `CONTAINER_PREFIX` | empty | Prepended to every `container_name` (`boundary-` → `boundary-hermes`) |
| `IMAGE_PREFIX` | `assistant` | Built images become `${IMAGE_PREFIX}-<service>:local` |
| `*_PORT`, `*_HOST_PORT` | see `.env.example` | Every published host port is a variable |

Put the project name in `.env` (or export it), not only on the command line.
`docker compose -p <name>` is not seen by `scripts/setup.sh`, the `sync-*`
scripts or `make`. They run plain `docker compose`, which falls back to the
folder name. For the same reason, list extra compose files in `COMPOSE_FILE`
rather than with `-f`:

```bash
COMPOSE_PROJECT_NAME=boundary-assistant
COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml:/path/to/boundary.yml
CONTAINER_PREFIX=boundary-
IMAGE_PREFIX=boundary-assistant
```

Services reach each other by service name (`http://llm-proxy:4000`,
`hermes-worker` over SSH), so renamed containers need no other changes.

`scripts/setup.sh` is safe to re-run over an existing `.env` and `data/`. It
keeps existing values, generates any secret that is missing or still a
placeholder, and leaves `data/` in place. It does not copy other new keys from
`.env.example` into an existing `.env`. The changelog lists any new key a
release requires.

## Compose files

`docker-compose.yml` holds the core services, Hermes and its bootstraps,
`client-gateway`, `web-browser` and the networks `hermes` joins. Each
built-in add-on's services, the networks only they join, and their volumes
and secrets are in `addons/<id>/compose.yml`, which `docker-compose.yml`
includes with `project_directory: .`, so `-f docker-compose.yml` loads the
whole stack and relative paths resolve against the repo root. An overlay
file merges onto a service in any of them. Don't define a service of the
stack again in a file you include: Compose before v5 refuses a service
defined in both an included file and the main file. Code that reads the
compose text to find a service, volume or image pin must read every file
in the include list. The rule for adding an add-on's services is in
[addons/README.md](../addons/README.md#compose-files).

## Add or change mounts

Compose merges `volumes` lists from overlay files by **container path**. A
downstream overlay should list only its own mounts:

- To add a mount, use a new container path.
- To move a data directory, reuse the same container path with a different
  host path. Your entry replaces the upstream one.
- Do not use `!override` or `!reset` on a `volumes` list. Doing so drops every
  mount upstream adds later, including the patch files under `/bootstrap/` and
  `/etc/cont-init.d/`, and Hermes starts without them.

These container paths are stable. They change only with a note in the changelog:

| Service | Container path | Holds |
|---|---|---|
| `hermes` | `/opt/data` | Hermes home: config, profiles, sessions, `.env` |
| `hermes`, `hermes-webui` | `/opt/projects` | Project library (read-only on `hermes` under ssh) |
| `hermes-worker`, `hermes-webui` | `/opt/projects`, `/opt/voice`, `/opt/memory` | Projects, voice samples, curated memory |
| `hermes`, `hermes-worker` | `/opt/skills` | Bundled skills (read-only) |
| `hermes` | `/opt/uv-cache` | Shared uv cache (`UV_CACHE_DIR`), named volume `hermes_uv_cache`; `HERMES_UV_CACHE_DIR` swaps in a host path |
| `lightrag` | `/app/data/inputs`, `/app/data/rag_storage` | Corpus inputs and index |

Most data paths also follow `ASSISTANT_DATA_ROOT` ([data-dir.md](data-dir.md)),
which is usually simpler than overriding mounts.

### Extra worker mounts

With `HERMES_TERMINAL_BACKEND=ssh` (the default), shell and file tools run on
`hermes-worker`, so project folders and coding roots go there. Hermes itself
gets read-only views. Two ways to add them:

- `CODING_EXTRA_ROOTS` / `CONTEXT_EXTRA_ROOTS` in `.env`, then
  `make ensure-local`. `sync-terminal-backend.sh` writes the binds into
  `docker-compose.override.yml` on whichever service is active.
- Your own overlay, mounting each host path at the **same path** on
  `hermes-worker` (read-write) and, if Hermes needs to list it, on `hermes`
  (`:ro`). Same-path mounts keep paths in `INDEX.md` and tool output valid on
  both sides.

### Nested binds under `/opt/projects`

Under ssh, `hermes` mounts `/opt/projects` read-only. Docker cannot create a
mount point inside a read-only mount, so binding a host folder at
`/opt/projects/<slug>` fails unless `<projects dir>/<slug>` already exists on
the host. Create it first:

```bash
mkdir -p "${ASSISTANT_DATA_ROOT:-./data}/projects/<slug>"
```

`make doctor` fails on a nested bind whose host folder is missing. A context
root (`make context-root-add`) avoids the nested bind entirely and is the
better fit for a folder that lives elsewhere on disk.

If the same folder is also mounted at its host path as a coding root, list
the pair in `CODING_PATH_ALIASES` so Hermes can delegate coding work in that
project without guessing the host path. See
[OpenCode](opencode.md#project-folder-aliases).

### App-managed roots

An app that adds coding or context roots from its own UI should set these in
its `.env`, so Hermes does not tell users to run `make` targets they cannot
run:

| Key | Effect when `1` |
|---|---|
| `CODING_ROOTS_APP_MANAGED` | The `needs_access` hint from `coding_start_task` says the app will ask the user to grant access to the path. Hermes names the folder and ends the turn. |
| `CONTEXT_ROOTS_APP_MANAGED` | The Hermes system prompt says the app will ask when a context root is missing, instead of naming `make context-root-add`. |

Both are empty by default, and a developer stack keeps the `make` text. The
`needs_access` result still carries `path` and `roots` for the app to build
its prompt from. Recreate `opencode-mcp` and `hermes` after changing them.

## Model keys

`llm-proxy` holds the real upstream keys. Clients send the placeholder
`local-llm`. A key can reach the proxy three ways:

- `*_API_KEY` in `.env`. This is the default. The key is in the container's
  environment and shows up in `docker inspect`.
- A key file (`LLM_BINDING_API_KEY_FILE` and the `LIGHTRAG_LLM_BINDING_` and
  `EMBEDDING_BINDING_` versions) set to a container path such as
  `/run/secrets/llm_key`. The file wins over the matching `*_API_KEY`. After
  rewriting it, send `docker compose kill -s HUP llm-proxy` or
  `POST /admin/reload`. The key is never in `.env` or `docker inspect`, and
  it survives a proxy restart.
- The admin API (below). The key lives only in the proxy's memory.

LightRAG, GPT Researcher, OpenCode and Hermes all call the proxy, so they pick
up a new upstream on their next request.

### Admin API

The admin listener is published on `127.0.0.1:${LLM_PROXY_ADMIN_PORT}` only.
Every request needs `Authorization: Bearer $LLM_PROXY_ADMIN_TOKEN`.

| Request | Effect |
|---|---|
| `GET /admin/upstreams` | Current table, without keys |
| `POST /admin/upstreams` | Replace the fields you send, in memory only |
| `POST /admin/reload` | Re-read key files and the fallbacks file; returns `{"reloaded": [...], "upstreams": {...}}` |

The routes are `chat` (`/v1`), `lightrag` (`/lightrag/v1`) and `embed`
(`/embed/v1`). A POST body names any of them, each with `url`, `api_key` or
both. A field you leave out keeps its value, and a route you leave out is not
touched:

```json
{"chat": {"url": "https://openrouter.ai/api/v1", "api_key": "sk-..."},
 "lightrag": {"url": "https://openrouter.ai/api/v1", "api_key": "sk-..."}}
```

Both upstream requests return the table:

```json
{"chat": {"url": "https://openrouter.ai/api/v1", "api_key_set": true, "pushed": true, "fallbacks": []},
 "lightrag": {"url": "https://openrouter.ai/api/v1", "api_key_set": true, "pushed": true, "fallbacks": []},
 "embed": {"url": "http://host.docker.internal:1234/v1", "api_key_set": false, "pushed": false},
 "proxy": {"boot_id": "9f2c...", "started_at": 1791331200}}
```

- `pushed` is true once an admin POST has named the route since the proxy
  started, even with an empty key.
- `boot_id` changes every time the proxy process starts. When it differs from
  the one your last push returned, the proxy restarted and lost what you
  pushed. Use it to decide when to push again. `api_key_set` cannot tell you,
  because a local server legitimately has no key.
- An empty `api_key` means the upstream needs none. The proxy then sends no
  `Authorization` header at all.
- A `lightrag` route with an empty `url` uses the `chat` route, fallbacks
  included.

These paths, route names and fields are a stable interface. New fields may be
added. Removing or renaming one, or changing what it means, gets a changelog
entry under a new release before it ships.

### Fallback upstreams

The `chat` and `lightrag` routes can each carry an ordered list of fallbacks,
tried after the primary. The proxy moves to the next one when an upstream
refuses the connection, cannot be reached within `LLM_CONNECT_TIMEOUT`
(default 10s), or answers 429, 500, 502, 503 or 504. When the last one fails
too, the client gets that failure: its status, or a 502 if it was unreachable.
`LLM_CONNECT_TIMEOUT` applies only to an upstream with another after it. The
last one, like a route with no fallbacks, can take up to `LLM_TIMEOUT` to
connect.

The proxy does not move on when an upstream accepts the connection and then
sends no headers within `LLM_TIMEOUT`. That wait covers prompt prefill, so it
runs out on a slow model as often as on a broken one. Once the response has
started, nothing is retried, and a failure drops the stream as before.

Each entry has `url`, and optionally `api_key` and `model`. An empty or
missing key means the upstream needs none. With `model` set, the request's
`model` is replaced for that upstream. Without it the client's model name is
sent as is, which a different provider will usually reject with a 4xx, and a
4xx is not retried. `embed` has no fallbacks: vectors from another embedding
model would land in the same LightRAG index and break retrieval.

Set them with the admin API or a file. In a POST, `fallbacks` replaces the
route's whole list, `[]` clears it, and leaving it out keeps it. A bad list
gets a 400 and changes nothing. `GET` shows each entry's `url`, `model` and
`api_key_set`, never the key.

```json
{"chat": {"fallbacks": [{"url": "https://openrouter.ai/api/v1", "api_key": "sk-...",
                         "model": "qwen/qwen3-32b"}]}}
```

`LLM_PROXY_FALLBACKS_FILE` names a container path to a JSON file of the same
lists, `{"chat": [...], "lightrag": [...]}`. Mount it the way you would a key
file. It is read at start, and again on SIGHUP and `POST /admin/reload`; a
route the file leaves out then has no fallbacks. An unreadable or invalid
file is logged and leaves the current lists in place (at start, none).
Reloading the file is not a push, so it does not release a route waiting
under `LLM_PROXY_AWAIT_PUSH`.

Every proxied response carries `X-LLM-Proxy-Upstream: <route>;<index>`, where
index 0 is the primary and 1 the first fallback. When the upstream sends that
header itself, its value is forwarded instead. The proxy log shows the same on
each request line (`POST /v1/chat/completions 200 upstream=chat;1`) and logs
each attempt it moved past, with the upstream's host and the reason.

A cloud fallback behind a local model sends prompts and context to that
provider whenever the local server is down.

### Per-model request defaults

`LLM_PROXY_MODEL_DEFAULTS_FILE` names a JSON file of request fields per model
id, which the proxy adds to generation requests that leave them unset. Compose
points it at `model-defaults/local.json`; an empty value turns it off.
`GET /admin/model-defaults` shows what is loaded, and SIGHUP and
`POST /admin/reload` re-read it. See [Model defaults](model-defaults.md).

### Start without a key

A downstream app can keep every key out of `.env` and push it at runtime.
This is supported:

- Leave `LLM_BINDING_API_KEY=` and `LIGHTRAG_LLM_BINDING_API_KEY=` blank and
  set no `*_FILE`. The proxy starts with no key.
- `/health` returns 200 whether or not any route has a key, so a compose
  `depends_on: service_healthy` gate still opens.
- Push the upstream with `POST /admin/upstreams`, and push again whenever
  `boot_id` changes.
- Set `LLM_PROXY_AWAIT_PUSH=chat,lightrag` (any of `chat`, `lightrag`,
  `embed`). Until an admin POST names a listed route, requests to it get a
  `503` saying the admin client has not pushed it yet, instead of going
  upstream without a key and coming back as the provider's `401`. List only
  routes your app pushes. A listed route needs its own push, even a
  `lightrag` route that would fall back to `chat`.

While your app is not running, nothing re-pushes after a restart (Docker
restart, reboot, crash), and listed routes answer 503 until it is back. If
that gap matters, use a key file instead. It is read again on every start.

### Configuring Hermes yourself

The Hermes bootstraps point every profile at the proxy. If your app also
writes Hermes profile config, keep it consistent with what bootstrap sets:

- `model.provider=custom`, `model.base_url=http://llm-proxy:4000/v1`,
  `model.api_key=local-llm`. Set both `model.default` and `model.model`, as
  `scripts/model-use.sh` does.
- `agent.local_stream_stale_timeout`: Hermes treats `llm-proxy` as a local
  server whatever is behind it. Bootstrap sets 300 for a local upstream and
  180 for a cloud one, judged from `LLM_BINDING_HOST` in `.env`. It cannot
  see an upstream pushed through the admin API, so either write the upstream
  URL (not the key) to `LLM_BINDING_HOST` too, or set this yourself.
- `model.max_tokens`: bootstrap writes 16384 (`HERMES_MAX_TOKENS`) where a
  profile has none. llm-proxy adds the same default to requests that arrive
  without one (`LLM_DEFAULT_MAX_TOKENS`), so a runaway generation stops
  either way, but setting it in the profile lets Hermes size its own retries.
- `model.context_length`: Hermes cannot read the window from a placeholder
  model name and falls back to 256k. Set it to the context length the model
  server actually loads, so compression starts in time.
- **Profiles your app creates after bootstrap** get none of the settings
  above. Write them yourself, or re-run both bootstrap services after
  creating the profile.
- **Kanban tasks**: Hermes has no board-wide runtime cap, and a worker keeps
  heartbeating during a long model call, so the dispatcher sees it as
  healthy. Set `max_runtime_seconds` on every task a local model runs. When
  the dispatcher kills the worker, llm-proxy closes the upstream request, so
  the model server stops too.
- Leave `agent.tool_use_enforcement` at `auto` and `agent.execution_guidance`
  unset. Forcing them on helps some chatty models but makes weaker or
  quantized ones fake tool calls in text more often
  ([hermes.md](hermes.md)).

## API base URLs

`http://localhost:8643/v1` (api-server profile) works under either
[gateway topology](hermes.md#gateway-topology). Under
`HERMES_GATEWAY_TOPOLOGY=multiplex`, the same API is also at
`http://localhost:8642/p/api-server/v1`, with the same key; 8643 forwards
there. Upstream Hermes is moving to the multiplexed layout and will drop the
per-profile listeners, so an app can move its base URL to the `/p/api-server`
form once its install runs `multiplex`. 8643 stays until a release announced
here removes it. The dashboard's `/api/ws` on 9119 does not change.

## Gateway turn liveness

A client on the dashboard gateway WebSocket can watch a running turn with the
`turn.heartbeat` event, ask about one session with `session.live_status`, and
list the sessions with a turn in progress with `session.live_turns`.
`gateway.capabilities` says whether each is on. Fields and semantics are in
[hermes.md](hermes.md#turn-liveness).

This is an overlay on the pinned Hermes image (`patch-gateway-liveness.py`). The
event, method and fields stay stable across pin moves. Changes are additive.

## Speaker names

`speaker` on `prompt.submit` names the agent answering a turn in a session
several agents share. Its assistant rows carry `display_metadata.speaker` in
`session.history`, and later turns show the model who wrote each reply.
`gateway.capabilities` reports `turn_speaker`. Fields, labels and error codes
are in [hermes.md](hermes.md#speaker-names).

This is an overlay on the pinned Hermes image (`patch-turn-speaker.py`). The
field, the `display_metadata.speaker` shape, the error codes and the capability
stay stable across pin moves. Changes are additive.

## Kanban workspaces

The dispatcher builds a task's workspace in the `hermes` container. With the
default `HERMES_TERMINAL_BACKEND=ssh`, `/opt/projects` is read-only there and
your coding roots aren't mounted, so a `worktree` task on one of those repos
can't start, and neither can a task linked to a project whose repo is there.
File such tasks with `workspace_kind="scratch"`; the worker's terminal runs
on `hermes-worker`, where those repos are writable.

An overlay (`patch-kanban-guards.py`) checks this when a task is filed.
`kanban_create` returns an error and `POST /tasks` returns 400, with the
reason and the fix in the message, for example:

```text
workspace_kind='worktree' needs a workspace_path or a project, and board 'default' has no default_workdir. Pass workspace_kind='scratch', or a project or path in a git repo this container can write to.
```

A task filed before the overlay, or whose repo changed after filing, still
fails when the dispatcher claims it. If the error can't heal (no path, a path
that isn't absolute or isn't in a git repo, or a repo the container can't
write to), the task is blocked on that first claim and the `gave_up` event's
payload has:

| Field | Value |
|---|---|
| `trigger_outcome` | `spawn_failed` |
| `error` | `workspace: ` followed by the reason |
| `sticky` | `true`: only an unblock releases it |
| `retryable` | `false` |

A give-up for a revoked credential or missing model (`trigger_outcome`
`crashed`, `terminal_provider: true`) also has `retryable: false`. Other
give-ups leave `retryable` out; treat a missing key as retryable. When the
task was filed by another task's worker, the creator task also gets a comment
from `kanban-dispatcher` that names the task and its error.

`HERMES_KANBAN_GUARDS` set to `0`, `false`, `no` or `off` (any case) turns all of this off. The error text, payload fields
and comment author stay stable across pin moves. Changes are additive.

### Changing a task's workspace

A task that isn't running can get a new workspace without being filed again,
so it keeps its id, runs, comments, attachments and links. Send any of these
on `PATCH /tasks/{id}`:

| Field | Effect |
|---|---|
| `workspace_kind` | `scratch`, `dir` or `worktree`. A new kind drops the stored `workspace_path` unless the PATCH sets one; `scratch` also drops the project link unless the PATCH sets `project_id` |
| `workspace_path` | Absolute path for `dir` or `worktree` |
| `clear_workspace_path` | `true` clears the path. Not together with `workspace_path` |
| `project_id` | Project id or slug; its repo becomes the worktree. `""` unlinks |

The new workspace is checked the way filing checks it. The workspace step
runs before the rest of the PATCH, so a refused change applies none of it.

| Status | Meaning |
|---|---|
| `200` | Changed, or nothing to change. An `edited` event has `fields`, `from` and `to` |
| `400` | The workspace can't be built, the project is unknown, or both path fields were sent |
| `404` | Unknown task |
| `409` | The task is running |

A blocked task stays blocked. Unblock it in the same PATCH (`"status":
"ready"`) or after it. To rerun a task that gave up on its worktree in a
scratch workspace, the body is:

```json
{"workspace_kind": "scratch", "status": "ready"}
```

Orchestrator profiles (the `kanban` toolset named in the profile) get
`kanban_update`, which takes `task_id`, `workspace_kind`, `workspace_path` and
`project_id` (`""` clears the last two), and `kanban_archive`, which refuses a
running task. Like `kanban_unblock`, dispatcher-spawned workers don't see
either. These are an overlay (`patch-kanban-edit.py`); the fields, tool names
and arguments stay stable across pin moves.

### Stopping a run

`POST /runs/{run_id}/terminate` stops the run's worker and, as in upstream,
returns the task to `ready` (or `review`), so the dispatcher starts it again.
To stop it and keep it stopped, send `hold`:

```json
{"hold": true, "reason": "stopped from Boundary"}
```

One transaction moves the task from `running` to `blocked` and ends the run,
and the worker is stopped after it, so no dispatcher tick can start the task
again. A worker that outlives the signals is refused by the board and ended by
the dispatcher's sweep of finished runs. The answer is `{"ok": true, "run_id": …, "task_id": …, "status":
"blocked"}`; `409` means the run already ended or is no longer the task's
current run, `404` an unknown run.

The block lasts until an operator unblocks the task (`PATCH /tasks/{id}` with
`"status": "ready"`), which returns a held review run to `review`. The run ends
with outcome `blocked`, and its `metadata` and the `blocked` event both carry
`"operator_stop": true` and the `reason`, so an operator stop reads differently
from a worker's own block, a crash (`crashed`) or a reclaim (`reclaimed`). This
is an overlay (`patch-kanban-hold.py`); `hold` and `operator_stop` stay stable
across pin moves.

### Telling the session that filed a task

A dashboard session that calls `kanban_create` is subscribed to that task.
When the task completes, blocks, gives up, crashes or times out, the session
gets the event as a turn once it is idle, so the agent can act on it. A
`gave_up` turn reads, for a workspace error:

```text
✖ @default Kanban t_5727c92a gave up: it can't start until its workspace or configuration changes
Error: workspace: task t_5727c92a has workspace_kind=worktree but no workspace_path, ...
To repair it: kanban_update(task_id='t_5727c92a', workspace_kind='scratch'), then kanban_unblock(task_id='t_5727c92a').
```

Other give-ups say how many attempts failed and point to `kanban_show`,
`kanban_unblock` and `kanban_archive`. Only a profile with the `kanban` toolset
has those tools.

Turns run only while the session is open in the gateway with its agent built:
after `session.create`, or `session.resume` without `lazy`. While it isn't,
events wait, and the next resume delivers each one once. After the user
presses Stop, they wait for the user's next prompt. The stack never opens a
session by itself, so to have the agent repair a task without the owner,
resume the filing session (the task's `session_id`, with its `profile`) when
`/events` shows a `gave_up` for it. The resume can stay out of view.

Context compression gives a session a new key, and Hermes keys these
subscriptions on the old one. An overlay (`patch-kanban-wake.py`) lets the
session claim them under its new key, so tasks filed before a compression
still reach it. Without it, those events are not delivered.

## Dashboard links

Three overlays let an app send the user to the dashboard's board: a one-time
sign-in link, a link to one task, and a mode without the dashboard's own
navigation. The URLs, parameters and code format stay stable across pin
moves. Changes are additive.

### Sign-in links

`GET /auth/handoff?code=<code>` exchanges a code for a dashboard session and
redirects to the code's `next` path (`patch-dashboard-handoff.py`). The
session is the one a password sign-in gets from the `basic` provider, so it
refreshes and survives a restart the same way. The app never sends the
dashboard password, and no page sees it.

The code is signed with `HERMES_DASHBOARD_HANDOFF_SECRET` from `.env`, which
`setup.sh` generates. Read it the way you read `HERMES_DASHBOARD_PASSWORD`.
Without it, or with a value under 32 characters, the route answers 404.

```text
code      = <payload>.<signature>
payload   = base64url(JSON {"v": 1, "nonce": <16-128 chars>, "exp": <unix seconds>, "next": <path>})
signature = base64url(HMAC-SHA256(key = secret as UTF-8 bytes, message = payload as ASCII))
```

Both parts are base64url without `=` padding. `exp` is at most 60 seconds
ahead (5 seconds of clock difference are allowed). Each nonce is accepted once.
In Node:

```js
const b64 = (buf) => Buffer.from(buf).toString("base64url");
const payload = b64(JSON.stringify({
  v: 1, nonce: crypto.randomBytes(18).toString("base64url"),
  exp: Math.floor(Date.now() / 1000) + 30, next: "/kanban?task=t_5727c92a",
}));
const code = `${payload}.${b64(crypto.createHmac("sha256", secret).update(payload).digest())}`;
const url = `${dashboard}/auth/handoff?code=${encodeURIComponent(code)}`;
```

| Code | Redirect |
|---|---|
| Valid | `next`, signed in. `next` goes through the same check as a password sign-in: a path on the dashboard outside `/login`, `/auth/` and `/api/`, else `/` |
| Used or expired | `/login?next=<next>` |
| Bad signature, malformed, or `exp` too far ahead | `/login` |

Responses carry `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.
The code appears in the dashboard's access log, which is why it works once.
`make dashboard-open NEXT=/kanban` mints one from `.env` and opens it.

An app that loads the board in its own window can skip the link: sign in from
the main process with `POST /auth/password-login` and copy the session cookies
into that window's session.

### Task links

`/kanban?task=<id>` opens the board with that task's drawer open and its card
scrolled into view (`patch-dashboard-board.py`). Add `&board=<slug>` for a
task on a board other than the one the dashboard last showed; the dashboard
keeps its remembered board. An archived task opens too. An unknown id opens
the board as usual and drops `task` from the URL, as closing the drawer does.

### Without the dashboard's navigation

`?embed=1` on any dashboard URL hides the sidebar, the mobile header and the
page header. It lasts for the tab (`sessionStorage`), across navigation and
reloads, until `?embed=0`. Banners such as the memory-pressure warning stay.
The board's own controls, drawer and drag-and-drop are unchanged. Every link
the board renders that leaves it (a comment's links, the docs link) already
has `target="_blank"`.

Hiding the navigation doesn't limit what the session can reach. An app that
shows only the board should refuse navigation away from `/kanban` in that
window (`will-navigate` and `setWindowOpenHandler` in Electron) and open those
URLs in the system browser.

## Keys a new profile leaves out

`profiles.create` on the gateway mirrors the launch profile's `.env` into the
new profile by default (`mirror_credentials`), minus channel bot tokens. That
gives it a model, and also every password saved for an MCP server, such as the
bootstrap's `CALDAV_<SLUG>_PASSWORD` keys and anything stored with
`mcp.servers.set_api_key`.

Pass `mirror_exclude`, a list of glob patterns matched case-sensitively against
key names, to leave keys out:

```json
{"name": "researcher", "mirror_credentials": true,
 "mirror_exclude": ["BOUNDARY_CALENDAR_*", "CALDAV_*_PASSWORD"]}
```

Matching assignments are removed after the channel strip. Comments and other
keys stay as they were. `mirrored.env_excluded` in the result lists the keys
removed, by name only. If the filter fails, including on a value that is not a
list of strings, the new `.env` is emptied and `mirrored.env` is `false`. The
patterns apply only to the mirrored `.env`, not to `clone_from` copies.

This is an overlay on the pinned Hermes image (`patch-mirror-exclude.py`). The
param and result field stay stable across pin moves.

## MCP approvals for untrusted servers

Hermes asks before a tool on a `trust: untrusted` MCP server runs. Up to
v0.23.6 a tool the server annotated `readOnlyHint: true` was exempt; from
v1.0.0 the annotation is ignored on untrusted servers and every tool asks. The `approval` request for that
prompt, and its replay in `approval.pending`, carry the call:

```json
{"request_id": "…", "command": "MCP tool 'caldav_create_event' on UNTRUSTED server 'calendar-personal' wants to run. …\n\nArguments:\n{…}",
 "pattern_key": "mcp_elicitation", "choices": ["once", "session", "always", "deny"],
 "mcp": {"server": "calendar-personal", "tool": "caldav_create_event",
         "arguments": {"summary": "Call with Jordan", "start": "2026-10-23T11:00:00",
                       "end": "2026-10-23T11:30:00", "calendar_name": "Work"},
         "tool_call_id": "call_…"}}
```

`tool` is the server's own tool name. `tool_call_id` is the `tool_id` the
call's `tool.start` event carried, or `null` when Hermes had none. The
arguments are redacted before they are stored. Values under a
credential-looking key (`password`, `token`, `api_key`, `authorization` and the
like) become `[REDACTED]`. Every string goes through Hermes' secret redaction,
as command previews do. Strings are capped at 500 characters, lists and
objects at 50 entries, and nesting at 4 levels.

Since Hermes v0.22.7, `command` ends with Hermes' own redacted argument block,
so two different calls get separate prompts. The prompt offers `once`,
`session`, `always` and `deny`. A `session` or `always` answer is remembered for
that server and tool, and later calls to it do not ask. A call that goes past
the chat's spend limit, and a prompt only about the spend limit, offer `once`
and `deny`.

This is an overlay on the pinned Hermes image (`patch-mcp-trust-details.py`).
The `mcp` fields stay stable across pin moves. Changes are additive.

### Read tools that don't ask

An untrusted entry can name the tools that only read, so they run without the
prompt:

```yaml
mcp_servers:
  calendar-work:
    url: http://caldav-mcp:8080/mcp
    trust: untrusted
    read_tools: [caldav_list_calendars, caldav_get_events, caldav_get_freebusy]
```

A call to a listed tool runs without asking, in a chat and in a cron run. Every
other tool on the entry asks as before, and in a cron run (where
`approvals.cron_mode` defaults to `deny`) it is declined. The list comes from
the config your app writes, not from the server, so the reason Hermes ignores
`readOnlyHint` still holds: list only tools you know change nothing.

- `read_tools` counts only with `trust: untrusted`. On a `full` entry nothing
  asks anyway.
- A name the server did not register is ignored. A value that isn't a list of
  strings counts as no list.
- Where a managed (admin) config sets the entry's `trust`, only the managed
  entry's `read_tools` counts.
- Hermes reads the list on each call, so an edit to `config.yaml` applies to
  the next call without `reload.mcp`.
- A spend limit (`spend_limit`, `tool_costs`) still applies to listed tools.
- `hermes config set mcp_servers.<name>.read_tools '[...]'` accepts the key.

An entry without `read_tools` behaves as Hermes v1.0.0 does. This is an overlay
on the pinned Hermes image (`patch-mcp-read-tools.py`); an upstream issue is
drafted in [docs/upstream/mcp-read-tools.md](upstream/mcp-read-tools.md).

## MCP servers your app hosts

If your app serves tools to Hermes from its own MCP server, Hermes loses that
server whenever the app closes. After 5 failed reconnects it parks the server:
it drops the tools and tries again only every 300 s. Without the settings
below, the tools can be missing for up to 5 minutes after the app comes back.

Set these on the server in every profile that lists it
(`mcp_servers.<name>` in `data/hermes/config.yaml` and
`data/hermes/profiles/<profile>/config.yaml`):

| Key | Suggested | Effect |
|---|---|---|
| `keepalive_interval` | `15` | Hermes setting (default 180, floor 5). A session counts as healthy after one interval. Until then a single drop parks the server again. Also notices the app closing sooner |
| `parked_retry_interval` | `15` | Stack overlay (default 300, floor 10). How often a parked server is tried again |
| `connect_timeout` | leave unset | Deprecated in Hermes v1.0.0, which logs a warning for each server that sets it. The built-in 60 s outlasts Hermes' first 3 attempts (several seconds against a closed port); a shorter value abandons a server that is down when Hermes starts, instead of parking it, and a wake cannot reach it |

To bring the tools back at once, call this after your server is listening:

```bash
curl -X POST -H "Authorization: Bearer $API_SERVER_KEY" \
  http://localhost:8643/v1/mcp/servers/<name>/reconnect
```

Use the `api-server` profile's key (`compose/hermes/api-server.env`). The call
reaches every profile that configures the server, including the default one,
whatever the [gateway topology](hermes.md#gateway-topology). Under
`multiplex` the same call also works at
`http://localhost:8642/p/api-server/v1/mcp/servers/<name>/reconnect`. The
tools return within about a second.

| Status | Meaning |
|---|---|
| `202` | `{"server", "profiles", "status": "wake_requested", "woken"}`. `profiles` lists every profile whose config names the server. `woken` counts the parked connections the answering gateway process woke at once; other processes wake theirs within a second |
| `404` | No profile configures that name |
| `400` | The name is not `[A-Za-z0-9][A-Za-z0-9_.-]*` (at most 128 characters) |
| `401` | Missing or wrong key |

The call only wakes parked connections and never restarts a connected one, so
calling it on every launch is safe. A request stays live for 30 s, so a server
still on its last retries when you call is woken as soon as it parks. Each
connection acts on a request once. If your server was not listening yet, it
parks again: call again, or let `parked_retry_interval` pick it up.

If your app is closed when Hermes starts, the gateway's startup discovery
spends Hermes' 3 initial attempts (about 8 s) on your server for the first
profile that lists it. Discovery runs one profile at a time, and the gateway
serves no profile until it finishes. Every other profile that lists the same
name and `url` (or `command` and `args`) in the next 120 s parks it after one
failed attempt. They park the same way, so the reconnect call and
`parked_retry_interval` revive all of them.

This is an overlay on the pinned Hermes image (`patch-mcp-wake.py`). The route,
key and response fields stay stable across pin moves. Changes are additive.

### Servers you add and cron jobs

The bootstrap pins each profile's `platform_toolsets.cron` to a list that
names the MCP servers it found there and leaves out the fenced ones
([cron-fence.md](cron-fence.md)). Hermes treats that list as an allowlist, so a
server you add to a profile's `mcp_servers` after the last bootstrap run
doesn't reach cron jobs without their own `enabled_toolsets` until the fence
runs again. The next stack start runs it, since your edit changes the
bootstrap's state hash.

If you remove the only MCP server on the list, those jobs get no MCP server
until the fence runs again. A job whose own `enabled_toolsets` names no server
follows the same list.

After adding or removing servers, run this once your `config.yaml` writes have
finished:

```bash
scripts/cron-fence.sh [--profile NAME]
```

It pins the list again on every profile, or on one (`default` for the default
profile), and exits 0 when done, 1 when the bootstrap container failed, 2 on
bad arguments and 3 when the profile has no `config.yaml`. Hermes rereads
`config.yaml` on each cron run, so nothing restarts.

A server at the address of a fenced add-on is fenced under any name: an entry
at `http://caldav-mcp:8080/mcp` stays out of cron like the stack's own
`caldav-<slug>` entries. Your own servers are not fenced, since the stack can't
tell what they reach.

To change that for one entry, set `cron_fence` on it:

```yaml
mcp_servers:
  calendar-mac:
    url: http://host.docker.internal:7790/mcp
    cron_fence: fenced      # out of cron jobs, kept in chats
  calendar-personal:
    url: http://caldav-mcp:8080/mcp
    cron_fence: allowed     # in cron jobs, although CalDAV is fenced
```

| `cron_fence` | Cron jobs that name no MCP server in `enabled_toolsets` |
|---|---|
| absent | follow the fence |
| `fenced` | don't get the server, whatever its address |
| `allowed` | get the server at the address of an add-on that sets `permissions.cronClientAllow` (only CalDAV does) |
| anything else | don't get the server |

The stack refuses `allowed`, and the server stays out of cron, for an entry at
a mail, drafts or Messages address, an entry the stack registers itself (such
as `caldav-<slug>`), and an entry at the address of an add-on without
`permissions.cronClientAllow`. The bootstrap's log, and the output of
`scripts/cron-fence.sh`, has a line for each refusal and each unknown value:

```text
WARNING: cron_fence: allowed refused for inbox on research: it is at a mail or Messages address; it stays out of cron
```

The setting takes effect when the fence runs, so run `scripts/cron-fence.sh`
after setting or removing it. On a `platform_toolsets.cron` list you wrote by
hand, `fenced` takes the server off it and `allowed` adds nothing. Hermes
accepts the key; editing the entry through Hermes's dashboard or `hermes mcp`
replaces the whole entry, and the setting with it.

A job can name servers in its own `enabled_toolsets` instead. It then gets
only the servers it names, fenced ones included, and the fence doesn't apply to
it.

## Install on another host

`scripts/install.sh` installs a release into a folder on a host the app
doesn't manage, such as a Linux server reached over SSH, and upgrades that
install later. It runs on Linux with Docker Engine and on macOS with Docker
Desktop; Podman is refused, since nothing runs the stack on it. It needs bash,
tar, gzip, sha256sum or shasum, and curl when it downloads.

```bash
scripts/install.sh --version v0.3.17 --dir ~/stack --json -- --coding
```

It is self-contained, so it can be copied to the host alone. The release is
the tarball the release workflow attaches to each tag
(`sovereign-agent-stack-vX.Y.Z.tar.gz`, built by `scripts/release-tarball.sh`).
`--tarball FILE` installs a copy the app uploaded, with `--sha256 HEX` or
`FILE.sha256` beside it; otherwise it downloads the tarball and its `.sha256`
from GitHub (`STACK_RELEASE_BASE` changes the URL prefix). The checksum is
always checked; it shows the file is intact, not who made it. Arguments after
`--` go to `scripts/setup.sh --non-interactive`. `--mail`, `--mail-drafts` and
`--messages` are refused on Linux. `--skip-volume NAME`, repeatable, is
passed to the backup an upgrade runs, which leaves that volume out
(`--skip-volume ollama_data` for a host that serves its own models); a fresh
install ignores it, and a name the backup refuses fails the upgrade with
`bad_input` before anything changes.

A fresh install unpacks the release, runs setup, `scripts/up.sh` and
`scripts/doctor.sh`. An upgrade stops the stack, backs it up into
`DIR/backups` ([backups](data-dir.md#backups)), removes the files the old
release shipped and the new one doesn't, unpacks the new release over the
folder, runs setup and `scripts/upgrade.sh` (the
[upgrade hooks](releasing.md#upgrade-hooks), then the start), and doctor.
`.env`, `data/` and local config files stay where they are. When a step after
the backup fails, the old release's files and config come back from the backup
and the old release starts again; data changes the hooks made are not undone,
and the error names the backup to restore them from. The same version again
re-runs setup, the start and doctor. An older version is refused, as is a git
checkout (upgrade those with `git checkout`, `scripts/setup.sh` and
`scripts/upgrade.sh --from <old tag>`).

`--json` prints [JSON lines](#json-lines) in `addon.sh`'s shapes: a `setup`
line per step (`check`, `fetch`, `verify`, `stop`, `backup`, `files`, `setup`,
`start` or `upgrade`, `doctor`), then
`{"phase":"done","version":V,"previous_version":P,"fresh":B,"backup":PATH,
"needs_user":[{"id","message","version"}],"notices":[...],"doctor":"passed"}`,
or an `error` line that adds `rolledBack` and `backup`. Errors are `bad_input`
(exit 2), `command_failed` (exit 4), and `unsupported_host`,
`checksum_mismatch`, `busy` and `doctor_failed` (exit 1). `doctor_failed`
leaves the new stack running. `needs_user` lists what only the user can do after an upgrade;
show it to them.

Published ports bind 127.0.0.1, as in `docker-compose.yml`; forward them over
SSH. The `install-test` workflow (run by hand) installs and upgrades on Ubuntu
24.04.

A host the app can't reach on port 22, such as one behind a home router, can
run the [SSH listener](ssh-listener.md) first. It carries SSH over HyperDHT
by public key, runs apart from the stack, and stays up through installs and
upgrades.

## Stack status

`scripts/status.sh --json` prints one object:

```json
{
  "version": "v0.3.17",
  "images": {"hermes_agent": "v0.23.6", "hermes_webui": "0.52.777"},
  "project": "boundary-assistant",
  "host": {"os": "linux", "arch": "x86_64", "engine_kind": "docker-engine"},
  "engine": true,
  "services": [
    {"name": "hermes", "state": "running", "health": "healthy",
     "ports": [{"host_ip": "127.0.0.1", "host": 8642, "container": 8642, "protocol": "tcp"}]}
  ]
}
```

`version` is the `.stack-version` file a release tarball carries, else
`git describe --tags` in a checkout, else `unknown`. `services` lists the
services `COMPOSE_PROFILES` enables. `state` is `running`, `stopped`,
`restarting` or `paused`, or `unknown` for every service when the container
engine doesn't answer, which also sets `engine` to false. A running service's
ports are the ones the engine published; a stopped one's come from the compose
config. `health` appears when the service has a healthcheck and is running.

`host.engine_kind` names the container engine: `docker-desktop` (its
`docker info` OperatingSystem is Docker Desktop), `docker-engine` (any other
Docker server), `podman-machine`, `podman-rootful` or `podman-rootless`, or
`unknown` when the engine is down or can't be identified. Podman counts when
`docker` is Podman's shim or the Docker CLI talks to a Podman socket; then
`podman info` decides. A remote Podman service (`host.serviceIsRemote`), or
Podman on macOS, is `podman-machine`; otherwise `host.security.rootless`
picks between the other two. The Docker CLI on a Podman socket with no
`podman` command on Linux reports `unknown`.

The script reads no secrets and changes nothing. It needs the compose CLI but
not a running stack, the Hermes image or a host `python3`. It builds the JSON
in the pinned Hermes image when the engine is up and has it, else on the
host's `python3` 3.9 or later, else with awk. The awk path can't read
container states, so on a host whose engine is up but has neither the image
nor `python3`, `engine` is true and every `state` is `unknown`.

## Credentials

`scripts/credentials.sh --json` prints the secrets a client needs, as one
object:

```json
{"HERMES_DASHBOARD_PASSWORD": "…", "HERMES_DASHBOARD_HANDOFF_SECRET": "…",
 "API_SERVER_KEY": "…", "LLM_PROXY_ADMIN_TOKEN": null}
```

`API_SERVER_KEY` comes from `compose/hermes/api-server.env`, the others from
`.env`. A value that is missing, empty or still an example placeholder
(`change-me…`) is `null`, and a missing file is not an error. The script is
read-only and works with the stack stopped. Its output is as sensitive as
`.env`: over SSH, read it into the app's keychain and don't log it.

## Client-writable `.env` keys

`scripts/env.sh set KEY VALUE --json` and `scripts/env.sh unset KEY --json`
change one key in the project `.env`, so an app doesn't depend on that file's
layout. Allowed keys: `LLM_*` except `LLM_PROXY_ADMIN_TOKEN`, `LIGHTRAG_LLM_*`,
`EMBEDDING_*`, `*_IMAGE`, `*_IMAGE_TAG`, `HERMES_TERMINAL_BACKEND`, `HERMES_EXTRA_WRITE_ROOTS`, `CODING_*`,
`CONTEXT_*` and `CALDAV_TZ`.

The result is one line, `{"phase":"done","key":K,"changed":true|false}`.
`changed` is false when the file already said that. A refused call prints an
[`error` line](#json-lines) and exits 2, with `error`
one of `bad_input` (not a key name, or a value with a line break),
`not_allowed`, or `use_addon_sh` for `*_ENABLED` and `COMPOSE_PROFILES`, which
belong to `scripts/addon.sh`. The script starts and stops nothing: recreate the
affected services for a change to take effect.

The file is replaced atomically, so a run stopped halfway leaves the previous
`.env`. The script holds the add-on [lock](#lock-and-rollback) while it writes,
so changes from several clients apply one after the other; set `STACK_CLIENT`
and `STACK_LOCK_TIMEOUT` as described there. A lock still busy is `busy`
(exit 1).

## Add-ons: scripts/addon.sh

Boundary lists, configures, enables and disables built-in add-ons
(`addons/<id>/addon.json`, see [addons/README.md](../addons/README.md))
through `scripts/addon.sh`. It needs bash and the container engine; the JSON
and file work runs in the Hermes image. The contract is experimental in
0.3.x. Field names and output shapes can change between patch releases, with
a changelog entry.

| Command | Does |
|---|---|
| `list --json [--sizes]` | Prints a JSON array, one object per add-on, sorted by short id. Takes no lock |
| `configure <short-id> < values.json` | Reads one JSON object on stdin and stores the settings. Prints nothing |
| `configure <short-id> --instance <slug> < values.json` | Same for one instance. Values you omit keep their stored value |
| `configure <short-id> --instance <slug> --remove` | Deletes the instance's file and secrets |
| `enable <short-id> [--reinit] [--json]` | Checks required settings, sets the add-on's flag and gate flags in `.env`, syncs compose profiles, starts the services whose gate is on, runs the `init` hook once, reloads Hermes |
| `disable <short-id> [--purge] [--json]` | Sets the flag and every gate flag to `0`, stops the services, reloads Hermes. A gate flag that is on in `.env` while its `bool` setting isn't stored (set by hand) gets the setting stored as `true` first, so the next `enable` turns it back on. `--purge` then does what `remove --delete-data` does, under the same lock |
| `connect <short-id> --instance <slug> [--force] [--json] < values.json` | Checks the values, runs the manifest's `instances.connect` hook (without one, [checks the connection](#checking-a-connection)), stores the instance, reloads Hermes. `--force` replaces an existing instance; see [Replacing an instance](#replacing-an-instance) |
| `connect <short-id> --instance <slug> --endpoint <url> [--force] [--json] < credentials.json` | Registers an instance of an add-on with a `share` block by the MCP endpoint another stack serves it at, without the `connect` hook or its check. See [Endpoint instances](#endpoint-instances) |
| `check <short-id> --instance <slug> [--json] [< values.json]` | Runs the [connection check](#checking-a-connection) on the values on stdin, or on the stored instance when stdin is empty or a terminal. Stores nothing, doesn't reload, takes no lock |
| `access <short-id> --instance <slug> read\|write [--json]` | Changes what the agent may do with a stored instance and reloads Hermes; see [Changing access](#changing-access) |
| `instances <short-id> --json` | Works for any add-on with instances and reports no values. Prints one JSON object per stored instance, one per line: `slug`, `on`, `access`, `trust` (`trusted` or `untrusted`), `url`, `header`, `scheme`, `levels` (`{"ro": bool, "rw": bool}`, whether that level's key file exists), `endpoint` (bool) and `urls` (`{"ro", "rw"}`, below). `on` comes from the `default` profile's `instances-plan` line. `url` comes from the same line computed with the add-on's flag on, so an instance that is off only because the add-on is disabled still reports its URL; gates still apply. `url` is the MCP URL as a client on the stack's host reaches it: a compose service becomes `127.0.0.1:<published port>` (`null` when no port is published), `host.docker.internal` becomes `127.0.0.1`, any other host is unchanged. When `docker compose config` fails, a host without a dot is taken for a compose service and gives `null`. `url` is also `null` when the plan gives none, for example a gated-off instance. `urls` gives the URL for each level; where the URL template has no `{access}` both entries equal `url`. With `{access}` (Actual), each level's URL is the published port of that level's `share.listen` service, `null` when it publishes none or when the service's gate flag is off in `.env` (the compose config lists gated services whatever the flag says), and `rw` is also `null` when the instance isn't served read-write (no `rw` in its `bind` and no `share: "rw"`); `url` is then the entry for the instance's own level. For an add-on with `share.auth`, `header` and `scheme` come from it and `levels` says whether that level's token file exists, the instance is served at that level and the level's listen service's gate flag is on. No key value is printed. Takes no lock |
| `secret <short-id> --instance <slug> --level ro\|rw` | Prints the instance's key for that level with no trailing newline, for an add-on with a `share` block; for one with `share.auth`, that level's server token, refused for `rw` when the instance isn't served read-write; for an endpoint instance, the credential it was connected with. Exits 2 with nothing on stdout and a reason on stderr when the add-on has no `share` block, the slug is unknown or invalid, the level is not `ro` or `rw`, or that level has no key. Takes no lock and writes no log line; no other command prints a key |
| `disconnect <short-id> --instance <slug> [--json]` | Runs `instances.disconnect` (not for an endpoint instance), removes the instance, reloads Hermes |
| `remove <short-id> --delete-data [--json]` | Deletes the add-on's containers, compose volumes and data. Refused while the add-on is enabled |
| `run <short-id> <command> [--instance <slug>]` | Runs a manifest `commands` entry in its service with `docker compose run --rm --no-deps -T`, after building the service as described below the table |

Every service built from this repo (one with a `build` section in
the compose files) is built with `docker compose build --quiet` before
`addon.sh` runs it, so a checkout never runs an image older than its source:
in step `start` of `enable` before the one-shots and the services start,
before a hook that runs in a compose service, and before `run`. An unchanged
build is a cache hit that takes a second or two. Compose's build output goes
to stderr, or the step log with `--json`, only when the build fails; a failed
build is `compose_failed` at step `start` for `enable` and exit 4 for `run`.
Dependencies aren't built, so `hermes` is never rebuilt this way.

`list --json` objects carry `id`, `shortId`, `title`, `tagline`,
`permissions`, `platform`, `enabled` (the flag in `.env`), `settings`,
`instances` (slug to values), `services`, `missing`, `data`, `backup`,
`hooks`, `web`, `errors` and `schema`, `hostPorts` for an add-on with `share.listen`, plus `postInstallMessage` (Markdown
from the manifest) when the manifest has a non-empty one. `hostPorts` is
`{"ro": {"port", "tokenFile"}, "rw": {...}}`, each level's published port
(`null` when unpublished) and the absolute path of its token file, or `null`
while a listen service's gate flag is off. For such an add-on `share` also carries
`listenSetting`, the bool setting that turns the listeners on (`host_ports` for
Actual): `configure` it to `true` and `enable` the add-on before the first share. `web` is null
without a `web` field in the manifest, else `{"service", "path", "url"}`.
`url` is `http://localhost:<port><path>`, with the host port compose
publishes for that service (from `docker compose config`, so `.env` port
overrides apply), or the bound address when it isn't loopback or every
address. `url` is null when compose config failed, the port isn't published,
or the service's gate flag is off. Open it only while `enabled` is true; for
Vikunja it is `/login-local`, which signs the browser in. `missing` lists what
`enable` would refuse on: a top-level setting by name, an instance setting
as `<slug>.<name>`, and `instances:<name>` (the manifest's `instances.name`)
when the add-on needs an instance and has none. A manifest with
`instances.optional: true` never lists `instances:<name>` (Twenty sets it). `hooks` names the
hooks the manifest declares, `errors` is its `instances.errors`, and `data`
and `backup` are copied from the manifest. A setting shows its stored
value, else its default, else is absent. A `secret` setting shows only
`{"set": true}` or `{"set": false}`. A manifest that fails validation is left
out with a warning on stderr.

`services` has one object per manifest service, sorted by key: `key`,
`compose`, `oneshot` (another compose service depends on it with
`condition: service_completed_successfully`, so it runs to completion), `image` and `memory` (`{"reservation", "limit"}` in bytes), with
`null` where compose gives no value, and `downloadSize` with `--sizes`.
`image` and `memory` come from `docker compose --profile '*' config
--format json`, which reads every service and starts nothing. Memory is taken
from `deploy.resources`, then `mem_reservation` and `mem_limit`. If `config`
fails, the catalog prints without those figures and one warning goes to
stderr. `--sizes` also runs `docker manifest inspect --verbose` once per
distinct image (a registry call) and sums the layer sizes for the engine's
platform in bytes. An image with no matching entry has no `downloadSize`.

`schema` is the manifest's settings schema, for building a settings form:
`{"settings": {<name>: <spec>}, "instances": {"name": ..., "settings":
{<name>: <spec>}}}`, with `instances` set to `null` when the manifest declares
none. Each spec is copied from the manifest (`type`, `label`, `default`,
`optional`, `flag`, `options`, `min` and `transient`, the fields a setting may
have). A `secret`
setting can't declare a `default`, so the schema holds no secret value.

Values on `configure` must be JSON-native: numbers as numbers, bools as bools,
lists of strings for `list`, `YYYY-MM-DD` strings for `date`. Secrets are
accepted only in that JSON on stdin, never as arguments or environment.
Sending `""` for a secret clears it, and it then counts as unset. A setting
name the manifest doesn't declare exits 2, and so does an `int` below its
setting's `min`. Plain settings go to
`data/addons/<short-id>/config/settings.env`. A `bool` setting that names a
`flag` (always a gate flag) also writes that flag to `.env`, but only while
the add-on's own flag is on; while the add-on is disabled the value is stored
and the next `enable` writes the flag from it. A gate flag changed through
`configure` takes effect at the next `enable`, so call `enable` after
`configure`. Instance `configure` never writes flags and doesn't reload Hermes. When
its values hold the add-on's access setting or `bind`, it prints `note: Hermes
isn't reloaded; addon.sh access does both` on stderr.

Actual's and Twenty's `local` settings are such bools: they own
`ACTUAL_LOCAL_ENABLED` and `TWENTY_LOCAL_ENABLED`, which start the bundled
server. To stop Twenty's local instance and keep hosted workspaces registered,
send `{"local": false}` to `configure twenty`, then run `enable twenty`: it
syncs `COMPOSE_PROFILES`, stops twenty-server, twenty-worker, twenty-db and
twenty-redis, and reloads Hermes. While `local` has never been stored, `list`
shows its default (`false`) even when the flag is on in `.env`, and `enable`
leaves the flag as it is. Vikunja's `local` defaults to `true`: until its
`init` has been recorded, `enable` turns `VIKUNJA_LOCAL_ENABLED` on unless
`false` is stored.

`configure` takes the same lock as `enable` (see [Lock and
rollback](#lock-and-rollback)), so a call made while another change runs fails
with `busy`.

```text
data/addons/<short-id>/
  config/settings.env     ADDON_<SHORT>_<NAME>=value, no secrets
  instances/<slug>.json   non-secret instance values
  secrets/<name>          0600; instance secrets are <slug>.<name>
```

Directories are 0700. `config/` is created with the add-on directory, before
any setting is stored. A service whose manifest lists `mounts` gets
`config/`, `instances/` and `secrets/` at `/run/addon/config`,
`/run/addon/instances` and `/run/addon/secrets`, read-only or read-write as
listed.

`settings.env` holds one `KEY=value` line per stored setting. `KEY` is
`ADDON_<SHORT>_<NAME>`: the short id and the setting name, uppercased, with
`-` turned into `_`. Values are quoted with Python's `shlex.quote`, so read
the file with `shlex.split`, not compose
`env_file` or `docker --env-file`, which don't unquote. A `bool` is `1` or
`0`, a `list` is a JSON array, and `int`, `port` and `date` values are
written as text.

An `mcp` entry with `instances` registers one `mcp_servers.<name>` per stored
instance, so an add-on whose users connect several
accounts or workspaces needs no fixed service per instance. The entry gives
`name` as a prefix plus `{slug}` (`crm-{slug}`), and `url` as a template with
`{setting:<name>}`, `{access}` and `{slug}`. Optional: `access` naming a
`choice` setting of `read` and `write` that caps the level, `auth` as
`{header, scheme, secret: {ro, rw}}` naming two `secret` settings, and
`gate: {setting, flag}`: an instance whose bool `setting` is true registers
only while `flag` is on.

Each profile gets an instance at `ro` or `rw`: the instance's `bind` when it
has one, else `mcp.profiles`. `bind` is a map from profile to `ro` or `rw`
that `connect` and `configure --instance` accept in the JSON on stdin beside
the values, for example `{"bind": {"default": "rw", "browser": "rw",
"api-server": "ro"}}`; `rw` is refused on `api-server`. With `auth`, the
bootstrap writes the key the level picks into each profile's `.env` as
`<NAME>_KEY` (`CRM_SALES_KEY`), and an instance missing that key gets no
entry, with the reason in the bootstrap log. Without `auth`, the level fills
`{access}` and picks the tool list. Entries, keys and pins of an instance that
was removed are dropped. Field rules and the prefix rule across add-ons are in
[addons/README.md](../addons/README.md); Twenty ([docs/crm.md](crm.md)) and
Actual ([docs/budget.md](budget.md)) and Vikunja ([docs/todo.md](todo.md))
use it. Vikunja's instance servers are `todos-<slug>`, keyed by
`TODOS_<SLUG>_KEY`; the token's scopes decide which tools each server lists,
so `tools` and `writeTools` only decide the pins.

`mcp.auth`, which put a fixed server's token in a `.env` variable, was removed
in 0.3.21 (use `mcp.instances.auth`).

`disable` keeps `data/addons/<short-id>/`; `disable --purge` deletes it, as
described under [Removing data](#removing-data).

Errors are one line, `error: <message>`, on stderr in both modes. The message
names the setting and never its value. A usage error starts with
`error: usage:` and the synopsis follows on the next lines.

| Exit | Meaning |
|---|---|
| `0` | Done |
| `1` | The data root is invalid, a compose step failed, another add-on change holds the lock (`busy`), or the file work failed (for example, a permission error); the error line names the exception type |
| `2` | Invalid input: unknown add-on, bad JSON, unknown or ill-typed setting, bad slug, unknown command or instance, usage error. Also `connect` without `--force` on an existing instance and `disconnect` on an unknown one |
| `3` | `enable` found required settings with no value |
| `4` | `run`: `docker compose run` failed, whether the command exited non-zero or the container couldn't start. Also a failed hook or connection check, `vault.sh reload-plugins`, or a SIGINT or SIGTERM |

### JSON lines

`enable`, `disable`, `connect`, `check`, `access`, `disconnect` and `remove` take `--json`. Then
stdout carries one JSON object per line and nothing else, and the run ends
with exactly one `done` or `error` line. Without `--json` those commands print
their step output to stderr and nothing to stdout.

```json
{"phase":"pull","service":"gptr","current":1048576,"total":52428800}
{"phase":"setup","step":"start","status":"running"}
{"phase":"setup","step":"start","status":"done"}
{"phase":"done","id":"gptr","action":"enable","restart":[],"mcp":["gpt-researcher"]}
```

`pull` lines come from `enable` only. It pulls each service's image first with
`--policy missing --ignore-buildable`, so a local-only image or an offline
machine still enables and an updated tag isn't fetched. Images built from
this repo are built in step `start` instead. A `pull` line carries
bytes summed over layers, at most one per service per second, and ends with
`{"phase":"pull","service":<name>,"status":"done"}`.

A `setup` line is `{"phase":"setup","step":<name>,"status":"running"|"done"|"error"}`.
A step that runs per service, volume or path adds `"target"`. Steps run in this
order: `prepare` (the `prepare` hook, when the manifest has one), `flags`
(write the manifest's `generate` secrets that `.env` lacks and the flags to
`.env`, sync `COMPOSE_PROFILES`), `start` (one-shots,
then the services), `stop` (gated services whose gate is off), `init`,
`reload`. `disable` runs `flags`, `stop`, `reload`, then `delete` with
`--purge`. `connect` and `disconnect`
run `check` (the hook or the connection check), `register` (store or remove
the instance) and `reload`. `check` runs `check` alone. `access` runs `check`
(for `write` only), `register` and `reload`.
`remove` runs `delete`.

`done`:

```json
{"phase":"done","id":"<short id>","action":"enable","restart":[],"mcp":["name"],"account":"<slug>","message":"<text>","result":{"key":"value"}}
```

`restart` is always empty since 0.3.14 and stays for clients that read it. On `enable`, `mcp`
is the `name` of each manifest `mcp` entry whose gate is on, followed by the
names the `init` hook's `done` line reported in its `mcp`, each name once.
On `connect` it is the names the `connect` hook reported. `account` appears
only when a hook reported one. `message` appears only when the `init`,
`connect` or `disconnect` hook's `done` line has a string `message`; it is
cleaned like the strings in an `error` line, and on `connect` each staged
secret value in it is `[redacted]`. `result` appears on `enable` and
`connect` when the `init` or `connect` hook's `done` line has a `result`
object with at least one value kept (see [Hooks](#hooks)). `replaced: true`
appears when `connect --force` replaced an existing instance. `writeIncludes`
and `checked` come from the [connection check](#checking-a-connection), which
`access` runs too; `access` reports no `mcp` names. An `enable` that
skips a recorded `init` gets neither the hook's names, its message nor its
result.
`addon.sh` does not wait for MCP servers. The caller waits until each name in
`done.mcp` is up in `mcp.servers.status`.

`error`:

```json
{"phase":"error","error":"compose_failed","step":"start","message":"...","logTail":["..."],"rolledBack":true}
```

`step` is `null` when the failure came before any step. `logTail` holds up to
20 lines of the failing step's output. `rolledBack` appears when `enable`
restored the flags. `target` names the service, volume or path when the
failure has one. Every line is valid JSON: control characters other than tab
are dropped, a tab becomes a space, and a message is cut to 500 bytes.

#### Rules for every host script

Every host script with `--json` (`env.sh`, `backup.sh`, `upgrade.sh`,
`sessions.sh`, `credentials.sh`, `coding-root.sh`, `budget.sh`, `crm.sh`,
`todo.sh`, `vault.sh`) follows the rules below, as does `addon.sh`. An add-on's doc page links
here instead of restating these rules. `scripts/lib/json-lines.sh` implements them.

Streams. stdout carries only the result. With `--json` that is JSON lines;
without it, the plain result or nothing. Progress and log text go to stderr as
`[<prefix>] text`, where the prefix is the script's name without `.sh`, for example `[budget]`.
`budget.sh`, `crm.sh`, `todo.sh` and `vault.sh` set a prefix. `env.sh`,
`backup.sh`, `upgrade.sh`, `sessions.sh`, `credentials.sh`, `coding-root.sh`
and `addon.sh` set none and print a bare `error: text` line on a failure. A
failure without `--json` prints `[<prefix>] ERROR: text` (or `error: text`) on
stderr and nothing on stdout.

Lines. Progress is `{"phase":"setup","step":S,"status":"running"|"done"}`,
with more members when a step has something to report. The run ends with
exactly one `{"phase":"done",...}` line or one
`{"phase":"error","error":CODE,"step":S|null,"message":M,"logTail":[...]}`
line, and nothing follows it. In every script above but `addon.sh`, a command
that fails before either line is printed ends the run with a `command_failed`
line whose message names the command as the script writes it (`failed with
status 1: mkdir -p "$sdir"`), and the script keeps that command's exit status
rather than 4. A run ended by a signal the script doesn't trap prints no line.
`addon.sh` ends a failed run with its own `command_failed` line.

Strings. A message is cleaned and cut at 500 bytes: control characters other
than tab are dropped, a tab becomes a space, invalid UTF-8 is dropped, and the
cut never splits a character. A data value (a key, a URL, a name) gets the
same cleaning and no cut.

Error names. These names are shared by all host scripts: `bad_input`,
`bad_slug`, `exists`, `not_found`, `login_refused`, `token_expired`,
`no_access`, `timeout`, `server_unreachable`, `certificate_untrusted`,
`no_mcp` (nothing answers MCP at the URL's path), `check_failed` (the
manifest's check failed) and `command_failed`. `certificate_untrusted` is a server whose `https` certificate
didn't verify, so it answered but no request was sent; the message names the
address and the TLS library's reason (OpenSSL's from Python, curl's from a
shell script), and the fix is the CA bundle on the computer
running the script or the server's certificate. A script
may add names specific to its add-on, each listed in the add-on's doc page.
The table gives the exit code of every name with a fixed status; any other
name exits 4.

| `error` | Exit | Cause |
|---|---|---|
| `bad_input` | 2 | Invalid input, or a rule refused the run (`remove` while enabled, or on Linux a `HERMES_UID` or `HERMES_GID` that isn't the caller's when the add-on has a service that declares `mounts` or runs as `HERMES_UID` in compose) |
| `bad_slug` | 2 | An instance or account slug the script doesn't accept |
| `exists`, `not_found` | 2 | `connect` without `--force` on an existing slug, `disconnect` on an unknown one, detected by `addon.sh`; the same for a host script's own add, remove or lookup |
| `not_allowed` | 2 | The script refuses the request by policy |
| `use_addon_sh` | 2 | The script's command belongs to `addon.sh` |
| `missing_settings` | 3 | `enable` found required settings with no value |
| `compose_failed` | 1 | A `docker compose` call failed (pull, start, stop, recreate, delete, a bootstrap) |
| `busy` | 1 | Another change holds the lock |
| `command_failed` | 4 | A hook, `vault.sh reload-plugins` or `addon_cli.py` failed, the run was signalled, or the script exited unexpectedly (`enable` rolls back first). `addon.sh` exits 1 instead when the data root is invalid |
| an add-on's own name | 4 | A hook's name, for example `encryption_password` (see [Hooks](#hooks)). Every other name not listed above, such as `owner_mismatch`, `stack_running` or `hermes_not_running`, exits 4 too |

### Lock and rollback

`configure`, `enable`, `disable`, `connect`, `access`, `disconnect` and `remove` hold
`data/addons/.lock` while they run, as does `scripts/env.sh`. It is a symlink
whose target names the holder, `PID:CLIENT:EPOCH`, so it is created together
with its owner. Set `STACK_CLIENT` to a name for the calling app or device
(letters, digits, `.`, `_` and `-`) so others can see who holds it. A second
call while the holder is alive fails with `busy`, at once or, with
`STACK_LOCK_TIMEOUT=SECONDS`, after retrying once a second for that long. The
`busy` line names the holder in `message` and as `"holder":{"pid":N,
"client":NAME|null,"since":"2026-11-15T17:15:03Z"|null}`. A lock whose process
has died is taken over under a guard directory, `data/addons/.lock.takeover`;
a guard older than 10 seconds is treated as left by a takeover that died.
`list` and `run` take no lock.

An `enable` that fails or is interrupted (SIGINT, SIGTERM) restores each flag
it changed to its earlier `.env` line, syncs `COMPOSE_PROFILES` and, if the
add-on was off, stops its services. The `error` line then has
`"rolledBack":true`. Anything the run did that isn't a flag, such as an
`init` hook that already ran, stays. `disable`, `connect`, `disconnect` and
`remove` don't roll back, and a rerun converges: `enable` and `disable` write
the flags first, so a run that fails at a later step leaves them written.

### Reloading Hermes

Step `reload` runs `hermes-api-bootstrap` and `hermes-browser-bootstrap` with
`HERMES_BOOTSTRAP_FORCE=1`, then `scripts/vault.sh reload-plugins`. It never
recreates `hermes` and never calls `make`. Plugin changes, such as Bitwarden's
tools, reach new sessions only. A bootstrap failure is `compose_failed`; a
`reload-plugins` failure is `command_failed`.

### Hooks

A manifest declares `hooks.prepare`, `hooks.init`, `instances.connect` and
`instances.disconnect`.
A hook is `{"script": [argv]}`, run from the repo root on the host, or
`{"command": <name>}`, one of the manifest's `commands`, run in its service
with `docker compose run --rm --no-deps -T`. `addon.sh` appends `--json`, and
`--slug <slug> --json` for connect and disconnect (`--slug <slug> --replace
--json` for a connect that replaces an instance).

- `prepare` runs on every `enable`, before step `flags`, so a failure leaves
  the add-on as it was. It must be a script and safe to re-run. Vikunja's
  registers its schema in the shared Postgres, which the `db-provision`
  one-shot in step `start` then creates.
- `init` runs once, in `enable`. `data/addons/<short-id>/state.json` records the
  manifest version and time after it succeeds. `enable --reinit` runs it again.
  A hook that had nothing to set up puts `"skipped": true` on its `done` line;
  it isn't recorded, and the next `enable` runs it again.
- `connect` reads the staged instance values on stdin. A secret setting marked
  `"transient": true` in `instances.settings` is passed to the hook and never
  stored: it gets no file under `secrets/` and no key in the instance JSON,
  and `missing` skips it. A secret value containing a CR or LF is refused.
  A hook that writes one of the instance's secrets itself, as Actual's does
  with `session_token`, marks that setting `"connectWrites": true`.
  `connect --force` deletes the stored secrets that the values leave out, and
  keeps the marked ones.
  Without an `instances.connect` hook, `connect` only stores the
  instance.
- `disconnect` runs with stdin `/dev/null`.
- `instances.optional: true` lets `enable` succeed with no instance, so
  `instances:<name>` never appears in `missing`.

Only stdout is read. A hook prints JSON objects, one per line. An object whose
`phase` is `setup` or `pull` is relayed inside the step, with `step` set to
that step and every string cleaned by the rule for `error` lines.
Its `done` line may carry `account` (a string), `mcp` (a list of names) and
`message` (a string) that go into the run's `done` line. An `init` or
`connect` hook's `done` line may also carry `result`, an object. `addon.sh`
keeps its first 32 entries whose key is a letter followed by up to 63
letters, digits or `_` and whose value is a string (cleaned like the other
strings), a finite number or a bool, and drops the rest. On `connect` its
strings are redacted like the hook's other output; an `init` hook's are not,
so don't put a secret there. Anything else on
stdout, and all of stderr, goes to the step log. On `connect`, the staged secret values are
replaced with `[redacted]` in the step log, `logTail` and relayed lines.

A hook fails its step when it exits non-zero, or when it prints an `error`
line, even with exit 0. The `error` line's name passes through, with exit 4,
when it is a shared name (`bad_slug`, `exists`, `not_found`, `login_refused`,
`token_expired`, `no_access`, `timeout`, `server_unreachable`,
`certificate_untrusted`, `no_mcp`, `check_failed`) or in the
manifest's `instances.errors`. Any other name becomes `command_failed`, and the
original name is in `message`. A hook that exits non-zero without an `error`
line is `command_failed`.

### Connecting in a terminal

`connect` asks for the values instead of reading JSON when stdin is a terminal
and neither `--json` nor `--endpoint` is given. It refuses an existing slug
without `--force`, turns the add-on on if it is off, and asks for each instance
setting that has no default and isn't optional, then the read-only and
read/write keys of an add-on that takes one per level. Secrets aren't echoed,
and spaces at either end of an answer are removed. Either key can be skipped
with Enter, but not both.

When the instance has an access level to choose, `connect` also asks
`Let the agent make changes? [y/N]`. Only `y` or `Y` means write; Enter means
read. With only a read-only key it isn't asked. With only a read/write key,
declining stores nothing. An add-on with a `connect` hook asks this before the
hook runs; the others ask after the [check](#checking-a-connection), with what
write access includes.

The last line says what was stored, for example
`caldav work is connected with read access.` An add-on with one access level
leaves the level out.

Optional settings and settings with a default aren't asked for; `connect` names
them just before that line. To set one, pass all the values as one JSON object on
stdin, which asks nothing. An add-on without an `mcp.instances` entry
(Bitwarden) takes JSON only.

### Checking a connection

For an add-on with an `mcp.instances` entry and no `instances.connect` hook,
`connect` tries the values before it stores them, and `check` does only that:

```sh
scripts/addon.sh check <short-id> --instance <slug> --json < values.json
```

Step `check` runs `docker compose run --rm --no-deps -T` on the `hermes`
service, so the request leaves from Hermes' networks with Hermes' certificate
trust, and Hermes may be stopped. In that container it fills the instance's URL
and headers as the bootstrap would, once per key given, sends MCP `initialize`
and `tools/list`, then calls the read tool `instances.check` names, if any. When
`instances.check` is a `check.py`, the script replaces those default requests:
only what it asks of the server is sent. Each request is sent once, redirects
aren't followed, and the run ends within 20 seconds. Keys reach the container on
stdin only. It was tried on Docker Desktop; Podman and Linux are untested.

A failure is one of the [shared error names](#rules-for-every-host-script) or
one in the manifest's `instances.errors`, exit 4, and nothing is stored. A
container that prints no result is `command_failed` with its log in `logTail`.
A URL, key or header value that can't be sent is `bad_input`: a URL whose host
or port can't be parsed, or a key or header value with a control character, a
character that isn't ASCII, or a space or line break at either end. `check` on
a slug that isn't stored, with nothing on stdin, is `not_found`; on an add-on
without a check, or a stored [endpoint instance](#endpoint-instances), it is
`bad_input`.

The `done` line carries the check's `result`, cleaned as a hook's is, and when
the check counted what write access includes, `writeIncludes`:

```json
{"phase":"done","id":"<short id>","action":"check","restart":[],"mcp":[],"result":{"version":"1.2.3"},"writeIncludes":[{"key":"locks","label":"locks","count":2}]}
```

In a terminal, `check` prints `Connected.`, then the result's `note` when the
check gives one, and a line with the counts above zero. `connect` and `access`
print the same before they ask about changes. A `note` is a short message that
holds no names from the person's data.

When the URL is on one of the add-on's own services and the add-on or that
service's gate is off, nothing can answer: `connect` stores the instance
unchecked and `done` has `"checked":false`.

### Changing access

```sh
scripts/addon.sh access <short-id> --instance <slug> read|write
```

The level goes in the instance's access setting when `mcp.instances.access`
names one. Otherwise it goes in the instance's `bind`: each profile of the
stored `bind`, or of `mcp.profiles` when there is none, at `ro` for `read` and
`rw` for `write`. `api-server` stays `ro`, and an endpoint instance gets it
only when its `bind` already names it. An endpoint instance always uses `bind`,
because its `access` setting records what the share allows.

A stored `bind` sets each profile's level, and the access setting can only
lower it. So `write` on an instance with an access setting and a stored `bind`
also raises each profile in the `bind` to `rw`, with `api-server` at `ro`.
`read` changes the setting alone and leaves the `bind`. No profile is added to
the `bind`.

These are refused with `bad_input` before the server is contacted: an add-on
with one access level (no access setting, no `writeTools` and no `{access}` in
its URL), `write` without the read/write key, `read` without the read-only key,
`write` on an instance shared with this stack read-only, and `write` when the
stored `bind` names no profile other than `api-server`. An unknown slug is
`not_found` (exit 2).

`write` first runs the [connection check](#checking-a-connection) on the stored
instance; an endpoint instance and an add-on with a `connect` hook have none.
On a terminal without `--json` it then shows what write access includes and
asks `Let the agent make changes? [y/N]`. Only `y` or `Y` goes on; anything
else exits 0 and changes nothing. With `--json`, or with no terminal on stdin,
`write` applies without asking. To show the counts before offering write
access, a client calls `check`, which returns the same `writeIncludes`. `read`
runs no check, so access can be lowered while the server is down.

The command then stores the level (step `register`) and reloads Hermes (step
`reload`), also when the instance already had that level. If the reload fails,
the level stays stored, Hermes still has the old tools, and the error message
says so; run the command again. The `done` line has `"action":"access"`, and
`result`, `writeIncludes` and `"checked":false` as `connect` does.

### Replacing an instance

`connect --force` on an existing slug runs the `connect` hook with `--replace`
after `--slug <slug>`. The hook checks the new values and replaces what it
stores for the instance only once its checks pass. `addon.sh` then rewrites the
instance from the new values alone: settings left out fall back to their
defaults, and stored secrets left out are deleted. If the hook fails, the old
instance stays as it was. If the reload fails after the rewrite, the new
values stay. The `done` line has `"replaced":true`. On an unknown slug,
`--force` is a plain `connect` and the hook gets no `--replace`.

### Endpoint instances

`connect --endpoint <url>` registers a share that another stack serves, such as
a Twenty workspace or an Actual budget a Circle member exposes through a
gateway listener. The add-on needs a `share` block. stdin is a JSON object with
`access` (`read` or `write`, default `read`), `trust` (`trusted` or
`untrusted`, default `trusted`), `bind` (optional, checked as `configure
--instance` checks it), `ro` (the read-only key) and `rw` (the read/write key,
required for `write`). Steps are `register` and `reload`; the add-on's
`connect` hook and its `check` step never run. The instance file holds
`endpoint`, `access`, `trust` and `bind` when given. A bad endpoint (not http
or https, a user name or password, a line break), a bad `bind`, a missing key
and an add-on without `share` are `bad_input`. An existing slug is `exists`;
`--force` replaces it and the `done` line has `"replaced":true`.

Where the keys go and what the entry sends depends on the manifest. With
`mcp.instances.auth` (Twenty), the keys go to `secrets/<slug>.<name>` as its
`secret` map names them, and the entry sends its `header` and `scheme`. With
`share.auth` instead (Actual, whose own budgets keep no key in the store), they
go to `secrets/<slug>.endpoint_ro` and `endpoint_rw`, and the entry sends
`share.auth`'s `header` and `scheme`: `Authorization: Bearer <key>` for Actual.
Each profile's level is its `bind` entry, or `mcp.profiles` without a `bind`,
and the stored `access` caps it: a `read` share sends `ro` everywhere. Actual's
profiles are `ro` in `mcp.profiles`, so a `write` share sends `rw` only to the
profiles its `bind` raises, as for the owner's own budgets.

The instance's MCP URL is the endpoint plus the query string of
`mcp.instances.url`; no path is appended. Twenty's `{setting:url}/mcp?mode=meta`
with `http://host.docker.internal:45123` gives
`http://host.docker.internal:45123?mode=meta`. The instance skips the settings
schema and the add-on's gate flags, and registers whether or not the add-on is
enabled: `disable` leaves it registered, `disconnect` removes it. `disconnect`
does not run `instances.disconnect`, since that belongs to the add-on's own
`connect`. `configure --instance` on an endpoint instance accepts only `trust`
and `bind`.

A shared instance never reaches cron or the unattended profile (`api-server`).
`cron_fence` fences the MCP name of every endpoint instance whatever
`permissions.cron` and the add-on's flag say, and `instances-plan` turns the
instance off on `api-server` unless its stored `bind` names that profile (and
then only at `ro`, as for any bind).

### Removing data

`remove --delete-data` refuses (`bad_input`) while the add-on is enabled.
`disable --purge` is `disable` followed by the same work, under one lock, with
one `done` line whose `action` is `disable`. Step `delete` does, in order:

1. `docker compose rm -f -s` for every service and one-shot.
2. `docker volume rm <project>_<volume>` for each volume in `data.volumes`
   that exists. The project is `COMPOSE_PROJECT_NAME` from the environment,
   then `.env`, else the directory name.
3. For each schema in `data.schemas`: `scripts/db.sh service-remove
   <schema> --yes`, which drops the schema `CASCADE`, everything role
   `svc_<schema>` owns and the role, then deletes
   `compose/postgres/services/<schema>.env`. When `postgres-db` isn't
   running, `docker compose up -d --wait postgres-db` starts it first and
   `docker compose stop postgres-db` stops it after, each a `delete` step
   with target `postgres-db`. A failed drop is `command_failed` with the
   schema as target.
4. Deletion of each `data.paths` directory, then `data/addons/<short-id>`.
   When a directory holds files of another user, as Twenty's Postgres leaves
   on Linux, a root container of the Hermes image with only that directory
   mounted empties it first.

A `data.paths` entry is `{"env": <NAME>, "default": "./data/..."}`. Its path
is the value of `NAME` from the environment, then `.env`, else the default,
made absolute against the repo root without resolving symlinks. A path stays,
reported as `{"phase":"setup","step":"delete","status":"done","kept":<path>,"reason":<text>}`,
when it:

- lies outside `./data` and `ASSISTANT_DATA_ROOT`, or is, or holds, either of them;
- is, holds or lies in stack data: `hermes`, `addons` or one of the user-data
  directories under either root, as written or after resolving symlinks;
- has a symlink between the data directory and itself;
- overlaps a path that another enabled add-on declares.

A symlink that is deleted is unlinked, never followed. A path with a control
character is refused.

### Compose project and profiles

`addon.sh` never sets or unsets `COMPOSE_PROJECT_NAME` or `COMPOSE_PROFILES`.
Every `docker compose` call, including both bootstraps, inherits the caller's
environment. `scripts/test-addon-cli.sh` checks this. The one exception to
the compose arguments is `list --json`, which adds `--profile '*'`.

After `disable`, a compose service the manifest's `uses` maps to is stopped unless
`docker compose config --services` still lists it. Only `neo4j` is mapped
today. That command applies the active profiles, so `disable` decides from the
caller's `COMPOSE_PROFILES` when it is exported, and from `.env` otherwise.
**A caller must not export a stale `COMPOSE_PROFILES`**: one that still
holds the profile `disable` just turned off keeps that service listed, and it
is not stopped.
