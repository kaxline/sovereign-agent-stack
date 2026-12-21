#!/usr/bin/env python3
"""Checks for the broker's sign-in routes, unlock and save-login, against a fake signer.

Stdlib only, apart from the tests marked @image_only. Same harness as
scripts/test-bitwarden-broker.py (scripts/lib/bw_testkit.py): fake-bw.py as the
bw executable, a synthetic vault, and a search of every captured output for the
run's synthetic secrets. A fake signer listens on a temp socket.

The @image_only tests need websockets for the fake DevTools server, so they run
inside the pinned Hermes image (scripts/lib/hermes_image.py) with scripts/ and
compose/bitwarden-broker/ mounted read-only, and skip when the image is absent.
BITWARDEN_TEST_IMAGE runs them in the broker image instead.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compose" / "bitwarden-broker"))
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import expect, fail  # noqa: E402

import hermes_image  # noqa: E402
from broker import bwcli, cdp, origins, signin  # noqa: E402
from bw_testkit import (  # noqa: E402
    API_TOKEN, BROKER_PKG, Broker, COLLECTION, FOLDER_AGENT, FOLDER_OTHER, FakeSigner, ITEM_PASSWORDS, MASTER, Run,
    SIGNIN_ORIGIN, STACK_VALUE, TARGET, TOTP_SEED, UNKNOWN_PAGE, WRONG_PASSWORD, ax_node, ax_page,
    broker_cli, broker_run, captured, collect_tests, fake_cdp, fake_signer, handle, image_only,
    login_item, stack_vault, unlock_cli, vault_data,
)


# --- Sign-in routes, with a fake signer on a temp socket --------------------

LOGIN_URL = "https://login.example.com/session?next=/home"
SIGNIN_URI = "https://login.example.com/signin?next=/home"
IDP_ORIGIN = "https://sso.example.com"


def ax_error(code, status) -> dict:
    return {"error": code, "status": status}


def signin_vault() -> dict:
    """Item A on login.example.com with a TOTP key; item E on good.example.com with an IdP origin."""
    data = vault_data()
    data["items"] = [
        login_item("A", FOLDER_AGENT, uris=[(SIGNIN_URI, None)], totp=TOTP_SEED),
        login_item("E", FOLDER_AGENT, uris=[("https://good.example.com", None)], in_page=False, fields=[
            {"name": "agent-signin-idp", "value": IDP_ORIGIN, "type": 0}]),
    ]
    return data


def signin_body(**extra) -> dict:
    return {"target_id": TARGET, "browser": "stack", **extra}


def expect_no_canaries(texts, values, msg: str) -> None:
    """None of ``values`` appears in ``texts``, in any encoding the digest redaction scrubs."""
    from broker import digest_redaction
    blob = "\n".join(texts).encode("utf-8", "surrogatepass")
    for value in values:
        for form in digest_redaction.FORMS:
            expect(digest_redaction._encode(value, form) not in blob,
                   f"{msg}: the {form} form of a value appeared in a reply")


def test_signin_routes_keep_tcp_checks() -> None:
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b) as fake:
            for auth in (None, "", f"Bearer {API_TOKEN}x", "Bearer", f"Basic {API_TOKEN}"):
                got = b.call("POST", "/signin/cancel", {}, headers={"Authorization": auth or ""})
                expect(got == (401, {"error": "unauthorized"}), f"Authorization {auth!r}: {got}")
            got = b.call("POST", "/signin/cancel", {}, headers={"Origin": "https://evil.example.com"})
            expect(got == (403, {"error": "origin_refused"}), f"a request with Origin: {got}")
            got = b.call("POST", "/signin/cancel", {}, headers={"Content-Type": "text/plain"})
            expect(got == (415, {"error": "unsupported_media_type"}), f"a POST without JSON: {got}")
            expect(b.call("GET", "/signin/cancel") == (405, {"error": "method_not_allowed"}), "GET /signin/cancel")
            for body, route in (({"ref": 1, "extra": 1}, "/signin/click"), ({}, "/signin/click"),
                                ({"ref": 0}, "/signin/click"), ({"ref": True}, "/signin/click"),
                                ({"ref": 1, "text": 7}, "/signin/type"),
                                ({"ref": 1, "field": "username"}, "/signin/fill"),
                                ({"handle": 7, "target_id": TARGET, "browser": "stack"}, "/signin/start"),
                                ({"handle": "x", "target_id": TARGET, "browser": 8}, "/signin/start"),
                                ({"browser": "stack"}, "/signin/finish"),
                                ({"target_id": TARGET, "browser": ""}, "/signin/finish")):
                got = b.call("POST", route, body)
                expect(got[0] == 400 and got[1] == {"error": "bad_request"}, f"{route} {body}: {got}")
            expect(fake.calls == [], f"a refused request reached the signer: {fake.routes()}")
            expect(b.call("POST", "/signin/cancel", {}) == (200, {"cancelled": True}), "/signin/cancel")
            expect(fake.routes() == ["/session/end"], f"cancel sent {fake.routes()}")
        b.stop()
        b.expect_clean()


def test_no_route_returns_canary() -> None:
    """Every /signin/ route, with the fake signer scripted to need a password and a TOTP code."""
    pages = [ax_page(SIGNIN_ORIGIN, ax_node(1, "textbox", "Password"), ax_node(2, "button", "Sign in")),
             ax_page(SIGNIN_ORIGIN, ax_node(1, "textbox", "One-time code"), ax_node(2, "button", "Verify")),
             # An IdP origin at the end, so the sequence stops there and the session stays
             # open for the routes the test drives by hand.
             ax_page(IDP_ORIGIN, ax_node(1, "StaticText", "", "Continue"))]
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        a = handle("personal", "A")
        with fake_signer(b, pages=pages) as fake:
            b.call("POST", "/signin/start", signin_body(handle=a))
            b.call("POST", "/signin/snapshot", {})
            b.call("POST", "/signin/click", {"ref": 2})
            b.call("POST", "/signin/type", {"ref": 1, "text": "someone@example.com"})
            b.call("POST", "/signin/fill", {"ref": 1, "field": "password"})
            b.call("POST", "/signin/fill", {"ref": 1, "field": "totp"})
            b.call("POST", "/signin/finish", signin_body())
            b.call("POST", "/signin/cancel", {})
            written = [body["value"] for body in fake.bodies("/session/fill")]
        expect(ITEM_PASSWORDS["A"] in written, f"the password never reached the signer: {len(written)} fills")
        codes = [v for v in written if v != ITEM_PASSWORDS["A"]]
        expect(codes and all(c.isdigit() for c in codes), f"no TOTP code reached the signer: {len(codes)}")
        expect_no_canaries(b.bodies, written, "/signin routes")
        b.stop()
        b.expect_clean(extra_secrets=codes)


def test_sequence_opens_the_item_uri() -> None:
    """The item's URI names a path, so the sign-in opens that page, not the site root."""
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b) as fake:
            got = b.call("POST", "/signin/start", signin_body(handle=handle("personal", "A")))
            expect(got[0] == 200, f"/signin/start {got}")
            opened = fake.bodies("/session/open")[0]
            expect(opened["url"] == SIGNIN_URI, f"opened {opened['url']!r}, want {SIGNIN_URI!r}")
            # The signer loads a URL only when its normalized origin is in allowed
            # (signer/session.py:url_allowed), which the item's first origin is.
            expect(origins.normalize_origin(opened["url"]) == SIGNIN_ORIGIN
                   and opened["allowed"][0] == SIGNIN_ORIGIN,
                   f"the URI is not on an allowed origin: {opened}")
            status, items = b.call("GET", "/items")
            listed = next(i for i in items if i["handle"] == handle("personal", "A"))
            expect(listed["origins"] == [SIGNIN_ORIGIN], f"/items still lists origins: {listed}")
        b.stop()
        b.expect_clean()


