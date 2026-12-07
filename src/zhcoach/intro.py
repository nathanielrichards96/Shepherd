"""Launch intro: play the player's own copy of the GDI mission 1 greeting, else nothing.

Shepherd never ships game audio. On launch it looks, in order, for:
  1. config "intro_clip": an explicit path to a .wav/.mp3/.mp4 the player chose;
  2. intro.wav / intro.mp3 / intro.mp4 dropped next to Shepherd;
  3. a copy it extracted earlier on this PC (reports/cache/intro-gdi1.wav);
  4. the player's own installed Tiberian Dawn data (C&C Remastered Collection on
     Steam/EA, or The First Decade/freeware TD folders): MOVIES.MIX -> GDI1.VQA,
     decoded locally and cached as (3). The cache stays on this PC and is never
     packaged (build_export.py copies only config/, data/, build_orders/).
If none is found the caller just shows the Shepherd splash in silence.
"""
import logging
import os
from pathlib import Path
import struct
import wave

LOG = logging.getLogger('zhcoach.intro')
CLIP_NAMES = ('intro.wav', 'intro.mp3', 'intro.mp4')
CACHE_NAME = 'reports/cache/intro-gdi1.wav'
VQA_NAME = 'GDI1.VQA'
PORTRAIT_NAMES = ('portrait.png', 'portrait.jpg', 'portrait.gif')
# Author-made media shipped with the package (e.g. MiDiaN's own voice). A file the
# player drops beside the exe still wins; EA's clip from their install comes after.
MEDIA = 'media/'
PORTRAIT_CACHE = 'reports/cache/portrait-gdi1.png'
PORTRAIT_FRAME, PORTRAIT_CROP = 48, (48, 0, 262, 156)  # 3.2 s: Sheppard facing camera; crop to him
# The greeting opens the briefing; keep only that line, not the whole briefing.
CLIP_START, CLIP_END = 1.9, 5.45  # 'Are you picking this up?' 2.45-3.25 s, 'Good.' 4.80-4.95 s

_STEPS = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
          73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408,
          449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
          2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630,
          9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767]
_INDEX = [-1, -1, -1, -1, 2, 4, 6, 8]


def mix_id(name):
    """Westwood TD/RA MIX entry id (rotate-left-1 and add, over uppercase 4-byte words)."""
    data = name.upper().encode('ascii')
    data += b'\0' * (-len(data) % 4)
    value = 0
    for (word,) in struct.iter_unpack('<I', data):
        value = (((value << 1) | (value >> 31)) + word) & 0xFFFFFFFF
    return value


def read_mix_entry(path, name, limit=64 * 1024 * 1024):
    """Return one file from an unencrypted Tiberian Dawn MIX, or None."""
    wanted = mix_id(name)
    with open(path, 'rb') as stream:
        count, _size = struct.unpack('<HI', stream.read(6))
        if count == 0 or count > 4096:
            return None  # Encrypted/RA-flagged archives are not Tiberian Dawn movie MIXes.
        table = stream.read(12 * count)
        for offset in range(0, len(table), 12):
            ident, start, length = struct.unpack_from('<III', table, offset)
            if ident == wanted:
                if length > limit:
                    return None
                stream.seek(6 + 12 * count + start)
                data = stream.read(length)
                return data if len(data) == length else None
    return None


