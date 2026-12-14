"""Origin normalization cases shared by the broker and signer host tests.

The broker's ``origins.normalize_origin`` must return each expected value, and
the signer's copy in ``signer/cookies.py`` must equal the broker's on every
input. Keys are inputs; values are the expected origins (None for a refusal).
"""

from __future__ import annotations

ORIGIN_CASES: dict = {
    "https://Example.COM:443/path?q=1": "https://example.com",
    "http://example.com:80": "http://example.com",
    "https://example.com:8443/": "https://example.com:8443",
    "  https://example.com  ": "https://example.com",
    "androidapp://com.example.app": "androidapp://com.example.app",
    "example.com": None,
    "": None,
    "https://": None,
    "https://example.com:99999": None,
    "https://[::1": None,
    "https://[::1]:8080/": "https://[::1]:8080",
    "https://[::1]:443/": "https://[::1]",
    "https://[FD00:0DB8:0:0::1]/": "https://[fd00:db8::1]",
    "http://[::ffff:1.2.3.4]:81": "http://[::ffff:102:304]:81",
    "http://[1:0:0:2:0:0:0:3]/": "http://[1:0:0:2::3]",
    None: None,
}
