#!/usr/bin/env python3
"""scripts/twenty_admin.py against a stub Twenty GraphQL server.

Checks the order of calls make crm-init makes, re-runs, rotation, the
single-workspace refusal, slug checks, and that no key or password is ever
printed. Workspaces live in the Twenty add-on's instance store under a scratch
data root. No Docker, no network beyond 127.0.0.1.
"""

from __future__ import annotations

import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADMIN = ROOT / "scripts" / "twenty_admin.py"
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import addon_store  # noqa: E402
from testkit import serve_self_signed, soft_skip  # noqa: E402

MANIFEST = json.loads((ROOT / "addons" / "twenty" / "addon.json").read_text())
PASSWORD = "pw-SECRET-0123!Aa1"
OP = re.compile(r"^\s*(?:mutation|query)?\s*(?:\([^)]*\))?\s*\{\s*(\w+)", re.S)


ALL_ACTIONS = ["canCreateObjectRecords", "canDestroyObjectRecords", "canReadObjectRecords",
               "canSoftDeleteObjectRecords", "canUpdateObjectRecords"]
WRITES = [a for a in ALL_ACTIONS if a != "canReadObjectRecords"]
# Shapes seen on Twenty v2.60.3 (v2.55 has the same field). agentChatThreadTarget
# is isUIReadOnly but has no disabled actions, so its write tools reach a role
# with no permission on it. Twenty refuses a grant of a disabled action.
OBJECTS = [
    {"id": "obj-person", "nameSingular": "person", "isUIReadOnly": False, "isActive": True,
     "disabledObjectPermissionActions": None},
    {"id": "obj-notetarget", "nameSingular": "noteTarget", "isUIReadOnly": False, "isActive": True,
     "disabledObjectPermissionActions": None},
    {"id": "obj-threadtarget", "nameSingular": "agentChatThreadTarget", "isUIReadOnly": True, "isActive": True,
     "disabledObjectPermissionActions": None},
    {"id": "obj-participant", "nameSingular": "agentChatThreadParticipant", "isUIReadOnly": True,
     "isActive": True, "disabledObjectPermissionActions": WRITES},
    {"id": "obj-agentturn", "nameSingular": "agentTurn", "isUIReadOnly": True, "isActive": True,
     "disabledObjectPermissionActions": ALL_ACTIONS},
    {"id": "obj-old", "nameSingular": "old", "isUIReadOnly": False, "isActive": False,
     "disabledObjectPermissionActions": None},
]


class Stub:
    """Canned Twenty answers; records the first field of every operation."""

    def __init__(self) -> None:
        self.ops: list[str] = []
        self.sign_up_error: str | None = None
        self.roles: list[dict] = []
        self.keys: list[dict] = []
        self.minted = 0
        self.fail_once: str | None = None
        self.workspaces = 0
        self.upserts: list[dict] = []
        self.passwords: list[str] = []
        self.refuse: dict[str, str] = {}
        self.sign_in_error: str | None = None
        self.key_calls: list[dict] = []
        self.login_tokens: list[str] = []
        self.accounts: set[str] = set()
        self.token_override: str | None = None
        # Workspace addresses by id, as signIn's workspaceUrls and currentWorkspace
        # answer them; the API key tokens currentWorkspace accepts, by workspace id.
        self.urls: dict[str, dict] = {}
        self.key_workspace: dict[str, str] = {}
        self.current_error: str | None = None
        # With strict_origin, getAuthTokensFromLoginToken refuses an origin
        # that isn't the login token's workspace's own address, as Twenty does
        # with multi-workspace on (validateWorkspaceAccess).
        self.strict_origin = False
        self.html_for: str | None = None
        self.no_workspace_urls = False
        self.origins: list[str] = []

    def answer(self, query: str, variables: dict, token: str | None = None) -> dict:
        m = OP.match(query)
        op = m.group(1) if m else "?"
        self.ops.append(op)
        if op == self.fail_once:
            self.fail_once = None
            return {"errors": [{"message": f"stub failure in {op}"}]}
        if op in self.refuse:
            return {"errors": [{"message": self.refuse[op]}]}
        if op == "signIn" and self.no_workspace_urls and "workspaceUrls" in query:
            return {"errors": [{"message": 'Cannot query field "workspaceUrls" on type "AvailableWorkspace".'}]}
        if op == "signIn" and self.sign_in_error:
            return {"errors": [{"message": self.sign_in_error}]}
        tokens = {"tokens": {"accessOrWorkspaceAgnosticToken": {"token": "agnostic-SECRET"}}}
        if op in ("signUp", "signIn"):
            self.passwords.append(variables.get("p"))
        if op == "signUp":
            if self.sign_up_error:
                return {"errors": [{"message": self.sign_up_error}]}
            if variables.get("e") in self.accounts:
                return {"errors": [{"message": "User already exists"}]}
            self.accounts.add(variables.get("e"))
            return {"data": {"signUp": tokens}}
        if op == "signIn":
            avail = {"availableWorkspacesForSignIn": [
                {"id": f"ws{i + 1}", "loginToken": f"login-SECRET-{i + 1}",
                 **({"workspaceUrls": self.urls[f"ws{i + 1}"]} if f"ws{i + 1}" in self.urls else {})}
                for i in range(max(self.workspaces, 1))
            ]}
            return {"data": {"signIn": {**tokens, "availableWorkspaces": avail}}}
        if op == "signUpInNewWorkspace":
            self.workspaces += 1
            sub = (variables.get("i") or {}).get("subdomain")
            url = f"http://{sub}.localhost:3000/" if sub else "http://localhost:3000/"
            return {"data": {"signUpInNewWorkspace": {
                "loginToken": {"token": "login-SECRET"},
                "workspace": {"id": f"ws{self.workspaces}", "workspaceUrls": {"subdomainUrl": url}},
            }}}
        if op == "getAuthTokensFromLoginToken":
            self.login_tokens.append(variables.get("t"))
            self.origins.append(variables.get("o"))
            ws = "ws" + str(variables.get("t", "")).rsplit("-", 1)[-1]
            if self.strict_origin and ws in self.urls:
                own = {(u or "").rstrip("/") for u in self.urls[ws].values() if u}
                if variables.get("o") not in own:
                    return {"errors": [{"message": "Token is not valid for this workspace"}]}
            return {"data": {"getAuthTokensFromLoginToken": {"tokens": {
                "accessOrWorkspaceAgnosticToken": {"token": "access-SECRET"}}}}}
        if op == "activateWorkspace":
            return {"data": {"activateWorkspace": {"id": "ws", "activationStatus": "ACTIVE"}}}
        if op == "currentWorkspace":
            if self.current_error:
                return {"errors": [{"message": self.current_error}]}
            ws = self.key_workspace.get(token or "")
            if ws is None:
                return {"errors": [{"message": "Unauthorized"}]}
            return {"data": {"currentWorkspace": {"id": ws, "workspaceUrls": self.urls.get(ws)}}}
        if op == "getRoles":
            return {"data": {"getRoles": self.roles}}
        if op == "createOneRole":
            role = {"id": f"role-{len(self.roles) + 1}", "label": variables["i"]["label"]}
            self.roles.append(role)
            return {"data": {"createOneRole": role}}
        if op == "objects":
            return {"data": {"objects": {"edges": [{"node": dict(n)} for n in OBJECTS]}}}
        if op == "upsertObjectPermissions":
            by_id = {n["id"]: n for n in OBJECTS}
            for p in variables["i"]["objectPermissions"]:
                obj = by_id[p["objectMetadataId"]]
                disabled = obj["disabledObjectPermissionActions"] or []
                if any(p.get(a) for a in disabled):
                    return {"errors": [{"message": "Validation errors occurred while upserting object permissions"}]}
            self.upserts.append(variables["i"])
            return {"data": {"upsertObjectPermissions": [
                {"objectMetadataId": o["objectMetadataId"]} for o in variables["i"]["objectPermissions"]]}}
        if op == "apiKeys":
            # Twenty v2.60.3: ApiKeyResolver.apiKeys returns findActiveByWorkspaceId (revokedAt IS NULL).
            return {"data": {"apiKeys": [k for k in self.keys if not k["revokedAt"]]}}
        if op == "apiKey":
            # ApiKeyResolver.apiKey: findById, revoked keys included, null when there is no such key.
            found = [k for k in self.keys if k["id"] == variables["i"]["id"]]
            return {"data": {"apiKey": found[0] if found else None}}
        if op == "revokeApiKey":
            # ApiKeyService.revoke: null for an unknown id (no error); an already revoked key is updated again.
            found = [k for k in self.keys if k["id"] == variables["i"]["id"]]
            if not found:
                return {"data": {"revokeApiKey": None}}
            found[0]["revokedAt"] = "now"
            return {"data": {"revokeApiKey": {"id": found[0]["id"]}}}
        if op == "createApiKey":
            key = {"id": f"key-{len(self.keys) + 1}", "name": variables["i"]["name"], "revokedAt": None,
                   "roleId": variables["i"].get("roleId")}
            self.key_calls.append(variables["i"])
            self.keys.append(key)
            return {"data": {"createApiKey": key}}
        if op == "generateApiKeyToken":
            self.minted += 1
            return {"data": {"generateApiKeyToken": {"token": self.token_override or f"apikey-SECRET-{self.minted}"}}}
        return {"errors": [{"message": f"stub has no answer for {op}"}]}


