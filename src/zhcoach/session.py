"""Atomic, validated session checkpoints and evidence-gated recovery."""
import hashlib,json,logging,math,os,time,uuid
from dataclasses import asdict
from pathlib import Path
from functools import wraps
from .library import Build,Step
from .safety import Lease,ProtectedOperation

def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
def digest(value):return hashlib.sha256(canonical(value)).hexdigest()
def serial(method):
    @wraps(method)
    def call(self,*args,**kwargs):
        with self.engine.lock:return method(self,*args,**kwargs)
    return call
def pack_build(build):
    return {'name':build.name,'metadata':build.metadata,'steps':[asdict(s) for s in build.steps],
            'branches':build.branches,'path':str(build.path)}
def unpack_build(value):
    steps=[Step(**s) for s in value['steps']]
    if not steps or len({s.id for s in steps})!=len(steps):raise ValueError('Invalid saved step IDs')
    for s in steps:
        if not all(math.isfinite(v) and 0<=v<=86400 for v in (s.at,s.lead)):raise ValueError('Invalid saved timing')
        if not isinstance(s.instruction,str) or not 1<=len(s.instruction)<=180:raise ValueError('Invalid instruction')
    return Build(value['name'],value['metadata'],steps,Path(value['path']),value['branches'])

def validate(payload):
    if not isinstance(payload,dict):raise ValueError('Invalid session payload')
    if payload.get('schema')!=1 or payload.get('protection_state') not in ('IDLE','ACTIVE_MATCH','RECOVERY_PENDING'):
        raise ValueError('Unsupported session schema/state')
    if not isinstance(payload.get('written_wall'),(int,float)) or not math.isfinite(payload['written_wall']):raise ValueError('Invalid checkpoint time')
    if not isinstance(payload.get('context'),dict) or not isinstance(payload.get('delivery'),dict):raise ValueError('Invalid recovery metadata')
    engine=payload.get('engine')
    if not isinstance(engine,dict) or type(engine.get('running')) is not bool:raise ValueError('Invalid engine state')
    if not isinstance(engine.get('elapsed'),(int,float)) or not math.isfinite(engine['elapsed']) or not 0<=engine['elapsed']<=86400:raise ValueError('Invalid clock')
    if not isinstance(engine.get('generation'),int) or engine['generation']<0:raise ValueError('Invalid generation')
    if not isinstance(engine.get('status'),dict) or not isinstance(engine.get('completed'),dict) or not isinstance(engine.get('logs'),list):raise ValueError('Invalid timeline')
    valid_status={'pending','prompted','completed','skipped','missed','delivery_uncertain','missed_during_interruption'}
    if not set(engine['status'].values())<=valid_status:raise ValueError('Invalid milestone state')
    if not set(payload['delivery'].values())<={'submitted_before_dispatch','speech_started','speech_finished'}:raise ValueError('Invalid delivery ledger')
    if engine.get('mode') not in ('Ready','Coaching','Ended','Anti-Freeze','Paused coaching','Persistence failure'):raise ValueError('Invalid coaching mode')
    if not isinstance(engine.get('message'),str):raise ValueError('Invalid coaching message')
    if payload.get('build'):
        build=unpack_build(payload['build'])
        if digest(payload['build'])!=payload['build_version']:raise ValueError('Build version mismatch')
        if set(payload['engine']['status'])!={s.id for s in build.steps}:raise ValueError('Timeline state mismatch')
        ids={s.id for s in build.steps}
        if not set(payload['engine']['completed'])<=ids or not set(payload['delivery'])<=ids:raise ValueError('Unknown saved milestone')
        if payload['engine']['current'] is not None and payload['engine']['current'] not in ids:raise ValueError('Unknown current milestone')
        if any(not isinstance(v,(int,float)) or not math.isfinite(v) or v<0 for v in engine['completed'].values()):raise ValueError('Invalid acknowledgement clock')
    elif engine['running'] or engine['status'] or payload['delivery']:raise ValueError('Missing saved build')
    return payload

def read_checkpoint(path):
    path=Path(path)
    if not path.exists():return None
    if path.stat().st_size>5_000_000:raise ValueError('Session file exceeds bound')
    envelope=json.loads(path.read_text(encoding='utf-8'))
    if digest(envelope['payload'])!=envelope['sha256']:raise ValueError('Session checksum mismatch')
    return validate(envelope['payload'])

