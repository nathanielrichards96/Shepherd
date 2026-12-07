SHEPHERD - a build-order coach for C&C Generals Zero Hour
by MiDiaN
==========================================================

Shepherd watches the visible game screen, works out your matchup and map from
the loading screen, and talks you through a proven opening (based on pro
replays and public Zero Hour stats) with short spoken calls like
"Barracks", "queue 2 Rangers", "Supply Center".

It only reads pixels on screen. It does not touch game files, memory or
the network, and it never controls the game.


GETTING STARTED
---------------
1. Install it one of two ways:
   - Installer: run Shepherd-Setup.exe. It installs for your Windows account
     only (no admin needed) and adds Start menu and desktop shortcuts plus an
     uninstaller in Settings > Apps.
   - Zip: unzip the whole Shepherd folder somewhere you can write to, for
     example Documents, and keep everything in it together. Avoid Program
     Files, because Shepherd saves settings and reports beside itself.
   Windows SmartScreen may say "Windows protected your PC" because the app is
   not signed. Click "More info" then "Run anyway" if you trust the person who
   sent it.
2. Open Shepherd. It is ready in a few seconds. (If you ever replace the data
   folder, the next launch takes about 30-40 seconds while it re-indexes.)
3. A welcome box asks for your player name exactly as it appears in online
   lobbies. Skirmish against the AI works even if you leave it blank.
   You can change it later under "Automatic detection".
4. Start Zero Hour and play. Shepherd never takes focus from the game; it
   starts coaching once it has read the loading screen and the game clock.


USEFUL CONTROLS
---------------
  Ctrl+Alt+F6   start coaching now (if automatic start missed it)
  Ctrl+Alt+F7   mark the current step done (optional)
  Ctrl+Alt+F8   "I'm stuck" - one simple next action
  Ctrl+Alt+F9   pause / resume calls (the match timer keeps running)
  Ctrl+Alt+F11  resync the clock
  F10 (hold)    talk to Shepherd (only if you turned the microphone on)

"Voice & overlay" tab: spoken calls on/off, volume, speech speed, and an
optional always-on-top overlay you can drag to a second monitor.
The microphone is always off at launch.


CUSTOMISING THE INTRO AND PORTRAIT
----------------------------------
Shepherd can greet you with General Sheppard: his picture on the startup
screen and his line "Are you picking this up? Good." from the GDI mission 1
briefing. Those belong to EA, so they are not included. Shepherd takes them
from your own copy of C&C: The Remastered Collection instead:

- Automatically: setup (and Shepherd itself, the first time it opens) looks
  for the Remastered Collection in your Steam libraries and the usual EA app
  folders, then saves the clip and picture into its reports\cache folder.
- If it is somewhere else: in setup, use "Browse..." next to "C&C Remastered
  folder" and pick the game's main folder (the one containing Data). With the
  zip version, run this once from the Shepherd folder:
      Shepherd.exe --prepare-intro "D:\Games\CnCRemastered"
- Your own clip or picture: put any intro.wav, intro.mp3 or intro.mp4 and/or a
  portrait.png (or .jpg) in the main Shepherd folder, right next to
  Shepherd.exe (not in a subfolder). With the installer that folder is
      %LOCALAPPDATA%\Programs\Shepherd
  (paste that into the Explorer address bar, or right-click the Shepherd
  shortcut and choose "Open file location"). With the zip it is the Shepherd
  folder you unzipped. They take priority over everything else, so you can
  use any sound or image you like. Restart Shepherd to see them.
- Turn them off: in config\default.json set "intro_enabled": false and/or
  "portrait_enabled": false.

Without any of these, you get the original Shepherd splash and no sound.


REQUIREMENTS
------------
- Windows 10 or 11 (64-bit).
- C&C Generals Zero Hour (EA app, Steam or retail; Generals Online works).
  Use English game text so the screen reading works.
- An English text-to-speech voice (standard on English Windows).


IF SOMETHING GOES WRONG
-----------------------
- Nothing happens when a match starts: check your player name in
  "Automatic detection", play in a window or borderless if possible, and
  use Ctrl+Alt+F6 to start manually.
- No voice: "Voice & overlay" -> tick spoken output and apply.
- Logs are in the logs folder next to Shepherd.exe. Send
  logs\application.jsonl to MiDiaN.
- Training reports are saved in the reports folder.

SUPPORT
-------
If Shepherd helps your games, you can support MiDiaN's coaching work at
https://ko-fi.com/midianzh (also on Shepherd's About tab).

Shepherd is an unofficial fan-made tool by MiDiaN, not affiliated with or
endorsed by Electronic Arts. Command & Conquer is a trademark of Electronic
Arts Inc.
