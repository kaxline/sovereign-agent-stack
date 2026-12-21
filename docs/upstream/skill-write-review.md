# Upstream proposal: review staged skill writes from an app client

**Status: draft. Not filed.** Nothing here has been posted to GitHub. Filing either issue needs explicit approval in chat.

Two issues, from Boundary CR 0055. The stack carries the first as `compose/hermes/skill_write_surface.py` and `patch-skill-write-surface.py`; once upstream leaves `skill_manage` out where nobody can review, delete both, their mounts in `docker-compose.yml` and their line in `compose/hermes/overlays.list`, and `scripts/test-skill-write-surface.py` with its line in `scripts/tests.manifest` (or keep both as a check on upstream's behaviour). The second is not built in the stack.

## Before filing

Checked on 2026-12-10 against `nousresearch/hermes-agent:v0.23.6` only, not upstream `main`. Re-check the file paths and search upstream issues for "write_approval cron skill_manage" and "skills pending gateway method" first.

## Issue 1

**Title:** With `skills.write_approval` on, cron and api_server sessions still get `skill_manage`, and their writes wait unseen

With `skills.write_approval: true`, every `skill_manage` write is staged under `$HERMES_HOME/pending/skills/` (`evaluate_gate`, `approval/write_approval.py`) for someone to approve with `/skills pending`. `_slash_review_surface` already knows the sessions where nobody can do that: cron (`HERMES_CRON_SESSION`), kanban (`HERMES_KANBAN_TASK`), and the api_server and webhook platforms. It uses that only to word the staged message. The tool itself stays in those sessions, so a cron job can stage writes nobody is asked about.

Reproduction on v0.23.6 with a stub model that records the tools each request offers: on a profile with `skills.write_approval: true`, a cron fire through `gateway.session_cron.execute` is offered `skill_manage`.

Proposed: give `skill_manage` a `check_fn` (uncached, `no_cache_check_fn`) that returns False when `write_approval_enabled(SKILLS)` and not `_slash_review_surface()`. `skills_list` and `skill_view` stay. The stack's overlay does this with one argument added to the `registry.register` call in `tools/skill_manager_tool.py`; with it, the cron fire above is offered no `skill_manage` but keeps `skills_list` and `skill_view`, an interactive turn through the dashboard dispatcher on the same profile keeps `skill_manage`, and with the gate off the cron fire keeps it too.

## Issue 2

**Title:** Gateway methods to list and resolve pending skill writes as data

The only review surface for staged skill writes is the `/skills pending | diff | approve | reject` command (`_cmd_skills`, `tui_gateway/methods_tools.py`, through `hermes_cli/write_approval_commands.py`), whose replies are text for a person. An app that shows each staged write as a card with **Save** and **Don't save** has to parse that text.

Proposed:

- `skills.pending.list`: per pending write, its id, skill name, action, origin, created time, and the files it would write with their full text after the write (for a `patch`, the file with the patch applied, as `skill_pending_diff` already folds it).
- `skills.pending.resolve` with `id` and `approve | reject`: approve replays the payload as `_apply_one` does, reject discards it; the reply says whether the write was applied, rejected, or no longer pending.
- Both scoped to the session's profile the way `_cmd_skills` is, returning JSON.
- Optional: an event when a write is staged, with its pending id and the session that staged it, so a client sees writes it wasn't watching for.

The pieces exist (`list_pending`, `get_pending`, `discard_pending`, `_apply_one`, `skill_pending_diff`); this adds a data-shaped surface over them.