LADDER_LOGIN = ax_page(SIGNIN_ORIGIN, ax_node(1, "textbox", "Username"),
                       ax_node(2, "textbox", "Password"), ax_node(3, "button", "Log in"))
LADDER_USERNAME_ONLY = ax_page(SIGNIN_ORIGIN, ax_node(1, "textbox", "Email"),
                               ax_node(2, "button", "Next"))
INVITE_URI = "https://login.example.com/invite/AAAAAAAAAAAAAAAAAAAA"


def invite_vault(extra_uris=()) -> dict:
    """Item A whose only saved URI is a single-use invitation link."""
    data = vault_data()
    uris = [(INVITE_URI, None)] + [(uri, None) for uri in extra_uris]
    data["items"] = [login_item("A", FOLDER_AGENT, uris=uris, in_page=False)]
    return data


def ladder_start(fake_kwargs, vault=None):
    """One /signin/start against ``vault``, returning (status, body, fake)."""
    with broker_run(vault=vault or invite_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b, **fake_kwargs) as fake:
            got = b.call("POST", "/signin/start", signin_body(handle=handle("personal", "A")))
            urls = [body["url"] for route, body in fake.calls
                    if route in ("/session/open", "/session/navigate")]
            routes = [r for r in fake.routes()
                      if r in ("/session/open", "/session/navigate", "/session/snapshot")]
            status_body = got
        b.stop()
        b.expect_clean()
    return status_body, urls, routes


def test_open_walks_to_the_first_page_with_a_login_form() -> None:
    """The item's only URI is an invitation, so the ladder walks on to the login page."""
    (status, body), urls, routes = ladder_start({"pages": [UNKNOWN_PAGE, LADDER_LOGIN]})
    expect(status == 200, f"/signin/start: {status} {body}")
    expect(not any("invite" in url for url in urls), f"a single-use URI was opened: {urls}")
    expect(urls[0] == SIGNIN_ORIGIN + "/", f"the origin root is first: {urls}")
    expect(urls[1] == SIGNIN_ORIGIN + "/login", f"then the first well-known path: {urls}")
    expect(routes == ["/session/open", "/session/navigate"], f"one open then navigates: {routes}")


def test_open_stops_at_a_username_only_page() -> None:
    """A two-step login shows the identifier field first; that is a login form."""
    (status, body), urls, routes = ladder_start({"pages": [LADDER_USERNAME_ONLY, LADDER_LOGIN]})
    expect(status == 200, f"/signin/start: {status} {body}")
    expect(routes == ["/session/open"], f"the ladder stopped at the first page: {routes}")


def test_open_carries_on_past_page_error_and_origin_mismatch() -> None:
    """A candidate that will not load is a miss, not the end of the sign-in."""
    pages = [ax_error("page_error", 502), ax_error("origin_mismatch", 403), LADDER_LOGIN]
    (status, body), urls, routes = ladder_start({"pages": pages})
    expect(status == 200, f"/signin/start after two bad candidates: {status} {body}")
    expect(len(routes) == 3, f"every candidate tried: {routes}")


def test_open_stops_the_ladder_on_timeout() -> None:
    """timeout ends the signer's session, so the ladder cannot navigate again."""
    pages = [UNKNOWN_PAGE, ax_error("timeout", 504), LADDER_LOGIN]
    (status, body), urls, routes = ladder_start({"pages": pages})
    expect((status, body) == (504, {"error": "timeout"}), f"timeout surfaces: {status} {body}")
    expect(len(routes) == 2, f"no navigate after timeout: {routes}")


