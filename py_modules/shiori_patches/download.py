# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""Downloads one patch file from a plain link, Google Drive, MEGA or WeTransfer, with progress
and resume (a partial file is continued with a Range request). MEGA files are decrypted as
they arrive and checked against MEGA's MAC at the end. Every file's SHA-256 is computed on
the way. A port of Shiori's PatchDownloader; blocking, meant to run in a worker thread."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import random
import re
import threading
import urllib.error
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import aes, net, patchlist

CHUNK = 1 << 20


class DownloadError(Exception):
    pass


class Cancelled(Exception):
    pass


@dataclass
class Result:
    file: Path
    name: str
    size: int
    sha256: str


Progress = Callable[[int, int], None]


def safe_file_name(name: str | None) -> str | None:
    """A server's or the list's file name as a bare name, or None when nothing usable is left."""
    if not name:
        return None
    last = name.replace("\\", "/").split("/")[-1].replace("\0", "").strip()
    return None if last in ("", ".", "..") else last


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 22):
            digest.update(chunk)
    return digest.hexdigest()


def _name_from_disposition(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"filename\*=UTF-8''([^;]+)", value, re.I)
    if match:
        return safe_file_name(urllib.parse.unquote(match.group(1)))
    match = re.search(r'filename="?([^";]+)"?', value, re.I)
    return safe_file_name(match.group(1)) if match else None


