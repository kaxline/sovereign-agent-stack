"""What each client may call, from the browser contract (docs/contracts/browser.md).

Two clients, each with its own token and its own rules:

- ``stack`` is the agent runtime (Hermes' driver and its dialog supervisor). It
  gets the contract's refused list: whole-jar cookie reads and writes, the
  storage domains, ``Fetch`` except the dialog-bridge pattern, ``IO.read`` and
  the ``Target`` methods that would carry calls past these rules. It is also
  refused the methods that open a file by path, because the browser runs as the
  same user as this gateway and can read every client's token. The methods that
  set the download folder pass without the folder (``rewritten``). Everything
  else passes, so a Hermes release that calls a new method is not broken by this
  file.

  The rules read only the outer method, so every session the agent opens must be
  flat: its calls then arrive here one by one with a ``sessionId``. A non-flat
  session is driven by wrapping a call in ``Target.sendMessageToTarget``, which
  would hide ``Network.getAllCookies`` or a ``file:`` navigation inside a string,
  so that method is refused, and ``Target.attachToTarget`` and
  ``Target.setAutoAttach`` pass only with ``flatten: true``. Hermes attaches
  flattened everywhere (browser/supervisor.py, tools/browser_cdp_tool.py).
- ``credentials`` is the credential backend (the Bitwarden broker). It gets an
  allowlist instead: the handful of methods a fill and a sign-in handover need.
  ``Network.setCookies`` is on it, which the agent client is refused, because the
  handover writes the signer's session into the tab; the broker holds the value,
  the agent never does (docs/bitwarden.md).

``Browser.close`` is answered by the gateway for both: that client's connection
goes, the browser stays. Navigation to ``file:`` and the browser's own schemes is
refused for both, so a target can never be opened on the provider's filesystem.

Stdlib only, so scripts/test-web-browser-gateway.py checks it on the host.
"""

from __future__ import annotations

AGENT = "agent"
CREDENTIALS = "credentials"

# Path name -> role. The name is the ``<name>`` in
# ws://<host>:<port>/devtools/browser/<name>?token=<token>; the role is also the
# client's token file in WEB_BROWSER_SECRETS_DIR (gateway/main.py).
CLIENTS = {"stack": AGENT, "credentials": CREDENTIALS}

ALLOW = "allow"
ANSWER = "answer"
REFUSE = "refuse"
REWRITE = "rewrite"  # forward the call with rewritten()'s params instead

# Answered by the gateway itself, never forwarded.
ANSWERED = {"Browser.close"}

# Hermes installs the bridge with the pattern "http://hermes-dialog-bridge.invalid/*"
# (tools/browser_supervisor_dialogs.py, DIALOG_BRIDGE_URL_PATTERN), so the rule is
# the host prefix rather than one exact string. A CDP urlPattern matches the whole
# request URL, so a pattern starting with this prefix can only ever pause a request
# to that host.
DIALOG_BRIDGE_PREFIX = "http://hermes-dialog-bridge.invalid/"

# Whole domains the agent client cannot reach. PWA and Extensions install or
# open things from a path on the provider's filesystem.
_AGENT_REFUSED_DOMAINS = {"DOMStorage", "IndexedDB", "CacheStorage", "PWA", "Extensions"}

# Named methods the agent client cannot reach.
_AGENT_REFUSED = {
    "Network.getAllCookies", "Network.getCookies", "Network.setCookie", "Network.setCookies",
    "Network.deleteCookies", "Network.clearBrowserCookies",
    "Storage.getCookies", "Storage.setCookies", "Storage.clearCookies",
    "Storage.clearDataForOrigin", "Storage.clearDataForStorageKey",
    "IO.read",
    "Target.exposeDevToolsProtocol", "Target.attachToBrowserTarget",
    "Target.sendMessageToTarget",
    # These hand a page files by path, and Chromium can read the token files
    # and its own profile. dispatchDragEvent is refused with or without
    # ``data.files``; a drag made of Input.dispatchMouseEvent calls passes.
    "DOM.setFileInputFiles", "Page.handleFileChooser", "Input.dispatchDragEvent",
}

# Methods that choose the folder a page's downloads go to.
_DOWNLOAD = {"Browser.setDownloadBehavior", "Page.setDownloadBehavior"}

# Methods that open sessions, which the agent client must open flat. CDP's
# default is non-flat, so ``flatten`` has to be ``true``; for setAutoAttach only
# when it turns auto-attach on.
_ATTACH = {"Target.attachToTarget", "Target.setAutoAttach"}

# Fetch methods that only answer a request already paused by an allowed
# Fetch.enable. Anything else in the domain is refused, auth included.
_FETCH_ALLOWED = {"Fetch.disable", "Fetch.continueRequest", "Fetch.continueResponse",
                  "Fetch.fulfillRequest", "Fetch.failRequest"}

