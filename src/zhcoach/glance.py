"""Mid-game glance wording for a recorded step.

Pure display condensation of the recorded instruction: the same actions in the
same order, fewer words. It never adds, removes or retimes an action; anything
it does not recognise is kept verbatim.
"""
import re

_AT = re.compile(r'^\s*At \d+:\d{2},\s*', re.I)
_BUILD = re.compile(r'^start building (.+?)\.?$', re.I)
_READY = re.compile(r'^have (.+?) ready\.?$', re.I)
_UPGRADE = re.compile(r'^upgrade:\s*(.+?)\.?$', re.I)
_RUN = re.compile(r'^keep making (.+?), (\d+) (?:queued )?by \d+:\d{2}\.?$', re.I)
_BUILDERS = re.compile(r'^queue \d+ more (Dozer|Worker)s?, (\d+) in total\.?$', re.I)
_COUNT = re.compile(r'^(\d+)\s+(.+)$')


def _units(text):
    out = []
    for part in re.split(r'\s+and\s+|,\s*', text):
        m = _COUNT.match(part.strip())
        out.append((int(m.group(1)), m.group(2).strip()) if m else (1, part.strip()))
    return out


def _singular(name):
    for plural, single in (('Rangers', 'Ranger'), ('Humvees', 'Humvee'), ('Tank Hunters', 'Tank Hunter'),
                           ('Missile Defenders', 'Missile Defender'), ('Technicals', 'Technical'),
                           ('Terrorists', 'Terrorist'), ('Rebels', 'Rebel'), ('Redguards', 'Redguard')):
        if name == plural:
            return single
    return name


def glance(instruction):
    """Return a list of short action lines, in recorded order, duplicates counted."""
    actions = []  # (verb, name) keeps first-seen order
    counts = {}
    for raw in instruction.split(';'):
        part = _AT.sub('', raw).strip().rstrip('.')
        if not part:
            continue
        if m := _BUILD.match(part):
            items = [('Build', m.group(1).strip(), 1)]
        elif m := _READY.match(part):
            items = [('Ready', _singular(name), n) for n, name in _units(m.group(1))]
        elif m := _BUILDERS.match(part):
            items = [('Total', f'{_singular(m.group(1))}s: {m.group(2)} total', 1)]
        elif m := _RUN.match(part):
            items = [('Run', f'{m.group(1)} ×{m.group(2)}', 1)]
        elif m := _UPGRADE.match(part):
            items = [('Upgrade', re.sub(r'\s*\(upgrade\)$', '', m.group(1).strip()), 1)]
        else:
            items = [('', part[0].upper() + part[1:], 1)]
        for verb, name, n in items:
            key = (verb, name)
            if key not in counts:
                actions.append(key)
                counts[key] = 0
            counts[key] += n
    lines = []
    for verb, name in actions:
        n = counts[(verb, name)]
        label = f'{name} ×{n}' if n > 1 else name
        lines.append({'Build': f'Build {label}', 'Upgrade': f'Upgrade {label}', 'Run': f'Make {name}', 'Total': name,
                      'Ready': f'{label} ready'}.get(verb, label))
    return lines