def test_open_caps_navigations() -> None:
    """Six navigations at most, however many candidates an item has."""
    extra = tuple(f"https://login.example.com/p{n}" for n in range(8))
    (status, body), urls, routes = ladder_start({"pages": [UNKNOWN_PAGE]},
                                                vault=invite_vault(extra_uris=extra))
    expect(len(routes) == 6, f"capped at six navigations: {routes}")
    expect(status == 200, f"the last snapshot is returned: {status} {body}")


def test_open_returns_the_last_snapshot_when_nothing_matches() -> None:
    """No login form anywhere: the agent gets a snapshot to carry on from, not an error."""
    (status, body), urls, routes = ladder_start({"pages": [UNKNOWN_PAGE]})
    expect((status, body) == (200, UNKNOWN_PAGE), f"snapshot, not an error: {status} {body}")


def test_open_raises_the_real_error_when_the_browser_never_started() -> None:
    """Chromium failing to start is page_error; the next candidate must not turn it into no_session."""
    (status, body), urls, routes = ladder_start(
        {"pages": [ax_error("page_error", 502), LADDER_LOGIN], "session_on_failed_open": False})
    expect((status, body) == (502, {"error": "page_error"}), f"page_error surfaces: {status} {body}")
    expect(routes == ["/session/open"], f"no navigate without a session: {routes}")


def test_open_does_not_return_a_snapshot_of_a_page_the_signer_left() -> None:
    """A miss can leave the browser elsewhere, so the snapshot kept from an earlier
    candidate is stale: the broker asks what the signer shows now instead."""
    pages = [UNKNOWN_PAGE, ax_error("origin_mismatch", 403)]
    (status, body), urls, routes = ladder_start({"pages": pages})
    expect((status, body) == (403, {"error": "origin_mismatch"}),
           f"the real state surfaces instead of a stale 200: {status} {body}")
    expect("/session/snapshot" in routes, f"the signer was asked for the current page: {routes}")


def test_handover_keeps_the_signers_cookie_rule() -> None:
    """The handover applies the signer's cookie rule again, with the same outcome."""
    sys.path.insert(0, str(ROOT / "compose" / "bitwarden-signin"))
    from signer import cookies as signer_cookies  # the signer runs in its own container, so this is a copy

    item_origins = ("https://app.example.com", "https://login.example.com:8443")
    jar = [{"name": n, "value": "v", "domain": d} for n, d in (
        ("exact", "app.example.com"), ("parent", ".example.com"), ("ported", "login.example.com"),
        ("sibling", "other.example.com"), ("idp", "sso.idp.test"), ("idp-domain", ".idp.test"),
        ("hostonly-parent", "example.com"), ("tld", ".com"), ("empty", ""))]
    kept = [c["name"] for c in signer_cookies.select(jar, item_origins)]
    hosts = origins.origin_hosts(item_origins)
    mine = [c["name"] for c in cdp._cookie_params(jar, hosts)]
    expect(kept == ["exact", "parent", "ported"], f"the signer keeps {kept}")
    expect(mine == kept, f"the handover keeps {mine}, the signer {kept}")
    expect(cdp._cookie_params(jar, set()) == [], "no item host, no cookie")


def test_fill_uses_item_origins_only() -> None:
    """The IdP origin is allowed for a click and left out of a fill and the export."""
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        e = handle("personal", "E")
        with fake_signer(b, pages=[ax_page("https://good.example.com",
                                           ax_node(1, "StaticText", "", "Hello"))]) as fake:
            status, _ = b.call("POST", "/signin/start", signin_body(handle=e))
            expect(status == 200, f"/signin/start {status}")
            b.call("POST", "/signin/click", {"ref": 1})
            b.call("POST", "/signin/fill", {"ref": 1, "field": "password"})
            b.call("POST", "/signin/finish", signin_body())
            allowed = {route: body["allowed"] for route, body in fake.calls if "allowed" in body}
        both = ["https://good.example.com", IDP_ORIGIN]
        expect(allowed["/session/open"] == both, f"open allowed {allowed['/session/open']}")
        expect(allowed["/session/click"] == both, f"click allowed {allowed['/session/click']}")
        expect(allowed["/session/fill"] == ["https://good.example.com"],
               f"fill allowed {allowed['/session/fill']}")
        expect(allowed["/session/export"] == ["https://good.example.com"],
               f"export allowed {allowed['/session/export']}")
        b.stop()
        b.expect_clean()


def test_submit_prefers_the_form_button_over_the_navigation() -> None:
    """Real login pages: a one-word button name, and a navigation button above the form.

    practice.expandtesting.com/login puts a "Demos" menu button before the
    fields and names its submit "Login". The sequence used to match neither
    name and fall back to the first button on the page, so it clicked the menu.
    """
    nav_then_form = [ax_node(1, "button", "Demos"), ax_node(2, "textbox", "Username"),
                     ax_node(3, "textbox", "Password"), ax_node(4, "button", "Login")]
    expect(signin._last_field(nav_then_form) == 3, "the last field the sequence recognises")
    expect(signin._submit(nav_then_form, signin._last_field(nav_then_form)) == 4,
           "the submit button after the fields, not the navigation above them")
    for name in ("Login", "Log in", "Signin", "Sign in", "Sign On", "Submit", "Next",
                 "Continue", "Verify"):
        nodes = [ax_node(1, "textbox", "Password"), ax_node(2, "button", name)]
        expect(signin._submit(nodes, 1) == 2, f"a button named {name!r} is a submit")
    for name in ("Demos", "Sign up", "Register", "Help"):
        expect(not signin._SUBMIT.search(name), f"a button named {name!r} is not a submit")
    # No name matches: the first button after the fields, not the first on the page.
    unnamed = [ax_node(1, "button", "Demos"), ax_node(2, "textbox", "Password"),
               ax_node(3, "button", ""), ax_node(4, "button", "")]
    expect(signin._submit(unnamed, 2) == 3, "the first button below the fields")
    # Nothing below them: the page's buttons as a whole, named first.
    above = [ax_node(1, "button", "Demos"), ax_node(2, "button", "Log in"),
             ax_node(3, "textbox", "Password")]
    expect(signin._submit(above, 3) == 2, "a named button above the fields when none is below")
    expect(signin._submit([ax_node(1, "textbox", "Password")], 1) is None, "no button, no ref")


