# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""Installs patches into a game's real install folder. On iOS, Shiori layers a `patch/`
folder over the untouched Steam files; Proton runs games straight from
steamapps/common/<installdir>, so here the patch is written in place and every Steam file
it replaces is moved aside first. Each game keeps, next to its library:

    <library>/steamapps/shiori-patches/<appid>/record.json   which patches wrote which files
    <library>/steamapps/shiori-patches/<appid>/originals/    the Steam files they replaced

so Remove puts the game back as Steam delivered it. Windows installers (.exe) run in the
game's Proton prefix; their changes are found by comparing the folder before and after.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import archive, download, patchlist, steam


class InstallError(Exception):
    pass


Phase = Callable[[dict], None]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# MARK: Paths

def work_root(game: steam.InstalledGame) -> Path:
    return game.steamapps / "shiori-patches"


def game_root(game: steam.InstalledGame) -> Path:
    return work_root(game) / str(game.appid)


def originals_folder(game: steam.InstalledGame) -> Path:
    return game_root(game) / "originals"


def record_file(game: steam.InstalledGame) -> Path:
    return game_root(game) / "record.json"


def _stamp(path: Path) -> list[int] | None:
    try:
        st = path.stat()
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


def resolve_ci(root: Path, relative: str) -> Path:
    """`relative` under `root`, matching existing names whatever their case: Windows games
    don't care about case, ext4 and the microSD's filesystem do."""
    current = root
    for part in [p for p in relative.replace("\\", "/").split("/") if p not in ("", ".")]:
        if part == "..":
            raise InstallError(f"{relative} points outside the game's folder.")
        candidate = current / part
        try:
            entries = os.listdir(current)
        except OSError:
            entries = []
        # The exact name first; then one differing only in case. (Listing rather than
        # exists(): a case-insensitive filesystem would say "data" exists and keep that spelling.)
        if part not in entries:
            lowered = part.lower()
            match = next((e for e in entries if e.lower() == lowered), None)
            if match:
                candidate = current / match
        current = candidate
    return current


# MARK: Records

@dataclass
class Record:
    patches: list[dict] = field(default_factory=list)

    @classmethod
    def load(cls, game: steam.InstalledGame) -> "Record":
        try:
            data = json.loads(record_file(game).read_text())
            return cls(patches=data.get("patches", []))
        except (OSError, ValueError):
            return cls()

    def save(self, game: steam.InstalledGame) -> None:
        file = record_file(game)
        if not self.patches:
            file.unlink(missing_ok=True)
            return
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"appid": game.appid, "patches": self.patches}, indent=2, sort_keys=True))
        os.replace(tmp, file)

    def find(self, patch_id: str) -> dict | None:
        return next((p for p in self.patches if p["id"] == patch_id), None)


def health(game: steam.InstalledGame, entry: dict) -> dict:
    """Whether Steam has since replaced the patch's files (an update, or Verify Files)."""
    changed = [rel for rel, stamp in (entry.get("stamps") or {}).items()
               if _stamp(game.install_path / rel) != stamp]
    return {
        "updatedSince": bool(entry.get("buildid")) and entry.get("buildid") != game.buildid,
        "replacedFiles": len(changed),
    }


def installed(game: steam.InstalledGame) -> list[dict]:
    out = []
    for entry in Record.load(game).patches:
        out.append({
            "id": entry["id"], "name": entry.get("name"), "version": entry.get("version"),
            "fingerprint": entry.get("fingerprint"), "installedAt": entry.get("installedAt"),
            "method": entry.get("method", "files"), "files": len(entry.get("files", [])),
            "changedByInstaller": len(entry.get("changed", [])),
            **health(game, entry),
        })
    return out


# MARK: Placing files

def _content_root(folder: Path, install: Path) -> Path:
    """Steps into a lone wrapper folder (MyPatch-v2/), but not into Ren'Py's `game` or a
    folder the game itself has (a patch holding only Data/scenario.xp3 means Data/)."""
    root = folder
    while True:
        items = [p for p in root.iterdir() if not p.name.startswith(".") and p.name != "__MACOSX"]
        if (len(items) != 1 or not items[0].is_dir() or items[0].name.lower() == "game"
                or _has_child(install, items[0].name.lower())):
            return root
        root = items[0]


def _has_child(folder: Path, name: str) -> bool:
    try:
        return any(e.lower() == name for e in os.listdir(folder))
    except OSError:
        return False


class _Transaction:
    """Undoes a half-finished install."""

    def __init__(self):
        self.undo: list[Callable[[], None]] = []

    def rollback(self):
        for step in reversed(self.undo):
            try:
                step()
            except OSError:
                pass


