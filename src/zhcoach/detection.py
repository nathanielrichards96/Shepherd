"""Candidate recognition only. No process memory, replay telemetry or guessed identities."""
from dataclasses import dataclass
from .library import ARMIES, UNKNOWN
from .commands import normalise

ALIASES = {
    'USA': ['usa', 'america', 'united states'], 'USA Air Force': ['air force', 'airforce', 'granger'],
    'USA Laser': ['laser', 'townes'], 'USA Superweapon': ['superweapon', 'super weapon', 'alexander'],
    'China': ['china'], 'China Infantry': ['infantry', 'fai'], 'China Nuke': ['nuke', 'nuclear', 'tao'],
    'China Tank': ['tank', 'kwai'], 'GLA': ['gla', 'global liberation army'],
    'GLA Demolition': ['demolition', 'demo', 'juhziz'], 'GLA Stealth': ['stealth', 'kassad'],
    'GLA Toxin': ['toxin', 'tox', 'thrax']}


@dataclass(frozen=True)
class Candidate:
    value: str
    confidence: float
    source: str
    needs_confirmation: bool = True


def army_candidate(text):
    words = normalise(text)
    if any(w in words.split() for w in ('random', 'unknown', 'observer')):
        return Candidate(UNKNOWN, 0, 'visible text')
    found = []
    for army in ARMIES:
        if any((' ' + a + ' ') in (' ' + words + ' ') for a in ALIASES[army]):
            found.append(army)
    generals = [x for x in found if x not in ('USA', 'China', 'GLA')]
    if len(generals) == 1 and all(x == generals[0] or x == generals[0].split()[0] for x in found):
        return Candidate(generals[0], .85, 'visible text')
    if len(found) == 1:
        return Candidate(found[0], .8, 'visible text')
    return Candidate(UNKNOWN, 0, 'ambiguous visible text')


def map_candidate(text, known_maps):
    matched = [m for m in known_maps if m != UNKNOWN and normalise(m) == normalise(text)]
    return Candidate(matched[0], .8, 'visible text') if len(matched) == 1 else Candidate(UNKNOWN, 0, 'unrecognised map text')