# The credential backend's whole vocabulary: attach, read and write the one
# page a fill or a handover names, then detach.
_CREDENTIALS_ALLOWED = {
    "Target.attachToTarget", "Target.detachFromTarget", "Target.getTargetInfo",
    "Runtime.evaluate", "Runtime.callFunctionOn",
    "Network.setCookies", "Page.reload",
}

# Methods that take a URL the browser then opens.
_NAVIGATION = {"Page.navigate", "Target.createTarget"}

# Schemes a navigation may never name. ``view-source:`` wraps another URL, so it
# goes with them rather than being unwrapped.
_REFUSED_SCHEMES = ("file:", "chrome:", "chrome-extension:", "chrome-untrusted:",
                    "chrome-search:", "chrome-devtools:", "devtools:", "view-source:")

_PARSER_DELETES = str.maketrans("", "", "\t\n\r")
_C0_AND_SPACE = "".join(chr(c) for c in range(0x21))


def _url_verdict(params) -> tuple[str, str]:
    url = params.get("url") if isinstance(params, dict) else None
    if url is None or url == "":
        # Page.navigate without a URL is a protocol error; the browser says so.
        return ALLOW, "ok"
    if not isinstance(url, str):
        return REFUSE, "url_unreadable"
    # Read the URL the way the browser's URL parser does (WHATWG): it deletes
    # tab, LF and CR anywhere and strips leading and trailing C0 controls and
    # spaces, so "fil\ne:" or "\x01file:" still opens file:.
    scheme = url.translate(_PARSER_DELETES).strip(_C0_AND_SPACE).lower()
    if scheme.startswith(_REFUSED_SCHEMES):
        return REFUSE, "url_refused"
    return ALLOW, "ok"


def _attach_verdict(method: str, params) -> tuple[str, str]:
    if not isinstance(params, dict):
        return REFUSE, "not_flat"
    if method == "Target.setAutoAttach" and params.get("autoAttach") is not True:
        return ALLOW, "ok"
    if params.get("flatten") is not True:
        return REFUSE, "not_flat"
    return ALLOW, "ok"


def _fetch_verdict(method: str, params) -> tuple[str, str]:
    if method in _FETCH_ALLOWED:
        return ALLOW, "ok"
    if method != "Fetch.enable":
        return REFUSE, "method_refused"
    if not isinstance(params, dict) or params.get("handleAuthRequests"):
        return REFUSE, "fetch_auth"
    patterns = params.get("patterns")
    if not isinstance(patterns, list) or not patterns:
        return REFUSE, "fetch_pattern"
    for entry in patterns:
        pattern = entry.get("urlPattern") if isinstance(entry, dict) else None
        if not isinstance(pattern, str) or not pattern.startswith(DIALOG_BRIDGE_PREFIX):
            return REFUSE, "fetch_pattern"
    return ALLOW, "ok"


def rewritten(method: str, params) -> dict:
    """The params to forward for a call whose verdict is REWRITE.

    With a folder of its own choice, a client and a page together could write a
    file anywhere Chromium can, over one already there. So the folder is dropped
    and any behavior but ``deny`` becomes ``default``, Chromium's own folder.
    The call isn't refused because Playwright's connectOverCDP fails if it errors.
    """
    if method not in _DOWNLOAD:
        raise ValueError(f"{method} is not rewritten")
    kept = dict(params) if isinstance(params, dict) else {}
    kept.pop("downloadPath", None)
    kept["behavior"] = "deny" if kept.get("behavior") == "deny" else "default"
    return kept


def verdict(role: str, method: str, params=None) -> tuple[str, str]:
    """``(verdict, reason)`` for one call: ALLOW, ANSWER, REFUSE or REWRITE.

    The reason is a fixed word for the log line. Nothing from ``params`` is part
    of it, so a log holds no page data.
    """
    if not isinstance(method, str) or not method:
        return REFUSE, "no_method"
    if method in ANSWERED:
        return ANSWER, "answered_here"
    if role == CREDENTIALS:
        if method in _CREDENTIALS_ALLOWED:
            return ALLOW, "ok"
        return REFUSE, "not_allowlisted"
    if role != AGENT:
        return REFUSE, "unknown_client"
    if method in _AGENT_REFUSED or method.split(".", 1)[0] in _AGENT_REFUSED_DOMAINS:
        return REFUSE, "method_refused"
    if method in _DOWNLOAD:
        return REWRITE, "download_path_dropped"
    if method.startswith("Fetch."):
        return _fetch_verdict(method, params)
    if method in _ATTACH:
        return _attach_verdict(method, params)
    if method in _NAVIGATION:
        return _url_verdict(params)
    return ALLOW, "ok"
