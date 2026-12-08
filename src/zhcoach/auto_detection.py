"""Local pixel-only game watcher. No replay, process-memory or game input access."""
import logging
import json
import re
import threading
import time
import uuid
from pathlib import Path
from .detection import army_candidate
from .commands import normalise
from .library import UNKNOWN
from .stats import map_identity

STATES=('Idle','Searching for match','Loading screen detected','Matchup identified',
        'Waiting for match start','Coaching active','Match ended','Detection failed')
PHASES={'Idle':'WAITING_FOR_GAME','Searching for match':'GAME_DETECTED',
        'Loading screen detected':'LOADING_SCREEN','Matchup identified':'MATCHUP_IDENTIFIED',
        'Waiting for match start':'WAITING_FOR_GAMEPLAY','Coaching active':'MATCH_ACTIVE',
        'Match ended':'MATCH_ENDED','Detection failed':'DETECTION_FAILED'}
STATUS_LABELS={'WAITING_FOR_GAME':'GAME NOT FOUND','GAME_DETECTED':'WAITING FOR MATCH',
               'LOADING_SCREEN':'LOADING SCREEN DETECTED','MATCHUP_IDENTIFIED':'MATCHUP IDENTIFIED',
               'WAITING_FOR_GAMEPLAY':'WAITING FOR GAMEPLAY','MATCH_ACTIVE':'COACHING ACTIVE',
               'MATCH_ENDED':'MATCH ENDED','DETECTION_FAILED':'DETECTION FAILED'}


def map_key(name):
    """Map identity tolerant of recorded Windows OCR misreads of the version
    suffix and Roman numerals (8 Dec: "Canyon Frost ZH vl", "Sakura Forest 11 ZH VI")."""
    name=map_identity(re.sub(r'\s*\(\d+\)$','',name))
    name=re.sub(r'\s+(?:zh\s+)?v[\dil|]{1,2}$','',name).strip()
    name=re.sub(r'\s+zh$','',name).strip()
    # A standalone "11"/"ll"/"Il" token after a word is OCR for the numeral II.
    return ' '.join('iii' if t in ('111','lll','iii','1ll','l11') else 'ii' if t in ('11','ll','il','li','1l','l1') else t
                    for t in name.split())


def public_map(lines,maps):
    identities={map_key(m):m for m in reversed(maps) if m!=UNKNOWN}
    found=set()
    for line in lines:
        text=re.split(r',\s*by\b',line['text'],maxsplit=1,flags=re.I)[0].rstrip(' ,')
        name=map_key(text)
        if name in identities:found.add(name)
    return identities[next(iter(found))] if len(found)==1 else UNKNOWN


# Generals Online 2026.12.2 writes the chosen map into the QuickMatch Progress
# log before the lobby and loading screen (recorded 8 Dec 22:28):
# "Match found on [RANK] Snowy Drought ZH v5 (2), creating the lobby."
MATCH_FOUND_CUES=('match found on',)
MATCH_FOUND_LINE=re.compile(r'match\s+found\s+on\s+(.+?)\s*(?:\(\d+\))?\s*(?:,.*)?$',re.I)


def match_found_map(lines,maps):
    """The known map named on the newest QuickMatch Progress "Match found on" line, else
    Unknown. A line followed by a fresh queue/search line belongs to an older match."""
    found=sorted((l for l in lines if 'match found on' in normalise(l['text'])),key=lambda l:l['y'])
    if not found:return UNKNOWN
    newest=found[-1]
    later=[l for l in lines if l['y']>newest['y'] and abs(l['x']-newest['x'])<60
           and any(w in normalise(l['text']) for w in ('joined the queue','searching for players','match found'))]
    if later:return UNKNOWN
    match=MATCH_FOUND_LINE.search(newest['text'].strip().rstrip('.'))
    return public_map([{**newest,'text':match.group(1)}],maps) if match else UNKNOWN


def public_player_name(text):
    # Quickmatch visibly appends an Elo rating to the player name.
    # Recorded Windows OCR reads this suffix as Eid/El0/E1o as well.
    # Only strip a trailing numeric rating; the username still matches exactly.
    # Recorded OCR (2 Dec) also splits the row as "Name (Elo:" + separate "1054)":
    # strip that dangling rating label too; the remaining username stays exact.
    return normalise(re.sub(r'\s*\((?:Elo|Eid|El0|E1o)\s*:\s*(?:\d(?:\s*\d)*\s*\))?\s*$','',text,flags=re.I))


def is_skirmish_setup(lines):
    """Public pre-match page identity does not depend on knowing the player."""
    labels={normalise(l['text']) for l in lines}
    return all(k in labels for k in ('skirmish','players','army','color','select map','play game'))


