"""Bounded snapshots of verified public surfaces; never activate a window."""
import hashlib,json,logging,time,uuid
from pathlib import Path

class PublicEvidence:
    LIMITS={'queue':1,'matchfound':1,'loading':3,'opening':2,'result':1,'setup':1}
    def __init__(self,folder):
        self.folder=Path(folder) if folder else None
        self.episode=uuid.uuid4().hex[:12];self.counts={};self.last_kind=None;self.last_at={};self.entries=[]
    def record(self,kind,frame,recognised,trace,player_name,elapsed):
        if not self.folder or kind not in self.LIMITS:return None
        if kind=='queue' and self.last_kind not in (None,'queue','matchfound'):
            self.episode=uuid.uuid4().hex[:12];self.counts={};self.last_at={};self.entries=[]
        self.last_kind=kind;now=time.monotonic()
        if self.counts.get(kind,0)>=self.LIMITS[kind] or now-self.last_at.get(kind,-100)<1:return None
        folder=self.folder/'captures'/self.episode;folder.mkdir(parents=True,exist_ok=True)
        path=folder/f"{trace['trace_id']}-{trace['capture_id']:06d}-{kind}.jpg"
        frame.save(path,quality=90)
        entry={'kind':kind,'player_name':player_name,'trace':dict(trace),'captured_wall':time.time(),
               'elapsed':elapsed,'image':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
               'ocr':recognised}
        metadata=path.with_suffix('.json');metadata.write_text(json.dumps(entry,indent=2),encoding='utf-8')
        self.entries.append({k:entry[k] for k in ('kind','trace','captured_wall','elapsed','image','sha256')})
        temporary=folder/'manifest.tmp';temporary.write_text(json.dumps(self.entries,indent=2),encoding='utf-8');temporary.replace(folder/'manifest.json')
        self.counts[kind]=self.counts.get(kind,0)+1;self.last_at[kind]=now
        logging.getLogger('zhcoach.detection').info('public_capture_saved kind=%s image=%s trace=%s capture=%s',kind,path,trace['trace_id'],trace['capture_id'])
        return path
