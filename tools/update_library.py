"""Weekly recorded-library update. Holds DevelopmentGate for the whole run.

1. Only when idle (no game process, checkpoint IDLE) - the gate refuses otherwise.
   The gate is held for the idle check, and again for the whole compare+swap;
   the staging import in between touches nothing live, so a match starting then
   is never blocked from taking Coach's protection lease.
2. Checks the public export stamp; stops if nothing new.
3. Runs the existing importer in a STAGING copy; the live library is untouched.
4. Validates staging with the same rules: high level only, ExCaL/Marakar first,
   Kill toll^ fallback, never All-level, every army pairing still covered.
5. Writes a "what changed" report.
6. Unless --dry-run: backs up the live library, swaps the new files in atomically,
   rebuilds the startup cache. Coach uses it from its next start.
7. Archives ExCaL's and Marakar's new replays (research/archive_pro_replays.py)
   into archive/replays before Generals Online's ~90-day expiry; additive only.
No force option. Never touches a running Coach or the game.
"""
import argparse, datetime, json, os, shutil, subprocess, sys, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from zhcoach.safety import DevelopmentGate
from zhcoach.catalog_cache import load_validated_stats, write_cache, source_digest, rules_digest
from zhcoach.stats import coaching_candidates, recording_priority
from zhcoach.library import ARMIES

BASE = 'https://storage.googleapis.com/zero-hour-stats-bucket/data/'
LIBRARY_FILES = ('openings.json', 'stats-provenance.json')


def live_stamp(root):
    try:
        return json.loads((root / 'data/stats-provenance.json').read_text(encoding='utf-8'))['manifest']['stamp']
    except (OSError, ValueError, KeyError):
        return None


def primaries(rows):
    out = {}
    for own in ARMIES:
        for enemy in ARMIES:
            cands = coaching_candidates(rows, own, enemy, 'high')
            out[(own, enemy)] = cands
    return out


def ident(row):
    ex = row['example']
    return (ex.get('player'), ex.get('source'), ex.get('match'))


def check(new_rows, new_report, old_rows):
    problems = []
    if new_report.get('records_rejected'):
        problems.append(f"{new_report['records_rejected']} records rejected by validation")
    if len(new_rows) < 0.9 * len(old_rows):
        problems.append(f'library shrank from {len(old_rows)} to {len(new_rows)} rows')
    cands = primaries(new_rows)
    for pair, rows in cands.items():
        if not rows:
            problems.append(f'no high-level recording for {pair[0]} vs {pair[1]}')
        elif rows[0]['level'] != 'high' or recording_priority(rows[0]) is None:
            problems.append(f'{pair[0]} vs {pair[1]} primary is not a preferred high-level recording')
    return problems, cands


def diff(old_cands, new_cands):
    changed = []
    for pair in new_cands:
        old = old_cands.get(pair) or []
        new = new_cands[pair]
        if new and (not old or ident(old[0]) != ident(new[0])):
            changed.append({'own': pair[0], 'enemy': pair[1],
                            'before': ident(old[0]) if old else None, 'after': ident(new[0]),
                            'after_map': new[0]['example'].get('map'), 'after_results': new[0]['results']})
    old_ids = {ident(r) for rows in old_cands.values() for r in rows}
    new_ids = {ident(r) for rows in new_cands.values() for r in rows}
    added = sorted(new_ids - old_ids, key=str)
    return changed, added


def write_report(root, report):
    folder = root / 'reports/library-updates'; folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y-%m-%d-%H%M')
    (folder / f'{stamp}.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    lines = [f"# Library update {stamp}", '', f"Result: {report['result']}", '',
             f"Live export: {report.get('live_stamp')}  ->  public export: {report.get('public_stamp')}", '']
    if report.get('problems'):
        lines += ['## Checks failed (nothing swapped)', ''] + [f'- {p}' for p in report['problems']] + ['']
    if 'changed_primaries' in report:
        lines += [f"## Main opening changed for {len(report['changed_primaries'])} army pairings", '']
        lines += [f"- {c['own']} vs {c['enemy']}: now {c['after'][0]} match {c['after'][2]} on {c['after_map']} ({c['after_results']} results)"
                  for c in report['changed_primaries']] + ['']
        lines += [f"New ExCaL/Marakar/Kill toll^ recordings in the candidate pool: {len(report['new_recordings'])}", '']
    (folder / f'{stamp}.md').write_text('\n'.join(lines), encoding='utf-8')
    return folder / f'{stamp}.md'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true', help='stage and check, never swap')
    parser.add_argument('--recheck-same-export', action='store_true', help='rebuild even if the export stamp is unchanged (dry-run testing)')
    parser.add_argument('--no-replays', action='store_true', help='skip archiving new pro replays')
    parser.add_argument('--retry-minutes', type=float, default=15, help='wait between attempts when busy or offline')
    parser.add_argument('--give-up-hours', type=float, default=12, help='stop retrying after this long; next week tries again')
    args = parser.parse_args()
    code = with_retries(args, lambda: run(args), 'library update')
    if not args.no_replays and not args.dry_run:
        code = with_retries(args, archive_replays, 'replay archive') or code
    sys.exit(code)