def identify_setup(lines,player_name,maps,skirmish_name=None):
    """Read only the public Skirmish player table; discard closed slots."""
    labels={normalise(l['text']):l for l in lines}
    if not is_skirmish_setup(lines):
        return None
    header=labels['players'];army_header=labels['army'];color=labels['color']
    pairs=[]
    for army_line in lines:
        army=army_candidate(army_line['text']).value
        if army==UNKNOWN and normalise(army_line['text'])!='random':continue
        if not (army_header['y']<army_line['y']<army_header['y']+army_header['height']*17):continue
        names=[l for l in lines if header['x']-60<=l['x']<color['x']-20
               and abs(l['y']-army_line['y'])<max(l['height'],army_line['height'])*.6]
        if len(names)!=1:return None
        if normalise(names[0]['text'])!='closed':pairs.append((normalise(names[0]['text']),army))
    if len(pairs)!=2:return None
    identities={normalise(n) for n in (player_name,skirmish_name) if n}
    local=[i for i,(name,_) in enumerate(pairs) if name in identities]
    if len(local)!=1:return None
    i=local[0]
    return {'own':pairs[i][1],'enemy':pairs[1-i][1],'map':public_map(lines,maps),
            'confidence':.8,'reason':'Public Skirmish setup rows and map label; no match-start claim.'}


def clock_seconds(text):
    # Only the installed client's top-right elapsed overlay is read by the live watcher.
    matches=re.findall(r'(?<!\d)(\d{2}):(\d{2}):(\d{2})[.,](\d{1,2})(?!\d)',text)
    if len(matches)!=1:
        return None
    h,m,s,f=map(int,matches[0])
    return h*3600+m*60+s+f/100 if m<60 and s<60 and h<24 else None


def numeric_clock_image(clock_region):
    """Isolate the observed single-line top-right clock; never OCR game terrain."""
    from PIL import ImageOps
    line=clock_region.crop((round(clock_region.width*.55),0,clock_region.width,max(1,round(clock_region.height*.4))))
    return ImageOps.invert(line.convert('L')).resize((line.width*4,line.height*4)).convert('RGB')


def is_quickmatch_menu(lines):
    """Recognise the observed public matchmaking page, not a game clock."""
    labels={normalise(line['text']) for line in lines}
    idle=all(label in labels for label in ('quickmatch','start matchmaking','setup','back'))
    searching='quickmatch' in labels and 'quickmatch progress' in labels and len(labels & {'max ping allowed','max disconnects allowed','allowable maps'})>=2
    # Generals Online 2026.12.2 (8 Dec capture): the searching page shows
    # CANCEL MATCHMAKING / WIDEN SEARCH instead of the old ping/disconnect labels.
    searching=searching or ('quickmatch' in labels and 'quickmatch progress' in labels
                            and 'cancel matchmaking' in labels and 'setup' in labels)
    return idle or searching


def is_observer_view(lines):
    """Replay playback / observing: the Generals Online observer panels, never shown to a
    player in their own match (recorded 5 Dec replay: "Lost"/"Destroyed" under the
    watched player's name, and the "Cash/m" stats table)."""
    labels={normalise(line['text']) for line in lines}
    return ({'lost','destroyed'}<=labels or {'units lost','units destroyed'}<=labels
            or ('cashm' in labels and 'army' in labels))


def is_custom_lobby(lines):
    """Recognise controls on the recorded custom room/map chooser, not chat."""
    labels={normalise(line['text']) for line in lines}
    required={'players','starting cash','limit superweapons','limit armies',
              'record stats','communicator','back'}
    return required <= labels and not labels & {'return to game','restart game'}


def loading_table_header(lines):
    """Locate the player table independently of which row belongs to the user."""
    compact=lambda text:normalise(text).replace(' ','')
    progress=[l for l in lines if compact(l['text']) in ('progress','proress')]
    for names in (('army','arm'),('playername','plaername','laername')):
        headers=[h for h in lines if compact(h['text']) in names and any(
            p['x']>h['x'] and abs(p['y']-h['y'])<2*max(p.get('height',16),h.get('height',16)) for p in progress)]
        if len(headers)==1:return headers[0]
    return None


