# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""Unpacks patch archives. Zip with the standard library (names in Shift-JIS, common in
Japanese patches, are read as such); 7z and RAR with a bundled 7zz when there is one, else
SteamOS's bsdtar (libarchive)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path
from typing import Callable

ARCHIVE_EXTENSIONS = {"zip", "7z", "rar"}

Progress = Callable[[float], None]


class ArchiveError(Exception):
    pass


def extension(name: str) -> str:
    lower = name.lower()
    # Split sets: name.7z.001, name.part1.rar, name.zip.001.
    for ext in ARCHIVE_EXTENSIONS:
        if f".{ext}." in lower and lower.rsplit(".", 1)[-1].isdigit():
            return ext
    return lower.rsplit(".", 1)[-1] if "." in lower else ""


def is_archive(name: str) -> bool:
    return extension(name) in ARCHIVE_EXTENSIONS


def is_later_part(name: str) -> bool:
    """Parts after the first of a split archive, which unpack along with the first."""
    import re

    lower = name.lower()
    match = re.search(r"\.part0*(\d+)\.rar$", lower) or re.search(r"\.(?:7z|zip|rar)\.0*(\d+)$", lower)
    if match:
        return int(match.group(1)) > 1
    return bool(re.search(r"\.r\d\d$", lower) or re.search(r"\.z\d\d$", lower))


def _inside(path: Path, folder: Path) -> bool:
    root = os.path.realpath(folder)
    return os.path.realpath(path).startswith(root.rstrip("/") + "/")


def _zip_name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & 0x800:
        return info.filename
    raw = info.filename.encode("cp437", errors="replace")
    for encoding in ("utf-8", "cp932"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def _extract_zip(source: Path, staging: Path, progress: Progress | None) -> list[str]:
    written: list[str] = []
    try:
        archive = zipfile.ZipFile(source)
    except zipfile.BadZipFile as error:
        raise ArchiveError(f"{source.name} isn't a zip file the plugin can read: {error}")
    with archive:
        infos = archive.infolist()
        total = sum(i.file_size for i in infos) or 1
        done = 0
        for info in infos:
            name = _zip_name(info).replace("\\", "/")
            if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                continue
            target = staging / name
            if name.startswith("/") or not _inside(target, staging):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
            except RuntimeError as error:  # Encrypted entries.
                raise ArchiveError(f"{source.name} is password-protected: {error}")
            written.append(name)
            done += info.file_size
            if progress:
                progress(done / total)
    return written


def _tools(bundled_bin: Path | None) -> list[list[str]]:
    """Every unpacker available, best first: the bundled 7zz, then the system's own (whose
    7z may be built without RAR, so the next one is tried when one can't open a file)."""
    found: list[list[str]] = []
    if bundled_bin and (bundled_bin / "7zz").is_file() and os.access(bundled_bin / "7zz", os.X_OK):
        found.append([str(bundled_bin / "7zz")])
    for name in ("7zz", "7z", "bsdtar"):
        path = shutil.which(name)
        if path and [path] not in found:
            found.append([path])
    return found


def _tool(bundled_bin: Path | None) -> list[str] | None:
    tools = _tools(bundled_bin)
    return tools[0] if tools else None


def _run_tool(tool: list[str], source: Path, staging: Path) -> subprocess.CompletedProcess:
    if os.path.basename(tool[0]) == "bsdtar":
        command = tool + ["-x", "-f", str(source), "-C", str(staging)]
    else:
        command = tool + ["x", "-y", "-bso0", "-bsp0", f"-o{staging}", str(source)]
    # No stdin: an encrypted archive fails instead of waiting for a password.
    return subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL)


def extract(source: Path, staging: Path, name: str, bundled_bin: Path | None = None,
            progress: Progress | None = None) -> list[str]:
    """Unpacks `source` (whose real name is `name`) into `staging`; returns the paths written,
    relative to it."""
    staging.mkdir(parents=True, exist_ok=True)
    ext = extension(name)
    if ext == "zip" and not name.lower().rsplit(".", 1)[-1].isdigit():
        return _extract_zip(source, staging, progress)
    tools = _tools(bundled_bin)
    if not tools:
        raise ArchiveError(f"Nothing on this device can unpack .{ext} files.")
    before = {p for p in staging.rglob("*")}
    errors = []
    for tool in tools:
        run = _run_tool(tool, source, staging)
        if run.returncode == 0:
            break
        lines = [l.strip() for l in (run.stderr + "\n" + run.stdout).splitlines() if l.strip()]
        detail = next((l for l in lines if "ERROR" in l.upper() or "password" in l.lower()), lines[-1] if lines else str(run.returncode))
        errors.append(f"{os.path.basename(tool[0])}: {detail}")
        if "password" in detail.lower():
            raise ArchiveError(f"{name} is password-protected.")
        for path in staging.rglob("*"):  # A failed attempt's partial output.
            if path not in before and path.is_file():
                path.unlink(missing_ok=True)
    else:
        raise ArchiveError(f"Couldn't unpack {name} ({'; '.join(errors)})")
    written = []
    for path in staging.rglob("*"):
        if path in before:
            continue
        if path.is_symlink() or not _inside(path, staging):
            path.unlink(missing_ok=True)
            continue
        if path.is_file():
            written.append(str(path.relative_to(staging)))
    if progress:
        progress(1.0)
    return written
