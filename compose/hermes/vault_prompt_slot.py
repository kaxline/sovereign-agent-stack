"""Per-turn prompt callbacks for the browser_vault actions the stack adds (stack-only).

Each action module (vault_create_login.py, vault_capture_secret.py) holds a
``PROMPT_SLOT`` and a ``make_prompt(ask)`` that builds its prompt from the
gateway's ``ask(method, params, timeout)``. gateway/session_vault_prompt.py's
prompt scope, patched once by whichever vault overlay runs first
(``PROMPT_SCOPE_EDITS`` below), calls ``install(ask)`` beside upstream's code
prompt and ``reset(tokens)`` when it restores it. A turn on the dashboard socket without
a session authority (tui_gateway's own turn loop) gets them from
agent_callbacks._wire_callbacks instead (``sidecar_edits()``). A slot is a
ContextVar, so tool workers started with ``propagate_context_to_thread`` inherit it.

A new action adds its module to ``ACTION_MODULES``. ``action_error``,
``prompt_refusal`` and ``log_refusal`` are the helpers every action shares.

``NOTIFY_SLOT`` holds a ``notify(method, params)`` that sends the client an event
with no answer expected; ``notify()`` calls it. Only the dashboard socket's
sidecar install sets one (with the session id added), so the session-authority
path sends no events.
"""
from __future__ import annotations

import contextvars
import importlib
import inspect
import json
import logging
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

ACTION_MODULES = ("tools.vault_create_login", "tools.vault_capture_secret")


class PromptSlot:
    """One action's prompt callback for the current turn."""

    def __init__(self, name: str) -> None:
        self._var: contextvars.ContextVar[Optional[Callable[..., Any]]] = contextvars.ContextVar(
            f"assistant_stack_vault_{name}_prompt", default=None)

    def set(self, cb: Optional[Callable[..., Any]]) -> contextvars.Token:
        return self._var.set(cb)

    def reset(self, token: contextvars.Token) -> None:
        self._var.reset(token)

    def get(self) -> Optional[Callable[..., Any]]:
        return self._var.get()


def action_error(error: str, error_type: str = "", **extra) -> str:
    """An action's failure result: ``{"success": false, "error", "error_type"?, ...extra}``."""
    out = {"success": False, "error": error, **extra}
    if error_type:
        out["error_type"] = error_type
    return json.dumps(out, ensure_ascii=False)


def can_prompt(can_prompt_here: Callable[..., bool], prompt: Callable[..., Any]) -> bool:
    """Ask Hermes's ``can_prompt_here`` about the callback this action uses. v0.23.2 takes it as
    an argument; before, the check always looked at the unlock prompt, which a chat surface may
    not install."""
    if inspect.signature(can_prompt_here).parameters:
        return can_prompt_here(prompt)
    return can_prompt_here()


def no_viewer_answered() -> tuple:
    """The exception a prompt raises when no viewer answered it (none attached, a client without the
    card, a timeout): ``VaultPromptUnavailable`` from v0.23.6, where the gateway's ask stopped folding
    that into an empty answer. An empty tuple before that, so ``except`` clauses catch nothing."""
    try:
        from agent.vault_backends.unlock import VaultPromptUnavailable
    except ImportError:
        return ()
    return (VaultPromptUnavailable,)


def prompt_refusal(can_prompt_here: Callable[..., bool], prompt: Optional[Callable[..., Any]],
                   no_user_can_answer: Optional[Callable[[], bool]] = None) -> str:
    """The check that stops this action asking the user, or "" when it may ask: ``no_slot`` (this
    turn installed no prompt), ``no_user_can_answer`` (single-query, cron or an unattended
    platform), ``no_callback`` (Hermes reports no prompt callback)."""
    if prompt is None:
        return "no_slot"
    if no_user_can_answer is None:
        try:
            from approval.context import _no_user_can_answer as no_user_can_answer  # v0.23.6
        except ImportError:
            from tools.approval_context import _no_user_can_answer as no_user_can_answer
    if no_user_can_answer():
        return "no_user_can_answer"
    return "" if can_prompt(can_prompt_here, prompt) else "no_callback"


def log_refusal(action: str, check: str) -> None:
    """One line per ``prompt_unavailable``: the action, the check, the session and its platform.
    Never the identifier, origin or value."""
    session = platform = ""
    try:
        from gateway.session_context import get_session_env
        session = (get_session_env("HERMES_SESSION_ID") or get_session_env("HERMES_UI_SESSION_ID")
                   or get_session_env("HERMES_SESSION_KEY"))
        platform = get_session_env("HERMES_SESSION_PLATFORM") or get_session_env("HERMES_SESSION_SOURCE")
    except Exception:  # health: allow BLE001 -- the line still names the check
        pass
    logger.info("browser_vault %s: prompt_unavailable check=%s session=%s platform=%s",
                action, check, session or "-", platform or "-")


NOTIFY_SLOT = PromptSlot("notify")


