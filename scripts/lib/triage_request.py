#!/usr/bin/env python3
"""The request triage-cron.sh sends to scripts/lib/hermes_triage_cron.py.

    triage_request.py ACTION NAME TOOLSET SCHEDULE DELIVER PROMPT_FILE WATERMARK_URL

Prints the request as one JSON line. SCHEDULE, DELIVER, PROMPT_FILE and
WATERMARK_URL matter only for ACTION create.
"""

from __future__ import annotations

import json
import sys

action, name, toolset, schedule, deliver, prompt_file, watermark_url = sys.argv[1:8]
req = {"action": action, "name": name, "toolsets": [toolset]}
if action == "create":
    req.update(schedule=schedule, deliver=deliver, prompt=open(prompt_file).read(),
               watermark_url=watermark_url)
print(json.dumps(req))
