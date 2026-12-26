# Credentials

Website logins the agent signs in with from its browser. The seam is a credential backend
the agent calls over HTTP: the agent asks to fill a login into a page, and the backend writes
the value into the page itself. Passwords and TOTP codes never reach the model or the agent
process. Service configuration secrets, such as database passwords, are a different category;
see [secrets](secrets.md).

## Interface

A credential backend gives the agent's browser:

| Operation | What it does |
|---|---|
| List logins | Opaque handles with a label, the username, the origins the login is for, whether it has TOTP and `sign_in_only`, which tells the agent to use sign in because a fill is refused for that login. No values |
| Fill | Writes the password or a TOTP code for a handle into a field of a browser page, given the page's CDP target. Refuses a page whose origin isn't one of the login's. Returns whether it filled, the origin and redaction digests of the value, never the value |
| Sign in | Signs a handle in to its site in a browser the agent cannot reach, step by step, and hands the resulting session to a page of the agent's browser. Returns page snapshots without input values, and the handover's origin and cookie count. No value and no redaction digest |
| Request access | Records that the agent asked for a login it doesn't have, for a site and with a reason. The person approves outside the chat |
| Release | Drops a handle at once, so list and fill refuse it |
| Account state | Each account's mode and state (unlocked, locked, failing), so the agent can say why a fill isn't possible |

The redaction digests let the agent runtime scrub a filled value from anything the model would
later read, such as a page dump or a later browser call, without knowing the value.

Fill and sign-in differ in what the agent ends up holding. A fill puts the value in a page the
agent drives, so the digests are what keep it out of the model's reading; a sign-in keeps the value
on the backend's side, and the agent gets the site's session instead.

Unlocking an account that needs a person's master password happens on a channel the agent
can't reach. Scheduled runs get none of the credential tools.

