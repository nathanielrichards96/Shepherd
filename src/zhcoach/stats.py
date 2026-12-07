"""Read-only empirical opening evidence. No game telemetry or causal claims."""
import json
import math
from pathlib import Path

SOURCE = 'https://squivix.github.io/zero-hour-stats/buildorders.html'
COACHING_POLICY = 'preferred-recordings-v1'


def recording_priority(row):
    """Exact dataset labels only; do not infer identity from similar nicknames."""
    player=row.get('example',{}).get('player','').strip().casefold()
    if player in ('excal','marakar'):return 0
    if player=='kill toll^':return 1
    return None


def wilson(wins, results):
    if not results:
        return 0
    z = 1.96
    p = wins / results
    return (p + z*z/(2*results) - z*math.sqrt(p*(1-p)/results + z*z/(4*results*results))) / (1+z*z/results)


def is_high(game, events):
    if game.get('s') == 'gamereplays':
        event = events[game['ev']] if game.get('ev') is not None else ''
        return 'World Series' in event and not any(x in event.lower() for x in ('semi', 'prologue'))
    return all(p.get('e') is not None and p['e'] >= 1600 for p in game['p'])


def structure_sequence(seat, templates, kinds, depth=6, include_rebuilt_cc=False):
    run = seat.get('pz', [])
    if len(run) % 4:
        raise ValueError('Malformed placement stream')
    rows = []
    for i in range(0, len(run), 4):
        template, clock, along, kind = run[i:i+4]
        if clock > 300 or kinds[kind] == 'captured' or (kinds[kind] == 'cc' and (not include_rebuilt_cc or clock <= 0)):
            continue
        item = templates[template]
        rows.append({'name': item.get('m', item['n']), 'raw': item['raw'],
                     'template_id':template, 'at': clock, 'kind': kinds[kind], 'forward': along >= 50})
    return sorted(rows, key=lambda x: x['at'])[:depth]


def rank_candidates(rows, own, enemy, map_name=None, level='high', minimum=30):
    selected = [r for r in rows if r['own'] == own and r['enemy'] == enemy
                and r['level'] == level and (r['results'] >= minimum or r.get('coverage_default'))
                and (not map_name or map_identity(r['map'])==map_identity(map_name))]
    return sorted(selected, key=lambda r: (not r.get('site_verified'),not r.get('site_supported'),-r['wins']/r['results'], -r['results']))


def load_stats(folder):
    path = Path(folder) / 'data/openings.json'
    if not path.exists():
        return {'rows': [], 'games': 0, 'stamp': 'not imported'}
    import sys
    examples={}
    shared_keys={'own','enemy','level','map','source','name','raw','kind','type','player','stamp','selection_policy'}
    def compact(obj):
        # Reuse repeated immutable labels and identical recorded examples across
        # All/High candidate groups. No source field or event is removed.
        for key in shared_keys.intersection(obj):
            if isinstance(obj[key],str):obj[key]=sys.intern(obj[key])
        if 'first_units' in obj and 'unit_events' in obj:
            units=obj['unit_events'][:len(obj['first_units'])]
            if units==obj['first_units']:obj['first_units']=units
        if 'example' in obj and 'own' in obj and 'enemy' in obj:
            ex=obj['example'];identity=(obj['own'],obj['enemy'],ex.get('source'),ex.get('match'),ex.get('player'))
            existing=examples.get(identity)
            if existing==ex:obj['example']=existing
            elif existing is None:examples[identity]=ex
        return obj
    with path.open(encoding='utf-8') as stream:return json.load(stream,object_hook=compact)


def map_family(name):
    """Map identity, with Tournament Desert variants (TD Classic Nocars, TD NoBugsCars...) as one map."""
    identity=map_identity(name)
    return 'td' if identity=='td' or identity.startswith('td ') or identity.startswith('tournament desert') else identity


def map_identity(name):
    import re
    name=re.sub(r'^map\s*:\s*','',name,flags=re.I)
    name=re.sub(r'\[[^\]]+\]\s*','',name)
    name=re.sub(r'\.map(?:\s*\(\d+\))?$','',name,flags=re.I)
    return re.sub(r'\s+(?:zh\s+)?v\d+(?:\.\d+)?$', '', name.casefold()).strip()


