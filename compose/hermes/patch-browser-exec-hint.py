#!/usr/bin/env python3
"""Fix the hints browser_exec gives the model.

- A result gains a ``hint`` when the code imported the pre-defined helpers
  from a module that does not exist, or ran and printed nothing, or when it set
  an input's ``.value`` inside js(), which React-style forms do not see.
- A trailing bare expression (``js(...)``, ``page_info()``) is printed, as a
  Python prompt does, so its value comes back.
- browser_vault save_login's ``next`` names the fill action and the handle
  when the save could not fill the page (no login form open).

The logic lives in browser_exec_hints.py, copied into /opt/hermes/tools/.
"""
from __future__ import annotations

from pathlib import Path

from overlay_patch import ROOT, FileEdit, edit_files, install, one_of

TAG = "[patch-browser-exec-hint]"
TARGET = ROOT / "tools" / "browser_use_cli.py"
HELPER_SRC = Path("/bootstrap/browser_exec_hints.py")
HELPER_DST = ROOT / "tools" / "browser_exec_hints.py"
MARKER_RESULT = "# assistant-stack: browser_exec result hints"
MARKER_ECHO = "# assistant-stack: print a trailing browser_exec expression"
VAULT_TARGET = ROOT / "tools" / "browser_vault_tool.py"
MARKER_SAVE_NEXT = "# assistant-stack: vault save next step"

OLD_RESULT = (
    "    if stderr:\n"
    "        result[\"stderr\"] = stderr\n"
    "    screenshot = _find_screenshot(proc.stdout, started)\n"
)

NEW_RESULT = (
    "    if stderr:\n"
    "        result[\"stderr\"] = stderr\n"
    "    # assistant-stack: browser_exec result hints\n"
    "    try:\n"
    "        from tools.browser_exec_hints import result_hint\n"
    "        _exec_hint = result_hint(code, proc.returncode, proc.stdout, stderr)\n"
    "    except Exception:\n"
    "        logger.debug(\"browser_exec hint failed\", exc_info=True)\n"
    "        _exec_hint = None\n"
    "    if _exec_hint:\n"
    "        result[\"hint\"] = _exec_hint\n"
    "    screenshot = _find_screenshot(proc.stdout, started)\n"
)

OLD_ECHO = (
    "    timeout = _clamp_timeout(timeout_s)\n"
    "    started = time.time()\n"
)

NEW_ECHO = (
    "    # assistant-stack: print a trailing browser_exec expression\n"
    "    try:\n"
    "        from tools.browser_exec_hints import echo_last_expression\n"
    "        code = echo_last_expression(code)\n"
    "    except Exception:\n"
    "        logger.debug(\"browser_exec echo failed\", exc_info=True)\n"
    "    timeout = _clamp_timeout(timeout_s)\n"
    "    started = time.time()\n"
)

OLD_SAVE_NEXT = (
    "    filled = json.loads(browser_vault_fill(meta.id, task_id=effective_task_id))\n"
    "    return json.dumps({\"success\": True, \"handle\": meta.id, \"origin\": origin, \"identifier\": identifier,\n"
    "                       \"identifier_type\": id_type, \"fill\": filled,\n"
    "                       \"next\": \"Type the identifier into the username field if the form has one, then submit.\"},\n"
)

NEW_SAVE_NEXT = (
    "    filled = json.loads(browser_vault_fill(meta.id, task_id=effective_task_id))\n"
    "    # assistant-stack: vault save next step\n"
    "    _save_next = \"Type the identifier into the username field if the form has one, then submit.\"\n"
    "    try:\n"
    "        from tools.browser_exec_hints import save_login_next\n"
    "        _save_next = save_login_next(meta.id, bool(filled.get(\"success\")))\n"
    "    except Exception:\n"
    "        logger.debug(\"vault save next-step hint failed\", exc_info=True)\n"
    "    return json.dumps({\"success\": True, \"handle\": meta.id, \"origin\": origin, \"identifier\": identifier,\n"
    "                       \"identifier_type\": id_type, \"fill\": filled,\n"
    "                       \"next\": _save_next},\n"
)


# v0.23.6 returns the fill's own ``next``, else a one-line note that the fill did not land. The overlay
# keeps that for a fill that landed and replaces the note with the handle-naming text.
OLD_SAVE_NEXT_V0236 = (
    "    filled = json.loads(browser_vault_fill(meta.id, task_id=effective_task_id))\n"
    "    return json.dumps({\"success\": True, \"handle\": meta.id, \"origin\": origin, \"identifier\": identifier,\n"
    "                       \"identifier_type\": id_type, \"fill\": filled,\n"
    "                       \"next\": filled.get(\"next\") or \"The login is saved but the fill did not land (see fill); call \"\n"
    "                                                     \"browser_vault action=fill with this handle once the form is ready.\"},\n"
)

NEW_SAVE_NEXT_V0236 = (
    "    filled = json.loads(browser_vault_fill(meta.id, task_id=effective_task_id))\n"
    "    # assistant-stack: vault save next step\n"
    "    _save_next = filled.get(\"next\") or \"The login is saved but the fill did not land (see fill).\"\n"
    "    if not filled.get(\"success\"):\n"
    "        try:\n"
    "            from tools.browser_exec_hints import save_login_next\n"
    "            _save_next = save_login_next(meta.id, False)\n"
    "        except Exception:\n"
    "            logger.debug(\"vault save next-step hint failed\", exc_info=True)\n"
    "    return json.dumps({\"success\": True, \"handle\": meta.id, \"origin\": origin, \"identifier\": identifier,\n"
    "                       \"identifier_type\": id_type, \"fill\": filled,\n"
    "                       \"next\": _save_next},\n"
)


def main() -> None:
    install(HELPER_SRC, HELPER_DST, TAG)
    edit_files([
        FileEdit(TARGET, [(OLD_RESULT, NEW_RESULT)], label="result hints", marker=MARKER_RESULT),
        FileEdit(TARGET, [(OLD_ECHO, NEW_ECHO)], label="expression echo", marker=MARKER_ECHO),
        FileEdit(VAULT_TARGET, [one_of((OLD_SAVE_NEXT, NEW_SAVE_NEXT), (OLD_SAVE_NEXT_V0236, NEW_SAVE_NEXT_V0236))], label="vault save next step",
                 marker=MARKER_SAVE_NEXT),
    ], MARKER_RESULT, TAG)


if __name__ == "__main__":
    main()
