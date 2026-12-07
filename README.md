# Shepherd

**A spoken build-order coach for Command & Conquer: Generals Zero Hour, by MiDiaN.**

Shepherd watches the visible game screen, works out your matchup and map from the
loading screen, and talks you through a proven opening with short calls such as
"Barracks", "queue 2 Rangers" or "Supply Center". It only reads pixels on screen.
It never touches game files, memory or the network, and it never controls the game.

If Shepherd helps your games, you can support MiDiaN at **[ko-fi.com/midianzh](https://ko-fi.com/midianzh)**.

> Beta. Please report problems in [Issues](../../issues) and attach the `logs` folder
> from your install.

## Install (testers)

1. Open **[Releases](../../releases)** and download `Shepherd-Setup-1.0.0.exe` under **Assets**.
2. Run it. Windows may say "Windows protected your PC" because the installer is not
   signed. Click **More info**, then **Run anyway**.
3. Click through setup. No admin rights are needed. On the C&C Remastered step it
   finds the game by itself, or use **Browse...**. That step is optional.
4. Open Shepherd from the desktop or Start menu and enter your in-game name.
5. Close Zero Hour before installing or updating.

Shepherd installs to `%LOCALAPPDATA%\Programs\Shepherd`, and you can remove it from
Settings > Apps. The install includes a full guide (`README.txt`) covering controls,
the intro and portrait, and troubleshooting.

### Requirements

- Windows 10 or 11 (64-bit)
- C&C Generals Zero Hour (EA app, Steam, retail or Generals Online) with English game text
- An English text-to-speech voice (standard on English Windows)

## Building from source

```powershell
py -3.14 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python.exe src\main.py                                   # run it
.venv\Scripts\python.exe tools\build_export.py --installer             # build the installer
```

The opening statistics file (`data/openings.json`, about 300 MB) is not in this
repository. It is too large for GitHub and was compiled from public stats sites that
publish no reuse licence. Without it Shepherd still runs with the included build
orders and recorded-replay openings.

## Credits and disclaimer

Shepherd is made by **MiDiaN**. It is an unofficial fan-made tool, not affiliated with or
endorsed by Electronic Arts. Command & Conquer is a trademark of Electronic Arts Inc.
No EA game files are included. The optional intro clip and portrait are read from
each player's own copy of C&C: The Remastered Collection.
