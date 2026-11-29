# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""HTTP with the standard library (Decky's Python has no requests or aiohttp for plugins)."""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.request

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"

_context: ssl.SSLContext | None = None


def context() -> ssl.SSLContext:
    """Decky's bundled Python may not find the system's certificates on its own."""
    global _context
    if _context is None:
        cafile = None
        try:
            import certifi  # type: ignore

            cafile = certifi.where()
        except ImportError:
            for candidate in ("/etc/ssl/certs/ca-certificates.crt", "/etc/ca-certificates/extracted/tls-ca-bundle.pem"):
                if os.path.isfile(candidate):
                    cafile = candidate
                    break
        _context = ssl.create_default_context(cafile=cafile)
    return _context


def request(url: str, *, method: str = "GET", headers: dict | None = None, body: bytes | None = None, timeout: float = 60):
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("User-Agent", USER_AGENT)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    return urllib.request.urlopen(req, timeout=timeout, context=context())


def get_bytes(url: str, timeout: float = 20) -> bytes | None:
    try:
        with request(url, headers={"Cache-Control": "no-cache"}, timeout=timeout) as response:
            if response.status != 200:
                return None
            return response.read()
    except (urllib.error.URLError, OSError, ValueError):
        return None


def post_json(url: str, payload, headers: dict | None = None, timeout: float = 30):
    """(status, decoded JSON or None)."""
    body = json.dumps(payload).encode()
    all_headers = {"Content-Type": "application/json", **(headers or {})}
    try:
        with request(url, method="POST", headers=all_headers, body=body, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"null")
        except ValueError:
            return error.code, None
    except (urllib.error.URLError, OSError, ValueError):
        return 0, None