def serve(stub: Stub) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            auth = self.headers.get("authorization") or ""
            token = auth[len("Bearer "):] if auth.startswith("Bearer ") else None
            if token and token == stub.html_for:
                self.send_response(401)
                self.send_header("content-type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html>401</html>")
                return
            out = json.dumps(stub.answer(body["query"], body.get("variables") or {}, token)).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class CrmInit(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.droot = self.tmp / "droot"
        self.droot.mkdir()
        self.store = self.droot / "addons" / "twenty"
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.hook_log = self.tmp / "grant.log"
        (self.tmp / "dir with space").mkdir()
        hook = self.tmp / "dir with space" / "grant.sh"
        hook.write_text(f'#!/bin/sh\necho "$1 $2" >> "{self.hook_log}"\n')
        hook.chmod(0o755)
        self.hook = hook
        self.stub = Stub()
        self.server = serve(self.stub)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def run_init(self, *args: str, multi: str = "0", password: str = PASSWORD,
                 password_file: str = "") -> subprocess.CompletedProcess:
        env = {
            "PATH": os.environ["PATH"],
            "TWENTY_BASE_URL": f"http://127.0.0.1:{self.server.server_port}",
            "ASSISTANT_DATA_ROOT": str(self.droot),
            "TWENTY_DATA_DIR": str(self.data),
            "TWENTY_USERNAME": "owner@crm.localhost",
            "TWENTY_PASSWORD": password,
            "TWENTY_MULTIWORKSPACE": multi,
        }
        if password_file:
            env["TWENTY_PASSWORD_FILE"] = password_file
        # As crm.sh init runs it: an --owner-only pass, the server-admin grant
        # (the hook stands in for crm.sh grant-admin), then the full pass.
        cmd = [sys.executable, "-I", str(ADMIN), "init", *args]
        proc = subprocess.run([*cmd, "--owner-only"], env=env, capture_output=True, text=True)
        if proc.returncode == 0:
            grant = subprocess.run([str(self.hook), "grant-admin", env["TWENTY_USERNAME"]],
                                   capture_output=True, text=True)
            proc = subprocess.CompletedProcess(cmd, grant.returncode, proc.stdout, proc.stderr)
        if proc.returncode == 0:
            full = subprocess.run(cmd, env=env, capture_output=True, text=True)
            proc = subprocess.CompletedProcess(cmd, full.returncode, proc.stdout + full.stdout,
                                               proc.stderr + full.stderr)
        out = proc.stdout + proc.stderr
        self.last_out = out
        secrets = ["SECRET", PASSWORD]
        if password_file and Path(password_file).exists():
            secrets.append(Path(password_file).read_text().strip())
        for secret in secrets:
            self.assertNotIn(secret, out, f"output leaks a secret:\n{out}")
        return proc

    def file(self, slug: str) -> dict:
        """The stored instance, with its keys read from secrets/."""
        values = json.loads((self.store / "instances" / f"{slug}.json").read_text())
        for name in ("key_ro", "key_rw"):
            path = self.store / "secrets" / f"{slug}.{name}"
            if path.exists():
                values[name] = path.read_text()
        return values

    def put(self, slug: str, values: dict) -> None:
        addon_store.apply_instance(MANIFEST, self.droot, slug, values)

    def test_first_init_order(self):
        proc = self.run_init()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.stub.ops, [
            "signUp", "signUp", "signIn", "signUpInNewWorkspace", "getAuthTokensFromLoginToken", "activateWorkspace",
            "getRoles", "createOneRole", "createOneRole", "objects", "upsertObjectPermissions",
            "createApiKey", "generateApiKeyToken", "createApiKey", "generateApiKeyToken",
        ])
        f = self.file("main")
        self.assertEqual(f["url"], "http://twenty-server:3000")
        self.assertIs(f["local"], True)
        self.assertEqual(f["access"], "write")
        self.assertEqual(f["workspace_url"], "http://localhost:3000/")
        self.assertEqual(f["workspace_id"], "ws1")
        self.assertTrue(f["key_ro"].startswith("apikey-SECRET-"))
        self.assertTrue(f["key_rw"].startswith("apikey-SECRET-"))
        self.assertNotEqual(f["key_ro"], f["key_rw"])
        for name in ("key_ro", "key_rw"):
            path = self.store / "secrets" / f"main.{name}"
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertNotIn("SECRET", (self.store / "instances" / "main.json").read_text())
        self.assertEqual(self.hook_log.read_text(), "grant-admin owner@crm.localhost\n")
        self.assertTrue((self.data / ".crm-init-done").exists())

    def test_roles_have_the_spec_permissions(self):
        self.run_init()
        ro, rw = self.stub.roles
        self.assertEqual((ro["label"], rw["label"]), ("Hermes read-only", "Hermes read-write"))

    def _ro_upsert(self) -> dict[str, dict]:
        self.assertEqual(len(self.stub.upserts), 1)
        upsert = self.stub.upserts[0]
        self.assertEqual(upsert["roleId"], self.stub.roles[0]["id"])  # read-only, never read-write
        return {p["objectMetadataId"]: p for p in upsert["objectPermissions"]}

    @staticmethod
    def _actions(p: dict) -> tuple:
        return (p["canReadObjectRecords"], p["canUpdateObjectRecords"],
                p["canSoftDeleteObjectRecords"], p["canDestroyObjectRecords"])

    def test_read_only_role_denies_writes_object_by_object(self):
        # Twenty lets a role without canUpdateAllObjectRecords still write
        # junction objects (noteTarget, attachment...) and, from v2.60, the
        # isUIReadOnly agentChatThreadTarget, unless each object carries its own
        # permission. Read is granted only where the object doesn't disable it.
        proc = self.run_init()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        perms = self._ro_upsert()
        self.assertEqual(set(perms), {"obj-person", "obj-notetarget", "obj-threadtarget",
                                      "obj-participant", "obj-agentturn"})
        for oid in ("obj-person", "obj-notetarget", "obj-threadtarget", "obj-participant"):
            self.assertEqual(self._actions(perms[oid]), (True, False, False, False), oid)
        self.assertEqual(self._actions(perms["obj-agentturn"]), (False, False, False, False))

    def test_rerun_signs_in(self):
        self.stub.sign_up_error = "User already exists"
        proc = self.run_init()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.stub.ops[:5], ["signUp", "signIn", "signUp", "signIn", "signUpInNewWorkspace"])
        # The grant is idempotent and runs every time, so a failed first grant is repaired.
        self.assertEqual(self.hook_log.read_text(), "grant-admin owner@crm.localhost\n")

    def test_failure_after_workspace_creation_resumes(self):
        self.stub.fail_once = "upsertObjectPermissions"
        proc = self.run_init()
        self.assertNotEqual(proc.returncode, 0)
        partial = self.file("main")
        self.assertEqual(partial["workspace_id"], "ws1")
        self.assertNotIn("key_rw", partial)
        self.stub.sign_up_error = "User already exists"
        proc = self.run_init()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.stub.ops.count("signUpInNewWorkspace"), 1)
        done = self.file("main")
        self.assertEqual(done["workspace_id"], "ws1")
        self.assertTrue(done["key_rw"].startswith("apikey-SECRET-"))

    def test_partial_file_blocks_a_second_workspace_in_single_mode(self):
        self.stub.fail_once = "createApiKey"
        self.run_init()
        self.stub.ops.clear()
        proc = self.run_init("--slug", "sales")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.stub.ops, [])

    def test_failed_grant_is_retried(self):
        failing = self.tmp / "dir with space" / "fail.sh"
        failing.write_text("#!/bin/sh\nexit 1\n")
        failing.chmod(0o755)
        good = self.hook
        self.hook = failing
        self.assertNotEqual(self.run_init().returncode, 0)
        self.hook = good
        self.stub.sign_up_error = "User already exists"
        proc = self.run_init()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.hook_log.read_text(), "grant-admin owner@crm.localhost\n")

    def test_existing_slug_untouched(self):
        self.run_init()
        before = self.file("main")
        self.stub.ops.clear()
        proc = self.run_init()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.stub.ops, [])
        self.assertEqual(self.file("main"), before)

    def test_rotate_revokes_then_mints(self):
        self.run_init()
        old = self.file("main")
        self.stub.ops.clear()
        self.stub.sign_up_error = "User already exists"
        proc = self.run_init("--rotate")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("signUpInNewWorkspace", self.stub.ops)
        self.assertEqual(self.stub.ops.count("revokeApiKey"), 2)
        self.assertLess(self.stub.ops.index("revokeApiKey"), self.stub.ops.index("createApiKey"))
        new = self.file("main")
        self.assertNotEqual(new["key_rw"], old["key_rw"])
        self.assertEqual(new["workspace_id"], old["workspace_id"])

    def test_rotate_keeps_the_access_setting(self):
        self.run_init()
        self.put("main", {"access": "read"})
        self.stub.sign_up_error = "User already exists"
        proc = self.run_init("--rotate")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.file("main")["access"], "read")

    def run_link(self, *args: str, **extra: str) -> subprocess.CompletedProcess:
        env = {
            "PATH": os.environ["PATH"],
            "TWENTY_BASE_URL": f"http://127.0.0.1:{self.server.server_port}",
            "ASSISTANT_DATA_ROOT": str(self.droot),
            "TWENTY_USERNAME": "owner@crm.localhost",
            "TWENTY_PASSWORD": PASSWORD,
            **extra,
        }
        proc = subprocess.run([sys.executable, "-I", str(ADMIN), "login-link", *args],
                              env=env, capture_output=True, text=True)
        self.assertNotIn(PASSWORD, proc.stdout + proc.stderr)
        self.assertNotIn("SECRET", proc.stderr, "the login token must stay off stderr")
        return proc

    def test_login_link_prints_only_the_workspace_url(self):
        self.run_init(multi="1")
        self.run_init("--slug", "sales", multi="1")
        self.stub.ops.clear()
        proc = self.run_link("--slug", "sales")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "http://sales.localhost:3000/verify?loginToken=login-SECRET-2\n")
        self.assertEqual(self.stub.ops, ["signIn"])

    def test_login_link_defaults_to_main(self):
        self.run_init()
        proc = self.run_link()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "http://localhost:3000/verify?loginToken=login-SECRET-1\n")

    def test_login_link_refuses_remote_and_unknown_workspaces(self):
        self.put("hosted", {"url": "https://crm.example.com", "local": False, "access": "write", "key_rw": "x"})
        for slug, why in (("hosted", "local instance"), ("nope", "no workspace")):
            proc = self.run_link("--slug", slug)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, "")
            self.assertIn(why, proc.stderr)
        self.assertEqual(self.stub.ops, [])

    def test_login_link_workspace_the_owner_cannot_enter(self):
        self.run_init()
        self.put("main", {"workspace_id": "other"})
        proc = self.run_link()
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertIn("can't enter", proc.stderr)

    def test_login_link_never_creates_a_password_file(self):
        self.run_init()
        missing = self.tmp / "pw"
        proc = self.run_link(TWENTY_PASSWORD="", TWENTY_PASSWORD_FILE=str(missing))
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(missing.exists())

    def test_single_mode_refuses_second_workspace(self):
        self.run_init()
        self.stub.ops.clear()
        proc = self.run_init("--slug", "sales")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.stub.ops, [])
        self.assertIn("TWENTY_MULTIWORKSPACE", proc.stderr)

    def test_multi_mode_second_workspace(self):
        self.run_init(multi="1")
        proc = self.run_init("--slug", "sales", multi="1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.file("sales")["workspace_url"], "http://sales.localhost:3000/")

    def test_remote_instances_do_not_count_as_local(self):
        self.put("hosted", {"url": "https://crm.example.com", "local": False, "access": "write", "key_rw": "x"})
        proc = self.run_init()
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_password_outside_twentys_limits_fails_before_any_call(self):
        # Twenty v2.55 accepts 8 to 50 characters and answers "Password too weak" otherwise.
        for bad in ("short1!", "x" * 51):
            proc = self.run_init(password=bad)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("8 to 50", proc.stderr)
        self.assertEqual(self.stub.ops, [])

    def test_summary_names_url_user_and_where_the_password_is(self):
        self.run_init()
        last = self.last_out.strip().splitlines()[-1]
        self.assertIn("http://localhost:3000/", last)
        self.assertIn("owner@crm.localhost", last)
        self.assertIn("TWENTY_PASSWORD in .env", last)

    def test_password_file_is_generated_once_and_reused(self):
        pw_file = self.tmp / "secrets" / "twenty-owner"
        proc = self.run_init(password="", password_file=str(pw_file))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(stat.S_IMODE(pw_file.stat().st_mode), 0o600)
        generated = pw_file.read_text().strip()
        self.assertTrue(8 <= len(generated) <= 50)
        self.assertEqual(set(self.stub.passwords), {generated})
        self.assertIn(str(pw_file), self.last_out.strip().splitlines()[-1])
        self.stub.sign_up_error = "User already exists"
        self.run_init("--rotate", password="", password_file=str(pw_file))
        self.assertEqual(pw_file.read_text().strip(), generated)
        self.assertTrue(all(p == generated for p in self.stub.passwords))

    def test_password_value_and_file_together_fail(self):
        pw_file = self.tmp / "pw"
        pw_file.write_text("file-password-123\n")
        proc = self.run_init(password_file=str(pw_file))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("TWENTY_PASSWORD_FILE", proc.stderr)
        self.assertEqual(self.stub.ops, [])

    def test_list_prints_rows_without_keys(self):
        self.run_init()
        self.put("hosted", {"url": "https://crm.example.com", "local": False, "access": "read",
                            "key_ro": "ro-SECRET"})
        proc = subprocess.run([sys.executable, "-I", str(ADMIN), "list"],
                              env={"PATH": os.environ["PATH"], "ASSISTANT_DATA_ROOT": str(self.droot)},
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("SECRET", proc.stdout + proc.stderr)
        self.assertEqual([json.loads(line) for line in proc.stdout.splitlines()], [
            {"slug": "hosted", "local": False, "shared": False, "access": "read", "url": "https://crm.example.com",
             "workspace_url": "", "workspace_id": "", "key_ro": True, "key_rw": False},
            {"slug": "main", "local": True, "shared": False, "access": "write", "url": "http://twenty-server:3000",
             "workspace_url": "http://localhost:3000/", "workspace_id": "ws1", "key_ro": True, "key_rw": True},
        ])

    def test_bad_slug_rejected(self):
        proc = self.run_init("--slug", "Sales_1")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self.stub.ops, [])

    def test_graphql_error_leaves_no_keys(self):
        self.stub.roles = None  # getRoles answers null; ensure_roles must fail cleanly
        proc = self.run_init()
        self.assertNotEqual(proc.returncode, 0)
        # Only the workspace's identity is kept, for the resume; the bootstrap skips an instance without keys.
        self.assertEqual(set(self.file("main")), {"url", "local", "access", "workspace_url", "workspace_id"})


class CrmKey(unittest.TestCase):
    """crm.sh key create|revoke|list: one person's API key (Boundary CR 0025 R1, R3)."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.droot = self.tmp / "droot"
        self.droot.mkdir()
        self.stub = Stub()
        self.server = serve(self.stub)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        # A local workspace with both roles in place, as crm init leaves it.
        self.run_init()
        self.stub.ops.clear()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def run_init(self) -> None:
        env = {"PATH": os.environ["PATH"], "TWENTY_BASE_URL": self.base,
               "ASSISTANT_DATA_ROOT": str(self.droot), "TWENTY_DATA_DIR": str(self.tmp / "data"),
               "TWENTY_USERNAME": "owner@crm.localhost", "TWENTY_PASSWORD": PASSWORD}
        proc = subprocess.run([sys.executable, "-I", str(ADMIN), "init"], env=env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def key(self, *args: str, base: str | None = None, stdin: str = "", **extra: str) -> subprocess.CompletedProcess:
        env = {"PATH": os.environ["PATH"], "TWENTY_BASE_URL": base or self.base,
               "ASSISTANT_DATA_ROOT": str(self.droot), "TWENTY_USERNAME": "owner@crm.localhost",
               "TWENTY_PASSWORD": PASSWORD, **extra}
        proc = subprocess.run([sys.executable, "-I", str(ADMIN), "key", *args],
                              env=env, input=stdin, capture_output=True, text=True)
        # The token belongs on create's stdout line only; the password and the
        # session token belong nowhere.
        for secret in (PASSWORD, "access-SECRET", "agnostic-SECRET"):
            self.assertNotIn(secret, proc.stdout + proc.stderr, "output leaks a secret")
        self.assertNotIn("apikey-SECRET", proc.stderr, "the key token must stay off stderr")
        return proc

    def lines(self, proc: subprocess.CompletedProcess) -> list[dict]:
        """twenty_admin.py key's stdout as crm.sh reads it: "code<TAB>message" on
        a failure; else "id<TAB>token" (create) or "id<TAB>name<TAB>revoked" (list)."""
        rows = [line.split("\t") for line in proc.stdout.splitlines()]
        if proc.returncode != 0:
            return [{"error": r[0], "message": r[1]} for r in rows]
        return [{"id": r[0], "token": r[1]} if len(r) == 2
                else {"id": r[0], "name": r[1], "revoked": r[2] == "1"} for r in rows]

    def test_create_read_prints_id_and_token_with_the_read_only_role(self):
        proc = self.key("create", "--name", "Ada read", "--access", "read")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.lines(proc), [{"id": "key-3", "token": "apikey-SECRET-3"}])
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        ro = next(r for r in self.stub.roles if r["label"] == "Hermes read-only")
        self.assertEqual(self.stub.key_calls[-1]["roleId"], ro["id"])
        self.assertEqual(self.stub.key_calls[-1]["name"], "Ada read")
        self.assertEqual(self.stub.key_calls[-1]["expiresAt"], "2126-01-01T00:00:00Z")

    def test_create_returns_a_600_character_token_whole(self):
        long_token = "apikey-SECRET-" + "x" * 586
        self.stub.token_override = long_token
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.lines(proc), [{"id": "key-3", "token": long_token}])
        self.assertEqual(len(long_token), 600)

    def test_a_key_name_with_a_tab_stays_on_one_row(self):
        self.key("create", "--name", "Ada\tLovelace", "--access", "read")
        proc = self.key("list", "--name", "Ada\tLovelace")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.lines(proc), [{"id": "key-3", "name": "Ada Lovelace", "revoked": False}])

    def test_create_write_uses_the_read_write_role(self):
        proc = self.key("create", "--name", "Ada write", "--access", "write")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rw = next(r for r in self.stub.roles if r["label"] == "Hermes read-write")
        self.assertEqual(self.stub.key_calls[-1]["roleId"], rw["id"])

    def test_create_makes_missing_roles_as_crm_init_does(self):
        self.stub.roles.clear()
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.stub.ops.count("createOneRole"), 2)

    def test_create_denies_writes_per_object_when_it_makes_the_roles(self):
        self.stub.roles.clear()
        self.stub.upserts.clear()
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(self.stub.upserts), 1)
        ro = next(r for r in self.stub.roles if r["label"] == "Hermes read-only")
        self.assertEqual(self.stub.upserts[0]["roleId"], ro["id"])

    def test_create_leaves_existing_roles_alone(self):
        self.stub.upserts.clear()
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.stub.upserts, [])

    def test_create_when_twenty_refuses_the_role_is_no_role(self):
        self.stub.roles.clear()
        self.stub.refuse["createOneRole"] = "Role creation refused"
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(self.lines(proc)[0]["error"], "no_role")
        self.assertNotIn("createApiKey", self.stub.ops)

    def test_revoke_calls_revoke_and_prints_nothing(self):
        self.key("create", "--name", "Ada", "--access", "read")
        self.stub.ops.clear()
        proc = self.key("revoke", "--id", "key-3")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("revokeApiKey", self.stub.ops)
        self.assertEqual(self.stub.keys[2]["revokedAt"], "now")

    def test_list_shows_active_keys_with_that_name_and_omits_revoked_ones(self):
        self.key("create", "--name", "Ada", "--access", "read")
        self.key("create", "--name", "Ada", "--access", "write")
        self.key("create", "--name", "Bo", "--access", "read")
        self.key("revoke", "--id", "key-3")
        proc = self.key("list", "--name", "Ada")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # Twenty's apiKeys query has no way to include revoked keys.
        self.assertEqual(self.lines(proc), [{"id": "key-4", "name": "Ada", "revoked": False}])

    def test_wrong_password_is_login_refused_and_mints_nothing(self):
        self.stub.sign_in_error = "Wrong password"
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 4)
        out = self.lines(proc)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["error"], "login_refused")
        self.assertIsInstance(out[0]["message"], str)
        self.assertNotIn("createApiKey", self.stub.ops)

    def test_roles_refused_for_permissions_is_no_access(self):
        self.stub.refuse["getRoles"] = "Forbidden: you don't have permission"
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(self.lines(proc)[0]["error"], "no_access")
        self.assertNotIn("createApiKey", self.stub.ops)

    def test_connection_refused_is_server_unreachable(self):
        dead = socket.socket()
        dead.bind(("127.0.0.1", 0))
        port = dead.getsockname()[1]
        dead.close()
        proc = self.key("list", "--name", "Ada", base=f"http://127.0.0.1:{port}")
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(self.lines(proc)[0]["error"], "server_unreachable")

    def tls_base(self) -> tuple[str, Path] | None:
        """An https address for the stub, on a self-signed certificate, and the
        certificate; None (after a soft skip) without openssl."""
        server = serve(self.stub)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        cert = serve_self_signed(server, self.tmp)
        if cert is None:
            soft_skip("no openssl command: certificate checks left out", self.fail)
            return None
        return f"https://127.0.0.1:{server.server_port}", cert

    def test_an_untrusted_certificate_is_certificate_untrusted(self):
        # Boundary CR 0062 R2: Twenty answers, so not server_unreachable.
        tls = self.tls_base()
        if tls is None:
            return
        base, _ = tls
        proc = self.key("list", "--name", "Ada", base=base)
        self.assertEqual(proc.returncode, 4)
        out = self.lines(proc)
        self.assertEqual(out[0]["error"], "certificate_untrusted", out)
        self.assertIn(base, out[0]["message"])
        self.assertIn("certificate", out[0]["message"])

    def test_a_trusted_certificate_reaches_twenty(self):
        # The SSL_CERT_FILE that stack_python sets for a host Python with no
        # bundle of its own (CR 0062 R1) is what the request trusts.
        tls = self.tls_base()
        if tls is None:
            return
        base, cert = tls
        proc = self.key("list", "--name", "Ada", base=base, SSL_CERT_FILE=str(cert))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_an_unreachable_hosted_server_is_tried_once(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        addon_store.apply_instance(MANIFEST, self.droot, "hosted",
                                   {"url": f"http://127.0.0.1:{port}", "local": False, "access": "write",
                                    "key_rw": "x", "key_ro": "y"})
        proc = self.key("list", "--name", "Ada", "--slug", "hosted",
                        TWENTY_OWNER_EMAIL="boss@example.com", TWENTY_OWNER_PASSWORD=PASSWORD)
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(self.lines(proc), [{"error": "server_unreachable", "message": self.lines(proc)[0]["message"]}])
        self.assertNotIn("signing in", proc.stderr)

    def test_other_slug_uses_the_stored_url_and_the_owner_variables(self):
        addon_store.apply_instance(MANIFEST, self.droot, "hosted",
                                   {"url": self.base, "local": False, "access": "write", "key_rw": "x"})
        proc = self.key("create", "--name", "Ada", "--access", "read", "--slug", "hosted",
                        base="http://127.0.0.1:1", TWENTY_USERNAME="", TWENTY_PASSWORD="",
                        TWENTY_OWNER_EMAIL="boss@example.com", TWENTY_OWNER_PASSWORD=PASSWORD)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.lines(proc)[0]["id"], "key-3")
        self.assertEqual(self.stub.passwords[-1], PASSWORD)

    def test_other_slug_without_owner_variables_is_a_usage_error(self):
        addon_store.apply_instance(MANIFEST, self.droot, "hosted",
                                   {"url": self.base, "local": False, "access": "write", "key_rw": "x"})
        proc = self.key("list", "--name", "Ada", "--slug", "hosted")
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(proc.stderr, "")
        self.assertEqual(self.lines(proc)[0]["error"], "bad_input")
        self.assertIn("TWENTY_OWNER_EMAIL", proc.stdout)
        self.assertIn("TWENTY_OWNER_PASSWORD", proc.stdout)
        self.assertEqual(self.stub.ops, [])

    def test_main_owner_login_follows_init_rules(self):
        # The same checks as init and login-link: not both password settings,
        # and a password file must exist and hold something.
        pw_file = self.tmp / "pw"
        pw_file.write_text(PASSWORD + "\n")
        proc = self.key("list", "--name", "Ada", TWENTY_PASSWORD_FILE=str(pw_file))
        self.assertEqual(proc.returncode, 4)
        self.assertIn("not both", proc.stdout)
        empty = self.tmp / "empty"
        empty.write_text("\n")
        for path, why in ((empty, "is empty"), (self.tmp / "missing", "can't be read")):
            proc = self.key("list", "--name", "Ada", TWENTY_PASSWORD="", TWENTY_PASSWORD_FILE=str(path))
            self.assertEqual(proc.returncode, 4)
            self.assertEqual(proc.stderr, "")
            self.assertTrue(proc.stdout.startswith("bad_input\t"), proc.stdout)
            self.assertIn(why, proc.stdout)
        self.assertFalse((self.tmp / "missing").exists())
        self.assertEqual(self.stub.ops, [])
        proc = self.key("list", "--name", "Ada", TWENTY_PASSWORD="", TWENTY_PASSWORD_FILE=str(pw_file))
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_unknown_slug_is_a_usage_error(self):
        proc = self.key("list", "--name", "Ada", "--slug", "nope")
        self.assertEqual(proc.returncode, 4)
        self.assertTrue(proc.stdout.startswith("bad_input\t"), proc.stdout)
        self.assertEqual(self.stub.ops, [])


    def hosted(self, **values) -> None:
        addon_store.apply_instance(MANIFEST, self.droot, "hosted",
                                   {"url": self.base, "local": False, "access": "write", "key_rw": "x", **values})

    HOSTED_ENV = {"TWENTY_OWNER_EMAIL": "boss@example.com", "TWENTY_OWNER_PASSWORD": PASSWORD}

    def test_no_stored_workspace_id_and_two_workspaces_is_ambiguous(self):
        self.hosted()
        self.stub.workspaces = 2
        proc = self.key("create", "--name", "Ada", "--access", "read", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 4)
        out = self.lines(proc)
        self.assertEqual(out[0]["error"], "ambiguous_workspace")
        self.assertIn("workspace ID", out[0]["message"])
        self.assertNotIn("createApiKey", self.stub.ops)
        self.assertNotIn("getAuthTokensFromLoginToken", self.stub.ops)

    # CR 0060: a hosted workspace's id and own address, from its key or its address.

    def three_workspaces(self, custom: str | None = None) -> None:
        self.stub.workspaces = 3
        self.stub.urls = {f"ws{i}": {"subdomainUrl": f"http://team{i}.crm.example.test/", "customUrl": None}
                          for i in (1, 2, 3)}
        if custom:
            self.stub.urls["ws2"]["customUrl"] = custom
        self.stub.strict_origin = True
        self.stub.login_tokens.clear()

    def stored(self, slug: str = "hosted") -> dict:
        return addon_store.instance_values(addon_store.addon_dir(self.droot, MANIFEST), slug)

    def test_key_lookup_stores_the_workspace_id_and_its_own_address(self):
        self.hosted(key_rw="rw-key")
        self.three_workspaces()
        self.stub.key_workspace = {"rw-key": "ws2"}
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stub.login_tokens, ["login-SECRET-2"])
        self.assertEqual(self.stub.origins[-1], "http://team2.crm.example.test")
        self.assertEqual(self.stored()["workspace_id"], "ws2")
        self.assertEqual(self.stored()["workspace_url"], "http://team2.crm.example.test/")
        self.assertNotIn("rw-key", proc.stdout + proc.stderr)

    def test_key_lookup_prefers_the_custom_domain(self):
        self.hosted(key_rw="rw-key")
        self.three_workspaces(custom="https://crm.acme.example/")
        self.stub.key_workspace = {"rw-key": "ws2"}
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stored()["workspace_url"], "https://crm.acme.example/")
        self.assertEqual(self.stub.origins[-1], "https://crm.acme.example")

    def test_key_lookup_replaces_a_stored_id_that_disagrees(self):
        self.hosted(key_rw="rw-key", workspace_id="ws1")
        self.three_workspaces()
        self.stub.key_workspace = {"rw-key": "ws3"}
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stub.login_tokens, ["login-SECRET-3"])
        self.assertEqual(self.stored()["workspace_id"], "ws3")

    def test_key_lookup_replaces_a_stored_address_that_disagrees(self):
        self.hosted(key_rw="rw-key", workspace_id="ws2", workspace_url="http://old.crm.example.test/")
        self.three_workspaces()
        self.stub.key_workspace = {"rw-key": "ws2"}
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stored()["workspace_url"], "http://team2.crm.example.test/")

    def test_a_non_json_answer_to_the_key_read_tries_the_next_key(self):
        self.hosted(key_rw="html-key", key_ro="ro-key")
        self.three_workspaces()
        self.stub.key_workspace = {"ro-key": "ws1"}
        self.stub.html_for = "html-key"
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stored()["workspace_id"], "ws1")

    def test_a_twenty_without_workspace_urls_still_signs_in(self):
        self.hosted(workspace_id="ws1")
        self.stub.workspaces = 2
        self.stub.no_workspace_urls = True
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stub.origins[-1], self.base)

    def test_key_lookup_falls_back_to_the_read_only_key(self):
        self.hosted(key_rw="stale-key", key_ro="ro-key")
        self.three_workspaces()
        self.stub.key_workspace = {"ro-key": "ws1"}
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stored()["workspace_id"], "ws1")

    def test_a_failed_key_lookup_leaves_the_stored_values_and_matches_by_address(self):
        self.hosted(key_rw="rw-key", workspace_url="http://team3.crm.example.test/")
        self.three_workspaces()
        self.stub.current_error = "Internal server error"
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("currentWorkspace", self.stub.ops)
        self.assertEqual(self.stub.login_tokens, ["login-SECRET-3"])

    def test_without_a_key_answer_the_address_picks_the_workspace(self):
        self.hosted(workspace_url="http://team3.crm.example.test/")
        self.three_workspaces()
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stub.login_tokens, ["login-SECRET-3"])
        self.assertEqual(self.stub.origins[-1], "http://team3.crm.example.test")
        self.assertEqual(self.stored()["workspace_id"], "ws3")

    def test_a_base_address_that_matches_no_workspace_is_ambiguous(self):
        self.hosted()
        self.three_workspaces()
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 4)
        out = self.lines(proc)[0]
        self.assertEqual(out["error"], "ambiguous_workspace")
        self.assertIn("3 workspaces", out["message"])
        self.assertIn("none has the address", out["message"])
        self.assertIn(self.base, out["message"])
        self.assertNotIn("getAuthTokensFromLoginToken", self.stub.ops)
        self.assertNotIn("workspace_id", self.stored())

    def test_an_address_two_workspaces_share_is_ambiguous(self):
        self.hosted(workspace_url="https://crm.acme.example/")
        self.three_workspaces(custom="https://crm.acme.example/")
        self.stub.urls["ws3"]["customUrl"] = "https://crm.acme.example"
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 4)
        out = self.lines(proc)[0]
        self.assertEqual(out["error"], "ambiguous_workspace")
        self.assertIn("2 of them have the address", out["message"])

    def test_a_stored_id_signs_in_with_the_workspaces_own_address(self):
        # workspace_url left at the base address, as crm.sh add stores it.
        self.hosted(workspace_id="ws2", workspace_url=self.base + "/")
        self.three_workspaces()
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.stub.origins[-1], "http://team2.crm.example.test")

    def test_stored_workspace_id_picks_that_workspace(self):
        self.hosted(workspace_id="ws2")
        self.stub.workspaces = 2
        self.stub.login_tokens.clear()
        proc = self.key("create", "--name", "Ada", "--access", "read", "--slug", "hosted", **self.HOSTED_ENV)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.stub.login_tokens, ["login-SECRET-2"])

    OWNER_JSON = json.dumps({"email": "boss@example.com", "password": PASSWORD})

    def test_owner_stdin_signs_in_with_the_login_on_stdin_and_ignores_the_variables(self):
        self.hosted()
        proc = self.key("create", "--name", "Ada", "--access", "read", "--slug", "hosted", "--owner-stdin",
                        stdin=self.OWNER_JSON, TWENTY_OWNER_EMAIL="other@example.com",
                        TWENTY_OWNER_PASSWORD="env-pw-SECRET")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.lines(proc)[0]["id"], "key-3")
        self.assertEqual(self.stub.passwords[-1], PASSWORD)
        self.assertNotIn("env-pw-SECRET", proc.stdout + proc.stderr)

    def test_owner_stdin_works_for_list_and_revoke(self):
        self.hosted()
        self.key("create", "--name", "Ada", "--access", "read", "--slug", "hosted", "--owner-stdin",
                 stdin=self.OWNER_JSON)
        proc = self.key("list", "--name", "Ada", "--slug", "hosted", "--owner-stdin", stdin=self.OWNER_JSON)
        self.assertEqual((proc.returncode, self.lines(proc)), (0, [{"id": "key-3", "name": "Ada", "revoked": False}]))
        proc = self.key("revoke", "--id", "key-3", "--slug", "hosted", "--owner-stdin", stdin=self.OWNER_JSON)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))

    def test_owner_stdin_wrong_password_is_login_refused(self):
        self.hosted()
        self.stub.sign_in_error = "Wrong password"
        proc = self.key("create", "--name", "Ada", "--access", "read", "--slug", "hosted", "--owner-stdin",
                        stdin=self.OWNER_JSON)
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(self.lines(proc)[0]["error"], "login_refused")
        self.assertNotIn("createApiKey", self.stub.ops)

    def test_owner_stdin_bad_input_is_a_usage_error_that_echoes_nothing(self):
        self.hosted()
        bad = ["", "  \n", "not json " + PASSWORD, json.dumps([PASSWORD]),
               json.dumps({"email": "boss@example.com"}),
               json.dumps({"email": "boss@example.com", "password": ""}),
               json.dumps({"email": "boss@example.com", "password": 7}),
               json.dumps({"email": "boss@example.com", "password": PASSWORD, "extra": 1}),
               self.OWNER_JSON + "\n" + self.OWNER_JSON]
        for text in bad:
            proc = self.key("list", "--name", "Ada", "--slug", "hosted", "--owner-stdin", stdin=text, **self.HOSTED_ENV)
            self.assertEqual(proc.returncode, 4, text)
            self.assertEqual(proc.stderr, "")
            self.assertTrue(proc.stdout.startswith("bad_input\t--owner-stdin"), proc.stdout)
            self.assertEqual(len(proc.stdout.splitlines()), 1)
        self.assertEqual(self.stub.ops, [])

    def test_owner_stdin_with_main_is_a_usage_error(self):
        proc = self.key("list", "--name", "Ada", "--owner-stdin", stdin=self.OWNER_JSON)
        self.assertEqual(proc.returncode, 4)
        self.assertTrue(proc.stdout.startswith("bad_input\t"), proc.stdout)
        self.assertIn("'main' is local", proc.stdout)
        self.assertEqual(self.stub.ops, [])

    def test_a_local_workspace_under_another_slug_signs_in_with_the_env_owner(self):
        # crm.sh init can adopt a stored local workspace under a slug other
        # than main; it is still the local instance and its .env owner.
        main = addon_store.instance_values(addon_store.addon_dir(self.droot, MANIFEST), "main")
        addon_store.apply_instance(MANIFEST, self.droot, "sales",
                                   {"url": main.get("url") or "http://twenty-server:3000", "local": True,
                                    "access": "write", "key_rw": "x",
                                    "workspace_id": main["workspace_id"], "workspace_url": main["workspace_url"]})
        proc = self.key("list", "--name", "Ada", "--slug", "sales")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("signing in as owner@crm.localhost", proc.stderr)
        proc = self.key("list", "--name", "Ada", "--slug", "sales", "--owner-stdin", stdin=self.OWNER_JSON)
        self.assertEqual(proc.returncode, 4)
        self.assertTrue(proc.stdout.startswith("bad_input\t"), proc.stdout)
        self.assertIn("'sales' is local", proc.stdout)

    def test_revoke_of_an_already_revoked_key_succeeds_silently(self):
        self.key("create", "--name", "Ada", "--access", "read")
        self.key("revoke", "--id", "key-3")
        self.stub.ops.clear()
        proc = self.key("revoke", "--id", "key-3")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn("revokeApiKey", self.stub.ops)

    def test_revoke_of_an_unknown_key_is_not_found(self):
        proc = self.key("revoke", "--id", "key-99")
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(self.lines(proc)[0]["error"], "not_found")
        self.assertNotIn("revokeApiKey", self.stub.ops)

    def test_revoke_errors_are_no_access_or_command_failed(self):
        self.key("create", "--name", "Ada", "--access", "read")
        self.stub.refuse["revokeApiKey"] = "Forbidden: you don't have permission"
        proc = self.key("revoke", "--id", "key-3")
        self.assertEqual((proc.returncode, self.lines(proc)[0]["error"]), (4, "no_access"))
        self.stub.refuse["revokeApiKey"] = "database exploded"
        proc = self.key("revoke", "--id", "key-3")
        self.assertEqual((proc.returncode, self.lines(proc)[0]["error"]), (4, "command_failed"))
        self.assertIn("database exploded", self.lines(proc)[0]["message"])

    def test_other_graphql_errors_on_list_and_create_are_command_failed(self):
        self.stub.refuse["apiKeys"] = "internal error"
        proc = self.key("list", "--name", "Ada")
        self.assertEqual(self.lines(proc)[0]["error"], "command_failed")
        del self.stub.refuse["apiKeys"]
        self.stub.refuse["createApiKey"] = "internal error"
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(self.lines(proc)[0]["error"], "command_failed")

    def test_a_token_failure_revokes_the_new_key(self):
        self.stub.refuse["generateApiKeyToken"] = "token service down"
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 4)
        out = self.lines(proc)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["error"], "command_failed")
        self.assertIn("revokeApiKey", self.stub.ops)
        self.assertEqual(self.stub.keys[-1]["revokedAt"], "now")
        self.assertNotIn("key-3", out[0]["message"])

    def test_a_token_failure_and_a_failed_revoke_names_the_key_id(self):
        self.stub.refuse["generateApiKeyToken"] = "token service down"
        self.stub.refuse["revokeApiKey"] = "still down"
        proc = self.key("create", "--name", "Ada", "--access", "read")
        self.assertEqual(proc.returncode, 4)
        out = self.lines(proc)
        self.assertEqual(out[0]["error"], "command_failed")
        self.assertIn("key-3", out[0]["message"])

if __name__ == "__main__":
    unittest.main(verbosity=1)
