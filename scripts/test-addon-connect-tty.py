#!/usr/bin/env python3
"""`addon.sh connect` and `access` in a terminal: prompts, hidden input, the write
question.

Each case runs scripts/addon.sh on its own pseudo-terminal in its own scratch
stack, with host python3 and a stub docker that answers the connection check
with a canned protocol line. BASH_UNDER_TEST defaults to /bin/bash, so macOS
runs it under bash 3.2.

    python3 scripts/test-addon-connect-tty.py [CASE...]
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import testkit_stack  # noqa: E402

BASH = os.environ.get("BASH_UNDER_TEST") or ("/bin/bash" if os.access("/bin/bash", os.X_OK) else "bash")
WAIT = 120  # seconds for one expected line; only a hang waits this long
PASSWORD = "pw-5d2e81-synthetic"
KEY_RO, KEY_RW = "key-ro-91ac44", "key-rw-37bd02"
SECRETS = (PASSWORD, KEY_RO, KEY_RW)

# The child of the pseudo-terminal. It takes the terminal, runs its arguments
# and reports their status and whether the terminal still echoes. Its handlers
# (not SIG_IGN, which a child would inherit) keep it alive through Ctrl-C.
WRAPPER = r"""
import fcntl, signal, subprocess, sys, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
signal.signal(signal.SIGINT, lambda *a: None)
signal.signal(signal.SIGTERM, lambda *a: None)
rc = subprocess.call(sys.argv[1:])
echo = bool(termios.tcgetattr(0)[3] & termios.ECHO)
print("\nRC=%d ECHO=%d" % (rc, echo), flush=True)
"""

DOCKER_STUB = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "${STUB_LOG}"
case "$*" in
  "compose run "*" hermes -I /stack/addon_probe.py")
    cat > "${PROBE_REQUEST}"
    printf '%s\n' "${PROBE_LINE}"
    case "${PROBE_LINE}" in *'"phase":"error"'*) exit 1 ;; esac ;;
  "compose up "*) exit "${UP_EXIT:-0}" ;;
esac
exit 0
"""

# The connect hook of the `hooked` fixtures: records the values it got on stdin
# and, like Actual's, stores a token of its own.
HOOK = r"""#!/bin/sh
cat > "${HOOK_STDIN_COPY}"
dir="${ASSISTANT_DATA_ROOT:-./data}/addons/${HOOK_ID}/secrets"
mkdir -p "$dir"
printf 'tok' > "${dir}/$2.session_token"
printf '{"phase":"done","account":"main","mcp":["x-main"]}\n'
"""


def done(*counts: tuple[str, int]) -> str:
    return json.dumps({"phase": "done", "result": {},
                       "writeIncludes": [{"key": label, "label": label, "count": n} for label, n in counts]},
                      separators=(",", ":"))


def manifest(sid: str, settings: dict, entry: dict, *, check: dict | None = None, hook: bool = False,
             writes: bool = True, profiles: dict | None = None, description: str = "A fixture add-on.") -> dict:
    instances = {"name": "account", "optional": True, "settings": settings}
    if hook:
        instances["connect"] = {"script": ["scripts/tty-hook.sh"]}
        instances["disconnect"] = {"script": ["scripts/tty-hook.sh", "disconnect"]}
    if check:
        instances["check"] = check
    mcp = {"instances": {"name": sid + "-{slug}", **entry}, "transport": "http", "timeout": 60,
           "tools": ["list_things", "add_thing"], "profiles": profiles or {"default": "rw"}}
    if writes:
        mcp["writeTools"] = ["add_thing"]
    return {
        "manifestVersion": 1, "id": "io.github.kaxline.stack." + sid, "version": "1.0.0",
        "title": sid.title(), "tagline": "A fixture", "description": description,
        "builtin": {"flag": sid.upper() + "_ADDON_ENABLED", "profile": sid, "seed": False},
        "services": {"mcp": {"compose": sid + "-mcp", "port": 8080}},
        "instances": instances, "mcp": mcp,
        "permissions": {"reads": [], "writes": [], "egress": ["internet"], "exposesToAgent": False},
        "store": {"dataLeaves": "Nothing."},
    }


