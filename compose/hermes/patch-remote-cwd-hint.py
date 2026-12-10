#!/usr/bin/env python3
"""Name the session's working directory in the prompt on the ssh backend (Boundary CR 0056 R1).

Compatibility overlay; upstream issue drafted in docs/upstream/remote-cwd-hint.md,
not filed. Installs remote_cwd_hint.py as agent/remote_cwd_hint.py and calls it
from three upstream files:

- agent/prompt_builder.py: the remote-backend hint gets ``Current working
  directory: <path>`` on the ssh backend.
- agent/conversation_loop.py: a stored prompt is reused only while that line
  matches the session's folder.
- agent/turn_context.py: a warm agent whose session moved to another folder
  rebuilds its prompt (on every backend).

Run scripts/test-remote-cwd-hint.py --image on Hermes bumps.
"""
from __future__ import annotations

from overlay_patch import BOOTSTRAP, ROOT, FileEdit, edit_files, install

TAG = "[patch-remote-cwd-hint]"
MARKER = "# assistant-stack: remote cwd hint"

HINTS = "    hints = [_remote_backend_hint(backend)] if is_remote_backend else _local_host_hints()\n"
HINTS_NEW = (
    f"    from agent.remote_cwd_hint import with_remote_cwd  {MARKER}\n"
    "    hints = ([with_remote_cwd(_remote_backend_hint(backend), backend)] if is_remote_backend\n"
    "             else _local_host_hints())\n"
)

REUSE = (
    "    if stored_cwd and stored_cwd != str(resolve_agent_cwd()):\n"
    "        return False\n"
)
REUSE_NEW = REUSE + (
    f"    from agent.remote_cwd_hint import prompt_cwd_matches  {MARKER}\n"
    "    if not prompt_cwd_matches(prompt):\n"
    "        return False\n"
)

WARM = (
    "    refresh_warm_prompt(agent, system_message, conversation_history)\n"
    "    if agent._cached_system_prompt is None:\n"
)
WARM_NEW = (
    "    refresh_warm_prompt(agent, system_message, conversation_history)\n"
    f"    from agent.remote_cwd_hint import drop_stale_warm_prompt  {MARKER}\n"
    "    drop_stale_warm_prompt(agent)\n"
    "    if agent._cached_system_prompt is None:\n"
)


def main() -> None:
    install(BOOTSTRAP / "remote_cwd_hint.py", ROOT / "agent" / "remote_cwd_hint.py", TAG)
    edit_files([
        FileEdit(ROOT / "agent" / "prompt_builder.py", [(HINTS, HINTS_NEW)],
                 requires=("def _remote_backend_hint(",)),
        FileEdit(ROOT / "agent" / "conversation_loop.py", [(REUSE, REUSE_NEW)],
                 requires=("def _stored_prompt_matches_runtime(",)),
        FileEdit(ROOT / "agent" / "turn_context.py", [(WARM, WARM_NEW)]),
    ], MARKER, TAG)


if __name__ == "__main__":
    main()
