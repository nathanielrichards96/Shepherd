"""Bounded background events and read-only Windows focus/performance diagnostics."""
import logging
import os
import queue
import threading
import time
from collections import deque


class EventBuffer:
    def __init__(self,capacity=128):
        self.items=deque();self.capacity=capacity;self.lock=threading.Lock()
    def put(self,event):
        with self.lock:
            if event.get('kind')=='detection':
                # Replace only routine observations; lifecycle transitions are retained.
                if not any(event.get(k) for k in ('start','end','identified')):
                    self.items=deque(e for e in self.items if e.get('kind')!='detection' or
                                     any(e.get(k) for k in ('start','end','identified')))
            if len(self.items)>=self.capacity:
                self.items.popleft()
                logging.getLogger('zhcoach.background').warning('event_buffer_capacity_reached')
            self.items.append(event)
    def get_nowait(self):
        with self.lock:
            if not self.items:raise queue.Empty
            return self.items.popleft()
    def qsize(self):
        with self.lock:return len(self.items)


class PlanPreparer:
    """One latest request, pre-indexed source rows, in-memory plan conversion."""
    def __init__(self,rows,folder,events):
        from .stats import map_identity
        self.events=events;self.folder=folder;self.requests=queue.Queue(maxsize=1);self.stop=threading.Event();self.index={};self.pair_index={}
        for row in rows:
            self.index.setdefault((row['own'],row['enemy'],map_identity(row['example']['map'])),[]).append(row)
            self.pair_index.setdefault((row['own'],row['enemy']),[]).append(row)
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def request(self,token,fields,lead,trace=None):
        try:self.requests.get_nowait()
        except queue.Empty:pass
        self.requests.put_nowait((token,dict(fields),lead,trace))
    def close(self):self.stop.set()
    def run(self):
        from .stats import coaching_candidates,export_plan
        from .library import parse_build
        while not self.stop.is_set():
            try:token,fields,lead,trace=self.requests.get(timeout=.2)
            except queue.Empty:continue
            started=time.monotonic()
            try:
                # The army pairing determines the build. Observed map metadata
                # remains context, never a prerequisite or an eligibility filter.
                rows=self.pair_index.get((fields['own'],fields['enemy']),[])
                rows=[r for r in rows if r['level']=='high']
                candidates=coaching_candidates(rows,fields['own'],fields['enemy'],'high')
                build=None;text=None;row=None;rejections=[]
                for index,candidate in enumerate(candidates):
                    try:
                        candidate_text=export_plan(candidate,self.folder/'build_orders',fields['map'],lead,return_text=True)
                        candidate_build=parse_build(self.folder/'build_orders'/'background-source.md',text=candidate_text)
                        if not candidate_build.steps:raise ValueError('Recorded example has no timed instructions')
                    except (ValueError,KeyError,TypeError,IndexError,OverflowError) as error:
                        rejections.append({'catalog':candidate['example'].get('match'),'reason':str(error)})
                        logging.getLogger('zhcoach.preparation').warning('recorded_candidate_rejected catalog=%s reason=%s',candidate['example'].get('match'),error)
                        continue
                    row=candidate;build=candidate_build;text=candidate_text
                    build.metadata.update(selection_basis='army-pair-only',selected_candidate_rank=index+1,
                        candidate_rejections=rejections,backup_candidates=[{
                            'player':r['example'].get('player'),'source':r['example'].get('source'),
                            'catalog':r['example'].get('match'),'map':r['example'].get('map'),
                            'level':r['level'],'results':r['results'],'wins':r['wins']}
                            for r in candidates[index+1:]])
                    break
                from .trace import record
                record('build_order_selection',trace,token=token,fields=fields,candidate_count=len(rows),
                       scope='matchup-reference',
                       candidate_rejections=rejections,selected_candidate_rank=build.metadata.get('selected_candidate_rank') if build else None,
                       backup_count=len(build.metadata.get('backup_candidates',[])) if build else 0,
                       reference_map=row['example']['map'] if row else None,
                       opening_id=build.metadata.get('opening_id') if build else None,
                       source_catalog=build.metadata.get('example',{}).get('match') if build else None,
                       level='high',wins=row['wins'] if row else None,results=row['results'] if row else None,
                       site_supported=row.get('site_supported',False) if row else None,
                       selection_policy=row.get('selection_policy') if row else None,
                       steps=len(build.steps) if build else 0,preparation_ms=(time.monotonic()-started)*1000)
                self.events.put({'kind':'prepared_plan','token':token,'fields':fields,'build':build,'text':text,'trace':trace})
                logging.getLogger('zhcoach.preparation').info('background_plan_ready token=%s matchup=%s/%s map=%s build=%s preparation_ms=%.2f',
                    token,fields['own'],fields['enemy'],fields['map'],build.name if build else None,(time.monotonic()-started)*1000)
            except Exception:
                logging.getLogger('zhcoach.preparation').exception('background_plan_failed')
                self.events.put({'kind':'prepared_plan','token':token,'fields':fields,'build':None})