URL = {"type": "url", "label": "Server URL"}
KEYS = {
    "url": URL,
    "access": {"type": "choice", "options": ["read", "write"], "default": "write", "label": "Access"},
    "key_ro": {"type": "secret", "optional": True, "label": "Read-only API key"},
    "key_rw": {"type": "secret", "optional": True, "label": "Read-write API key"},
    "workspace_id": {"type": "string", "optional": True, "label": "Workspace ID"},
}
AUTH = {"url": "{setting:url}/mcp", "access": "{setting:access}",
        "auth": {"header": "Authorization", "scheme": "Bearer", "secret": {"ro": "key_ro", "rw": "key_rw"}}}
FIXTURES = [
    manifest("keyed", KEYS, AUTH, check={"tool": "list_things"}),
    manifest("hookkeyed", KEYS, AUTH, hook=True),
    # Actual's shape: {access} in the URL, the level kept in `bind`.
    manifest("bound", {"server": {"type": "string", "label": "Server"},
                       "session_token": {"type": "secret", "optional": True, "connectWrites": True,
                                         "label": "Session token"}},
             {"url": "http://bound-mcp:8080/{access}/{slug}"}, hook=True,
             profiles={"default": "ro", "browser": "ro", "api-server": "ro"}),
    # No access setting, writeTools or {access}: one level.
    manifest("plain", {"url": URL,
                       "kind": {"type": "choice", "options": ["alpha", "beta"], "label": "Kind"},
                       "zone": {"type": "string", "label": "Zone", "default": "example"},
                       "note": {"type": "string", "optional": True, "label": "Note"}},
             {"url": "{setting:url}/mcp"}, check={"tool": "list_things"}, writes=False,
             description="A fixture add-on. See docs/plain.md."),
]


