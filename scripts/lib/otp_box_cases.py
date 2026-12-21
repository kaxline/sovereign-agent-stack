"""One-character code box cases shared by the broker and signer host tests.

The broker's ``_TOTP_FUNCTION`` (compose/bitwarden-broker/broker/cdp.py) and
the signer's ``fill_mode`` with ``WRITE_FUNCTION``
(compose/bitwarden-signin/signer/fields.py) apply one rule: a code goes one
character per box along a run of at least two visible one-character inputs,
adjacent among one form's inputs, with no fewer boxes than characters. The
broker takes the first such run on the page; the signer is asked to fill the
first visible box, as the agent would. Each case is a page of ``boxes``
one-character inputs labelled as code digits and nothing else:

- ``code``: the code written.
- ``forms``: the form name of each box, or None when all share one form.
- ``hidden``: indexes of boxes hidden with CSS.
- ``one_time_code_first``: the first box has autocomplete=one-time-code, which
  still does not let it take the whole code.
- ``want``: every box's value afterwards, or None when neither side writes a
  box (the broker reports no_field, the signer refuses the first box with
  not_a_secret_field).
"""

from __future__ import annotations

OTP_BOX_CASES: list[dict] = [
    {"name": "six boxes, six digits", "boxes": 6, "code": "123456", "want": list("123456")},
    {"name": "eight boxes, six digits", "boxes": 8, "code": "123456", "want": [*"123456", "", ""]},
    {"name": "six boxes, the first marked one-time-code", "boxes": 6, "code": "123456",
     "one_time_code_first": True, "want": list("123456")},
    {"name": "four boxes, six digits", "boxes": 4, "code": "123456", "want": None},
    {"name": "one box", "boxes": 1, "code": "123456", "want": None},
    {"name": "two boxes, two characters", "boxes": 2, "code": "12", "want": ["1", "2"]},
    {"name": "three and three in two forms", "boxes": 6, "code": "123456",
     "forms": ["a", "a", "a", "b", "b", "b"], "want": None},
    {"name": "eight boxes, six then two in two forms", "boxes": 8, "code": "123456",
     "forms": ["a"] * 6 + ["b"] * 2, "want": [*"123456", "", ""]},
    {"name": "hidden box in the middle", "boxes": 7, "code": "123456", "hidden": [3], "want": None},
    {"name": "hidden box first", "boxes": 7, "code": "123456", "hidden": [0], "want": ["", *"123456"]},
    {"name": "hidden box last", "boxes": 7, "code": "123456", "hidden": [6], "want": [*"123456", ""]},
]


def form_of(case: dict, i: int) -> str:
    """The form name of box ``i``: one form ``f`` unless the case splits them."""
    forms = case.get("forms")
    return forms[i] if forms else "f"


def first_visible(case: dict) -> int:
    hidden = set(case.get("hidden", ()))
    return next(i for i in range(case["boxes"]) if i not in hidden)