def with_retries(args, step, label):
    """A missed Monday run starts when the PC is next on (Task Scheduler StartWhenAvailable).
    If the game is running or there is no internet then, wait and try again rather than lose the
    week: every --retry-minutes for up to --give-up-hours. Never forces anything."""
    from zhcoach.safety import ProtectedOperation
    deadline = time.monotonic() + args.give_up_hours * 3600
    while True:
        try:
            step(); return 0
        except ProtectedOperation as error:
            why = f'Coach or the game is busy ({error})'
        except (OSError, subprocess.CalledProcessError) as error:  # URLError is an OSError: offline
            why = f'no internet or download failed ({type(error).__name__}: {error})'
        if time.monotonic() + args.retry_minutes * 60 > deadline:
            print(write_report(ROOT, {'result': f'Skipped {label}: {why}. Retried for {args.give_up_hours:g} h; '
                                                f'nothing changed, next week tries again.'}))
            return 2
        print(f'{label}: {why}; retrying in {args.retry_minutes:g} min', flush=True)
        time.sleep(args.retry_minutes * 60)


def archive_replays():
    """Save ExCaL's and Marakar's new replays before Generals Online deletes them (~90 days).
    Writes only to archive/replays; pauses whenever the game is running. Network failures
    propagate so with_retries can try again; the archive is additive, so a partial run is kept."""
    sys.path.insert(0, str(ROOT / 'research'))
    folder = ROOT / 'reports/library-updates'; folder.mkdir(parents=True, exist_ok=True)
    import archive_pro_replays
    summary = archive_pro_replays.archive(argparse.Namespace(max_new=None, delay=1.5))
    out = folder / (datetime.datetime.now().strftime('%Y-%m-%d-%H%M') + '-replays.json')
    out.write_text(json.dumps({'result': 'ok', **summary}, indent=2), encoding='utf-8')


def run(args):
    # Idle evidence before any work; the staging import never touches the live
    # library, so the gate is held again (for the whole duration) only for the
    # comparison and swap, keeping the lock short in case a match is starting.
    with DevelopmentGate(ROOT, 'weekly library update: idle check'):
        live_digest = source_digest(ROOT / 'data/openings.json')
    if True:
        with urllib.request.urlopen(BASE + 'library-meta.json', timeout=30) as response:
            public = json.load(response)['stamp']
        current = live_stamp(ROOT)
        report = {'live_stamp': current, 'public_stamp': public, 'dry_run': args.dry_run}
        if public == current and not args.recheck_same_export:
            report['result'] = 'No new games in the public export; nothing changed.'
            print(write_report(ROOT, report)); return
        staging = ROOT / 'reports/library-staging' / datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        staging.mkdir(parents=True)
        shutil.copytree(ROOT / 'src', staging / 'src', ignore=shutil.ignore_patterns('__pycache__'))
        (staging / 'research').mkdir()
        for p in (ROOT / 'research').iterdir():
            if p.is_file() and p.suffix in ('.py', '.mjs'):
                shutil.copy2(p, staging / 'research' / p.name)
        shutil.copytree(ROOT / 'research/stats/site-verification', staging / 'research/stats/site-verification')
        (staging / 'data').mkdir()
        if args.recheck_same_export:  # reuse the already-downloaded shards for this stamp
            shutil.copytree(ROOT / 'research/stats/cache', staging / 'research/stats/cache')
        report['staging'] = str(staging)
        try:
            return stage_check_swap(args, report, staging, current, live_digest)
        finally:
            shutil.rmtree(staging, ignore_errors=True)


def stage_check_swap(args, report, staging, current, live_digest):
    if True:
        subprocess.run([sys.executable, str(staging / 'research/import_stats.py')], cwd=staging, check=True)
        new_data, new_report = load_validated_stats(staging, write=False)
        old_data, _ = load_validated_stats(ROOT, write=False)
        problems, new_cands = check(new_data['rows'], new_report, old_data['rows'])
        changed, added = diff(primaries(old_data['rows']), new_cands)
        report.update(problems=problems, changed_primaries=changed, new_recordings=added,
                      rows_before=len(old_data['rows']), rows_after=len(new_data['rows']))
        if problems or args.dry_run:
            report['result'] = ('Checks failed; live library unchanged.' if problems
                                else 'Dry run passed all checks; live library unchanged.')
            print(write_report(ROOT, report)); return
    with DevelopmentGate(ROOT, 'weekly library update: swap'):
        if live_stamp(ROOT) != current or source_digest(ROOT / 'data/openings.json') != live_digest:
            raise RuntimeError('Live library changed during staging')
        if True:
            backup = ROOT / 'backups' / f"library-{(current or 'unknown').replace(':', '')}"
            backup.mkdir(parents=True, exist_ok=True)
            for name in LIBRARY_FILES:
                shutil.copy2(ROOT / 'data' / name, backup / name)
            for name in LIBRARY_FILES:
                tmp = ROOT / 'data' / (name + '.incoming')
                shutil.copy2(staging / 'data' / name, tmp)
                os.replace(tmp, ROOT / 'data' / name)
            write_cache(ROOT / 'reports/cache/openings-v1.cache', source_digest(ROOT / 'data/openings.json'),
                        rules_digest(), new_data, new_report)
            report['backup'] = str(backup)
            report['result'] = 'Updated. Coach uses the new library from its next start.'
        print(write_report(ROOT, report))


if __name__ == '__main__':
    main()
