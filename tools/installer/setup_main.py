"""Shepherd installer and uninstaller (one script, two PyInstaller builds).

Setup:      Shepherd-Setup-<ver>.exe [/S] [/D=<folder>] [/NODESKTOP]
            Per-user install (no admin): %LOCALAPPDATA%\\Programs\\Shepherd, Start menu and
            desktop shortcuts, and an entry in Settings > Apps with an uninstaller.
Uninstall:  "Uninstall Shepherd.exe" [/S] [/KEEPDATA]
An upgrade keeps the player's settings (config/user.json), reports and logs.
"""
import os, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

APP = 'Shepherd'
PUBLISHER = 'MiDiaN'
VERSION = '1.0.0'
UNINSTALLER = 'Uninstall Shepherd.exe'
MANIFEST = 'install-manifest.txt'
REG_KEY = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\Shepherd'
KEEP = ('config/user.json', 'reports', 'logs')  # player data, never overwritten by setup
BG, PANEL, FG, MUTED, ACCENT = '#101820', '#192630', '#ecf4f7', '#98adbb', '#58d8bc'


def resource(name):
    return Path(getattr(sys, '_MEIPASS', Path(__file__).parent)) / name


def default_folder():
    return Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'Programs' / APP


def shell_folder(name):
    from win32com.shell import shell, shellcon
    return Path(shell.SHGetFolderPath(0, getattr(shellcon, name), 0, 0))


def shortcut_paths():
    return {'start': shell_folder('CSIDL_PROGRAMS') / f'{APP}.lnk', 'desktop': shell_folder('CSIDL_DESKTOPDIRECTORY') / f'{APP}.lnk'}


def make_shortcut(link, target, folder, icon):
    import win32com.client
    shortcut = win32com.client.Dispatch('WScript.Shell').CreateShortcut(str(link))
    shortcut.TargetPath = str(target); shortcut.WorkingDirectory = str(folder)
    shortcut.IconLocation = f'{icon},0'; shortcut.Description = f'{APP} by {PUBLISHER}'
    shortcut.Save()


def running_from(folder, exclude=None):
    """Processes whose executable lives in the install folder (Shepherd must be closed first)."""
    import win32process
    sys.path.insert(0, str(resource('.')))
    found = []
    folder = str(Path(folder).resolve()).casefold()
    for pid in win32process.EnumProcesses():
        if pid in (os.getpid(), exclude):
            continue
        image = process_image(pid)
        if image and image.casefold().startswith(folder + os.sep):
            found.append(image)
    return found


def process_image(pid):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768); buffer = ctypes.create_unicode_buffer(size.value)
        return buffer.value if kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) else None
    finally:
        kernel.CloseHandle(handle)


def install(folder, desktop=True, progress=lambda text, fraction: None, cnc_folder=None):
    folder = Path(folder)
    if running_from(folder):
        raise RuntimeError(f'{APP} is running. Close it, then run setup again.')
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    with zipfile.ZipFile(resource('payload.zip')) as payload:
        members = [m for m in payload.infolist() if not m.is_dir()]
        for index, member in enumerate(members, 1):
            relative = member.filename
            target = folder / relative
            if any(relative == k or relative.startswith(k + '/') for k in KEEP) and target.exists() \
                    and not relative.startswith('reports/cache/'):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with payload.open(member) as source, open(target, 'wb') as out:
                shutil.copyfileobj(source, out, 1024 * 1024)
            written.append(relative)
            if index % 25 == 0 or index == len(members):
                progress(f'Copying files ({index}/{len(members)})', index / len(members))
    (folder / MANIFEST).write_text('\n'.join(written), encoding='utf-8')
    progress('Creating shortcuts', 1.0)
    exe, icon = folder / f'{APP}.exe', folder / 'assets/shepherd.ico'
    links = shortcut_paths()
    make_shortcut(links['start'], exe, folder, icon)
    if desktop:
        make_shortcut(links['desktop'], exe, folder, icon)
    import winreg
    size_kb = sum((folder / r).stat().st_size for r in written) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
        for name, value in (('DisplayName', APP), ('DisplayVersion', VERSION), ('Publisher', PUBLISHER),
                            ('DisplayIcon', str(icon)), ('InstallLocation', str(folder)),
                            ('UninstallString', f'"{folder / UNINSTALLER}"'),
                            ('QuietUninstallString', f'"{folder / UNINSTALLER}" /S')):
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        for name, value in (('NoModify', 1), ('NoRepair', 1), ('EstimatedSize', size_kb)):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)
    progress('Looking for your C&C Remastered intro and portrait', 1.0)
    return folder, prepare_intro(folder, cnc_folder)


