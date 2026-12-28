#!/usr/bin/env python3
"""Checks the web-browser CDP gateway: the method rules on the host, then the
proxy itself inside the image (docs/contracts/browser.md).

The host part imports gateway/rules.py and gateway/chromium.py from
compose/web-browser, which are stdlib only. The proxy part needs websockets, so it runs against a fake CDP upstream
inside ${IMAGE_PREFIX:-assistant}-web-browser:local, or, when that is not
built, inside the Dockerfile's gateway stage, which this test builds (about
150 MB; Docker's cache makes later builds quick). Without Docker it skips
with a line; --image, or run-tests.py --strict, makes that a failure.

It also mounts throwaway named volumes at /profile in that stage, always built
from the checkout, and checks that the service's user can write there.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
sys.path.insert(0, str(ROOT / "compose" / "web-browser"))

from testkit import Checks, soft_skip  # noqa: E402

from gateway import chromium, rules  # noqa: E402

DIALOG = "http://hermes-dialog-bridge.invalid/*"  # the pattern Hermes installs


def host_checks(checks: Checks) -> None:
    def verdict(role, method, params=None):
        return rules.verdict(role, method, params)[0]

    checks.expect(rules.CLIENTS == {"stack": rules.AGENT, "credentials": rules.CREDENTIALS},
                  f"clients are stack (agent) and credentials, got {rules.CLIENTS}")

    # --- the agent client: the contract's refused list, everything else through
    for method in ("Runtime.evaluate", "Page.enable", "DOM.getDocument",
                   "Network.enable", "Network.getResponseBody", "IO.close", "Input.dispatchKeyEvent",
                   "Input.dispatchMouseEvent", "Page.setInterceptFileChooserDialog"):
        checks.expect(verdict(rules.AGENT, method) == rules.ALLOW, f"agent may call {method}")
    for method in ("Network.getAllCookies", "Network.getCookies", "Network.setCookie",
                   "Network.setCookies", "Network.deleteCookies", "Network.clearBrowserCookies",
                   "Storage.getCookies", "Storage.setCookies", "Storage.clearCookies",
                   "DOMStorage.getDOMStorageItems", "DOMStorage.enable", "IndexedDB.requestData",
                   "CacheStorage.requestCacheNames", "IO.read",
                   "Target.exposeDevToolsProtocol", "Target.attachToBrowserTarget",
                   "Target.sendMessageToTarget"):
        checks.expect(verdict(rules.AGENT, method) == rules.REFUSE, f"agent may not call {method}")

    # Methods that take a path would read the browser container's own files: the
    # other clients' tokens and Chromium's profile.
    for method, params in (("DOM.setFileInputFiles", {"files": ["/run/secrets/viewer"], "nodeId": 1}),
                           ("Page.handleFileChooser", {"action": "accept", "paths": ["/run/secrets/viewer"]}),
                           ("Input.dispatchDragEvent", {"type": "drop", "x": 1, "y": 1, "data": {
                               "items": [], "files": ["/run/secrets/viewer"], "dragOperationsMask": 1}}),
                           ("Extensions.loadUnpacked", {"path": "/profile"}),
                           ("PWA.install", {"manifestId": "x", "installUrlOrBundleUrl": "file:///profile/x.swbn"}),
                           ("PWA.launchFilesInApp", {"manifestId": "x", "files": ["/run/secrets/viewer"]})):
        for role in (rules.AGENT, rules.CREDENTIALS):
            checks.expect(verdict(role, method, params) == rules.REFUSE, f"{role} may not call {method}")

    # The download methods pass without the folder the agent names. Refusing them
    # would break Playwright, whose connectOverCDP fails when the call does.
    for method in ("Browser.setDownloadBehavior", "Page.setDownloadBehavior"):
        checks.expect(verdict(rules.AGENT, method, {"behavior": "allow", "downloadPath": "/profile/x"})
                      == rules.REWRITE, f"{method} is rewritten for the agent")
        checks.expect(verdict(rules.CREDENTIALS, method) == rules.REFUSE,
                      f"the credential client may not call {method}")
        for given, want in (
                ({"behavior": "allow", "downloadPath": "/profile/x"}, {"behavior": "default"}),
                ({"behavior": "allowAndName", "downloadPath": "/profile/x", "browserContextId": "C",
                  "eventsEnabled": True},
                 {"behavior": "default", "browserContextId": "C", "eventsEnabled": True}),
                ({"behavior": "default", "downloadPath": "/profile/x"}, {"behavior": "default"}),
                ({"behavior": "deny", "downloadPath": "/profile/x"}, {"behavior": "deny"}),
                ({"behavior": ["deny"]}, {"behavior": "default"}),
                ({}, {"behavior": "default"}), (None, {"behavior": "default"}), ([], {"behavior": "default"})):
            got = rules.rewritten(method, given)
            checks.expect(got == want, f"{method} with {given} is forwarded with {want}, got {got}")

    # Non-flat sessions: a refused call wrapped in Target.sendMessageToTarget
    # never reaches the browser, and no session opens without flatten.
    for inner in ('{"id":1,"method":"Network.getAllCookies"}', '{"id":2,"method":"Runtime.evaluate"}'):
        checks.expect(verdict(rules.AGENT, "Target.sendMessageToTarget",
                              {"sessionId": "S", "message": inner}) == rules.REFUSE,
                      f"agent may not send {inner} through sendMessageToTarget")
    checks.expect(verdict(rules.AGENT, "Target.attachToTarget", {"targetId": "T", "flatten": True})
                  == rules.ALLOW, "agent may attach flattened")
    for params in ({"targetId": "T"}, {"targetId": "T", "flatten": False},
                   {"targetId": "T", "flatten": "true"}, None):
        checks.expect(verdict(rules.AGENT, "Target.attachToTarget", params) == rules.REFUSE,
                      f"agent may not attach non-flat with {params}")
    for params in ({"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True},
                   {"autoAttach": False, "waitForDebuggerOnStart": False}):
        checks.expect(verdict(rules.AGENT, "Target.setAutoAttach", params) == rules.ALLOW,
                      f"agent may set auto-attach with {params}")
    for params in ({"autoAttach": True, "waitForDebuggerOnStart": False},
                   {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": False}, None):
        checks.expect(verdict(rules.AGENT, "Target.setAutoAttach", params) == rules.REFUSE,
                      f"agent may not auto-attach non-flat with {params}")

    # Fetch: the dialog-bridge pattern only, auth interception off.
    for pattern in (DIALOG, "http://hermes-dialog-bridge.invalid/", DIALOG.rstrip("*") + "dialog"):
        checks.expect(verdict(rules.AGENT, "Fetch.enable",
                              {"patterns": [{"urlPattern": pattern, "requestStage": "Request"}],
                               "handleAuthRequests": False}) == rules.ALLOW,
                      f"Fetch.enable passes for the dialog-bridge pattern {pattern!r}")
    for pattern in ("http://hermes-dialog-bridge.invalid.evil.example/*", "http://*", 7):
        checks.expect(verdict(rules.AGENT, "Fetch.enable",
                              {"patterns": [{"urlPattern": pattern}]}) == rules.REFUSE,
                      f"Fetch.enable is refused for the pattern {pattern!r}")
    checks.expect(verdict(rules.AGENT, "Fetch.enable",
                          {"patterns": [{"urlPattern": DIALOG}], "handleAuthRequests": True}) == rules.REFUSE,
                  "Fetch.enable with auth interception is refused")
    checks.expect(verdict(rules.AGENT, "Fetch.enable",
                          {"patterns": [{"urlPattern": DIALOG}, {"urlPattern": "https://*"}]}) == rules.REFUSE,
                  "Fetch.enable with a second pattern is refused")
    checks.expect(verdict(rules.AGENT, "Fetch.enable", {}) == rules.REFUSE,
                  "Fetch.enable with no pattern is refused (every request pauses)")
    for method in ("Fetch.disable", "Fetch.continueRequest", "Fetch.fulfillRequest", "Fetch.failRequest"):
        checks.expect(verdict(rules.AGENT, method) == rules.ALLOW, f"{method} answers a paused request")
    for method in ("Fetch.continueWithAuth", "Fetch.getResponseBody", "Fetch.takeResponseBodyAsStream"):
        checks.expect(verdict(rules.AGENT, method) == rules.REFUSE, f"{method} is refused")

    # Browser.close is answered by the gateway, not forwarded.
    checks.expect(verdict(rules.AGENT, "Browser.close") == rules.ANSWER, "Browser.close is answered here")
    checks.expect(verdict(rules.CREDENTIALS, "Browser.close") == rules.ANSWER,
                  "Browser.close is answered here for the credential client too")

    # --- the URL rule, on both navigation methods
    for method in ("Page.navigate", "Target.createTarget"):
        for url in ("file:///etc/passwd", "FILE:///etc/passwd", "  file:///etc/passwd",
                    "chrome://settings", "chrome-extension://abc/page.html", "devtools://devtools/x",
                    "chrome-untrusted://x", "view-source:file:///etc/passwd",
                    # The URL parser deletes tab, LF and CR anywhere and strips
                    # leading C0 controls, so these still open the refused scheme.
                    "fil\ne:///etc/passwd", "fi\r\nle:///etc/passwd", "chrome:\t//settings",
                    "view-source:\tfile:///x", "\x01file:///x", "\x00\x1bchrome://settings",
                    "\x0e view-source:file:///x"):
            checks.expect(verdict(rules.AGENT, method, {"url": url}) == rules.REFUSE,
                          f"{method} to {url!r} is refused")
        for url in ("https://example.com/login", "http://example.com/", "about:blank", "",
                    "https://exa\tmple.com/", " https://example.com/\n"):
            checks.expect(verdict(rules.AGENT, method, {"url": url}) == rules.ALLOW,
                          f"{method} to {url!r} passes")
        checks.expect(verdict(rules.AGENT, method, {"url": 7}) == rules.REFUSE,
                      f"{method} with a non-string url is refused")

    # --- the credential client: an allowlist, nothing else
    for method in ("Target.attachToTarget", "Target.detachFromTarget", "Target.getTargetInfo",
                   "Runtime.evaluate", "Runtime.callFunctionOn", "Network.setCookies", "Page.reload"):
        checks.expect(verdict(rules.CREDENTIALS, method) == rules.ALLOW,
                      f"the credential client may call {method}")
    for method in ("Page.navigate", "Target.createTarget", "Network.getAllCookies", "DOM.getDocument",
                   "Fetch.enable", "Target.attachToBrowserTarget", "Input.dispatchKeyEvent",
                   "Target.sendMessageToTarget"):
        checks.expect(verdict(rules.CREDENTIALS, method) == rules.REFUSE,
                      f"the credential client may not call {method}")

    # An unknown role reaches nothing.
    checks.expect(verdict("viewer", "Runtime.evaluate") == rules.REFUSE, "an unknown role calls nothing")


IMAGE_DRIVER = r'''
import asyncio
import json
import sys

sys.path.insert(0, "/app")
sys.path.insert(0, "/stack-lib")

import websockets

from gateway import rules
from gateway.server import Gateway
from testkit import fail

TOKENS = {"stack": "a" * 64, "credentials": "c" * 64}
seen = []
frames = []


async def upstream(ws):
    async for raw in ws:
        msg = json.loads(raw)
        seen.append(msg.get("method"))
        frames.append(msg)
        await ws.send(json.dumps({"id": msg.get("id"), "result": {"saw": msg.get("method")}}))


async def call(ws, method, params=None, ident=1):
    body = {"id": ident, "method": method}
    if params is not None:
        body["params"] = params
    await ws.send(json.dumps(body))
    return json.loads(await asyncio.wait_for(ws.recv(), 5))


async def status_of(url, **kwargs):
    try:
        async with websockets.connect(url, **kwargs):
            return 101
    except websockets.InvalidStatus as exc:
        return exc.response.status_code


async def main():
    up = await websockets.serve(upstream, "127.0.0.1", 0)
    up_port = up.sockets[0].getsockname()[1]
    gw = Gateway(upstream_url=f"ws://127.0.0.1:{up_port}/devtools/browser/upstream", tokens=TOKENS,
                 host="127.0.0.1", port=0)
    port = await gw.start()
    base = f"ws://127.0.0.1:{port}/devtools/browser"

    # --- authentication
    for url, why in ((f"{base}/stack", "no token"),
                     (f"{base}/stack?token=", "empty token"),
                     (f"{base}/stack?token={'b' * 64}", "another client's shape of token"),
                     (f"{base}/credentials?token={TOKENS['stack']}", "the agent token on the credential path"),
                     (f"{base}/stack?token={TOKENS['stack']}x", "a token with a suffix")):
        code = await status_of(url)
        if code != 401:
            fail(f"{why} should be 401, got {code}")
    for url in (f"{base}/boundary?token={TOKENS['stack']}", f"/json/version", f"{base}"):
        code = await status_of(url if url.startswith("ws") else f"ws://127.0.0.1:{port}{url}")
        if code != 404:
            fail(f"an unknown path should be 404, got {code}")
    code = await status_of(f"{base}/stack?token={TOKENS['stack']}", origin="https://example.com")
    if code != 403:
        fail(f"an Origin header should be 403, got {code}")

    # --- forwarding, refusals and Browser.close
    async with websockets.connect(f"{base}/stack?token={TOKENS['stack']}") as agent:
        seen.clear()
        reply = await call(agent, "Runtime.evaluate", {"expression": "1"})
        if reply.get("result", {}).get("saw") != "Runtime.evaluate":
            fail(f"an allowed call should reach the browser, got {reply}")
        refused = await call(agent, "Network.getAllCookies", None, 2)
        if "error" not in refused or refused.get("id") != 2:
            fail(f"a refused call should answer with a CDP error, got {refused}")
        if "Network.getAllCookies" in seen:
            fail("a refused call must not reach the browser")
        nav = await call(agent, "Page.navigate", {"url": "file:///etc/passwd"}, 3)
        if "error" not in nav or "Page.navigate" in seen:
            fail(f"a file: navigation should be refused here, got {nav} {seen}")
        ok = await call(agent, "Page.navigate", {"url": "https://example.com/"}, 4)
        if ok.get("result", {}).get("saw") != "Page.navigate":
            fail(f"an http navigation should pass, got {ok}")
        seen.clear()
        attach = await call(agent, "Target.attachToTarget", {"targetId": "T"}, 41)
        wrapped = await call(agent, "Target.sendMessageToTarget",
                             {"sessionId": "S", "message": json.dumps({"id": 1, "method": "Network.getAllCookies"})}, 42)
        if "error" not in attach or "error" not in wrapped or seen:
            fail(f"a non-flat attach and a wrapped call should be refused here, got {attach} {wrapped} {seen}")

        # The download methods reach the browser without the folder; the rest of
        # the frame, sessionId included, arrives as sent.
        for ident, method, behavior, want in (
                (51, "Browser.setDownloadBehavior", "allow", "default"),
                (52, "Browser.setDownloadBehavior", "allowAndName", "default"),
                (53, "Browser.setDownloadBehavior", "deny", "deny"),
                (54, "Page.setDownloadBehavior", "allow", "default"),
                (55, "Page.setDownloadBehavior", "deny", "deny")):
            frames.clear()
            sent = {"id": ident, "method": method, "sessionId": "S",
                    "params": {"behavior": behavior, "downloadPath": "/profile/x", "eventsEnabled": True}}
            await agent.send(json.dumps(sent))
            reply = json.loads(await asyncio.wait_for(agent.recv(), 5))
            if reply.get("result", {}).get("saw") != method:
                fail(f"{method} must not fail for the agent client, got {reply}")
            if frames != [{**sent, "params": {"behavior": want, "eventsEnabled": True}}]:
                fail(f"{method} {behavior} should reach the browser as {want} with no path, got {frames}")

        # A second client at the same time, as the broker is beside the driver.
        async with websockets.connect(f"{base}/credentials?token={TOKENS['credentials']}") as cred:
            fill = await call(cred, "Runtime.callFunctionOn", {"objectId": "1"}, 5)
            if fill.get("result", {}).get("saw") != "Runtime.callFunctionOn":
                fail(f"the credential client should reach the browser, got {fill}")
            refused = await call(cred, "Page.navigate", {"url": "https://example.com/"}, 6)
            if "error" not in refused:
                fail(f"the credential client may not navigate, got {refused}")

            frames.clear()
            refused = await call(cred, "Browser.setDownloadBehavior", {"behavior": "deny"}, 61)
            if "error" not in refused or frames:
                fail(f"the credential client may not set the download behavior, got {refused} {frames}")

            closed = await call(cred, "Browser.close", None, 7)
            if "result" not in closed:
                fail(f"Browser.close should answer with a result, got {closed}")
            try:
                await asyncio.wait_for(cred.recv(), 5)
            except websockets.ConnectionClosed:
                pass
            except asyncio.TimeoutError:
                fail("Browser.close should close that client's connection")
        if "Browser.close" in seen:
            fail("Browser.close must not reach the browser")
        # The other client, and the browser, are still there.
        still = await call(agent, "Runtime.evaluate", {"expression": "2"}, 8)
        if still.get("result", {}).get("saw") != "Runtime.evaluate":
            fail(f"the agent client should survive another client's Browser.close, got {still}")

    await gw.close()
    up.close()
    await up.wait_closed()
    print("image ok")


asyncio.run(main())
'''


def lock_checks(checks: Checks) -> None:
    """A profile the last container left locked opens in the next one.

    Chromium's lock is a symlink to <hostname>-<pid>, and a recreated
    container has another hostname, so Chromium would refuse the profile.
    """
    with tempfile.TemporaryDirectory() as tmp:
        profile = Path(tmp)
        (profile / "Local State").write_text("{}")
        for name, target in (("SingletonLock", "0123456789ab-15"), ("SingletonCookie", "1"),
                             ("SingletonSocket", "/tmp/org.chromium.Chromium.gone/SingletonSocket")):
            (profile / name).symlink_to(target)
        for start in ("locked", "unlocked"):
            code = chromium.launch(shutil.which("true") or "true", tmp, 9221, ":99", "1280,900").wait()
            left = sorted(os.listdir(tmp))
            checks.expect(code == 0 and left == ["Local State"],
                          f"launch clears a stale lock and nothing else ({start} profile), left {left}")


def image_name() -> str:
    return f"{os.environ.get('IMAGE_PREFIX') or 'assistant'}-web-browser:local"


def gateway_stage(checks: Checks) -> str | None:
    """Build the Dockerfile's gateway stage and return its tag, or None after a failure."""
    name = f"{os.environ.get('IMAGE_PREFIX') or 'assistant'}-web-browser-gateway:test"
    out = subprocess.run(["docker", "build", "-q", "--target", "gateway", "-t", name,
                          str(ROOT / "compose" / "web-browser")], capture_output=True, text=True)
    if out.returncode != 0:
        checks.fail(f"image checks: building the gateway stage failed:\n{out.stdout}{out.stderr}")
        return None
    return name


