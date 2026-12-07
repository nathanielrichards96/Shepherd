"""Display name. The shared build sets config/default.json "app_name": "Shepherd"."""
import json
from pathlib import Path

DEFAULT = 'Zero Hour Coach'
_cache = {}


def app_name(folder):
    key = str(folder)
    if key not in _cache:
        try:
            name = json.loads((Path(folder) / 'config/default.json').read_text(encoding='utf-8')).get('app_name')
        except (OSError, ValueError):
            name = None
        _cache[key] = name if isinstance(name, str) and name.strip() else DEFAULT
    return _cache[key]


def icon_path(folder):
    """Window/shortcut icon: personal assets/coach.ico if present, else the Shepherd mark."""
    for name in ('assets/coach.ico', 'assets/shepherd.ico'):
        path = Path(folder) / name
        if path.is_file():
            return path
    return None


def author(folder):
    """Credited author shown on the splash, from config/default.json "author" (optional)."""
    try:
        name = json.loads((Path(folder) / 'config/default.json').read_text(encoding='utf-8')).get('author')
    except (OSError, ValueError):
        return None
    return name.strip() if isinstance(name, str) and name.strip() else None


def support_url(folder):
    """Optional tip-jar link (config/default.json "support_url"), https only."""
    try:
        url = json.loads((Path(folder) / 'config/default.json').read_text(encoding='utf-8')).get('support_url')
    except (OSError, ValueError):
        return None
    return url.strip() if isinstance(url, str) and url.strip().startswith('https://') else None