def recommended_candidate(rows, own, enemy, map_name, level='high'):
    """Select within the requested level only; never downgrade High to All."""
    candidates = [r for r in rows if r['own'] == own and r['enemy'] == enemy
                  and r['level'] == level
                  and (r['results'] >= 30 or r.get('coverage_default'))
                  and (r['map']=='*' or map_identity(r['example']['map'])==map_identity(map_name))]
    candidates.sort(key=lambda r: (map_identity(r['example']['map']) != map_identity(map_name),
                                   r['level'] != level,not r.get('site_verified'),not r.get('site_supported'),r['map'] == '*',
                                   -r['wins']/r['results'], -r['results']))
    return candidates[0] if candidates else None


def matchup_candidates(rows, own, enemy, level='high'):
    """Rank distinct recorded sources for the exact pairing, including backups."""
    if own=='Unknown' or enemy=='Unknown':return []
    candidates=[r for r in rows if r['own']==own and r['enemy']==enemy and r['level']==level
                and r['results']>0 and r['wins']>0 and isinstance(r.get('example'),dict)
                and recording_priority(r) is not None]
    # A pro-replay opening (wins vs 1,700+ opponents, repeated in 2+ wins; agreed 5 Dec) ranks
    # ahead of export rows of the same player priority, never ahead of a preferred player.
    candidates.sort(key=lambda r:(recording_priority(r),not r.get('replay_source'),r['results']<30,
                                 not r.get('site_verified'),not r.get('site_supported'),
                                 -r['wins']/r['results'],-r['results'],r['example'].get('map',''),str(r['example'].get('match',''))))
    unique=[];seen=set()
    for row in candidates:
        ex=row['example'];identity=(ex.get('source'),ex.get('match'),ex.get('player'))
        if identity not in seen:unique.append(row);seen.add(identity)
    return unique


def coaching_candidates(rows,own,enemy,level='high',limit=8):
    candidates=matchup_candidates(rows,own,enemy,level)
    primary=[r for r in candidates if recording_priority(r)==0]
    backup=[r for r in candidates if recording_priority(r)==1]
    # Reserve a fallback slot so a long preferred list cannot crowd Kill Toll out.
    if primary and backup and limit>1:
        selected=primary[:limit-1]
        return selected+backup[:limit-len(selected)]
    return candidates[:limit]


def matchup_reference(rows, own, enemy, level='high'):
    """Primary same-pair recorded reference; never infer a map or downgrade level."""
    candidates=matchup_candidates(rows,own,enemy,level)
    return candidates[0] if candidates else None


