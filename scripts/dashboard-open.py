#!/usr/bin/env python3
"""Open the Hermes dashboard signed in, through a one-time /auth/handoff link.

Usage: scripts/dashboard-open.py [PATH] [--print]

PATH is where to land (default /), for example /kanban or
"/kanban?task=t_1234abcd". --print writes the link instead of opening it; it
works for 60 seconds and only once. Reads HERMES_DASHBOARD_HANDOFF_SECRET and
HERMES_DASHBOARD_PORT from the environment, where `make dashboard-open` puts
them from .env with scripts/lib/env.sh's env_get (ENV_FILE overrides the path).
See docs/hermes.md.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compose" / "hermes"))

import dashboard_handoff  # noqa: E402


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--print"]
    target = args[0] if args else "/"
    if not target.startswith("/"):
        target = f"/{target}"
    # The secret as the server reads it: stripped, and "" when unset or a placeholder.
    secret = dashboard_handoff.handoff_secret()
    if not secret:
        sys.exit(f"error: {dashboard_handoff.SECRET_ENV} is not set in .env. "
                 "Run ./scripts/setup.sh, then recreate hermes: docker compose up -d hermes")
    port = os.environ.get("HERMES_DASHBOARD_PORT") or "9119"
    code = dashboard_handoff.mint_code(secret, target)
    url = f"http://localhost:{port}/auth/handoff?code={quote(code, safe='')}"
    opener = shutil.which("open") or shutil.which("xdg-open")
    if "--print" in sys.argv[1:] or not opener:
        print(url)
        return
    subprocess.run([opener, url], check=True)


if __name__ == "__main__":
    main()
