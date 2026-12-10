"""Build the shareable "Shepherd" package: dist-shepherd/Shepherd/ and a zip of it.

Holds DevelopmentGate for the whole run (same rule as tools/developer.py build).
Builds from a staged copy of src/ so the live source and its catalogue cache are
untouched. Ships only generic data: no user.json, personal notes, personal build
orders, reports, logs, replays or game audio. Fails if a personal marker leaks.
"""
import argparse, json, re, shutil, subprocess, sys, zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from zhcoach.safety import DevelopmentGate

NAME = 'Shepherd'
AUTHOR = 'MiDiaN'
VERSION = '1.0.1'
VERSION_INFO = '''VSVersionInfo(ffi=FixedFileInfo(filevers=(1,0,1,0), prodvers=(1,0,1,0)), kids=[StringFileInfo([StringTable('040904B0', [
  StringStruct('CompanyName', 'MiDiaN'), StringStruct('FileDescription', 'Shepherd - Zero Hour build-order coach'),
  StringStruct('FileVersion', '1.0.1'), StringStruct('ProductName', 'Shepherd'), StringStruct('ProductVersion', '1.0.1'),
  StringStruct('LegalCopyright', 'MiDiaN')])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])'''
CONTENT = ROOT / 'Shepherd-Content'
STAGE, WORK, DIST = ROOT / 'build/shepherd-stage', ROOT / 'build/shepherd-work', ROOT / 'dist-shepherd'
# Staged-source rewrites: personal wording that only lives in comments/docstrings.
SANITIZE = {}
# Personal markers the package must never contain, one per line, kept in an
# untracked file so the markers themselves are not published.
_MARKERS = ROOT / 'tools/personal-markers.txt'
_words = [w.strip() for w in _MARKERS.read_text(encoding='utf-8-sig').splitlines() if w.strip()] if _MARKERS.is_file() else []
LEAK = re.compile('|'.join(map(re.escape, _words)) or r'(?!x)x', re.I)
SHIPPED_CONFIG = {
    'app_name': NAME,
    'author': AUTHOR,
    'support_url': 'https://ko-fi.com/midianzh',
    'speech_output': True,
    'microphone_enabled': False,
    'wake_phrase': NAME,
    'volume': 60,
    'microphone_device': -1,
    'overlay_opacity': 0.88,
    'overlay_geometry': '420x245+40+40',
    'hotkeys': {'start': 'F6', 'done': 'F7', 'stuck': 'F8', 'pause': 'F9', 'ptt': 'F10', 'resync': 'F11'},
    'auto_detection': True,
    'detection_player_name': '',
    'lead_seconds': 3,
    'speech_rate': 0,
    'speak_my_notes': False,
    'intro_enabled': True,
    'intro_clip': '',
}


def make_icon(path):
    sys.path.insert(0, str(ROOT / 'tools'))
    from make_icons import make_shepherd_icon
    return make_shepherd_icon(path)


def stage_source():
    shutil.rmtree(STAGE, ignore_errors=True)
    shutil.copytree(ROOT / 'src', STAGE / 'src', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for relative, pairs in SANITIZE.items():
        path = STAGE / 'src' / relative
        text = path.read_text(encoding='utf-8')
        for old, new in pairs:
            if old.replace('\n', '\r\n') in text:
                old, new = old.replace('\n', '\r\n'), new.replace('\n', '\r\n')
            if old not in text:
                raise SystemExit(f'sanitize pattern missing in {relative}; update SANITIZE')
            text = text.replace(old, new)
        path.write_text(text, encoding='utf-8', newline='')
    leaks = [str(p) for p in (STAGE / 'src').rglob('*.py') if LEAK.search(p.read_text(encoding='utf-8'))]
    if leaks:
        raise SystemExit('personal marker in staged source: ' + ', '.join(leaks))
    make_icon(STAGE / 'shepherd.ico')
    (STAGE / 'version.txt').write_text(VERSION_INFO, encoding='utf-8')


def init_content(with_notes=True):
    """Create Shepherd-Content/ once from the project's generic data (it is then the editable source)."""
    (CONTENT / 'config').mkdir(parents=True, exist_ok=True)
    config = dict(SHIPPED_CONFIG, speak_my_notes=with_notes)
    (CONTENT / 'config/default.json').write_text(json.dumps(config, indent=2), encoding='utf-8')
    if with_notes and (ROOT / 'config/personal-notes.json').is_file():
        shutil.copy2(ROOT / 'config/personal-notes.json', CONTENT / 'config/personal-notes.json')
    shutil.copytree(ROOT / 'data', CONTENT / 'data', dirs_exist_ok=True, ignore=shutil.ignore_patterns('*.tmp', '*.bak'))
    (CONTENT / 'build_orders').mkdir(exist_ok=True)
    for path in (ROOT / 'build_orders').glob('*.md'):
        if (path.name.startswith('personal-') and not with_notes) or path.name == 'background-source.md':
            continue
        shutil.copy2(path, CONTENT / 'build_orders' / path.name)
    shutil.copy2(ROOT / 'tools/shepherd-README.txt', CONTENT / 'README.txt')
    shutil.copy2(ROOT / 'tools/shepherd-content-HOW-TO.txt', CONTENT / 'HOW-TO.txt')


def package(with_notes=False):
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--windowed', '--onedir',
                    '--name', NAME, '--icon', str(STAGE / 'shepherd.ico'), '--version-file', str(STAGE / 'version.txt'),
                    '--distpath', str(DIST), '--workpath', str(WORK), '--specpath', str(STAGE),
                    '--paths', str(STAGE / 'src'),
                    '--collect-all', 'winrt', '--collect-all', 'rapidocr', '--collect-all', 'onnxruntime',
                    '--hidden-import', 'win32com.client', '--hidden-import', 'pythoncom', '--hidden-import', 'win32timezone',
                    str(STAGE / 'src/main.py')], cwd=STAGE, check=True)
    target = DIST / NAME
    if not (CONTENT / 'config/default.json').is_file():   # A fresh clone has only media\.
        init_content(with_notes)
    # Everything the player gets besides the program comes from Shepherd-Content/, edited by hand.
    shutil.copytree(CONTENT, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns('HOW-TO.txt', '*.tmp', 'desktop.ini'))
    (target / 'assets').mkdir(exist_ok=True)
    shutil.copy2(STAGE / 'shepherd.ico', target / 'assets/shepherd.ico')
    # Prebuild the catalogue cache with the packaged exe itself (its rules digest is the frozen code),
    # so the friend's first launch takes seconds, not ~35 s. Keep only the cache file.
    subprocess.run([str(target / f'{NAME}.exe'), '--warm-cache'], cwd=target, check=True, timeout=600)
    cache = target / 'reports/cache/openings-v1.cache'
    if not cache.is_file():
        raise SystemExit('catalogue cache was not prebuilt')
    for path in list((target / 'reports').rglob('*')) + [target / 'logs']:
        if path.is_file() and path != cache:
            path.unlink()
    shutil.rmtree(target / 'logs', ignore_errors=True)
    return target