def identify_loading(lines, player_name, maps, skirmish_name=None):
    """Require two public army rows and an unambiguous local-name association."""
    text=' '.join(l['text'] for l in lines)
    if is_quickmatch_menu(lines) or is_custom_lobby(lines):return None
    if any(word in normalise(text).split() for word in ('skirmish','victory','defeated')):
        return None
    local=[l for l in lines if public_player_name(l['text'])==normalise(player_name)] if player_name else []
    header=loading_table_header(lines)
    # Offline Skirmish stores a separate exact name in Skirmish.ini. Never
    # apply it to online human pairings or fuzzy-match a truncated account name.
    if header and not local and any(normalise(l['text'])=='team' for l in lines):
        ai_names={'easy army','medium army','hard army'}
        ai_rows=[l for l in lines if normalise(l['text']) in ai_names and l['y']>header['y']]
        if len(ai_rows)==1:
            identities={normalise(n) for n in (player_name,skirmish_name) if n}
            local=[l for l in lines if l['y']>header['y'] and public_player_name(l['text']) in identities]
            if not local:
                # Skirmish.ini can change between reads (5 Dec: the loading row said
                # "Micro" while the cached name differed). With exactly one AI row,
                # the only other name-column row is the human: elimination, not fuzzy.
                name_x=ai_rows[0]['x']
                others=[l for l in lines if l['y']>header['y']+header.get('height',16) and abs(l['x']-name_x)<40 and l is not ai_rows[0]
                        and normalise(l['text']) not in ai_names and army_candidate(l['text']).value==UNKNOWN
                        and normalise(l['text']) not in ('none','random','closed','open')]
                if len(others)==1:local=others
    armies=[]
    for line in lines:
        if header and not header['y']<line['y']<header['y']+10*header.get('height',16):
            continue  # Portrait/banner/stream score are outside the player table.
        candidate=army_candidate(line['text'])
        if candidate.value != UNKNOWN or 'random' in normalise(line['text']).split():
            armies.append((line,candidate))
    if len(armies)!=2:
        return None
    if len(local)!=1:
        return {'own':UNKNOWN,'enemy':UNKNOWN,'map':UNKNOWN,'confidence':0,'reason':'Set your visible player name; two army rows detected.'}
    name=local[0]
    distances=[abs(l['y']-name['y'])+abs(l['x']-name['x'])*.25 for l,_ in armies]
    if abs(distances[0]-distances[1])<15:
        return {'own':UNKNOWN,'enemy':UNKNOWN,'map':UNKNOWN,'confidence':0,'reason':'Ambiguous player-to-army association.'}
    own_index=distances.index(min(distances))
    # An army row far from the name is never assigned from the name alone.
    if min(distances)>180:
        return None
    map_name=public_map(lines,maps)
    result={'own':armies[own_index][1].value,'enemy':armies[1-own_index][1].value,'map':map_name,
            'confidence':.8 if map_name!=UNKNOWN else .6,'reason':'Public OCR rows; player-name proximity association.'}
    if re.search(r'\((?:Elo|Eid|El0|E1o)\s*:\s*\d(?:\s*\d)*\s*\)',text,re.I):result['mode']='quickmatch'
    return result


def retry_loading_rows(ocr,frame,recognised,player_name,maps,skirmish_name=None):
    """Retry the observed public loading table, not faction identity guessing."""
    lines=recognised['lines']
    if is_quickmatch_menu(lines) or is_custom_lobby(lines):return None
    header=loading_table_header(lines)
    if header is None:return None
    progress=[l for l in lines if normalise(l['text']).replace(' ','') in ('progress','proress')
              and l['x']>header['x'] and abs(l['y']-header['y'])<2*max(l['height'],header['height'])]
    left=max(0,round(frame.width*.04));right=min(frame.width,round(max(l['x'] for l in progress)+frame.width*.12))
    top=max(0,round(header['y']-header['height']));bottom=min(frame.height,round(header['y']+7*header['height']))
    if right<=left or bottom<=top:return None
    table=frame.crop((left,top,right,bottom));scale=min(2,1920/table.width)
    table=table.resize((round(table.width*scale),round(table.height*scale)))
    retried=ocr.read(table)
    # Restore coordinates so player-to-army distance uses original pixels.
    restored=[{**line,'x':left+line['x']/scale,'y':top+line['y']/scale,'height':line['height']/scale} for line in retried['lines']]
    fields=identify_loading(restored,player_name,maps,skirmish_name)
    if not fields or fields['own']==UNKNOWN:
        # Windows OCR can split a blue player's Elo suffix into a different
        # column. A name-column-only pass keeps the complete exact identity
        # together; retain the original army rows and coordinate system.
        names=[l for l in lines if normalise(l['text']).replace(' ','') in ('playername','plaername','laername')
               and abs(l['y']-header['y'])<2*max(l['height'],header['height'])]
        army_headers=[l for l in lines if normalise(l['text']) in ('army','arm')
                      and abs(l['y']-header['y'])<2*max(l['height'],header['height'])]
        if len(names)!=1 or len(army_headers)!=1:return None
        name_left=max(0,round(names[0]['x']-header['height']))
        name_right=round(army_headers[0]['x']-header['height'])
        if name_right<=name_left:return None
        column=frame.crop((name_left,top,name_right,bottom))
        name_scale=min(2,1920/column.width)
        column=column.resize((round(column.width*name_scale),round(column.height*name_scale)))
        name_result=ocr.read(column)
        merged=[l for l in lines if not (name_left<=l['x']<name_right and top<=l['y']<bottom)]
        merged.extend({**l,'x':name_left+l['x']/name_scale,'y':top+l['y']/name_scale,
                       'height':l['height']/name_scale} for l in name_result['lines'])
        fields=identify_loading(merged,player_name,maps,skirmish_name)
        if not fields or fields['own']==UNKNOWN:return None
    if fields['map']==UNKNOWN:
        fields={**fields,'map':public_map(lines,maps)}
    return fields