def test_auto_sequence_clicks_the_form_button_not_the_navigation() -> None:
    """End to end through the broker: the click lands on the form's own button."""
    login = ax_page(SIGNIN_ORIGIN, ax_node(1, "button", "Demos"),
                    ax_node(2, "textbox", "Username"), ax_node(3, "textbox", "Password"),
                    ax_node(4, "button", "Login"))
    # Off the item's origins, so the sequence returns the snapshot and needs no handover.
    after = ax_page(IDP_ORIGIN, ax_node(1, "StaticText", "", "Signed in"))
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b, pages=[login, after]) as fake:
            got = b.call("POST", "/signin/start", signin_body(handle=handle("personal", "A")))
            expect(got == (200, after), f"/signin/start: {got}")
            clicks = [body["ref"] for body in fake.bodies("/session/click")]
            expect(clicks == [4], f"the sequence clicked {clicks}, want the Login button (4)")
            expect(fake.bodies("/session/type")[0]["ref"] == 2, "the username field")
            expect(fake.bodies("/session/fill")[0]["ref"] == 3, "the password field")
        b.stop()
        b.expect_clean()


def test_auto_sequence_returns_snapshot_on_unknown_page() -> None:
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b) as fake:
            got = b.call("POST", "/signin/start", signin_body(handle=handle("personal", "A")))
            expect(got == (200, UNKNOWN_PAGE), f"/signin/start on an unknown page: {got}")
            # The ladder walks the candidates; what this test pins is that the
            # sequence itself took no action on a page it does not understand.
            acted = [r for r in fake.routes() if r not in ("/session/open", "/session/navigate")]
            expect(acted == [], f"the sequence acted: {acted}")
            # The session stays open, so the agent can drive it with the other routes.
            expect(b.call("POST", "/signin/snapshot", {}) == (200, UNKNOWN_PAGE), "/signin/snapshot")
        b.stop()
        b.expect_clean()


def test_auto_sequence_returns_snapshot_when_the_password_is_on_an_idp_origin() -> None:
    """A password field on the IdP origin ends the sequence with the snapshot, not a 403.

    The signer takes a secret only for an item origin, so the fill is refused with
    origin_mismatch. The sequence cannot continue, and the spec has it return the
    page it is on so the agent can carry on with the other routes.
    """
    page = ax_page(IDP_ORIGIN, ax_node(1, "textbox", "Password"), ax_node(2, "button", "Sign in"))
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b, pages=[page], refuse={"/session/fill": ("origin_mismatch", 403)}) as fake:
            got = b.call("POST", "/signin/start", signin_body(handle=handle("personal", "E")))
            expect(got == (200, page), f"/signin/start with the password on the IdP origin: {got}")
            expect("/session/fill" in fake.routes(), f"the fill was not tried: {fake.routes()}")
            expect("/session/end" not in fake.routes(), f"the session was ended: {fake.routes()}")
            # The session stays open: the agent drives the rest with the other routes.
            expect(b.call("POST", "/signin/snapshot", {}) == (200, page), "/signin/snapshot")
            expect(b.call("POST", "/signin/cancel", {}) == (200, {"cancelled": True}), "/signin/cancel")
        b.stop()
        b.expect_clean()


def test_redirect_off_origin_then_cancel() -> None:
    """A click that lands off the item's and IdP's origins refuses, and cancel still ends the session."""
    pages = [ax_page(SIGNIN_ORIGIN, ax_node(1, "textbox", "Username"), ax_node(2, "button", "Next")),
             ax_error("origin_mismatch", 403)]
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b, pages=pages) as fake:
            got = b.call("POST", "/signin/start", signin_body(handle=handle("personal", "A")))
            expect(got == (403, {"error": "origin_mismatch"}), f"/signin/start after a redirect: {got}")
            expect("/session/end" not in fake.routes(), f"the session was ended: {fake.routes()}")
            expect(b.call("POST", "/signin/snapshot", {}) == (403, {"error": "origin_mismatch"}),
                   "/signin/snapshot off origin")
            expect(b.call("POST", "/signin/cancel", {}) == (200, {"cancelled": True}), "/signin/cancel")
            expect(fake.session is False, "cancel left the signer session open")
        b.stop()
        b.expect_clean()


def test_busy_and_cancel_from_any_caller() -> None:
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        a = handle("personal", "A")
        with fake_signer(b) as fake:
            expect(b.call("POST", "/signin/start", signin_body(handle=a))[0] == 200, "the first sign-in")
            got = b.call("POST", "/signin/start", signin_body(handle=a))
            expect(got == (409, {"error": "busy"}), f"a second sign-in: {got}")
            expect(b.call("POST", "/signin/cancel", {}) == (200, {"cancelled": True}), "/signin/cancel")
            expect(fake.session is False, "the signer session is still open after cancel")
            expect(b.call("POST", "/signin/start", signin_body(handle=a))[0] == 200, "sign-in after cancel")
            expect(b.call("POST", "/signin/cancel", {})[0] == 200, "cancel again")
            # With no session open, the other routes refuse without calling the signer.
            before = len(fake.calls)
            for route, body in (("/signin/snapshot", {}), ("/signin/click", {"ref": 1}),
                                ("/signin/type", {"ref": 1, "text": "x"}),
                                ("/signin/fill", {"ref": 1, "field": "password"}),
                                ("/signin/finish", signin_body())):
                got = b.call("POST", route, body)
                expect(got == (409, {"error": "no_session"}), f"{route} with no session: {got}")
            expect(len(fake.calls) == before, f"a no_session route called the signer: {fake.routes()}")
        b.stop()
        b.expect_clean()


