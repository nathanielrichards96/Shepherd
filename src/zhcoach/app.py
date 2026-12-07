import json
import logging
import os
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .library import ARMIES, UNKNOWN, load_library, seconds, parse_build
from .engine import CoachEngine
from .safety import ProtectedOperation
from .commands import route, phrases
from .detection import army_candidate, map_candidate
from .replay import parse_replay
from .storage import Store
from .voice import Voice
from .windows import click_through, key_held, prevent_activation, game_foreground
from .stats import load_stats, rank_candidates, export_plan, recommended_candidate, map_identity, coaching_rows, unit_reference_rows,recording_priority,COACHING_POLICY

BG, PANEL, FG, MUTED, ACCENT = '#101820', '#192630', '#ecf4f7', '#98adbb', '#58d8bc'


def app_folder():
    return Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]


def fmt(value):
    return f'{int(value)//60:02d}:{int(value)%60:02d}'


class App:
    def __init__(self, root, folder=None, helpers=True):
        self.root, self.folder = root, folder or app_folder()
        from .branding import app_name
        self.app_name = app_name(self.folder)
        self.root.title(self.app_name)
        self.root.geometry('1000x790')
        self.root.minsize(850, 680)
        self.root.configure(bg=BG)
        from .background import EventBuffer,PlanPreparer,FocusMonitor
        self.engine, self.events = CoachEngine(), EventBuffer()
        from .session import Session
        self.session=Session(self.folder,self.engine)
        self.active_settings=None
        self.background_selection=False;self.preparation_token=0;self.pending_start=None;self.preparing_fields=None;self.prepared_fields=None;self.background_text=None
        self.unknown_notice=None
        self.auto_trace={}
        self.reference_announcement=None
        self.stop = threading.Event()
        self.store = Store(self.folder / 'reports')
        self.settings = json.loads((self.folder / 'config/default.json').read_text())
        self.settings_path = self.folder / 'config/user.json'
        if self.settings_path.exists():
            try:
                self.settings.update(json.loads(self.settings_path.read_text()))
            except (ValueError, OSError):
                logging.getLogger('zhcoach.settings').warning('invalid_user_settings',exc_info=True)
        self.settings['hotkeys'].setdefault('resync','F11')
        self.voice_status = 'Microphone off · audio off'
        self.devices, self.voice_names = [], []
        self.voice_configured = False
        self.ptt_down = False
        self.key_previous = {}
        self.builds, self.errors = load_library(self.folder / 'build_orders')
        (self.folder/'logs').mkdir(exist_ok=True)
        try:
            from .catalog_cache import load_validated_stats
            self.stats,self.data_validation=load_validated_stats(self.folder)
            (self.folder/'logs/data-validation.json').write_text(json.dumps(self.data_validation,indent=2),encoding='utf-8')
            logging.getLogger('zhcoach.data').info('dataset_validated %s',self.data_validation)
        except (OSError,ValueError,KeyError,TypeError) as error:
            logging.getLogger('zhcoach.data').exception('dataset_load_failed')
            self.stats={'rows':[],'games':0,'stamp':'LOAD FAILED'}
            self.data_validation={'error':str(error)}
        from .replay_openings import load_replay_rows
        replay_rows=load_replay_rows(self.folder)
        if replay_rows:self.stats={**self.stats,'rows':replay_rows+list(self.stats['rows'])}
        self.own, self.enemy = tk.StringVar(value=UNKNOWN), tk.StringVar(value=UNKNOWN)
        self.map = tk.StringVar(value=UNKNOWN)
        self.position = tk.StringVar(value=UNKNOWN)
        self.known_maps = [UNKNOWN, 'Battle Plan', 'Snowy Drought', 'Egyptian Oasis', 'Tournament Desert', 'Vendetta', 'Tremble', 'Thermopylae', 'Yota Arena', 'Koujou', 'Sakura Forest']
        self.known_maps = list(dict.fromkeys(self.known_maps + self.stats.get('maps', [])))
        self.profile = tk.StringVar()
        self.watcher = None
        self.preparer=PlanPreparer(self.stats['rows'],self.folder,self.events)
        self.focus_monitor=FocusMonitor(lambda:[self.watcher.local_ocr.process.pid] if self.watcher and self.watcher.local_ocr else []) if helpers and os.name=='nt' else None
        self.auto_enabled = tk.BooleanVar(value=self.settings.get('auto_detection',True) and helpers)
        self.player_name = tk.StringVar(value=self.settings.get('detection_player_name',''))
        self.pending_detection_settings = None
        self.identity_status = tk.StringVar(value='Active player name: '+self.player_name.get())
        self.detection_status = tk.StringVar(value='Idle')
        self.plan_explicit = False
        self.match_signature = None
        self.output = tk.BooleanVar(value=self.settings['speech_output'])
        self.mic_on = tk.BooleanVar(value=self.settings['microphone_enabled'])
        self.overlay_on, self.through = tk.BooleanVar(), tk.BooleanVar()
        self.mic_choice = tk.StringVar(value='System default')
        self.wake = tk.StringVar(value=self.settings['wake_phrase'])
        self.volume = tk.IntVar(value=self.settings['volume'])
        self.lead_seconds = tk.IntVar(value=self.settings.get('lead_seconds',3))
        self.speech_rate = tk.IntVar(value=self.settings.get('speech_rate',0))
        self.opacity = tk.DoubleVar(value=self.settings['overlay_opacity'])
        # Personal notes are spoken only (on-screen notes distract mid-game), opt-in.
        self.speak_notes = tk.BooleanVar(value=bool(self.settings.get('speak_my_notes', False)))
        self.note_tips = {}
        try:
            from .personal_notes import load_lessons
            notes_path = self.folder / 'config/personal-notes.json'
            self.lessons = load_lessons(notes_path) if notes_path.exists() else []
        except (OSError, ValueError, KeyError):
            logging.getLogger('zhcoach.notes').exception('personal_notes_unavailable')
            self.lessons = []
        self.overlay = None
        self.style()
        self.layout()
        from .background import GlobalHotkeys
        self.hotkeys=GlobalHotkeys({k:v.get() for k,v in self.hotkey_vars.items()},self.events) if helpers and os.name=='nt' else None
        self.match_after=None
        for variable in (self.own,self.enemy,self.map,self.position):
            variable.trace_add('write',self.selection_changed)
        from .logging_support import tk_handler
        tk_handler(self.root,self.notice)
        self.voice = Voice(None, self.events) if helpers else None
        self.filter_builds()
        if self.auto_enabled.get() or self.session.protected and helpers:
            self.configure_detection()
        if self.errors:
            self.notice.set('Library errors: ' + '; '.join(self.errors))
        # Persist the user's explicit microphone choice for hands-free sessions.
        if self.settings.get('microphone_enabled') and helpers:self.mic_on.set(True)
        threading.Thread(target=self.clock_loop, daemon=True).start()
        self.refresh_after=self.root.after(100, self.refresh)
        self.root.protocol('WM_DELETE_WINDOW', self.close)

    def style(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', background=BG, foreground=FG, font=('Segoe UI', 10))
        style.configure('TFrame', background=BG)
        style.configure('TLabel', background=BG)
        style.configure('TButton', background=PANEL, foreground=FG, padding=8)
        style.map('TButton', background=[('active', '#294452')])
        style.configure('TCombobox', fieldbackground=PANEL, background=PANEL, foreground=FG)
        style.map('TCombobox', fieldbackground=[('readonly', PANEL)], foreground=[('readonly', FG)])
        style.configure('TEntry', fieldbackground=PANEL, foreground=FG)
        style.configure('Vertical.TScrollbar', background=PANEL, troughcolor=BG, bordercolor=BG, arrowcolor=FG, lightcolor=PANEL, darkcolor=PANEL)
        style.map('Vertical.TScrollbar', background=[('active', '#294452')])
        style.configure('Treeview', background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=27)
        style.configure('Treeview.Heading', background='#294452', foreground=FG)
        style.configure('TNotebook', background=BG)
        style.configure('TNotebook.Tab', background=PANEL, padding=(15, 9))
        style.map('TNotebook.Tab', background=[('selected', '#294452')])

    def label(self, parent, text, size=10, color=FG, **kwargs):
        return tk.Label(parent, text=text, bg=BG, fg=color, font=('Segoe UI', size), **kwargs)

    def button(self, parent, label, callback):
        b = ttk.Button(parent, text=label, command=callback)
        b.pack(side='left', padx=3, pady=3)
        return b

    def scroll_page(self, book, title):
        """A notebook tab whose content scrolls when the window is smaller than it.
        The inner frame is never shorter than the visible area, so tables still stretch."""
        outer = ttk.Frame(book)
        canvas = tk.Canvas(outer, background=BG, highlightthickness=0, borderwidth=0)
        bar = ttk.Scrollbar(outer, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side='left', fill='both', expand=True)
        inner = ttk.Frame(canvas, padding=18)
        item = canvas.create_window(0, 0, window=inner, anchor='nw')
        def fit(event=None):
            needed = inner.winfo_reqheight(); visible = canvas.winfo_height()
            canvas.itemconfigure(item, width=canvas.winfo_width(), height=max(needed, visible))
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), max(needed, visible)))
            if needed > visible + 1:
                if not bar.winfo_ismapped():bar.pack(side='right', fill='y', before=canvas)
            else:
                if bar.winfo_ismapped():bar.pack_forget()
                canvas.yview_moveto(0)
        canvas.bind('<Configure>', fit); inner.bind('<Configure>', lambda e: fit())
        outer.canvas = canvas
        book.add(outer, text=title)
        return inner

    def wheel(self, event):
        """Mouse wheel scrolls the visible tab, unless the pointer is over a list/text that scrolls itself."""
        try:
            widget = self.root.winfo_containing(event.x_root, event.y_root)
            if widget is None or isinstance(widget, (tk.Text, ttk.Treeview, tk.Listbox)):return
            if str(widget).startswith(str(self.root)) and widget.winfo_toplevel() is not self.root:return
            outer = self.root.nametowidget(self.book.select())
            canvas = getattr(outer, 'canvas', None)
            if canvas and canvas.yview() != (0.0, 1.0):
                canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), 'units')
        except (tk.TclError, KeyError, AttributeError):
            pass

    def layout(self):
        header = ttk.Frame(self.root, padding=(24, 15))
        header.pack(fill='x')
        if self.app_name=='Zero Hour Coach':
            self.label(header, 'ZERO HOUR', 22, ACCENT).pack(side='left')
            self.label(header, '  COACH  /  PERSONAL TRAINING', 11, MUTED).pack(side='left', padx=8)
        else:
            self.label(header, self.app_name.upper(), 22, ACCENT).pack(side='left')
            self.label(header, '  ZERO HOUR BUILD-ORDER COACH', 11, MUTED).pack(side='left', padx=8)
        self.time_label = self.label(header, '00:00', 25)
        self.time_label.pack(side='right')
        book = ttk.Notebook(self.root)
        self.book = book
        book.pack(fill='both', expand=True, padx=20, pady=8)
        page = self.scroll_page
        coach, settings, review = page(book, 'Coach'), page(book, 'Voice & overlay'), page(book, 'Review & sources')
        evidence = page(book, 'Opening evidence')
        detection = page(book, 'Automatic detection')
        from .branding import author,support_url
        if author(self.folder) or support_url(self.folder):
            about=page(book,'About');self.about_layout(about)
        self.root.bind_all('<MouseWheel>', self.wheel, add='+')
        ttk.Checkbutton(detection,text='Watch visible game screens automatically',variable=self.auto_enabled,command=self.configure_detection).pack(anchor='w',pady=8)
        ttk.Label(detection,text='Your exact visible player name (one-time identity setting)').pack(anchor='w')
        ttk.Entry(detection,textvariable=self.player_name,width=40).pack(anchor='w',pady=6)
        self.button(detection,'Apply detection settings',self.configure_detection)
        ttk.Label(detection,textvariable=self.identity_status,wraplength=850).pack(anchor='w',pady=6)
        ttk.Label(detection,textvariable=self.detection_status,wraplength=850).pack(anchor='w',pady=12)
        ttk.Label(detection,text='Reads only pixels in the game window. Random armies stay Unknown.\nAutomatic start requires an identified public matchup and two increasing readings of the visible elapsed clock.\nHands-free fallback: enable the microphone before playing, report the matchup to Coach and say “start now”, or use your configured Ctrl+Alt start hotkey once the correct plan is ready.\nLoading-row association still requires live validation on your client layout.',wraplength=850).pack(anchor='w',pady=10)
        self.evidence_layout(evidence)
        self.match_fields = []
        selection = ttk.Frame(coach)
        selection.pack(fill='x')
        for column, (title, variable, values) in enumerate([('Your army', self.own, (UNKNOWN,)+ARMIES), ('Public enemy army', self.enemy, (UNKNOWN,)+ARMIES), ('Map', self.map, self.known_maps), ('Your position', self.position, [UNKNOWN, 'Top', 'Bottom', 'Left', 'Right', 'Top left', 'Top right', 'Bottom left', 'Bottom right'])]):
            frame = ttk.Frame(selection)
            frame.grid(row=0, column=column, sticky='ew', padx=4)
            selection.columnconfigure(column, weight=1)
            self.label(frame, title, color=MUTED).pack(anchor='w')
            box = ttk.Combobox(frame, textvariable=variable, values=values, width=19,
                               state='readonly' if column < 2 else 'normal')
            box.pack(fill='x', pady=5)
            box.bind('<<ComboboxSelected>>', lambda e: self.filter_builds())
            box.bind('<FocusOut>', lambda e: self.filter_builds())
            self.match_fields.append(box)
        self.provenance = tk.StringVar(value='Selection: manual · opponent Unknown until publicly identified')
        ttk.Label(coach, textvariable=self.provenance, foreground=MUTED).pack(anchor='w', pady=(4, 12))
        ttk.Label(coach,textvariable=self.detection_status,wraplength=850,foreground=MUTED).pack(anchor='w')
        plan_line = ttk.Frame(coach)
        plan_line.pack(fill='x')
        ttk.Label(plan_line, text='Training plan').pack(side='left', padx=(0, 10))
        self.plan_box = ttk.Combobox(plan_line, textvariable=self.profile, state='readonly')
        self.plan_box.pack(side='left', fill='x', expand=True)
        self.plan_box.bind('<<ComboboxSelected>>', lambda e: self.select_build(explicit=True))
        self.button(plan_line, 'Reload Markdown', self.reload)
        self.button(plan_line, 'Open plan', self.open_plan)
        self.button(plan_line, 'Recorded alternatives', self.other_map_alternatives)
        self.source_summary = tk.StringVar(value='No opening selected.')
        ttk.Label(coach,textvariable=self.source_summary,wraplength=900,foreground=MUTED).pack(fill='x',pady=4)
        self.mode_label = self.label(coach, 'READY', 11, ACCENT)
        self.mode_label.pack(anchor='w', pady=(20, 6))
        self.message_label = self.label(coach, self.engine.message, 22, wraplength=860, justify='left', anchor='w')
        self.message_label.pack(fill='x', anchor='w', pady=6)
        self.next_label = self.label(coach, 'Next: —', 11, MUTED, anchor='w', wraplength=850)
        self.next_label.pack(fill='x', pady=(6, 12))
        controls = ttk.Frame(coach)
        controls.pack(fill='x')
        for label, command in [('Start match', 'start'), ('Done', 'done'), ('Skip', 'skip'), ('Repeat', 'repeat'), ("I'm stuck", 'stuck'), ('Pause coaching', 'pause'), ('Resume', 'resume'), ('End match', 'end')]:
            self.button(controls, label, lambda c=command: self.action(c))
        sync = ttk.Frame(coach)
        sync.pack(fill='x', pady=7)
        ttk.Label(sync, text='Sync game clock').pack(side='left')
        self.sync_value = tk.StringVar(value='0:00')
        ttk.Entry(sync, textvariable=self.sync_value, width=9).pack(side='left', padx=8)
        self.button(sync, 'Apply time', self.sync)
        self.button(sync, 'Production', lambda: self.action('production'))
        self.button(sync, 'Economy', lambda: self.action('economy'))
        self.table = ttk.Treeview(coach, columns=('time', 'action', 'state'), show='headings', height=6)
        self.table_follow_key = None
        for name, width in [('time', 75), ('action', 570), ('state', 120)]:
            self.table.heading(name, text=name.title())
            self.table.column(name, width=width, stretch=name=='action')
        self.table.pack(fill='both', expand=True, pady=8)
        self.input = tk.StringVar()
        line = ttk.Frame(coach)
        line.pack(fill='x')
        entry = ttk.Entry(line, textvariable=self.input)
        entry.pack(side='left', fill='x', expand=True)
        entry.bind('<Return>', lambda e: self.typed())
        self.button(line, 'Send command', self.typed)
        self.notice = tk.StringVar(value='Audio is off. No game data or controls are accessed.')
        ttk.Label(self.root, textvariable=self.notice, wraplength=930, foreground=MUTED).pack(fill='x', padx=24, pady=(2, 14))

        ttk.Checkbutton(settings, text='Enable spoken output (off by default)', variable=self.output, command=self.output_changed).pack(anchor='w', pady=8)
        ttk.Checkbutton(settings, text='Enable microphone', variable=self.mic_on, command=self.configure_voice).pack(anchor='w', pady=8)
        for title, variable in [('Activation phrase', self.wake)]:
            ttk.Label(settings, text=title).pack(anchor='w')
            ttk.Entry(settings, textvariable=variable, width=35).pack(anchor='w', pady=5)
        ttk.Label(settings, text='Microphone').pack(anchor='w', pady=(10, 0))
        self.device_box = ttk.Combobox(settings, textvariable=self.mic_choice, values=['System default'], state='readonly', width=48)
        self.device_box.pack(anchor='w', pady=5)
        self.voice_choice = tk.StringVar()
        ttk.Label(settings, text='Spoken voice').pack(anchor='w')
        self.voice_box = ttk.Combobox(settings, textvariable=self.voice_choice, state='readonly', width=48)
        self.voice_box.pack(anchor='w', pady=5)
        ttk.Label(settings, text='Voice volume').pack(anchor='w')
        ttk.Scale(settings, variable=self.volume, from_=0, to=100).pack(fill='x', pady=4)
        timing = ttk.Frame(settings);timing.pack(fill='x')
        ttk.Label(timing,text='Advance warning (seconds)').pack(side='left')
        ttk.Spinbox(timing,from_=0,to=15,textvariable=self.lead_seconds,width=4).pack(side='left',padx=8)
        ttk.Label(timing,text='Speech rate (-10 to 10)').pack(side='left')
        ttk.Spinbox(timing,from_=-10,to=10,textvariable=self.speech_rate,width=4).pack(side='left',padx=8)
        self.button(timing,'Apply timing',self.apply_timing)
        apply = ttk.Frame(settings)
        apply.pack(fill='x')
        self.button(apply, 'Apply voice settings', self.configure_voice)
        self.button(apply, 'Interrupt speech', lambda: self.action('interrupt'))
        self.mic_label = ttk.Label(settings, text=self.voice_status, foreground=MUTED)
        self.mic_label.pack(anchor='w', pady=8)
        ttk.Checkbutton(settings, text='Speak one short tip from my notes on matching steps (voice only)', variable=self.speak_notes, command=self.notes_changed).pack(anchor='w', pady=8)
        ttk.Checkbutton(settings, text='Show always-on-top overlay', variable=self.overlay_on, command=self.toggle_overlay).pack(anchor='w', pady=8)
        ttk.Checkbutton(settings, text='Click-through overlay (control it here)', variable=self.through, command=self.apply_overlay).pack(anchor='w', pady=8)
        ttk.Label(settings, text='Overlay opacity — drag the header to move it to another monitor').pack(anchor='w')
        ttk.Scale(settings, variable=self.opacity, from_=.3, to=1, command=lambda x: self.apply_overlay()).pack(fill='x', pady=5)
        ttk.Label(settings, text='Global hotkeys: Ctrl + Alt + key (PTT: hold key alone)', foreground=MUTED).pack(anchor='w', pady=12)
        self.hotkey_vars = {}
        keys = ttk.Frame(settings)
        keys.pack(anchor='w')
        for i, (action, key) in enumerate(self.settings['hotkeys'].items()):
            ttk.Label(keys, text=action.title()).grid(row=0, column=i, padx=6)
            variable = tk.StringVar(value=key)
            self.hotkey_vars[action] = variable
            ttk.Combobox(keys, textvariable=variable, values=[f'F{i}' for i in range(1, 13)], state='readonly', width=6).grid(row=1, column=i, padx=6)
        ttk.Label(settings, text='Commands: Coach, I’m stuck · what next · repeat · I’m behind · done · skip\nI’ve lost my Dozer · reset the plan · pause/resume coaching · production · economy', foreground=MUTED, wraplength=850).pack(anchor='w', pady=14)

        tools = ttk.Frame(review)
        tools.pack(fill='x')
        self.button(tools, 'Save training report', self.report)
        self.button(tools, 'Import finished replay', self.import_replay)
        self.button(tools, 'Confirm visible text', self.detection_dialog)
        self.button(tools, 'Open logs', lambda: os.startfile(self.folder / 'logs'))
        self.button(tools, 'Feasibility report', self.open_feasibility_report)
        report_frame=ttk.Frame(review);report_frame.pack(fill='both',expand=True,pady=15)
        self.review_text = tk.Text(report_frame, bg=PANEL, fg=FG, insertbackground=FG, wrap='word', font=('Segoe UI', 11), relief='flat',padx=16,pady=14)
        report_scroll=ttk.Scrollbar(report_frame,orient='vertical',command=self.review_text.yview)
        self.review_text.configure(yscrollcommand=report_scroll.set)
        report_scroll.pack(side='right',fill='y');self.review_text.pack(side='left',fill='both',expand=True)
        self.review_text.insert('1.0', 'Replay analysis is post-match only. Importing never changes live matchup selection.\n\nTraining reports record your acknowledgements; they do not assert in-game completion.\n\nPersonal notes, reviewed videos and measured replay openings are distinct evidence.\n\nAutomatic detection observes public game-window pixels. It needs your visible player name, a readable loading screen and an increasing elapsed clock. Random stays Unknown. Loading recognition and match end still need live-game validation; see Automatic detection for status and manual fallback.')

    def open_feasibility_report(self):
        from .report_reader import feasibility_blocks
        try:source=(self.folder/'docs/FEASIBILITY.md').read_text(encoding='utf-8')
        except OSError as error:
            self.notice.set('Could not open feasibility report: '+str(error));return
        self.review_text.delete('1.0','end')
        for tag,size in [('h1',20),('h2',16),('h3',13)]:
            self.review_text.tag_configure(tag,font=('Segoe UI',size,'bold'),foreground=ACCENT,spacing1=12,spacing3=6)
        self.review_text.tag_configure('body',spacing3=10)
        for tag,text in feasibility_blocks(source):self.review_text.insert('end',text+'\n\n',tag)
        self.review_text.yview_moveto(0)

    def evidence_layout(self, parent):
        self.label(parent, 'OPENINGS FROM RECORDED GAMES', 17, ACCENT).pack(anchor='w')
        self.label(parent, f"{self.stats['games']:,} games analysed · dataset {self.stats['stamp']} · $10k 1v1 only", color=MUTED).pack(anchor='w', pady=8)
        audit=self.data_validation
        if 'error' not in audit:
            self.label(parent,f"Imported: {audit['successfully_imported']} · with placement and unit observations: {audit['openings_with_building_and_unit_events']}\nRejections: {audit['rejection_reasons'] or 'none'}. Aggregate replay groups; choices depend on exact matchup/map.",color=MUTED,wraplength=850).pack(anchor='w')
        self.label(parent,f"Local records: {audit.get('records_found',0)} · valid/selectable: {audit.get('valid_timed_openings',0)} · rejected: {audit.get('records_rejected',0)} · matchup pairs: {audit.get('matchups_covered',0)} · example maps: {audit.get('example_maps_covered',0)}" if 'error' not in audit else 'Dataset error: '+audit['error'],color=MUTED,wraplength=850).pack(anchor='w')
        controls = ttk.Frame(parent)
        controls.pack(fill='x')
        self.stats_match_fields = []
        for label, variable, values in [('Your army', self.own, ARMIES), ('Against', self.enemy, ARMIES)]:
            frame = ttk.Frame(controls)
            frame.pack(side='left', padx=4)
            ttk.Label(frame, text=label).pack(anchor='w')
            box = ttk.Combobox(frame, textvariable=variable, values=values, state='readonly', width=20)
            box.pack()
            self.stats_match_fields.append(box)
        self.stats_level = tk.StringVar(value='High level')
        self.stats_scope = tk.StringVar(value='All maps')
        for variable, values in [(self.stats_level, ['High level']), (self.stats_scope, ['Current map', 'All maps'])]:
            ttk.Combobox(controls, textvariable=variable, values=values, state='readonly', width=16).pack(side='left', padx=4, pady=(18, 0))
        self.button(controls, 'Compare', self.compare_stats)
        self.label(parent, 'Set the map on the Coach tab. Source-described builds with 30+ results come first by win rate.\nWhen none qualify, thin-group examples are provisional. Earlier six-placement groups remain alternatives.', color=MUTED, justify='left').pack(anchor='w', pady=12)
        self.stats_table = ttk.Treeview(parent, columns=('sequence', 'wins', 'n', 'lower'), show='headings', height=8)
        for column, label, width in [('sequence', 'Source build description', 570), ('wins', 'Win rate', 80), ('n', 'Results', 65), ('lower', '95% lower', 90)]:
            self.stats_table.heading(column, text=label)
            self.stats_table.column(column, width=width, stretch=column=='sequence')
        self.stats_table.pack(fill='both', expand=True)
        self.stats_table.bind('<<TreeviewSelect>>', lambda e: self.show_stats_example())
        self.stats_detail = tk.Text(parent, height=8, bg=PANEL, fg=FG, wrap='word', font=('Segoe UI', 10), relief='flat')
        self.stats_detail.pack(fill='x', pady=10)
        actions = ttk.Frame(parent)
        actions.pack(fill='x')
        self.button(actions, 'Practice selected example', self.practice_stats)
        self.button(actions, 'Open original explorer', lambda: __import__('webbrowser').open('https://squivix.github.io/zero-hour-stats/buildorders.html'))
        self.stats_rows = []

    def compare_stats(self):
        level = 'high'
        map_name = self.map.get() if self.stats_scope.get() == 'Current map' else None
        self.stats_rows = rank_candidates([r for r in self.stats['rows'] if recording_priority(r) is not None], self.own.get(), self.enemy.get(), map_name, level)
        self.stats_rows.sort(key=recording_priority)
        self.stats_table.delete(*self.stats_table.get_children())
        for i, row in enumerate(self.stats_rows[:100]):
            self.stats_table.insert('', 'end', iid=str(i), values=(' → '.join(row['sequence']), f"{row['win_rate']:.0%}", row['results'], f"{row['wilson_lower']:.0%}"))
        self.stats_detail.delete('1.0', 'end')
        if not self.stats_rows:
            self.stats_detail.insert('end', 'No qualifying high-level recorded opening for these filters. All-level fallback is disabled. All maps shows labelled high-level references.')
        else:
            self.stats_table.selection_set('0')
            self.show_stats_example()

    def selected_stats(self):
        selection = self.stats_table.selection()
        return self.stats_rows[int(selection[0])] if selection else None

    def show_stats_example(self):
        row = self.selected_stats()
        if not row:
            return
        ex = row['example']
        lines = [f"Group statistics (may include other players): {row['wins']}/{row['results']} wins · {row['games']} player-games · {row['map']}",
                 f"Winning example: {ex['player']} · {ex['map']} · {ex['source']} catalog {ex['match']}"]
        if row.get('site_verified'):
            lines += ['Stats-site description at 3:00: '+row['site_description'],
                      'Timing below is from this winning replay; the site description clocks are group medians.']
        else:lines += ['Earlier first-six-placement comparison group; not the site-described grouping.']
        lines += [f"{fmt(s['at'])} — {s['name']} placement" + (' (forward)' if s['forward'] else '') for s in ex.get('full_steps',ex['steps']) if not(s.get('kind')=='cc' and s['at']<=1)]
        if ex.get('first_units'):
            lines += ['Example units ready (included passengers are not extra queue orders): ' + '; '.join(f"{fmt(u['at'])}: {u['instruction']}" for u in unit_reference_rows(ex)[:12])]
        if ex.get('upgrades'):
            lines += ['Example upgrade orders: ' + ', '.join(f"{u['name']} ({fmt(u['at'])})" for u in ex['upgrades'])]
        if ex.get('builders') is not None:
            lines += [f"Opening builders: {ex['builders']} · CC sale: {fmt(ex['cc_sold_at']) if ex.get('cc_sold_at') is not None else 'not recorded'}"]
        lines += ['Automatic practice uses 15-second preparation windows through 5:00. Unit-out goals are observations, not queue starts. Micro and opponent reactions are not inferred.']
        self.stats_detail.delete('1.0', 'end')
        self.stats_detail.insert('end', '\n'.join(lines))

    def practice_stats(self):
        if not self.operation_allowed('Change/export active build-order database'):return
        if self.engine.running:
            self.notice.set('End the current match before selecting another plan.')
            return
        row = self.selected_stats()
        if not row:
            self.notice.set('Compare a matchup and select an opening first.')
            return
        if row.get('level')!='high':
            self.notice.set('Only high-level recorded openings can be practised. All-level fallback is disabled.');return
        if recording_priority(row) is None:
            self.notice.set('Choose an ExCaL or Marakar recording; Kill Toll is the fallback.');return
        path = export_plan(row, self.folder / 'build_orders',self.map.get())
        self.own.set(row['own']); self.enemy.set(row['enemy'])
        self.builds, self.errors = load_library(self.folder / 'build_orders')
        self.filter_builds()
        build = next(b for b in self.builds if b.path == path)
        self.profile.set(build.name)
        self.select_build(explicit=True)
        self.book.select(0)
        self.notice.set('Timed example ready. Start when gameplay begins; prompts advance automatically. Done records acknowledgements. Source clocks are references.')

    def filter_builds(self):
        if self.engine.running or self.session.protected:
            return
        signature = (self.own.get(), self.enemy.get(), self.map.get(), self.position.get())
        if signature != self.match_signature:
            self.plan_explicit = False
            self.match_signature = signature
        from .stats import coaching_candidates
        candidates=coaching_candidates(self.stats['rows'],self.own.get(),self.enemy.get(),'high')
        preferred = None
        for row in candidates:
            try:
                path = export_plan(row,self.folder/'build_orders',self.map.get(),int(self.settings.get('lead_seconds',3)))
                build = parse_build(path)
                if not build.steps:raise ValueError('No timed instructions')
            except (ValueError,KeyError,TypeError,IndexError,OverflowError) as error:
                logging.getLogger('zhcoach.selection').warning('manual_candidate_rejected reason=%s',error)
                continue
            self.builds = [b for b in self.builds if b.path!=path and b.name!=build.name]+[build]
            if preferred is None:
                preferred = build
        choices = [b for b in self.builds if self.own.get() in b.metadata['own'] and self.enemy.get() in b.metadata['enemy']
                   and b.metadata.get('statistics',{}).get('level')=='high'
                   and recording_priority(b.metadata) is not None
                   and b.metadata.get('selection_policy_id')==COACHING_POLICY
                   and b.metadata.get('evidence_type')=='empirical-timed-opening']
        concrete = [b for b in choices if '*' not in b.metadata['own'] and '*' not in b.metadata['enemy']
                    and '*' not in b.metadata['maps'] and b.metadata.get('timing','clock')=='clock']
        concrete.sort(key=lambda b: ('*' in b.metadata['maps'], b.metadata.get('evidence_type') == 'empirical-structure-drill', b.name))
        self.plan_box['values'] = [b.name for b in choices]
        if not self.plan_explicit or self.profile.get() not in [b.name for b in choices]:
            self.profile.set(preferred.name if preferred else (concrete[0].name if concrete else ''))
        self.select_build()

    def selection_changed(self,*args):
        if self.background_selection:return
        if self.match_after:
            self.root.after_cancel(self.match_after)
        self.match_after=self.root.after(250,self.filter_builds)

    def select_build(self, explicit=False, prepared=None):
        if self.engine.running:
            return
        if self.session.protected and prepared is None:return
        if explicit:
            self.plan_explicit = True
        build = prepared or next((b for b in self.builds if b.name == self.profile.get()
                                  and self.own.get() in b.metadata['own'] and self.enemy.get() in b.metadata['enemy']), None)
        if build:
            self.engine.load(build)
            self.refresh_note_tips()
            self.table_follow_key = None
            self.table.delete(*self.table.get_children())
            originals = build.metadata.get('original_events',[])
            if originals:
                for i,event in enumerate(coaching_rows(originals)):
                    self.table.insert('','end',iid=f'event-{i}',tags=(event['group'],),values=(fmt(event['at']),event['instruction'],'pending'))
            else:
                for s in build.steps:
                    self.table.insert('', 'end', iid=s.id, values=('Done' if build.metadata.get('timing') == 'acknowledged' else fmt(s.at), s.instruction, 'pending'))
            self.source_summary.set(f"{build.metadata['verification']} · {build.metadata.get('evidence_type','personal/lesson')} · {len(originals) or len(build.steps)} original steps / {len(build.steps)} prompts · Source: {build.metadata['author']}")
            if 'backup_candidates' in build.metadata:
                backups=len(build.metadata['backup_candidates']);rank=build.metadata.get('selected_candidate_rank',1)
                self.source_summary.set(self.source_summary.get()+f' · recorded option {rank} · {backups} high-level backups')
            self.notice.set('Automatic timed prompts — Start when gameplay begins; Done is optional.' if build.metadata.get('timing') != 'acknowledged' else 'Untimed personal/lesson sequence — Done advances. This source does not supply a complete match clock.')
            if build.metadata.get('evidence_type') == 'empirical-timed-opening':
                self.source_summary.set(self.source_summary.get()+' · group statistics may include other players')
                level = 'High-level' if build.metadata['statistics']['level']=='high' else 'All skill levels (not High-only)'
                example = build.metadata['example']
                same_map=map_identity(self.map.get())==map_identity(example['map'])
                scope = f"Matchup build · recorded on {example['map']}."
                if not same_map:scope+=' Map is optional; adapt placements and expansions.'
                self.notice.set(f'{level} · {scope} Automatic timed prompts; Done is optional.')
                self.engine.message = f"Ready: {level}. {scope} Start when gameplay begins."
                self.source_summary.set(self.source_summary.get()+f" · {example['player']} / {example['map']} / catalog {example['match']} · First 5:00 only")
                if example.get('watch_as'):
                    # Replay openings: the exact game is in the in-game Replay menu under this name.
                    watch=example['watch_as'].removesuffix('.rep')
                    self.notice.set(self.notice.get()+f' Watch it in Replays: "{watch}" ({example["player"]} vs {example.get("opponent_rating")}-rated, {example.get("date")}).')
                    self.source_summary.set(self.source_summary.get()+f' · replay "{watch}"')
                stats=build.metadata['statistics']
                sample=' · small sample' if stats['results']<30 else ''
                grouping='Site-described group' if build.metadata.get('grouping')=='stats-site-described-build' else 'Six-placement group'
                self.source_summary.set(self.source_summary.get()+f" · {grouping}: {stats['wins']}/{stats['results']} wins ({stats['wins']/stats['results']:.1%}){sample}")
                if build.metadata.get('grouping')=='stats-site-described-build' and not build.metadata.get('site_supported'):
                    self.source_summary.set(self.source_summary.get()+' · provisional: no 30-result group')
            elif build.metadata.get('evidence_type') == 'single-recorded-winning-example':
                example=build.metadata['example']
                self.notice.set('Same-map recorded example · automatic timed prompts · one replay, no success-rate claim.')
                self.engine.message=f"Ready: recorded {example['player']} opening on {example['map']}. Start when gameplay begins."
            logging.getLogger('zhcoach.selection').info('opening_loaded name=%s matchup=%s/%s map=%s prompts=%s',build.name,self.own.get(),self.enemy.get(),self.map.get(),len(build.steps))
        else:
            self.engine.load(None)
            self.table.delete(*self.table.get_children())
            self.engine.message = ('Waiting to identify your army and opponent.'
                                   if UNKNOWN in (self.own.get(),self.enemy.get()) else
                                   'No high-level recorded opening available for this army matchup.')
            self.source_summary.set('Map is optional. All-level fallback is disabled.')
            self.notice.set(self.engine.message)
            logging.getLogger('zhcoach.selection').info('no_exact_opening own=%s enemy=%s map=%s',self.own.get(),self.enemy.get(),self.map.get())

    def other_map_alternatives(self):
        self.stats_scope.set('All maps');self.book.select(3);self.compare_stats()

    def configure_detection(self):
        requested={'name':self.player_name.get().strip(),'enabled':self.auto_enabled.get()}
        if self.watcher and requested['enabled'] and not requested['name']:
            self.identity_status.set('Enter your exact visible player name before applying.');return
        if self.watcher and self.session.protected:
            # Store user intent only. Never alter the watcher, active settings,
            # checkpoint, timer or saved configuration during protected play.
            self.pending_detection_settings=requested
            self.auto_enabled.set(self.settings.get('auto_detection',True))
            active=self.watcher.player_name if self.watcher else self.settings.get('detection_player_name','')
            self.identity_status.set(f"Queued for after this session: {requested['name']}. Active player is still {active}. No detector change yet.")
            self.notice.set(f"Name change queued: {requested['name']}. Detector still uses {active} until a verified menu or result screen.")
            logging.getLogger('zhcoach.settings').info('detection_settings_queued requested=%s active=%s protected=True',requested['name'],active)
            return
        if self.watcher and not self.operation_allowed('Change detector configuration'):return
        self.pending_start=None;self.prepared_fields=None;self.preparing_fields=None;self.preparation_token+=1
        if self.watcher:
            self.watcher.close();self.watcher=None
        if self.auto_enabled.get() or self.session.protected:
            from .auto_detection import GameWatcher
            self.watcher=GameWatcher(self.events,self.known_maps,self.player_name.get().strip(),
                                     record_folder=self.folder/'logs/public-detection')
            self.detection_status.set('GAME NOT FOUND · waiting for a verified game window')
        else:self.detection_status.set('Idle · manual fallback available')
        self.save_settings()
        self.pending_detection_settings=None
        self.identity_status.set('Active player name: '+requested['name']+(' · detection enabled' if requested['enabled'] else ' · detection disabled'))
        logging.getLogger('zhcoach.settings').info('detection_settings_applied name=%s enabled=%s',requested['name'],requested['enabled'])

    def support_link(self,parent):
        """Small Ko-fi style link; opens the browser only on a click and never during a protected match."""
        from .branding import support_url,author
        url=support_url(self.folder)
        if not url:return None
        who=author(self.folder) or 'the author'
        link=tk.Label(parent,text=f'☕  Support {who}\'s coaching work: {url.removeprefix("https://")}',bg=BG,fg=ACCENT,cursor='hand2',font=('Segoe UI',9,'underline'))
        def open_link(_event=None):
            if not self.operation_allowed('Open support link'):return
            import webbrowser;webbrowser.open(url)
        link.bind('<Button-1>',open_link)
        return link

    def about_layout(self,parent):
        """About tab (after Automatic detection): credit and optional support link."""
        from .branding import author
        self.label(parent,self.app_name,16,ACCENT,anchor='w').pack(fill='x',pady=(4,2))
        credit=author(self.folder)
        self.label(parent,'Zero Hour build-order coach'+(f' by {credit}' if credit else ''),11,FG,anchor='w').pack(fill='x')
        self.label(parent,'Unofficial fan-made tool. Not affiliated with Electronic Arts.',9,MUTED,anchor='w').pack(fill='x',pady=(4,0))
        link=self.support_link(parent)
        if link:link.pack(anchor='w',pady=(16,0))
    def first_run_setup(self):
        """One-time welcome for a new PC: fills the identity the shared build leaves blank."""
        if self.settings.get('setup_done') or self.settings.get('detection_player_name') or self.session.protected:return None
        from .player_identity import read_skirmish_name
        dialog=tk.Toplevel(self.root);dialog.title('Welcome to '+self.app_name)
        dialog.configure(bg=BG);dialog.resizable(False,False);dialog.transient(self.root)
        name=tk.StringVar(value=read_skirmish_name() or '');speak=tk.BooleanVar(value=True)
        from .startup import load_portrait
        portrait=load_portrait(self.folder)
        if portrait:dialog.portrait=portrait;tk.Label(dialog,image=portrait,bg=BG,bd=0).pack(pady=(18,0))
        self.label(dialog,'Welcome to '+self.app_name,16,ACCENT,anchor='w').pack(fill='x',padx=20,pady=(18,4))
        self.label(dialog,'Your player name exactly as it shows in online lobbies. Skirmish against the AI works without it. '
                   'Change it any time under Automatic detection.',10,FG,anchor='w',wraplength=420,justify='left').pack(fill='x',padx=20)
        ttk.Entry(dialog,textvariable=name,width=40).pack(anchor='w',padx=20,pady=10)
        ttk.Checkbutton(dialog,text='Speak coaching calls aloud',variable=speak).pack(anchor='w',padx=20)
        def finish(save):
            if save:
                self.player_name.set(name.get().strip());self.output.set(speak.get())
            self.settings['setup_done']=True
            dialog.destroy()
            if save:self.configure_detection()
            else:self.save_settings()
            logging.getLogger('zhcoach.settings').info('first_run_setup saved=%s name_set=%s',save,bool(name.get().strip()))
        link=self.support_link(dialog)
        if link:link.pack(anchor='w',padx=20,pady=(12,0))
        row=tk.Frame(dialog,bg=BG);row.pack(fill='x',padx=20,pady=(14,18))
        self.button(row,'Save',lambda:finish(True))
        self.button(row,'Skip',lambda:finish(False))
        dialog.protocol('WM_DELETE_WINDOW',lambda:finish(False))
        return dialog

    def apply_pending_detection(self):
        pending=self.pending_detection_settings
        if not pending or self.session.protected:return
        self.player_name.set(pending['name']);self.auto_enabled.set(pending['enabled'])
        self.configure_detection()

    def handle_detection(self,event):
        # A stopped watcher can finish one OCR operation after reconfiguration.
        # It must not select a plan or start a session under the old identity.
        trace=event.get('trace',{}).get('trace_id')
        current=getattr(self.watcher,'trace_id',None) if self.watcher else None
        if trace and current and trace!=current:return
        if not self.auto_enabled.get() and not self.session.protected:return
        recovered=self.session.recovery_observation(event)
        if isinstance(recovered,dict):
            fields=recovered['saved']['context']['fields'];self.background_selection=True
            try:
                self.own.set(fields['own']);self.enemy.set(fields['enemy']);self.map.set(fields['map'])
                self.select_build(prepared=recovered['build'])
                self.session.recover(recovered);self.prepared_fields=fields
                self.active_settings=dict(self.settings,voice=self.voice_choice.get())
                if self.watcher:
                    self.watcher.coaching_active=True;self.watcher.model.active=True
                    self.watcher.model.last_fields=fields;self.watcher.model.last_clock=recovered['elapsed']
                    self.watcher.model.clock_observed_at=time.monotonic()
                self.notice.set('Session recovered from verified game process and advancing clock. Expired cues were not replayed.')
            finally:self.background_selection=False
            return
        if self.session.pending or self.session.read_error:
            self.notice.set('RECOVERY PENDING: no instructions until match continuity is verified.');return
        if event.get('idle_evidence'):
            if self.voice:self.voice.send('cancel')
            self.session.idle_verified(event['idle_evidence']);self.active_settings=None
            if self.watcher:self.watcher.coaching_active=False
            if getattr(self,'pending_detection_settings',None):self.root.after_idle(self.apply_pending_detection)
        elif event.get('elapsed',0)>0 and event.get('game_identity'):
            try:self.session.protect_signal()
            except ProtectedOperation as error:
                self.notice.set(str(error));return
        if event.get('trace'):self.auto_trace=dict(event['trace'])
        # Stop the previous session before applying a newly observed matchup.
        if event.get('end') and self.engine.running and not event.get('idle_evidence') and not event.get('verified_boundary'):
            self.notice.set('Unverified match-end observation ignored; coaching continues.');return
        if event.get('end') and self.engine.running:
            self.session.authorised_end=True
            self.action('end',announce=False)
            self.session.authorised_end=False
        if event.get('end'):
            self.reference_announcement=None
            self.pending_start=None;self.prepared_fields=None;self.preparing_fields=None;self.preparation_token+=1
            self.engine.load(None);self.table.delete(*self.table.get_children());self.profile.set('')
            self.source_summary.set('Waiting for a new publicly identified matchup.')
            self.unknown_notice=None
            if event.get('reason','').startswith('Two advancing opening clocks'):
                self.speak('Clock restarted. Previous instructions stopped. Waiting for public matchup information.')
        from .auto_detection import PHASES,STATUS_LABELS
        phase=event.get('phase',PHASES.get(event['state'],'DETECTION_FAILED'))
        self.detection_status.set(STATUS_LABELS[phase]+' · '+event.get('reason','Visible game window'))
        if event['state']=='Coaching active' and self.prepared_fields and not self.engine.build:
            self.detection_status.set('Match clock detected · no sourced opening; voice fallback available')
        fields=event.get('fields')
        # Wait past 12 s so a full-screen read (at least every 8 s) can see the replay/observer
        # panels first; a replay must never ask for armies (5 Dec, 23:32).
        if 'missing' in event.get('reason','') and event.get('elapsed',0)>=12 and not self.engine.running:
            signature=event.get('reason')
            if self.unknown_notice!=signature:
                self.unknown_notice=signature
                self.speak('Public army information is incomplete. Report your army and enemy army, then tell me to start when gameplay begins. Map is optional.')
        if (event.get('identified') or event.get('start')) and fields and not self.engine.running:
            if self.prepared_fields!=fields:self.prepare_background(fields)
        if event.get('start') and not self.engine.running:
            self.pending_start=event
            self.start_prepared()
        if event.get('state')=='Coaching active' and self.engine.running and 'elapsed' in event:
            observed=event['elapsed']+max(0,time.monotonic()-event.get('captured_monotonic',time.monotonic()))
            if abs(self.engine.snapshot()['elapsed']-observed)>1.5:self.engine.sync(observed)
            self.session.clock_observed(event['elapsed'])

    def prepare_background(self,fields):
        if self.preparing_fields==fields:return
        from .trace import record
        record('matchup_and_map_selection',self.auto_trace,fields=fields,
               normalised_map=map_identity(fields['map']),input='Public detection or explicit hands-free user report')
        self.preparation_token+=1;self.preparing_fields=dict(fields)
        self.preparer.request(self.preparation_token,fields,int(self.lead_seconds.get()),self.auto_trace)

    def receive_prepared(self,event):
        if event['token']!=self.preparation_token or self.engine.running:return
        fields=event['fields'];self.prepared_fields=fields;self.preparing_fields=None
        self.background_selection=True
        try:
            if self.match_after:self.root.after_cancel(self.match_after);self.match_after=None
            self.own.set(fields['own']);self.enemy.set(fields['enemy']);self.map.set(fields['map']);self.position.set(UNKNOWN)
            build=event['build'];self.profile.set(build.name if build else '')
            self.background_text=event.get('text')
            self.plan_box['values']=[build.name] if build else []
            self.provenance.set(fields['reason']+'; spawn Unknown')
            if build:
                self.select_build(prepared=build)
                from .trace import record
                record('build_order_loaded',event.get('trace'),token=event['token'],
                       opening_id=build.metadata.get('opening_id'),steps=len(build.steps),
                       visible_rows=len(self.table.get_children()),timing=build.metadata.get('timing'),
                       source_catalog=build.metadata.get('example',{}).get('match'))
            else:
                self.engine.load(None);self.table.delete(*self.table.get_children())
                self.engine.message='No high-level recorded opening for this army matchup. All-level fallback is disabled.'
                self.source_summary.set(self.engine.message)
                self.notice.set(self.engine.message)
                self.speak('No high-level recorded build order for this army matchup. Coaching has not started.')
            logging.getLogger('zhcoach.detection').info('detector_transition phase=MATCHUP_IDENTIFIED opening_id=%s confidence=%s own=%s enemy=%s map=%s source=%s',
                build.metadata.get('opening_id') if build else None,fields.get('confidence'),fields['own'],fields['enemy'],fields['map'],
                build.metadata.get('example',{}).get('match') if build else None)
        finally:self.background_selection=False
        self.start_prepared()

    def start_prepared(self):
        event=self.pending_start
        if not event or self.prepared_fields!=event.get('fields') or not self.engine.build:return
        self.action('start',announce=False)
        if not self.engine.running:return
        self.pending_start=None
        elapsed=event['elapsed']+max(0,time.monotonic()-event.get('captured_monotonic',time.monotonic()))
        self.engine.sync(elapsed)
        self.session.clock_observed(event['elapsed'])
        self.reference_announcement=(f"Map unconfirmed. {self.engine.build.metadata['example']['map']} reference. "
                                     if self.engine.build.metadata.get('map_unconfirmed') else None)
        from .trace import record
        record('automatic_start',event.get('trace',self.auto_trace),generation=self.engine.generation,
               elapsed=elapsed,opening_id=self.engine.build.metadata.get('opening_id'),
               observed_elapsed=event['elapsed'],capture_monotonic=event.get('captured_monotonic'),
               game_foreground=game_foreground())
        logging.getLogger('zhcoach.detection').info('automatic_coaching_started phase=MATCH_ACTIVE elapsed=%.3f game_foreground=%s opening_id=%s build=%s',
            elapsed,game_foreground(),self.engine.build.metadata.get('opening_id'),self.engine.build.name)
        self.detection_status.set('COACHING ACTIVE · background clock synchronised')

    def reload(self):
        if not self.operation_allowed('Reload data/code'):return
        if self.engine.running:
            self.notice.set('End the match before reloading plans.')
            return
        self.builds, self.errors = load_library(self.folder / 'build_orders')
        try:
            from .data_audit import validate
            refreshed=load_stats(self.folder)
            refreshed['rows'],validation=validate(refreshed)
            self.stats=refreshed;self.data_validation=validation
            from .background import PlanPreparer
            self.preparer.close();self.preparation_token+=1
            self.preparer=PlanPreparer(self.stats['rows'],self.folder,self.events)
            logging.getLogger('zhcoach.data').info('dataset_reloaded %s',validation)
        except (OSError,ValueError,KeyError,TypeError) as error:
            logging.getLogger('zhcoach.data').exception('dataset_reload_failed')
            self.errors.append('Dataset reload failed: '+str(error))
        self.filter_builds()
        self.notice.set('; '.join(self.errors) if self.errors else f'{len(self.builds)} training plans loaded.')

    def open_plan(self):
        if not self.operation_allowed('Open or export plan'):return
        if self.engine.build:
            if self.engine.build.path.name=='background-source.md' and self.background_text:
                self.engine.build.path.write_text(self.background_text,encoding='utf-8')
            os.startfile(self.engine.build.path)

    def output_changed(self):
        if not self.operation_allowed('Change speech configuration'):return
        if not self.output.get() and self.voice:
            self.voice.send('cancel')
        self.save_settings()

    def speak(self, text, **speech_options):
        enabled=self.active_settings.get('speech_output',True) if self.active_settings else self.output.get()
        if self.voice and enabled:
            if speech_options.get('step_id'):self.session.submitted(speech_options['step_id'])
            settings=self.active_settings or dict(volume=int(self.volume.get()),voice=self.voice_choice.get(),speech_rate=int(self.speech_rate.get()))
            self.voice.send('speak', text=text, volume=settings['volume'], voice=settings.get('voice'),rate=settings['speech_rate'],trace=self.auto_trace,generation=self.engine.generation,**speech_options)

    def apply_timing(self):
        if not self.operation_allowed('Change runtime timings'):return
        from dataclasses import replace
        lead=int(self.lead_seconds.get());rate=int(self.speech_rate.get())
        if not 0<=lead<=15 or not -10<=rate<=10:
            raise ValueError('Lead time must be 0–15 seconds and speech rate -10–10.')
        if self.engine.build:
            with self.engine.lock:
                self.engine.build.steps=[replace(s,lead=lead) for s in self.engine.build.steps]
        self.save_settings()
        self.notice.set(f'Lead time {lead}s; speech rate {rate}.')

    def action(self, command, announce=True):
        try:
            if command=='start' and self.engine.running:
                self.notice.set('Coaching session already active.');return
            if command=='end' and self.session.protected and not self.session.authorised_end and self.game_verified_absent():
                # Practice/manual session with no game running: verified process
                # absence is valid match-end evidence, so end and unprotect now.
                self.session.idle_verified('Manual end with game process verified absent');self.active_settings=None
                if self.watcher:self.watcher.coaching_active=False
                self.engine.changed();self.notice.set('Match ended.')
                if announce:self.speak('Match ended.')
                return
            if command=='end' and self.session.protected and not self.session.authorised_end:
                # Stop the requested coaching immediately, without asserting
                # that the game ended or releasing gameplay protection.
                self.action('pause',announce=False)
                self.engine.message='Coaching stopped. Waiting for a verified lobby, result or game exit before resetting.'
                self.engine.changed()
                self.notice.set(self.engine.message+' Game protection remains active.')
                logging.getLogger('zhcoach.session').info('manual_end_requested coaching_paused protection_retained=True')
                return
            if command=='reset' and self.session.protected and not self.session.authorised_end:
                raise ProtectedOperation('ACTIVE_MATCH: ending/reset requires verified match-end evidence')
            if command == 'interrupt':
                if self.voice:
                    self.voice.send('cancel')
                return
            if command == 'start' and self.engine.mode == 'Ended':
                self.engine.reset()
            if command=='start' and not self.engine.running:
                if not self.engine.build:raise ValueError('Select a training plan first')
                from .safety import game_identity
                fields=self.prepared_fields or dict(own=self.own.get(),enemy=self.enemy.get(),map=self.map.get())
                self.session.bind(fields,game_identity());self.active_settings=dict(self.settings,voice=self.voice_choice.get())
            if self.voice and command in ('stuck', 'behind', 'next', 'focus', 'pause', 'lost_dozer', 'reset', 'end', 'start'):
                self.voice.send('cancel')
            result = self.engine.command(command)
            if self.watcher:self.watcher.coaching_active=self.engine.running
            if announce:self.speak(result)
            state = 'disabled' if self.engine.running else 'normal'
            for i, box in enumerate(self.match_fields):
                box.configure(state=state if state == 'disabled' else ('readonly' if i<2 else 'normal'))
            self.plan_box.configure(state='disabled' if self.engine.running else 'readonly')
            for box in self.stats_match_fields:
                box.configure(state='disabled' if self.engine.running else 'readonly')
        except (ValueError,ProtectedOperation) as error:
            self.notice.set(str(error))
            if command=='start':self.speak('No identified matchup and sourced build order are ready. Report your armies and map to Coach first.')

    def typed(self):
        text = self.input.get()
        self.input.set('')
        self.route_command(text, ptt=True)

    def route_command(self, text, ptt=False):
        from .commands import matchup_command
        fields=matchup_command(text,self.known_maps,self.wake.get(),ptt)
        if fields:
            if self.session.protected:
                self.notice.set('ACTIVE_MATCH: matchup changes deferred until verified match end.');return
            if self.engine.running:self.action('end')
            self.pending_start=None;self.prepare_background(fields)
            self.speak('Matchup received. Tell me to start when gameplay begins.')
            return
        action, value = route(text, self.wake.get(), ptt)
        if action == 'ignored':
            return
        if action=='start' and self.preparing_fields:
            self.pending_start={'fields':self.preparing_fields,'elapsed':0,'captured_monotonic':time.monotonic()}
            return
        if action=='resync':
            observed=self.watcher.latest_clock if self.watcher else None
            if observed and time.monotonic()-observed[1]<5:
                self.engine.sync(observed[0]+time.monotonic()-observed[1]);self.speak('Clock resynchronised.')
            else:self.speak('No recent public game clock is readable. Your coaching timer continues.')
            return
        if action in ('my army', 'enemy army', 'map'):
            if self.engine.running:
                self.notice.set('End the match before changing matchup selection.')
                return
            if action == 'map':
                match = next((m for m in self.known_maps if m.lower() == value), None)
                if not match:
                    self.notice.set('Map name not recognised; enter it manually.')
                    return
                self.map.set(match)
            else:
                (self.own if action == 'my army' else self.enemy).set(value)
            self.provenance.set('Selection: user-reported by voice/text · confidence 1.0 as reported')
            self.filter_builds()
        elif action == 'tactical':
            build = self.engine.build
            from .commands import normalise
            branch = next((b for b in build.branches if normalise(b['trigger']) == value), None) if build and build.metadata['verification'] == 'source-reviewed' else None
            with self.engine.lock:
                self.engine.generation+=1
                self.engine.mode = 'Anti-Freeze'
                self.engine.current = None
                self.engine.focus_waiting = True
                self.engine.pending_question = not bool(branch)
                self.engine.message = branch['response'] if branch else 'No verified branch for that report; what needs attention: production or economy?'
            self.notice.set('Tactical information is user-reported; no hidden activity is observed.')
            if self.voice:
                self.voice.send('cancel')
            self.speak(self.engine.message)
        else:
            self.action(action,announce=action!='start')

    def sync(self):
        try:
            self.engine.sync(seconds(self.sync_value.get()))
            self.notice.set('Timer synchronised; confirmed actions were preserved.')
        except ValueError as error:
            self.notice.set(str(error))

    def configure_voice(self,initial=False):
        if not initial and not self.operation_allowed('Change microphone configuration'):return
        if not self.voice:
            return
        if not self.mic_on.get():
            self.voice.send('listen', enabled=False)
            self.voice_status = 'Microphone off'
            self.save_settings()
            return
        device = next((d['id'] for d in self.devices if d['name'] == self.mic_choice.get()), -1)
        self.settings['microphone_device'] = device
        self.voice.send('configure', device=device, phrases=phrases(self.wake.get(), self.known_maps,
                         [b['trigger'] for build in self.builds for b in build.branches]),wake=self.wake.get(),maps=self.known_maps)
        self.voice.send('listen', enabled=True)
        self.voice_configured=True
        self.save_settings()

    def toggle_overlay(self):
        if not self.operation_allowed('Change overlay'):return
        if self.overlay_on.get() and self.overlay is None:
            self.overlay = tk.Toplevel(self.root)
            self.overlay.withdraw()
            self.overlay.title(self.app_name + ' Overlay')
            self.overlay.overrideredirect(True)
            self.overlay.attributes('-topmost', True)
            self.overlay.geometry(self.settings['overlay_geometry'])
            self.overlay.configure(bg=BG)
            self.ov_header = self.label(self.overlay, self.app_name.upper(), 10, ACCENT, anchor='w')
            self.ov_header.pack(fill='x', padx=15, pady=(12, 6))
            self.ov_match = self.label(self.overlay, '', 10, MUTED, anchor='w', wraplength=390)
            self.ov_match.pack(fill='x', padx=15)
            self.ov_plan = self.label(self.overlay, '', 9, MUTED, anchor='w', wraplength=390)
            self.ov_plan.pack(fill='x', padx=15, pady=3)
            self.ov_now = self.label(self.overlay, '', 17, wraplength=390, anchor='w', justify='left')
            self.ov_now.pack(fill='x', padx=15, pady=8)
            self.ov_next = self.label(self.overlay, '', 9, MUTED, wraplength=390, anchor='w', justify='left')
            self.ov_next.pack(fill='x', padx=15)
            self.ov_mic = self.label(self.overlay, '', 9, ACCENT, anchor='w')
            self.ov_mic.pack(fill='x', padx=15, pady=8)
            self.drag_start = None
            self.ov_header.bind('<ButtonPress-1>', lambda e: setattr(self, 'drag_start', (e.x_root-self.overlay.winfo_x(), e.y_root-self.overlay.winfo_y())))
            self.ov_header.bind('<B1-Motion>', self.drag_overlay)
            self.overlay.update_idletasks()
            self.apply_overlay()
            prevent_activation(self.overlay,True)
            self.overlay.deiconify()
        elif not self.overlay_on.get() and self.overlay:
            self.settings['overlay_geometry'] = self.overlay.geometry()
            self.overlay.destroy()
            self.overlay = None

    def drag_overlay(self, event):
        if self.overlay and self.drag_start:
            self.overlay.geometry(f'+{event.x_root-self.drag_start[0]}+{event.y_root-self.drag_start[1]}')

    def apply_overlay(self):
        if not self.operation_allowed('Change overlay configuration'):return
        if self.overlay:
            self.overlay.attributes('-alpha', float(self.opacity.get()))
            click_through(self.overlay, self.through.get())

    def clock_loop(self):
        while not self.stop.wait(.05):
            try:
                with self.engine.lock:
                    text = self.engine.tick()
                    if text:
                        generation=self.engine.generation
                        step=next((s for s in self.engine.build.steps if s.id==self.engine.current),None)
                        prompt={'kind':'prompt','text':text,'generation':generation,
                                'step_id':step.id if step else None,
                                'created_monotonic':time.monotonic(),'at':step.at if step else None}
                        logging.getLogger('zhcoach.scheduler').info('timed_prompt elapsed=%.2f id=%s generation=%s build=%s instruction=%s',
                            self.engine.elapsed(),self.engine.current,generation,self.engine.build.name,text)
            except Exception as error:
                logging.getLogger('zhcoach.scheduler').exception('scheduler_failed')
                self.events.put({'kind':'error','message':'Coaching stopped: '+str(error)})
                break
            if text:
                self.events.put(prompt)

    def deliver_prompt(self,event):
        with self.engine.lock:
            if self.engine.mode!='Coaching' or event.get('generation')!=self.engine.generation:
                logging.getLogger('zhcoach.scheduler').info('discarded_prompt reason=session_changed generation=%s current=%s',
                                                          event.get('generation'),self.engine.generation)
                return
            timed=self.engine.build and self.engine.build.metadata.get('timing')!='acknowledged'
            if timed and (time.monotonic()-event['created_monotonic']>8 or
                          event.get('at') is not None and self.engine.elapsed()-event['at']>8):
                logging.getLogger('zhcoach.scheduler').info('discarded_prompt reason=expired generation=%s',self.engine.generation)
                return
            if timed:
                from .voice import timed_speech,source_deadline
                now=time.monotonic()
                spoken=timed_speech(event['text'])
                tip=self.note_tips.get(event.get('step_id'))
                if tip:
                    spoken=spoken.rstrip('. ')+'. Tip: '+tip+'.'
                    logging.getLogger('zhcoach.notes').info('note_tip_attached step=%s tip=%s',event.get('step_id'),tip)
                if self.reference_announcement:
                    spoken=self.reference_announcement+spoken;self.reference_announcement=None
                self.speak(spoken,
                           step_id=event.get('step_id',self.engine.current),expires_monotonic=source_deadline(event['text'],self.engine.elapsed(),now))
            else:
                self.speak(event['text'],step_id=event.get('step_id',self.engine.current))

    def refresh(self):
        if self.refresh_after:
            try:self.root.after_cancel(self.refresh_after)
            except tk.TclError:pass
            self.refresh_after=None
        if self.stop.is_set():return
        try:self._refresh_once()
        except Exception as error:
            logging.getLogger('zhcoach.gui').exception('refresh_failed_monitoring_continues')
            self.notice.set(f'Application error: {error}. Monitoring continues; see logs/application.jsonl.')
        finally:
            if not self.stop.is_set():self.refresh_after=self.root.after(100,self.refresh)

    def _refresh_once(self):
        try:
            while True:
                event = self.events.get_nowait()
                kind = event['kind']
                if kind == 'prompt':
                    self.deliver_prompt(event)
                elif kind == 'devices':
                    self.devices, self.voice_names = event['devices'], event['voices']
                    self.device_box['values'] = ['System default'] + [d['name'] for d in self.devices]
                    saved = next((d['name'] for d in self.devices if d['id'] == self.settings['microphone_device']), 'System default')
                    self.mic_choice.set(saved)
                    self.voice_box['values'] = self.voice_names
                    self.voice_choice.set(self.voice_names[0] if self.voice_names else '')
                    self.voice_status = 'Microphone off · offline voice available' if event['recognizers'] else 'Microphone off · install English speech recognition'
                    if self.mic_on.get():self.configure_voice(initial=True)
                elif kind == 'recognized':
                    self.route_command(event['text'], event.get('ptt', False))
                elif kind == 'error':
                    logging.getLogger('zhcoach.runtime').error(event['message'])
                    self.voice_status = event['message']
                    self.notice.set(event['message'])
                elif kind == 'ready':
                    self.voice_status = event['message']
                elif kind == 'replay':
                    self.show_replay(event['data'])
                elif kind == 'detection':
                    self.handle_detection(event)
                elif kind == 'prepared_plan':
                    self.receive_prepared(event)
                elif kind == 'hotkey':
                    if event['command'] in ('resync','start'):
                        self.route_command(self.wake.get()+' '+('resynchronise' if event['command']=='resync' else 'start now'),ptt=True)
                    else:self.action(event['command'])
                elif kind == 'hotkey_error':
                    self.notice.set(event['text'])
                elif kind in ('speech_started','speech_finished'):
                    if event.get('generation')==self.engine.generation:
                        self.session.delivery(event.get('step_id'),kind)
                    logging.getLogger('zhcoach.voice').info('%s %s',kind,event.get('text',''))
                elif kind == 'ocr':
                    if event['window'].winfo_exists():
                        event['variables'][event['index']].set(event['text'])
                        event['status'].set('Recognised: ' + event['text'] + ' · confirm in the previous window.')
        except queue.Empty:
            pass
        snapshot = self.engine.snapshot()
        self.time_label.config(text=fmt(snapshot['elapsed']))
        self.mode_label.config(text=snapshot['mode'].upper())
        self.message_label.config(text=snapshot['message'])
        acknowledged = self.engine.build and self.engine.build.metadata.get('timing') == 'acknowledged'
        next_line = (('Next after Done: ' if acknowledged else 'Next ' + fmt(snapshot['next'].at) + ': ') + snapshot['next'].instruction) if snapshot['next'] else 'Next: —'
        self.next_label.config(text=next_line)
        self.mic_label.config(text=self.voice_status + (' · output on' if self.output.get() else ' · output off'))
        for step, state in snapshot['status'].items():
            if self.table.exists(step):
                self.table.set(step, 'state', state)
        for iid in self.table.get_children():
            tags = self.table.item(iid,'tags')
            if tags and tags[0] in snapshot['status']:
                self.table.set(iid,'state',snapshot['status'][tags[0]])
        self.follow_instruction_table(snapshot)
        if self.overlay:
            self.ov_header.config(text=f"{self.app_name.upper()}     {fmt(snapshot['elapsed'])}   {snapshot['mode'].upper()}")
            self.ov_match.config(text=f'{self.own.get()} vs {self.enemy.get()} · {self.map.get()}')
            self.ov_plan.config(text=self.profile.get())
            # Glance wording: same recorded actions, fewer words; no notes on screen.
            from .glance import glance
            now_lines=glance(snapshot['message']) if snapshot['mode']=='Coaching' and snapshot.get('current') else [snapshot['message']]
            self.ov_now.config(text='\n'.join(now_lines[:3])+(f'\n+{len(now_lines)-3} more' if len(now_lines)>3 else ''))
            nxt=snapshot['next']
            self.ov_next.config(text=(f"Next {fmt(nxt.at)}  {glance(nxt.instruction)[0]}" if nxt and not acknowledged else next_line))
            self.ov_mic.config(text='MIC ' + ('ON' if self.mic_on.get() else 'OFF') + ' · ' + ('VOICE ON' if self.output.get() else 'SILENT'))
        if os.name == 'nt':
            protect=game_foreground()
            prevent_activation(self.root,protect)
            if self.overlay:prevent_activation(self.overlay,True)
            ctrlalt = bool(__import__('ctypes').windll.user32.GetAsyncKeyState(0x11) & 0x8000 and __import__('ctypes').windll.user32.GetAsyncKeyState(0x12) & 0x8000)
            for command, variable in self.hotkey_vars.items():
                held = key_held(variable.get())
                if command == 'ptt':
                    if held != self.ptt_down:
                        self.ptt_down = held
                        if self.voice:
                            self.voice.send('ptt', held=held)
                self.key_previous[command] = held
    def follow_instruction_table(self, snapshot):
        """Scroll on step changes only; never activate a window or move input focus."""
        upcoming = snapshot.get('next')
        key = (snapshot.get('current'), upcoming.id if upcoming else None)
        if key == getattr(self, 'table_follow_key', None):
            return
        self.table_follow_key = key
        rows = self.table.get_children()
        # Imported original rows are tagged with their combined spoken-step ID.
        # Put the first row of the current group at the top so future rows follow.
        for step_id in key:
            if not step_id:
                continue
            for index, iid in enumerate(rows):
                if iid == step_id or step_id in self.table.item(iid, 'tags'):
                    self.table.yview_moveto(index / len(rows))
                    return

    def report(self):
        if self.engine.build:
            path = self.store.save(self.engine.build, f'{self.own.get()} vs {self.enemy.get()} / {self.map.get()}', self.engine.snapshot())
            self.review_text.delete('1.0', 'end')
            self.review_text.insert('1.0', path.read_text(encoding='utf-8'))
            self.notice.set('Saved ' + str(path))

    def import_replay(self):
        if not self.operation_allowed('Open replay import dialog'):return
        if self.engine.running:
            self.notice.set('End the match before importing any replay.')
            return
        path = filedialog.askopenfilename(filetypes=[('Zero Hour replay', '*.rep')])
        if not path:
            return
        if not messagebox.askyesno('Post-match analysis', 'Confirm this replay is from a finished match. The replay may contain information hidden during live play.'):
            return
        def work():
            try:
                data = parse_replay(path)
                self.events.put({'kind': 'replay', 'data': data})
            except (ValueError, OSError) as error:
                self.events.put({'kind': 'error', 'message': str(error)})
        threading.Thread(target=work, daemon=True).start()

    def show_replay(self, data):
        target = self.folder / 'reports/replay-analysis.json'
        target.write_text(json.dumps(data, indent=2), encoding='utf-8')
        self.review_text.delete('1.0', 'end')
        lines = [f"Replay: {data['name']}", f"Map path: {data['map']}", f"Header duration: {fmt(data['duration_seconds'])}",
                 f"Starting cash: {data['starting_cash']}", f"Finalised header: {data['finalized_header']}",
                 f"Replay clock: {data.get('logic_frames_per_second',30)} logic frames/second" + (' — unverified retail assumption; GO timing needs separate confirmation.' if data.get('timing_assumed',True) else ' — caller supplied.'), '', 'Players (template indices are not guessed):']
        lines += [f"Slot {p['slot']}: {p['name']} · template {p['template_index']} · position {p['position_index']}" for p in data['players']]
        lines += ['', *data['limitations'], '', data['partial_warning'] or 'All command records were parsed.', '', 'Construction and queue requests (first 100):']
        lines += [f"{fmt(e['seconds'])} · player index {e['player_index']} · {e['command']}" for e in data['events'][:100]]
        lines += ['', f'Full results: {target}']
        self.review_text.insert('1.0', '\n'.join(lines))

    def detection_dialog(self):
        if self.engine.running:
            self.notice.set('Matchup editing is locked during a match.')
            return
        window = tk.Toplevel(self.root)
        window.title('Public loading-screen text confirmation')
        window.geometry('580x420')
        window.configure(bg=BG)
        self.label(window, 'Enter only the army text publicly shown for each player.', wraplength=500).pack(pady=12)
        variables = []
        for title in ('Your visible army text', 'Opponent visible army text', 'Visible map name'):
            ttk.Label(window, text=title).pack(anchor='w', padx=20)
            var = tk.StringVar()
            ttk.Entry(window, textvariable=var, width=65).pack(padx=20, pady=5)
            variables.append(var)
        result = tk.StringVar(value='Candidates always require confirmation; Random stays Unknown.')
        ttk.Label(window, textvariable=result, wraplength=510).pack(padx=15, pady=8)
        def propose():
            candidates = [army_candidate(variables[0].get()), army_candidate(variables[1].get()), map_candidate(variables[2].get(), self.known_maps)]
            summary = '\n'.join(f'{role}: {c.value} ({c.confidence:.0%} confidence)' for role, c in zip(('You', 'Opponent', 'Map'), candidates))
            result.set(summary)
            if messagebox.askyesno('Confirm public identification', summary + '\n\nDoes this match the publicly visible loading screen?', parent=window):
                for var, candidate in zip((self.own, self.enemy, self.map), candidates):
                    var.set(candidate.value)
                self.provenance.set('Public text candidates · confirmed by user · no spawn/start/end inference')
                self.filter_builds()
                window.destroy()
        ttk.Button(window, text='Propose and confirm', command=propose).pack(pady=8)
        ttk.Button(window, text='Recognise a loading-screen image', command=lambda: self.image_detection(variables, window)).pack(pady=5)

    def image_detection(self, variables, parent):
        from PIL import Image, ImageTk
        from .ocr import read_image
        import tempfile
        path = filedialog.askopenfilename(parent=parent, filetypes=[('Loading screen', '*.png *.jpg *.jpeg *.bmp')])
        if not path:
            return
        image = Image.open(path).convert('RGB')
        scale = min(1, 1050/image.width, 650/image.height)
        preview = image.resize((int(image.width*scale), int(image.height*scale)))
        crop_window = tk.Toplevel(parent)
        crop_window.title('Label publicly visible text — no row identity is guessed')
        crop_window.configure(bg=BG)
        role = tk.StringVar(value='Your army')
        ttk.Combobox(crop_window, textvariable=role, values=['Your army', 'Opponent army', 'Map'], state='readonly').pack(pady=8)
        ttk.Label(crop_window, text='Select a role, then drag a box around its visible text. Repeat for each role.').pack(padx=15, pady=6)
        canvas = tk.Canvas(crop_window, width=preview.width, height=preview.height, highlightthickness=0)
        canvas.pack()
        canvas.image = ImageTk.PhotoImage(preview)
        canvas.create_image(0, 0, anchor='nw', image=canvas.image)
        state = {}
        status = tk.StringVar(value='OCR proposes text; confirm candidates in the previous window.')
        ttk.Label(crop_window, textvariable=status).pack(pady=8)
        def begin(event):
            if state.get('rectangle'):
                canvas.delete(state['rectangle'])
            state['start'] = (event.x, event.y)
            state['rectangle'] = canvas.create_rectangle(event.x, event.y, event.x, event.y, outline=ACCENT, width=2)
        def drag(event):
            if 'start' in state:
                canvas.coords(state['rectangle'], *state['start'], event.x, event.y)
        def finish(event):
            if 'start' not in state:
                return
            x, y = state['start']
            box = (max(0,int(min(x,event.x)/scale)), max(0,int(min(y,event.y)/scale)), min(image.width,int(max(x,event.x)/scale)), min(image.height,int(max(y,event.y)/scale)))
            if box[2]-box[0] < 5 or box[3]-box[1] < 5:
                return
            index = ['Your army', 'Opponent army', 'Map'].index(role.get())
            crop = image.crop(box)
            status.set('Recognising selected public text…')
            def work():
                target = None
                try:
                    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as file:
                        target = Path(file.name)
                    crop.save(target)
                    result = read_image(None, target)
                    self.events.put({'kind':'ocr', 'text':result['text'], 'index':index, 'variables':variables, 'window':crop_window, 'status':status})
                except (ValueError, OSError, __import__('subprocess').TimeoutExpired) as error:
                    self.events.put({'kind':'error', 'message':'OCR: '+str(error)})
                finally:
                    if target:
                        target.unlink(missing_ok=True)
            threading.Thread(target=work, daemon=True).start()
        canvas.bind('<ButtonPress-1>', begin)
        canvas.bind('<B1-Motion>', drag)
        canvas.bind('<ButtonRelease-1>', finish)

    def refresh_note_tips(self):
        """Fixed when a plan is loaded (before the match); never changes mid-match."""
        from .personal_notes import spoken_notes
        self.note_tips = spoken_notes(self.lessons, self.engine.build) if self.speak_notes.get() else {}
        logging.getLogger('zhcoach.notes').info('note_tips_ready count=%s enabled=%s',len(self.note_tips),self.speak_notes.get())

    def notes_changed(self):
        if self.engine.running or not self.operation_allowed('Change personal notes'):
            self.speak_notes.set(not self.speak_notes.get());return
        self.refresh_note_tips();self.save_settings()

    def save_settings(self):
        if not self.operation_allowed('Change runtime configuration'):return
        if self.hotkeys:
            keys={k:v.get() for k,v in self.hotkey_vars.items()}
            if self.hotkeys.keys!=keys:
                from .background import GlobalHotkeys
                self.hotkeys.close();self.hotkeys.thread.join(timeout=1)
                self.hotkeys=GlobalHotkeys(keys,self.events)
        self.settings.update(speech_output=self.output.get(), microphone_enabled=self.mic_on.get(),
                             auto_detection=self.auto_enabled.get(),detection_player_name=self.player_name.get().strip(),
                             lead_seconds=int(self.lead_seconds.get()),speech_rate=int(self.speech_rate.get()),
                             wake_phrase=self.wake.get().strip() or 'Coach', volume=int(self.volume.get()),
                             overlay_opacity=float(self.opacity.get()),speak_my_notes=bool(self.speak_notes.get()),
                             hotkeys={k:v.get() for k,v in self.hotkey_vars.items()})
        if self.overlay:
            self.settings['overlay_geometry'] = self.overlay.geometry()
        self.settings_path.write_text(json.dumps(self.settings, indent=2))

    def close(self):
        # The user may always quit. While a match or recovery is protected the
        # checkpoint is left as ACTIVE_MATCH/RECOVERY_PENDING, so the next
        # launch resumes evidence-gated recovery instead of assuming the match ended.
        if (self.session.protected or self.engine.running) and self.game_verified_absent():
            try:self.session.idle_verified('Close with game process verified absent')
            except Exception:logging.getLogger('zhcoach.session').exception('close_idle_verify_failed')
        if self.session.protected or self.engine.running:
            if not messagebox.askyesno(f'Quit {self.app_name}?',
                    'A match (or an unfinished match check) is in progress.\n\n'
                    f'Quit anyway? Coaching stops now. Next time {self.app_name} opens '
                    'it picks the match back up, or clears it once the game is closed.',
                    icon='warning',default='no',parent=self.root):
                return
            logging.getLogger('zhcoach.safety').warning('user_quit_while_protected checkpoint kept for recovery')
            try:self.session.save()
            except Exception:logging.getLogger('zhcoach.session').exception('final_checkpoint_failed')
        self.stop.set()
        self.preparer.close()
        if self.hotkeys:self.hotkeys.close()
        if self.focus_monitor:self.focus_monitor.close()
        if self.refresh_after:self.root.after_cancel(self.refresh_after)
        if self.match_after:self.root.after_cancel(self.match_after)
        if self.watcher:self.watcher.close()
        self.save_settings()
        if self.voice:
            self.voice.close()
        self.store.db.close()
        self.root.destroy()

    @staticmethod
    def game_verified_absent():
        """True only if no game process AND no game window, on three checks. Any error -> False."""
        try:
            from .safety import game_process_present
            from .windows import find_game_window
            for attempt in range(3):
                if game_process_present() or find_game_window():return False
                if attempt<2:time.sleep(.05)
            return True
        except Exception:
            logging.getLogger('zhcoach.safety').warning('game_absence_check_failed',exc_info=True);return False

    def operation_allowed(self,operation):
        from .safety import ProtectedOperation
        try:self.session.require_idle(operation);return True
        except ProtectedOperation as error:
            self.notice.set(str(error));logging.getLogger('zhcoach.safety').warning('%s',error);return False