def notify(method: str, params: dict) -> None:
    """Send the client ``method`` with ``params`` when this turn has a notify callback. A failure is
    logged and dropped: the action has already done its work."""
    cb = NOTIFY_SLOT.get()
    if cb is None:
        return
    try:
        cb(method, params)
    except Exception:  # health: allow BLE001 -- a dropped event must not fail the tool
        logger.debug("vault event %s not sent", method, exc_info=True)


def profile_name() -> str:
    """This turn's Hermes profile: ``default`` for the root home, else the folder under profiles/."""
    try:
        from hermes_constants import get_hermes_home
        home = str(get_hermes_home()).rstrip("/")
    except Exception:  # health: allow BLE001 -- the event still names a profile
        return "default"
    parent, _, name = home.rpartition("/")
    return name if parent.endswith("/profiles") and name else "default"


def install(ask: Callable[[str, dict, float], Any], notify: Optional[Callable[[str, dict], Any]] = None) -> list:
    """Set every installed action's prompt for this turn, and the notify callback when one is given;
    returns the tokens for ``reset``."""
    tokens = []
    if notify is not None:
        tokens.append((NOTIFY_SLOT, NOTIFY_SLOT.set(notify)))
    for name in ACTION_MODULES:
        try:
            module = importlib.import_module(name)
            tokens.append((module.PROMPT_SLOT, module.PROMPT_SLOT.set(module.make_prompt(ask))))
        except ImportError:
            continue  # that action's overlay is not installed
        except Exception:  # health: allow BLE001 -- the action then reports prompt_unavailable
            logger.warning("vault prompt slot for %s failed", name, exc_info=True)
    return tokens


def reset(tokens: list) -> None:
    for slot, token in reversed(tokens):
        slot.reset(token)


# The one edit both vault overlays make to gateway/session_vault_prompt.py's
# vault_prompt_scope; the marker makes the second a no-op.
PROMPT_SCOPE_MARKER = "# assistant-stack: vault prompt slots"
PROMPT_SCOPE_EDITS = [
    ("    def code_prompt(site, hint):\n",
     f"    {PROMPT_SCOPE_MARKER}\n"
     "    try:\n"
     "        from tools.vault_prompt_slot import install as _stack_install_slots, reset as _stack_reset_slots\n"
     "    except Exception:  # health: allow BLE001 -- stack vault actions then report prompt_unavailable\n"
     "        logger.debug(\"vault prompt slots unavailable\", exc_info=True)\n"
     "        _stack_install_slots = _stack_reset_slots = None\n"
     "\n"
     "    def code_prompt(site, hint):\n"),
    ("    unlock.set_code_prompt_callback(code_prompt)\n",
     "    _stack_slot_tokens = _stack_install_slots(ask) if _stack_install_slots else []\n"
     "    unlock.set_code_prompt_callback(code_prompt)\n"),
    ("        unlock.set_code_prompt_callback(previous[2])\n",
     "        if _stack_reset_slots is not None:\n"
     "            _stack_reset_slots(_stack_slot_tokens)\n"
     "        unlock.set_code_prompt_callback(previous[2])\n"),
]

# The same prompts for a turn the dashboard socket runs without a session authority
# (tui_gateway/prompt_turn.py -> agent_callbacks._wire_callbacks): Boundary's chats, which
# vault_prompt_scope above never sees. _wire_callbacks sets upstream's vault callbacks
# per thread at the start of each turn and never clears them; the slots follow it.
SIDECAR_MARKER = "# assistant-stack: vault prompt slots (sidecar)"
_SIDECAR_INSTALL = (
    f"    {SIDECAR_MARKER}\n"
    "    try:\n"
    "        from tools.vault_prompt_slot import install as _stack_install_slots\n"
    "        _stack_install_slots(lambda method, params, timeout: _ask(method, sid, params, timeout=timeout),\n"
    "                             lambda method, params: _emit(method, sid, {\"session_id\": sid, **params}))\n"
    "    except Exception:  # health: allow BLE001 -- stack vault actions then report prompt_unavailable\n"
    "        import logging as _stack_logging\n"
    "        _stack_logging.getLogger(__name__).warning(\"vault prompt slots unavailable\", exc_info=True)\n"
)
# v0.23.6 sends the code prompt through server_requests.send and _vault_answer.
_SIDECAR_ANCHORS = (
    "    set_code_prompt_callback(lambda site, hint: _ask(\n"
    "        \"vault.code\", sid, {\"site\": site, \"hint\": hint}, timeout=180))\n",
    "    set_code_prompt_callback(lambda site, hint: _vault_answer(server_requests.send(\n"
    "        \"vault.code\", sid, {\"site\": site, \"hint\": hint}, timeout=180)))\n",
)


def sidecar_edits() -> list:
    """The edits for agent_callbacks.py. Built on call: this module is also installed into Hermes's
    tools package, where overlay_patch does not exist."""
    from overlay_patch import one_of

    return [one_of(*((anchor, anchor + _SIDECAR_INSTALL) for anchor in _SIDECAR_ANCHORS))]