class Downloader:
    def __init__(self, destination: Path, progress: Progress, cancel: threading.Event):
        self.destination = destination
        self.progress = progress
        self.cancel = cancel

    def download(self, host: str, url: str) -> Result:
        if host == "direct":
            link = patchlist.dropbox_file(url) or url
            return self._fetch(link, name=urllib.parse.urlsplit(link).path.rsplit("/", 1)[-1])
        if host == "gdrive":
            return self._drive(url)
        if host == "mega":
            return self._mega(url)
        if host == "wetransfer":
            return self._wetransfer(url)
        raise DownloadError("This link can't be downloaded here.")

    # MARK: Plain HTTP with resume

    def _fetch(self, url: str, name: str, transform_factory=None, size: int = 0) -> Result:
        self.destination.parent.mkdir(parents=True, exist_ok=True)
        existing = self.destination.stat().st_size if self.destination.exists() else 0
        headers = {"Range": f"bytes={existing}-"} if existing else {}
        try:
            response = net.request(url, headers=headers, timeout=60)
        except urllib.error.HTTPError as error:
            if error.code == 416:
                return self._result(name)
            if error.code in (404, 410):
                raise DownloadError(f"The file is no longer there (HTTP {error.code}).")
            raise DownloadError(f"The server returned an error ({error.code}).")
        except (urllib.error.URLError, OSError) as error:
            raise DownloadError(f"Couldn't connect: {error}")
        with response:
            if response.status == 200 and existing:
                existing = 0  # The server ignored the Range: start over.
            if "text/html" in (response.headers.get("Content-Type") or ""):
                raise DownloadError("The link opened a web page instead of the file.")
            length = int(response.headers.get("Content-Length") or 0)
            expected = size or (existing + length if length else 0)
            served = _name_from_disposition(response.headers.get("Content-Disposition"))
            transform = transform_factory(existing) if transform_factory else None
            written = existing
            with open(self.destination, "r+b" if existing else "wb") as out:
                out.seek(existing)
                out.truncate()
                while True:
                    if self.cancel.is_set():
                        raise Cancelled()
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    out.write(transform.update(chunk) if transform else chunk)
                    written += len(chunk)
                    self.progress(written, expected)
        if expected and written < expected:
            raise DownloadError("The download stopped before the end.")
        return self._result(served or name)

    def _result(self, name: str) -> Result:
        return Result(self.destination, safe_file_name(name) or "download", self.destination.stat().st_size, sha256_of(self.destination))

    # MARK: Google Drive

    @staticmethod
    def drive_file_id(url: str) -> str | None:
        match = re.search(r"/file/d/([\w-]+)", url)
        if match:
            return match.group(1)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        return (query.get("id") or [None])[0]

    def _drive(self, url: str) -> Result:
        file_id = self.drive_file_id(url)
        if not file_id:
            raise DownloadError("This link can't be downloaded here.")
        # confirm=t skips the "can't scan this file for viruses" page for large files.
        direct = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"
        try:
            return self._fetch(direct, name=file_id)
        except DownloadError as error:
            if "web page" not in str(error):
                raise
        page = (net.get_bytes(direct) or b"").decode("utf-8", "replace")
        action = re.search(r'<form[^>]+action="([^"]+)"', page)
        if not action:
            raise DownloadError("Google Drive didn't give the file (it may be private or over its quota).")
        fields = re.findall(r'name="([^"]+)" value="([^"]*)"', page)
        base = html.unescape(action.group(1))
        return self._fetch(base + ("&" if "?" in base else "?") + urllib.parse.urlencode(fields), name=file_id)

    # MARK: WeTransfer

    @staticmethod
    def _wetransfer_link(url: str) -> tuple[str, str] | None:
        resolved = url
        if (urllib.parse.urlsplit(url).hostname or "").lower() == "we.tl":
            try:
                with net.request(url, method="HEAD", timeout=30) as response:
                    resolved = response.geturl()
            except (urllib.error.URLError, OSError):
                return None
        match = re.search(r"/downloads/([0-9a-f]+)/(?:[0-9a-f]+/)?([0-9a-f]+)", resolved)
        return (match.group(1), match.group(2)) if match else None

    def _wetransfer(self, url: str) -> Result:
        link = self._wetransfer_link(url)
        if not link:
            raise DownloadError("This link can't be downloaded here.")
        status, reply = net.post_json(
            f"https://wetransfer.com/api/v4/transfers/{link[0]}/download",
            {"security_hash": link[1], "intent": "entire_transfer"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        direct = reply.get("direct_link") if isinstance(reply, dict) else None
        if status != 200 or not direct:
            raise DownloadError("The transfer has expired." if status == 404 else f"WeTransfer answered {status}.")
        return self._fetch(direct, name=urllib.parse.urlsplit(direct).path.rsplit("/", 1)[-1])

    # MARK: MEGA

    @staticmethod
    def mega_link(url: str) -> tuple[str, str] | None:
        match = re.search(r"mega\.(?:co\.)?nz/file/([\w-]+)#([\w-]+)", url) or re.search(r"mega\.(?:co\.)?nz/#!([\w-]+)!([\w-]+)", url)
        return (match.group(1), match.group(2)) if match else None

    @staticmethod
    def _b64url(text: str) -> bytes:
        text = text.replace("-", "+").replace("_", "/").replace(",", "")
        return base64.b64decode(text + "=" * (-len(text) % 4))

    @staticmethod
    def mega_keys(key_data: bytes) -> tuple[bytes, bytes, bytes]:
        """(AES key, CTR nonce, meta-MAC) from the 32-byte key in a MEGA link."""
        w = [int.from_bytes(key_data[i * 4:(i + 1) * 4], "big") for i in range(8)]
        words = lambda xs: b"".join(x.to_bytes(4, "big") for x in xs)  # noqa: E731
        return words([w[0] ^ w[4], w[1] ^ w[5], w[2] ^ w[6], w[3] ^ w[7]]), words(w[4:6]), words(w[6:8])

    def _mega(self, url: str) -> Result:
        link = self.mega_link(url)
        try:
            key_data = self._b64url(link[1]) if link else b""
        except ValueError:
            key_data = b""
        if len(key_data) != 32:
            raise DownloadError("This link can't be downloaded here.")
        key, nonce, meta_mac = self.mega_keys(key_data)
        status, reply = net.post_json(
            f"https://g.api.mega.co.nz/cs?id={random.randrange(1_000_000)}", [{"a": "g", "g": 1, "ssl": 2, "p": link[0]}]
        )
        code = reply[0] if isinstance(reply, list) and reply and isinstance(reply[0], int) else reply if isinstance(reply, int) else None
        if code is not None:
            if code in (-17, -18):
                raise DownloadError("MEGA's download limit for this network is used up; try again in a few hours.")
            raise DownloadError(f"The file is no longer there (MEGA error {code}).")
        info = reply[0] if isinstance(reply, list) and reply and isinstance(reply[0], dict) else None
        if not info or not info.get("g"):
            raise DownloadError("The file is no longer there (no download link).")
        size = int(info.get("s") or 0)
        name = link[0]
        try:
            plain = aes.cbc_decrypt(self._b64url(info["at"]), key).rstrip(b"\0").decode("utf-8")
            if plain.startswith("MEGA{"):
                name = safe_file_name(json.loads(plain[4:]).get("n")) or name
        except (KeyError, ValueError, RuntimeError):
            pass
        result = self._fetch(info["g"], name=name, transform_factory=lambda offset: aes.CTR(key, nonce, offset), size=size)
        if mega_mac(result.file, key, nonce) != meta_mac:
            os.remove(result.file)
            raise DownloadError("The file from MEGA didn't match its checksum; it was discarded.")
        return Result(result.file, name, result.size, result.sha256)


def mega_mac(path: Path, key: bytes, nonce: bytes) -> bytes:
    """MEGA's condensed MAC: a CBC-MAC per chunk (128 KB, 256 KB, ... up to 1 MB) seeded with
    the nonce twice, CBC-chained over the chunks, then folded to 8 bytes."""
    file_mac = b"\0" * 16
    chunk_size = 128 * 1024
    seed = nonce + nonce
    with open(path, "rb") as f:
        while chunk := f.read(chunk_size):
            if len(chunk) % 16:
                chunk += b"\0" * (16 - len(chunk) % 16)
            chunk_mac = aes.cbc_encrypt(chunk, key, seed)[-16:]
            file_mac = aes.cbc_encrypt(bytes(a ^ b for a, b in zip(file_mac, chunk_mac)), key)
            if chunk_size < 1024 * 1024:
                chunk_size += 128 * 1024
    w = [int.from_bytes(file_mac[i * 4:(i + 1) * 4], "big") for i in range(4)]
    return (w[0] ^ w[1]).to_bytes(4, "big") + (w[2] ^ w[3]).to_bytes(4, "big")
