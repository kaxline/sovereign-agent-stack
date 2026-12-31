"""Prints the OPENCODE_CONFIG_CONTENT an existing OpenCode config needs.

    python3 opencode_providers.py opencode/opencode.local.json

Compose allows OpenCode only the "local" provider unless .env says otherwise.
Prints {"enabled_providers": [...]} with the config's own enabled_providers, or
without one every provider it defines or its models name. Disabled ones are left
out, and it prints nothing when that is "local" alone. upgrades/v0.3.27.sh
writes the result to .env.
"""

from __future__ import annotations

import json
import sys


def enabled_providers(cfg: dict) -> list[str]:
    own = cfg.get("enabled_providers")
    if own is not None:
        # The .env value replaces this list, so a wider one would allow
        # providers the user kept out.
        ids = set(own)
    else:
        ids = set(cfg.get("provider") or {})
        for key in ("model", "small_model"):
            provider, sep, _ = str(cfg.get(key) or "").partition("/")
            if sep:
                ids.add(provider)
    return sorted(ids - set(cfg.get("disabled_providers") or []))


def main() -> int:
    with open(sys.argv[1], encoding="utf-8") as f:
        ids = enabled_providers(json.load(f))
    if set(ids) - {"local"}:
        print(json.dumps({"enabled_providers": ids}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