def scan(target, with_notes=False):
    leaks = []
    for path in target.rglob('*'):
        if path.is_file() and path.suffix.lower() in ('.json', '.md', '.txt', '.ini', '.cfg'):
            if LEAK.search(path.read_text(encoding='utf-8', errors='ignore')):
                leaks.append(str(path.relative_to(target)))
    for forbidden in ('config/user.json',) + (() if with_notes else ('config/personal-notes.json',)) + ('logs', 'intro.wav', 'intro.mp3', 'intro.mp4', 'portrait.png', 'portrait.jpg', 'portrait.gif', 'assets/coach.ico'):
        if (target / forbidden).exists():
            leaks.append(forbidden)
    allowed = {Path('reports/cache/openings-v1.cache')}
    leaks += [str(p.relative_to(target)) for p in (target / 'reports').rglob('*') if p.is_file() and p.relative_to(target) not in allowed]
    if leaks:
        raise SystemExit('personal or game data in package: ' + ', '.join(leaks))


def make_zip(target):
    archive = DIST / f'{NAME}-{date.today().isoformat()}.zip'
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(target.rglob('*')):
            if path.is_file() and path.name != 'Uninstall Shepherd.exe':  # installer-only
                bundle.write(path, Path(NAME) / path.relative_to(target))
    return archive


def build_installer(target):
    """One-file Shepherd-Setup.exe holding the package, plus the uninstaller placed inside it."""
    source = ROOT / 'tools/installer/setup_main.py'
    common = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--windowed', '--onefile',
              '--icon', str(STAGE / 'shepherd.ico'), '--version-file', str(STAGE / 'version.txt'),
              '--workpath', str(WORK / 'installer'), '--specpath', str(STAGE),
              '--hidden-import', 'win32com.client', '--hidden-import', 'win32com.shell.shell',
              '--add-data', f'{STAGE / "shepherd.ico"};.']
    subprocess.run(common + ['--name', 'Uninstall Shepherd', '--distpath', str(WORK / 'uninstaller'), str(source)], check=True)
    shutil.copy2(WORK / 'uninstaller/Uninstall Shepherd.exe', target / 'Uninstall Shepherd.exe')
    payload = STAGE / 'payload.zip'
    with zipfile.ZipFile(payload, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(target.rglob('*')):
            if path.is_file():
                bundle.write(path, path.relative_to(target).as_posix())
    name = f'{NAME}-Setup-{VERSION}'
    subprocess.run(common + ['--name', name, '--distpath', str(DIST), '--add-data', f'{payload};.', str(source)], check=True)
    return DIST / f'{name}.exe'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--with-notes', action='store_true', help="include the player's personal notes and personal build orders")
    parser.add_argument('--installer', action='store_true', help='also build Shepherd-Setup.exe')
    args = parser.parse_args()
    with DevelopmentGate(ROOT, 'Shepherd export build'):
        stage_source()
        target = package(args.with_notes)
        scan(target, args.with_notes)
        setup = build_installer(target) if args.installer else None
        archive = make_zip(target)
    print(f'Built {target}\nZip   {archive} ({archive.stat().st_size / 1e6:.0f} MB)')
    if setup:
        print(f'Setup {setup} ({setup.stat().st_size / 1e6:.0f} MB)')


if __name__ == '__main__':
    main()