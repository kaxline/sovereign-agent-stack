"""The page functions ``Session.fill`` runs on a target element, and its fill rule.

Kept apart from session.py, which needs the browser connection, so the host
tests can run these functions in node against the shared code-box cases in
scripts/lib/otp_box_cases.py.

The code-box rule is the broker's (``_TOTP_FUNCTION`` in
compose/bitwarden-broker/broker/cdp.py): a code is written one character per
box along a run of at least two visible, enabled one-character inputs,
adjacent among the inputs of one form, with no fewer boxes than the code has
characters; boxes past the code stay empty. A hidden box ends the run, and a
one-character box never takes a whole code. The broker takes the first run of
code boxes on the page; here the agent names the run's first box.
"""

from __future__ import annotations

# Returns what ``fill_mode`` needs to decide on a target; it is never passed the value.
# ``boxes`` counts the run of one-character inputs that starts at this element
# (same form, adjacent among that form's inputs); ``first`` is false when the
# input before it is itself a one-character input.
_RUN_HELPERS = r"""
  const skipped = ["hidden", "submit", "button", "reset", "file", "image", "checkbox", "radio"];
  const shown = (e) => {
    const style = getComputedStyle(e);
    return style.display !== "none" && style.visibility !== "hidden" && e.getClientRects().length > 0;
  };
  const isBox = (e) => e instanceof HTMLInputElement && e.maxLength === 1 && !skipped.includes(e.type)
    && !e.disabled && !e.readOnly && shown(e);
  const scope = (e) => Array.from((e.form || e.getRootNode()).querySelectorAll("input"))
    .filter((i) => i.form === e.form);
  const runFrom = (e) => {
    const all = scope(e);
    const at = all.indexOf(e);
    const run = [];
    for (let i = at; i >= 0 && i < all.length && isBox(all[i]); i++) run.push(all[i]);
    return { run, first: at <= 0 || !isBox(all[at - 1]) };
  };
"""

CLASSIFY_FUNCTION = "function () {" + _RUN_HELPERS + r"""
  const el = this;
  const out = { connected: el.isConnected === true, input: false, password: false, otp: false, boxes: 0,
                first: false };
  if (!(el instanceof HTMLInputElement)) return out;
  out.input = true;
  out.password = el.type === "password" && !el.disabled && !el.readOnly;
  const tokens = String(el.autocomplete || "").toLowerCase().split(/\s+/);
  out.otp = tokens.includes("one-time-code") && !skipped.includes(el.type) && !el.disabled && !el.readOnly
    && el.maxLength !== 1;
  if (isBox(el)) {
    const r = runFrom(el);
    out.boxes = r.run.length;
    out.first = r.first;
  }
  return out;
}"""

# Writes ``value`` (an argument, never part of this source) into this element,
# or one character per box along the run that starts here when ``mode`` is
# "boxes". The native setter is taken from this isolated world's prototype.
WRITE_FUNCTION = "function (value, mode) {" + _RUN_HELPERS + r"""
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  const put = (el, part) => {
    el.focus();
    setter.call(el, part);
    el.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "insertText" }));
    el.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
  };
  const chars = Array.from(value);
  if (mode === "boxes") {
    const run = runFrom(this).run;
    if (run.length < 2 || chars.length > run.length) return 0;
    chars.forEach((c, i) => put(run[i], c));
    return chars.length;
  }
  put(this, value);
  return 1;
}"""


def fill_mode(field: str, kind: dict, value: str) -> str | None:
    """How ``fill`` writes ``value`` into an element ``CLASSIFY_FUNCTION`` described, or None to refuse.

    "single" writes the whole value into the element; "boxes" writes one
    character per box from it. A one-character box never takes a whole code.
    """
    if field == "password" and kind.get("password"):
        return "single"
    if field == "totp" and kind.get("otp"):
        return "single"
    if field == "totp" and kind.get("first") and kind.get("boxes", 0) >= 2 and len(value) <= kind["boxes"]:
        return "boxes"
    return None
