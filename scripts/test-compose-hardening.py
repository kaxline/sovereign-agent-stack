#!/usr/bin/env python3
"""Every service has the `hardened` block or a recorded reason for lacking it.

The block (compose/base.yml) is a read-only root, all capabilities dropped,
no-new-privileges and a /tmp tmpfs. A service without it must be listed in
scripts/lib/hardening_exceptions.py with a reason, so a new service has to
choose. The list must not hold a service that has the block or one that no
longer exists. Renders every profile; needs a .env that satisfies compose
interpolation, as CI writes. Prints no environment values.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import compose_config  # noqa: E402
from hardening_exceptions import EXCEPTIONS  # noqa: E402
from testkit import Checks  # noqa: E402

checks = Checks()


def hardened(service: dict) -> bool:
    return (
        service.get("read_only") is True
        and "ALL" in (service.get("cap_drop") or [])
        and "no-new-privileges:true" in (service.get("security_opt") or [])
    )


def main() -> None:
    services = compose_config.render("*").get("services") or {}
    if not services:
        checks.fail("the render has no services")
        checks.finish()
    for name, service in sorted(services.items()):
        has = hardened(service)
        if not has and name not in EXCEPTIONS:
            checks.fail(
                f"{name} lacks read_only, cap_drop ALL and no-new-privileges: extend "
                "hardened in compose/base.yml, or list it in scripts/lib/hardening_exceptions.py with a reason"
            )
        elif has and name in EXCEPTIONS:
            checks.fail(f"{name} is hardened but still listed in hardening_exceptions.py")
    for name, reason in sorted(EXCEPTIONS.items()):
        if name not in services:
            checks.fail(f"hardening_exceptions.py lists {name}, which no profile defines")
        elif not reason.strip():
            checks.fail(f"hardening_exceptions.py lists {name} without a reason")
    checks.finish()


if __name__ == "__main__":
    main()