def timed_events(example, map_name=None):
    """15-second preparation windows; exact source clocks remain in evidence."""
    example = usual_builders(example, map_name)
    events = []
    for s in example.get('full_steps', example['steps']):
        # Initial object records can be rounded to the first second by the source.
        # Preserve these observations separately; they are not a purchase instruction.
        if s.get('kind')=='cc' and seconds_for_event(s['at'])<=1:
            continue
        instruction = ('Review forward ' if s['forward'] else 'Place ') + s['name']
        events.append((s['at'], instruction, 'placement', s.get('raw','')))
    events.extend(builder_and_unit_events(example))
    for s in example.get('upgrades', []):
        events.append((s['at'], 'Upgrade: ' + upgrade_label(s['name']), 'upgrade order', s.get('raw','')))
    if example.get('cc_sold_at') is not None:
        events.append((example['cc_sold_at'], 'Sell CC only if your builders are safe', 'sale reference', ''))
    buckets = {}
    for at, instruction, kind, raw in sorted(events):
        from .library import seconds
        at = seconds(at)  # Invalid/missing/nonfinite source clocks are errors, never zero defaults.
        buckets.setdefault(int(at)//15, []).append((at,instruction,kind,raw))
    result = []
    for bucket, values in sorted(buckets.items()):
        grouped=coaching_rows([{'at':at,'instruction':instruction,'type':kind,'raw':raw,'group':'window'} for at,instruction,kind,raw in values])
        # Different source clocks remain different goals, even inside one speech
        # window. Only identical-time duplicates are combined.
        parts=[f"At {clock_label(event['at'])}, {event['instruction'][0].lower()+event['instruction'][1:]}" for event in grouped]
        # Long windows retain every action in separate rows, evenly spaced within the window.
        chunks = []
        for part in parts:
            if not chunks or len(chunks[-1]+'; '+part) > 175:
                chunks.append(part)
            else:
                chunks[-1] += '; '+part
        for index, chunk in enumerate(chunks):
            first = min(v[0] for v in values)
            at = first + index*((bucket+1)*15-first)/len(chunks)
            result.append({'at':at, 'measured_at':first, 'instruction':chunk+'.',
                           'events':[{'at':t,'instruction':text,'type':kind,'raw':raw} for t,text,kind,raw in values],
                           'evidence':'; '.join(f'{int(at)}s {kind}: {text}' for at,text,kind,raw in values)})
    return result


def usual_builders(example, map_name=None):
    """Replay openings: call the number of opening Dozers/Workers pros usually queue on this
    map (or on all maps when this one has too few games), not one game's choice. Player feedback
    6 Dec: "the triple dozer on TD is not good" (15 of 17 pro China games on TD queue one)."""
    norm=example.get('builder_norm')
    if not norm or example.get('unit_timing')!='queued':return example
    family=map_family(map_name) if map_name and map_name!='Unknown' else None
    usual=norm.get(family,norm.get('*')) if family else norm.get('*')
    if usual is None:return example
    from .library import seconds
    cutoff=example.get('early_builder_seconds',20);kept=0;units=[]
    for u in example['unit_events']:
        if u['name'] in BUILDERS and seconds(u['at'])<=cutoff:
            if kept>=usual:continue
            kept+=1
        units.append(u)
    return {**example,'unit_events':units}


# Units of one type coming out at most this far apart are one production run.
UNIT_RUN_GAP=30


def builder_and_unit_events(example):
    """A steady stream of one unit becomes one call when it starts, with the recorded count
    and the clock of the last one ("Keep making Tank Hunters, 11 by 2:15"), instead of a
    "1 Tank Hunter ready" call every few seconds that buried the War Factory (5 Dec).
    Same recorded units and clocks; only the number of calls changes. Transport passengers
    stay per unit so coaching_rows can still net them out of their carrier."""
    from .library import seconds
    from .payload_rules import INITIAL_PAYLOADS
    units=example.get('unit_events',example.get('unit_targets',[]))
    # Only a unit that came out at the same clock as a carrier holding it is a passenger.
    carried={(seconds(s['at']),INITIAL_PAYLOADS[s['raw']][0]) for s in units if s.get('raw') in INITIAL_PAYLOADS}
    # Builders join the runs too: a GLA opening said "1 Worker ready" every few seconds, the
    # speech fell 15 s behind and a Barracks/Tunnel call was dropped (6 Dec Quick Match).
    out=[]
    runs={}
    for s in sorted(list(units)+list(example.get('builder_targets',[])),key=lambda s:seconds(s['at'])):
        if s['name'] in ('Pilot','Spectre Gunship1'):continue
        if (seconds(s['at']),s.get('raw')) in carried:
            out.append((s['at'],'Unit-out goal: '+s['name'],'unit-out reference',s.get('raw','')));continue
        run=runs.get(s['name'])
        if run and seconds(s['at'])-seconds(run[-1]['at'])<=UNIT_RUN_GAP:run.append(s)
        else:
            if run:out.append(_run_event(run))
            runs[s['name']]=[s]
    out.extend(_run_event(run) for run in runs.values())
    return _builder_totals(out,example)


# Every army starts with one builder; a builder call states the total to end up with, so
# "queue 2 Dozers" can never be read as "2 more on top of the ones you queued" (5 Dec test).
BUILDERS=('Dozer','Worker')


def _builder_totals(events,example):
    from .library import seconds
    if example.get('unit_timing')!='queued':return events
    have=1;result=[]
    for at,text,kind,raw in sorted(events,key=lambda e:seconds(e[0])):
        name=next((b for b in BUILDERS if text in (f'Queue {b}',) or text.startswith(f'Keep making {b}s,')),None)
        if name:
            n=1 if text.startswith('Queue ') else int(text.split(', ')[1].split(' ')[0])
            have+=n
            text=f"Queue {n} more {name if n==1 else name+'s'}, {have} in total"
        result.append((at,text,kind,raw))
    return result


def _run_event(run):
    first=run[0]
    # Replay openings record when the pro queued a unit, not when it came out.
    queued=first.get('type')=='queued'
    if len(run)==1:
        if queued:return (first['at'],'Queue '+unit_label(first['name'],1).split(' ',1)[1],'unit-queue reference',first.get('raw',''))
        return (first['at'],'Unit-out goal: '+first['name'],'unit-out reference',first.get('raw',''))
    plural=unit_label(first['name'],len(run)).split(' ',1)[1]
    by=' queued by ' if queued else ' by '
    return (first['at'],f"Keep making {plural}, {len(run)}{by}{clock_label(seconds_for_event(run[-1]['at']))}",'unit-run reference',first.get('raw',''))


def upgrade_label(name):
    """Recorded upgrade names, spoken plainly: "Helix: Gatling Cannon" says which unit gets it."""
    name=name.replace('Gattling','Gatling')
    return 'Helix: '+name[len('Helix '):] if name.startswith('Helix ') else name


def seconds_for_event(value):
    from .library import seconds
    return seconds(value)


def clock_label(value):
    return f'{int(value)//60}:{int(value)%60:02d}'


def unit_label(name,count):
    name={'Redguard':'Red Guard','Gattling Tank':'Gatling Tank'}.get(name,name)
    if count!=1:
        name={'Helix':'Helixes','Black Lotus':'Black Lotus units','Infantry':'Infantry'}.get(name,name if name.endswith('s') else name+'s')
    return f'{count} {name}'


def coaching_rows(events):
    """Readable, exact-time rows; retain originals in metadata and source example."""
    grouped={};result=[]
    for event in events:
        if event.get('type')=='starting structure':continue
        key=(seconds_for_event(event['at']),event['instruction'],event['type'],event.get('group'),event.get('raw'))
        if key not in grouped:
            grouped[key]={**event,'count':0};result.append(grouped[key])
        grouped[key]['count']+=event.get('count',1)
    # Unit creation includes a transport's built-in passengers. Match only the
    # verified raw template and exact clock; never subtract unrelated infantry
    # from another time or general. Keep source records untouched.
    from .payload_rules import INITIAL_PAYLOADS
    units={(seconds_for_event(e['at']),e.get('group'),e.get('raw')):e
           for e in result if e['type']=='unit-out reference' and e.get('raw')}
    for event in result:
        rule=INITIAL_PAYLOADS.get(event.get('raw')) if event['type']=='unit-out reference' else None
        if not rule:continue
        passenger_raw,per_transport=rule
        passenger=units.get((seconds_for_event(event['at']),event.get('group'),passenger_raw))
        required=per_transport*event['count']
        if passenger and passenger['count']>=required:
            passenger['count']-=required
            passenger_name=passenger['instruction'].removeprefix('Unit-out goal: ')
            event['included_payload']=unit_label(passenger_name,required)
    simultaneous={};combined=[]
    for event in result:
        text=event['instruction'];count=event['count']
        if not count:continue
        if event['type']=='unit-out reference' and text.startswith('Unit-out goal: '):
            key=(seconds_for_event(event['at']),event.get('group'))
            if key not in simultaneous:
                simultaneous[key]={**event,'units':[],'count':0};combined.append(simultaneous[key])
            label=unit_label(text[len('Unit-out goal: '):],count)
            if event.get('included_payload'):label+=' ('+event['included_payload']+' included)'
            row=simultaneous[key];row['units'].append(label);row['count']+=count
            continue
        elif text.startswith('Place '):
            event['instruction']='Start building '+text[len('Place '):]+(f' x{count}' if count>1 else '')
        elif count>1:event['instruction']=text+f' x{count}'
        combined.append(event)
    for event in simultaneous.values():
        units=event['units'];joined=units[0] if len(units)==1 else ', '.join(units[:-1])+' and '+units[-1]
        event['instruction']='Have '+joined+' ready'
    return combined


def unit_reference_rows(example):
    # Group the complete stream before truncating a preview: a passenger may
    # precede its carrier in the source's first_units slice.
    units=[u for u in example.get('unit_events',example.get('first_units',[])) if u['name'] not in ('Pilot','Spectre Gunship1')]
    return coaching_rows([dict(at=u['at'],instruction='Unit-out goal: '+u['name'],
                               type='unit-out reference',raw=u.get('raw')) for u in units])


def export_plan(row, folder, selected_map=None, lead=3, *, return_text=False):
    """An actual winning example's placements, never a fabricated median build."""
    import hashlib
    example = row['example']
    # Different recorded backups must not overwrite each other's generated plan
    # merely because they share an opening description and map grouping.
    identity=[example.get('source'),example.get('match'),example.get('player')]
    policy=COACHING_POLICY if row['level']=='high' and recording_priority(row) is not None else 'archive-recording'
    key = hashlib.sha256(json.dumps([row['own'], row['enemy'], row['level'],row['map'], row['sequence'],selected_map,identity,policy]).encode()).hexdigest()[:12]
    kind = 'Pro replay opening' if row.get('replay_source') else 'Timed opening'
    name = f"{kind}: {row['own']} vs {row['enemy']} · {example['player']} ({key[:4]})"
    meta = {'name': name, 'author': 'Zero Hour Stats empirical example', 'verification': 'source-reviewed',
            'own': [row['own']], 'enemy': [row['enemy']], 'maps': list(dict.fromkeys([example['map']] + ([selected_map] if selected_map else []))), 'positions': ['*'],
            'sources': [{'url': SOURCE, 'timestamp': '0:00'}], 'evidence_type': 'empirical-timed-opening',
            'statistics': {k: row[k] for k in ('level', 'results', 'wins', 'games', 'map')},
            'example': example, 'timing': 'clock', 'clock_basis': 'recorded-reference'}
    meta['selection_scope'] = 'cross-map-reference' if selected_map and map_identity(selected_map)!=map_identity(example['map']) else 'same-map'
    if selected_map=='Unknown':
        meta['selection_scope']='unknown-map-reference';meta['map_unconfirmed']=True
    meta['opening_id']=key
    meta['selection_policy_id']=policy
    meta['selection_policy']=row.get('selection_policy','Highest observed win percentage among available candidate groups; ties use result count.')
    if policy==COACHING_POLICY:
        meta['selection_policy']='ExCaL or Marakar recording first; Kill Toll backup. High-level only; map optional. Group statistics may include other players and are not the recorded player\'s win rate.'
    meta['small_sample']=row['results']<30
    meta['grouping']=row.get('grouping','first-six-placements')
    if row.get('site_verified'):
        meta['site_description']=row['site_description'];meta['site_controls']=row['site_controls'];meta['site_supported']=row['site_supported']
    windows = timed_events(example, selected_map)
    originals = []
    seen_windows = set()
    for i,w in enumerate(windows):
        if w['measured_at'] in seen_windows:
            continue
        seen_windows.add(w['measured_at'])
        originals.extend({'group':f'window-{i+1}',**event} for event in w['events'])
    # The untouched source example retains starting objects. They are not actions
    # and must not appear in the coaching list or become spoken instructions.
    originals.sort(key=lambda event:event['at'])
    meta['original_events'] = originals
    meta['prompt_schedule'] = [{'id':f'window-{i+1}','at':w['at'],'measured_at':w['measured_at'],'estimated_speech_slot':w['at']!=w['measured_at']} for i,w in enumerate(windows)]
    lines = ['# ' + name, '', '```json', json.dumps(meta, indent=2), '```', '',
             'A timed opening from one recorded winning game, with construction, unit-out goals and upgrade orders through 5:00. Tactical reactions are not inferred.',
             f"Observed group: {row['wins']}/{row['results']} recorded wins; {row['games']} player-games. Dataset: {row['stamp']}.",
             f"Example: {example['player']} on {example['map']}; catalog match {example['match']}, {example['source']}.",
             'The coach prompts automatically with configurable lead time. Related events within a 15-second window share a prompt anchored to its first original event, not a floored clock. The timeline combines units only at identical source clocks; original events remain in source metadata. Extra speech slots are estimates. Unit-ready goals are recorded availability, not queue-start times. Done is optional.',
             'Position, unit composition, queue spending and threat responses require separate review. Forward placements need map-specific review.',
             f"Evidence level: {row['level']}. Selected map: {selected_map or example['map']}. Map scope: {meta['selection_scope']}. A cross-map reference needs adapted placement and expansion choices.",
             '', '## Timeline',
             '| id | at | lead | priority | instruction | actor | queue | economy | scout | attack | evidence | event |',
             '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for i, step in enumerate(windows):
        lines.append(f"| window-{i+1} | {step['at']} | {lead} | 2 | {step['instruction']} | Player | See unit-out goals | Check collectors | Check visible threats | Unknown | [1] {example['source']} catalog {example['match']}: {step['evidence']} | preparation window |")
    if example.get('first_units'):
        lines += ['', 'Example units ready (included passengers are not separate queue orders): ' + '; '.join(f"{clock_label(u['at'])}: {u['instruction']}" for u in unit_reference_rows(example)[:12])]
    if example.get('upgrades'):
        lines += ['Example upgrade orders: ' + ', '.join(f"{u['name']} at {u['at']}s" for u in example['upgrades'])]
    lines += ['', '## Common mistakes', 'Treating observed win rate as proof this sequence caused the win; treating placement as completion.',
              '', '## Alternatives', 'Compare other sufficiently sampled sequences for this exact matchup and map.',
              '', '## Recovery', 'Pause the drill if pressure changes the plan. Use the production or economy focus check.',
              '', '## Counter-builds', 'Not inferred from aggregate statistics. Use reviewed tactical guidance.']
    path = Path(folder) / f'stats-{key}.md'
    if return_text:return '\n'.join(lines)
    path.write_text('\n'.join(lines), encoding='utf-8')
    return path