class Case:
    """One scratch stack and the addon.sh run on a pseudo-terminal in it."""

    def __init__(self, tmp: Path, name: str):
        self.dir = tmp / name
        self.root = self.dir / "stack"
        addons = self.dir / "addons"
        testkit_stack(self.root, "scripts/addon.sh", "scripts/sync-profiles.sh")
        shutil.copy(ROOT / "scripts/fixtures/addons-cli/docker-compose.yml", self.root / "docker-compose.yml")
        env = (ROOT / ".env.example").read_text() + "COMPOSE_PROJECT_NAME=fixtureproj\n"
        for fixture in FIXTURES:
            sid = fixture["id"].rsplit(".", 1)[1]
            (addons / sid).mkdir(parents=True)
            (addons / sid / "addon.json").write_text(json.dumps(fixture, indent=2) + "\n")
            env += f"{sid.upper()}_ADDON_ENABLED=1\n"
        for sid in ("caldav", "bitwarden", "home-assistant"):
            shutil.copytree(ROOT / "addons" / sid, addons / sid)
        (self.root / ".env").write_text(env)
        # A manifest's check.py has to exist in the stack too.
        for sid in ("caldav", "home-assistant"):
            (self.root / "addons" / sid).mkdir(parents=True)
            shutil.copy(ROOT / "addons" / sid / "check.py", self.root / "addons" / sid / "check.py")
        self.addons = addons
        self.store = self.root / "data" / "addons"
        self.store.mkdir(parents=True)
        (self.dir / "bin").mkdir()
        (self.dir / "tmp").mkdir()
        for path, text in ((self.dir / "bin/docker", DOCKER_STUB), (self.dir / "bin/uname", "#!/bin/sh\necho Darwin\n"),
                           (self.root / "scripts/vault.sh",
                            "#!/bin/sh\nprintf 'vault.sh %s\\n' \"$*\" >> \"${STUB_LOG}\"\n"),
                           (self.root / "scripts/tty-hook.sh", HOOK)):
            path.write_text(text)
            path.chmod(0o755)
        self.stub_log = self.dir / "stub.log"
        self.stub_log.write_text("")
        self.probe_request = self.dir / "request.json"
        self.hook_stdin = self.dir / "hook-stdin.json"
        self.output = b""
        self.seen = 0
        self.proc = None
        self.master = -1

    def set_flag(self, name: str, value: str) -> None:
        path = self.root / ".env"
        kept = [line for line in path.read_text().splitlines() if not line.startswith(name + "=")]
        path.write_text("\n".join([*kept, f"{name}={value}"]) + "\n")

    def start(self, sid: str, *args: str, line: str | None = None, slug: str = "main", env: dict | None = None,
              bash_args: tuple[str, ...] = (), command: str = "connect") -> "Case":
        full = {k: v for k, v in os.environ.items()
                if k not in ("ASSISTANT_DATA_ROOT", "COMPOSE_PROJECT_NAME", "STACK_CLIENT")}
        full.update(PATH=f"{self.dir / 'bin'}:{os.environ['PATH']}", STACK_PYTHON="host", TMPDIR=str(self.dir / "tmp"),
                    ADDONS_DIR=str(self.addons), STUB_LOG=str(self.stub_log), PROBE_REQUEST=str(self.probe_request),
                    PROBE_LINE=line or done(), HOOK_STDIN_COPY=str(self.hook_stdin), HOOK_ID=sid)
        full.update(env or {})
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen(
            [sys.executable, "-c", WRAPPER, BASH, *bash_args, str(self.root / "scripts/addon.sh"), command, sid,
             "--instance", slug, *args],
            stdin=slave, stdout=slave, stderr=slave, env=full, start_new_session=True, close_fds=True)
        os.close(slave)
        return self

    def _read(self, timeout: float) -> bool:
        ready, _, _ = select.select([self.master], [], [], timeout)
        if not ready:
            return True
        try:
            data = os.read(self.master, 65536)
        except OSError:
            return False
        self.output += data
        return bool(data)

    def text(self) -> str:
        return self.output.decode(errors="replace").replace("\r", "")

    def expect(self, needle: str) -> None:
        """Waits for NEEDLE after what the last expect matched."""
        end = time.monotonic() + WAIT
        while True:
            at = self.text().find(needle, self.seen)
            if at >= 0:
                self.seen = at + len(needle)
                return
            if time.monotonic() > end or not self._read(0.1):
                raise AssertionError(f"no {needle!r}")
            if self.proc.poll() is not None and not select.select([self.master], [], [], 0)[0]:
                if self.text().find(needle, self.seen) < 0:
                    raise AssertionError(f"ended without {needle!r}")

    def send(self, text: str) -> None:
        os.write(self.master, text.encode())

    def answer(self, prompt: str, text: str = "") -> None:
        self.expect(prompt)
        self.send(text + "\n")

    def drain(self) -> None:
        """Waits for the child to exit, reading as it does: on macOS a process
        leaving its terminal stays in exit until the output is read."""
        end = time.monotonic() + WAIT
        while self.proc.poll() is None and self._read(0.1):
            assert time.monotonic() < end, "the child did not exit"
        self.proc.wait(WAIT)

    def finish(self, rc: int) -> str:
        """The whole output, after checking what every run must leave: the exit
        status, a terminal that echoes, no secret on it, no lock, no staged
        values and no scratch directory."""
        self.expect("RC=")
        end = time.monotonic() + WAIT
        while not re.search(r"RC=\d+ ECHO=\d", self.text()):
            assert time.monotonic() < end and self._read(0.1), "no status line"
        text = self.text()
        got = re.search(r"RC=(\d+) ECHO=(\d)", text)
        self.drain()
        assert int(got.group(1)) == rc, f"exit {got.group(1)}, want {rc}"
        assert got.group(2) == "1", "the terminal was left with echo off"
        for secret in SECRETS:
            assert secret not in text, "a secret reached the terminal"
            assert secret not in self.stub_log.read_text(), "a secret reached an argv"
        left = [p.name for p in self.store.iterdir() if p.name == ".lock" or p.is_symlink()
                or p.name.startswith((".staging.", ".check."))]
        assert not left, f"left behind: {left}"
        assert not list((self.dir / "tmp").iterdir()), "a scratch directory is left"
        return text

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)  # the group this case started
            except OSError:
                pass
        if self.master >= 0:
            os.close(self.master)  # before the wait: see drain
        if self.proc:
            self.proc.wait()

    # --- what was stored ------------------------------------------------------

    def instance(self, sid: str, slug: str = "main") -> dict | None:
        path = self.store / sid / "instances" / f"{slug}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def secret(self, sid: str, name: str, slug: str = "main") -> str | None:
        path = self.store / sid / "secrets" / f"{slug}.{name}"
        return path.read_text() if path.exists() else None

    def nothing_stored(self, sid: str) -> None:
        for part in ("instances", "secrets"):
            found = list((self.store / sid / part).glob("*")) if (self.store / sid / part).exists() else []
            assert not found, f"stored: {[p.name for p in found]}"
        assert not self.reloaded(), "Hermes was reloaded"

    def reloaded(self) -> bool:
        return "vault.sh reload-plugins" in self.stub_log.read_text()

    def probed(self) -> bool:
        return self.probe_request.exists()