def place(staging: Path, game: steam.InstalledGame, record: Record, patch_id: str,
          into: str | None = None, strip: str | None = None) -> tuple[list[str], list[str], list[str]]:
    """Moves an unpacked patch from `staging` into the install folder, as Shiori's Import
    Patch places one (`into`: "root" or Ren'Py's "game"; `strip`: a wrapper folder to step
    into). Returns (files written, Steam files moved to originals, folders created)."""
    root = _content_root(staging, game.install_path)
    if strip:
        inner = next((p for p in root.iterdir() if p.name.lower() == strip.lower()), None)
        if inner:
            root = inner
    install = game.install_path
    has_game = _has_child(root, "game")
    base_has_game = _has_child(install, "game")
    if into == "game":
        into_game = not has_game
    elif into == "root":
        into_game = False
    else:
        into_game = not (has_game or not base_has_game)
    prefix = "game/" if into_game else ""

    owners = {rel: p for p in record.patches for rel in p.get("files", [])}
    originals = originals_folder(game)
    written: list[str] = []
    moved_originals: list[str] = []
    created_dirs: list[str] = []
    tx = _Transaction()
    try:
        for source in sorted(root.rglob("*")):
            if source.is_symlink() or not source.is_file():
                continue
            parts = source.relative_to(root).parts
            if any(p.startswith(".") or p == "__MACOSX" for p in parts):
                continue
            target = resolve_ci(install, prefix + "/".join(parts))
            rel = str(target.relative_to(install))
            # Folders the patch adds, so Remove can take them out again.
            missing = []
            parent = target.parent
            while parent != install and not parent.exists():
                missing.append(parent)
                parent = parent.parent
            for folder in reversed(missing):
                folder.mkdir()
                created_dirs.append(str(folder.relative_to(install)))
                tx.undo.append(lambda f=folder: f.rmdir())
            if target.exists():
                owner = owners.get(rel)
                if owner is not None and owner["id"] != patch_id:
                    # An earlier patch's file: this one owns it now, Steam's original with it.
                    owner["files"].remove(rel)
                    owner.get("stamps", {}).pop(rel, None)
                    if rel in owner.get("originals", []):
                        owner["originals"].remove(rel)
                        moved_originals.append(rel)
                elif owner is None and not (originals / rel).exists():
                    backup = originals / rel
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(target), str(backup))
                    moved_originals.append(rel)
                    tx.undo.append(lambda t=target, b=backup: shutil.move(str(b), str(t)))
                elif owner is not None and owner["id"] == patch_id and rel in owner.get("originals", []):
                    moved_originals.append(rel)  # Reinstalling: keep the original it already saved.
                if target.exists():
                    target.unlink()
            shutil.move(str(source), str(target))
            written.append(rel)
            tx.undo.append(lambda t=target: t.unlink(missing_ok=True))
    except Exception:
        tx.rollback()
        raise
    return written, moved_originals, created_dirs


# MARK: Windows installers

def installer_type(path: Path) -> str:
    """inno, nsis or other, from the markers each setup builder leaves in the .exe."""
    markers = {b"Inno Setup Setup Data": "inno", b"NullsoftInst": "nsis"}
    tail = b""
    with open(path, "rb") as f:
        while chunk := f.read(8 << 20):
            data = tail + chunk
            for marker, kind in markers.items():
                if marker in data:
                    return kind
            tail = data[-32:]
    return "other"


def choose_exe(paths: list[Path]) -> Path:
    def score(p: Path):
        name = p.name.lower()
        return (any(w in name for w in ("setup", "install", "patch")), -("uninst" in name), p.stat().st_size)
    return max(paths, key=score)


def _snapshot(folder: Path) -> dict[str, list[int]]:
    out = {}
    for dirpath, _, files in os.walk(folder):
        for name in files:
            path = Path(dirpath, name)
            stamp = _stamp(path)
            if stamp:
                out[str(path.relative_to(folder))] = stamp
    return out


def run_installer(exe: Path, game: steam.InstalledGame, private_prefix: Path, cancel: threading.Event,
                  root: Path | None = None) -> tuple[str, int]:
    """Runs a Windows patch installer with the game's Proton. Inno Setup and NSIS installers
    run silently into the game's folder; others open their own window. Returns (kind, exit code)."""
    root = root or steam.steam_root()
    proton = steam.proton_for(game, root)
    if not proton:
        raise InstallError("No Proton is installed. Install one from Steam (or run the game once), then try again.")
    # The game's own prefix when it has one (the installer may write to the registry or
    # AppData the game reads); a separate one for native Linux games.
    compat = game.compatdata if game.compatdata.is_dir() else private_prefix
    compat.mkdir(parents=True, exist_ok=True)
    kind = installer_type(exe)
    target = steam.windows_path(game.install_path)
    if kind == "inno":
        args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", f"/DIR={target}"]
    elif kind == "nsis":
        args = ["/S", f"/D={target}"]  # /D= must come last, unquoted.
    else:
        args = []
    env = dict(os.environ)
    env.update({
        "STEAM_COMPAT_DATA_PATH": str(compat),
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(root),
        "STEAM_COMPAT_APP_ID": str(game.appid),
        "SteamAppId": str(game.appid),
        "SteamGameId": str(game.appid),
        "WINEDEBUG": "-all",
    })
    env.setdefault("DISPLAY", ":0")
    process = subprocess.Popen([str(proton / "proton"), "run", str(exe), *args], cwd=str(exe.parent), env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    while process.poll() is None:
        if cancel.is_set():
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)
            raise download.Cancelled()
        time.sleep(0.5)
    return kind, process.returncode