def prepare_intro(folder, cnc_folder=None):
    """Copy Sheppard's greeting and portrait from the player's own Tiberian Dawn data. None ship in setup."""
    command = [str(Path(folder) / f'{APP}.exe'), '--prepare-intro'] + ([str(cnc_folder)] if cnc_folder else [])
    try:
        return subprocess.run(command, cwd=folder, timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def uninstall(folder, keep_data=False):
    folder = Path(folder)
    if running_from(folder):
        raise RuntimeError(f'{APP} is running. Close it, then uninstall again.')
    for link in shortcut_paths().values():
        link.unlink(missing_ok=True)
    import winreg
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_KEY)
    except FileNotFoundError:
        pass
    if not (folder / f'{APP}.exe').exists() and not (folder / MANIFEST).exists():
        return  # Nothing of ours here: never delete an unknown folder.
    if keep_data:
        manifest = folder / MANIFEST
        for relative in manifest.read_text(encoding='utf-8').splitlines() if manifest.exists() else []:
            (folder / relative).unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        (folder / UNINSTALLER).unlink(missing_ok=True)
        for path in sorted(folder.rglob('*'), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()
    else:
        shutil.rmtree(folder, ignore_errors=True)


def relaunch_from_temp(folder, args):
    """An exe cannot delete itself: run a temporary copy that removes the install folder."""
    copy = Path(tempfile.gettempdir()) / f'shepherd-uninstall-{os.getpid()}.exe'
    shutil.copy2(sys.executable, copy)
    subprocess.Popen([str(copy), '--from-temp', str(folder)] + args, close_fds=True)


def schedule_self_delete():
    if getattr(sys, 'frozen', False) and Path(sys.executable).name.startswith('shepherd-uninstall-'):
        subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 4 >nul & del "{sys.executable}"', shell=True,
                         creationflags=subprocess.CREATE_NO_WINDOW)


# ---------------------------------------------------------------- user interface

def window(title):
    import tkinter as tk
    root = tk.Tk(); root.title(title); root.configure(bg=BG); root.resizable(False, False)
    try:
        root.iconbitmap(default=str(resource('shepherd.ico')))
    except tk.TclError:
        pass
    return root