def test_startup_ends_stale_session() -> None:
    """A session left by a crashed turn is ended when the broker starts."""
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        fake = FakeSigner(b.signin_socket, open_session=True)
        fake.start()
        try:
            b.start(unlocked=["personal"])
            b.wait_for(lambda: "/session/end" in fake.routes(), "the broker ended the stale session")
            expect(fake.session is False, "the stale session is still open")
            got = b.call("POST", "/signin/start", signin_body(handle=handle("personal", "A")))
            expect(got[0] == 200, f"a sign-in after the stale session was ended: {got}")
        finally:
            fake.stop()
        b.stop()
        b.expect_clean()


def test_health_signer_down() -> None:
    with broker_run(vault=signin_vault()) as b:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        status, health = b.call("GET", "/health")
        expect(status == 200 and health["signer"] == "down", f"/health without a signer: {health}")
        code, out, err = broker_cli(b, "signer")
        expect(code == 0 and out.strip() == "down", f"cli signer with no signer: {code} {out!r} {err}")
        with fake_signer(b):
            expect(b.call("GET", "/health")[1]["signer"] == "ready", "/health with the signer ready")
            code, out, err = broker_cli(b, "signer")
            expect(code == 0 and out.strip() == "ready", f"cli signer: {code} {out!r} {err}")
            b.call("POST", "/signin/start", signin_body(handle=handle("personal", "A")))
            expect(b.call("GET", "/health")[1]["signer"] == "busy", "/health with a session open")
            b.call("POST", "/signin/cancel", {})
        with fake_signer(b, health="sandbox_unavailable"):
            expect(b.call("GET", "/health")[1]["signer"] == "sandbox_unavailable",
                   "/health with no sandbox")
        b.stop()
        b.expect_clean()


def test_socket_serves_no_secrets() -> None:
    with broker_run(vault=stack_vault()) as b:
        # A key the broker does not know is ignored: the account lists its own scope as usual.
        b.add_account("personal", extra={"secrets_item_scope": "folder:Stack"})
        b.start(unlocked=["personal"])
        mode = stat.S_IMODE(b.socket.stat().st_mode)
        expect(mode == 0o600, f"socket mode {oct(mode)}")
        expect(b.sock_call("GET", "/secrets") == (404, {"error": "not_found"}), "socket /secrets")
        expect(b.call("GET", "/secrets") == (404, {"error": "not_found"}), "TCP /secrets")
        expect(sorted(b.handles()) == [handle("personal", "A"), handle("personal", "E")], f"handles {b.handles()}")
        expect(b.sock_call("GET", "/items") == (404, {"error": "not_found"}), "the socket serves no TCP routes")
        b.stop()
        expect(not b.socket.exists(), "the socket is removed on stop")
        b.expect_clean(extra_secrets=[STACK_VALUE])


def test_unlock_over_socket() -> None:
    with broker_run() as b:
        b.add_account("manual", unlock="manual")
        b.add_account("personal")
        b.start(unlocked=["personal"])
        expect(b.state("manual") == "locked", "a manual account starts locked")

        code, out = unlock_cli(b, "manual", stdin=WRONG_PASSWORD + "\n")
        expect(code == 2, f"wrong password exit {code}: {out}")
        expect(b.state("manual") == "locked", f"after a wrong password: {b.state('manual')}")
        code, out = unlock_cli(b, "nobody", stdin=MASTER + "\n")
        expect(code == 3, f"unknown slug exit {code}")
        code, out = unlock_cli(b, "personal", stdin=MASTER + "\n")
        expect(code == 3, f"stored account exit {code}")
        code, out = unlock_cli(b, "manual", stdin=MASTER + "\n")
        expect(code == 0, f"unlock exit {code}: {out}")
        expect(b.state("manual") == "unlocked", "unlocked over the socket")
        expect(handle("manual", "A") in b.handles(), "a manual account's items are listed once unlocked")
        code, out = unlock_cli(b, "--lock", "manual")
        expect(code == 0 and b.state("manual") == "locked", f"lock exit {code}, state {b.state('manual')}")
        expect(handle("manual", "A") not in b.handles(), "items vanish after lock")
        code, out = unlock_cli(b, "--lock", "personal")
        expect(code == 3, f"lock of a stored account exit {code}")
        status, _ = b.sock_call("POST", "/unlock", {"slug": "manual"})
        expect(status == 400, f"unlock with no password {status}")

        for entry in b.run.log_lines():
            expect(MASTER not in json.dumps(entry) and WRONG_PASSWORD not in json.dumps(entry), "password in bw argv")
        b.stop()
        code, out = unlock_cli(b, "manual", stdin=MASTER + "\n")
        expect(code == 1, f"broker down exit {code}")
        b.expect_clean()


SAVE_PW = "new-site-pw-1234567890"
SAVE_PW_2 = "replaced-pw-0987654321"


def _save(bw, **kw):
    args = {"name": "new.example.com", "origin": "https://new.example.com", "username": "sam@example.com",
            "password": SAVE_PW}
    args.update(kw)
    return bw.save_login(**args)


def _argv_calls(run, *prefix):
    return [e for e in run.log_lines() if e["argv"][:len(prefix)] == list(prefix)]


def _vault_item(run, ident):
    return next(i for i in json.loads(run.vault_file.read_text(encoding="utf-8"))["items"] if i["id"] == ident)


def _no_password_in_argv(run, *values):
    for entry in run.log_lines():
        for value in values:
            expect(value not in json.dumps(entry), "a saved password reached bw's argv or environment names")


