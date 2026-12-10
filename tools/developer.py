"""Packaging holds the same lifetime lease as a protected coaching session."""
import argparse,shutil,subprocess,sys,os,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from zhcoach.safety import DevelopmentGate

def main():
    parser=argparse.ArgumentParser();parser.add_argument('operation',choices=['build','check','launch'])
    args=parser.parse_args()
    with DevelopmentGate(ROOT,args.operation):
        if args.operation=='check':print('Verified idle: development gate acquired.');return
        if args.operation=='launch':
            from zhcoach.safety import Lease
            instance=Lease(ROOT/'reports/instance.lock');instance.acquire();instance.release()
            log=ROOT/'logs/application.jsonl';offset=log.stat().st_size if log.exists() else 0
            process=subprocess.Popen([os.environ['COMSPEC'],'/c',str(ROOT/'Start Coach.cmd')],cwd=ROOT,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            deadline=time.monotonic()+60
            while time.monotonic()<deadline:
                if log.exists():
                    with log.open('r',encoding='utf-8') as stream:
                        stream.seek(offset);output=stream.read()
                    if 'application_ready pid=' in output:
                        print('Coach ready through Start Coach.cmd; idle launch gate released.');return
                    if 'startup_failed' in output:raise RuntimeError('Coach startup failed; inspect application log')
                time.sleep(.5)
            raise RuntimeError('Coach readiness not verified within 60 seconds. Process left untouched; inspect logs.')
        subprocess.run([sys.executable,'-m','PyInstaller','--noconfirm','--clean','--windowed','--onedir',
                        '--name','Zero Hour Coach','--paths','src','--collect-all','winrt',
                        '--collect-all','rapidocr','--collect-all','onnxruntime',
                        '--hidden-import','win32com.client','--hidden-import','pythoncom','--hidden-import','win32timezone','src/main.py'],cwd=ROOT,check=True)
        target=ROOT/'dist/Zero Hour Coach'
        for name in ('config','build_orders','docs','data'):shutil.copytree(ROOT/name,target/name,dirs_exist_ok=True)
        shutil.copy2(ROOT/'README.md',target/'README.md')

if __name__=='__main__':main()
