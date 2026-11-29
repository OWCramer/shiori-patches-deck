# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""The Deck's Steam libraries: which games are installed where, and the Proton each one uses."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import vdf


def steam_root(home: str | None = None) -> Path:
    home = home or os.environ.get("DECKY_USER_HOME") or os.path.expanduser("~")
    for candidate in (Path(home, ".local/share/Steam"), Path(home, ".steam/steam"), Path(home, ".steam/root")):
        if (candidate / "steamapps").is_dir():
            return candidate.resolve()
    return Path(home, ".local/share/Steam")


@dataclass
class InstalledGame:
    appid: int
    name: str
    library: Path
    installdir: str
    buildid: str
    branch: str | None
    fully_installed: bool
    extra: dict = field(default_factory=dict)

    @property
    def steamapps(self) -> Path:
        return self.library / "steamapps"

    @property
    def install_path(self) -> Path:
        return self.steamapps / "common" / self.installdir

    @property
    def compatdata(self) -> Path:
        return self.steamapps / "compatdata" / str(self.appid)

    def to_json(self) -> dict:
        return {
            "appid": self.appid,
            "name": self.name,
            "installPath": str(self.install_path),
            "library": str(self.library),
            "buildid": self.buildid,
            "branch": self.branch,
            "fullyInstalled": self.fully_installed,
            "hasPrefix": (self.compatdata / "pfx").is_dir(),
        }


def libraries(root: Path) -> list[Path]:
    found: list[Path] = []
    for file in (root / "steamapps" / "libraryfolders.vdf", root / "config" / "libraryfolders.vdf"):
        if not file.is_file():
            continue
        data = vdf.load(file).get_ci("libraryfolders") or vdf.KV()
        for entry in data.values():
            if isinstance(entry, vdf.KV) and entry.get_ci("path"):
                path = Path(entry.get_ci("path"))
                if (path / "steamapps").is_dir() and path.resolve() not in [p.resolve() for p in found]:
                    found.append(path)
        break
    if not found and (root / "steamapps").is_dir():
        found.append(root)
    return found


def _read_manifest(library: Path, file: Path) -> InstalledGame | None:
    try:
        state = vdf.load(file).get_ci("AppState")
    except OSError:
        return None
    if not isinstance(state, vdf.KV) or not state.get_ci("appid") or not state.get_ci("installdir"):
        return None
    # StateFlags 4 = fully installed; other bits mean updating, validating, and so on.
    try:
        flags = int(state.get_ci("StateFlags", "0"))
    except ValueError:
        flags = 0
    branch = state.path("MountedConfig", "BetaKey") or state.path("UserConfig", "BetaKey") or None
    return InstalledGame(
        appid=int(state.get_ci("appid")),
        name=state.get_ci("name") or state.get_ci("installdir"),
        library=library,
        installdir=state.get_ci("installdir"),
        buildid=state.get_ci("buildid", ""),
        branch=branch or None,
        fully_installed=flags == 4,
    )


def installed_games(root: Path | None = None) -> dict[int, InstalledGame]:
    root = root or steam_root()
    games: dict[int, InstalledGame] = {}
    for library in libraries(root):
        for file in sorted((library / "steamapps").glob("appmanifest_*.acf")):
            game = _read_manifest(library, file)
            if game and game.install_path.is_dir():
                games[game.appid] = game
    return games


def find_game(appid: int, root: Path | None = None) -> InstalledGame | None:
    root = root or steam_root()
    for library in libraries(root):
        file = library / "steamapps" / f"appmanifest_{appid}.acf"
        if file.is_file():
            game = _read_manifest(library, file)
            if game and game.install_path.is_dir():
                return game
    return None


# MARK: Proton

def _proton_from_config_info(game: InstalledGame) -> Path | None:
    """The Proton the game last ran with: compatdata/<appid>/config_info names its files."""
    info = game.compatdata / "config_info"
    try:
        lines = info.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines[1:]:
        match = re.match(r"(.+?)/(files|dist)/", line.strip())
        if match:
            folder = Path(match.group(1))
            if (folder / "proton").is_file():
                return folder
    return None


def _version_key(name: str):
    numbers = [int(n) for n in re.findall(r"\d+", name)]
    experimental = "experimental" in name.lower()
    return (1 if experimental else 0, numbers)


def proton_candidates(root: Path) -> list[Path]:
    """Every Proton on the Deck, newest first: Valve's in each library, then custom tools."""
    found: list[Path] = []
    for library in libraries(root):
        for folder in (library / "steamapps" / "common").glob("Proton*"):
            if (folder / "proton").is_file():
                found.append(folder)
    found.sort(key=lambda p: _version_key(p.name), reverse=True)
    custom: list[Path] = []
    for base in (root / "compatibilitytools.d", Path("/usr/share/steam/compatibilitytools.d")):
        if base.is_dir():
            for folder in base.iterdir():
                if (folder / "proton").is_file():
                    custom.append(folder)
    custom.sort(key=lambda p: _version_key(p.name), reverse=True)
    return found + custom


def proton_for(game: InstalledGame, root: Path | None = None) -> Path | None:
    root = root or steam_root()
    return _proton_from_config_info(game) or next(iter(proton_candidates(root)), None)


def windows_path(path: Path) -> str:
    """How a Linux path looks inside a Wine prefix (Z: is the root)."""
    return "Z:" + str(path).replace("/", "\\")
