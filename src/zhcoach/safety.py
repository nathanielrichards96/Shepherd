"""Fail-closed interprocess gates for coaching and developer operations."""
import json,os,time
from pathlib import Path

class ProtectedOperation(RuntimeError):pass

class Lease:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True);self.file=None
    def acquire(self):
        if self.file:return
        stream=self.path.open('a+b');stream.seek(0)
        if self.path.stat().st_size==0:stream.write(b'0');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:
            stream.close();raise ProtectedOperation('Protected session or operation owns '+str(self.path)) from error
        self.file=stream
    def release(self):
        if not self.file:return
        self.file.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1)
        self.file.close();self.file=None

def game_identity():
    """OS metadata only: window, process ID and process creation time."""
    if os.name!='nt':return None
    import win32process,win32api,pywintypes
    from .windows import find_game_window,process_image
    hwnd=find_game_window()
    if not hwnd:return None
    try:
        _,pid=win32process.GetWindowThreadProcessId(hwnd)
        if not pid:return None
        handle=win32api.OpenProcess(0x1000,False,pid)
        try:created=str(win32process.GetProcessTimes(handle)['CreationTime'])
        finally:handle.Close()
        image=process_image(pid)
        if not image:return None
        _,current_pid=win32process.GetWindowThreadProcessId(hwnd)
        if current_pid!=pid:return None
        return {'pid':pid,'created':created,'hwnd':hwnd,'image':image}
    except pywintypes.error as error:
        # A window/process can disappear between enumeration and OpenProcess.
        # Unknown identity is NOT evidence that a protected match has ended.
        if error.winerror not in (5,6,87,1168,1400):raise
        return None

def game_process_present():
    if os.name!='nt':return False
    import win32process
    from .windows import process_image,GAME_EXECUTABLES
    return any(Path(image).name.casefold() in GAME_EXECUTABLES
               for pid in win32process.EnumProcesses() if (image:=process_image(pid)))

class DevelopmentGate:
    def __init__(self,folder,operation,game_probe=game_process_present):
        self.folder=Path(folder);self.operation=operation;self.game_probe=game_probe
        self.lease=Lease(self.folder/'reports/control.lock')
    def __enter__(self):
        self.lease.acquire()
        try:
            from .session import read_checkpoint
            saved=read_checkpoint(self.folder/'reports/live-session.json')
            if saved and saved['protection_state']!='IDLE':
                raise ProtectedOperation('Deferred '+self.operation+': '+saved['protection_state'])
            if self.game_probe():
                raise ProtectedOperation('Deferred '+self.operation+': game process exists; idle cannot be established safely')
        except BaseException:
            self.lease.release();raise
        return self
    def __exit__(self,*args):self.lease.release()

def guard_script(folder,operation):
    """Hold the gate for a whole directly invoked developer/test script."""
    import atexit
    gate=DevelopmentGate(folder,operation);gate.__enter__()
    atexit.register(gate.__exit__,None,None,None)
    return gate
