#!/usr/bin/env python3
"""The resolver behind testkit_stack in testkit.sh and testkit.py.

    testkit_stack.py REPO DEST FILE...

Copies each FILE (repo-relative) and everything it needs from REPO into DEST,
keeping paths. Prints the problem and exits 1 when a file is missing or a
source line can't be resolved. See testkit_stack in testkit.sh for what is
followed.
"""

import ast, os, re, shutil, sys

repo, dest = sys.argv[1], sys.argv[2]
LIB = "scripts/lib"
# A source command at the start of a line or after ; && || then do.
SOURCE = re.compile(r"(?:^|;|&&|\|\||\bthen|\bdo)\s*(?:source|\.)\s+(\S.*)")
SH_NAME = re.compile(r"/([A-Za-z0-9_.-]+\.sh)\b")
PY = re.compile(r"/scripts/((?:lib/)?[A-Za-z0-9_-]+\.py)\b")
# A scripts/lib program run from the stack root: scripts/lib/NAME.py or .awk.
LIB_PROG = re.compile(r"\bscripts/(lib/[A-Za-z0-9_-]+\.(?:py|awk))\b")
# The folder of the script itself, as sync-terminal-backend.sh names it.
OWN_DIR = re.compile(r"\$\{?SCRIPT_DIR\}?/([A-Za-z0-9_./-]+\.(?:sh|py))\b")
LIB_PY = re.compile(r"/([A-Za-z0-9_]+\.py)\b")
todo, seen = [], set()

def need(rel, why):
    if not os.path.exists(os.path.join(repo, rel)):
        print("%s not found (needed by %s)" % (rel, why)); sys.exit(1)
    todo.append(rel)

def imports(rel, text):
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            mods = [node.module]
        else:
            continue
        for mod in mods:
            top = LIB + "/" + mod.split(".")[0]
            if os.path.isfile(os.path.join(repo, top + ".py")):
                need(top + ".py", rel)
            elif os.path.isdir(os.path.join(repo, top)):
                need(top, rel)

def sources(rel, text):
    in_lib = os.path.dirname(rel) == LIB
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = SOURCE.search(line)
        if m:
            arg, name = m.group(1), SH_NAME.search(m.group(1))
            own = OWN_DIR.search(arg)
            if name and "scripts/lib/" in arg:
                need(LIB + "/" + name.group(1), rel)
            elif own:
                need(os.path.normpath(os.path.dirname(rel) + "/" + own.group(1)), rel)
            elif name and arg.lstrip("\"").startswith("$(dirname"):
                need(os.path.dirname(rel) + "/" + name.group(1), rel)
            else:
                print("%s: cannot resolve source %s" % (rel, arg)); sys.exit(1)
        for name in PY.findall(line) + LIB_PROG.findall(line):
            need("scripts/" + name, rel)
        for name in OWN_DIR.findall(line):
            if name.endswith(".py"):
                need(os.path.normpath(os.path.dirname(rel) + "/" + name), rel)
        if in_lib:
            for name in LIB_PY.findall(line):
                if os.path.isfile(os.path.join(repo, LIB, name)):
                    need(LIB + "/" + name, rel)

for rel in sys.argv[3:]:
    need(rel, "the test")
while todo:
    rel = todo.pop()
    if rel in seen:
        continue
    seen.add(rel)
    path = os.path.join(repo, rel)
    if os.path.isdir(path):
        for base, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                if f.endswith(".py"):
                    todo.append(os.path.relpath(os.path.join(base, f), repo))
        continue
    text = open(path, encoding="utf-8").read()
    if rel.endswith(".sh"):
        sources(rel, text)
    elif rel.endswith(".py"):
        imports(rel, text)
for rel in sorted(seen):
    src, dst = os.path.join(repo, rel), os.path.join(dest, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
    else:
        shutil.copy2(src, dst)