QUESTION = "Let the agent make changes? [y/N] "
CAL_URL = "CalDAV server URL: "
CAL_USER = "Username: "
CAL_PASSWORD = "Password (an app-specific password for iCloud) (hidden): "
INCLUDES = done(("locks", 2), ("doors", 0), ("scripts", 4))
RO = {"default": "ro", "browser": "ro"}
RW = {"default": "rw", "browser": "rw"}


def caldav(case: Case, *args: str, off: bool = False, **kwargs) -> Case:
    case.set_flag("CALDAV_MCP_ENABLED", "0" if off else "1")
    return case.start("caldav", *args, **kwargs)


def caldav_values(case: Case, url: str = "https://example.com/dav/", user: str = "alice-example",
                  password: str = PASSWORD) -> None:
    case.answer(CAL_URL, url)
    case.answer(CAL_USER, user)
    case.answer(CAL_PASSWORD, password)


def ends_with(text: str, line: str) -> None:
    """The run's last line, after the bootstrap's log, is LINE."""
    assert text.split("\nRC=")[0].rstrip().splitlines()[-1] == line, text


def write_answer(answer: str, bind: dict):
    def run(case: Case) -> None:
        caldav(case, line=INCLUDES)
        caldav_values(case)
        case.expect("Connected.")
        case.expect("Write access would include: 2 locks; 4 scripts\n")
        case.answer(QUESTION, answer)
        text = case.finish(0)
        assert case.instance("caldav") == {"url": "https://example.com/dav/", "username": "alice-example",
                                           "bind": bind}, case.instance("caldav")
        assert case.secret("caldav", "password") == PASSWORD
        assert case.reloaded()
        assert "weren't asked for" not in text, "CalDAV has no optional settings"
        ends_with(text, f"caldav main is connected with {'write' if bind == RW else 'read'} access.")
    return run


def home_answer(answer: str, level: str):
    """The shipped home-assistant add-on: an access setting and one secret."""
    def run(case: Case) -> None:
        case.set_flag("HOME_ASSISTANT_ENABLED", "1")
        line = json.loads(INCLUDES)
        line["result"] = {"note": "Home Assistant 2026.12.3; 9 entities are exposed to Assist."}
        case.start("home-assistant", line=json.dumps(line))
        case.answer("Home Assistant URL: ", "http://192.0.2.10:8123")
        case.answer("Long-lived access token of a non-administrator user (hidden): ", PASSWORD)
        case.expect("Connected. Home Assistant 2026.12.3; 9 entities are exposed to Assist.\n")
        case.expect("Write access would include: 2 locks; 4 scripts\n")
        case.answer(QUESTION, answer)
        text = case.finish(0)
        stored = case.instance("home-assistant")
        # A setting at its default isn't always stored.
        assert stored["url"] == "http://192.0.2.10:8123" and stored.get("access", "read") == level, stored
        assert case.secret("home-assistant", "token") == PASSWORD
        ends_with(text, f"home-assistant main is connected with {level} access.")
    return run


def case_counts_all_zero(case: Case) -> None:
    caldav(case, line=done(("locks", 0)))
    caldav_values(case)
    case.answer(QUESTION)
    assert "Write access would include" not in case.finish(0)
    assert case.instance("caldav")["bind"] == RO