class GlobalHotkeys:
    """Reserved Ctrl+Alt combinations; never activate a window or inject game input."""
    def __init__(self,keys,events):
        self.keys=dict(keys);self.events=events;self.stop=threading.Event()
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def close(self):self.stop.set()
    def run(self):
        import ctypes
        from ctypes import wintypes
        user=ctypes.windll.user32;registered={};message=wintypes.MSG()
        try:
            for identifier,(command,key) in enumerate(self.keys.items(),1):
                if command=='ptt':continue  # Hold-to-talk remains separate from action hotkeys.
                virtual={f'F{i}':0x6f+i for i in range(1,13)}.get(key)
                if virtual and user.RegisterHotKey(None,identifier,0x0001|0x0002|0x4000,virtual):registered[identifier]=command
                else:
                    logging.getLogger('zhcoach.hotkeys').warning('hotkey_unavailable command=%s combo=Ctrl+Alt+%s',command,key)
                    self.events.put({'kind':'hotkey_error','text':f'Ctrl+Alt+{key} unavailable for {command}.'})
            while not self.stop.wait(.02):
                while user.PeekMessageW(ctypes.byref(message),None,0,0,1):
                    if message.message==0x0312 and message.wParam in registered:
                        command=registered[message.wParam]
                        self.events.put({'kind':'hotkey','command':command})
                        logging.getLogger('zhcoach.hotkeys').info('global_hotkey command=%s',command)
        finally:
            for identifier in registered:user.UnregisterHotKey(None,identifier)


def process_metrics(pid):
    import ctypes
    from ctypes import wintypes
    class Memory(ctypes.Structure):
        _fields_=[('cb',wintypes.DWORD),('PageFaultCount',wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in
            ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage',
             'QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage')]
    kernel=ctypes.windll.kernel32
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.OpenProcess(0x410,False,pid)
    if not handle:return 0,0
    try:
        times=[wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle,*(ctypes.byref(t) for t in times)):return 0,0
        cpu=sum((t.dwHighDateTime<<32)+t.dwLowDateTime for t in times[2:])/10_000_000
        memory=Memory();memory.cb=ctypes.sizeof(memory)
        ctypes.windll.psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.c_void_p,wintypes.DWORD]
        ctypes.windll.psapi.GetProcessMemoryInfo(handle,ctypes.byref(memory),memory.cb)
        return cpu,memory.WorkingSetSize
    finally:kernel.CloseHandle(handle)


class FocusMonitor:
    def __init__(self,child_pids=lambda:[]):
        self.child_pids=child_pids;self.stop=threading.Event();self.game_foreground=False
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def close(self):self.stop.set()
    def run(self):
        import win32gui
        from .windows import is_game_window
        logger=logging.getLogger('zhcoach.focus');last=None;last_sample=time.monotonic();last_cpu={}
        while not self.stop.wait(.05):
            hwnd=win32gui.GetForegroundWindow();title=win32gui.GetWindowText(hwnd)
            self.game_foreground=is_game_window(hwnd)
            if hwnd!=last:
                label=title if self.game_foreground or title.startswith(('Zero Hour Coach','Shepherd')) else 'Other application'
                logger.info('foreground_changed hwnd=%s title=%s game=%s monotonic=%.6f',hwnd,label,self.game_foreground,time.monotonic())
                last=hwnd
            now=time.monotonic()
            if now-last_sample>=5:
                cpu_total=0;memory=0
                for pid in [os.getpid()]+list(self.child_pids()):
                    cpu,rss=process_metrics(pid);memory+=rss
                    if pid in last_cpu:cpu_total+=max(0,cpu-last_cpu[pid])
                    last_cpu[pid]=cpu
                logger.info('performance cpu_one_core_percent=%.2f working_set_mb=%.2f sample_seconds=%.2f game_foreground=%s',
                            100*cpu_total/(now-last_sample),memory/1048576,now-last_sample,self.game_foreground)
                last_sample=now
