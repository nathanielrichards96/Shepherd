# Shepherd changes

## 8 December 2026: Quick Match map detection

- **Map read earlier in Quick Match.** Generals Online 2026.12.2 writes the chosen map into the QuickMatch Progress log ("Match found on [RANK] Snowy Drought ZH v5 (2), creating the lobby.") before the faction loading screen. Shepherd now reads the map from that line, so map-aware openings and Dozer/Worker counts are right from the loading screen instead of waiting for the in-game "Map:" caption at 0:00. The loading screen's own map, when shown, still takes priority, and a stale line from an earlier queue is ignored.
- **Fewer missed map names.** Map names misread by Windows OCR now still match, for example "Canyon Frost ZH vl" (v1) and "Sakura Forest 11 ZH VI" (Sakura Forest II).
- **New Quick Match searching page recognised.** The updated page with CANCEL MATCHMAKING / WIDEN SEARCH is now treated as the Quick Match menu.
- **One diagnostic picture per queue.** When the "Match found on" line appears, Shepherd saves one screenshot of that screen in its local logs folder (never uploaded) so future wording changes can be checked.

Changed files: `src/zhcoach/auto_detection.py`, `src/zhcoach/public_evidence.py`.
