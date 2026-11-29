# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""Steam's text KeyValues format (libraryfolders.vdf, appmanifest_*.acf, config.vdf)."""

from __future__ import annotations


class KV(dict):
    """A KeyValues block. Steam doesn't keep keys' case consistent ("BetaKey" vs "betakey"),
    so lookups through `get_ci` ignore it."""

    def get_ci(self, key: str, default=None):
        if key in self:
            return self[key]
        lowered = key.lower()
        for k, v in self.items():
            if k.lower() == lowered:
                return v
        return default

    def path(self, *keys, default=None):
        node = self
        for key in keys:
            if not isinstance(node, KV):
                return default
            node = node.get_ci(key)
            if node is None:
                return default
        return node


def _tokens(text: str):
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c == "/" and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif c in "{}":
            yield c
            i += 1
        elif c == '"':
            i += 1
            out = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    out.append({"n": "\n", "t": "\t", "\\": "\\", '"': '"'}.get(nxt, "\\" + nxt))
                    i += 2
                else:
                    out.append(text[i])
                    i += 1
            i += 1
            yield ("s", "".join(out))
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '{}"':
                j += 1
            yield ("s", text[i:j])
            i = j


def loads(text: str) -> KV:
    root = KV()
    stack = [root]
    key = None
    for tok in _tokens(text):
        if tok == "{":
            block = KV()
            stack[-1][key if key is not None else ""] = block
            stack.append(block)
            key = None
        elif tok == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        else:
            value = tok[1]
            if key is None:
                key = value
            else:
                stack[-1][key] = value
                key = None
    return root


def load(path) -> KV:
    with open(path, encoding="utf-8", errors="replace") as f:
        return loads(f.read())
