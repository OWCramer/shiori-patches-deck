# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""Backend tests against a made-up Steam library. Run: python3 -m unittest discover tests"""

import hashlib
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "py_modules"))

from shiori_patches import aes, archive, download, installer, patchlist, steam, vdf  # noqa: E402


def make_library(root: Path, appid=4242, installdir="Test Game", renpy=False, buildid="100"):
    steamapps = root / "steamapps"
    (steamapps / "common" / installdir).mkdir(parents=True)
    (steamapps / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t\t"apps"\n\t\t{\n\t\t\t"%d"\t\t"1"\n\t\t}\n\t}\n}\n' % (root, appid))
    (steamapps / f"appmanifest_{appid}.acf").write_text(
        '"AppState"\n{\n\t"appid"\t\t"%d"\n\t"name"\t\t"Test Game"\n\t"StateFlags"\t\t"4"\n'
        '\t"installdir"\t\t"%s"\n\t"buildid"\t\t"%s"\n\t"MountedConfig"\n\t{\n\t\t"BetaKey"\t\t"uncut"\n\t}\n}\n'
        % (appid, installdir, buildid))
    game_dir = steamapps / "common" / installdir
    if renpy:
        (game_dir / "game").mkdir()
        (game_dir / "game" / "script.rpa").write_bytes(b"steam script")
    else:
        (game_dir / "Data").mkdir()
        (game_dir / "Data" / "Scenario.xp3").write_bytes(b"steam scenario")
    (game_dir / "game.exe").write_bytes(b"MZ steam")
    return steam.find_game(appid, root)


class VDFTests(unittest.TestCase):
    def test_nested_and_case(self):
        kv = vdf.loads('"A" { "Key" "v\\"x" // c\n "Sub" { "BetaKey" "b" } }')
        self.assertEqual(kv.get_ci("a").get_ci("key"), 'v"x')
        self.assertEqual(kv.path("A", "sub", "betakey"), "b")

    def test_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = make_library(Path(tmp))
            self.assertEqual(game.appid, 4242)
            self.assertEqual(game.branch, "uncut")
            self.assertTrue(game.fully_installed)
            self.assertIn(4242, steam.installed_games(Path(tmp)))


class AESTests(unittest.TestCase):
    def setUp(self):
        if not aes.available():
            self.skipTest("no libcrypto")

    def test_ctr_nist_and_offset(self):
        # NIST SP 800-38A F.5.1, first block.
        key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
        iv = bytes.fromhex("f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff")
        plain = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
        self.assertEqual(aes._Cipher("ctr", key, iv).update(plain).hex(), "874d6191b620e3261bef6864990db6ce")
        nonce = os.urandom(8)
        data = os.urandom(1000)
        whole = aes.CTR(key, nonce).update(data)
        self.assertEqual(aes.CTR(key, nonce, 37).update(data[37:]), whole[37:])

    def test_cbc_nist(self):
        key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
        iv = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
        plain = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
        cipher = aes.cbc_encrypt(plain, key, iv)
        self.assertEqual(cipher.hex(), "7649abac8119b246cee98e9b12e9197d")
        self.assertEqual(aes.cbc_decrypt(cipher, key, iv), plain)

    def test_mega_mac_roundtrip(self):
        key, nonce = os.urandom(16), os.urandom(8)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "f")
            path.write_bytes(os.urandom(700_000))
            self.assertEqual(len(download.mega_mac(path, key, nonce)), 8)