class DetectionState:
    def __init__(self,allow_map_reference=False):
        self.allow_map_reference=allow_map_reference
        self.state='Idle';self.last_fields=None;self.stable=0;self.last_clock=None;self.clock_hits=0;self.active=False
        self.prepared=None;self.setup_hits=0
        self.setup_updated=0
        self.loading_updated=0
        self.clock_observed_at=None
        self.reset_clock=None;self.reset_clock_at=None
        self.transition_fields=None;self.transition_hits=0;self.transition_updated=0
        self.observer=False
        self.queue_map=UNKNOWN;self.queue_map_at=None
    def fresh_queue_map(self):
        # The countdown box precedes loading by seconds; never carry it into a later match.
        if self.queue_map!=UNKNOWN and self.queue_map_at is not None and time.monotonic()-self.queue_map_at<=60:
            return self.queue_map
        return UNKNOWN
    def game_closed(self):
        had_session=bool(self.active or self.prepared or self.last_fields)
        self.__init__(allow_map_reference=self.allow_map_reference)
        return {'state':'Idle','phase':'WAITING_FOR_GAME','end':had_session,
                'reason':'Game window closed; previous loading, setup and clock cleared.'}
    def observe(self, fields=None, elapsed=None, ended=False,setup=None,menu=False,gameplay_map=UNKNOWN,observer=False,queue_map=UNKNOWN):
        result={'state':self.state}
        # Sticky until a menu/setup/loading screen or the game closing resets the model.
        if observer and not self.active:self.observer=True
        if self.observer and elapsed is not None and not fields and not setup and not menu and not ended:
            return {'state':'Waiting for match start','elapsed':elapsed,
                    'reason':'Replay or observer view; coaching stays quiet.'}
        if menu:
            had_session=bool(self.active or self.prepared or self.last_fields)
            kept=self.fresh_queue_map();kept_at=self.queue_map_at
            self.__init__(allow_map_reference=self.allow_map_reference)
            self.state='Searching for match'
            if queue_map!=UNKNOWN:
                self.queue_map=queue_map;self.queue_map_at=time.monotonic()
                return {'state':self.state,'end':had_session,'queue_map':queue_map,
                        'reason':'Quick Match found; map read from the countdown box.'}
            if kept!=UNKNOWN:self.queue_map=kept;self.queue_map_at=kept_at
            return {'state':self.state,'end':had_session,
                    'reason':'Public pre-match menu; waiting for a new loading screen.'}
        if setup:
            self.setup_hits=self.setup_hits+1 if setup==self.prepared else 1
            self.prepared=setup;self.state='Matchup identified'
            self.setup_updated=time.monotonic()
            # Returning to setup ends an observed match, never starts another.
            was_active=self.active
            self.active=False;self.last_fields=None;self.stable=0;self.last_clock=None;self.clock_hits=0
            return {'state':self.state,'fields':setup,'identified':self.setup_hits>=2,'end':was_active,
                    'reason':'Public setup identified; waiting for loading and gameplay clock.'}
        corroborated=bool(fields and self.setup_hits>=1 and self.prepared and time.monotonic()-self.setup_updated<20
                          and all(fields[k]!=UNKNOWN for k in ('own','enemy'))
                          and all(fields[k]==self.prepared[k] for k in ('own','enemy')))
        if corroborated and fields['map']==UNKNOWN:
            fields={**fields,'map':self.prepared['map'],'reason':'Public loading army rows; map retained from matching public setup.'}
        if fields and fields['map']==UNKNOWN and all(fields[k]!=UNKNOWN for k in ('own','enemy')) and self.fresh_queue_map()!=UNKNOWN:
            fields={**fields,'map':self.queue_map,'confidence':.8,
                    'reason':'Public loading army rows; map from the Quick Match countdown box.'}
        if ended and self.active:
            self.__init__(allow_map_reference=self.allow_map_reference);self.state='Match ended'
            result={'state':self.state,'end':True}
        elif fields:
            self.observer=False
            readable=all(fields[k]!=UNKNOWN for k in ('own','enemy'))
            if not readable:
                if self.active:
                    return {'state':'Coaching active','reason':'Unreadable army rows; preserving active coaching.'}
                if (self.last_fields and all(self.last_fields[k]!=UNKNOWN for k in ('own','enemy'))
                        and time.monotonic()-self.loading_updated<=3):
                    return {'state':'Loading screen detected',
                            'reason':'Intermittent unreadable loading frame; retaining recent army evidence for confirmation.'}
            self.loading_updated=time.monotonic()
            was_active=self.active
            if self.active:
                self.transition_hits=(self.transition_hits+1 if fields==self.transition_fields
                                      and time.monotonic()-self.transition_updated<=5 else 1)
                self.transition_fields=fields
                self.transition_updated=time.monotonic()
                if self.transition_hits<2:
                    return {'state':'Coaching active','reason':'One possible loading frame; preserving active coaching until corroborated.'}
                self.active=False;self.last_fields=None;self.stable=0
            self.state='Loading screen detected'
            if fields==self.last_fields:self.stable+=1
            else:self.last_fields=fields;self.stable=2 if corroborated or was_active else 1;self.last_clock=None;self.clock_hits=0
            # The two loading frames that verify the boundary also confirm the
            # new armies. Do not discard the first and demand a third frame.
            self.transition_fields=None;self.transition_hits=0;self.transition_updated=0
            result={'state':self.state,'fields':fields}
            if was_active:result.update(end=True,verified_boundary='two_public_loading_frames')
            required=('own','enemy') if self.allow_map_reference else ('own','enemy','map')
            missing=[k for k in required if fields[k]==UNKNOWN]
            if missing:result['reason']='Public loading screen incomplete: '+', '.join(missing)+'.'
            reference=self.allow_map_reference and all(fields[k]!=UNKNOWN for k in ('own','enemy'))
            if self.stable>=2 and (all(fields[k]!=UNKNOWN for k in ('own','enemy','map')) or reference):
                self.state='Waiting for match start';result['state']=self.state;result['identified']=True
        elif elapsed is not None:
            if self.active:
                self.transition_fields=None;self.transition_hits=0;self.transition_updated=0
                if self.last_clock is not None and elapsed<self.last_clock-2:
                    now=time.monotonic()
                    restart=bool(self.last_clock>10 and self.reset_clock is not None
                                 and 0<=self.reset_clock<elapsed<=5
                                 and now-self.reset_clock_at<=5 and elapsed-self.reset_clock<=5)
                    if restart:
                        self.__init__(allow_map_reference=self.allow_map_reference)
                        self.state='Searching for match'
                        return {'state':self.state,'end':True,
                                'verified_boundary':'two_advancing_opening_clocks',
                                'reason':'Two advancing opening clocks confirm a new game; previous coaching cancelled. Waiting for fresh public matchup evidence.'}
                    self.reset_clock=elapsed if elapsed<=1 else None
                    self.reset_clock_at=now if self.reset_clock is not None else None
                    return {'state':'Detection failed','reason':'Elapsed OCR moved backwards; keeping the current coaching session.'}
                self.reset_clock=None;self.reset_clock_at=None
                gap=time.monotonic()-self.clock_observed_at if self.clock_observed_at is not None else 0
                if self.last_clock is not None and elapsed-self.last_clock>gap+3:
                    return {'state':'Detection failed','reason':'Elapsed OCR jumped forward; keeping the current coaching session.'}
                self.last_clock=elapsed
                self.clock_observed_at=time.monotonic()
                return {'state':'Coaching active','elapsed':elapsed}
            if self.last_fields and time.monotonic()-self.loading_updated>30:
                self.last_fields=None;self.stable=0;self.last_clock=None;self.clock_hits=0
                self.state='Waiting for match start'
                return {'state':self.state,'reason':'Previous loading identification expired; waiting for a fresh public loading screen.'}
            # A fast offline load can skip the army portrait screen entirely.
            # Its latest stable public 1v1 setup already reveals both armies/map.
            # Only the opening clock may corroborate it; never reuse it for a
            # Quickmatch, an old setup, Random or a match already in progress.
            setup_start=bool(not self.last_fields and self.setup_hits>=2 and self.prepared
                             and time.monotonic()-self.setup_updated<20 and elapsed<=3
                             and all(self.prepared[k]!=UNKNOWN for k in (('own','enemy') if self.allow_map_reference else ('own','enemy','map'))))
            if setup_start:
                self.last_fields={**self.prepared,'reason':'Stable public Skirmish setup and opening gameplay clock; loading portrait not required.'}
                self.stable=2;self.loading_updated=time.monotonic()
            map_completed=bool(gameplay_map!=UNKNOWN and self.last_fields and self.stable>=2
                               and self.last_fields['map']==UNKNOWN and elapsed<=15
                               and time.monotonic()-self.loading_updated<30)
            if map_completed:
                self.last_fields={**self.last_fields,'map':gameplay_map,
                                  'reason':'Public loading army rows and opening gameplay map caption.'}
            if self.last_clock is not None and 0<elapsed-self.last_clock<=5:
                self.clock_hits+=1
            else:self.clock_hits=0
            self.last_clock=elapsed
            reference=bool(self.allow_map_reference and self.last_fields
                           and all(self.last_fields[k]!=UNKNOWN for k in ('own','enemy')))
            if self.clock_hits>=1 and self.stable>=2 and self.last_fields and (all(self.last_fields[k]!=UNKNOWN for k in ('own','enemy','map')) or reference):
                self.state='Coaching active';self.active=True
                self.clock_observed_at=time.monotonic()
                result={'state':self.state,'start':True,'elapsed':elapsed,'fields':self.last_fields}
            else:
                required=('own','enemy') if self.allow_map_reference else ('own','enemy','map')
                missing=[k for k in required if self.last_fields and self.last_fields[k]==UNKNOWN]
                reason=('Visible clock found; public loading screen missing '+', '.join(missing)+'.') if missing else 'Visible clock found; waiting for an identified loading screen.'
                if reference:reason='Matchup identified; waiting for an advancing gameplay clock. Map is optional.'
                result={'state':'Waiting for match start','elapsed':elapsed,'reason':reason}
            if map_completed and all(self.last_fields[k]!=UNKNOWN for k in ('own','enemy','map')):
                result.update(identified=True,fields=self.last_fields)
        elif self.state=='Idle':
            self.state='Searching for match';result={'state':self.state}
        return result


