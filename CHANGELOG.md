# Shepherd changes

## 10 December 2026: 1.0.1 beta

- **Fixed "DETECTION FAILED · No module named 'win32timezone'".** The installed build was missing a Windows helper module that detection uses when it checks the running game, so detection failed as soon as Zero Hour was found. Running from source was not affected. The packaging now includes it.
- **Installer build fixed.** Two lines in `tools/build_export.py` had been joined, which stopped `Build Shepherd Installer.cmd` from finishing.
- Version is now 1.0.1 (installer `Shepherd-Setup-1.0.1.exe`). Install it over 1.0.0; settings are kept.

Changed files: `tools/build_export.py`, `tools/developer.py`, `tools/installer/setup_main.py`.

## 8 December 2026: Quick Match map detection

- **Map read earlier in Quick Match.** Generals Online 2026.12.2 writes the chosen map into the QuickMatch Progress log ("Match found on [RANK] Snowy Drought ZH v5 (2), creating the lobby.") before the faction loading screen. Shepherd now reads the map from that line, so map-aware openings and Dozer/Worker counts are right from the loading screen instead of waiting for the in-game "Map:" caption at 0:00. The loading screen's own map, when shown, still takes priority, and a stale line from an earlier queue is ignored.
- **Fewer missed map names.** Map names misread by Windows OCR now still match, for example "Canyon Frost ZH vl" (v1) and "Sakura Forest 11 ZH VI" (Sakura Forest II).
- **New Quick Match searching page recognised.** The updated page with CANCEL MATCHMAKING / WIDEN SEARCH is now treated as the Quick Match menu.
- **One diagnostic picture per queue.** When the "Match found on" line appears, Shepherd saves one screenshot of that screen in its local logs folder (never uploaded) so future wording changes can be checked.

Changed files: `src/zhcoach/auto_detection.py`, `src/zhcoach/public_evidence.py`.
