#!/usr/bin/env python3
"""Checks for check-mail-cron.py against made-up Hermes homes."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from testkit import expect  # noqa: E402

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_mail_cron", HERE / "check-mail-cron.py")
cmc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cmc)

SECRET_PROMPT = "PROMPT-TEXT-MUST-NOT-APPEAR"
SERVERS = """mcp_servers:
  searxng:
    url: http://mcp-searxng:3000/mcp
    timeout: 60
  mail:
    url: http://mail-mcp:8000/mcp
    tools:
      include:
      - mail_status
  drafts:
    url: http://mail-drafts-mcp:8000/mcp
"""


def home(tmp: Path, name: str, config: str, jobs: list[dict], profile: str | None = None) -> Path:
    root = tmp / name
    path = root / "profiles" / profile if profile else root
    (path / "cron").mkdir(parents=True)
    (path / "config.yaml").write_text(config)
    for i, job in enumerate(jobs):
        job.setdefault("id", f"job{i}")
        job.setdefault("prompt", SECRET_PROMPT)
    (path / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    if profile:
        (root / "config.yaml").write_text("model: x\n")
    return root


def flagged(root: Path) -> set[str]:
    lines = cmc.check(root)
    for line in lines:
        expect(SECRET_PROMPT not in line, "prompts never appear in output")
    return {line.split("'")[1] for line in lines}


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        jobs = [
            {"name": "no list"},
            {"name": "web only", "enabled_toolsets": ["web"]},
            {"name": "mail only", "enabled_toolsets": ["mail"]},
            {"name": "mail and web", "enabled_toolsets": ["mail", "web"]},
            {"name": "mail and drafts", "enabled_toolsets": ["mail", "drafts"]},
            {"name": "names searxng", "enabled_toolsets": ["web", "searxng"]},
            {"name": "no mcp", "enabled_toolsets": ["web", "no_mcp"]},
            {"name": "script only", "no_agent": True},
            {"name": "paused", "enabled": False},
        ]
        got = flagged(home(tmp, "a", SERVERS, [dict(j) for j in jobs]))
        expect(got == {"no list", "web only", "mail and web", "mail and drafts", "paused"}, f"flagged: {got}")
        line = next(l for l in cmc.check(tmp / "a") if "'paused'" in l)
        expect("(paused)" in line, "paused jobs are labelled")

        got = flagged(home(tmp, "b", SERVERS, [dict(j) for j in jobs], profile="browser"))
        # With no platform_toolsets.cron at all, naming no server still means every server.
        expect("no list" in got and "web only" in got and "mail only" not in got, f"named profiles are checked too: {got}")

        no_mail = SERVERS.replace("mail-mcp:8000", "elsewhere:1")
        expect(flagged(home(tmp, "c", no_mail, [{"name": "x"}])) == set(), "profiles without mail are skipped")
        off = SERVERS.replace("    url: http://mail-mcp:8000/mcp\n",
                              "    url: http://mail-mcp:8000/mcp\n    enabled: false\n")
        expect(flagged(home(tmp, "d", off, [{"name": "x"}])) == set(), "a disabled mail server doesn't count")

        block = SERVERS + "platform_toolsets:\n  cli:\n  - hermes-cli\n  cron:\n  - hermes-cron\n  - searxng\n"
        got = flagged(home(tmp, "e", block, [{"name": "no list"}, {"name": "web only", "enabled_toolsets": ["web"]},
                                          {"name": "typo", "enabled_toolsets": ["maill"]},
                                          {"name": "prefixed", "enabled_toolsets": ["mcp-mail", "web"]}]))
        expect(got == {"prefixed"}, f"a cron list without mail covers every job that names no server: {got}")
        listed = cmc.own_lists(tmp / "e")
        expect([line.split("'")[1:] for line in listed] == [["web only", ": drafts, mail"], ["typo", ": drafts, mail"]],
               f"--own-lists names the jobs and what they don't get: {listed}")
        expect(not any(SECRET_PROMPT in line for line in listed), "prompts never appear in --own-lists")
        expect(cmc.own_lists(tmp / "a") == [], "a profile with no cron list has nothing to report")
        zero = [{"name": "zero", "enabled_toolsets": []}]
        expect(flagged(home(tmp, "zero", SERVERS, zero)) == set(), "an empty list means no tools")
        expect(cmc.own_lists(tmp / "zero") == [], "an empty list names its choice")
        null = SERVERS + "platform_toolsets:\n  cron:\n"
        expect(flagged(home(tmp, "null", null, [{"name": "x"}])) == {"x"}, "a key with no value is no list")
        indented = SERVERS + "platform_toolsets:\n  cron:\n    - hermes-cron\n    - no_mcp\n"
        expect(flagged(home(tmp, "f", indented, [{"name": "x"}])) == set(), "indented list and no_mcp")
        flow = SERVERS + "platform_toolsets:\n  cron: [web]\n"
        expect(flagged(home(tmp, "g", flow, [{"name": "x"}])) == set(),
               "a cron list naming no MCP server gives none")
        messages = SERVERS + "  messages:\n    url: http://messages-mcp:8000/mcp\n"
        got = flagged(home(tmp, "h", messages, [
            {"name": "messages only", "enabled_toolsets": ["messages"]},
            {"name": "messages and mail", "enabled_toolsets": ["messages", "mail"]},
            {"name": "messages and web", "enabled_toolsets": ["messages", "web"]},
            {"name": "messages and searxng", "enabled_toolsets": ["messages", "searxng"]},
        ]))
        expect(got == {"messages and web", "messages and searxng"}, f"messages is fenced like mail: {got}")
        only_messages = messages.replace("mail-mcp:8000", "elsewhere:1")
        line = cmc.check(home(tmp, "i", only_messages, [{"name": "no list"}]))[0]
        expect("can read messages alongside" in line, f"the warning names messages: {line}")
        imap = SERVERS.replace("mail-mcp:8000", "email-mcp:8000")
        got = flagged(home(tmp, "j", imap, [
            {"name": "imap only", "enabled_toolsets": ["mail"]},
            {"name": "imap and web", "enabled_toolsets": ["mail", "web"]},
        ]))
        expect(got == {"imap and web"}, f"the IMAP add-on's email-mcp is fenced like mail-mcp: {got}")
        lookalike = SERVERS.replace("mail-mcp:8000", "notmail-mcp:8000")
        expect(flagged(home(tmp, "k", lookalike, [{"name": "x"}])) == set(),
               "a host that merely ends in mail-mcp is not a reader")
        expect(cmc.cron_list(tmp / "e" / "config.yaml") == ["hermes-cron", "searxng"], "block list parsed")
        expect(cmc.cron_list(tmp / "a" / "config.yaml") is None, "no cron list")

        sys.argv = ["check-mail-cron.py", "--hermes-home", str(tmp / "c")]
        expect(cmc.main() == 0, "exit 0 when clean")
        sys.argv = ["check-mail-cron.py", "--hermes-home", str(tmp / "a")]
        expect(cmc.main() == 1, "exit 1 when a job is risky")
    print("OK mail cron check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
