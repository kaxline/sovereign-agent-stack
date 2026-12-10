"""No ``skill_manage`` where nobody can review a staged skill write (Boundary CR 0055 R3).

Stack overlay, installed into the Hermes tree as tools/skill_write_surface.py by
patch-skill-write-surface.py, which registers ``skill_manage_reviewable`` as the
``check_fn`` of ``skill_manage``.

With ``skills.write_approval`` on, every ``skill_manage`` write is staged for a
person to approve with ``/skills pending``. Cron runs, kanban tasks and the
api_server and webhook platforms have nobody at a prompt
(``approval.write_approval._slash_review_surface``), so their writes would wait
unseen. There the tool is left out of the tool list; ``skills_list`` and
``skill_view`` stay. With the gate off nothing changes.
"""
from __future__ import annotations

import logging

from tools.registry import no_cache_check_fn

logger = logging.getLogger(__name__)


@no_cache_check_fn
def skill_manage_reviewable() -> bool:
    """False only when the skills write gate is on and the active session has no review surface."""
    try:
        from approval import write_approval as wa
        return not wa.write_approval_enabled(wa.SKILLS) or wa._slash_review_surface()
    except Exception:
        logger.debug("skill_manage review check failed; keeping the tool", exc_info=True)
        return True
