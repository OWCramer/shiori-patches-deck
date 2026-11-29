# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""Shiori Patches for Steam Deck: the Decky backend. Reads the Shiori patch list, matches it
against the games installed on the Deck, and downloads and installs patches on request.
Progress goes to the frontend as `progress` events (appid, state)."""

import asyncio
import os
import platform
import shutil
import threading
import time
from pathlib import Path

import decky  # type: ignore

from shiori_patches import aes, installer, patchlist, steam
from shiori_patches.download import Cancelled

DATA = Path(decky.DECKY_PLUGIN_RUNTIME_DIR)
BUNDLED_BIN = Path(decky.DECKY_PLUGIN_DIR) / "bin"
# Decky's "Install from URL" unpacks the zip without file modes, and the plugin's folder
# belongs to root, so the bundled 7zz runs from a copy in the plugin's data folder.
BIN = DATA / "bin"


def prepare_bin() -> None:
    """Copies the bundled 7zz for this machine (bin/x86_64 or bin/aarch64) where it can run."""
    source = BUNDLED_BIN / platform.machine() / "7zz"
    if not source.is_file():
        return
    BIN.mkdir(parents=True, exist_ok=True)
    target = BIN / "7zz"
    if not target.is_file() or target.stat().st_size != source.stat().st_size:
        shutil.copyfile(source, target)
    target.chmod(0o755)


class Job:
    def __init__(self, appid: int, patch: dict):
        self.appid = appid
        self.patch = patch
        self.cancel = threading.Event()
        self.state: dict = {"phase": "downloading", "written": 0, "total": patchlist.total_size(patch) or 0,
                            "part": 1, "parts": len(patch.get("files") or [])}
        self.task: asyncio.Task | None = None
        self._last_emit = 0.0

    def json(self) -> dict:
        return {"patchId": self.patch["id"], "name": self.patch.get("name"), **self.state}


class Plugin:
    list: patchlist.PatchList
    jobs: dict
    loop: asyncio.AbstractEventLoop

    async def _main(self):
        self.loop = asyncio.get_running_loop()
        self.list = patchlist.PatchList(DATA / "patch-list")
        self.jobs = {}
        try:
            prepare_bin()
        except OSError:
            decky.logger.exception("Couldn't set up the bundled 7zz")
        decky.logger.info("Shiori Patches started on %s; libcrypto %s, 7zz %s", platform.machine(),
                          "found" if aes.available() else "missing", "bundled" if (BIN / "7zz").is_file() else "missing")
        await asyncio.to_thread(self.list.index)
        await self._forget_uninstalled()

    async def _unload(self):
        for job in list(self.jobs.values()):
            job.cancel.set()

    async def _uninstall(self):
        pass

    # MARK: Reading

    async def list_games(self, force: bool = False) -> dict:
        """Installed games, each with how many patches the list has for it."""
        index = await asyncio.to_thread(self.list.index, force)
        await self._forget_uninstalled()
        games = await asyncio.to_thread(steam.installed_games)
        out = []
        for appid, game in games.items():
            entry = index.get(appid)
            records = await asyncio.to_thread(installer.Record.load, game)
            if not entry and not records.patches:
                continue
            out.append({**game.to_json(), "patches": (entry or {}).get("patches", 0),
                        "listTitle": (entry or {}).get("title"), "installed": len(records.patches)})
        out.sort(key=lambda g: g["name"].lower())
        return {"games": out, "listedGames": len(index)}

    async def summary(self, appid: int) -> dict:
        """What the library's game page row shows: the list's count (from the cached index;
        no download unless it's stale), how many are installed, and any install under way."""
        index = await asyncio.to_thread(self.list.index)
        game = await asyncio.to_thread(steam.find_game, appid)
        records = await asyncio.to_thread(installer.Record.load, game) if game else installer.Record()
        job = self.jobs.get(appid)
        return {"patches": (index.get(appid) or {}).get("patches", 0), "installed": len(records.patches),
                "installedGame": game is not None, "job": job.json() if job else None}

    async def game(self, appid: int, force: bool = False) -> dict:
        game = await asyncio.to_thread(steam.find_game, appid)
        listed = await asyncio.to_thread(self.list.game, appid, force)
        patches = []
        for patch in (listed or {}).get("patches", []):
            files = [{**f, "host": patchlist.link_host(f.get("host", ""), f.get("url", ""))} for f in patch.get("files") or []]
            patches.append({**patch, "files": files, "downloadable": patchlist.is_downloadable(patch),
                            "fingerprint": patchlist.fingerprint(patch), "totalSize": patchlist.total_size(patch)})
        job = self.jobs.get(appid)
        return {
            "appid": appid,
            "title": (listed or {}).get("title"),
            "game": game.to_json() if game else None,
            "patches": patches,
            "installed": await asyncio.to_thread(installer.installed, game) if game else [],
            "job": job.json() if job else None,
            "repository": patchlist.REPOSITORY,
        }

    # MARK: Installing

    async def install(self, appid: int, patch_id: str, local_path: str | None = None) -> dict:
        if appid in self.jobs:
            return {"ok": False, "error": "A patch is already installing for this game."}
        game = await asyncio.to_thread(steam.find_game, appid)
        if not game:
            return {"ok": False, "error": "The game isn't installed."}
        if not game.fully_installed:
            return {"ok": False, "error": "Steam is still downloading or updating the game."}
        listed = await asyncio.to_thread(self.list.game, appid)
        patch = next((p for p in (listed or {}).get("patches", []) if p["id"] == patch_id), None)
        if not patch:
            return {"ok": False, "error": "The patch is no longer in the list."}
        local = [Path(local_path)] if local_path else None
        if local and not local[0].is_file():
            return {"ok": False, "error": "That file isn't there."}
        if not local and not patchlist.is_downloadable(patch):
            return {"ok": False, "error": "This patch can't be downloaded here."}

        job = Job(appid, patch)
        self.jobs[appid] = job
        job.task = asyncio.create_task(self._run(job, game, local))
        return {"ok": True}

    async def _run(self, job: Job, game: steam.InstalledGame, local):
        def phase(state: dict):
            job.state = state
            now = time.monotonic()
            # Downloads report every megabyte; the UI needs at most ten updates a second.
            if state.get("phase") != "downloading" or now - job._last_emit > 0.1:
                job._last_emit = now
                asyncio.run_coroutine_threadsafe(decky.emit("progress", job.appid, job.json()), self.loop)

        try:
            await asyncio.to_thread(installer.install, job.patch, game, phase, job.cancel, BIN,
                                    DATA / "prefixes" / str(game.appid), local)
            await decky.emit("progress", job.appid, {"patchId": job.patch["id"], "phase": "done"})
        except Cancelled:
            await decky.emit("progress", job.appid, {"patchId": job.patch["id"], "phase": "cancelled"})
        except Exception as error:  # noqa: BLE001 — every failure ends the job with its message.
            decky.logger.exception("Installing %s for %s failed", job.patch["id"], job.appid)
            await decky.emit("progress", job.appid, {"patchId": job.patch["id"], "phase": "failed", "error": str(error)})
        finally:
            self.jobs.pop(job.appid, None)

    async def _forget_uninstalled(self):
        try:
            forgotten = await asyncio.to_thread(installer.forget_uninstalled, None, frozenset(self.jobs))
            if forgotten:
                decky.logger.info("Forgot the patches of uninstalled games: %s", forgotten)
        except OSError:
            decky.logger.exception("Couldn't clear the patches of uninstalled games")

    async def cancel(self, appid: int) -> bool:
        job = self.jobs.get(appid)
        if job:
            job.cancel.set()
        return job is not None

    async def remove(self, appid: int, patch_id: str) -> dict:
        if appid in self.jobs:
            return {"ok": False, "error": "Wait for the current patch to finish."}
        game = await asyncio.to_thread(steam.find_game, appid)
        if not game:
            return {"ok": False, "error": "The game isn't installed."}
        try:
            result = await asyncio.to_thread(installer.remove, patch_id, game)
            await asyncio.to_thread(installer.clean_downloads, game, patch_id)
            return {"ok": True, **result}
        except OSError as error:
            return {"ok": False, "error": str(error)}

    async def downloads_folder(self) -> str:
        home = os.environ.get("DECKY_USER_HOME") or decky.DECKY_USER_HOME
        return str(Path(home, "Downloads"))
