# Loads main.py with a stand-in decky module against a made-up Steam home and installs a
# local patch through the Plugin API. Run: python3 tests/smoke_main.py
import asyncio, logging, os, sys, tempfile, types, zipfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(root / "py_modules"), str(root), str(root / "tests")]
home = Path(tempfile.mkdtemp())
os.environ["DECKY_USER_HOME"] = str(home)
events = []
async def emit(*args): events.append(args)
sys.modules["decky"] = types.SimpleNamespace(
    DECKY_PLUGIN_RUNTIME_DIR=str(home / "data"), DECKY_PLUGIN_DIR=str(root), DECKY_USER_HOME=str(home),
    logger=logging.getLogger("t"), emit=emit)

from test_backend import make_library  # noqa: E402
lib = home / ".local/share/Steam"
make_library(lib, appid=402180)  # Sakura Swim Club is in the real list.
import main  # noqa: E402

async def run():
    p = main.Plugin()
    await p._main()
    games = await p.list_games()
    print("games", [(g["appid"], g["patches"]) for g in games["games"]], "listed", games["listedGames"])
    detail = await p.game(402180)
    patch = detail["patches"][0]
    z = home / "p.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("Data/extra.txt", "hi")
    print(await p.install(402180, patch["id"], str(z)))
    while p.jobs:
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.05)
    print("events", [e[2]["phase"] for e in events])
    print("installed", [(i["id"], i["files"]) for i in (await p.game(402180))["installed"]])
    print(await p.remove(402180, patch["id"]))
    print("after", (await p.game(402180))["installed"])

asyncio.run(run())