class GameWatcher:
    def __init__(self,events,maps,player_name,record_folder=None):
        self.events=events;self.maps=list(maps);self.player_name=player_name
        self.skirmish_name=None;self.skirmish_name_checked=0
        self.stop=threading.Event();self.model=DetectionState(allow_map_reference=True);self.record_folder=record_folder
        self.latest_clock=None;self.local_ocr=None;self.coaching_active=False
        self.trace_id=uuid.uuid4().hex[:12];self.capture_number=0
        from .public_evidence import PublicEvidence
        self.evidence=PublicEvidence(record_folder)
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def close(self):self.stop.set()
    @staticmethod
    def find_window():
        from .windows import find_game_window
        return find_game_window()
    def run(self):
        logger=logging.getLogger('zhcoach.detection')
        try:
            import win32gui
            from PIL import ImageGrab,ImageOps,ImageStat
            from .ocr import PixelOCR,LocalOCR
            ocr=PixelOCR()
            logger.info('detector_ready recognition_initialised=True')
        except Exception as error:
            logger.exception('watcher_initialisation_failed')
            self.events.put({'kind':'detection','state':'Detection failed',
                             'reason':'Public screen recognition unavailable: '+str(error)})
            return
        local_ocr=None
        last_log_key=None;last_diagnostic=0;clock_misses=0;absent=0;last_window=None;last_loading_retry=0;window_found=None;last_full_capture=0;last_queue_map=UNKNOWN
        while not self.stop.wait(.25):
            try:
                hwnd=self.find_window()
                if hwnd is None:
                    if window_found is not False:
                        logger.info('detector_transition phase=WAITING_FOR_GAME reason=no_verified_game_window')
                        self.events.put({'kind':'detection','state':'Idle','phase':'WAITING_FOR_GAME',
                                         'reason':'No verified game executable/window found; browser titles are excluded.'})
                    window_found=False
                    absent+=1
                    if absent==3:
                        from .safety import game_process_present
                        if game_process_present():
                            absent=2
                            continue
                        result=self.model.game_closed()
                        result['idle_evidence']='Verified game process absent after three window polls'
                        if self.coaching_active:result['end']=True
                        self.latest_clock=None;clock_misses=0;last_window=None
                        logger.info('observation %s',result)
                        self.events.put({'kind':'detection',**result})
                    self.stop.wait(.75);continue
                if window_found is not True:
                    logger.info('detector_transition phase=GAME_DETECTED hwnd=%s executable_verified=True',hwnd)
                    self.events.put({'kind':'detection','state':'Searching for match','phase':'GAME_DETECTED',
                                     'reason':'Verified game executable found; watching public loading screens.'})
                window_found=True
                absent=0
                if local_ocr is None:
                    # Warm the isolated numeric recogniser in the menus, before
                    # a short loading screen and the first opening seconds.
                    local_ocr=LocalOCR();self.local_ocr=local_ocr
                # Never activate, restore or capture another application's pixels.
                # Screen-region capture reads the presented foreground framebuffer,
                # avoiding PrintWindow on exclusive/fullscreen Direct3D surfaces.
                if win32gui.GetForegroundWindow()!=hwnd or win32gui.IsIconic(hwnd):
                    self.stop.wait(.75);continue
                x,y,right,bottom=win32gui.GetWindowRect(hwnd);width=right-x;height=bottom-y
                if width<600 or height<400:continue
                if hwnd!=last_window:
                    import win32api,win32con
                    monitor=win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd,2))['Monitor']
                    display=win32api.EnumDisplaySettings(None,win32con.ENUM_CURRENT_SETTINGS)
                    logger.info('game_window hwnd=%s rect=%s style=%s monitor=%s desktop_resolution=%sx%s covers_monitor=%s exclusive_mode=not_inferred_from_window_style',
                                hwnd,(x,y,right,bottom),win32gui.GetWindowLong(hwnd,-16),monitor,display.PelsWidth,display.PelsHeight,
                                (x,y,right,bottom)==monitor)
                    last_window=hwnd
                started=time.monotonic();captured=started
                expired=bool(self.model.last_fields and time.monotonic()-self.model.loading_updated>30)
                # An unidentified gameplay clock is still enough to bound
                # capture work; it is never enough to choose/start a build.
                active_capture=self.model.active or self.coaching_active or (
                    self.model.last_clock is not None and self.model.last_clock>0
                    and self.model.clock_hits>=1 and self.model.last_fields is None)
                # A results/menu screen can retain a readable HUD clock. Check
                # public lifecycle labels periodically even when clock OCR works.
                full_ocr=(self.model.active and self.model.transition_hits>0) or (not active_capture and not expired) or clock_misses>=2 or started-last_full_capture>=8
                frame=ImageGrab.grab(bbox=(x,y,right,bottom) if full_ocr else
                                     (x+int(width*.80),y,right,y+int(height*.07))).convert('RGB')
                if win32gui.GetForegroundWindow()!=hwnd:continue
                capture_ms=(time.monotonic()-started)*1000
                self.capture_number+=1
                trace={'trace_id':self.trace_id,'capture_id':self.capture_number}
                clock_image=frame.crop((int(width*.80),0,width,int(height*.07))) if full_ocr else frame
                elapsed=clock_seconds(ocr.read(clock_image.resize((clock_image.width*2,clock_image.height*2)))['text'])
                fields=None;ended=False;setup=None;menu=False;gameplay_map=UNKNOWN;observer=False;queue_map=UNKNOWN
                if full_ocr:
                    last_full_capture=started
                    if not self.model.active and started-self.skirmish_name_checked>=5:
                        from .player_identity import read_skirmish_name
                        self.skirmish_name=read_skirmish_name()
                        self.skirmish_name_checked=started
                    recognition_frame=frame
                    if frame.width>1920:
                        recognition_frame=frame.resize((1920,round(frame.height*1920/frame.width)))
                    recognised=ocr.read(recognition_frame)
                    fields=identify_loading(recognised['lines'],self.player_name,self.maps,self.skirmish_name)
                    setup=identify_setup(recognised['lines'],self.player_name,self.maps,self.skirmish_name)
                    menu=(is_quickmatch_menu(recognised['lines']) or is_custom_lobby(recognised['lines'])
                          or (not setup and is_skirmish_setup(recognised['lines'])))
                    if not setup and not menu and (not fields or fields['own']==UNKNOWN) and time.monotonic()-last_loading_retry>=.5:
                        last_loading_retry=time.monotonic()
                        corrected=retry_loading_rows(ocr,recognition_frame,recognised,self.player_name,self.maps,self.skirmish_name)
                        if corrected:
                            fields=corrected
                            logger.info('public_loading_rows_retry own=%s enemy=%s map=%s',fields['own'],fields['enemy'],fields['map'])
                    gameplay_map=public_map(recognised['lines'],self.maps) if not fields and not setup else UNKNOWN
                    # Never during coaching: in-game chat could carry the same words.
                    if not fields and not setup and not self.model.active and not self.coaching_active:
                        queue_map=match_found_map(recognised['lines'],self.maps)
                        # The box may cover enough of the Quick Match page to hide its labels.
                        if queue_map!=UNKNOWN:menu=True;gameplay_map=UNKNOWN
                        elif any(c in normalise(l['text']) for l in recognised['lines'] for c in MATCH_FOUND_CUES):
                            menu=True
                    ended=any(normalise(line['text']) in ('victory','you are victorious','you have been defeated') for line in recognised['lines'])
                    observer=is_observer_view(recognised['lines'])
                if elapsed is None and not fields and not setup and not menu:
                    enhanced=numeric_clock_image(clock_image)
                    try:elapsed=clock_seconds(local_ocr.read(enhanced,timeout=1,numeric=True)['text'])
                    except ValueError as error:
                        if time.monotonic()-last_diagnostic>=15:
                            from .trace import record
                            record('numeric_clock_unavailable',trace,reason=str(error))
                clock_misses=clock_misses+1 if elapsed is None else 0
                if full_ocr:
                    kind=('matchfound' if queue_map!=UNKNOWN or (menu and any(c in normalise(l['text']) for l in recognised['lines'] for c in MATCH_FOUND_CUES)) else
                          'queue' if menu else 'setup' if setup else 'result' if ended else
                          'loading' if loading_table_header(recognised['lines']) else
                          'opening' if elapsed is not None and 0<=elapsed<=3 else None)
                    try:self.evidence.record(kind,frame,recognised,trace,self.player_name,elapsed)
                    except (OSError,ValueError):logger.exception('public_capture_failed_detection_continues')
                result=self.model.observe(fields,elapsed,ended,setup,menu,gameplay_map,observer,queue_map)
                if queue_map!=last_queue_map:
                    if queue_map!=UNKNOWN:logger.info('quickmatch_match_found_map map=%s',queue_map)
                    last_queue_map=queue_map
                result['phase']=PHASES[result['state']]
                if menu or setup or ended:self.latest_clock=None
                elif elapsed is not None and result['state']!='Detection failed':self.latest_clock=(elapsed,captured)
                if self.coaching_active and (ended or setup or menu):result['end']=True
                result['captured_monotonic']=captured
                result['recognition_ms']=(time.monotonic()-started)*1000
                from .safety import game_identity
                result['game_identity']=game_identity()
                if setup or menu or ended:result['idle_evidence']='Public setup/menu/result screen'
                result['trace']=trace
                log_key=(result['state'],result.get('reason'),str(result.get('fields')))
                if log_key!=last_log_key or time.monotonic()-last_diagnostic>=15:
                    if log_key!=last_log_key:
                        logger.info('detector_transition phase=%s confidence=%s reason=%s monotonic=%.6f',
                                    result['phase'],(result.get('fields') or {}).get('confidence'),result.get('reason',''),captured)
                    public_surface=bool(fields or setup or menu or ended or elapsed is not None)
                    # Exclusive-fullscreen transitions can expose a stale desktop
                    # framebuffer. Do not retain unrelated desktop OCR in logs.
                    if log_key!=last_log_key and full_ocr and public_surface:
                        logger.info('public_screen_lines state=%s player_identity=%s lines=%s',result['state'],self.player_name,json.dumps(recognised['lines']))
                    from .trace import record
                    record('screen_observation',trace,hwnd=hwnd,foreground_verified=True,
                           capture_monotonic=captured,capture_ms=capture_ms,
                           recognition_ms=result['recognition_ms'],full_ocr=full_ocr,
                           size=[width,height],public_surface=public_surface,
                           fields=fields,setup=setup,menu=menu,elapsed=elapsed,
                           phase=result['phase'],reason=result.get('reason'),
                           identified=result.get('identified',False),start=result.get('start',False),end=result.get('end',False))
                    logger.info('watch_status state=%s reason=%s elapsed=%s full_ocr=%s capture_ms=%.2f recognition_ms=%.2f size=%sx%s fields=%s',
                                result['state'],result.get('reason',''),elapsed,full_ocr,capture_ms,result['recognition_ms'],width,height,result.get('fields'))
                    last_log_key=log_key;last_diagnostic=time.monotonic()
                if result.get('identified') or result.get('start') or result.get('end'):logger.info('observation %s',result)
                self.events.put({'kind':'detection',**result})
                # Loading is sampled frequently; confirmed gameplay only reads a
                # small clock region every two seconds. Missing maps expire into
                # a spoken fallback rather than unbounded full-frame OCR.
                if active_capture and not (self.model.active and self.model.transition_hits):self.stop.wait(1.75)
                elif self.model.last_fields and time.monotonic()-self.model.loading_updated>30:self.stop.wait(1.75)
            except Exception as error:
                logger.exception('watcher_failed')
                self.events.put({'kind':'detection','state':'Detection failed','reason':str(error)})
                self.stop.wait(3)
        if local_ocr:local_ocr.close()
        ocr.close()