def setup_gui(folder, desktop):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    root = window(f'{APP} Setup')
    style = ttk.Style(root); style.theme_use('clam')
    style.configure('TCheckbutton', background=BG, foreground=FG)
    style.configure('Horizontal.TProgressbar', background=ACCENT, troughcolor=PANEL)
    tk.Label(root, text='S H E P H E R D', font=('Segoe UI Semibold', 20), bg=BG, fg=ACCENT).pack(padx=30, pady=(24, 0))
    tk.Label(root, text=f'Zero Hour build-order coach  ·  by {PUBLISHER}  ·  v{VERSION}', bg=BG, fg=MUTED).pack()
    body = tk.Frame(root, bg=BG); body.pack(fill='x', padx=30, pady=18)
    tk.Label(body, text='Install to', bg=BG, fg=FG).grid(row=0, column=0, sticky='w')
    path = tk.StringVar(value=str(folder))
    tk.Entry(body, textvariable=path, width=46, bg=PANEL, fg=FG, insertbackground=FG, relief='flat').grid(row=1, column=0, sticky='we', ipady=4)
    def browse():
        chosen = filedialog.askdirectory(initialdir=path.get())
        if chosen: path.set(str(Path(chosen) / APP) if Path(chosen).name != APP else chosen)
    ttk.Button(body, text='Browse…', command=browse).grid(row=1, column=1, padx=(8, 0))
    want_desktop = tk.BooleanVar(value=desktop)
    ttk.Checkbutton(body, text='Create a desktop shortcut', variable=want_desktop).grid(row=2, column=0, sticky='w', pady=(10, 0))
    tk.Label(body, text='C&C Remastered folder for the intro and portrait (optional, found automatically)', bg=BG, fg=MUTED).grid(row=3, column=0, columnspan=2, sticky='w', pady=(12, 0))
    cnc = tk.StringVar(value='')
    tk.Entry(body, textvariable=cnc, width=46, bg=PANEL, fg=FG, insertbackground=FG, relief='flat').grid(row=4, column=0, sticky='we', ipady=4)
    ttk.Button(body, text='Browse…', command=lambda: cnc.set(filedialog.askdirectory() or cnc.get())).grid(row=4, column=1, padx=(8, 0))
    status = tk.StringVar(value='No admin rights needed. Settings and reports are kept on upgrade.')
    tk.Label(root, textvariable=status, bg=BG, fg=MUTED).pack(padx=30, anchor='w')
    bar = ttk.Progressbar(root, length=420, mode='determinate', maximum=1.0); bar.pack(padx=30, pady=(6, 0))
    buttons = tk.Frame(root, bg=BG); buttons.pack(fill='x', padx=30, pady=18)
    def progress(text, fraction):
        status.set(text); bar['value'] = fraction; root.update()
    def run():
        install_button.state(['disabled'])
        try:
            target, intro = install(path.get(), want_desktop.get(), progress, cnc.get().strip() or None)
        except Exception as error:
            install_button.state(['!disabled']); status.set('Setup did not finish.')
            messagebox.showerror(f'{APP} Setup', str(error)); return
        status.set(f'{APP} is installed.' + (' Intro and portrait added from your C&C copy.' if intro else ' No C&C Remastered found: using the Shepherd splash.'))
        install_button.config(text='Launch Shepherd', command=lambda: (subprocess.Popen([str(target / f'{APP}.exe')], cwd=target), root.destroy()))
        install_button.state(['!disabled']); cancel.config(text='Close')
    install_button = ttk.Button(buttons, text='Install', command=run); install_button.pack(side='right')
    cancel = ttk.Button(buttons, text='Cancel', command=root.destroy); cancel.pack(side='right', padx=8)
    root.mainloop()


def uninstall_gui(folder):
    from tkinter import messagebox
    root = window(f'Uninstall {APP}'); root.withdraw()
    answer = messagebox.askyesnocancel(f'Uninstall {APP}',
                                       f'Remove {APP} from this PC?\n\nYes: remove everything, including your settings and reports.\n'
                                       'No: remove the program but keep your settings and reports.', parent=root)
    if answer is None:
        return
    try:
        uninstall(folder, keep_data=not answer)
        messagebox.showinfo(f'Uninstall {APP}', f'{APP} has been removed.', parent=root)
    except Exception as error:
        messagebox.showerror(f'Uninstall {APP}', str(error), parent=root)


def main(argv):
    flags = {a.upper() for a in argv if a.startswith('/')}
    silent = '/S' in flags
    target = next((a[3:] for a in argv if a.upper().startswith('/D=')), None)
    is_uninstaller = '--uninstall' in argv or Path(sys.executable).name.lower().startswith(('uninstall', 'shepherd-uninstall-'))
    if is_uninstaller:
        if '--from-temp' in argv:
            folder = Path(argv[argv.index('--from-temp') + 1])
        else:
            folder = Path(sys.executable).parent if getattr(sys, 'frozen', False) else default_folder()
            if getattr(sys, 'frozen', False):
                relaunch_from_temp(folder, [a for a in argv if a.startswith('/')]); return 0
        try:
            if silent: uninstall(folder, keep_data='/KEEPDATA' in flags)
            else: uninstall_gui(folder)
        finally:
            schedule_self_delete()
        return 0
    folder = Path(target) if target else default_folder()
    cnc = next((a[5:] for a in argv if a.upper().startswith('/CNC=')), None)
    if silent:
        _folder, intro = install(folder, desktop='/NODESKTOP' not in flags, cnc_folder=cnc)
        print('intro=' + ('yes' if intro else 'no')); return 0
    setup_gui(folder, desktop='/NODESKTOP' not in flags)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as error:
        if '/S' in {a.upper() for a in sys.argv[1:]}:
            sys.exit(f'{APP} setup failed: {error}')
        raise
