# Per-server cron setting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `cron_fence: fenced | allowed` key on an `mcp_servers` entry overrides the cron fence for that server; `allowed` works only at an add-on that sets `permissions.cronClientAllow`.

**Architecture:** `addon_manifest.py` validates the new manifest field and gains `cron_client_allow(addons_dir, environ)` returning the URLs a client may allow. `fence_mail_from_cron`'s Python reads each entry's `cron_fence`, moves marked servers into or out of the fenced set, and logs refusals.

**Tech Stack:** Python 3 (stdlib), POSIX sh tests, the pinned Hermes image for the fence test.

**Spec:** `docs/superpowers/specs/2026-12-02-cron-fence-per-server-design.md`

## Global Constraints

- Key name `cron_fence`; values `fenced`, `allowed`; absent = follow the fence; any other value = fenced, logged.
- Manifest field `permissions.cronClientAllow` (bool). True requires `cron` false and is refused with `sends: true` or `reads` containing `mail`, `messages` or `credentials`.
- Only `addons/caldav/addon.json` sets it.
- Public text (CHANGELOG, docs) describes behaviour, no CR numbers.

## Review Focus

- `cron_fence: allowed` on the stack's own `caldav-<slug>` entry: stays fenced, logged (Task 2 test `allowed-own`).
- `cron_fence: allowed` at a mail address: stays fenced, logged (Task 2 test `allowed-mail`).
- `cron_fence: Allowed` / `yes` / `true` (YAML bool): fenced and logged (Task 2 test `bad-value`).
- Setting removed: the next run restores the default (Task 2 tests `fenced-removed`, `allowed-removed`).
- Manifest module missing while a server is marked `allowed`: list kept as written last time (covered by the existing `missing:` path; no new code).

---

### Task 1: Manifest field and `cron_client_allow`

**Files:**
- Modify: `scripts/lib/addon_manifest.py` (permissions validation near line 350; new function after `cron_fence_toolsets`; module docstring near line 48)
- Modify: `addons/caldav/addon.json` (`permissions.cronClientAllow: true`, canonical form)
- Test: `scripts/test-addon-manifests.py` (cron fence section near line 430)

**Interfaces:**
- Produces: `cron_client_allow(addons_dir: Path, environ=os.environ) -> list[str]`: sorted URLs of valid manifests with `cron` not true and `cronClientAllow` true: each `mcp.instances` URL without `{`, plus `_mcp_urls(...)` values of non-instance entries.

- [ ] **Step 1: Write failing tests** in `test-addon-manifests.py`:
  - `refused("cronClientAllow not a bool", variant(permissions__cron=False, permissions__cronClientAllow="yes"), "cronClientAllow")`
  - `refused(... cron True + cronClientAllow True ..., "cronClientAllow")`
  - refused with `sends=True`; refused with `reads=["mail"]`, `["messages"]`, `["credentials"]` (cron False).
  - `fence_allow_of({"gptr": variant(cron False, cronClientAllow True)})` → `["http://gptr-mcp:8000/sse"]`; without the field → `[]`; invalid manifest with the field → `[]`.
  - `am.cron_client_allow(ROOT/"addons") == ["http://caldav-mcp:8080/mcp"]`.
- [ ] **Step 2:** `python3 scripts/test-addon-manifests.py` → those checks FAIL.
- [ ] **Step 3:** implement validation and `cron_client_allow`; set the field in caldav's manifest; update the docstring.
- [ ] **Step 4:** `python3 scripts/test-addon-manifests.py` → PASS.
- [ ] **Step 5:** commit.

### Task 2: The fence reads `cron_fence`

**Files:**
- Modify: `compose/hermes/bootstrap-api-profile.sh` (`fence_mail_from_cron` Python, comment above it)
- Test: `scripts/test-addon-cron-fence.sh` (host wiring grep + image cases)

**Interfaces:**
- Consumes: `addon_manifest.cron_client_allow(Path(sys.argv[3]))`.

Algorithm in the fence, after `mail` is computed from addresses and names:

```
allow_origins = origins of cron_client_allow(...)   # empty if module failed
for n in enabled:
    mark = servers[n].get("cron_fence")  (absent -> skip)
    "fenced"  -> mail.add(n)
    "allowed" -> if n not in mail: nothing
                 elif MAIL_URLS hit:          refuse "a mail or Messages address"
                 elif n in addon_names:       refuse "an entry the stack manages"
                 elif origin not in allow_origins: refuse "its add-on doesn't let clients allow it"
                 else mail.discard(n), note "allowed in cron"
    other    -> mail.add(n), note "unknown cron_fence value, fenced"
refusal note: "WARNING: cron_fence: allowed refused for <n> on <profile>: <reason>; it stays out of cron"
```

- [ ] **Step 1: Write failing image cases** (each seeds `calendar-mac` at `http://host.docker.internal:7790/mcp`, `boundary` at `http://host.docker.internal:7791/mcp`, `searxng`), with `ADDONS_DIR=/bootstrap/addons`:
  - `fenced:` calendar-mac marked → list is `$core,boundary,searxng`; job resolution with `enabled_toolsets: [calendar-mac]` via `_merge_mcp_into_per_job_toolsets` or the existing `_get_platform_tools` shape still names it.
  - `fenced-removed:` mark removed, rerun → `$core,boundary,calendar-mac,searxng`.
  - `allowed:` `calendar-personal` at caldav-mcp marked, plus `caldav-work` (store slug `work` in `/w/addon-data/caldav/instances/work.json`) marked → `$core,calendar-personal,searxng`; output has a refusal line for `caldav-work`.
  - `allowed-removed:` → `$core,searxng`.
  - `allowed-mail:` entry at `http://mail-mcp:8000/mcp` marked → fenced, refusal line.
  - `allowed-other:` entry at an add-on without the field (gptr with cron false, `/w/addons-off`) → fenced, refusal line.
  - `bad-value:` `cron_fence: yes` on `boundary` → fenced, note line.
  - `hand-allowed:` hand-written list `[terminal, searxng]` with a marked `calendar-personal` → list unchanged.
  - `hermes-loads:` Hermes's `_load_mcp_config` returns the marked entry with the key.
- [ ] **Step 2:** `sh scripts/test-addon-cron-fence.sh --image` → FAIL on the new cases.
- [ ] **Step 3:** implement in the fence.
- [ ] **Step 4:** `sh scripts/test-addon-cron-fence.sh --image` → `ok: image`.
- [ ] **Step 5:** commit.

### Task 3: Docs, CHANGELOG, reply draft

**Files:**
- Modify: `docs/extending.md` ("Servers you add and cron jobs"), `docs/contracts/agent.md` (scheduler), `docs/contracts/tools.md` (permissions row, `cron_client_allow`), `docs/cron-fence.md` ("What the fence does" diagram node), `addons/README.md` (cron paragraph), `CHANGELOG.md` (Unreleased).
- Create: `docs/private/cr-0036-r2-r3-stack-reply.md` (gitignored; check `git check-ignore`).

- [ ] **Step 1:** write the docs; run `sh scripts/lint.sh` if it covers docs, else skip.
- [ ] **Step 2:** commit docs and CHANGELOG.
- [ ] **Step 3:** write the reply draft (not committed if ignored).
