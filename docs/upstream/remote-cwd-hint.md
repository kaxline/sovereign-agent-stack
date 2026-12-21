# Upstream proposal: name the working directory in the prompt on the ssh backend, and refresh it after a move

**Status: draft. Not filed.** Nothing here has been posted to GitHub. Filing the issue needs explicit approval in chat.

The stack works around this with `compose/hermes/remote_cwd_hint.py` and `patch-remote-cwd-hint.py` (Boundary CR 0056 R1). Once upstream names the ssh working directory and rebuilds a warm agent's prompt after a move, delete both, their mounts in `docker-compose.yml` and their line in `compose/hermes/overlays.list`, and `scripts/test-remote-cwd-hint.py` with its line in `scripts/tests.manifest` (or keep both as a check on upstream's behaviour).

## Before filing

Checked on 2026-12-10 against `nousresearch/hermes-agent:v0.23.6` only, not upstream `main`. Re-check the file paths and search upstream issues for "remote backend working directory prompt" and "session.cwd.set system prompt stale" first. The two parts can be filed as separate issues; the second affects the local backend too.

## Issue text

**Title:** The ssh backend's prompt never names the session's working directory, and a moved session keeps its old one

Two related gaps in how the system prompt reports the working directory.

1. On a remote terminal backend, `build_environment_hints` (`agent/prompt_builder.py`) uses `_remote_backend_hint`, which says the sandbox's working directory is not listed and tells the model to run `pwd`. On the ssh backend the working directory is known: a terminal call starts in the folder `session.cwd.set` gave (`_register_session_cwd` registers it as the task's `cwd` override), else `terminal.cwd`. Models often skip the `pwd` step and then can't find "the project folder".

2. After `session.cwd.set` moves a live session to another folder between turns, the next turn reuses the warm agent's cached prompt, so the `Current working directory` line still names the old folder while tools run in the new one. This happens on the local backend too. `_register_session_cwd` deliberately leaves the cached prompt alone, and `_stored_prompt_matches_runtime` (`agent/conversation_loop.py`), which compares the stored line with `resolve_agent_cwd()`, only runs when a prompt is restored from the session DB. For a remote backend that check can't help either: `runtime_host_value` (`agent/surface_switch.py`) reads the line only from the local host block (after `User home directory:`).

Reproduction on v0.23.6, through the dashboard dispatcher (`tui_gateway.server.handle_request`) with a stub model that calls `terminal` with `pwd` once per turn:

- ssh backend to an sshd container, `terminal.cwd: /opt/projects`. `session.cwd.set` to `/opt/projects/alpha`, turn, `session.cwd.set` to `/opt/projects/beta`, turn. `pwd` prints `/opt/projects/alpha`, then `/opt/projects/beta`. The prompt has no working directory line either time.
- local backend, the same with `/tmp/a` and `/tmp/b`. `pwd` prints `/tmp/b` on the second turn; the prompt still says `Current working directory: /tmp/a`.

Proposed:

- On the ssh backend, add `Current working directory: <path>` to the remote block, with the session's declared folder (`scoped_session_cwd()`), else `TERMINAL_CWD`, passed through `coerce_ssh_remote_cwd` as the terminal tool does. Not `resolve_agent_cwd()`: it checks that the folder exists on the Hermes host and falls back to `TERMINAL_CWD` for a folder only the remote machine has. Leave the other remote backends as they are unless their tools are known to start in that folder.
- Teach the reuse check to read that line (or move the label lookup to one helper both blocks use).
- At turn start, after `refresh_warm_prompt`, drop a warm agent's cached prompt when its folder line no longer matches, so the restore path rebuilds it. A move then costs one prefix-cache miss.

The stack's overlay does these three things with one call added to each of `agent/prompt_builder.py`, `agent/conversation_loop.py` and `agent/turn_context.py`. It passes the reproduction above for both backends, plus a session moved to a folder only the sshd container has, and a session resumed in a new process after a move.
