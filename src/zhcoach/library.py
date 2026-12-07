from dataclasses import dataclass, field
from pathlib import Path
import json
import re

ARMIES = ('USA', 'USA Air Force', 'USA Laser', 'USA Superweapon', 'China',
          'China Infantry', 'China Nuke', 'China Tank', 'GLA', 'GLA Demolition',
          'GLA Stealth', 'GLA Toxin')
UNKNOWN = 'Unknown'


def seconds(value):
    value = str(value).strip()
    if re.fullmatch(r'\d+:\d{2}', value):
        m, s = map(int, value.split(':'))
        if s >= 60:
            raise ValueError('Seconds must be below 60')
        return m * 60 + s
    result = float(value)
    if not 0 <= result <= 86400:
        raise ValueError('Time must be between 0 and 86400 seconds')
    return result


@dataclass(frozen=True)
class Step:
    id: str
    at: float
    lead: float
    priority: int
    instruction: str
    actor: str
    queue: str
    economy: str
    scout: str
    attack: str
    evidence: str
    event: str = '-'


@dataclass
class Build:
    name: str
    metadata: dict
    steps: list[Step]
    path: Path
    branches: list[dict] = field(default_factory=list)

    def supports(self, own, enemy, map_name, position):
        from .stats import map_identity
        for key, val in [('own', own), ('enemy', enemy), ('maps', map_name), ('positions', position)]:
            accepted = self.metadata[key]
            matches=any(map_identity(v)==map_identity(val) for v in accepted) if key=='maps' else val in accepted
            if '*' not in accepted and not matches:
                return False
        return True


def parse_build(path, *, text=None):
    path = Path(path)
    if text is None:text = path.read_text(encoding='utf-8-sig')
    meta_match = re.search(r'```json\s*\n(.*?)\n```', text, re.S)
    if not meta_match:
        raise ValueError('Missing JSON metadata block')
    meta = json.loads(meta_match[1])
    required = {'name', 'author', 'verification', 'own', 'enemy', 'maps', 'positions', 'sources'}
    if not required <= meta.keys():
        raise ValueError('Missing metadata: ' + ', '.join(sorted(required - meta.keys())))
    for key in ('own', 'enemy', 'maps', 'positions', 'sources'):
        if not isinstance(meta[key], list) or (key != 'sources' and not meta[key]):
            raise ValueError(key + ' must be an array' )
    for key in ('own', 'enemy'):
        if any(v not in ARMIES + ('*', UNKNOWN) for v in meta[key]):
            raise ValueError('Unknown army in ' + key)
    if meta['verification'] not in ('personal', 'source-reviewed', 'draft'):
        raise ValueError('Invalid verification status')
    if meta.get('timing', 'clock') not in ('clock', 'acknowledged'):
        raise ValueError('Timing must be clock or acknowledged')
    if meta['author'].lower() != 'personal' and meta['verification'] != 'source-reviewed':
        raise ValueError('Professional attribution requires source-reviewed evidence')
    if meta['verification'] == 'source-reviewed':
        if not meta['sources']:
            raise ValueError('Source-reviewed build requires sources')
        for source in meta['sources']:
            if not source.get('url', '').startswith('https://') or 'timestamp' not in source:
                raise ValueError('Every source needs HTTPS URL and timestamp')
            seconds(source['timestamp'])
    sections = ('Timeline', 'Common mistakes', 'Alternatives', 'Recovery', 'Counter-builds')
    for section in sections:
        if not re.search(r'^## ' + re.escape(section) + r'\s*$', text, re.M):
            raise ValueError('Missing section: ' + section)
    timeline = text.split('## Timeline', 1)[1].split('\n## ', 1)[0]
    rows = [x.strip() for x in timeline.splitlines() if x.strip().startswith('|')]
    columns = ['id', 'at', 'lead', 'priority', 'instruction', 'actor', 'queue', 'economy', 'scout', 'attack', 'evidence', 'event']
    if not rows or [x.strip() for x in rows[0].strip('|').split('|')] != columns:
        raise ValueError('Timeline headers must be: ' + ', '.join(columns))
    steps = []
    ids = set()
    for row in rows[2:]:
        values = [x.strip() for x in row.strip('|').split('|')]
        if len(values) != len(columns):
            raise ValueError('Timeline row has wrong number of cells')
        item = dict(zip(columns, values))
        at, lead = seconds(item['at']), seconds(item['lead'])
        priority = int(item['priority'])
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', item['id']) or item['id'] in ids:
            raise ValueError('Invalid or duplicate step ID')
        if priority not in (1, 2, 3) or lead > 30 or not 1 <= len(item['instruction']) <= 180:
            raise ValueError('Priority 1–3; lead 0–30; instruction 1–180 characters')
        if meta['verification'] == 'source-reviewed':
            indices = [int(x) for x in re.findall(r'\[(\d+)\]', item['evidence'])]
            if not indices or any(i < 1 or i > len(meta['sources']) for i in indices):
                raise ValueError('Each reviewed step needs a valid source [index]')
        ids.add(item['id'])
        steps.append(Step(**(item | {'at': at, 'lead': lead, 'priority': priority})))
    if not steps or any(b.at < a.at for a, b in zip(steps, steps[1:])):
        raise ValueError('Timeline must be nonempty and ordered by time')
    branches = meta.get('branches', [])
    for b in branches:
        if not all(isinstance(b.get(k), str) and b[k] for k in ('trigger', 'response', 'evidence')):
            raise ValueError('Branches need trigger, response and evidence')
        if len(b['response']) > 180:
            raise ValueError('Branch response is too long')
    return Build(meta['name'], meta, steps, path, branches)


def load_library(folder):
    builds, errors = [], []
    for path in sorted(Path(folder).glob('*.md')):
        if path.name.startswith('_'):
            continue
        try:
            build = parse_build(path)
            if build.metadata['verification'] != 'draft':
                builds.append(build)
        except (ValueError, KeyError, TypeError) as error:
            errors.append(f'{path.name}: {error}')
    return builds, errors
