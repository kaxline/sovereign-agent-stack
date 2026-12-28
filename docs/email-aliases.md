# Email aliases

The built-in add-on `email-alias` ([addons/email-alias/addon.json](../addons/email-alias/addon.json)) lets the agent sign up to a site with a new alias on your SimpleLogin or addy.io account instead of your own address. Each site gets its own random alias, mail to it reaches your mailbox, and you can turn it off later. It is switched on by `EMAIL_ALIAS_ENABLED` and the **`email-alias`** compose profile, and is off by default.

Only alias services reachable on the internet are supported: hosted SimpleLogin or addy.io, or a self-hosted install on a public host name. A URL whose host is `localhost`, a name without a dot, or an address that is (or resolves to) loopback, private or link-local is refused with `bad_input`, at connect and on every call.

## Connecting an account

For addy.io:

```bash
scripts/addon.sh connect email-alias --instance home
```

In a terminal `connect` turns the add-on on if it is off, asks for the service (`simplelogin` or `addy`) and the API key from the service's settings page (not echoed), asks `Let the agent make changes? [y/N]`, then checks the key. Enter means read, which leaves the agent `alias_list` only; answer `y` so it can make and disable aliases.

It doesn't ask for `url`, `domain` or `extra_mailbox`. SimpleLogin needs `url`, so connect it with one JSON object on stdin, which asks nothing and gives `default` and `browser` all three tools:

```bash
scripts/addon.sh connect email-alias --instance home < alias.json
```

```json
{"service": "simplelogin", "url": "https://app.simplelogin.io", "api_key": "your-api-key"}
```

Delete `alias.json` afterwards; it holds the key.

| Setting | Required | Meaning |
|---|---|---|
| `service` | yes | `simplelogin` or `addy` |
| `url` | for `simplelogin` | The service's base URL, such as `https://app.simplelogin.io`. Empty for `addy` means `https://app.addy.io` |
| `api_key` | yes | The account's API key. Stored in `data/addons/email-alias/secrets/<slug>.api_key` (mode 600) |
| `domain` | no | The domain new aliases use. Without it SimpleLogin picks a random alias on its default domain and addy.io uses the account's default alias domain (or its first domain option when none is set) |
| `extra_mailbox` | no | A second mailbox (SimpleLogin) or recipient (addy.io) each new alias also forwards to. It must already be verified on the account |

`connect` checks the key against the service before anything is stored, and the extra mailbox when one is set. It fails with `login_refused` (the service refused the key), `server_unreachable`, `timeout`, `service_error` (any other HTTP status, named in the message), `bad_input` (a bad setting or a refused URL) or `no_mailbox` (`extra_mailbox` is not a verified mailbox or recipient on the account). Connect each account under its own slug; `--force` replaces one, and `scripts/addon.sh disconnect email-alias --instance home` removes it. Disconnecting leaves the aliases on the service.

Hermes registers each account as `mcp_servers.alias-<slug>` on the default and `browser` profiles, never on `api-server` or in cron jobs. The `alias-mcp` container holds no credentials: each entry sends the service, URL, domain, extra mailbox and key in `X-Alias-*` headers, with the key as `${ALIAS_<SLUG>_API_KEY}` from the profile's `.env`. Headers for an empty `url`, `domain` or `extra_mailbox` are left out.

## What the agent can do

| Tool | What it does |
|---|---|
| `alias_create(origin)` | Returns an alias for the site's host (the URL's host, lowercased, without port or path). If the agent already made an alias for that host and it is on, it gets the same one back with `reused: true`; if that host's aliases are all off, a new one is made. |
| `alias_list()` | The aliases the stack made on that account, newest first: `id`, `address`, `origin`, `created` (`YYYY-MM-DD`), `enabled` |
| `alias_disable(id)` | Turns off one of the stack's aliases. Any other id gives `not_found` |

The agent can't delete an alias, and it never sees or changes the aliases you made yourself. A failed call returns `{"error": NAME, "message": TEXT}` with one of the names above, or `not_found`. The tool descriptions tell the agent to stop and tell you when `alias_create` fails, never to sign up with your own address instead, and to ask which account to use when several are connected and you named none.

The stack keeps no list of its own. Each alias it makes carries the note `Created by the assistant stack for <host> on <YYYY-MM-DD>` on the service, and that note is how `alias_list`, reuse and the `not_found` check find the stack's aliases. The note, with the site's host and the date, is what the service learns about each sign-up.

## Client commands

A client (Boundary) manages the stack's aliases without a chat turn through `scripts/alias.sh`. Every command needs `--json` and prints JSON lines ([docs/extending.md](extending.md#json-lines)); the account comes from the add-on's store and the key never appears on a command line or in output.

| Command | Done line |
|---|---|
| `scripts/alias.sh list --slug S --json` | `{"phase":"done","aliases":[{"id","address","origin","created","enabled"}]}` |
| `scripts/alias.sh disable --slug S --id ID --json` | `{"phase":"done","id","address","origin","created","enabled":false}` |
| `scripts/alias.sh enable --slug S --id ID --json` | the same with `"enabled":true` |
| `scripts/alias.sh delete --slug S --id ID --json` | `{"phase":"done","id","deleted":true}` |

`disable`, `enable` and `delete` refuse an alias the stack didn't make with `not_found`. Delete on addy.io is the service's soft delete. Errors are `bad_input` (a bad option, or an account whose key file is missing), `bad_slug`, `not_found` (no such account, or no such alias of the stack's) and the service errors above. `bad_input`, `bad_slug` and `not_found` exit 2; the others exit 4.

`connect` and `disconnect` are `addon.sh`'s hooks and are not meant to be run by hand.

## Checking it on your own account

Nothing here has been run against a real SimpleLogin or addy.io account; the tests use stub services that follow the public API documentation. After connecting an account, this lists the stack's aliases on it (an empty list on a new account) and confirms the key and URL work:

```bash
./scripts/alias.sh list --slug home --json
```
