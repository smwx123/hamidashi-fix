# Hamidashi Creative on Wine / Proton — boot freeze fix

A dependency-free Python script that fixes **Hamidashi Creative** (`常轨脱离Creative`, Steam appid `1604380`) hanging on a white or black screen before the title menu when run under **Linux + Wine / Proton / Bottles / Lutris / Steam Deck**.

Works on native Windows, but only matters under Wine. The bundled FD release (`hamidashitotsu.exe`) is *not* affected.

---

## Symptom

| Environment | Behaviour |
| --- | --- |
| Native Windows | Fine, title screen in ~2–3 s |
| Wine / Proton 8.x, 9.x, 10.x | Window opens, stays white/black forever, CPU and disk idle |
| Renaming or deleting `movie/logo.dat` | "Hang" turns into "stutter then crash" |

The process stays alive and the window stays responsive — the picture just never changes.

## Why

The startup logo and the OP/ED movies are all WMV (ASF), played through Windows Media / DirectShow.

- Retail `hamidashi.exe` — x86, Artemis Engine Rev.2762, D3D9. At boot it loads `quartz.dll`, `WMVCore.DLL`, `wmvdecod.dll`, `devenum.dll`, `MFPlat.DLL`.
- FD `hamidashitotsu.exe` — x64, Rev.3083, D3D11. Loads **no** DirectShow or WMV modules at all.

Modern Wine ships `quartz.dll` / `wmvcore.dll` that cannot decode WMV. The engine blocks waiting for the `onvideofinish` callback, which never fires — so boot never reaches the title. The FD build simply never touches video during startup, which is why it runs fine in the same container.

## Fix

Instead of fighting Wine's WMV stack, skip video playback at the script level. The engine's startup path (`system/init.lua` → `system/first.iet`) already contains an official "logo skip" branch; the patch just makes it always taken.

Two Lua edits:

| File | Change | Effect |
| --- | --- | --- |
| `system\init.lua` | `elseif systemreset then` → `elseif 1==1 or nil then` | jumps straight to the `title` label in `system/first.iet` |
| `system\media\movie.lua` | comment out `tag{"video", ...}` in the normal branch of `movie_play()` | OP/ED movies are skipped too |

**Both edits are length-preserving.** The pfs index and hash table stay byte-identical, so the archive never has to be repacked and the engine cannot tell the difference. See [docs/TECHNICAL.md](docs/TECHNICAL.md) for why this matters.

## Usage

Requirements: Python 3.8+, no third-party packages.

```bash
# Linux / Steam Deck: patch the host-side game files directly
python3 patch_hamidashi.py --game-dir "~/.steam/steam/steamapps/common/常轨脱离Creative"
```

```powershell
# Windows
python patch_hamidashi.py --game-dir "D:\SteamLibrary\steamapps\common\常轨脱离Creative"
```

```bash
--dry-run    # inspect only, change nothing
--restore    # restore every touched archive from its .bak
```

`.bak` backups are created automatically before anything is written. The script patches the main archive **and** every `.pfs.NNN` update pack so the fix applies regardless of load order.

### Verify it worked

```bash
cat /proc/$(pgrep -f hamidashi.exe)/maps | grep -iE 'quartz|wmvcore|wmvdecod|devenum'
```

Before the patch: `quartz`, `wmvcore`, … show up. After: **nothing**, and the module count drops from ~127 to ~104.

## Caveats

- Steam's *Verify integrity of game files* reverts the archives — just re-run the script.
- A game update, or any newly downloaded `.pfs.NNN` pack, requires re-running the script.
- OP/ED movies no longer play; you go straight to the title / story. Saves, achievements, voice, and story content are unaffected.
- Saves are not touched (verified: identical hashes before and after).
- Currently only the retail build (Ver1.06, Steam appid 1604380) has been tested. The patch matches script text, not fixed offsets, so older builds should work too.

## What does *not* work

Deleting/renaming `movie/logo.dat` (crash instead of hang) · dropping a loose `system/media/movie.lua` next to the exe (engine only reads pfs archives) · dropping a `root.pfs` override (the archive name is derived from the exe name, so `hamidashi.pfs*`) · unpacking and repacking the whole archive with tamago/QuickBMS (engine rejects the rebuilt index) · `winetricks wmp10`, `gst-wmv`, etc.

## Disclaimer

This repository contains **no game data** — only a script that patches files you already own. Buy the game on Steam. Do not redistribute patched `.pfs` archives; they contain copyrighted assets. Not affiliated with the developer or publisher. Use at your own risk.

## Credits & licence

pfs format research leans on [tamago/tamagoarc](https://pypi.org/project/tamagoarc/) and aluigi's QuickBMS script *Generic Artemis Engine (root.pfs.\*)*. MIT licensed — see [LICENSE](LICENSE). 中文说明见 [README.md](README.md)。
