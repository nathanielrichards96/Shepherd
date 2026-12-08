"""Stage the public GitHub copy of Shepherd into Shepherd-GitHub/ (its own git repo).

Copies only source and generic files. Never copies personal settings, notes,
personal build orders, logs, reports, backups, research data, test fixtures,
Shepherd-Content/ or the large unlicensed openings.json. Fails if a personal
marker (tools/personal-markers.txt, untracked) appears in anything staged.
"""
import json, re, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT / 'Shepherd-GitHub'
sys.path.insert(0, str(ROOT / 'tools'))
from build_export import LEAK, SHIPPED_CONFIG  # noqa: E402

FILES = ['requirements-dev.txt', 'Build Shepherd Installer.cmd', 'Start Coach.cmd',
         'tools/build_export.py', 'tools/export_repo.py', 'tools/developer.py', 'tools/make_icons.py',
         'tools/update_library.py', 'tools/shepherd-README.txt', 'tools/shepherd-content-HOW-TO.txt',
         'tools/installer/setup_main.py', 'data/replay-openings.json', 'data/stats-provenance.json']
GITIGNORE = """.venv/
__pycache__/
*.pyc
build/
dist/
dist-shepherd/
reports/
logs/
config/user.json
config/personal-notes.json
build_orders/personal-*.md
assets/
Shepherd-Content/*
!Shepherd-Content/media/
Shepherd-Content/media/*
!Shepherd-Content/media/README.txt
data/openings.json
tools/personal-markers.txt
intro.wav
intro.mp3
intro.mp4
portrait.png
portrait.jpg
"""


MEDIA_README = '''Put your OWN intro sound and picture here to ship them with Shepherd:
  intro.wav  (or intro.mp3 / intro.mp4)   played when Shepherd opens
  portrait.png (or portrait.jpg)          shown on the splash and welcome box
Use exactly these names, in lower case. Files placed here are not committed to GitHub.
'''


def stage():
    REPO.mkdir(exist_ok=True)
    for child in REPO.iterdir():          # Refresh everything except the repo's own .git.
        if child.name == '.git':
            continue
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    shutil.copytree(ROOT / 'src', REPO / 'src', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name in FILES:
        if (ROOT / name).is_file():
            (REPO / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, REPO / name)
    (REPO / 'build_orders').mkdir()
    for path in (ROOT / 'build_orders').glob('*.md'):
        if not path.name.startswith('personal-') and path.name != 'background-source.md':
            shutil.copy2(path, REPO / 'build_orders' / path.name)
    (REPO / 'config').mkdir()
    (REPO / 'config/default.json').write_text(json.dumps(dict(SHIPPED_CONFIG, speak_my_notes=False), indent=2), encoding='utf-8')
    (REPO / '.gitignore').write_text(GITIGNORE, encoding='utf-8')
    shutil.copy2(ROOT / 'tools/github-README.md', REPO / 'README.md')
    if (ROOT / 'tools/github-CHANGELOG.md').is_file():
        shutil.copy2(ROOT / 'tools/github-CHANGELOG.md', REPO / 'CHANGELOG.md')
    (REPO / 'Shepherd-Content/media').mkdir(parents=True)
    (REPO / 'Shepherd-Content/media/README.txt').write_text(MEDIA_README, encoding='utf-8')
    leaks = []
    for path in REPO.rglob('*'):
        if path.is_file() and '.git' not in path.relative_to(REPO).parts:
            if LEAK.search(path.read_bytes().decode('utf-8', 'ignore')):
                leaks.append(str(path.relative_to(REPO)))
            if path.stat().st_size > 50_000_000:
                leaks.append(str(path.relative_to(REPO)) + ' (too large)')
    if leaks:
        raise SystemExit('refusing: ' + ', '.join(leaks))
    print('staged', sum(1 for p in REPO.rglob('*') if p.is_file() and '.git' not in p.parts), 'files in', REPO)


if __name__ == '__main__':
    stage()
