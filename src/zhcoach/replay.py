"""Read-only retail GENREP parser. Never called as a live match feed."""
from dataclasses import dataclass
from pathlib import Path
import struct


class ReplayError(ValueError):
    pass


class Reader:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def take(self, count):
        if count < 0 or self.pos + count > len(self.data):
            raise ReplayError('Truncated replay at byte ' + str(self.pos))
        out = self.data[self.pos:self.pos + count]
        self.pos += count
        return out

    def unpack(self, fmt):
        return struct.unpack('<' + fmt, self.take(struct.calcsize('<' + fmt)))

    def string(self, wide=False):
        units, width = [], 2 if wide else 1
        for _ in range(32768):
            part = self.take(width)
            if part == b'\0' * width:
                return b''.join(units).decode('utf-16-le' if wide else 'utf-8', errors='replace')
            units.append(part)
        raise ReplayError('Replay string is too long')


def parse_options(text):
    fields = dict(x.split('=', 1) for x in text.split(';') if '=' in x)
    if not all(k in fields for k in ('M', 'S', 'SC')) or len(fields['M']) < 3:
        raise ReplayError('Unsupported replay GameInfo')
    try:
        int(fields['M'][:2], 16)
        players = []
        for slot, value in enumerate(fields['S'].split(':')):
            if value.startswith('H'):
                p = value[1:].rsplit(',', 8)
                if len(p) != 9:
                    raise ReplayError('Invalid human slot')
                players.append({'slot': slot, 'name': p[0], 'template_index': int(p[5]),
                                'position_index': int(p[6]), 'team': int(p[7]), 'kind': 'Human'})
            elif value.startswith('C'):
                p = value.split(',')
                if len(p) != 5:
                    raise ReplayError('Invalid AI slot')
                players.append({'slot': slot, 'name': p[0], 'template_index': int(p[2]),
                                'position_index': int(p[3]), 'team': int(p[4]), 'kind': 'AI'})
            elif value not in ('', 'X', 'O'):
                raise ReplayError('Unknown slot encoding')
        return fields['M'][2:], players, int(fields['SC'])
    except (ValueError, IndexError) as ex:
        raise ReplayError('Malformed game options') from ex


# Derived from retail MessageStream.h, not inferred unit identities.
COMMAND_NAMES = {1045: 'MSG_QUEUE_UPGRADE', 1047: 'MSG_QUEUE_UNIT_CREATE',
                 1048: 'MSG_CANCEL_UNIT_CREATE', 1049: 'MSG_DOZER_CONSTRUCT',
                 1050: 'MSG_DOZER_CONSTRUCT_LINE', 1051: 'MSG_DOZER_CANCEL_CONSTRUCT',
                 1052: 'MSG_SELL'}
ARG_SIZES = {0: 4, 1: 4, 2: 1, 3: 4, 4: 4, 5: 4, 6: 12, 7: 8, 8: 16, 9: 4, 10: 2}


def parse_replay(path, logic_fps=None):
    # Retail defaults to 30; modern GO recordings can use 60 logic ticks.
    # The header's max_fps is a limiter, not a reliable logic-rate identifier.
    # Callers must supply independently verified timing for those recordings.
    timing_assumed=logic_fps is None
    if logic_fps is None:logic_fps=30
    if logic_fps not in (30,60):raise ReplayError('Replay logic rate must be 30 or 60, independently verified')
    path = Path(path)
    if path.stat().st_size > 128 * 1024 * 1024:
        raise ReplayError('Replay exceeds the 128 MB safety limit')
    r = Reader(path.read_bytes())
    if r.take(6) != b'GENREP':
        raise ReplayError('Not a GENREP replay')
    start, end, duration = r.unpack('III')
    flags = r.take(10)
    name = r.string(True)
    r.take(16)  # Windows SYSTEMTIME
    version, build_time = r.string(True), r.string(True)
    version_number, exe_crc, ini_crc = r.unpack('III')
    if version_number not in (0x10004,):
        raise ReplayError(f'Unsupported game version 0x{version_number:x}; expected retail 1.04')
    options = r.string()
    map_path, players, cash = parse_options(options)
    try:
        local_slot = int(r.string())
    except ValueError as ex:
        raise ReplayError('Invalid local slot') from ex
    if not -1 <= local_slot < 8:
        raise ReplayError('Invalid local slot')
    difficulty, game_mode, rank_points, max_fps = r.unpack('iiii')
    events, last_frame, partial = [], 0, None
    while r.pos < len(r.data):
        record_start = r.pos
        try:
            frame, command, player = r.unpack('IIi')
            groups = r.unpack('B')[0]
            if frame < last_frame or frame > logic_fps * 86400 or groups > 32:
                raise ReplayError('Invalid replay record')
            descriptors = [r.unpack('BB') for _ in range(groups)]
            args = []
            for kind, count in descriptors:
                if kind not in ARG_SIZES or count > 128:
                    raise ReplayError('Unsupported replay argument descriptor')
                for _ in range(count):
                    raw = r.take(ARG_SIZES[kind])
                    if kind in (0, 3, 4, 5, 9):
                        value = struct.unpack('<I', raw)[0]
                    elif kind == 2:
                        value = bool(raw[0])
                    elif kind == 1:
                        value = struct.unpack('<f', raw)[0]
                    else:
                        value = raw.hex()
                    args.append({'type': kind, 'value': value})
            last_frame = frame
            if command in COMMAND_NAMES:
                events.append({'frame': frame, 'seconds': frame / logic_fps, 'player_index': player,
                               'command': COMMAND_NAMES[command], 'arguments': args})
        except ReplayError as error:
            partial = f'{error}; stopped at byte {record_start}; remaining metrics unavailable'
            break
    return {'file': str(path), 'name': name, 'version': version, 'build_time': build_time,
            'version_number': version_number, 'map': map_path, 'players': players,
            'local_slot': local_slot, 'duration_seconds': duration / logic_fps,
            'last_command_seconds': last_frame / logic_fps, 'start_timestamp': start, 'end_timestamp': end,
            'logic_frames_per_second':logic_fps,'timing_assumed':timing_assumed,'header_max_fps':max_fps,
            'finalized_header': bool(start and end and duration), 'starting_cash': cash,
            'flags': list(flags), 'events': events, 'partial_warning': partial,
            'limitations': ['Events are player requests, not confirmed completion.',
                            'Template indices have no verified army mapping for this installation.',
                            'Income, unit composition and build success require game simulation.',
                            'Replay player indices are not automatically mapped to lobby slots.']}
