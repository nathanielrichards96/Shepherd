"""Audit the current local candidate records; counts are not professional-review claims."""
from collections import Counter
from .library import ARMIES, seconds


def validate(data):
    from .stats import timed_events
    accepted=[];rejected=Counter();maps=set();matchups=set();useful=0;events=0
    for row in data.get('rows',[]):
        try:
            if row['own'] not in ARMIES or row['enemy'] not in ARMIES:raise ValueError('unknown faction')
            if not row['example']['map'] or not row['example']['source']:raise ValueError('missing provenance')
            windows=timed_events(row['example'])
            if not windows:raise ValueError('no timed events')
            if any(b['at']<a['at'] for a,b in zip(windows,windows[1:])):raise ValueError('unsorted timed events')
            for collection in ('full_steps','unit_events','upgrades','builder_targets'):
                for event in row['example'].get(collection,[]):seconds(event['at'])
            accepted.append(row);maps.add(row['example']['map']);matchups.add((row['own'],row['enemy']))
            useful+=bool(row['example'].get('unit_events') and row['example'].get('full_steps'))
            events+=sum(len(w['events']) for w in windows)
        except (ValueError,KeyError,TypeError,IndexError) as error:
            rejected[str(error)]+=1
    report={'records_found':len(data.get('rows',[])), 'successfully_imported':len(accepted),
            'valid_timed_openings':len(accepted),'records_rejected':sum(rejected.values()),'rejection_reasons':dict(rejected),
            'matchups_covered':len(matchups),'example_maps_covered':len(maps),
            'openings_selectable_in_gui':len(accepted),'openings_with_building_and_unit_events':useful,
            'record_type':'aggregate candidate groups, not raw replay count or professionally reviewed builds',
            'timestamp_policy':'Missing/nonfinite/invalid times rejected; original observations preserved.'}
    return accepted,report
