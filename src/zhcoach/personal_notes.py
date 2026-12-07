"""Attributed personal lesson notes beside compatible RECORDED steps.

Notes never replace a recorded opening, never invent a clock time, and never mix
alternative openings. A note item can only be anchored to a step that the
selected recording itself contains (same building/unit and occurrence, in the
note's stated order). Its time then comes from the recording, labelled as such.
Items the recording does not confirm stay as unanchored, conditional reading
notes. Only times the user explicitly supplied appear as source times.
"""
import json
from pathlib import Path

ATTRIBUTION = 'Your ExCaL class notes (supplied 28 Nov 2026; not independently verified)'


def spoken_notes(lessons, build, window=10):
    """Map step id -> one short spoken tip for a loaded recorded build.

    Voice only (the user found on-screen notes distracting mid-game). A tip is
    attached only to the step whose window contains the recording-confirmed
    anchor, or, for a time the user supplied, the nearest step within `window`
    seconds of it. Nothing is added for incompatible recordings.
    """
    meta = build.metadata if build else {}
    example = meta.get('example')
    if not example or not build.steps or meta.get('evidence_type') != 'empirical-timed-opening':
        return {}
    own, enemy = (meta.get('own') or [None])[0], (meta.get('enemy') or [None])[0]
    steps = sorted(build.steps, key=lambda s: s.at)
    tips = {}
    for lesson in lessons:
        result = attach(lesson, own, enemy, example)
        if not result or not result['compatible']:
            continue
        for item in result['anchored']:
            if not item.get('short'):
                continue
            host = [s for s in steps if s.at <= item['recorded_at']]
            if host:
                tips.setdefault(host[-1].id, item['short'])
        for timed in lesson.get('source_times', []):
            near = min(steps, key=lambda s: abs(s.at - timed['at']))
            if timed.get('short') and abs(near.at - timed['at']) <= window:
                tips.setdefault(near.id, timed['short'])
    return tips


def load_lessons(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('schema') != 1 or not isinstance(data.get('lessons'), list):
        raise ValueError('Unsupported personal notes file')
    return data['lessons']


def recorded_events(example):
    """Recorded placements and unit-ready events, in time order."""
    events = [{'name': s['name'], 'at': s['at'], 'kind': 'placement'}
              for s in example.get('full_steps', example.get('steps', []))]
    events += [{'name': u['name'], 'at': u['at'], 'kind': 'unit'}
               for u in example.get('unit_events', example.get('first_units', []))]
    return sorted(events, key=lambda e: (e['at'], e['kind'] != 'placement'))


def _nth(events, name, occurrence):
    hits = [e for e in events if e['name'] == name]
    return hits[occurrence - 1] if len(hits) >= occurrence else None


def attach(lesson, own, enemy, example):
    """Return annotations for one lesson against one recording, or None if out of scope."""
    if lesson['own'] != own or lesson['enemy'] != enemy:
        return None
    events = recorded_events(example)
    anchored, unanchored, conflicts = [], [], []
    last_at = -1
    for item in lesson['items']:
        anchor = item.get('anchor')
        if not anchor:
            unanchored.append(item)
            continue
        hit = _nth(events, anchor['name'], anchor.get('occurrence', 1))
        if hit is None:
            conflicts.append({**item, 'reason': f"Recording has no {anchor['name']} #{anchor.get('occurrence', 1)}"})
            unanchored.append(item)
            continue
        if item.get('ordered', True) and hit['at'] < last_at:
            conflicts.append({**item, 'reason': f"Recording places {anchor['name']} before an earlier note step"})
            unanchored.append(item)
            continue
        last_at = max(last_at, hit['at'])
        anchored.append({**item, 'recorded_at': hit['at'], 'time_basis': 'recorded step (not a note timing)'})
    for check in lesson.get('unit_checks', []):
        count = sum(1 for e in events if e['kind'] == 'unit' and e['name'] in check['names'] and e['at'] <= check['within'])
        if count < check.get('min', 0):
            conflicts.append({'text': check['text'], 'required': check.get('required', True),
                              'reason': f'Recording has {count} by {check["within"]}s'})
    return {'lesson': lesson['id'], 'title': lesson['title'], 'attribution': ATTRIBUTION,
            'anchored': anchored, 'unanchored': unanchored, 'conflicts': conflicts,
            'source_times': lesson.get('source_times', []), 'held': lesson.get('held', []),
            # Only a required note step or unit check failing makes the recording incompatible.
            'compatible': not any(c.get('required') for c in conflicts)}
