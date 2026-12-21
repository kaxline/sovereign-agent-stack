# Bitwarden

Hermes signs in to websites with logins kept in Bitwarden. A sidecar, `bitwarden-broker`, holds
each account's `bw` data, API key and session key. A second container, `bitwarden-signin`, runs the
browser the password is typed into, so the value never enters `hermes`; the broker hands the site's
session to the agent's tab afterwards (see [Sign-in](#sign-in)). An item marked
`agent-in-page-fill` keeps the older path, where the broker writes the value into the agent's own
page. The Hermes gateway lists metadata only (handle, label, username, origins, whether the item has
a TOTP key, whether it is `sign_in_only`) and never holds a value. The agent keeps the
`browser_vault_*` tools and the `browser-login` skill; Bitwarden logins appear in `browser_vault`
`list` with `bwbroker:` handles.

The add-on is on the `default` and `browser` profiles only. It is never on `api-server`. Cron jobs
get no Bitwarden logins and no fills; the two access tools stay out of cron's tool list unless a job
names the `bitwarden` toolset in its own `enabled_toolsets` (see
[What the agent can and cannot see](#what-the-agent-can-and-cannot-see)). These limits cover the
vault tools. Code the agent runs in `hermes` (`browser_exec`) can call the broker API on any
profile and in cron.

## Accounts and modes

Each Bitwarden account the broker signs in to is an instance in the add-on store,
`<data root>/addons/bitwarden/instances/<slug>.json` (`ASSISTANT_DATA_ROOT`, default `./data`). The
local account is the exception: `make vault-init` keeps it outside the store (see
[Local mode](#local-mode)). Several accounts can be configured at once.

| Mode | Server | Account made by | Command |
|---|---|---|---|
| `cloud` | bitwarden.com, US or EU | you | `make vault-add SLUG=personal MODE=cloud [REGION=eu]` |
| `selfhosted` | your Bitwarden or Vaultwarden at `URL` (HTTPS) | you | `make vault-add SLUG=home MODE=selfhosted URL=https://…` |
| `local` | Vaultwarden in this stack | `make vault-init` | `make vault-init` |

`make vault-add` asks for the account's personal API key (`client_id`, `client_secret`; web vault:
**Settings > Security > Keys > API key**) and, with stored unlock, the master password, in hidden
prompts on the host terminal. None of them is ever a command-line argument. It writes the instance
file (through `scripts/lib/addon_store.py`, with the manifest's validation) and `secrets/<slug>/`
under `BITWARDEN_HOST_DATA_DIR`, sets `BITWARDEN_ENABLED=1`, and offers to create the folder or
collection and choose its items (see [Setup and seeding](#setup-and-seeding)). With the broker
running it restarts the broker, which reads the instance store only when it starts, and reports what
the broker makes of the credentials. When Bitwarden refuses the API key or master password, it
removes what it wrote (with `FORCE=1`, it puts the previous instance file and secrets back). Without
a running broker the check happens at the next `make up`; `make doctor` shows the result.

Other options: `SCOPE=` (default `folder:Agent`), `UNLOCK=stored|manual` (default `stored`),
`FORCE=1` to replace an existing account. `make vault-remove SLUG=…` deletes the instance file,
its secrets and its `bw` data, and restarts the broker; the API key still exists in Bitwarden until
you revoke it there.

### Instance files

```json
{
  "mode": "cloud",
  "region": "eu",
  "scope": "folder:Agent",
  "unlock": "stored"
}
```

| Key | Values | Default |
|---|---|---|
| `mode` | `cloud` or `selfhosted` | required |
| `region` | `us` (vault.bitwarden.com) or `eu` (vault.bitwarden.eu); cloud only | `us` |
| `url` | your server's `https://` URL, with no user, query or fragment; selfhosted only, required there | |
| `scope` | `folder:<name>`, `collection:<id>` or `all` | `folder:Agent` |
| `unlock` | `stored` or `manual` | `manual` |

The slug is the file name without `.json`: a lowercase letter, then up to 30 of `a-z`, `0-9` and
`-`, the add-on store's rule. `local` is reserved for `make vault-init`. The broker ignores keys it
does not know. `scripts/addon.sh` and `make vault-add` write these files; the broker and
`bitwarden-setup` mount `instances/` (the broker read-only). An account the broker cannot load is
refused on its own, and the others still load. Its cause is one of:

- `bad_file`: the file is not a JSON object or cannot be read, or a value is wrong
  (`"unlock": "auto"`, a selfhosted account without `url`). The message names the setting.
- `bad_slug`: the file name breaks the slug rule, or is `local.json`.
- `missing_client_id`: `secrets/<slug>/client_id` is missing or empty. Connect the account again.

Credentials never go in this file. The API key and, with stored unlock, the master password are
`client_id`, `client_secret` and `master_password` in `secrets/<slug>/`, mode 600. The manifest marks all three `transient`, so the add-on store never
holds them. Only the broker (read-only) and `bitwarden-setup` mount that folder.

### Scope

`scope` decides which items the agent can reach through an account.

- `folder:<name>` works on a personal account with no organization. The broker lists and fills
  only items in that folder. Bitwarden does not enforce this: the broker holds a key that decrypts
  the whole vault.
- `collection:<id>` is for an organization. The account is then a separate member account
  (for example `agent@…`) that the organization grants only that collection, so Bitwarden
  enforces the scope and the broker never holds a key to anything else. Use this wherever you have
  an organization. Local mode is set up this way.
- `all` lets the agent reach every item. `make vault-add SCOPE=all` refuses it unless you also
  set `CONFIRM_SCOPE_ALL=1`, and `make doctor` warns while any account uses it.

An item is listed only when it has at least one `http` or `https` URI whose match type is not
"Never". Its origins are those URIs, normalized as Hermes normalizes origins, and a fill runs only
on one of them.

### Unlock

- `stored`: the broker unlocks with the stored master password at start and again after any lock,
  so the logins work in every session on `default` and `browser` with no prompt. The session key
  stays in the broker's memory.
- `manual`: no master password is stored. `make vault-unlock SLUG=…` asks for it in a hidden prompt
  and hands it to the broker over a Unix socket in `/run/bitwarden-sync`, a tmpfs only the broker
  mounts, through `docker compose exec`. The broker uses it for one `bw unlock` and drops it. The account stays unlocked until the
  broker restarts, `make vault-lock SLUG=…`, or `BITWARDEN_IDLE_LOCK_MINUTES` without a fill or
  unlock (default 0, never). While it is locked its items are not listed, and `browser_vault` `list`
  carries `"bitwarden": {"locked": ["<slug>"], "unlock": "make vault-unlock SLUG=<slug>"}`. The
  broker has a container and networks of its own, so recreating or restarting `hermes` leaves it
  running and its accounts unlocked. Restarting the broker itself locks every `manual` account
  again.

A `manual` account is signed in with its API key (`bw login --apikey`) each time the broker starts,
and stays locked. `bw` keeps its login across broker restarts, so that sign-in checks a `manual`
account's API key only the first time and does not catch a key revoked later. `GET /accounts` reports `logged_in` and, after a rate limit, `retry_after` (whole seconds).

With `stored` on a personal account (`folder:` scope), the broker holds a password that opens your
whole vault, and the scope only limits what it lists and fills. `make vault-add` says so before it
writes the password. A `collection:` scope with a member account avoids this.

## Local mode

`make vault-init` sets up a Vaultwarden in this stack, re-runnably:

1. Generates a private CA and a server certificate for `vaultwarden.vault.internal` and `vaultwarden.localhost`, and a random
   Vaultwarden admin token with its Argon2id hash, in `local/` under `BITWARDEN_HOST_DATA_DIR`.
   Sets `BITWARDEN_LOCAL_ENABLED=1` and starts `vaultwarden` and `vaultwarden-tls` (profile `vault`).
2. Registers the agent account `agent@vault.localhost` with a generated master password and stores
   that password and the account's API key in `secrets/local/`.
3. Creates the organization "Assistant" with the collection "Agent" and writes the local account:
   `broker/local-account.json` (`{"scope": "collection:<Agent>"}`, mode 600) and
   `secrets/local/client_id`. The broker loads it as mode `local` with stored unlock. It stays out
   of the add-on instance store, so Boundary cannot disconnect it; `status --json` lists it.
4. Invites your address (`VAULT_OWNER_EMAIL`, or asked) as an Owner, prints how to trust the local
   CA in your browser (below) and the web vault's address. Register there with that address and a master password you choose; the stack never
   sees or stores it. Sign-ups are otherwise off.
5. Waits up to 10 minutes for you to register, then confirms you in the organization. If you have
   not registered by then it stops; `make vault-init` again picks up from this step.
6. Asks for your master password once, in `bitwarden-setup`, to change the agent account to the
   User role with Manage on "Agent". From then on you own the
   organization and Bitwarden enforces the agent's scope.

Each finished step is recorded in `local/state`. When local mode is set up but
`broker/local-account.json` or `secrets/local/client_id` is missing, `make vault-init` writes them
again from `local/state` without signing in. `make vault-init` then sets `BITWARDEN_ENABLED=1`;
run `make up`. It starts the broker and asks the running gateway to reload its plugins, without
recreating `hermes`; new sessions on `default` and `browser` get the Bitwarden tools. `make vault-open` opens the web vault at
`https://vaultwarden.localhost:8222` (`VAULTWARDEN_PORT`).

The web vault and `bw` both refuse servers that are not HTTPS, `localhost` included, so Vaultwarden
is reached only through `vaultwarden-tls`, an nginx sidecar: the broker and `bitwarden-setup` as
`https://vaultwarden.vault.internal`, trusting the private CA through `NODE_EXTRA_CA_CERTS`, and
your browser as `https://vaultwarden.localhost:8222` on `127.0.0.1`. The name is the vault's own
because cookies ignore ports: on bare `localhost` the vault would share a cookie jar with every other
app on `localhost`. On macOS 26.6 the system resolver, which Safari uses, answers `*.localhost` with
the loopback address, so no `/etc/hosts` entry is needed. `make vault-init` checks, and where the name
does not resolve to this machine it prints the line to add:

```bash
echo '127.0.0.1 vaultwarden.localhost' | sudo tee -a /etc/hosts
```

Your browser needs to trust the CA once, before you register. On macOS:

```bash
security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db data/addons/bitwarden/secrets/local/tls/ca.crt
```

That covers Safari, Chrome and other browsers that use the keychain; Firefox imports the file under
Settings > Privacy & Security > View Certificates > Authorities. The CA's name constraint limits
it to `vaultwarden.vault.internal`, `vaultwarden.localhost` and their subdomains, so trusting it
lets nothing but the holder of `local/tls/ca.key` impersonate those names.

A CA whose name constraint permits any other names, such as one made for bare `localhost`, is
refused by `bitwarden-setup tls`. Replace it with
`docker compose --profile bitwarden-tools run --rm bitwarden-setup tls --rotate`, restart
`vaultwarden-tls` and `bitwarden-broker`, and trust the new `ca.crt`.

The server certificate is valid for 825 days and the CA for 10 years. To renew the server
certificate, remove `server.crt` and `server.key` from `local/tls/server/`, run
`docker compose --profile bitwarden-tools run --rm bitwarden-setup tls`, which issues a new pair from
the existing CA, then `docker compose restart vaultwarden-tls`.

Vaultwarden allows 10 password logins a minute from one client IP. `make vault-init` signs in once
for the API and once for `bw`; on a 429 it waits a minute and tries once more. Re-running it several
times in a row can still hit the limit; wait a minute.

**The local Vaultwarden holds what you store in local mode, and nothing else has a copy unless you
back it up** with `scripts/vault.sh backup DIR` (see [Backup and restore](#backup-and-restore)).

Setting `BITWARDEN_LOCAL_ENABLED=0` and running `make up` stops Vaultwarden. The local account
stays, the broker reports it as `offline`, and `make doctor` notes it.

## Setup and seeding

Creating the agent's folder or collection, moving items into it and changing the agent account's
role need your own vault key, which the broker does not hold in `collection` mode. These steps run
in `bitwarden-setup`, a one-shot container from the broker's image. It listens on no port, shares
no volume with `hermes`, and shares only the internal `vault` network with it, its route to the
local Vaultwarden. It asks for your email and master password on the host terminal (three tries; after
three wrong passwords it exits with nothing changed), unlocks your account into a new folder under
`/tmp`, does its work, and runs `bw lock` and `bw logout` on every exit, Ctrl-C included. A second
Ctrl-C during that cleanup can stop `bw logout` before the server hears it, which leaves a `bw`
device session on your account until you remove it in the web vault.
`make vault-init` and `make vault-add` use it. Its output shows item names,
usernames and URIs, never a password, TOTP key or note.

| Mode and scope | Setup creates | Left to you |
|---|---|---|
| `local` | everything in [Local mode](#local-mode) | registering in the web vault |
| `cloud` or `selfhosted`, `folder:` | the folder | nothing |
| `cloud` or `selfhosted`, `collection:` | the collection in your organization, the agent member's invite, and Manage access on the collection | signing up the agent account, and creating the organization if there is none |

For a `collection:` scope your account needs admin rights in the organization. When setup cannot use
the organization API it prints the web vault steps instead.

After creating the space, setup asks which sites the agent should be able to sign in to. For each
site it lists the login items in your vault whose URI host matches, with name, username and URI, and
moves the ones you pick. **A move into an organization collection transfers the item from your
personal vault to the organization**, and every member with access to the collection can see it.
Setup says so before the first such move.

## Sign-in

`bitwarden-signin` holds a Chromium of its own in a container the agent cannot reach. The broker
hands it the password or the current one-time code at the moment it is written into a field, and
takes it back; the agent drives that browser through fixed actions that return page snapshots and
never a value. When the site is signed in, the broker copies that page's cookies and storage into
the agent's tab and the signer kills its Chromium.

The agent's side is `browser_vault`: `sign_in` with the handle, then `signin_snapshot`,
`signin_click`, `signin_type`, `signin_fill`, `signin_finish` and `signin_cancel`. The
`browser-login` skill gives the order. `sign_in` finds the site's login page in the signer's
browser, types the username, fills the password and, when the site asks for a code and the item has
an authenticator key, the code, and submits. Where it cannot carry on it returns the page as a
snapshot — role, name, visible text and a ref per actionable node, no input values — and the agent
continues a step at a time. `signin_fill` is the only action that writes a password or a code, and
only into a password field or a one-time-code field; `signin_type` refuses a password field.

When a site splits the code into one-character boxes, `enter_code` in the agent's tab and
`signin_fill` in the signer apply one rule. The boxes must be a run of at least two visible, enabled
one-character inputs, next to each other among one form's inputs, with no fewer boxes than the code
has characters. The first boxes take one character each and any further boxes stay empty; a hidden
box ends the run. `enter_code` takes the first such run on the page. `signin_fill` takes the run
that starts at the box the agent names and refuses any other box with `not_a_secret_field`. A
one-character box never takes the whole code: where no run fits, `enter_code` writes the code into
the best code field that is not a box, or fails with `no_field`. The layouts both sides are tested
against are in `scripts/lib/otp_box_cases.py`.

### Which page the signer opens

A login is usually saved the first time someone sees a login screen, so the item's URI is often an
invitation, a password reset or a deep link that opens no form. `sign_in` therefore treats the URI
as evidence about the site, not an instruction about the page: it tries the item's reusable URIs in
stored order, then the site root, which most applications redirect to their own login page, then
`/login`, `/signin`, `/sign-in`, `/auth/login` and `/users/sign_in`. It keeps the first page whose
snapshot holds a password field or an identifier field, at most six pages in all, and every one on
an origin the item allows.

A URI that looks single-use is never opened, because navigating to one can spend it: a path segment
naming an invitation, reset, activation, verification, confirmation or magic link, an opaque path
segment of 20 characters or more, a query parameter named for a token, or a long opaque fragment. A
plain query does not count — `/login?next=/home` is an ordinary login page.

When no candidate holds a login form, `sign_in` returns the last page as a snapshot rather than an
error, and the agent carries on with `signin_click` and the rest.

Open the login page in the agent's own browser first. The session is handed to that tab at the
end, so `sign_in` refuses with `no_page`, before it opens a session at all, when no tab of the
task is on the item's first origin. Without that check the signer would type the password into the
live site and the handover would refuse the finished session.

As built:

- One session at a time for the whole stack; a second `sign_in` gets `busy`. Chromium starts with a
  fresh profile in a tmpfs when a session opens, and is killed, with its profile deleted, on finish,
  on cancel, after `BITWARDEN_SIGNIN_IDLE_MINUTES` without an action, and when the broker or the
  signer restarts. One action is bounded by `BITWARDEN_SIGNIN_ACTION_SECONDS`.
- Every action refuses with `origin_mismatch` unless the page is on one of the item's origins or one
  of its `agent-signin-idp` origins. A fill and the handover need an item origin; an IdP origin is
  not enough.
- A page that needs you — a CAPTCHA, a link sent by email, a new-device check — ends the attempt.
  The skill tells the agent to cancel the session and say so.
- Cron turns get no sign-in: all seven actions answer as though the handle were unknown, whether or
  not a job names the `bitwarden` toolset.
- The signer never starts Chromium with `--no-sandbox`. Where its namespace sandbox cannot start,
  the signer reports `sandbox_unavailable` and refuses every session; items marked
  `agent-in-page-fill` can still be filled, and nothing else can be signed in.

### Vault freshness

`bw` reads a local copy of the vault, so a change you make in Bitwarden — a new login, a changed
password, a collection permission — reaches the agent only after a `bw sync`. The broker syncs each
unlocked account every `BITWARDEN_SYNC_MINUTES` (10 by default), and two paths sync sooner:

- Listing items syncs first when the local copy is at least `BITWARDEN_ITEMS_SYNC_SECONDS` old
  (60 by default). The agent reads that listing once per turn, so a login you have just added is
  there rather than up to ten minutes later. A listing inside the interval uses the copy it has.
- A read that finds no password for the item syncs that account once and reads again, then
  refuses with `no_password` if there is still none. Both `sign_in` and in-page `fill` do this.

`make vault-sync` syncs every account now.

A `no_password` refusal means the agent's own Bitwarden account cannot read that item's password,
and that a retry will not change it. Two causes: the item has no password saved, or it is in an
organization collection the agent's account holds with **Hide Passwords** ticked, which returns the
item and its username but not the password. The broker signs in as an API-key user, so check that
user's or group's access entry on the collection.

### The two custom fields

Two optional custom fields on a Bitwarden login change what the agent may do with it.

| Field | Type | Effect |
|---|---|---|
| `agent-in-page-fill` | boolean, `true` | `browser_vault` `fill` and `enter_code` write the value into the agent's own tab, as before this version. Without the field both refuse with `sign_in_only`, and `sign_in` is the only way in |
| `agent-signin-idp` | text, origins separated by commas | Origins the sign-in may also visit, for a redirect to an identity provider (`https://accounts.example-sso.com`). Nothing is filled and no session is handed over on them |

`browser_vault` `list` carries `sign_in_only: true` for every item without `agent-in-page-fill`, so
the agent picks the right action before it opens anything.

No item in an existing vault has `agent-in-page-fill`, so after upgrading, every Bitwarden login is
signed in through the signer until you add the field to the ones you want filled in the page.

### What the handover carries

On `signin_finish`, and at the end of a `sign_in` that finished the form itself:

1. The signer keeps the cookies whose domain is the host of an item origin, or a parent domain of
   that host for a domain cookie. Cookies on an IdP origin stay in the signer.
2. It reads the top-level page's `localStorage` and `sessionStorage` when that page is on an item
   origin.
3. The broker checks the agent tab's origin and refuses with `handover_refused` unless it is an item
   origin. The session stays open then, so the agent can open the page and finish again.
4. It writes the cookies with `Network.setCookies` and the storage entries as arguments of a
   function call on the page, never as source, and reloads the tab.

The result is `{done: true, origin, cookies: <count>}`. A site that binds its session to an IP
address or a device key shows its login page again after the reload. The skill tells the agent to
report that the site refused the handover and stop, with no retry.

### The signer's container

- Its own network, `signin`, which no other service joins. **That network has unrestricted egress**:
  from it, a page reaches the internet and anything else routable from this host, your LAN included.
  A hostile sign-in page runs there. The container listens on no network interface; its only inbound
  path is the Unix socket in the `bitwarden_signin` volume, mode 0600, which only it and the broker
  mount.
- `read_only: true`, every capability dropped, `no-new-privileges`, `mem_limit: 768m`, a 512 MB
  tmpfs at `/tmp` that holds the per-session Chromium profile, and the host user
  (`HERMES_UID:HERMES_GID`).
- `compose/bitwarden-signin/seccomp.json`, Docker's default profile with two changes, because the
  default blocks the user namespace Chromium's sandbox needs: `clone` and `unshare` are allowed for
  the namespace flag sets the sandbox uses, and `chroot` no longer needs `CAP_SYS_CHROOT`. The
  kernel still refuses both outside a user namespace the process itself created. On s390 and s390x
  the sandbox does not start and the signer reports `sandbox_unavailable`.
- Before a snapshot leaves the signer it is scrubbed for every password and code `signin_fill` wrote
  in this session, in the five encodings the digest redaction uses (raw, base64, hex, percent-encoded
  and reversed) with and without CR and LF; a match becomes `«redacted-vault-secret»`. Text the agent
  sent with `signin_type` is its own and is not scrubbed. Sign-in returns no redaction digests.
- The image is built `FROM` the pinned Hermes image, so its Chromium build and user agent match the
  agent's browser. A Hermes bump rebuilds it: `make hermes-upgrade` runs that build while
  `BITWARDEN_ENABLED=1`.

## Access requests

The agent cannot add an item to its own scope: a request to "move my bank login into your vault"
could come from a page or a message the agent reads, not from you. So it asks, and you approve
outside the chat.

### Requesting

When `browser_vault` `list` has no login for a site, the agent calls
`bitwarden_request_access(site, reason, account?)`. The broker records the request in
`broker/requests.json` and the result says it is pending and how you approve it. The result never
says whether a matching item exists outside the agent's scope. `site` must be a hostname with at
least one dot, or a URL with one (a single label such as `com` would cover every host under it);
`reason` loses control characters and is cut to 200 characters, and you always see it labelled as
the agent's text. A repeat of a pending request returns the same request. At most 10 requests are
pending at a time, and requests are dropped after 7 days. `make vault-requests` lists them.

### Approving

Move the item into the agent's folder or collection in any Bitwarden app. The broker's next sync
(every `BITWARDEN_SYNC_MINUTES`, or `make vault-sync`) picks it up and marks a pending request for
that host done. The broker runs one `make vault-sync` at a time and at most one every 30 s; a call
inside that interval gets the last result back.

### Releasing

`bitwarden_release_access(handle)` takes an item out of the agent's use on the agent's word alone,
since narrowing access is safe whoever asks. The broker adds the handle to `broker/denylist.json`
and stops listing and filling it at once. It does not move the item: it stays in the agent's folder
or collection until you move it out in a Bitwarden app, and the agent gets it back only through a
new request that you approve by moving it in again.

A denylist entry is dropped at the first sync that no longer finds the item in scope, so moving it
back into scope later lists it again. Requests and denylist entries survive broker restarts.

With a `collection:` scope, an item that was only in the agent's collection becomes an unassigned
organization item when you take it out, which only Owners and Admins see. List those, then file
them in the web vault:
`docker compose --profile bitwarden-tools run --rm bitwarden-setup list-unassigned --slug <slug> --email <you>`.

## Boundary

Boundary adds and removes accounts and reads their state through `scripts/vault.sh` and
`scripts/addon.sh`. Output and exit codes follow [JSON lines](extending.md#json-lines): with
`--json` stdout carries JSON lines ending in one `done` or `error` line, and everything else goes
to stderr. No command takes the API key or master password as an argument. Add reads
`{mode, region, url, scope, unlock, client_id, client_secret, master_password}` from stdin, and
unlock reads `{master_password}`.

| Command | Output |
|---|---|
| `status --json` | One `done` line. `accounts` has one row per account (each instance file, and `local`), sorted by slug: `slug`, `mode`, `scope`, `unlock`, `state`, `error`, `retry_after`. A refused account's row is `file`, `slug`, `state`, `error` instead. `signer` carries the sign-in signer's state |
| `unlock --slug S --json` | `{"phase":"done"}`, or an error line; one attempt, no prompt |
| `lock --slug S --json` | `{"phase":"done"}`, or an error line |
| `sync --json` | `done` with the broker's reply: `synced` (slugs), and `busy` or `reason` (`busy`, `recent`) when set |
| `requests --json` | `done` with `pending` and `recent` (below) |
| `prepare --json` | `{"phase":"done"}` once the folders and the API token exist |
| `add --json`, `remove --json` | `setup` lines, then `done` with `account` and `message` |
| `save-login --account S --handle H --origin O --identifier I [--profile P] [--replace] --json` | `done` with `account`, `origin`, `identifier`, `handle` (`bwbroker:S/<id>`) and `created`; see below |

`add --json` refuses an existing slug with `exists`. `add --replace --json`, which `addon.sh
connect --force` runs, replaces the account: the old instance file and secrets stay as backups
until the new key signs in, and a failed check puts them back and says so in the error message.

The signer's state is `ready`, `busy`, `sandbox_unavailable`, or `down` when the broker is not
running or does not answer for it.

`state` is `unlocked`, `locked`, `offline`, `error` (passed through from the broker) or `refused`;
`locked` is a normal state for a `manual` account. `error` is `login_refused`, `server_unreachable`,
`rate_limited`, `unknown`, `not_loaded` (the running broker has not read that instance; `make up`),
`broker_down` (the broker is not running) or null. With `refused` it is `bad_file`, `bad_slug` or
`missing_client_id` (see [Instance files](#instance-files)); `file` is the instance file's name, or
`broker/local-account.json`, and `slug` is null when the file name breaks the slug rule or is
`local.json`. `retry_after` is whole seconds or null.

`requests --json` lists these fields:

- `pending[]`: `request_id`, `account`, `site`, `reason` (the agent's text), `created` (Unix seconds)

`status` reports `broker_down` per account and exits 0 when the broker is not running. Every
other command that needs the broker ends with a `broker_down` error and exit 4. Errors use the
shared names and exit codes in [JSON lines](extending.md#json-lines); `vault.sh` adds these, both
with exit 4:

| Error | Meaning |
|---|---|
| `broker_down` | The broker is not running |
| `rate_limited` | Bitwarden is limiting sign-ins. The line carries `retryAfter` (whole seconds) when the broker knows it |

An unknown command or option, and `--json` on a command without it, is a `bad_input` error.

`addon.sh connect bitwarden --instance S --json` runs `vault.sh add --json` and `disconnect` runs
`vault.sh remove --json`. `addon.sh` writes the instance file only after the hook, and the broker
needs it at the restart, so `vault.sh add` writes it first (through `scripts/lib/addon_store.py`),
with the client_id and the other secrets, restarts the broker and keeps the account only when the
broker signs in: unlocked for `stored`, locked and signed in for `manual`. Otherwise it removes
what it wrote, the instance file included, and ends with an error line; `addon.sh` then writes
nothing. After a sign-in, `addon.sh` writes the same values again. `vault.sh remove` deletes the
secrets and moves the instance file aside before it restarts the broker, then deletes it. Connect
restarts the broker, and disconnect restarts it when it is running; a restart locks the other
`manual` accounts, and the done message names them. When disconnect's restart fails, it ends with
`command_failed` and the instance file goes back, so the store still lists the account. A retried
disconnect finds the secrets gone, restarts the broker and ends with `done`, which drops the store
entry. `vault.sh` never calls `addon.sh`.


### Save a new login from a client

When `browser_vault` `create_login` stores a login, Hermes keeps it in the profile's local vault
and the dashboard socket sends the client `vault.login_created` with its `handle` and `profile`
([docs/hermes.md](hermes.md)). After the person chooses to keep it in Bitwarden too, the client runs:

```bash
scripts/vault.sh save-login --account personal --handle vault_0123456789ab \
  --origin https://new.example.com --identifier sam@example.com --profile default --json
```

The command reads the login out of that profile's local vault in `hermes` and pipes it into
`python3 -m broker.save_login` in the broker, which stores it in the account's scope over the
broker's Unix socket ([credentials contract](contracts/credentials.md)). `--origin` and
`--identifier` are the values from `vault.login_created`, which the card showed: agent code can
rewrite the local vault between the card and the save, so a login that no longer matches them is
refused with `login_changed` before anything is sent. The password is never in
an argument, the command's output or a log. Hermes has no way to start a save: the broker serves
`/save-login` only on its Unix socket, which the agent can't reach.

The item is a login with the identifier as its username and the sign-up page's origin as its URI,
named after the login's label. It goes into the scope's folder (created if missing), the scope's
collection, or no folder for `all`. Error codes besides those in [JSON lines](extending.md#json-lines):

| Code | Meaning |
|---|---|
| `unknown_handle` | the profile's local vault has no login with that handle |
| `account_locked` | the account is locked: `make vault-unlock SLUG=<slug>` for a manual one |
| `already_saved` | the account already has a login for that username and origin; the error line carries its `handle`. `--replace` sets that login's password instead, for a site that rejected the first one |
| `not_found` | no such account in the add-on store or the broker |
| `broker_down` | the broker isn't running; nothing was read from the local vault |
| `command_failed` | `hermes` isn't running, or the local vault couldn't be read |
| `login_changed` | the local login's origin or identifier no longer matches `--origin` and `--identifier`; nothing was saved |
| `unavailable` | `bw` failed for another reason, or the broker didn't answer. The login may have been saved: a retry answers `already_saved` if it was |

## What the agent can and cannot see

In a sign-in, the password and the one-time code are written in the signer's browser, in a
container the agent has no route to. They do not enter `hermes`: not the agent's Chromium, not
gateway memory, not a tool result, not a file. The agent's actions return snapshots without input
values, scrubbed for every password and code the session filled, and the sign-in path returns no
redaction digests.

What the agent does get is the site's session: the cookies and the `localStorage` and
`sessionStorage` entries the handover writes into its tab. Agent code can read all of it, send it
anywhere and keep using it after the turn, so a sign-in gives the agent the account for as long as
that session lives. The guarantee covers the password and the TOTP secret, not the session. Cookies
on an identity provider's origin are not handed over: they stay in the signer and die with its
Chromium.

Three things keep their older exposure:

- **An item marked `agent-in-page-fill`.** The broker writes the value into the agent's own tab, so
  code the agent writes can read the field, and page script can send the value elsewhere. Origin
  binding limits which pages that happens on, and digest redaction removes the value and four
  encodings of it from what the model sees; neither stops the page. The broker cannot tell
  browser-harness's Chromium from a CDP endpoint that agent code starts on the same loopback and
  that reports any URL it likes, so this exposure does not depend on the agent reaching the real
  site: the origin check keeps fills off the wrong page, not the value from agent code. Mark only
  logins you are willing to have used that way.
- **Sign-up.** `create_login` and `capture_secret` generate the password in the agent's page
  (`browser-signup`), which this does not change.
- **A site the signer cannot finish.** When the agent has to take over at a CAPTCHA or an emailed
  link, the sign-in is cancelled and you sign in yourself; nothing is filled anywhere.

Redaction, for an `agent-in-page-fill` item, works without the value. For each fill the broker
returns, for the raw value, its
standard base64, hex, percent-encoded and reversed forms (and the same forms of the value with CR
and LF removed), each form's length, the low 20 bits of its Rabin-Karp fingerprint and an
HMAC-SHA256 under a fresh key.
The gateway replaces any matching window in tool output with `«redacted-vault-secret»`, and replaces
the whole text with `«redaction failed»` if the scrub itself fails. The entries live in gateway
memory per profile and clear with Hermes' own vault redaction values. Whoever holds an entry (code
reading gateway memory, or any caller of the broker's `/fill`) can test guesses against its HMACs
offline, so a short or guessable value is recoverable from it; keep such passwords out of the
agent's scope. The fingerprints are truncated because a full one is linear in the value's bytes
and, with the base in the entry, lets lattice reduction solve for a random password. At 20 bits
the entry alone does not determine a long random value.

Other limits, as built:

- The broker's API is on the internal `credentials` network, which only `hermes` joins
  (`http://bitwarden-broker:8099`), and every call must carry the bearer token in
  `<add-on data dir>/broker-api/api-token`. `hermes` mounts that one folder read-only, so agent
  code in `hermes` can read the token and call the API, which is why no route returns a value;
  `hermes-worker` and other containers reach neither the network nor the token. The broker's own
  route out is `bitwarden-egress`, which no other service joins: it reaches Bitwarden's servers and
  the host (`host.docker.internal`), where Boundary's relay listens. The API also
  refuses any request with an `Origin` header and a POST whose `Content-Type` is not
  `application/json`, so a web page in the agent's browser cannot call it.
- A fill names a browser by provider name, and the broker holds each provider's endpoint and its
  own token for it, so agent code cannot send a fill to an endpoint of its own. What it can still
  do is read a filled field through CDP in the browser it shares with the fill; see "What the
  agent can and cannot see".
- The `/signin` routes are on that same API, so code the agent runs in `hermes` can start a
  sign-in itself, in cron as well, and have the session written into a tab it names. It gets no
  password or code that way: the values go to the signer and no route returns one. The cron fence
  on the seven `browser_vault` sign-in actions is in the tool, not in the broker.
- While a session is open, the signer holds the values written in it (to scrub them from snapshots)
  and the site's cookies. A renderer exploit on the sign-in page is what the container, the
  dropped capabilities, the read-only root and Chromium's own sandbox stand against. The values and
  the profile go when the session ends.
- A TOTP fill's redaction entry is in the `/fill` response, so whoever gets that response can
  recover the 6-digit code from it by trying all of them. The code is valid only for its time step.
- If the broker writes the page but its `/fill` reply is lost (a timeout), no redaction entry is
  registered, and the value is not scrubbed from later output.
- A login form inside a cross-origin iframe is not found. The fill returns "No password field on
  the current page".
- Cron turns list no Bitwarden logins and refuse fills, including subagents a cron job starts with
  `delegate_task`. The `bitwarden` toolset is kept out of cron's tool list, but a job that names it
  in its own `enabled_toolsets` still gets `bitwarden_request_access` and
  `bitwarden_release_access`; the backend still lists and fills nothing there. A subagent that a
  chat starts is not a cron turn and gets the logins as the chat does. These limits cover the vault
  tools. Code the agent runs in `hermes` (`browser_exec`) can call the broker API on any profile
  and in cron, `api-server` included.
- `browser_vault` `save_login` and `create_login` save into Hermes' own local vault, never into
  Bitwarden. Add Bitwarden logins in Bitwarden, have the agent ask with `bitwarden_request_access`,
  or have a client copy a new login over with `vault.sh save-login` (below).
- On a cloud personal account `bw get totp` needs Premium. Without it, `browser_vault` `enter_code`
  answers that the login has no authenticator key, and the agent asks you for the code.
- `make vault-init` and `vault-add` sign in to your own account with email and master
  password. Two-step login, bitwarden.com's new-device verification and accounts set to Argon2id are
  not handled: the sign-in or the organization API calls fail, and setup prints the web vault steps
  where it can. The organization steps have been run against Vaultwarden only.

## Settings

| Variable | Default | Effect |
|---|---|---|
| `BITWARDEN_ENABLED` | `0` | Starts the broker (profile `bitwarden`) and registers the backend on `default` and `browser` |
| `BITWARDEN_LOCAL_ENABLED` | `0` | Starts `vaultwarden` and `vaultwarden-tls` (profile `vault`). `make vault-init` sets it |
| `BITWARDEN_SYNC_MINUTES` | `10` | `bw sync` interval per unlocked account; must be above 0 or the broker does not start |
| `BITWARDEN_ITEMS_SYNC_SECONDS` | `60` | Listing items syncs first when the local vault copy is at least this old; 0 syncs on every listing |
| `BITWARDEN_IDLE_LOCK_MINUTES` | `0` | Lock `manual` accounts after this long without a fill or unlock; 0 never |
| `BITWARDEN_SIGNIN_IDLE_MINUTES` | `5` | End a sign-in session, and kill its Chromium, after this long with no action |
| `BITWARDEN_SIGNIN_ACTION_SECONDS` | `30` | Bound on one sign-in action; a longer one gets `timeout` and the session ends |
| `BITWARDEN_HOST_DATA_DIR` | `./data/addons/bitwarden` | `bw/`, `broker/`, `secrets/`, `local/` and `vaultwarden/`. Not moved by `ASSISTANT_DATA_ROOT` |
| `VAULTWARDEN_PORT` | `8222` | Web vault HTTPS port on `vaultwarden-tls` (`https://vaultwarden.localhost:<port>`), bound to `127.0.0.1` |
| `VAULTWARDEN_TLS_IMAGE` | `nginx:1.30.8-alpine` | The TLS sidecar's image |
| `VAULT_OWNER_EMAIL` | unset | Your address for `make vault-init` |

`bw` 2026.11.1 is pinned in `compose/bitwarden-broker/Dockerfile` by the `BW_CLI_VERSION` build
argument and a SHA-256 per architecture; a new version needs both digests. The Dockerfile downloads
the commercial-license zips, named `bw-bit-linux-*` from 2026.11.0 on. Run `make bitwarden-test`
after a `bw` or Hermes bump; [Hermes](hermes.md#model-suitability-agentic-tool-use) lists what the overlays anchor on. `bitwarden-signin` is built from the same Hermes image tag, so a bump rebuilds it too.

With both flags off, the add-on starts nothing and writes nothing into Hermes profiles.

## Backup and restore

```bash
scripts/vault.sh backup ~/vault-backup-2026-11-08
scripts/vault.sh restore ~/vault-backup-2026-11-08 [--force]
```

`backup` takes an online SQLite backup of Vaultwarden's `db.sqlite3` and copies `rsa_key*`,
`config.json`, `attachments/` and `sends/`, plus `secrets/`, `local/`, `broker/local-account.json`
and the instance files, into a new, empty folder. The backup holds master passwords and API keys; keep it as safe as the vault.
`restore` needs Vaultwarden stopped (`docker compose stop vaultwarden vaultwarden-tls`) and refuses
to overwrite existing data without `--force`. With `--force` it replaces the Vaultwarden database
and the files beside it, and merges `secrets/`, `local/` and the instance files: files that exist
only in the current data stay. An account added after the backup keeps its instance file and
secrets, so the broker still loads it, though the restored database may not hold its user; remove
it with `make vault-remove SLUG=...` if it should go.

## Linux hosts

The broker and `bitwarden-setup` run as `HERMES_UID:HERMES_GID` (default `1000:1000`), as the
email add-on's services do. On Linux those must equal your `id -u` and `id -g`: the containers then
read the instance store's `instances/`, which `scripts/lib/addon_store.py` keeps at mode 700, and
every file under `BITWARDEN_HOST_DATA_DIR` is yours. With any other `HERMES_UID`, the broker
refuses `instances/` (`bad_file`, shown by `make doctor`) and loads no instance, and `make doctor`
flags the mismatch. `scripts/addon.sh enable bitwarden` refuses to start with `bad_input` while the
ids differ, after creating the store's directories. Docker Desktop on macOS maps bind-mount ownership to your user, so nothing here
applies there.

Earlier versions ran both as uid 10001 and gave it `bw/`, `broker/`, `local/` and `secrets/<slug>/`.
Hand them back once, before `make up`:

```bash
sudo chown -R "$(id -u):$(id -g)" data/addons/bitwarden
```

Use your `BITWARDEN_HOST_DATA_DIR` in place of `data/addons/bitwarden` if you set one. Until then,
`vault.sh` stops at the first path it cannot read or write and prints that command, and the broker
cannot read its own `bw/` data.

None of this has been run on a Linux host.

## Turning it off

Set `BITWARDEN_ENABLED=0` and run `make up`. The broker and `bitwarden-signin` stop, and the next bootstrap takes
`bwbroker` out of each profile's `plugins.enabled` and removes `vault.bwbroker`. `hermes` is not
recreated: `make up` asks the running gateway to reload its plugins (`scripts/vault.sh
reload-plugins`), and the Bitwarden tools are gone from new sessions. If the gateway does not
answer, `make restart` applies the change. It leaves
`vault.bitwarden.enabled: false`, which it wrote while the add-on was on, so Hermes' own `bw:`
backend stays off until you remove that line. Instance files and data stay. Turn local mode off with
`BITWARDEN_LOCAL_ENABLED=0`. `scripts/addon.sh disable bitwarden` sets both flags to 0 and stops
the broker, `bitwarden-signin`, `vaultwarden` and `vaultwarden-tls`; `addon.sh enable bitwarden` turns only
`BITWARDEN_ENABLED` back on, so set `BITWARDEN_LOCAL_ENABLED=1` again for local mode.

## Troubleshooting

`make doctor` has a Bitwarden section: the broker's health, the sign-in browser's state, each
account's state (`unlocked`, `locked`, `offline`, `error` with an error class), refused accounts, a
`scope` `all` warning, account files from earlier versions, and local mode's files.

| Symptom | Cause and fix |
|---|---|
| `browser_vault` `list` shows `"bitwarden": {"unavailable": true}`; fills say "Bitwarden is unavailable right now" | The broker is not answering. `make up`; `docker compose logs bitwarden-broker` |
| `"bitwarden": {"locked": [...]}` | A manual account is locked: `make vault-unlock SLUG=…` |
| `fill` answers `sign_in_only` | The item has no `agent-in-page-fill` field, so it is signed in through the signer; the agent should call `sign_in` ([Sign-in](#sign-in)). Add the field to fill it in the page instead |
| doctor: `Bitwarden sign-in browser: down` | `bitwarden-signin` is not running: `docker compose --profile core --profile bitwarden up -d --no-deps bitwarden-signin`; `docker compose logs bitwarden-signin` |
| doctor: `Chromium's sandbox does not start on this host` | The seccomp profile does not allow the user namespaces Chromium needs on this kernel. Sign-ins are refused; `agent-in-page-fill` items still fill |
| doctor: `<slug>: error (auth)` | Bitwarden refused the API key or master password: `make vault-add SLUG=… MODE=… FORCE=1` |
| doctor: `<slug>: offline (rate_limited)` | Bitwarden answered 429. The broker waits 60 s (or the server's `Retry-After`) and keeps serving the last synced items |
| doctor: `the broker refused an account (<cause>)` | See the causes under [Instance files](#instance-files); the message names the file and the setting |
| doctor: `<slug>: not loaded by the broker yet` | The broker reads the instance store at start: `docker compose --profile core --profile bitwarden up -d --no-deps --force-recreate bitwarden-broker` |
| Hermes reports `broker_unavailable` and `make doctor` says the broker does not answer `/health` from hermes | The bearer token is missing or stale: `./scripts/vault.sh api-token --print` names the file, and the broker and `hermes` both have to be recreated after it changes |
| `unknown_browser` from a fill or a sign-in | The profile's `browser.cdp_url` points at a browser the broker has no provider for. Only the `web-browser` service and Boundary's relay are providers |
| A login is in the folder but not listed | It has no `http`/`https` URI, or only URIs with match type "Never"; or the agent released it and it is still denylisted. `make vault-sync` re-reads |
| doctor: `… is a folder (Docker made it for a missing file)` | A container started before `make vault-init` wrote that file. Remove the folder and run `make vault-init` again |
| `make vault-init` stops waiting for you | Register in the web vault with the invited address, then `make vault-init` again |