def case_trimmed(case: Case) -> None:
    caldav(case)
    caldav_values(case, "  https://example.com/dav/ \t", "\talice-example  ", f"  {PASSWORD} \t ")
    case.answer(QUESTION, " y ")
    case.finish(0)
    assert case.instance("caldav") == {"url": "https://example.com/dav/", "username": "alice-example",
                                       "bind": RW}, case.instance("caldav")
    assert case.secret("caldav", "password") == PASSWORD, "the password wasn't trimmed"


def case_xtrace(case: Case) -> None:
    caldav(case, bash_args=("-x",))
    caldav_values(case)
    case.answer(QUESTION)
    case.finish(0)


def case_off(case: Case) -> None:
    caldav(case, off=True)
    case.expect("CalDAV calendars is off. Turning it on.")
    caldav_values(case)
    case.answer(QUESTION)
    case.finish(0)
    assert "CALDAV_MCP_ENABLED=1" in (case.root / ".env").read_text()
    assert "compose up -d --wait caldav-mcp" in case.stub_log.read_text()
    assert case.instance("caldav")["bind"] == RO


def case_enable_fails(case: Case) -> None:
    caldav(case, off=True, env={"UP_EXIT": "1"})
    case.expect("is off. Turning it on.")
    text = case.finish(1)  # enable's compose_failed
    assert CAL_URL not in text, "asked after a failed enable"
    case.nothing_stored("caldav")


def case_exists(case: Case) -> None:
    path = case.store / "caldav" / "instances"
    path.mkdir(parents=True)
    (path / "main.json").write_text("{}\n")
    caldav(case)
    text = case.finish(2)
    assert "already has an instance main" in text and CAL_URL not in text, text


def case_force(case: Case) -> None:
    path = case.store / "caldav" / "instances"
    path.mkdir(parents=True)
    (path / "main.json").write_text(json.dumps({"url": "https://example.com/old/", "bind": {"default": "rw"}}))
    caldav(case, "--force")
    caldav_values(case)
    case.answer(QUESTION)
    case.finish(0)
    assert case.instance("caldav")["bind"] == RO, case.instance("caldav")


def case_check_fails(case: Case) -> None:
    caldav(case, line='{"phase":"error","error":"login_refused","message":"The server refused the login."}')
    caldav_values(case)
    text = case.finish(4)
    assert "The server refused the login." in text and QUESTION not in text and "Connected." not in text
    assert "is connected" not in text, text
    assert '"phase"' not in text, "the probe's protocol line reached the terminal"
    case.nothing_stored("caldav")


def settle() -> None:
    """Lets bash get from printing a prompt into its read. bash 3.2 holds a
    signal that lands in between until the read returns."""
    time.sleep(1)


def stop_at_password(stop) -> object:
    def run(case: Case) -> None:
        caldav(case)
        case.answer(CAL_URL, "https://example.com/dav/")
        case.answer(CAL_USER, "alice-example")
        case.expect(CAL_PASSWORD)
        settle()
        stop(case)
        case.finish(2 if stop is eof else 4)
        case.nothing_stored("caldav")
        assert not case.probed(), "the check ran"
    return run


def stop_at_question(stop) -> object:
    def run(case: Case) -> None:
        caldav(case)
        caldav_values(case)
        case.expect(QUESTION)
        settle()
        stop(case)
        case.finish(2 if stop is eof else 4)
        case.nothing_stored("caldav")
    return run


def ctrl_c(case: Case) -> None:
    case.send("\x03")


def sigint(case: Case) -> None:
    os.killpg(case.proc.pid, signal.SIGINT)


def sigterm(case: Case) -> None:
    os.killpg(case.proc.pid, signal.SIGTERM)


def eof(case: Case) -> None:
    case.send("\x04")


# --- an entry with a key per level --------------------------------------------

def keys(case: Case, ro: str, rw: str, sid: str = "keyed", **kwargs) -> None:
    case.start(sid, **kwargs)
    case.answer("Server URL: ", "http://192.0.2.10:8080")
    case.answer("Read-only API key (hidden, Enter to skip): ", ro)
    case.answer("Read-write API key (hidden, Enter to skip): ", rw)


