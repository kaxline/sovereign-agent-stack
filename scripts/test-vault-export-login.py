#!/usr/bin/env python3
"""compose/hermes/vault_export_login.py in the Hermes image: one local login out of a profile's vault.

vault.sh save-login pipes the script's stdout into the broker, so stdout holds the login on success
and nothing on failure, and no failure prints the password. Runs only with the pinned Hermes image
(--image, or when it is present and --host-only is not given).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import hermes_image  # noqa: E402

IMAGE_DRIVER = r'''
import json, os, subprocess, tempfile
from pathlib import Path

PY = "/opt/hermes/.venv/bin/python"
SCRIPT = Path("/bootstrap/vault_export_login.py").read_text()
PW = "pw-1234567890"
fails = []

def expect(cond, msg):
    if not cond:
        fails.append(msg)

def export(home, handle):
    env = {**os.environ, "HERMES_HOME": str(home)}
    return subprocess.run([PY, "-", handle], input=SCRIPT, capture_output=True, text=True, env=env)

def fresh():
    home = Path(tempfile.mkdtemp())
    env = {**os.environ, "HERMES_HOME": str(home)}
    code = ("import json, sys\nfrom agent.vault_store import VaultStore\ns = VaultStore()\n"
            "login = s.add_item('login', 'example.com', {'identifier_type': 'email', "
            "'identifier': 'sam@example.com', 'password': %r}, origin='https://example.com')\n"
            "other = s.add_item('address', 'home', {'address_line1': 'k-1234567890', 'city': 'Springfield', 'postal_code': '00000', 'country': 'US'})\n"
            "print(json.dumps([login.id, other.id]))\n" % PW)
    out = subprocess.run([PY, "-c", code], capture_output=True, text=True, env=env, check=True)
    return home, *json.loads(out.stdout)

# test_exports_a_login
home, login_id, secret_id = fresh()
r = export(home, login_id)
expect(r.returncode == 0, f"export exit {r.returncode}: {r.stderr}")
lines = r.stdout.splitlines()
expect(len(lines) == 1, f"export printed {len(lines)} lines")
got = json.loads(lines[0]) if lines else {}
expect(got == {"origin": "https://example.com", "identifier": "sam@example.com", "label": "example.com",
               "password": PW}, f"export printed {sorted(got)}")
print("handle shape:", login_id)

# test_unknown_handle_exits_3_with_empty_stdout
r = export(home, "vault_doesnotexist")
expect(r.returncode == 3 and r.stdout == "", f"unknown handle: exit {r.returncode}, stdout {r.stdout!r}")

# test_non_login_item_exits_3
r = export(home, secret_id)
expect(r.returncode == 3 and r.stdout == "", f"non-login: exit {r.returncode}, stdout {r.stdout!r}")
expect("k-1234567890" not in r.stderr, "non-login printed its value")

# test_missing_key_exits_1_without_value
(home / "vault" / "vault.key").unlink()
r = export(home, login_id)
expect(r.returncode == 1 and r.stdout == "", f"missing key: exit {r.returncode}, stdout {r.stdout!r}")
expect(PW not in r.stderr, "missing key printed the password")

# test_no_handle_exits_1
r = export(home, "")
expect(r.returncode == 1 and r.stdout == "", f"empty handle: exit {r.returncode}")

if fails:
    print("\n".join(fails))
else:
    print("image ok")
'''


def main() -> None:
    hermes_image.maybe_run(IMAGE_DRIVER)


if __name__ == "__main__":
    main()