def vqa_audio(data, max_seconds=None):
    """Decode a VQA's SND2 (Westwood IMA ADPCM) audio to (rate, channels, pcm16 bytes)."""
    if data[:4] != b'FORM' or data[8:12] != b'WVQA':
        raise ValueError('not a VQA')
    rate, channels = 22050, 1
    predictor, index = 0, 0
    out = bytearray()
    pos = 12
    while pos + 8 <= len(data):
        tag = data[pos:pos + 4]
        size = struct.unpack('>I', data[pos + 4:pos + 8])[0]
        body = data[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)
        if tag == b'VQHD' and len(body) >= 26:
            rate = struct.unpack_from('<H', body, 24)[0] or 22050
            channels = body[26] if len(body) > 26 and body[26] else 1
        elif tag == b'SND2':
            if max_seconds and len(out) >= max_seconds * rate * 2:
                break
            for byte in body:
                for code in (byte & 0x0F, byte >> 4):
                    step = _STEPS[index]
                    diff = step >> 3
                    if code & 1: diff += step >> 2
                    if code & 2: diff += step >> 1
                    if code & 4: diff += step
                    predictor = predictor - diff if code & 8 else predictor + diff
                    predictor = max(-32768, min(32767, predictor))
                    index = max(0, min(88, index + _INDEX[code & 7]))
                    out += struct.pack('<h', predictor)
    if channels != 1:
        raise ValueError('only mono VQA audio is supported')
    return rate, channels, bytes(out)


def lcw(source, limit):
    """Westwood Format80/LCW decompression (absolute-offset variant used by TD VQA v2)."""
    out = bytearray(); i = 0; n = len(source)
    while i < n and len(out) < limit:
        c = source[i]; i += 1
        if not c & 0x80:
            count = (c >> 4) + 3; pos = len(out) - (((c & 0x0F) << 8) | source[i]); i += 1
            if pos < 0: raise ValueError('LCW relative copy before start')
            for k in range(count): out.append(out[pos + k])
        elif c == 0x80:
            break
        elif not c & 0x40:
            count = c & 0x3F; out += source[i:i + count]; i += count
        elif c == 0xFE:
            count, value = struct.unpack_from('<HB', source, i); i += 3; out += bytes([value]) * count
        else:
            if c == 0xFF:
                count, pos = struct.unpack_from('<HH', source, i); i += 4
            else:
                count = (c & 0x3F) + 3; (pos,) = struct.unpack_from('<H', source, i); i += 2
            for k in range(count): out.append(out[pos + k])
    return bytes(out[:limit])


def _chunks(data, start, end):
    pos = start
    while pos + 8 <= end:
        tag = data[pos:pos + 4]; size = struct.unpack('>I', data[pos + 4:pos + 8])[0]
        yield tag, data[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)