# MARK: The whole job

def _record_entry(patch: dict, game: steam.InstalledGame, method: str, files: list[str], originals: list[str],
                  dirs: list[str], changed: list[str] | None = None, version: str | None = None) -> dict:
    return {
        "id": patch["id"], "name": patch.get("name"), "version": version or patch.get("version"),
        "fingerprint": patchlist.fingerprint(patch), "installedAt": _now(), "method": method,
        "buildid": game.buildid, "branch": game.branch,
        "files": sorted(files), "originals": sorted(originals), "dirs": dirs, "changed": sorted(changed or []),
        "stamps": {rel: _stamp(game.install_path / rel) for rel in files},
    }


def install(patch: dict, game: steam.InstalledGame, phase: Phase, cancel: threading.Event,
            bundled_bin: Path | None, private_prefix: Path, local_files: list[Path] | None = None) -> dict:
    """Downloads (or takes `local_files`), checks and installs one listed patch."""
    work = work_root(game)
    downloads = work / ".downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    files = patch.get("files") or []
    got: list[tuple[Path, str]] = []

    if local_files:
        got = [(p, p.name) for p in local_files]
    else:
        for n, file in enumerate(files):
            partial = downloads / f"{game.appid}-{patch['id']}-{n}.part"
            result = _download_file(file, partial, phase, n + 1, len(files), cancel)
            phase({"phase": "checking"})
            if file.get("sha256") and file["sha256"] != result.sha256:
                partial.unlink(missing_ok=True)
                raise InstallError(f"{result.name} didn't match the patch list's checksum, so it wasn't installed.")
            got.append((result.file, download.safe_file_name(file.get("name")) or result.name))

    staging = work / f".staging-{uuid.uuid4().hex}"
    unpacked = staging / "unpacked"
    parts = staging / "parts"
    try:
        parts.mkdir(parents=True)
        unpacked.mkdir()
        named: list[Path] = []
        for path, name in got:
            target = parts / (download.safe_file_name(name) or path.name)
            (shutil.copy2 if local_files else shutil.move)(str(path), str(target))
            named.append(target)

        phase({"phase": "installing", "fraction": 0})
        exes: list[Path] = []
        firsts = [p for p in named if not archive.is_later_part(p.name)]
        for i, path in enumerate(firsts):
            if archive.is_archive(path.name):
                archive.extract(path, unpacked, path.name, bundled_bin,
                                lambda f, i=i: phase({"phase": "installing", "fraction": (i + f) / len(firsts) * 0.5}))
            elif path.suffix.lower() == ".exe":
                exes.append(path)
            else:
                # A loose file (an .rpa, an .xp3): into Ren'Py's game/ when the game has one.
                into = unpacked / "game" if _has_child(game.install_path, "game") else unpacked
                into.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), str(into / path.name))

        unpacked_files = [p for p in unpacked.rglob("*") if p.is_file()]
        unpacked_exes = [p for p in unpacked_files if p.suffix.lower() == ".exe"]
        if not exes and unpacked_exes and len(unpacked_exes) * 2 >= len(unpacked_files):
            exes = unpacked_exes

        record = Record.load(game)
        if exes:
            exe = choose_exe(exes)
            phase({"phase": "running", "installer": exe.name})
            before = _snapshot(game.install_path)
            kind, code = run_installer(exe, game, private_prefix, cancel)
            after = _snapshot(game.install_path)
            added = [rel for rel in after if rel not in before]
            changed = [rel for rel, stamp in after.items() if rel in before and before[rel] != stamp]
            if not added and not changed:
                raise InstallError(f"{exe.name} finished (code {code}) without changing the game's files."
                                   + ("" if kind != "other" else " It may have asked for a folder: choose "
                                      + steam.windows_path(game.install_path) + "."))
            entry = _record_entry(patch, game, "installer", added, [], [], changed)
            entry["stamps"].update({rel: after[rel] for rel in changed})
            entry["installerKind"] = kind
        else:
            rules = patch.get("install") or {}
            written, originals, dirs = place(unpacked, game, record, patch["id"], rules.get("into"), rules.get("strip"))
            previous = record.find(patch["id"])
            if previous:  # Reinstalling: files it wrote before and doesn't now still come out with it.
                leftover = [rel for rel in previous.get("files", []) if rel not in written]
                originals = sorted(set(originals) | set(previous.get("originals", [])))
                dirs = previous.get("dirs", []) + [d for d in dirs if d not in previous.get("dirs", [])]
                written = written + leftover
            entry = _record_entry(patch, game, "files", written, originals, dirs)

        record.patches = [p for p in record.patches if p["id"] != patch["id"]]
        record.patches.append(entry)
        record.save(game)
        phase({"phase": "installing", "fraction": 1})
        return entry
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _download_file(file: dict, partial: Path, phase: Phase, part: int, parts: int,
                   cancel: threading.Event) -> download.Result:
    """The link, then each mirror in the list's order, whatever the list says of the link."""
    last: Exception = download.DownloadError("This patch can't be downloaded here.")
    for host, url in patchlist.download_sources(file):
        def progress(written, total, host=host):
            phase({"phase": "downloading", "written": written, "total": total or file.get("size") or 0,
                   "part": part, "parts": parts, "host": host})
        try:
            return download.Downloader(partial, progress, cancel).download(host, url)
        except download.Cancelled:
            raise
        except (download.DownloadError, archive.ArchiveError, OSError, RuntimeError) as error:
            last = error
            partial.unlink(missing_ok=True)  # A mirror is a different file; don't resume into it.
    raise last


