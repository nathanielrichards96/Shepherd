import json
import sqlite3
from datetime import datetime
from pathlib import Path


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.folder / 'training.sqlite3')
        self.db.execute('CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, date TEXT, build TEXT, matchup TEXT, payload TEXT)')

    def save(self, build, matchup, snapshot):
        payload = {k: v for k, v in snapshot.items() if k != 'next'}
        rows = []
        for s in build.steps:
            actual = snapshot['completed'].get(s.id)
            rows.append({'id': s.id, 'instruction': s.instruction, 'planned': s.at,
                         'confirmed': actual, 'delay': round(actual-s.at, 2) if actual is not None and build.metadata.get('timing') != 'acknowledged' and build.metadata.get('clock_basis') != 'recorded-reference' else None,
                         'status': snapshot['status'][s.id]})
        payload['milestones'] = rows
        date = datetime.now().astimezone().isoformat(timespec='seconds')
        cursor = self.db.execute('INSERT INTO sessions(date, build, matchup, payload) VALUES(?,?,?,?)',
                                (date, build.name, matchup, json.dumps(payload)))
        self.db.commit()
        path = self.folder / f'report-{cursor.lastrowid:04d}.md'
        confirmed = len(snapshot['completed'])
        lines = [f'# Training report — {date}', '', build.name, '', matchup, '',
                 f'Confirmed milestones: {confirmed}/{len(build.steps)}.',
                 'These are user acknowledgements, not game-observed actions.', '',
                 'Source-reference clocks and acknowledgement-driven plans do not score delay against the example game.', '',
                 '| Milestone | Planned seconds | Confirmed seconds | Delay | Status |',
                 '| --- | --- | --- | --- | --- |']
        for row in rows:
            lines.append(f"| {row['instruction']} | {row['planned']} | {row['confirmed'] if row['confirmed'] is not None else 'Unknown'} | {row['delay'] if row['delay'] is not None else 'Unknown'} | {row['status']} |")
        missing = [r for r in rows if r['status'] in ('missed', 'pending', 'skipped', 'prompted')]
        lines += ['', '## Next practice', 'Repeat the earliest unconfirmed milestone, then acknowledge it explicitly.' if missing else 'Repeat this plan and compare your acknowledged timings.', '',
                  '## Recurring unconfirmed milestones', 'Counts below refer to reports for this same plan, not proof of gameplay mistakes.']
        counts = {}
        for (raw,) in self.db.execute('SELECT payload FROM sessions WHERE build=?', (build.name,)):
            for row in json.loads(raw).get('milestones', []):
                if row['confirmed'] is None:
                    counts[row['id']] = counts.get(row['id'], 0) + 1
        lines += [f'- {key}: {count} report(s)' for key, count in counts.items()]
        path.write_text('\n'.join(lines), encoding='utf-8')
        return path