def both_keys(answer: str, access: str):
    def run(case: Case) -> None:
        keys(case, KEY_RO, KEY_RW)
        case.answer(QUESTION, answer)
        text = case.finish(0)
        assert "Access:" not in text and "Access (" not in text, "the access setting was asked as a setting"
        assert case.instance("keyed") == {"url": "http://192.0.2.10:8080", "access": access}, case.instance("keyed")
        assert (case.secret("keyed", "key_ro"), case.secret("keyed", "key_rw")) == (KEY_RO, KEY_RW)
        assert "Other settings weren't asked for: workspace_id. See docs/extending.md." in text, text
        ends_with(text, f"keyed main is connected with {access} access.")
    return run


def case_only_ro(case: Case) -> None:
    keys(case, KEY_RO, "")
    text = case.finish(0)
    assert QUESTION not in text
    assert case.instance("keyed")["access"] == "read" and case.secret("keyed", "key_rw") is None
    ends_with(text, "keyed main is connected with read access.")


def case_only_rw_declined(case: Case) -> None:
    keys(case, "", KEY_RW)
    case.answer(QUESTION)
    text = case.finish(0)
    assert "read-only key" in text and "Nothing was stored." in text, text
    assert "is connected" not in text, text
    case.nothing_stored("keyed")


def case_only_rw_accepted(case: Case) -> None:
    keys(case, "", KEY_RW)
    case.answer(QUESTION, "Y")
    case.finish(0)
    assert case.instance("keyed")["access"] == "write"


def case_no_key(case: Case) -> None:
    keys(case, "", "")
    text = case.finish(2)
    assert "no key given" in text, text
    assert not case.probed(), "the check ran"
    case.nothing_stored("keyed")


# --- a connect hook -----------------------------------------------------------
# A hook gives no counts and may store a credential, so its write question comes
# before it runs.

def hook_access(ro: str, rw: str, answer: str | None, access: str | None):
    """ACCESS is what the hook receives and what is stored; None when the run
    is declined."""
    def run(case: Case) -> None:
        keys(case, ro, rw, sid="hookkeyed")
        if answer is not None:
            case.expect(QUESTION)
            assert not case.hook_stdin.exists(), "the hook ran before the question"
            case.send(answer + "\n")
        text = case.finish(0)
        assert "Write access would include" not in text
        assert not case.probed(), "a hook replaces the check"
        if answer is None:
            assert QUESTION not in text
        if access is None:
            assert "Read access needs a read-only key. Nothing was stored." in text, text
            assert not case.hook_stdin.exists(), "a declined connect ran the hook"
            case.nothing_stored("hookkeyed")
        else:
            assert json.loads(case.hook_stdin.read_text())["access"] == access, "the hook's access"
            assert case.instance("hookkeyed")["access"] == access
            assert "Connected." in text
            assert answer is None or text.index(QUESTION) < text.index("Connected.")
            ends_with(text, f"hookkeyed main is connected with {access} access.")
    return run


def files(case: Case, sid: str) -> dict:
    return {str(p.relative_to(case.store)): p.read_bytes() for p in (case.store / sid).rglob("*") if p.is_file()}


def stop_hook_question(stop, force: bool):
    def run(case: Case) -> None:
        if force:
            for part, name, text in (("instances", "main.json", '{"server": "old", "bind": {"default": "rw"}}'),
                                     ("secrets", "main.session_token", "old-token")):
                (case.store / "bound" / part).mkdir(parents=True, exist_ok=True)
                (case.store / "bound" / part / name).write_text(text)
        before = files(case, "bound")
        case.start("bound", *(["--force"] if force else []))
        case.answer("Server: ", "local")
        case.expect(QUESTION)
        settle()
        stop(case)
        case.finish(2 if stop is eof else 4)
        assert not case.hook_stdin.exists(), "the hook ran"
        assert files(case, "bound") == before, "the store changed"
        assert not case.reloaded(), "Hermes was reloaded"
    return run


def case_bound_write(case: Case) -> None:
    case.start("bound")
    case.answer("Server: ", "local")
    case.answer(QUESTION, "y")
    text = case.finish(0)
    bind = {"default": "rw", "browser": "rw", "api-server": "ro"}
    assert json.loads(case.hook_stdin.read_text())["bind"] == bind, "the hook's bind"
    assert case.instance("bound") == {"server": "local", "bind": bind}
    assert "Other settings weren't asked for: session_token." in text, text