def main():
    from .safety import Lease
    from .startup import show_event,service_show_request,loading_notice
    import win32event
    event=show_event(app_folder())
    instance=Lease(app_folder()/'reports/instance.lock')
    try:instance.acquire()
    except ProtectedOperation:
        win32event.SetEvent(event);event.Close()
        logging.getLogger('zhcoach.runtime').info('manual_show_requested_existing_instance')
        return
    try:
        root=tk.Tk();root.withdraw()
        from .branding import icon_path,app_name
        try:  # own taskbar identity, so Windows shows our icon rather than Python's
            import ctypes;ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('ZeroHourTrainer.'+app_name(app_folder()).replace(' ',''))
        except (AttributeError,OSError):pass
        icon=icon_path(app_folder())
        if icon:
            try:root.iconbitmap(default=str(icon))  # every window, splash included
            except tk.TclError:logging.getLogger('zhcoach.runtime').warning('icon_unavailable')
        notice=loading_notice(root,app_folder())
        app = App(root)
        root.update_idletasks()
        from .startup import finish_startup
        if finish_startup(root,app.session,notice):app.first_run_setup()
        def check_show():
            service_show_request(root,app.session,event)
            if not app.stop.is_set():root.after(750,check_show)
        root.after(750,check_show)
        logging.getLogger('zhcoach.runtime').info('application_ready pid=%s protected=%s',os.getpid(),app.session.protected)
        app.root.mainloop()
    finally:
        event.Close();instance.release()