class LinkTests(unittest.TestCase):
    def test_dropbox(self):
        self.assertEqual(patchlist.dropbox_file("https://www.dropbox.com/s/abc/f.zip?dl=0"),
                         "https://www.dropbox.com/s/abc/f.zip?dl=1")
        self.assertEqual(patchlist.link_host("page", "https://www.dropbox.com/scl/fi/x/f.zip?rlkey=1"), "direct")
        self.assertIsNone(patchlist.dropbox_file("https://example.com/s/x"))

    def test_file_links_marked_as_pages(self):
        h = patchlist.link_host
        self.assertEqual(h("page", "https://files.catbox.moe/y5sz60.rar"), "direct")
        self.assertEqual(h("page", "https://mega.nz/file/Kd12yALI#8kzLhW-_PkmVzojeCRgYmWMFVZFUMNSjNSYsgXgmIXg"), "mega")
        self.assertEqual(h("page", "https://drive.google.com/file/d/AbC/view"), "gdrive")
        self.assertEqual(h("page", "https://vndb.org/r96455"), "page")
        self.assertEqual(h("page", "https://mega.nz/folder/abc#def"), "page")  # Folders aren't files.
        self.assertEqual(h("page", "https://drive.google.com/open?id=x"), "page")  # Could be a folder.
        self.assertEqual(h("store", "https://shop.example/a.zip"), "store")
        self.assertTrue(patchlist.is_downloadable({"files": [{"host": "page", "url": "https://files.catbox.moe/y5sz60.rar"}]}))

    def test_hosts(self):
        self.assertEqual(download.Downloader.drive_file_id("https://drive.google.com/file/d/AbC-1_2/view"), "AbC-1_2")
        self.assertEqual(download.Downloader.mega_link("https://mega.nz/file/ID1#KEY-x"), ("ID1", "KEY-x"))
        self.assertEqual(download.Downloader.mega_link("https://mega.nz/#!ID2!KEY2"), ("ID2", "KEY2"))
        self.assertTrue(archive.is_later_part("x.part2.rar"))
        self.assertFalse(archive.is_later_part("x.part1.rar"))
        self.assertEqual(archive.extension("x.7z.001"), "7z")
        self.assertEqual(download.safe_file_name("../../etc/passwd"), "passwd")


