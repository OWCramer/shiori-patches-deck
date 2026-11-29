# Shiori Patches for Steam Deck

A [Decky Loader](https://decky.xyz) plugin that installs patches for your Steam visual novels from the [Shiori patch list](https://github.com/OWCramer/shiori-patches): 18+ restorations, translations, updates and fixes, matched to the games installed on your Deck by Steam app ID.

It reads the same list as Shiori on iOS: `index.json` at most every six hours and a game's file when its page opens, both cached for offline use.

## How it installs

Proton runs games straight from `steamapps/common/<game>`, so unlike Shiori (which layers a `patch/` folder over untouched Steam files) the plugin writes patches into the game's own folder. Before replacing a Steam file it moves the original aside:

```
<library>/steamapps/shiori-patches/<appid>/record.json   which patch wrote which files
<library>/steamapps/shiori-patches/<appid>/originals/    the Steam files they replaced
```

Remove deletes the patch's files and puts the originals back. Backups stay on the same drive as the game (microSD included), so they're moved rather than copied.

- **Downloads.** Plain links (Dropbox and pixeldrain included), Google Drive, MEGA (decrypted as it arrives and checked against MEGA's MAC) and WeTransfer, trying mirrors in the list's order. Downloads resume, and every file is checked against the list's SHA-256.
- **Archives.** zip (Shift-JIS names included) with Python. 7z and RAR use a `bin/7zz` if one is bundled, or else SteamOS's `bsdtar`. Split archives (`.part1.rar`, `.7z.001`) unpack together.
- **Placement.** Same rules as Shiori: wrapper folders are skipped, Ren'Py files go into `game/`, and the list's `install.into` / `install.strip` are followed. Names match the game's existing files regardless of case.
- **Windows installers.** `.exe` patches run with the Proton the game last used (from `compatdata/<appid>/config_info`), in the game's own prefix. Inno Setup and NSIS installers run silently into the game's folder. Others open their own window, which may need Desktop Mode. Changes are found by comparing the folder before and after. Remove deletes the files an installer added, and the files it changed are restored by Steam's Verify Files.
- **Steam's own changes.** An update or Verify Files can put Steam's files back. The game page shows this and offers Reinstall. Remove leaves alone any file Steam has since replaced.
- **Shops and pages.** Steam DLC opens its store page. Shop and web-page patches open in the browser, then **Install from File…** takes the downloaded file from `~/Downloads`.

## Installing

1. On the Deck, open Decky's settings (the gear in the Decky tab) and turn on **Developer Mode** under General.
2. In the new **Developer** tab, choose **Install Plugin from URL** and enter:

   ```
   https://github.com/OWCramer/shiori-patches-deck/releases/latest/download/shiori-patches.zip
   ```

Install it again from the same URL to update. Each release is built by GitHub Actions when a `v*` tag is pushed.

## Building

```bash
make            # frontend (pnpm)
make test       # backend tests
make zip        # out/shiori-patches.zip, what Decky installs
make deploy DECK=deck@steamdeck.local
```

The backend uses only Python's standard library plus the system's OpenSSL `libcrypto` (through ctypes, for MEGA), so it needs no compiled wheels.

## Licence

MPL-2.0, like Shiori.