def vqa_frame(data, wanted):
    """Decode frame `wanted` of an 8-bit VQA v2 (Tiberian Dawn) to (width, height, RGB bytes)."""
    if data[:4] != b'FORM' or data[8:12] != b'WVQA':
        raise ValueError('not a VQA')
    header = None; codebook = b''; parts = []; palette = bytes(768); frame = -1
    for tag, body in _chunks(data, 12, len(data)):
        if tag == b'VQHD':
            header = body
            version, _flags, frames, width, height, bw, bh, _fps, cb_parts = struct.unpack_from('<HHHHHBBBB', body)
            if version != 2 or (bw, bh) != (4, 2) or wanted >= frames:
                raise ValueError('unsupported VQA layout')
        elif tag == b'VQFR':
            if header is None: raise ValueError('frame before header')
            frame += 1; pointers = None
            for sub, part in _chunks(body, 0, len(body)):
                if sub == b'CBF0': codebook = part
                elif sub == b'CBFZ': codebook = lcw(part, 0x10000 * 8)
                elif sub in (b'CBP0', b'CBPZ'): parts.append((sub, part))
                elif sub == b'CPL0': palette = part[:768]
                elif sub == b'CPLZ': palette = lcw(part, 768)
                elif sub == b'VPT0': pointers = part
                elif sub == b'VPTZ': pointers = lcw(part, (width // 4) * (height // 2) * 2)
            if frame == wanted:
                if pointers is None: raise ValueError('frame has no vectors')
                cols, rows = width // 4, height // 2; blocks = cols * rows
                indexed = bytearray(width * height)
                for b in range(blocks):
                    lo, hi = pointers[b], pointers[b + blocks]
                    x, y = (b % cols) * 4, (b // cols) * 2
                    cell = bytes([lo]) * 8 if hi == 0x0F else codebook[(hi * 256 + lo) * 8:(hi * 256 + lo) * 8 + 8]
                    if len(cell) != 8: raise ValueError('codebook index out of range')
                    indexed[y * width + x:y * width + x + 4] = cell[:4]
                    indexed[(y + 1) * width + x:(y + 1) * width + x + 4] = cell[4:]
                palette = (bytes(palette) + bytes(768))[:768]
                lut = [bytes(min(255, (palette[3 * k + j] & 0x3F) * 255 // 63) for j in range(3)) for k in range(256)]
                return width, height, b''.join(lut[p] for p in indexed)
            if len(parts) >= cb_parts:
                joined = b''.join(p for _, p in parts)
                codebook = lcw(joined, 0x10000 * 8) if parts[0][0] == b'CBPZ' else joined
                parts = []
    raise ValueError('frame not found')


def write_wav(path, rate, pcm, start=CLIP_START, end=CLIP_END, fade=0.15):
    first, last = int(start * rate) * 2, min(len(pcm), int(end * rate) * 2)
    samples = list(struct.unpack(f'<{(last - first) // 2}h', pcm[first:last]))
    ramp = int(fade * rate)
    for i in range(min(ramp, len(samples))):
        samples[-1 - i] = int(samples[-1 - i] * i / ramp)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    with wave.open(str(temporary), 'wb') as target:
        target.setnchannels(1); target.setsampwidth(2); target.setframerate(rate)
        target.writeframes(struct.pack(f'<{len(samples)}h', *samples))
    os.replace(temporary, path)
    return path


def _steam_libraries():
    roots = []
    for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles')):
        if base:
            roots.append(Path(base) / 'Steam')
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as key:
            roots.insert(0, Path(winreg.QueryValueEx(key, 'SteamPath')[0]))
    except OSError:
        pass
    libraries = []
    for root in roots:
        libraries.append(root / 'steamapps')
        try:
            text = (root / 'steamapps/libraryfolders.vdf').read_text(encoding='utf-8', errors='ignore')
        except OSError:
            continue
        for line in text.splitlines():
            parts = line.strip().split('"')
            if len(parts) >= 4 and parts[1] == 'path':
                libraries.append(Path(parts[3].replace('\\\\', '\\')) / 'steamapps')
    return list(dict.fromkeys(libraries))


def candidate_mixes():
    """Places a Tiberian Dawn MOVIES.MIX (holding GDI1.VQA) is usually installed."""
    games = []
    for library in _steam_libraries():
        games.append(library / 'common/CnCRemastered')
    for base in filter(None, (os.environ.get('ProgramFiles'), os.environ.get('ProgramFiles(x86)'))):
        for name in ('EA Games/Command and Conquer Remastered Collection',
                     'EA Games/CnCRemastered', 'Origin Games/CnCRemastered',
                     'EA Games/Command & Conquer The First Decade/Command & Conquer(tm)',
                     'Westwood/C&C95', 'C&C95'):
            games.append(Path(base) / name)
    for game in games:
        for sub in ('Data/CNCDATA/TIBERIAN_DAWN/CD1', 'Data/CNCDATA/TIBERIAN_DAWN/CD2', ''):
            yield game / sub / 'MOVIES.MIX'


def _install_vqa(extra=None):
    mixes = list(candidate_mixes())
    if extra:
        extra = Path(extra)
        if extra.suffix.upper() == '.MIX':
            mixes.insert(0, extra)
        else:
            for sub in ('Data/CNCDATA/TIBERIAN_DAWN/CD1', 'Data/CNCDATA/TIBERIAN_DAWN/CD2', 'CNCDATA/TIBERIAN_DAWN/CD1', 'TIBERIAN_DAWN/CD1', 'CD1', ''):
                mixes.insert(0, extra / sub / 'MOVIES.MIX')
    for mix in mixes:
        try:
            if mix.is_file():
                data = read_mix_entry(mix, VQA_NAME)
                if data:
                    return mix, data
        except (OSError, ValueError, struct.error):
            LOG.warning('intro_mix_unreadable source=%s', mix, exc_info=True)
    return None, None


def write_portrait(path, data):
    """Save Sheppard's briefing frame, cropped to him, as a PNG (needs Pillow)."""
    from PIL import Image
    width, height, rgb = vqa_frame(data, PORTRAIT_FRAME)
    image = Image.frombytes('RGB', (width, height), rgb).crop(PORTRAIT_CROP)
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.stem + '.tmp.png')
    image.save(temporary); os.replace(temporary, path)
    return path


def extract_from_install(folder, extra=None):
    """Cache the greeting and the portrait from this PC's own Tiberian Dawn data, once."""
    folder = Path(folder)
    clip, portrait = folder / CACHE_NAME, folder / PORTRAIT_CACHE
    if clip.is_file() and portrait.is_file():
        return
    mix, data = _install_vqa(extra)
    if not data:
        return
    if not clip.is_file():
        try:
            rate, _channels, pcm = vqa_audio(data, CLIP_END + 0.5)
            write_wav(clip, rate, pcm); LOG.info('intro_extracted source=%s', mix)
        except (OSError, ValueError, struct.error):
            LOG.warning('intro_extract_failed source=%s', mix, exc_info=True)
    if not portrait.is_file():
        try:
            write_portrait(portrait, data); LOG.info('portrait_extracted source=%s', mix)
        except (OSError, ValueError, struct.error, IndexError, ImportError):
            LOG.warning('portrait_extract_failed source=%s', mix, exc_info=True)


def find_clip(folder, settings=None):
    """Return a playable intro clip path on this PC, or None. Never raises."""
    try:
        folder = Path(folder)
        settings = settings or {}
        if settings.get('intro_enabled') is False:
            return None
        chosen = settings.get('intro_clip')
        if chosen and Path(chosen).is_file():
            return Path(chosen)
        for name in CLIP_NAMES + tuple(MEDIA + n for n in CLIP_NAMES):
            if (folder / name).is_file():
                return folder / name
        cache = folder / CACHE_NAME
        if not cache.is_file():
            extract_from_install(folder)
        return cache if cache.is_file() else None
    except Exception:
        LOG.warning('intro_lookup_failed', exc_info=True)
        return None


def find_portrait(folder, settings=None):
    """Return a portrait image path (player's own file or their install's frame), or None."""
    try:
        folder = Path(folder)
        settings = settings or {}
        if settings.get('portrait_enabled') is False:
            return None
        chosen = settings.get('portrait_image')
        if chosen and Path(chosen).is_file():
            return Path(chosen)
        for name in PORTRAIT_NAMES + tuple(MEDIA + n for n in PORTRAIT_NAMES):
            if (folder / name).is_file():
                return folder / name
        cache = folder / PORTRAIT_CACHE
        if not cache.is_file():
            extract_from_install(folder)
        return cache if cache.is_file() else None
    except Exception:
        LOG.warning('portrait_lookup_failed', exc_info=True)
        return None

class Player:
    """Asynchronous, focus-neutral playback: winsound for WAV, MCI for mp3/mp4 audio."""
    def __init__(self):
        self.alias = None

    def play(self, path):
        path = Path(path)
        try:
            if path.suffix.lower() == '.wav':
                import winsound
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            else:
                import ctypes
                send = ctypes.windll.winmm.mciSendStringW
                self.alias = 'shepherd_intro'
                kind = 'mpegvideo'
                if send(f'open "{path}" type {kind} alias {self.alias}', None, 0, None):
                    self.alias = None; return False
                send(f'play {self.alias}', None, 0, None)
            LOG.info('intro_playing path=%s', path.name)
            return True
        except Exception:
            LOG.warning('intro_play_failed', exc_info=True)
            return False

    def stop(self):
        try:
            import winsound
            winsound.PlaySound(None, 0)
            if self.alias:
                import ctypes
                ctypes.windll.winmm.mciSendStringW(f'close {self.alias}', None, 0, None)
                self.alias = None
        except Exception:
            pass
