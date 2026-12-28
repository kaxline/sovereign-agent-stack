"""The connection check for a CalDAV account, run by scripts/lib/addon_probe.py.

caldav-mcp reports a refused login as an ordinary tool result: JSON text with
status "error", and no isError. It doesn't say whether the URL, username or
password was wrong.
"""

import json
import secrets


def check(server, values):
    # caldav-mcp keeps a login for an hour by URL and username, ignoring the
    # password. A fragment no other check used makes it log in again; the
    # calendar server never receives it.
    server.headers["X-Caldav-Url"] += "#check-" + secrets.token_hex(8)
    server.tools()  # a wrong URL for caldav-mcp itself stays no_mcp
    # Anything but the two known answers raises, which the probe reports as
    # check_failed.
    status = json.loads(server.call("caldav_list_calendars"))["status"]
    if status == "error":
        raise server.refuse("login_refused",
                            "The calendar server refused these details; check the URL, username and password")
    if status != "ok":
        raise ValueError("unknown status")
    return {}