def atomic_checkpoint(path,payload):
    validate(payload);path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    data=canonical({'payload':payload,'sha256':digest(payload)})
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('xb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if temporary.exists():temporary.unlink()

class Session:
    def __init__(self,folder,engine,wall=time.time):
        self.folder=Path(folder);self.path=self.folder/'reports/live-session.json';self.engine=engine;self.wall=wall
        self.lease=Lease(self.folder/'reports/control.lock');self.protected=False
        self.context={};self.ledger={};self.session_id=uuid.uuid4().hex;self.samples=[];self.pending=None
        self.read_error=None;self.authorised_end=False
        try:self.pending=read_checkpoint(self.path)
        except (ValueError,KeyError,TypeError,OSError):
            logging.getLogger('zhcoach.session').exception('invalid_checkpoint_recovery_blocked');self.read_error=True
        if self.read_error or self.pending and self.pending['protection_state']!='IDLE':
            self.lease.acquire();self.protected=True
        else:self.pending=None
        engine.checkpoint=self.save
        engine.end_authorizer=lambda:self.authorised_end
    def require_idle(self,operation):
        if self.protected or self.engine.running:raise ProtectedOperation(operation+' blocked: ACTIVE_MATCH / recovery unresolved')
    def protect_signal(self):
        if not self.protected:self.lease.acquire();self.protected=True;self.save()
    @serial
    def bind(self,fields,game):
        if not self.protected:self.lease.acquire();self.protected=True
        self.context={'fields':dict(fields),'game':game,'match_start_wall':self.wall(),'last_verified_clock':None}
        self.session_id=uuid.uuid4().hex;self.ledger={}
        self.authorised_end=False
    @serial
    def save(self):
        if self.pending or self.read_error:return  # Never overwrite unresolved saved active state with boot-time Ready.
        # A reset/unload retires the old timeline and its dispatch ledger together.
        if not self.engine.running and self.engine.mode=='Ready':self.ledger={}
        if self.engine.running and not self.protected:self.lease.acquire();self.protected=True
        build=pack_build(self.engine.build) if self.engine.build else None
        snapshot=self.engine.snapshot();snapshot.pop('next',None)
        snapshot.update(running=self.engine.running,generation=self.engine.generation)
        payload={'schema':1,'session_id':self.session_id,'written_wall':self.wall(),
                 'protection_state':'ACTIVE_MATCH' if self.protected else 'IDLE',
                 'context':self.context,'build':build,'build_id':self.engine.build.metadata.get('opening_id',self.engine.build.name) if build else None,
                 'build_version':digest(build) if build else None,'engine':snapshot,'delivery':self.ledger}
        try:atomic_checkpoint(self.path,payload)
        except Exception:
            self.engine.mode='Persistence failure'
            self.engine.message='Coaching paused: session checkpoint could not be saved.'
            logging.getLogger('zhcoach.session').exception('checkpoint_failed_coaching_paused')
            raise
        logging.getLogger('zhcoach.session').info('checkpoint state=%s id=%s elapsed=%.3f',payload['protection_state'],self.session_id,snapshot['elapsed'])
    @serial
    def submitted(self,step_id):
        self.ledger[step_id]='submitted_before_dispatch';self.save()
    @serial
    def delivery(self,step_id,state):
        if step_id:self.ledger[step_id]=state;self.save()
    @serial
    def clock_observed(self,elapsed):
        if self.context.get('last_verified_clock') is None:self.context['match_start_wall']=self.wall()-elapsed
        self.context['last_verified_clock']=elapsed;self.context['clock_wall']=self.wall()
        self.save()
    @serial
    def idle_verified(self,reason):
        self.authorised_end=True
        if self.engine.running:self.engine.end()
        self.pending=None;self.read_error=None;self.protected=False;self.samples=[]
        try:self.save()
        except Exception:
            self.protected=True;self.authorised_end=False
            raise
        self.lease.release()
        self.authorised_end=False
        logging.getLogger('zhcoach.session').info('idle_verified reason=%s',reason)
    @serial
    def recovery_observation(self,event):
        if not self.pending and not self.read_error:return None
        if event.get('idle_evidence'):
            self.idle_verified(event['idle_evidence']);return 'ended'
        saved=self.pending
        if not saved or not saved.get('build') or not saved['engine'].get('running'):return None
        if saved['context'].get('continuity_denied'):return None
        if event.get('captured_monotonic') is not None and not 0<=time.monotonic()-event['captured_monotonic']<=5:
            self.samples=[];return None
        game=event.get('game_identity');elapsed=event.get('elapsed');old_game=saved['context'].get('game')
        if event.get('fields') or event.get('end') or game and old_game and game!=old_game:
            saved['context']['continuity_denied']=True
            saved['protection_state']='RECOVERY_PENDING';atomic_checkpoint(self.path,saved)
            self.samples=[];return None
        if game!=old_game or not game or elapsed is None:
            self.samples=[];return None
        gap=self.wall()-saved['written_wall'];old=saved['context'].get('last_verified_clock')
        clock_gap=self.wall()-saved['context'].get('clock_wall',saved['written_wall'])
        if old is None or not 0<=gap<=120 or not 0<=clock_gap<=120 or not max(old-1,old+clock_gap-5)<=elapsed<=old+clock_gap+5:
            self.samples=[];return None
        if self.samples and not 0<elapsed-self.samples[-1]<=5:self.samples=[]
        self.samples.append(elapsed)
        if len(self.samples)<2:return None
        return {'saved':saved,'elapsed':elapsed,'build':unpack_build(saved['build'])}
    @serial
    def recover(self,verified):
        saved=verified['saved'];build=verified['build'];elapsed=verified['elapsed']
        state=saved['engine'];status=dict(state['status'])
        for s in build.steps:
            if status[s.id] in ('completed','skipped'):continue
            if saved['delivery'].get(s.id) in ('submitted_before_dispatch','speech_started'):status[s.id]='delivery_uncertain'
            elif saved['delivery'].get(s.id)=='speech_finished':status[s.id]='prompted'
            elif status[s.id] in ('pending','prompted') and s.at-s.lead<=elapsed:
                status[s.id]='missed_during_interruption'
            elif status[s.id]=='prompted' and not saved['delivery'].get(s.id):status[s.id]='pending'
        self.context=saved['context'];self.ledger=saved['delivery'];self.session_id=saved['session_id']
        self.engine.restore(build,state,elapsed,status)
        if self.engine.current and status[self.engine.current] in ('delivery_uncertain','missed_during_interruption'):
            self.engine.current=None
            self.engine.message='Session recovered; upcoming timed instructions continue. Expired or uncertain cues were not replayed.'
        self.pending=None;self.read_error=None;self.authorised_end=False
        self.clock_observed(elapsed)
        logging.getLogger('zhcoach.session').info('recovery_verified id=%s elapsed=%.3f status=%s',self.session_id,elapsed,status)