class InstallTests(unittest.TestCase):
    def _zip(self, path: Path, entries: dict):
        with zipfile.ZipFile(path, "w") as z:
            for name, data in entries.items():
                z.writestr(name, data)
        return path

    def _patch(self, pid, sha=None, install=None):
        return {"id": pid, "name": pid, "files": [{"host": "direct", "url": "https://x/" + pid, "sha256": sha}],
                "install": install}

    def test_install_and_remove_restores_steam_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            game = make_library(tmp / "lib")
            # Wrapper folder, different case from the game's folder, a new file in a new folder.
            src = self._zip(tmp / "p.zip", {"Patch v2/data/scenario.xp3": b"patched", "Patch v2/New/extra.txt": b"new"})
            states = []
            entry = installer.install(self._patch("a"), game, states.append, threading.Event(), None, tmp / "pfx", [src])
            install = game.install_path
            self.assertEqual((install / "Data" / "Scenario.xp3").read_bytes(), b"patched")
            self.assertFalse((install / "data").exists() and not (install / "Data").samefile(install / "data"))
            self.assertEqual((install / "New" / "extra.txt").read_bytes(), b"new")
            self.assertIn("Data/Scenario.xp3", entry["originals"])
            self.assertEqual(installer.installed(game)[0]["replacedFiles"], 0)

            # A second patch over the same file takes it over, with Steam's original.
            src2 = self._zip(tmp / "q.zip", {"Data/Scenario.xp3": b"second"})
            installer.install(self._patch("b"), game, states.append, threading.Event(), None, tmp / "pfx", [src2])
            record = installer.Record.load(game)
            self.assertNotIn("Data/Scenario.xp3", record.find("a")["files"])
            self.assertIn("Data/Scenario.xp3", record.find("b")["originals"])

            installer.remove("b", game)
            self.assertEqual((install / "Data" / "Scenario.xp3").read_bytes(), b"steam scenario")
            installer.remove("a", game)
            self.assertFalse((install / "New").exists())
            self.assertEqual(sorted(p.name for p in install.iterdir()), ["Data", "game.exe"])
            self.assertFalse(installer.game_root(game).exists())

    def test_renpy_loose_file_goes_into_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            game = make_library(tmp / "lib", renpy=True)
            loose = tmp / "uncensor.rpa"
            loose.write_bytes(b"rpa")
            installer.install(self._patch("r"), game, lambda s: None, threading.Event(), None, tmp / "pfx", [loose])
            self.assertEqual((game.install_path / "game" / "uncensor.rpa").read_bytes(), b"rpa")

    def test_renpy_zip_without_game_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            game = make_library(tmp / "lib", renpy=True)
            src = self._zip(tmp / "p.zip", {"script.rpa": b"patched"})
            installer.install(self._patch("r"), game, lambda s: None, threading.Event(), None, tmp / "pfx", [src])
            self.assertEqual((game.install_path / "game" / "script.rpa").read_bytes(), b"patched")
            installer.remove("r", game)
            self.assertEqual((game.install_path / "game" / "script.rpa").read_bytes(), b"steam script")

    def test_steam_restored_file_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            game = make_library(tmp / "lib")
            src = self._zip(tmp / "p.zip", {"Data/Scenario.xp3": b"patched"})
            installer.install(self._patch("a"), game, lambda s: None, threading.Event(), None, tmp / "pfx", [src])
            target = game.install_path / "Data" / "Scenario.xp3"
            target.write_bytes(b"steam update v2")  # Verify Files / an update.
            self.assertEqual(installer.installed(game)[0]["replacedFiles"], 1)
            installer.remove("a", game)
            self.assertEqual(target.read_bytes(), b"steam update v2")

    def test_shift_jis_zip_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            path = tmp / "sjis.zip"
            sjis = "パッチ.txt".encode("cp932")
            placeholder = b"A" * (len(sjis) - 4) + b".txt"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(placeholder.decode(), b"j")
            # zipfile only writes ASCII or UTF-8 names; swap in the Shift-JIS bytes, as an old
            # Japanese zip tool would have written them.
            path.write_bytes(path.read_bytes().replace(placeholder, sjis))
            names = archive.extract(path, tmp / "out", "sjis.zip")
            self.assertEqual(names, ["パッチ.txt"])

    def test_7z_and_split_archives(self):
        import platform
        root = Path(__file__).resolve().parent.parent / "bin" / platform.machine()
        tool = archive._tool(root)
        if not tool or os.path.basename(tool[0]) == "bsdtar":
            self.skipTest("no 7-Zip")
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "src" / "Data").mkdir(parents=True)
            (tmp / "src" / "Data" / "a.bin").write_bytes(os.urandom(300_000))
            subprocess.run(tool + ["a", "-bso0", str(tmp / "one.7z"), "Data"], cwd=tmp / "src", check=True)
            self.assertEqual(archive.extract(tmp / "one.7z", tmp / "o1", "one.7z", root), ["Data/a.bin"])
            subprocess.run(tool + ["a", "-bso0", "-v100k", str(tmp / "split.7z"), "Data"], cwd=tmp / "src", check=True)
            parts = sorted(p.name for p in tmp.glob("split.7z.*"))
            self.assertGreater(len(parts), 1)
            self.assertFalse(archive.is_later_part(parts[0]))
            self.assertTrue(archive.is_later_part(parts[1]))
            self.assertEqual(archive.extract(tmp / parts[0], tmp / "o2", parts[0], root), ["Data/a.bin"])

    def test_uninstalled_game_is_forgotten(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            lib = tmp / "lib"
            game = make_library(lib)
            src = self._zip(tmp / "p.zip", {"Data/Scenario.xp3": b"patched"})
            installer.install(self._patch("a"), game, lambda s: None, threading.Event(), None, tmp / "pfx", [src])
            self.assertEqual(installer.forget_uninstalled(lib), [])
            self.assertEqual(installer.forget_uninstalled(lib, busy={4242}), [])
            # Steam uninstalls the game: manifest and folder go.
            import shutil
            (lib / "steamapps" / "appmanifest_4242.acf").unlink()
            shutil.rmtree(game.install_path)
            self.assertEqual(installer.forget_uninstalled(lib, busy={4242}), [])
            self.assertEqual(installer.forget_uninstalled(lib), [4242])
            self.assertFalse(installer.game_root(game).exists())
            # Reinstalled: starts with no patches.
            game = make_library(lib)
            self.assertEqual(installer.installed(game), [])

    def test_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            game = make_library(tmp / "lib")
            partial = installer.work_root(game) / ".downloads"
            partial.mkdir(parents=True)
            # Simulate a finished download that doesn't match the list.
            orig = installer._download_file
            def fake(file, path, phase, part, parts, cancel):
                path.write_bytes(b"wrong")
                return download.Result(path, "f.zip", 5, hashlib.sha256(b"wrong").hexdigest())
            installer._download_file = fake
            try:
                with self.assertRaises(installer.InstallError):
                    installer.install(self._patch("h", sha="00" * 32), game, lambda s: None, threading.Event(), None, tmp / "pfx")
            finally:
                installer._download_file = orig

    def test_installer_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "setup.exe")
            p.write_bytes(b"MZ" + b"\0" * (9 << 20) + b"Inno Setup Setup Data (6.2.0)")
            self.assertEqual(installer.installer_type(p), "inno")
            p.write_bytes(b"MZ....NullsoftInst....")
            self.assertEqual(installer.installer_type(p), "nsis")


if __name__ == "__main__":
    unittest.main()