def test_save_login_creates_once_with_stdin_payload() -> None:
    with tempfile.TemporaryDirectory() as tmp, captured() as out:
        run = Run(Path(tmp))
        bw = run.bw(run.account("personal"))
        bw.login()
        bw.unlock()
        new_id, created = _save(bw)
        expect(created, "save_login reports a new item")
        expect(len(_argv_calls(run, "create", "item")) == 1, "bw create item runs once")
        _no_password_in_argv(run, SAVE_PW)
        item = _vault_item(run, new_id)
        expect(item["folderId"] == FOLDER_AGENT, f"folder {item['folderId']}")
        expect(item["name"] == "new.example.com" and item["type"] == 1, "name and type")
        expect(item["login"]["username"] == "sam@example.com" and item["login"]["password"] == SAVE_PW,
               "username and password stored")
        expect([u["uri"] for u in item["login"]["uris"]] == ["https://new.example.com"], "origin stored as the uri")
        expect(any(i["id"] == new_id for i in bw.cached_items()), "the new item is listed after the save")
        run.expect_clean(out.getvalue(), extra_secrets=(SAVE_PW,))


def test_save_login_folder_scope_creates_missing_folder() -> None:
    with tempfile.TemporaryDirectory() as tmp, captured() as out:
        run = Run(Path(tmp), folders=[{"id": FOLDER_OTHER, "name": "Other"}])
        bw = run.bw(run.account("personal"))
        bw.login()
        bw.unlock()
        new_id, _ = _save(bw)
        folders = json.loads(run.vault_file.read_text(encoding="utf-8"))["folders"]
        agent = [f["id"] for f in folders if f["name"] == "Agent"]
        expect(len(agent) == 1, f"one Agent folder created, got {agent}")
        expect(agent and _vault_item(run, new_id)["folderId"] == agent[0], "item is in the new folder")
        order = [e["argv"][:2] for e in run.log_lines() if e["argv"][:1] == ["create"]]
        expect(order == [["create", "folder"], ["create", "item"]], f"create order {order}")
        run.expect_clean(out.getvalue(), extra_secrets=(SAVE_PW,))


def test_save_login_collection_scope_sets_org() -> None:
    with tempfile.TemporaryDirectory() as tmp, captured() as out:
        run = Run(Path(tmp))
        bw = run.bw(run.account("org", scope=f"collection:{COLLECTION}"))
        bw.login()
        bw.unlock()
        new_id, _ = _save(bw)
        item = _vault_item(run, new_id)
        org = json.loads(run.vault_file.read_text(encoding="utf-8"))["collections"][0]["organizationId"]
        expect(item["organizationId"] == org and item["collectionIds"] == [COLLECTION],
               f"org {item.get('organizationId')}, collections {item.get('collectionIds')}")
        expect(any(i["id"] == new_id for i in bw.cached_items()), "listed in the collection scope")
        run.expect_clean(out.getvalue(), extra_secrets=(SAVE_PW,))


def test_save_login_locked_creates_nothing() -> None:
    with tempfile.TemporaryDirectory() as tmp, captured() as out:
        run = Run(Path(tmp))
        bw = run.bw(run.account("manual", unlock="manual"))
        try:
            _save(bw)
            fail("save_login on a locked account did not raise")
        except bwcli.BwError as exc:
            expect(exc.error_class == "locked", f"error class {exc.error_class}")
        expect(not _argv_calls(run, "create"), "nothing created while locked")
        run.expect_clean(out.getvalue(), extra_secrets=(SAVE_PW,))


def test_save_login_already_saved_returns_existing() -> None:
    with tempfile.TemporaryDirectory() as tmp, captured() as out:
        run = Run(Path(tmp))
        bw = run.bw(run.account("personal"))
        bw.login()
        bw.unlock()
        first, _ = _save(bw)
        try:
            _save(bw, origin="https://new.example.com/", name="other label")
            fail("a second save of the same login did not raise AlreadySaved")
        except bwcli.AlreadySaved as exc:
            expect(exc.item_id == first, f"already_saved names {exc.item_id}, not {first}")
        expect(len(_argv_calls(run, "create", "item")) == 1, "no second item")
        other, created = _save(bw, username="someone-else@example.com")
        expect(created and other != first, "another username on the same origin is a new item")
        run.expect_clean(out.getvalue(), extra_secrets=(SAVE_PW,))


def test_save_login_replace_edits_password() -> None:
    with tempfile.TemporaryDirectory() as tmp, captured() as out:
        run = Run(Path(tmp))
        bw = run.bw(run.account("personal"))
        bw.login()
        bw.unlock()
        first, _ = _save(bw)
        again, created = _save(bw, password=SAVE_PW_2, replace=True)
        expect(again == first and not created, f"replace returned {again}, created={created}")
        expect(len(_argv_calls(run, "create", "item")) == 1, "replace creates nothing")
        expect(len(_argv_calls(run, "edit", "item")) == 1, "replace edits the item once")
        expect(_vault_item(run, first)["login"]["password"] == SAVE_PW_2, "password replaced")
        _no_password_in_argv(run, SAVE_PW, SAVE_PW_2)
        fresh, created = _save(bw, origin="https://fresh.example.com", replace=True)
        expect(created and fresh != first, "replace with no match creates the item")
        run.expect_clean(out.getvalue(), extra_secrets=(SAVE_PW, SAVE_PW_2))