def remove(patch_id: str, game: steam.InstalledGame) -> dict:
    """Takes a patch's files out and puts back the Steam files it replaced. Files Steam has
    since replaced itself are left alone. Returns {"needsVerify": bool}: an installer's
    changes to Steam's files can only be undone by Steam's Verify Files."""
    record = Record.load(game)
    entry = record.find(patch_id)
    if not entry:
        return {"needsVerify": False}
    install = game.install_path
    originals = originals_folder(game)
    stamps = entry.get("stamps") or {}
    for rel in entry.get("files", []):
        target = install / rel
        ours = _stamp(target) == stamps.get(rel) if rel in stamps else target.exists()
        backup = originals / rel
        if ours:
            target.unlink(missing_ok=True)
            if rel in entry.get("originals", []) and backup.exists():
                shutil.move(str(backup), str(target))
        else:
            backup.unlink(missing_ok=True)  # Steam already put its own file back.
    for rel in sorted(entry.get("dirs", []), key=lambda d: d.count("/"), reverse=True):
        try:
            (install / rel).rmdir()
        except OSError:
            pass
    _prune(originals)
    record.patches = [p for p in record.patches if p["id"] != patch_id]
    record.save(game)
    if not record.patches and game_root(game).is_dir() and not any(originals.rglob("*")):
        shutil.rmtree(game_root(game), ignore_errors=True)
    return {"needsVerify": bool(entry.get("changed"))}


def _prune(folder: Path) -> None:
    if not folder.is_dir():
        return
    for dirpath, _, _ in sorted(os.walk(folder), key=lambda t: t[0].count("/"), reverse=True):
        try:
            if dirpath != str(folder):
                os.rmdir(dirpath)
        except OSError:
            pass


def clean_downloads(game: steam.InstalledGame, patch_id: str) -> None:
    for path in (work_root(game) / ".downloads").glob(f"{game.appid}-{glob.escape(patch_id)}-*.part"):
        path.unlink(missing_ok=True)


def forget_uninstalled(root: Path | None = None, busy: set[int] | frozenset = frozenset()) -> list[int]:
    """Deletes the records and saved originals of games Steam has uninstalled (their app
    manifest is gone), so a reinstall starts clean. A game Steam moved to another library
    takes its record along. Libraries that aren't mounted (a microSD card taken out) aren't
    listed, so their games' backups, which live on the card, are left alone. Returns the
    app IDs whose patches were forgotten."""
    root = root or steam.steam_root()
    forgotten: list[int] = []
    installed = steam.installed_games(root)
    for library in steam.libraries(root):
        work = library / "steamapps" / "shiori-patches"
        if not work.is_dir():
            continue
        for folder in work.iterdir():
            if not folder.is_dir() or not folder.name.isdigit():
                continue
            appid = int(folder.name)
            if appid in busy or (library / "steamapps" / f"appmanifest_{appid}.acf").is_file():
                continue
            moved_to = installed.get(appid)
            if moved_to and moved_to.library.resolve() != library.resolve() and not game_root(moved_to).exists():
                game_root(moved_to).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(folder), str(game_root(moved_to)))
                continue
            shutil.rmtree(folder, ignore_errors=True)
            for part in (work / ".downloads").glob(f"{appid}-*.part"):
                part.unlink(missing_ok=True)
            forgotten.append(appid)
    return forgotten
