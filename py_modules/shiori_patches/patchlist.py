# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""The public patch list (github.com/OWCramer/shiori-patches), read as Shiori reads it:
index.json at most every six hours, a game's file when its page opens, both cached on disk."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from pathlib import Path

from . import net

REPOSITORY = "https://github.com/OWCramer/shiori-patches"
RAW = "https://raw.githubusercontent.com/OWCramer/shiori-patches/main/"
REFRESH_INTERVAL = 6 * 3600

# Hosts the plugin downloads from itself.
DOWNLOADABLE_HOSTS = {"direct", "gdrive", "mega", "wetransfer"}


class PatchList:
    def __init__(self, cache: Path):
        self.cache = cache
        self.cache.mkdir(parents=True, exist_ok=True)

    @property
    def index_file(self) -> Path:
        return self.cache / "index.json"

    def game_file(self, appid: int) -> Path:
        return self.cache / f"{appid}.json"

    @staticmethod
    def _fresh(path: Path) -> bool:
        try:
            return time.time() - path.stat().st_mtime < REFRESH_INTERVAL
        except OSError:
            return False

    def index(self, force: bool = False) -> dict[int, dict]:
        if force or not self._fresh(self.index_file):
            data = net.get_bytes(RAW + "index.json")
            if data:
                try:
                    json.loads(data)
                    _atomic_write(self.index_file, data)
                except ValueError:
                    pass
        try:
            games = json.loads(self.index_file.read_bytes()).get("games", {})
        except (OSError, ValueError):
            return {}
        return {int(k): v for k, v in games.items() if k.isdigit()}

    def game(self, appid: int, force: bool = False) -> dict | None:
        file = self.game_file(appid)
        index = self.index()
        if index and appid not in index:
            return None
        if force or not self._fresh(file):
            data = net.get_bytes(RAW + f"patches/{appid}.json")
            if data:
                try:
                    json.loads(data)
                    _atomic_write(file, data)
                except ValueError:
                    pass
        try:
            return json.loads(file.read_bytes())
        except (OSError, ValueError):
            return None


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# MARK: Links

def dropbox_file(url: str) -> str | None:
    """A Dropbox share link as the link that answers with the file (dl=1), or None."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.endswith("dropboxusercontent.com"):
        return url
    if not (host == "dropbox.com" or host.endswith(".dropbox.com")):
        return None
    if not (parts.path.startswith("/s/") or parts.path.startswith("/scl/fi/")):
        return None
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k not in ("dl", "raw")]
    query.append(("dl", "1"))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


FILE_EXTENSIONS = (".zip", ".7z", ".rar", ".exe", ".rpa", ".xp3", ".001")


def link_host(host: str, url: str) -> str:
    """The host a link downloads through. The list marks some file links as pages (VNDB's
    links mostly come in that way); those that are plainly files are downloaded instead of
    opened in the browser: Dropbox shares, MEGA and Google Drive files, WeTransfer
    transfers, and links straight to an archive."""
    if host != "page":
        return host
    parts = urllib.parse.urlsplit(url)
    domain = (parts.hostname or "").lower()
    if dropbox_file(url):
        return "direct"
    if re.search(r"mega\.(?:co\.)?nz/(?:file/[\w-]+#|#![\w-]+!)", url):
        return "mega"
    if domain == "drive.google.com" and re.search(r"/file/d/[\w-]+", parts.path):
        return "gdrive"
    if domain in ("wetransfer.com", "we.tl") or domain.endswith(".wetransfer.com"):
        return "wetransfer"
    if parts.path.lower().endswith(FILE_EXTENSIONS):
        return "direct"
    return host


def download_sources(file: dict) -> list[tuple[str, str]]:
    """Where the plugin can download a file, in order: its link, then its mirrors."""
    sources = [(file.get("host", ""), file.get("url", ""))]
    sources += [(m.get("host", ""), m.get("url", "")) for m in file.get("mirrors") or []]
    return [(link_host(h, u), u) for h, u in sources if link_host(h, u) in DOWNLOADABLE_HOSTS]


def is_downloadable(patch: dict) -> bool:
    """Every part downloads inside the plugin. Unlike Shiori, Windows installers are fine:
    they run in the game's Proton prefix."""
    files = patch.get("files") or []
    return bool(files) and all(download_sources(f) for f in files)


def fingerprint(patch: dict) -> str:
    return ",".join(f.get("sha256") or f.get("url", "") for f in patch.get("files") or [])


def total_size(patch: dict) -> int | None:
    sizes = [f.get("size") for f in patch.get("files") or []]
    return sum(sizes) if sizes and all(isinstance(s, int) for s in sizes) else None
