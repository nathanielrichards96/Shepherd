"""Manual-launch feedback and focus-safe single-instance notification."""
import hashlib
import logging


def show_event(folder):
    import win32event
    identity=hashlib.sha256(str(folder.resolve()).casefold().encode()).hexdigest()[:24]
    return win32event.CreateEvent(None,False,False,'Local\\ZeroHourCoachShow-'+identity)


def service_show_request(root,session,event):
    import win32event
    from .safety import game_process_present
    from .windows import prevent_activation
    if win32event.WaitForSingleObject(event,0)!=win32event.WAIT_OBJECT_0:return
    if session.protected or game_process_present():
        logging.getLogger('zhcoach.runtime').info('manual_show_deferred_game_or_recovery_protected')
        return
    prevent_activation(root,False)
    root.deiconify();root.lift();root.focus_force()
    logging.getLogger('zhcoach.runtime').info('manual_show_existing_window')


def loading_notice(root,folder):
    from .safety import game_process_present
    from .session import read_checkpoint
    try:
        saved=read_checkpoint(folder/'reports/live-session.json')
        if game_process_present() or (saved and saved['protection_state']!='IDLE'):return None
    except Exception:
        return None  # Uncertain recovery never opens a new foreground window.
    import tkinter as tk
    from .branding import app_name,author
    name=app_name(folder);credit=author(folder)
    bg,accent,fg,muted='#101820','#58d8bc','#ecf4f7','#98adbb'
    notice=tk.Toplevel(root);notice.title('Starting '+name)
    notice.configure(bg=bg);notice.resizable(False,False)
    portrait=load_portrait(folder,scale=1.25)
    if portrait:
        # The player's own image (dropped in, or Sheppard's frame from their own C&C install).
        notice.portrait=portrait
        tk.Label(notice,image=portrait,bg=bg,bd=0).pack(padx=40,pady=(18,0))
    else:
        art=tk.Canvas(notice,width=480,height=96,bg=bg,highlightthickness=0);art.pack(pady=(14,0))
        # Original mark: a shepherd's crook inside a radar ring.
        art.create_oval(196,6,284,94,outline='#22414a',width=2)
        art.create_oval(214,24,266,76,outline='#1a333b',width=1)
        art.create_line(240,88,240,38,fill=accent,width=5,capstyle='round')
        art.create_arc(240,18,272,50,start=0,extent=180,style='arc',outline=accent,width=5)
        art.create_line(272,34,272,44,fill=accent,width=5,capstyle='round')
    tk.Label(notice,text=' '.join(name.upper()),font=('Segoe UI Semibold',18),bg=bg,fg=accent).pack(pady=(6,2))
    tk.Label(notice,text='Loading your build-order library...',
             bg=bg,fg=fg).pack()
    tk.Label(notice,text='Zero Hour build-order coach'+(f'  ·  by {credit}' if credit else ''),bg=bg,fg=muted,font=('Segoe UI',8)).pack(pady=(4,16),padx=40)
    notice.protocol('WM_DELETE_WINDOW',lambda:None)
    notice.update()
    import threading
    # Lookup/first-time extraction runs off the UI thread: the intro never delays startup.
    threading.Thread(target=play_intro,args=(folder,),daemon=True,name='intro').start()
    return notice


def read_settings(folder):
    import json
    settings={}
    for name in ('default.json','user.json'):
        try:settings.update(json.loads((folder/'config'/name).read_text(encoding='utf-8')))
        except (OSError,ValueError):pass
    return settings


def load_portrait(folder,scale=1.0,size=None):
    """Tk image of the player's portrait, or None. Never raises."""
    try:
        from PIL import Image,ImageTk
        from .intro import find_portrait
        path=find_portrait(folder,read_settings(folder))
        if path is None:return None
        image=Image.open(path).convert('RGB')
        if size:image.thumbnail(size)
        elif scale!=1.0:image=image.resize((round(image.width*scale),round(image.height*scale)),Image.LANCZOS)
        return ImageTk.PhotoImage(image)
    except Exception:
        logging.getLogger('zhcoach.intro').warning('portrait_unavailable',exc_info=True)
        return None


def play_intro(folder):
    """Play the player's own intro clip, if this PC has one. Startup never waits or fails on it."""
    from .intro import Player,find_clip
    clip=find_clip(folder,read_settings(folder))
    if clip is None:
        logging.getLogger('zhcoach.intro').info('intro_none_found splash_only')
        return None
    player=Player()
    return player if player.play(clip) else None


def finish_startup(root,session,notice=None):
    """Recheck after library loading: the game may have opened meanwhile."""
    from .safety import game_process_present
    from .windows import prevent_activation
    prevent_activation(root,True)
    if notice:notice.destroy()
    if session.protected or game_process_present():
        root.withdraw()
        logging.getLogger('zhcoach.runtime').info('startup_hidden_game_or_recovery_protected')
        return False
    root.deiconify()
    logging.getLogger('zhcoach.runtime').info('startup_shown_without_activation')
    return True
