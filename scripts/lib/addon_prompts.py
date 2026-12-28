"""The host side of `addon.sh connect` in a terminal: what to ask, and the
staged values the answers make. addon_cli.py runs it; scripts/lib/
addon-connect.sh asks the questions. The staged values hold secrets."""

from __future__ import annotations

import re

import addon_manifest as am
import addon_store as store

_DOCS_RE = re.compile(r"docs/[A-Za-z0-9_-]+\.md")


def _entry(manifest: dict) -> dict:
    entry = next((e for e in am.mcp_entries(manifest) if "instances" in e), None)
    if entry is None:
        raise store.InputError("this add-on has no terminal prompts; pass its values as JSON on stdin")
    return entry


def _key_names(manifest: dict) -> dict:
    """{"ro": setting, "rw": setting} of an entry with a key per level, else {}."""
    return (_entry(manifest)["instances"].get("auth") or {}).get("secret", {})


def questions(manifest: dict) -> list[tuple[str, str, str, str, str]]:
    """(name, type, label, options, "required"|"key") per question: every
    instance setting with no default that isn't optional, in manifest order,
    then the read-only and read-write keys, which may be skipped. The access
    setting is never one: the write question sets it."""
    keys = list(_key_names(manifest).items())
    keys.sort()  # ro, rw
    key_names = [name for _level, name in keys]
    access = store.access_setting(manifest)
    schema = store.instance_schema(manifest)

    def row(name: str, kind: str) -> tuple[str, str, str, str, str]:
        spec = schema[name]
        return name, spec["type"], spec.get("label", name), ",".join(spec.get("options", [])), kind

    asked = [row(name, "required") for name, spec in schema.items()
             if name != access and name not in key_names
             and "default" not in spec and not spec.get("optional")]
    return asked + [row(name, "key") for name in key_names]


def info(manifest: dict) -> list[tuple[str, str]]:
    """What addon-connect.sh needs besides the questions: title, flag, ask
    (1 when there is an access level to choose), the key settings' names, the
    settings not asked for and the docs page."""
    keys = _key_names(manifest)
    asked = {q[0] for q in questions(manifest)} | {store.access_setting(manifest)}
    docs = _DOCS_RE.findall(manifest.get("description", ""))
    return [("title", manifest["title"]), ("flag", manifest["builtin"]["flag"]),
            ("ask", "1" if store.has_access_choice(manifest) else "0"),
            ("ro", keys.get("ro", "")), ("rw", keys.get("rw", "")),
            ("skipped", ", ".join(n for n in store.instance_schema(manifest) if n not in asked)),
            ("docs", docs[-1] if docs else "docs/extending.md")]


def _typed(name: str, kind: str, text: str):
    try:
        if kind in ("int", "port"):
            return int(text)
    except ValueError:
        raise store.InputError(f"{name}: not a whole number", name) from None
    if kind == "bool":
        return am.truthy(text)
    if kind == "list":
        return [item.strip() for item in text.split(",") if item.strip()]
    return text


def staged(manifest: dict, text: str) -> dict:
    """The staged values from the answers, one "name=value" line each. An
    access setting is preset for a connect hook, which runs before the write
    question: read when a read-only key was given, else write."""
    schema = store.instance_schema(manifest)
    values = {}
    for line in text.split("\n"):
        name, sep, value = line.partition("=")
        if sep and name in schema:
            values[name] = _typed(name, schema[name]["type"], value)
    keys = _key_names(manifest)
    if keys and not any(name in values for name in keys.values()):
        labels = " or ".join(schema[keys[level]].get("label", keys[level]) for level in ("ro", "rw"))
        raise store.InputError(f"no key given: give the {labels}")
    access = store.access_setting(manifest)
    if access:
        values[access] = "write" if keys and keys["ro"] not in values else "read"
    return values


def with_access(manifest: dict, values: dict, level: str) -> dict:
    """The staged VALUES with LEVEL (read or write) put where it is kept."""
    given = {name for name, value in values.items() if value}
    return {**values, **store.access_change(manifest, values, level, given)}
