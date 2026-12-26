#!/usr/bin/env python3
"""The rows in docs/contracts/ match the code they describe, in both directions.

A row with no code behind it fails, and so does code with no row:

- credentials.md: the broker's routes, the error codes and statuses of /fill,
  /release and /signin, every other code broker/server.py can answer, and the
  `error` values of a /fill that reached the page. Read with `ast` from
  compose/bitwarden-broker/broker/.
- storage.md: the data root's subdirectories and container paths, the
  *_DIR settings with a default under ./data, the named volumes, and the
  subdirectories make data-dir-migrate copies. Read from the compose files,
  .env.example, data-root.sh and data-dir.sh.
- secrets.md: the *_FILE variables, the mounted secret folders and env files,
  and the .env keys it says setup.sh generates (doc to code only: the row
  gives examples).
- upstreams.md: one row per overlay (overlays.list, the cont-init scripts that
  do something themselves, the s6 services, the WebUI patches) and per vendored
  adapter, the pins in the adapter rows, the gateway error codes a row names,
  and every script, make target and link a row points at.

Covered elsewhere: Hermes, WebUI and store image pins (test-contract-pins.py), the
manifest table in tools.md (test-tools-md-fields.py), the plan formats
(test-addon-golden.py), the add-on store's file modes (test-addon-store.py).

Not checked, because the code has no single place that says it: which
/signin route can answer which code, the upstreams.md columns Over cap and
Class, and the Written by and Read by columns.

The end of the test breaks copies of the pages and checks that each break is
noticed, so a pattern that stops matching can't pass.

    python3 scripts/test-contract-rows.py
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import compose_text  # noqa: E402
from testkit import Checks, fail  # noqa: E402

BROKER = ROOT / "compose" / "bitwarden-broker" / "broker"
HERMES = ROOT / "compose" / "hermes"
PAGES = ("credentials", "storage", "secrets", "upstreams")
# Overlays whose row isn't named after one patch script.
OVERLAY_ALIASES = {
    "send-message tools": {"send-message-tool", "ensure-send-message-tools"},
    "bwbroker plugin + install": {"14-install-bwbroker-plugin"},
}
# *_FILE settings that hold no secret, so secrets.md has no row for them.
NOT_SECRET = {
    "LLM_PROXY_MODEL_DEFAULTS_FILE": "per-model request defaults (models.md)",
    "MAIL_INDEX_FILE": "file name of the mail index",
    "MESSAGES_INDEX_FILE": "file name of the Messages index",
}
# The one adapter whose changes are listed in its source, not a VENDORED.md.
SOURCE_LISTED = {"compose/search-gate": "search_gate.py"}


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


# --- reading the pages ----------------------------------------------------------

def spans(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def table(page: str, header: str) -> list[list[str]]:
    """The body rows of the one table whose header line starts with HEADER."""
    lines = page.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(header)]
    if len(starts) != 1:
        fail(f"expected one table starting {header!r}, found {len(starts)}")
    return rows_at(lines, starts[0])


def rows_at(lines: list[str], start: int) -> list[list[str]]:
    rows = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        rows.append([c.strip() for c in line.strip().strip("|").split(" | ")])
    return rows


def differ(out: list[str], page: str, what: str, doc: set, code: set, where: str) -> None:
    for x in sorted(doc - code):
        out.append(f"{page}: {what} {x} has no code behind it in {where}")
    for x in sorted(code - doc):
        out.append(f"{page}: {what} {x} from {where} has no row")


# --- credentials.md -------------------------------------------------------------

def module(name: str) -> ast.Module:
    return ast.parse((BROKER / name).read_text(encoding="utf-8"))


def constant(tree: ast.Module, name: str, scope: dict | None = None) -> dict:
    """A module-level dict literal; `**mod.NAME` entries come from SCOPE."""
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            out: dict = {}
            for key, value in zip(node.value.keys, node.value.values):
                if key is None:
                    out |= (scope or {})[ast.unparse(value)]
                else:
                    out[ast.literal_eval(key)] = ast.literal_eval(value)
            return out
    fail(f"{name} not found in the broker")


def raised(node: ast.AST, error: str = "HttpError") -> set[tuple]:
    """The literal arguments of every ERROR(...) under NODE; a conditional gives both sides."""
    found: set[tuple] = set()
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and getattr(call.func, "id", "") == error:
            args = [[b.value for b in ((a.body, a.orelse) if isinstance(a, ast.IfExp) else (a,))
                     if isinstance(b, ast.Constant)] for a in call.args]
            if error == "HttpError":
                found |= {(code, status) for status in args[0] for code in args[1]}
            else:
                found |= {(code,) for code in args[0]}
    return found


def functions(tree: ast.Module, cls: str) -> dict[str, ast.AST]:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            return {n.name: n for n in node.body if isinstance(n, ast.FunctionDef)}
    fail(f"class {cls} not found in broker/server.py")


def routes(tree: ast.Module, cls: str) -> set[str]:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for n in node.body:
                if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "routes":
                    return {f"{m} {path}" for path, methods in ast.literal_eval(n.value).items() for m in methods}
    fail(f"no routes in {cls}")


def credentials(page: str, out: list[str]) -> None:
    name, server = "credentials.md", module("server.py")
    doc = {r for row in table(page, "| Route | Operation |") for r in spans(row[0])}
    differ(out, name, "route", doc, routes(server, "_TcpHandler"), "server.py's _TcpHandler.routes")
    for route in sorted(routes(server, "_UnixHandler") - {"GET /health"}):
        if f"`{route}`" not in page:
            out.append(f"{name}: the socket route {route} is not named")

    read_status = constant(module("bwcli.py"), "READ_STATUS")
    signin = constant(module("signin.py"), "STATUS", {"bwcli.READ_STATUS": read_status})
    broker = functions(server, "Broker")
    # bad_request is on every route and has a sentence of its own.
    endpoint = raised(broker["_endpoint"])
    want = {
        "/fill": raised(broker["post_fill"]) | endpoint | set(read_status.items()),
        "/release": raised(broker["post_release"]),
        "/signin": set(signin.items()) | endpoint,
    }
    got: dict[str, set] = {k: set() for k in want}
    for codes, status, where, _meaning in table(page, "| Code | Status |"):
        for route in want:
            if route in {"/" + s.split("/")[1] for s in spans(where) if s.startswith("/")}:
                got[route] |= {(c, int(status)) for c in spans(codes)}
    for route, codes in want.items():
        differ(out, name, f"{route} error", got[route],
               {c for c in codes if c[0] != "bad_request"}, "the broker")

    # Every code the broker answers is named somewhere, with its status beside it.
    flat = " ".join(page.split())
    every = raised(server) | {(c, 429 if c == "too_many" else 400)
                              for (c,) in raised(module("requests_store.py"), "RequestError")}
    # The answers to a request the stdlib handler refuses. It drops a connection
    # that times out without answering, so the 408 entry is never sent.
    every |= {(c, s) for s, c in constant(server, "_STATUS_CODES").items() if s != 408}
    every |= {(c, int(s)) for s, c in re.findall(
        r'status, payload = (5\d\d), \{"error": "(\w+)"\}', (BROKER / "server.py").read_text(encoding="utf-8"))}
    # "`code` (400)", or "`code` (413 for the body, 414 for the URL)".
    said = {(c, int(s)) for c, inside in re.findall(r"`(\w+)` \((\d{3}\b[^)]*)\)", flat)
            for s in re.findall(r"\b\d{3}\b", inside)}
    tabled = set().union(*got.values())
    for code, status in sorted(every - tabled - said):
        out.append(f"{name}: the broker answers {code} ({status}) and no row or sentence says so")
    for code, status in sorted(said - every - tabled):
        out.append(f"{name}: says {code} ({status}), which the broker never answers")

    fill_errors = {n.value.value for n in module("cdp.py").body
                   if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                   and isinstance(n.value.value, str) and n.targets[0].id == n.value.value.upper()}
    m = re.search(r"an `error` that is null or one of (.*?) \(from `cdp\.py`\)", flat)
    differ(out, name, "/fill result error", set(spans(m.group(1))) if m else set(),
           fill_errors - {"handover_refused"}, "cdp.py")


# --- storage.md -----------------------------------------------------------------

def shell_list(rel: str, name: str) -> set[str]:
    m = re.search(rf"^{name}=\(([^)]*)\)", read(rel), re.M)
    if not m:
        fail(f"{name} not found in {rel}")
    return set(m.group(1).split())


def named_volumes() -> set[str]:
    found: set[str] = set()
    for path in compose_text.compose_files(ROOT):
        m = re.search(r"^volumes:\n((?:[ #].*\n|\n)*)", path.read_text(encoding="utf-8") + "\n", re.M)
        if m:
            found |= set(re.findall(r"^  ([a-z][a-z0-9_]*):", m.group(1), re.M))
    return found


def storage(page: str, compose: str, out: list[str]) -> None:
    name = "storage.md"
    copied = shell_list("scripts/lib/data-root.sh", "USER_DATA_SUBDIRS")
    uncopied = shell_list("scripts/data-dir.sh", "UNCOPIED_SUBDIRS")
    # Host path under the data root -> its container paths.
    binds: dict[str, set[str]] = {}
    for src, dst in re.findall(r"\$\{ASSISTANT_DATA_ROOT:-\./data\}/([^:\s\"]+):([^:\s\"]+)", compose):
        binds.setdefault(src, set()).add(dst)
    doc_top = set()
    for host, container, _contents in table(page, "| Host path | Container path |"):
        path = spans(host)[0].removeprefix("<data root>/").rstrip("/")
        doc_top.add(path.split("/")[0])
        if "<" not in path:
            paths = {s for s in spans(container) if s.startswith("/")}
            differ(out, name, f"container path of {path}:", paths, binds.get(path, set()), "the compose files")
    differ(out, name, "data root folder", doc_top,
           copied | uncopied | {p.split("/")[0] for p in binds}, "the compose files and data-dir.sh")
    m = re.search(r"These subdirectories, without (.*?), are the ones `make data-dir-migrate` copies",
                  " ".join(page.split()))
    differ(out, name, "folder migrate leaves:", {s.rstrip("/") for s in spans(m.group(1))} if m else set(),
           uncopied, "data-dir.sh")

    settings = {}
    for setting, default, _contents in table(page, "| Setting | Default | Contents |"):
        if setting.startswith("`"):
            settings[spans(setting)[0]] = (spans(default) or [None])[0]
    code: dict[str, set[str]] = {}
    for key, default in (re.findall(r"^([A-Z_]+_DIR)=(\./data\S*)$", read(".env.example"), re.M)
                         + re.findall(r"\$\{([A-Z_]+_DIR):-(\./data[^}]*)\}", compose)):
        code.setdefault(key, set()).add(default)
    differ(out, name, "setting", set(settings), set(code), "the compose files and .env.example")
    for key in sorted(set(settings) & set(code)):
        # No default in the row: the user sets it, and compose has a placeholder.
        if settings[key] is not None and code[key] != {settings[key]}:
            out.append(f"{name}: {key} defaults to {sorted(code[key])}, the row says {settings[key]}")

    m = re.search(r"^Named Docker volumes hold the rest:(.*?)\n\n", page, re.M | re.S)
    named = {s for s in spans(m.group(1)) if re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)+", s)} if m else set()
    # The paragraph ends "and caches" for the volumes with cache in their name.
    differ(out, name, "volume", named, {v for v in named_volumes() if "cache" not in v}, "the compose files")


# --- secrets.md -----------------------------------------------------------------

def secrets(page: str, compose: str, out: list[str]) -> None:
    name = "secrets.md"
    rows = table(page, "| Location | Written by | Read by |")
    where = " ".join(r[0] for r in rows)
    variables = set(re.findall(r"\$\{([A-Z0-9_]+_FILE)\b", compose))
    differ(out, name, "variable", {s for s in spans(where) if re.fullmatch(r"[A-Z0-9_]+_FILE", s)},
           variables - set(NOT_SECRET), "the compose files")
    for key in sorted(set(NOT_SECRET) - variables):
        out.append(f"scripts/test-contract-rows.py: {key} is in NOT_SECRET but no compose file reads it")

    generated = set(re.findall(r"set_env_if_placeholder \.env ([A-Z0-9_]+)", read("scripts/setup.sh")))
    env_row = next((r[0] for r in rows if r[0].startswith("`.env`")), "")
    for key in sorted(set(spans(env_row)) - {".env"} - generated):
        out.append(f"{name}: scripts/setup.sh generates no {key}")
    if not env_row:
        out.append(f"{name}: no `.env` row")

    # Mounted files and folders that hold secrets, written as the page writes them.
    sources = compose_text.bind_sources(compose)
    sources |= set(re.findall(r"^\s+- (?:path: )?(\./\S+\.env)$", compose, re.M))
    located: set[str] = set()
    for src in sources:
        src = re.sub(r"^\$\{ASSISTANT_DATA_ROOT[^}]*\}", "<data root>", src)
        src = re.sub(r"^\$\{BITWARDEN_HOST_DATA_DIR[^}]*\}", "<BITWARDEN_HOST_DATA_DIR>", src)
        src = re.sub(r"^(<data root>/addons)/[^/]+", r"\1/<short id>", src).removeprefix("./")
        src = re.sub(r"^(compose/postgres/services)/[^/]+\.env$", r"\1/<slug>.env", src)
        located.add(src)
    is_secret = re.compile(r"/secrets(/|$)|\.env$|/id_ed25519$|/broker-api$|^<BITWARDEN_HOST_DATA_DIR>/local(/|$)")
    documented = {s.rstrip("/") for r in rows for s in spans(r[0])
                  if s.startswith(("<data root>/", "<BITWARDEN_HOST_DATA_DIR>/", "compose/"))}
    # This row names its folder in words: `broker-api/api-token` under the variable.
    if any(r[0].startswith("`broker-api/api-token` under `BITWARDEN_HOST_DATA_DIR`") for r in rows):
        documented.add("<BITWARDEN_HOST_DATA_DIR>/broker-api")
    for src in sorted(s for s in located if is_secret.search(s)):
        if not any(src == d or src.startswith(d + "/") for d in documented):
            out.append(f"{name}: the compose files mount {src}, which no row's Location covers")
    for d in sorted(documented):
        if not any(s == d or s.startswith(d + "/") for s in located):
            out.append(f"{name}: {d} is mounted by no compose file")


# --- upstreams.md ---------------------------------------------------------------

def overlays() -> set[str]:
    """Overlay names as upstreams.md writes them: a patch script without patch-
    and .py, a cont-init script or an s6 service by its own name."""
    listed = [line.split()[1] for line in read("compose/hermes/overlays.list").splitlines()
              if line.strip() and not line.startswith("#")]
    found = {n.removeprefix("patch-").removesuffix(".py") for n in listed}
    # The scripts named NN-patch-*.sh only run a group of overlays.list.
    found |= {p.stem for p in HERMES.glob("[0-9]*.sh") if "run-overlays.sh" not in p.read_text(encoding="utf-8")}
    found |= {p.name for p in (HERMES / "s6").iterdir() if (p / "run").is_file()}
    found |= {p.stem for p in (HERMES / "scripts").glob("patch-webui-*.py")}
    return found


def upstreams(page: str, out: list[str]) -> None:
    name = "upstreams.md"
    lines = page.splitlines()
    rows = [r for i, line in enumerate(lines) if line.startswith("| Overlay | Over cap |")
            for r in rows_at(lines, i)]
    doc: set[str] = set()
    for row in rows:
        title = row[0].strip("`")
        names = OVERLAY_ALIASES.get(title, {title})
        if names & doc:
            out.append(f"{name}: {title} has two rows")
        doc |= names
        # Gateway error codes, "4028" or "4080-4083", are in the overlay's own files.
        files = [p for n in names for p in (HERMES / f"patch-{n}.py", HERMES / f"{n.replace('-', '_')}.py")
                 if p.is_file()]
        source = "\n".join(p.read_text(encoding="utf-8") for p in files)
        for code in gateway_codes(row[2]):
            if not re.search(rf"(?<!\d){code}(?!\d)", source):
                out.append(f"{name}: {title} names error {code}, which its files don't")
    differ(out, name, "overlay", doc, overlays(), "compose/hermes")
    # 408x is the range the overlays added; other 4xxx numbers in them are
    # upstream's codes or sizes.
    own = {c for p in HERMES.glob("*.py") for c in re.findall(r"(?<![\w.])(408\d)(?!\w)", p.read_text(encoding="utf-8"))}
    named = {c for row in rows for c in gateway_codes(row[2])}
    for code in sorted(own - named):
        out.append(f"{name}: no overlay row names error {code}")

    adapters = table(page, "| Adapter | Upstream and pin |")
    vendored = {str(p.parent.relative_to(ROOT)) for p in ROOT.glob("compose/*/VENDORED.md")}
    differ(out, name, "adapter", {spans(r[0])[0] for r in adapters}, vendored | set(SOURCE_LISTED),
           "compose/*/VENDORED.md")
    for row in adapters:
        folder = spans(row[0])[0]
        notes = ROOT / folder / SOURCE_LISTED.get(folder, "VENDORED.md")
        text = notes.read_text(encoding="utf-8") if notes.is_file() else ""
        for pin in (s for s in spans(row[1]) if re.fullmatch(r"[0-9a-f]{7,40}|\d+(\.\d+)+", s)):
            if pin not in text:
                out.append(f"{name}: {folder} is pinned at {pin}, which {notes.name} doesn't name")

    targets = set(re.findall(r"^([a-z][a-z0-9-]*):", read("Makefile"), re.M))
    for row in rows + adapters:
        title, text = row[0].strip("`"), " | ".join(row)
        for path in re.findall(r"scripts/[\w.-]+\.(?:py|sh)", text):
            if not (ROOT / path).is_file():
                out.append(f"{name}: {title} names {path}, which doesn't exist")
        for target in re.findall(r"`make ([a-z0-9-]+)`", text):
            if target not in targets:
                out.append(f"{name}: {title} names make {target}, which the Makefile doesn't have")
        for link in re.findall(r"\]\((\.\./[^)#]+)", text):
            if not (ROOT / "docs" / "contracts" / link).is_file():
                out.append(f"{name}: {title} links {link}, which doesn't exist")


def gateway_codes(text: str) -> set[str]:
    found = set()
    for first, last in re.findall(r"(?<!\d)(4\d{3})(?:-(4\d{3}))?(?!\d)", text.replace(",", "")):
        if first != "4000":  # a character count, upstream's own code is not the row's
            found |= {str(n) for n in range(int(first), int(last or first) + 1)}
    return found


def problems(pages: dict[str, str], compose: str) -> list[str]:
    out: list[str] = []
    credentials(pages["credentials"], out)
    storage(pages["storage"], compose, out)
    secrets(pages["secrets"], compose, out)
    upstreams(pages["upstreams"], out)
    return out


# --- the check itself -----------------------------------------------------------

# Page, text to change, its replacement, and what the message must name.
BREAKS = (
    ("credentials", "| `stale_ref` | 409 |", "| `stale_ref` | 410 |", "stale_ref"),
    ("credentials", "| `no_password` | 422 |", "| `no_secret` | 422 |", "no_password"),
    ("credentials", "| `POST /sync` |", "| `POST /resync` |", "POST /sync"),
    ("credentials", "`write_unconfirmed`, ", "", "write_unconfirmed"),
    ("credentials", "`too_many` (429)", "`too_many` (420)", "too_many"),
    ("credentials", "431 for the headers", "430 for the headers", "431"),
    ("storage", "`/opt/voice`", "`/opt/voices`", "/opt/voices"),
    ("storage", "| `TWENTY_DATA_DIR` | `./data/twenty` |", "| `TWENTY_DATA_DIR` | `./data/crm` |", "TWENTY_DATA_DIR"),
    ("storage", "`gptr_outputs`,", "", "gptr_outputs"),
    ("storage", "| `<data root>/corpora/` |", "| `<data root>/corpus/` |", "corpora"),
    ("secrets", "`TWENTY_DB_PASSWORD_FILE`, ", "", "TWENTY_DB_PASSWORD_FILE"),
    ("secrets", "`N8N_ENCRYPTION_KEY`", "`N8N_KEY`", "N8N_KEY"),
    ("secrets", "| `<data root>/web-browser/secrets/`", "| `<data root>/browser/secrets/`", "<data root>/web-browser/secrets"),
    ("upstreams", "| `kanban-hold` |", "| `kanban-holds` |", "kanban-hold "),
    ("upstreams", "| `gateway-compat-proxy` |", "| `compat-proxy` |", "gateway-compat-proxy"),
    ("upstreams", "(4084-4086)", "(4084-4085)", "4086"),
    ("upstreams", "| `compose/gptr-mcp` |", "| `compose/gpt-mcp` |", "compose/gptr-mcp"),
    ("upstreams", "`scripts/test-kanban-wake.py`", "`scripts/test-kanban-woke.py`", "test-kanban-woke.py"),
)


def main() -> None:
    checks = Checks()
    pages = {p: read(f"docs/contracts/{p}.md") for p in PAGES}
    compose = compose_text.read_all(ROOT) + "".join(
        "\n" + p.read_text(encoding="utf-8") for p in sorted(ROOT.glob("*hermes-terminal.yml")) + sorted(HERMES.glob("*.yml")))
    real = problems(pages, compose)
    for p in real:
        checks.fail(p)
    for page, old, new, named in BREAKS:
        if old not in pages[page]:
            checks.fail(f"self-check: {page}.md no longer has {old!r}; pick another row in BREAKS")
            continue
        found = set(problems({**pages, page: pages[page].replace(old, new)}, compose)) - set(real)
        checks.expect(any(named in p + " " for p in found),
                      f"self-check: {page}.md with {old!r} changed to {new!r} went unnoticed ({sorted(found)})")
    checks.finish("ok contract rows match the code")


if __name__ == "__main__":
    main()
