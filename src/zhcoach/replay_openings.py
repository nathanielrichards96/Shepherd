"""Openings built from archived pro replays (research/replay_openings.py -> data/replay-openings.json).

They rank ahead of stats-export rows of the same player priority (ExCaL/Marakar, then Kill toll^);
where a pairing has no replay row, the stats-export opening is used as before. A missing or
invalid file only means no replay rows: Coach never fails to start because of it.
"""
import json
import logging
from pathlib import Path


def load_replay_rows(folder):
    path = Path(folder) / 'data/replay-openings.json'
    if not path.exists():
        return []
    from .stats import timed_events, recording_priority
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
        rows = []
        for row in payload['rows']:
            if row.get('level') != 'high' or not row.get('replay_source') or recording_priority(row) is None:
                raise ValueError('row is not a high-level preferred-player replay opening')
            if not row['wins'] or not row['results']:
                raise ValueError('row has no recorded wins')
            timed_events(row['example'])  # every clock must be valid before Coach relies on it
            rows.append(row)
        logging.getLogger('zhcoach.selection').info('replay_openings_loaded rows=%s built=%s', len(rows), payload.get('built'))
        return rows
    except (OSError, ValueError, KeyError, TypeError) as error:
        logging.getLogger('zhcoach.selection').warning('replay_openings_unavailable reason=%s', error)
        return []