def profile_checks(checks: Checks, image: str) -> None:
    """A named volume at /profile is writable by whatever user compose sets.

    Docker gives an empty volume the owner and mode of the image's directory
    and leaves a volume that holds something alone.
    """
    made: list[str] = []

    def volume() -> str:
        name = f"web-browser-profile-test-{uuid.uuid4().hex[:12]}"
        made.append(name)
        subprocess.run(["docker", "volume", "create", name], check=True, capture_output=True)
        return name

    def run(user: str, vol: str, script: str, target: str = "/profile") -> tuple[int, str]:
        out = subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only",
                              *(["--cap-drop", "ALL"] if user != "0:0" else []),
                              "--security-opt", "no-new-privileges:true", "--user", user,
                              "-v", f"{vol}:{target}", "--entrypoint", "/bin/sh", image, "-ec", script],
                             capture_output=True, text=True)
        return out.returncode, (out.stdout + out.stderr).strip()

    # As Chromium leaves it: a private directory in the volume's root.
    write = "mkdir -m 0700 /profile/Default && echo kept > /profile/Default/Cookies"
    read = "cat /profile/Default/Cookies && echo more >> /profile/Default/Cookies"

    def new_volume(user: str) -> None:
        vol = volume()
        code, text = run(user, vol, write)
        checks.expect(code == 0, f"{user} can write a new profile volume: {text}")
        code, text = run(user, vol, read)
        checks.expect(code == 0 and text == "kept", f"{user} keeps its profile on the next start: {text}")

    def old_empty_volume() -> None:
        # What an image without /profile left behind: empty, root's, 0755.
        vol = volume()
        code, text = run("0:0", vol, "chown 0:0 /old && chmod 0755 /old && stat -c '%u:%g %a' /old", "/old")
        checks.expect(code == 0 and text == "0:0 755", f"the old volume is set up: {text}")
        code, text = run("23456:34567", vol, write)
        checks.expect(code == 0, f"an empty root-owned volume becomes writable: {text}")

    def populated_volume() -> None:
        # Chowned by hand and holding a profile: it stays as it is.
        vol = volume()
        code, text = run("0:0", vol, "chmod 0755 /old && mkdir -m 0700 /old/Default && "
                         "echo kept > /old/Default/Cookies && chown -R 1000:1000 /old", "/old")
        checks.expect(code == 0, f"the populated volume is set up: {text}")
        code, text = run("1000:1000", vol, f"stat -c '%u:%g %a' /profile /profile/Default && {read}")
        checks.expect(code == 0 and text.split("\n") == ["1000:1000 755", "1000:1000 700", "kept"],
                      f"a populated profile volume is left alone: {text}")

    try:
        # Each case has its own volume, so they run side by side.
        with ThreadPoolExecutor() as pool:
            cases = [pool.submit(new_volume, user) for user in ("1000:1000", "501:20", "23456:34567")]
            cases += [pool.submit(old_empty_volume), pool.submit(populated_volume)]
        for case in cases:
            case.result()
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", *made], capture_output=True)


def image_checks(checks: Checks, argv: list[str]) -> None:
    if "--host-only" in argv:
        return
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        if "--image" in argv:
            checks.fail("image checks: Docker is not running")
        else:
            soft_skip("image checks (Docker is not running)", checks.fail)
        return
    stage = gateway_stage(checks)
    if stage is None:
        return
    profile_checks(checks, stage)
    name = image_name()
    if subprocess.run(["docker", "image", "inspect", name], capture_output=True).returncode != 0:
        name = stage
    out = subprocess.run(["docker", "run", "--rm", "-i", "--network", "none",
                          "-v", f"{ROOT / 'scripts' / 'lib' / 'testkit.py'}:/stack-lib/testkit.py:ro",
                          "--entrypoint", "/usr/bin/python3", name, "-c", IMAGE_DRIVER],
                         capture_output=True, text=True)
    if out.returncode != 0 or "image ok" not in out.stdout:
        checks.fail(f"image checks ({name}):\n{out.stdout}{out.stderr}")
    else:
        print(f"image ok ({name})")


def main() -> None:
    checks = Checks()
    host_checks(checks)
    lock_checks(checks)
    image_checks(checks, sys.argv[1:])
    checks.finish("ok web-browser gateway")


if __name__ == "__main__":
    main()
