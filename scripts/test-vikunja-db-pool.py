#!/usr/bin/env python3
"""Vikunja's database pool stays under svc_vikunja's connection limit.

provision.sh gives every service role CONNECTION LIMIT N. Vikunja's pool
defaults to 100 open connections, and when its hourly cron jobs start
together a NewSession past the limit exits the process (SQLSTATE 53300).
docker-compose.yml caps the pool below N, with idle below open.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from compose_text import read_all  # noqa: E402
from testkit import Checks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
c = Checks()

provision = (ROOT / "compose" / "postgres" / "provision.sh").read_text()
# The service-role block is the one that takes :"role" (svc_<slug>).
m = re.search(r'ALTER ROLE :"role" WITH [^;]*CONNECTION LIMIT (\d+)', provision)
c.expect(m, "provision.sh sets a CONNECTION LIMIT on the service roles")
limit = int(m.group(1)) if m else 0

compose = read_all(ROOT)
block = re.search(r"^  vikunja:\n(.*?)(?=^  \S)", compose, re.M | re.S)
c.expect(block, "the compose files have a vikunja service")
env = dict(re.findall(r"^\s+- (VIKUNJA_DATABASE_MAX\w+)=(\d+)$", block.group(1) if block else "", re.M))
max_open = int(env.get("VIKUNJA_DATABASE_MAXOPENCONNECTIONS", 0))
max_idle = int(env.get("VIKUNJA_DATABASE_MAXIDLECONNECTIONS", 0))

c.expect(0 < max_open < limit,
         f"VIKUNJA_DATABASE_MAXOPENCONNECTIONS ({max_open}) is set and below the role limit ({limit})")
c.expect(0 < max_idle < max_open,
         f"VIKUNJA_DATABASE_MAXIDLECONNECTIONS ({max_idle}) is set and below max open ({max_open})")
c.finish(f"OK vikunja pool {max_open} open / {max_idle} idle under limit {limit}")
