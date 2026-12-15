"""Which folders under a Hermes home's profiles/ are profiles.

is_live, live_profiles and live_homes use Hermes' own rule (PROFILE_ID_RE and
named_profile_is_live in hermes_constants, Hermes v1.0): the folder's name
matches ^[a-z0-9][a-z0-9_-]{0,63}$ and is not "default", the folder holds one
of the identity files in MARKERS, and profiles/.deleted/<name> does not exist.
A folder without an identity file is a shell left by a bind mount, a failed
`hermes profile create` or a runtime side effect, and nothing here should write
into it: config.yaml would turn it into a profile Hermes then lists.

Inside the Hermes image the rule comes from hermes_constants itself; elsewhere
it is the copy below. scripts/test-hermes-profiles.py --image checks the copy,
and scripts/lib/hermes_profiles.sh (the same rule for shell), against the pinned
image. Code that acts on folders before they are profiles (ownership fixes)
uses hermes_profile_dirs in the shell helper instead.

The hermes container mounts this file at /bootstrap/hermes_profiles.py.
"""

import re
from pathlib import Path

MARKERS = ("config.yaml", ".env", "SOUL.md", "profile.yaml", "auth.json", "state.db")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def copy_is_live(path) -> bool:
    """The copy of Hermes' rule, for hosts without the Hermes package."""
    path = Path(path)
    if path.name == "default" or not NAME_RE.match(path.name) or not path.is_dir():
        return False
    if (path.parent / ".deleted" / path.name).exists():
        return False
    return any((path / m).is_file() or (path / m).is_symlink() for m in MARKERS)


try:
    from hermes_constants import PROFILE_ID_RE as _ID_RE
    from hermes_constants import named_profile_is_live as _upstream_is_live
except ImportError:
    is_live = copy_is_live
    UPSTREAM = False
else:
    UPSTREAM = True

    def is_live(path) -> bool:
        """Hermes' own rule for one folder under profiles/."""
        path = Path(path)
        return path.name != "default" and bool(_ID_RE.match(path.name)) and _upstream_is_live(path)


def live_profiles(home) -> list:
    """(name, path) for each live named profile under HOME/profiles, by name."""
    root = Path(home) / "profiles"
    if not root.is_dir():
        return []
    return [(p.name, p) for p in sorted(root.iterdir()) if is_live(p)]


def live_homes(home) -> list:
    """("default", HOME) followed by live_profiles(HOME)."""
    return [("default", Path(home))] + live_profiles(home)
