"""Exact-value redaction of skill keys in a profile's .env (Boundary CR 0057).

Stack overlay, installed into the Hermes tree as agent/skill_key_redaction.py
by patch-skill-key-redaction.py. Hermes scrubs values applied from external
secret sources by exact substring (agent.redact_secret_sources), but not the
values in a profile's .env. A key typed into a skill's secret prompt is saved
there, so when the agent's code printed it and it had no vendor prefix, the
tool result held it whole.

``refresh_current_home`` runs at the start of each exact-value scrub. For the
current profile it reads the variables the profile's skills declare
(``required_environment_variables``, ``setup.collect_secrets`` and legacy
``prerequisites.env_vars``) and publishes their .env values to the same
registry under the origin ``skill-keys``. It rescans only when the .env file
or a skills folder's own modification time changed, so a key saved through
the prompt is registered before the next tool result, and a key in .env is
registered on the first scrub after a restart. Hermes's own rules
(``_worth_registering``) still decide which values are specific enough to
scrub.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

ORIGIN = "skill-keys"

_STAMPS: dict[str, tuple] = {}  # home key -> the stamp its values were published for
_LOCK = threading.Lock()
_BUSY = threading.local()  # parsing a skill must not re-enter through a nested scrub


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _declared_names(roots) -> set[str]:
    from agent.skill_utils import is_excluded_skill_path, parse_frontmatter
    from tools.skills_tool_setup import _get_required_environment_variables

    names: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for skill_md in root.rglob("SKILL.md"):
            if is_excluded_skill_path(skill_md, root=root):
                continue
            try:
                frontmatter, _ = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
                names.update(e["name"] for e in _get_required_environment_variables(frontmatter))
            except Exception:
                logger.debug("skill key redaction: could not read %s", skill_md, exc_info=True)
    return names


def refresh_current_home() -> None:
    """Publish the current profile's skill keys from .env when .env or a skills folder changed."""
    if getattr(_BUSY, "on", False):
        return
    _BUSY.on = True
    try:
        from agent.skill_utils import get_all_skills_dirs
        from hermes_constants import get_hermes_home, hermes_home_key

        home = Path(get_hermes_home())
        key = hermes_home_key(home)
        env_path = home / ".env"
        roots = [Path(r) for r in get_all_skills_dirs()]
        stamp = (_mtime(env_path), tuple((str(r), _mtime(r)) for r in roots))
        with _LOCK:
            if _STAMPS.get(key) == stamp:
                return
        from agent.redact_secret_sources import publish_secret_source_values
        from agent.secret_scope import load_env_file

        env = load_env_file(env_path) if env_path.is_file() else {}
        values = {name: env[name] for name in _declared_names(roots)
                  if isinstance(env.get(name), str) and env[name]}
        publish_secret_source_values(home, values, origin=ORIGIN)
        with _LOCK:
            _STAMPS[key] = stamp
    except Exception:
        logger.warning("skill key redaction: could not register this profile's skill keys", exc_info=True)
    finally:
        _BUSY.on = False