On the agent side an add-on declares its backend in the manifest's `vaultBackend` block:
`name`, the agent plugin directory, the plugin's `toolset` and `tools`, and `profiles`, which
identities get it. `vault-plan` in [tools](tools.md#plans-for-the-agent-side) prints it for the
agent adapter, and `cron_fence_toolsets()` keeps the toolset out of scheduled runs. The names
`vault`, `op` and `bw` are reserved for the login backends Hermes ships.

## Current implementation

`bitwarden-broker`, built from `compose/bitwarden-broker/` and part of the Bitwarden add-on
(profile `bitwarden`). It reads logins through the `bw` CLI from one or more Bitwarden accounts
(cloud, self-hosted or the local Vaultwarden) and serves only the items in each account's agent
folder or collection. [Bitwarden](../bitwarden.md) covers accounts, modes, unlock and setup.

The broker runs in a container of its own on three internal networks: `credentials`, which carries
its API and which only `hermes` joins, `browser`, the route to the `web-browser` service's CDP
gateway, and `vault`, the route to the local Vaultwarden. `bitwarden-egress`, which only the broker
joins, is its route to Bitwarden's servers and, through `host.docker.internal`
(`extra_hosts: host-gateway`), to Boundary's relay on the host's loopback. It listens on
`0.0.0.0:8099` and every call must carry the bearer token in `<add-on data dir>/broker-api/api-token`, which `./scripts/vault.sh api-token` creates and
`hermes` mounts read-only at `/run/bitwarden/api-token`. Agent code can read that token, so
the guarantee that a value never reaches the agent rests on no route returning one; see
[Bitwarden](../bitwarden.md) and [SECURITY.md](../../SECURITY.md).

The add-on's `secrets/` folder (`<add-on data dir>/secrets`) holds each account's `client_id`, the
local account's API key and master password, the local Vaultwarden's CA certificate, and
Boundary's `boundary.url` and `boundary.token`, which let their holder run script in, and set
cookies for, pages in Boundary's browser. Two services mount
it: `bitwarden-broker` read-only, and `bitwarden-setup` read-write, a one-shot container the user
starts through `scripts/vault.sh` and `make` targets. `hermes` mounts only `broker-api/`.
`scripts/test-bitwarden-compose-config.py` fails if any other service mounts `secrets/`; a change
to that list is announced in the [changelog](../../CHANGELOG.md) before it ships.

A write names a browser provider, never an address: `browser` is a key of `BROWSER_PROVIDERS`,
which holds each provider's CDP endpoint (or the file its own client writes it to) and the file
holding the broker's token for it. `stack` is the `web-browser` service, `boundary` Boundary's
relay. The `boundary` entry's `hosts` limits the endpoint Boundary writes to `host.docker.internal`
or `host.containers.internal`; any other host reads as `cdp_unavailable`, so the token never leaves
for another address. An unknown name is refused with `unknown_browser`, and a provider that is not
running or has written no token yet reads as `cdp_unavailable`. Routes, from
`compose/bitwarden-broker/broker/server.py`:

| Route | Operation |
|---|---|
| `GET /items` | list logins; a handle is `bwbroker:<account slug>/<item id>` |
| `POST /fill` | `{handle, target_id, browser, field?, base?}`; `field` is `password` (default) or `totp`; `base` is the redaction base the gateway sends |
| `GET /requests`, `POST /requests` | pending and recent access requests; `{site, account?, reason?}` |
| `POST /signin/start` | `{handle, target_id, browser}`; opens the item's first URI in the signer and runs the automatic sequence. Returns the handover or a snapshot |
| `POST /signin/snapshot` | `{}`; the page's accessibility tree as role, name, text and a ref per actionable node, with the origin and no input values |
| `POST /signin/click` | `{ref}` |
| `POST /signin/type` | `{ref, text}`; agent text, refused on a password field |
| `POST /signin/fill` | `{ref, field}`; `field` is `password` or `totp`, written into a password or one-time-code field only |
| `POST /signin/finish` | `{target_id, browser}`; hands the session to that tab and ends the session |
| `POST /signin/cancel` | `{}` |
| `POST /release` | `{handle}` |
| `GET /accounts` | each account's slug, mode, scope, state, error class and retry time |
| `POST /sync` | sync every account now: `{synced: [slugs], busy?: [slugs]}`, where `busy` lists accounts the sync loop was already syncing. A call while another runs answers `{synced: false, reason: "busy"}`, and one soon after the last returns that result with `reason: "recent"` |
| `GET /health` | status, the signer's state (`ready`, `busy`, `sandbox_unavailable`, `down`), each account's state, and each refused account's file and cause |

The `/signin` routes drive a second container, `bitwarden-signin`, over a Unix socket in the
`bitwarden_signin` volume (mode 0600, mounted by the broker and the signer only). One session runs
at a time (`busy`), one action is bounded, and the session's Chromium and profile are destroyed on
finish, on cancel, on the idle timeout and on a restart. The signer scrubs every password and code the
session filled out of the snapshots it returns. The handover writes the item's cookies with
`Network.setCookies` and the page's storage entries as call arguments, after checking the target
tab's origin (`handover_refused` otherwise).

Error codes from `/fill`, `/release` and the `/signin` routes, from `post_fill` and `post_release`
in `server.py`, `signin.STATUS` and `bwcli.READ_STATUS`. Codes the signer returns pass through the
`/signin` routes unchanged, so those rows list `/signin/*`.

| Code | Status | Routes | Meaning |
|---|---|---|---|
| `invalid_field`, `invalid_base` | 400 | `/fill` | `field` or `base` is not one the broker takes |
| `unknown_browser` | 400 | `/fill`, `/signin/start`, `/signin/finish` | `browser` is not a provider name |
| `no_totp` | 400 | `/fill`, `/signin/start`, `/signin/fill` | the item has no authenticator key |
| `unknown_handle` | 404 | `/fill`, `/release`, `/signin/start`, `/signin/fill` | no such item, or it was released |
| `sign_in_only` | 409 | `/fill` | the item has no `agent-in-page-fill` custom field; use `/signin/start` |
| `no_password` | 422 | `/fill`, `/signin/start`, `/signin/fill` | the item has no password the account can read, even after a sync (an empty one counts). Not retryable: the item or its collection's Hide Passwords setting has to change |
| `account_locked` | 503 | `/fill`, `/signin/start`, `/signin/fill` | the account holding the item is locked or its sign-in was refused |
| `unavailable` | 503 | `/fill`, `/signin/*` | `bw` failed for another reason |
| `busy` | 409 | `/signin/*` | another sign-in session is running, or another call is in progress |
| `no_session` | 409 | `/signin/*` except `start` | no sign-in session is open |
| `stale_ref` | 409 | `/signin/*` | the ref is from an older snapshot |
| `handover_refused` | 409 | `/signin/finish` | the target tab is not on the item's origin |
| `origin_mismatch` | 403 | `/signin/*` | the sign-in page left the item's origins |
| `not_a_secret_field` | 422 | `/signin/*` | the ref is not a field that text or value may go into |
| `page_error` | 502 | `/signin/*` | the sign-in page failed, or the handover did; the session is ended |
| `timeout` | 504 | `/signin/*` | the step took too long; the session is ended |
| `signer_unavailable`, `sandbox_unavailable` | 503 | `/signin/*` | the signer is not running, or cannot start Chromium on this host |

A `/fill` that reached the page answers 200 with `filled` and an `error` that is null or one of
`target_not_found`, `origin_mismatch`, `no_field`, `write_unconfirmed`, `page_error` and
`cdp_unavailable` (from `cdp.py`).

`POST /requests` refuses a request with `invalid_site` (400), `invalid_reason` (400),
`unknown_account` (400) or, when too many requests are pending, `too_many` (429).

Any route can also answer `bad_request` (400), `unauthorized` (401),
`origin_refused` (403) for a request with an `Origin` header, `not_found` (404) for an unknown path,
`method_not_allowed` (405, or 501 for a method the server doesn't know), `too_large` (413 for the body,
414 for the URL, 431 for the headers) and `unsupported_media_type` (415) for a POST that isn't
`application/json`. `internal` (500) is an unexpected failure. The Unix socket below checks no
token, `Origin` or content type, so it never answers `unauthorized`, `origin_refused` or
`unsupported_media_type`.

Bodies are JSON objects of at most 64 KiB with no unknown or duplicate keys, and an error body is
`{"error": "<code>"}` with a fixed code (`already_saved` adds the existing item's `handle`). The access log records method, route, status and handle,
never bodies, item names or sites. `POST /unlock` and `POST /lock`, for accounts in `manual`
unlock mode, are served only on the Unix socket at `BITWARDEN_SYNC_SOCKET`, which is mode 600 and
not reachable from the `hermes` side (`python3 -m broker.unlock`). Both answer `unknown_account` (404)
for a slug that isn't a `manual` account. `/unlock` answers `wrong_password` (401), which leaves the
account locked, `login_failed` (503) when `bw` could not log in, and `unavailable` (503) when the
unlock failed for another reason.

`POST /save-login` is also served only there. It takes `{slug, origin, identifier, label, password,
replace?}` and stores a login item (username, password, the origin as its URI) in the account's
scope: the scope's folder, created if no folder has its name; the scope's collection with that
collection's organization; or no folder for `all`. The payload goes to `bw create item` on stdin.
It answers `{handle, created}`, with the `bwbroker:<slug>/<id>` handle. A login already in scope
with the same username and origin answers `already_saved` (409) with that item's `handle`, unless
`replace` is true, which sets that item's password with `bw edit item` and answers `created: false`.
A locked account is `account_locked` (503), an unknown slug `unknown_account` (404), any other `bw`
failure `unavailable` (503). Hermes never calls it: `scripts/vault.sh save-login` runs
`python3 -m broker.save_login`, for a client after its user approved a new login
([docs/bitwarden.md](../bitwarden.md#save-a-new-login-from-a-client)).

The Hermes side is the `bwbroker` plugin (`compose/hermes/plugins/bwbroker`), which registers the
`bwbroker` login backend for `browser_vault` and the `bitwarden_request_access` and
`bitwarden_release_access` tools on the default and `browser` profiles. The overlays
`patch-bitwarden-broker-fill.py` and `patch-digest-redaction.py` route a `bwbroker:` fill to the
broker and scrub filled values. See [agent](agent.md#browser-and-credential-fill).

These parts are specific to the current implementation and not part of the interface:

- The provider table (`BROWSER_PROVIDERS`), its names and the bearer token's path. The handover
  needs `Network.setCookies` and `Page.reload` on the credential client's connection. The browser
  contract refuses `Network.setCookies` to the agent client but not `Page.reload`; a provider has
  to allow both for the credential client (`compose/web-browser/gateway/rules.py` does). See [browser](browser.md).
- The two custom fields the sign-in reads from an item, `agent-in-page-fill` and
  `agent-signin-idp`, and `sign_in_only` in the item metadata.
- Where an account is defined: the add-on instance store (`instances/<slug>.json`, read directly
  by the broker), with each `client_id` in `secrets/<slug>/client_id`, and the local account in
  `broker/local-account.json`.
- The `bw` CLI, sync interval (`BITWARDEN_SYNC_MINUTES`) and idle lock
  (`BITWARDEN_IDLE_LOCK_MINUTES`).

## Consumers

| Consumer | Uses |
|---|---|
| Hermes, default and `browser` profiles | the plugin's tools and `browser_vault` fills through the broker |
| Boundary | `scripts/addon.sh connect` and `disconnect bitwarden` to add and remove accounts; see [Bitwarden](../bitwarden.md#boundary) |