# --- other questions ----------------------------------------------------------

def case_plain(case: Case) -> None:
    case.start("plain")
    case.answer("Server URL: ", "")
    case.answer("Server URL: ", "   ")
    case.answer("Server URL: ", "http://192.0.2.10:8080")
    case.answer("Kind (alpha, beta): ", "gamma")
    case.answer("Kind (alpha, beta): ", "alpha,beta")
    case.answer("Kind (alpha, beta): ", "beta")
    text = case.finish(0)
    assert QUESTION not in text, "asked a one-level add-on about access"
    assert case.instance("plain") == {"url": "http://192.0.2.10:8080", "kind": "beta"}, case.instance("plain")
    assert "Other settings weren't asked for: zone, note. See docs/plain.md." in text, text
    ends_with(text, "plain main is connected.")


def case_no_instances_entry(case: Case) -> None:
    case.start("bitwarden")
    text = case.finish(2)
    assert "JSON on stdin" in text, text


def typed_json(*args: str):
    """--json and --endpoint on a terminal take JSON and ask nothing."""
    def run(case: Case) -> None:
        caldav(case, *args)
        case.send('{"url":"https://example.com/dav/"}\n\x04')
        text = case.finish(2)  # incomplete, or an add-on that can't be shared
        assert CAL_URL not in text and CAL_USER not in text and QUESTION not in text, text
    return run


# --- access -------------------------------------------------------------------

BOUND_RO = {"server": "local", "bind": {"default": "ro", "browser": "ro", "api-server": "ro"}}
CAL_STORED = {"url": "https://example.com/dav/", "username": "alice-example", "bind": RO}


def put(case: Case, sid: str, values: dict, **secrets: str) -> None:
    """A stored instance `main` of SID."""
    for part in ("instances", "secrets"):
        (case.store / sid / part).mkdir(parents=True, exist_ok=True)
    (case.store / sid / "instances" / "main.json").write_text(json.dumps(values))
    for name, value in secrets.items():
        (case.store / sid / "secrets" / f"main.{name}").write_text(value)


def change_access(case: Case, level: str = "write", *args: str, sid: str = "caldav") -> Case:
    if sid == "caldav":
        put(case, "caldav", CAL_STORED, password=PASSWORD)
        return caldav(case, level, *args, command="access", line=INCLUDES)
    return case.start(sid, level, *args, command="access")


def access_answer(answer: str, bind: dict):
    def run(case: Case) -> None:
        change_access(case)
        case.expect("Connected.")
        case.expect("Write access would include: 2 locks; 4 scripts\n")
        case.answer(QUESTION, answer)
        text = case.finish(0)
        assert case.instance("caldav") == {**CAL_STORED, "bind": bind}, case.instance("caldav")
        assert case.reloaded() == (bind == RW), "reload"
        assert ("Access is unchanged." in text) == (bind == RO), text
    return run


def stop_access_question(stop):
    def run(case: Case) -> None:
        change_access(case)
        case.expect(QUESTION)
        assert (case.store / ".lock").is_symlink(), "no lock at the question"
        settle()
        stop(case)
        case.finish(2 if stop is eof else 4)
        assert case.instance("caldav") == CAL_STORED, case.instance("caldav")
        assert not case.reloaded(), "Hermes was reloaded"
    return run


def case_access_read(case: Case) -> None:
    change_access(case, "read")
    text = case.finish(0)
    assert QUESTION not in text and not case.probed(), text
    assert case.reloaded()


def case_access_json(case: Case) -> None:
    change_access(case, "write", "--json")
    text = case.finish(0)
    assert QUESTION not in text and case.probed(), text
    assert case.instance("caldav")["bind"] == RW
    assert case.reloaded()


def case_access_hook(case: Case) -> None:
    """A connect hook: no check, and still the question."""
    put(case, "bound", BOUND_RO)
    change_access(case, sid="bound")
    case.answer(QUESTION, "y")
    case.finish(0)
    assert not case.probed() and not case.hook_stdin.exists(), "a check or the hook ran"
    assert case.instance("bound")["bind"] == {"default": "rw", "browser": "rw", "api-server": "ro"}
    assert case.reloaded()


