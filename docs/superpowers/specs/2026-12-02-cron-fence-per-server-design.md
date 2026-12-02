# Per-server cron setting for MCP servers a client adds

Issue: Per-server cron setting for MCP servers a client adds (milestone Client API: control plane)

Approved by Keith on 2026-12-02. Answers Boundary's CR 0036 R2 and R3.

## Why

A client such as Boundary writes MCP servers onto an agent profile while the
stack runs. The cron fence (`fence_mail_from_cron`, rerun by
`scripts/cron-fence.sh`) decides which of them reach cron jobs that have no
`enabled_toolsets` of their own. Today it decides by address only: servers at a
fenced add-on's URL stay out, everything else goes in. That gets two cases
wrong for Boundary:

- `calendar-mac` reaches cron, because the stack can't tell it reads a
  calendar. A Mac calendar granted to an agent for its chats then reaches its
  unattended scheduled jobs too.
- A `calendar-<slug>` entry at caldav-mcp's URL never reaches cron, even when
  the person wants one calendar in one agent's scheduled jobs ("every morning,
  list today's meetings").

Calendars are personal data and cron runs unattended, so fenced stays the
default. Anti-goal: a client, or a typo, opening cron to mail, messages,
credentials or a sending add-on.

## The setting

An `mcp_servers` entry may carry `cron_fence`:

| Value | Cron jobs without `enabled_toolsets` |
|---|---|
| absent | follow the fence (today's behaviour) |
| `fenced` | don't get the server, whatever its address |
| `allowed` | get the server although its address belongs to a fenced add-on, if that add-on lets clients allow entries; otherwise refused and logged, and the server stays fenced |
| anything else | treated as `fenced`, and the log says so |

A job that names the server in its own `enabled_toolsets` gets it whatever the
setting says, as with every fenced server. The setting takes effect at the next
bootstrap run or `scripts/cron-fence.sh` run.

Hermes v0.23.2 accepts the key: `_load_mcp_config` (`tools/mcp_tool_config.py`)
and `_save_mcp_server` (`hermes_cli/mcp_config.py`) don't check an entry's
keys, and `validate_config_structure` doesn't read `mcp_servers`. Loaded in the
pinned image, an entry with an extra key passes the config check and reaches
the MCP loader unchanged. The name avoids a bare `cron`, which Hermes might
use one day. The fence's image test loads a marked entry through Hermes's
loader, so a Hermes upgrade that starts rejecting it fails the test.

## Which servers may be allowed

The add-on decides. A new manifest field, `permissions.cronClientAllow: true`,
says a client may mark an entry at the add-on's address `allowed`. Manifest
validation refuses it unless `permissions.cron` is false, and on an add-on that
sends (`sends: true`) or reads `mail`, `messages` or `credentials`. CalDAV sets
it; no other add-on does. An add-on that doesn't set it refuses `allowed`.

The fence refuses `allowed`, keeps the server fenced and logs the server's
name and the reason, when the entry:

- is at the mail, drafts or Messages address (`MAIL_URLS`);
- has a name the stack fences by name: one of its own instance entries
  (`caldav-<slug>`), a shared instance or an add-on's MCP name. The stack's
  sync rewrites those entries, so a setting there wouldn't last;
- is at the address of an add-on without `cronClientAllow`, or whose
  manifest is invalid;
- can't be checked because the add-on manifest module didn't load. That path
  already keeps the list written last time.

Anyone who can write `config.yaml` can set the key, so the stack doesn't limit
who sets it. The add-on's opt-in limits which servers it can open.

## Hand-written cron lists

When `platform_toolsets.cron` was written by hand, the fence already keeps the
list and only takes fenced servers out. `fenced` takes the marked server out
too. `allowed` adds nothing, since the list belongs to whoever wrote it, but a
marked server already on such a list stays on it.

## Approaches considered

- **A key on the entry (chosen).** The setting moves and disappears with its
  entry, and the client writes it in the same edit. Editing the entry in
  Hermes's dashboard or `hermes mcp` replaces the whole entry and drops the
  key. For `calendar-mac` that puts it back in cron; for a CalDAV entry it
  goes back to fenced.
- **A side list the fence reads.** It survives Hermes edits, but it goes
  stale when entries are renamed or removed, and the client has a second file
  to keep in step. Not chosen.
- **Allow anything except mail and Messages addresses.** It would open every
  add-on that sets `cron: false`, including email, Signal, Buzz and n8n, and
  every add-on added later. Not chosen; the add-on's opt-in is the gate.

## Builder's calls

- `cronClientAllow` applies to an add-on's addresses with no placeholders
  (CalDAV's `http://caldav-mcp:8080/mcp`) and to its non-instance service URLs.
  Instance URLs with placeholders aren't covered until an add-on needs them.
- Comparing addresses uses the fence's existing `origin()` (scheme, host,
  port).
- Tests: the CR's three acceptance cases and the refusals go in
  `scripts/test-addon-cron-fence.sh` (image part); the manifest rules go in
  `scripts/test-addon-manifests.py`.
- Docs: "Servers you add and cron jobs" in `docs/extending.md`, the scheduler
  section of `docs/contracts/agent.md`, `docs/cron-fence.md`, and the
  permissions reference in `addons/README.md`.
