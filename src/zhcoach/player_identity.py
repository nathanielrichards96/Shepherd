"""Read only the game's saved offline identity; never army/hidden match state.

SkirmishGameOptionsMenu.cpp:201 getUserName / :357 update preferences;
Common/System/QuotedPrintable.cpp UnicodeStringToQuotedPrintable stores UTF-16LE
bytes, with non-alphanumeric bytes encoded as _XX.
"""
from pathlib import Path
import re


def _default_path():
    # Known-folder lookup failures (pywintypes.error/com_error are not OSError)
    # must fail closed to unknown identity rather than escape into the watcher.
    try:
        from win32com.shell import shell, shellcon
        documents=Path(shell.SHGetFolderPath(0,shellcon.CSIDL_PERSONAL,0,0))
    except Exception:
        return None
    return documents/'Command and Conquer Generals Zero Hour Data'/'Skirmish.ini'


def read_skirmish_name(path=None):
    try:
        if path is None:
            path=_default_path()
            if path is None:return None
        with Path(path).open('rb') as stream:
            raw=stream.read(65537)
        if len(raw)>65536:return None
        matches=re.findall(r'^\s*UserName\s*=\s*(\S+)\s*$',raw.decode('ascii'),re.M)
        if len(matches)!=1:return None
        encoded=matches[0]
        if not re.fullmatch(r'(?:[A-Za-z0-9]|_[0-9a-fA-F]{2})+',encoded):return None
        decoded=bytearray()
        i=0
        while i<len(encoded):
            if encoded[i]=='_':decoded.append(int(encoded[i+1:i+3],16));i+=3
            else:decoded.append(ord(encoded[i]));i+=1
        name=bytes(decoded).decode('utf-16-le').strip()
        if not name or len(name)>128 or any(ord(c)<32 for c in name):return None
        return name
    except (OSError,ValueError,ImportError):
        return None