def case_access_endpoint(case: Case) -> None:
    values = {"endpoint": "http://192.0.2.5:8080", "access": "write", "bind": {"default": "ro"}}
    put(case, "keyed", values, key_ro=KEY_RO, key_rw=KEY_RW)
    change_access(case, sid="keyed")
    case.answer(QUESTION)
    text = case.finish(0)
    assert not case.probed(), "an endpoint instance was checked"
    assert case.instance("keyed") == values and not case.reloaded(), text


CASES = {
    "access_enter": access_answer("", RO),
    "access_y": access_answer("y", RW),
    "access_ctrl_c_at_question": stop_access_question(ctrl_c),
    "access_eof_at_question": stop_access_question(eof),
    "access_read": case_access_read,
    "access_json_on_a_terminal": case_access_json,
    "access_hook": case_access_hook,
    "access_endpoint": case_access_endpoint,
    "enter_means_read": write_answer("", RO),
    "y_means_write": write_answer("y", RW),
    "home_enter_means_read": home_answer("", "read"),
    "home_y_means_write": home_answer("y", "write"),
    "other_text_means_read": write_answer("yes please", RO),
    "counts_all_zero": case_counts_all_zero,
    "trimmed": case_trimmed,
    "xtrace": case_xtrace,
    "off": case_off,
    "enable_fails": case_enable_fails,
    "exists": case_exists,
    "force": case_force,
    "check_fails": case_check_fails,
    "ctrl_c_at_password": stop_at_password(ctrl_c),
    "sigint_at_password": stop_at_password(sigint),
    "sigterm_at_password": stop_at_password(sigterm),
    "eof_at_password": stop_at_password(eof),
    "ctrl_c_at_question": stop_at_question(ctrl_c),
    "eof_at_question": stop_at_question(eof),
    "both_keys_enter": both_keys("", "read"),
    "both_keys_y": both_keys("y", "write"),
    "only_ro": case_only_ro,
    "only_rw_declined": case_only_rw_declined,
    "only_rw_accepted": case_only_rw_accepted,
    "no_key": case_no_key,
    "hook_both_keys_enter": hook_access(KEY_RO, KEY_RW, "", "read"),
    "hook_both_keys_y": hook_access(KEY_RO, KEY_RW, "y", "write"),
    "hook_only_rw": hook_access("", KEY_RW, "y", "write"),
    "hook_only_rw_declined": hook_access("", KEY_RW, "", None),
    "hook_only_ro": hook_access(KEY_RO, "", None, "read"),
    "bound_write": case_bound_write,
    "hook_sigint_new": stop_hook_question(sigint, False),
    "hook_eof_new": stop_hook_question(eof, False),
    "hook_sigint_force": stop_hook_question(sigint, True),
    "hook_eof_force": stop_hook_question(eof, True),
    "plain": case_plain,
    "no_instances_entry": case_no_instances_entry,
    "json_on_a_terminal": typed_json("--json"),
    "endpoint_on_a_terminal": typed_json("--endpoint", "http://192.0.2.5:8080"),
}


def run_case(tmp: Path, name: str) -> tuple[str, str]:
    case = None
    try:
        case = Case(tmp, name)
        CASES[name](case)
        return name, ""
    except BaseException as exc:  # noqa: BLE001  (testkit's fail raises SystemExit)
        where = traceback.extract_tb(exc.__traceback__)[-1]
        output = case.text() if case else ""
        return name, f"line {where.lineno}: {exc or where.line}\n" + "".join(
            f"    | {line}\n" for line in output.splitlines()[-25:])
    finally:
        if case:
            case.close()


def main(argv: list[str]) -> int:
    names = argv or list(CASES)
    failed = 0
    with tempfile.TemporaryDirectory() as tmp, concurrent.futures.ThreadPoolExecutor(4) as pool:
        for name, problem in pool.map(lambda n: run_case(Path(tmp).resolve(), n), names):
            if problem:
                failed += 1
                print(f"FAIL {name}: {problem}", flush=True)
            else:
                print(f"ok {name}", flush=True)
    if failed:
        print(f"{failed} of {len(names)} failed")
        return 1
    print("all terminal connect checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
