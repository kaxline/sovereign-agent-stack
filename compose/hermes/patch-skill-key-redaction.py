#!/usr/bin/env python3
"""Scrub skill keys in a profile's .env from tool output by exact value (Boundary CR 0057).

Compatibility overlay; upstream issue drafted in
docs/upstream/skill-key-redaction.md, not filed. Installs
skill_key_redaction.py as agent/skill_key_redaction.py and calls its
refresh_current_home at the start of the two exact-value readers in
agent/redact_secret_sources.py, before their empty-registry fast paths.

Run scripts/test-skill-key-redaction.py --image on Hermes bumps.
"""
from __future__ import annotations

from overlay_patch import BOOTSTRAP, ROOT, edit, install

TAG = "[patch-skill-key-redaction]"
MARKER = "# assistant-stack: skill key redaction"
CALL = (
    f"    from agent.skill_key_redaction import refresh_current_home  {MARKER}\n"
    "    refresh_current_home()\n"
)

VALUES_ANCHOR = (
    "    \"\"\"Every exact value registered for the home key *home*, from every origin, longest first.\"\"\"\n"
    "    if not _VALUES_BY_HOME:\n"
)
REDACT_ANCHOR = (
    "    \"\"\"Exact-substring scrub of the current profile's applied secret-source values.\"\"\"\n"
    "    if not _VALUES_BY_HOME or not isinstance(text, str) or not text:\n"
)


def _before_fast_path(anchor: str) -> tuple[str, str]:
    doc, check = anchor.split("\n", 1)
    return anchor, f"{doc}\n{CALL}{check}"


def main() -> None:
    install(BOOTSTRAP / "skill_key_redaction.py", ROOT / "agent" / "skill_key_redaction.py", TAG)
    edit(ROOT / "agent" / "redact_secret_sources.py",
         [_before_fast_path(VALUES_ANCHOR), _before_fast_path(REDACT_ANCHOR)], MARKER, TAG,
         requires=("def publish_secret_source_values(",))


if __name__ == "__main__":
    main()
