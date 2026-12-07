"""Packaged integration checks without game access or microphone activation."""
import json
from pathlib import Path
import queue
import shutil
import tempfile
import tkinter as tk
from .app import App, app_folder
from .voice import Voice
from .ocr import read_image


def run(output):
    result = {}
    voice = None
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            folder=Path(temporary)
            for name in ('config','build_orders','data'):
                shutil.copytree(app_folder()/name,folder/name)
            root=tk.Tk();app=App(root,folder,helpers=False)
            try:
                root.update()
                app.own.set('USA');app.enemy.set('GLA');app.stats_scope.set('All maps')
                app.compare_stats()
                assert app.stats_rows
                # Overlay changes are refused once a practice run protects the session: show it first.
                app.overlay_on.set(True);app.toggle_overlay();root.update()
                assert app.overlay.attributes('-topmost')
                app.practice_stats();app.action('start');app.engine.sync(app.engine.build.steps[0].at);app.engine.tick();app.action('done')
                assert len(app.engine.completed)==1
                app.action('end');app.report()
                assert list((folder/'reports').glob('report-*.md'))
                result['desktop_timer_overlay_stats_report']='passed'
            finally:
                # The practice run protects the session; release it as a verified idle so close() and cleanup proceed.
                try:app.session.idle_verified('self-test complete')
                except Exception:app.session.lease.release()
                app.close()
            events=queue.Queue();voice=Voice(None,events)
            event=events.get(timeout=15)
            assert event['kind']=='devices',event
            voice.send('configure',device=-1,phrases=['Coach done','Coach what next'])
            event=events.get(timeout=15)
            assert event['kind']=='ready',event
            result['offline_speech_grammar']='passed (microphone inactive)'
            voice.close();voice=None
            from PIL import Image,ImageDraw,ImageFont
            sample=Image.new('RGB',(620,95),'white')
            font=ImageFont.truetype(r'C:\Windows\Fonts\arial.ttf',30)
            ImageDraw.Draw(sample).text((12,15),'USA Air Force General',fill='black',font=font)
            image=folder/'ocr.png';sample.save(image)
            text=read_image(None,image)['text']
            assert 'USA Air Force' in text,text
            result['windows_ocr']='passed'
        result['success']=True
    except Exception as error:
        result['success']=False;result['error']=str(error)
    finally:
        if voice:voice.close()
    Path(output).write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result['success']
