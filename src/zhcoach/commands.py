import re
from .library import ARMIES

COMMANDS = {'stuck': ["I'm stuck", 'I am stuck'], 'next': ['what next',"what's next", "what's my next build",'what is my next build'],
            'repeat': ['repeat','repeat that'], 'behind': ["I'm behind", 'I am behind'],
            'lost_dozer': ["I've lost my dozer", 'I have lost my dozer'],
            'reset': ['reset the plan'], 'pause': ['pause coaching','pause'],
            'resume': ['resume coaching','resume'], 'focus': ['what should I focus on'],
            'done': ['done', 'completed'], 'skip': ['skip'], 'start': ['start match','start now'],
            'resync': ['resynchronise','resynchronize'],
            'end': ['end match'], 'production': ['production'], 'economy': ['economy'],
            'interrupt': ['stop talking'], 'have_builder': ['I have a builder'],
            'have_cc': ['I have a command center'], 'no_builder': ['no builder or command center']}


def normalise(text):
    return re.sub(r'[^a-z0-9 ]', '', text.lower().replace('’', "'")).strip()


def phrases(wake, maps=(), branches=()):
    result = [v for values in COMMANDS.values() for v in values]
    result += ['my army ' + a for a in ARMIES] + ['enemy army ' + a for a in ARMIES]
    result += ['map ' + m for m in maps if m and m != 'Unknown']
    result += list(branches)
    # A grammar tree is built separately for complete matchup sentences, avoiding
    # enumerating 144 pairings multiplied by every map into thousands of strings.
    return result + [wake + ' ' + p for p in result]


def route(text, wake='Coach', push_to_talk=False):
    cleaned, activation = normalise(text), normalise(wake)
    if activation and cleaned.startswith(activation + ' '):
        cleaned = cleaned[len(activation) + 1:]
    elif not push_to_talk:
        return ('ignored', None)
    for command, choices in COMMANDS.items():
        if cleaned in map(normalise, choices):
            return (command, None)
    for role in ('my army', 'enemy army'):
        for army in ARMIES:
            if cleaned == normalise(role + ' ' + army):
                return (role, army)
    if cleaned.startswith('map '):
        return ('map', cleaned[4:])
    return ('tactical', cleaned)


def matchup_command(text,maps,wake='Coach',push_to_talk=False):
    from .detection import army_candidate
    from .stats import map_identity
    cleaned=normalise(text);activation=normalise(wake)
    if activation and cleaned.startswith(activation+' '):cleaned=cleaned[len(activation)+1:]
    elif not push_to_talk:return None
    parts=re.split(r'\s+(?:versus|vs)\s+',cleaned,maxsplit=1)
    if len(parts)!=2:return None
    own=army_candidate(parts[0]).value
    # A supplied map remains context. An exact army-only report may omit it.
    for name in sorted((m for m in maps if m!='Unknown'),key=len,reverse=True):
        aliases={normalise(name),normalise(map_identity(name))}
        for alias in aliases:
            if parts[1].endswith(' '+alias):
                enemy=army_candidate(parts[1][:-len(alias)].strip()).value
                if own!='Unknown' and enemy!='Unknown':return {'own':own,'enemy':enemy,'map':name,
                    'confidence':1.0,'reason':'Matchup explicitly reported by voice.'}
    from .detection import ALIASES
    enemy=army_candidate(parts[1]).value
    aliases={normalise(enemy),*(normalise(a) for a in ALIASES.get(enemy,[]))}
    if own!='Unknown' and enemy!='Unknown' and parts[1] in aliases:
        return {'own':own,'enemy':enemy,'map':'Unknown','confidence':1.0,
                'reason':'Army matchup explicitly reported by voice; map optional.'}
    return None