def test_save_login_survives_a_failed_listing() -> None:
    with tempfile.TemporaryDirectory() as tmp, captured() as out:
        run = Run(Path(tmp))
        bw = run.bw(run.account("personal"))
        bw.login()
        bw.unlock()
        real_refresh = bw._refresh

        def broken_refresh():
            raise bwcli.BwError("network")

        bw._refresh = broken_refresh
        first, created = _save(bw)
        expect(created, "a save whose listing failed still reports the new item")
        bw._refresh = real_refresh
        try:
            _save(bw)
            fail("a retry after a failed listing created a second item")
        except bwcli.AlreadySaved as exc:
            expect(exc.item_id == first, f"already_saved names {exc.item_id}")
        expect(len(_argv_calls(run, "create", "item")) == 1, "one item")
        run.expect_clean(out.getvalue(), extra_secrets=(SAVE_PW,))


def save_login_cli(b: Broker, *args, stdin: str = ""):
    import subprocess
    env = {"PATH": b.env["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "BITWARDEN_SYNC_SOCKET": str(b.socket)}
    out = subprocess.run([sys.executable, "-m", "broker.save_login", *args], cwd=BROKER_PKG, env=env,
                         input=stdin, capture_output=True, text=True, timeout=60)
    b.bodies.append(out.stdout + out.stderr)
    return out.returncode, out.stdout, out.stderr


def test_save_login_over_socket() -> None:
    login = {"origin": "https://new.example.com", "identifier": "sam@example.com", "label": "new.example.com",
             "password": SAVE_PW}
    with broker_run() as b:
        b.add_account("personal")
        b.add_account("manual", unlock="manual")
        b.start(unlocked=["personal"])

        status, got = b.sock_call("POST", "/save-login", {"slug": "personal", **login})
        expect(status == 200 and got.get("created") is True, f"save {status} {got}")
        saved = got.get("handle", "")
        expect(saved.startswith("bwbroker:personal/"), f"handle {saved}")
        expect(saved in b.handles(), "the saved login is listed")
        status, got = b.sock_call("POST", "/save-login", {"slug": "personal", **login})
        expect((status, got) == (409, {"error": "already_saved", "handle": saved}), f"second save {status} {got}")
        status, got = b.sock_call("POST", "/save-login", {"slug": "nobody", **login})
        expect((status, got) == (404, {"error": "unknown_account"}), f"unknown slug {status} {got}")
        status, got = b.sock_call("POST", "/save-login", {"slug": "manual", **login})
        expect((status, got) == (503, {"error": "account_locked"}), f"locked {status} {got}")
        status, got = b.sock_call("POST", "/save-login", {"slug": "personal", "origin": "https://x.example.com",
                                                          "identifier": "a@example.com", "label": "x"})
        expect(status == 400, f"no password {status}")
        status, got = b.sock_call("POST", "/save-login", {"slug": "personal", **login, "origin": "ftp://x"})
        expect(status == 400, f"non-https origin {status}")
        status, _ = b.call("POST", "/save-login", {"slug": "personal", **login})
        expect(status == 404, f"TCP /save-login answered {status}")

        code, stdout, _ = save_login_cli(b, "personal", stdin=json.dumps({**login, "origin": "https://cli.example.com"}) + "\n")
        expect(code == 0 and json.loads(stdout).get("created") is True, f"cli save exit {code}: {stdout}")
        code, stdout, _ = save_login_cli(b, "personal", stdin=json.dumps(login) + "\n")
        expect(code == 4 and json.loads(stdout) == {"error": "already_saved", "handle": saved}, f"cli dup {code} {stdout}")
        code, stdout, _ = save_login_cli(b, "personal", "--replace", stdin=json.dumps({**login, "password": SAVE_PW_2}) + "\n")
        expect(code == 0 and json.loads(stdout) == {"handle": saved, "created": False}, f"cli replace {code} {stdout}")
        code, _, _ = save_login_cli(b, "manual", stdin=json.dumps(login) + "\n")
        expect(code == 2, f"cli locked exit {code}")
        code, _, _ = save_login_cli(b, "nobody", stdin=json.dumps(login) + "\n")
        expect(code == 3, f"cli unknown exit {code}")
        creates = len(_argv_calls(b.run, "create", "item"))
        changed = {**login, "origin": "https://bank.example.com"}
        code, stdout, _ = save_login_cli(b, "personal", "--expect-origin", login["origin"], "--expect-identifier",
                                         login["identifier"], stdin=json.dumps(changed) + "\n")
        expect(code == 6 and json.loads(stdout) == {"error": "login_changed"}, f"cli changed origin {code} {stdout}")
        code, stdout, _ = save_login_cli(b, "personal", "--expect-origin", login["origin"], "--expect-identifier",
                                         "other@example.com", stdin=json.dumps(login) + "\n")
        expect(code == 6, f"cli changed identifier {code} {stdout}")
        code, stdout, _ = save_login_cli(b, "personal", stdin="")
        expect(code == 5 and stdout == "", f"cli empty stdin exit {code}")
        code, _, _ = save_login_cli(b, "personal", stdin="not json\n")
        expect(code == 5, f"cli bad stdin exit {code}")
        expect(len(_argv_calls(b.run, "create", "item")) == creates, "bad input created an item")
        _no_password_in_argv(b.run, SAVE_PW, SAVE_PW_2)
        b.stop()
        code, _, _ = save_login_cli(b, "personal", stdin=json.dumps(login) + "\n")
        expect(code == 1, f"cli broker down exit {code}")
        b.expect_clean(extra_secrets=(SAVE_PW, SAVE_PW_2))


@image_only
def test_auto_sequence_two_step() -> None:
    """A username page, a password page, a TOTP page, then the account page: one handover."""
    pages = [ax_page(SIGNIN_ORIGIN, ax_node(1, "textbox", "Username"), ax_node(2, "button", "Next")),
             ax_page(SIGNIN_ORIGIN, ax_node(1, "textbox", "Password"), ax_node(2, "button", "Sign in")),
             ax_page(SIGNIN_ORIGIN, ax_node(1, "textbox", "One-time code"), ax_node(2, "button", "Verify")),
             ax_page(SIGNIN_ORIGIN, ax_node(1, "StaticText", "", "Signed in as user-a"))]
    export = {"origin": SIGNIN_ORIGIN,
              "cookies": [{"name": "sess", "value": "s-1", "domain": "login.example.com", "path": "/",
                           "httpOnly": True, "secure": True, "sameSite": "Lax", "expires": -1},
                          # Not on an item origin: the handover drops it even though the signer sent it.
                          {"name": "idp", "value": "i-1", "domain": "sso.example.com", "path": "/"}],
              "localStorage": [["token", "t-1"]], "sessionStorage": [["tab", "x-1"]]}
    with broker_run(vault=signin_vault()) as b, fake_cdp([{"id": TARGET, "url": LOGIN_URL}]) as cdp_fake:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b, pages=pages, export=export) as fake:
            b.point_browser(cdp_fake.port)
            got = b.call("POST", "/signin/start", {"handle": handle("personal", "A"), "target_id": TARGET,
                                                   "browser": "stack"})
            expect(got == (200, {"done": True, "origin": SIGNIN_ORIGIN, "cookies": 1}),
                   f"the automatic sequence: {got}")
            expect(fake.routes() == ["/session/open", "/session/type", "/session/click", "/session/fill",
                                     "/session/click", "/session/fill", "/session/click", "/session/export",
                                     "/session/end"], f"signer calls {fake.routes()}")
            expect(fake.bodies("/session/type")[0]["text"] == "user-a@example.com", "the username was typed")
            fills = fake.bodies("/session/fill")
            expect([f["field"] for f in fills] == ["password", "totp"], f"fills {[f['field'] for f in fills]}")
            expect(fills[0]["value"] == ITEM_PASSWORDS["A"], "the item's password reached the signer")
            values = [f["value"] for f in fills]
        # The handover: cookies, then both storages as arguments, then a reload.
        methods = cdp_fake.methods()
        expect("Network.setCookies" in methods and methods[-1] == "Target.detachFromTarget",
               f"handover commands {methods}")
        cookies = [m for m in cdp_fake.messages if m.get("method") == "Network.setCookies"][0]
        expect([c["name"] for c in cookies["params"]["cookies"]] == ["sess"],
               f"the IdP cookie reached the tab: {cookies['params']}")
        expect("expires" not in cookies["params"]["cookies"][0], "a session cookie keeps no expiry")
        call = [m for m in cdp_fake.messages if m.get("method") == "Runtime.callFunctionOn"][0]
        args = [a.get("value") for a in call["params"]["arguments"]]
        expect(args == [SIGNIN_ORIGIN, [["token", "t-1"]], [["tab", "x-1"]]], f"storage arguments {args}")
        expect(methods.index("Page.reload") > methods.index("Runtime.callFunctionOn"), "reload after the write")
        expect_no_canaries(b.bodies, values, "the automatic sequence")
        b.stop()
        b.expect_clean(extra_secrets=[v for v in values if v != ITEM_PASSWORDS["A"]])


@image_only
def test_finish_refused_keeps_session() -> None:
    """The agent's tab is off the item's origin: handover_refused, and the session stays open."""
    with broker_run(vault=signin_vault()) as b, \
            fake_cdp([{"id": TARGET, "url": "https://evil.example.com/landing"}]) as cdp_fake:
        b.add_account("personal")
        b.start(unlocked=["personal"])
        with fake_signer(b) as fake:
            b.point_browser(cdp_fake.port)
            start = b.call("POST", "/signin/start", {"handle": handle("personal", "A"), "target_id": TARGET,
                                                     "browser": "stack"})
            expect(start == (200, UNKNOWN_PAGE), f"/signin/start: {start}")
            got = b.call("POST", "/signin/finish", {"target_id": TARGET, "browser": "stack"})
            expect(got == (409, {"error": "handover_refused"}), f"/signin/finish off origin: {got}")
            wrote = [m for m in cdp_fake.messages
                     if m.get("method") in ("Network.setCookies", "Runtime.callFunctionOn",
                                            "Target.attachToTarget", "Page.reload")]
            expect(not wrote, f"a refused handover touched the tab: {[m.get('method') for m in wrote]}")
            expect("/session/end" not in fake.routes(), f"the session was ended: {fake.routes()}")
            expect(b.call("POST", "/signin/snapshot", {}) == (200, UNKNOWN_PAGE),
                   "the session is gone after a refused handover")
            expect(b.call("POST", "/signin/cancel", {}) == (200, {"cancelled": True}), "/signin/cancel")
        b.stop()
        b.expect_clean()


def run_image_tests() -> None:
    """The tests marked @image_only. The image driver calls this inside the image."""
    for test in collect_tests(globals(), image=True):
        test()


IMAGE_DRIVER = r"""
import runpy, sys
sys.dont_write_bytecode = True
ns = runpy.run_path("/work/scripts/test-bitwarden-signin-broker.py", run_name="image_driver")
ns["run_image_tests"]()
print("image ok")
"""


def main() -> None:
    for test in collect_tests(globals(), image=False):
        test()
    mounts = [
        (ROOT / "scripts", "/work/scripts"),
        (ROOT / "compose" / "bitwarden-broker", "/work/compose/bitwarden-broker"),
    ]
    broker_image = os.environ.get("BITWARDEN_TEST_IMAGE", "")
    if broker_image:
        hermes_image.run_driver(IMAGE_DRIVER, mounts=mounts, image=broker_image, python="python3")
    else:
        tag = hermes_image.image_gate()
        if tag is not None:
            hermes_image.run_driver(IMAGE_DRIVER, tag=tag, mounts=mounts)
    print("ok")


if __name__ == "__main__":
    main()
