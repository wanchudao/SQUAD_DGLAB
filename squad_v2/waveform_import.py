"""Convert supported DG-LAB App and Game Hub files to V3 Socket frames."""
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from .waveforms import MAX_FRAMES, validate_frames, validate_name

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_IMPORT_COUNT = 100
NATIVE_PREFIX = 'Dungeonlab+pulse:'
SOCKET_PREFIXES = ('pulse-A:', 'pulse-B:')
SILENCE = (10, 0)
POINT = re.compile(r'([0-9]{1,3}(?:\.[0-9]+)?)-[01]')
INTEGER = re.compile(r'[0-9]{1,3}')
# Editor slider tables from DG-BBS. Conversion is covered by the official
# DG_WAVES_V2_V3_simple.js raw/expectedV3 fixtures.
PERIODS = (
    *range(10, 50), *range(50, 80, 2), *range(80, 100, 5), *range(100, 200, 10),
    200, 233, 266, 300, 333, 366, *range(400, 600, 50), *range(600, 1001, 100),
)
DURATION_TICKS = (
    *range(1, 50), *range(50, 80, 2), 80, 85, 90, 95, *range(100, 200, 10),
    200, 234, 266, 300, 334, 366, 400, 450, 500, 550, 600, 700, 800, 900,
    1000, 1200, 1400, 1600, 1800, 2000, 2500, 3000,
)
IMPORT_HINT = '支持 DG-LAB App 文本 .pulse、包含 .pulse 的 ZIP，以及 V3 Socket / Game Hub 波形 .json、.json5、.txt。'


def _bounded_integers(text, bounds, label):
    fields = text.split(',')
    if len(fields) != len(bounds) or any(INTEGER.fullmatch(field) is None for field in fields):
        raise ValueError(f'{label}参数格式无效')
    values = tuple(int(field) for field in fields)
    if any(not low <= value <= high for value, (low, high) in zip(values, bounds)):
        raise ValueError(f'{label}参数超出支持范围')
    return values


def _frequency_code(period):
    if period <= 100:
        return period
    if period <= 600:
        return 100 + (period - 100) // 5
    return 200 + (period - 600) // 10


def _period(start, end, mode, cycle, cycles, index, points):
    if mode == 1:
        return start
    steps = max(1, points - 1)
    if mode == 2:
        numerator, denominator = cycle * steps + index, cycles * steps
    elif mode == 3:
        numerator, denominator = index, steps
    else:
        numerator, denominator = cycle, max(1, cycles - 1)
    return (start * denominator + (end - start) * numerator) // denominator


def compile_dglab_pulse(text):
    if not text.startswith(NATIVE_PREFIX):
        raise ValueError('缺少 DG-LAB 文本波形标识')
    globals_text, delimiter, payload = text[len(NATIVE_PREFIX):].partition('=')
    if not delimiter:
        raise ValueError('不支持缺少全局参数的旧版 .pulse 文件')
    # The third slider is the V2 high/low-frequency balance. The V3
    # reference frames for these settings use the same frequency encoding.
    rest, speed, _ = _bounded_integers(globals_text, ((0, 100), (1, 4), (0, 16)), '全局')
    if speed not in (1, 2, 4):
        raise ValueError('仅支持 1、2、4 倍的 DG-LAB V3 波形速度')
    sections = payload.split('+section+')
    if not 1 <= len(sections) <= 10:
        raise ValueError('DG-LAB 波形需要 1–10 个小节')
    samples = []
    for number, section in enumerate(sections, 1):
        header, delimiter, shape = section.partition('/')
        if not delimiter:
            raise ValueError(f'第 {number} 小节缺少波形数据')
        start, end, duration, mode, enabled = _bounded_integers(
            header, ((0, len(PERIODS) - 1), (0, len(PERIODS) - 1),
                     (0, len(DURATION_TICKS) - 1), (1, 4), (0, 1)), f'第 {number} 小节')
        points = shape.split(',')
        if not 1 <= len(points) <= 500:
            raise ValueError(f'第 {number} 小节需要 1–500 个波形点')
        amplitudes = []
        for point in points:
            match = POINT.fullmatch(point)
            if match is None or float(match[1]) > 100:
                raise ValueError(f'第 {number} 小节的相对强度或锚点无效')
            amplitudes.append(int(match[1].split('.')[0]))
        if not enabled:
            continue
        repeat = (DURATION_TICKS[duration] + len(points) - 1) // len(points)
        spacing = 4 // speed
        if len(samples) + repeat * len(points) * spacing > MAX_FRAMES * 4:
            raise ValueError('转换后的波形超过 5 分钟')
        for cycle in range(repeat):
            for index, amplitude in enumerate(amplitudes):
                period = _period(PERIODS[start], PERIODS[end], mode, cycle, repeat, index, len(points))
                samples.extend([(_frequency_code(period), amplitude)] * spacing)
    if not samples:
        raise ValueError('没有启用的波形小节')
    samples.extend([SILENCE] * ((-len(samples)) % 4 + 4 * ((rest + 9) // 10)))
    return validate_frames([
        bytes([frequency for frequency, _ in samples[i:i + 4]]
              + [amplitude for _, amplitude in samples[i:i + 4]]).hex().upper()
        for i in range(0, len(samples), 4)
    ])


def _decode_text(data, name):
    try:
        text = data.decode('utf-8-sig').strip()
    except UnicodeError as exc:
        raise ValueError(f'{name} 不是支持的 UTF-8 波形文件') from exc
    if text.startswith(NATIVE_PREFIX):
        return [(name.removeprefix('pulse-') or name, compile_dglab_pulse(text))]
    socket_message = text.startswith(SOCKET_PREFIXES)
    if socket_message:
        text = text.split(':', 1)[1]
    if not text.startswith(('[', '{', '//', '/*')):
        raise ValueError('不支持此波形格式。' + IMPORT_HINT)
    import json5

    try:
        parsed = json5.loads(text, allow_duplicate_keys=False)
        if isinstance(parsed, dict) and parsed.get('type') == 'msg':
            message = parsed.get('message')
            if not isinstance(message, str) or not message.startswith(SOCKET_PREFIXES):
                raise ValueError('Socket 消息仅接受 pulse-A 或 pulse-B 波形数据')
            parsed = json5.loads(message.split(':', 1)[1], allow_duplicate_keys=False)
            socket_message = True
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'{name} 的波形数据无效（{exc}）') from exc
    if socket_message or (isinstance(parsed, list) and parsed and isinstance(parsed[0], str)):
        return [(name, validate_frames(parsed))]
    items = [parsed] if isinstance(parsed, dict) else parsed
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_IMPORT_COUNT:
        raise ValueError(f'Game Hub 文件应包含 1–{MAX_IMPORT_COUNT} 个波形')
    records = []
    for item in items:
        if not isinstance(item, dict) or not {'id', 'name', 'pulseData'} <= item.keys():
            raise ValueError('Game Hub 波形应包含 id、name 和 pulseData')
        if not isinstance(item['id'], str) or not item['id']:
            raise ValueError('Game Hub 波形 id 无效')
        records.append((validate_name(item['name']), validate_frames(item['pulseData'])))
    return records


def read_waveform_file(path):
    path = Path(path)
    if path.suffix.lower() != '.zip':
        with path.open('rb') as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError('波形文件超过 2 MB')
        return _decode_text(data, path.stem)

    try:
        with ZipFile(path) as archive:
            members = [member for member in archive.infolist()
                       if not member.is_dir() and member.filename.lower().endswith('.pulse')]
            if not 1 <= len(members) <= MAX_IMPORT_COUNT:
                raise ValueError(f'ZIP 应包含 1–{MAX_IMPORT_COUNT} 个 DG-LAB .pulse 文件')
            if sum(member.file_size for member in members) > MAX_FILE_BYTES:
                raise ValueError('ZIP 中的波形文件解压后超过 2 MB')
            records = []
            for member in members:
                name = Path(member.filename).stem
                with archive.open(member) as stream:
                    data = stream.read(member.file_size + 1)
                text = data.decode('utf-8-sig').strip()
                if not text.startswith(NATIVE_PREFIX):
                    raise ValueError(f'{name} 不是支持的 DG-LAB 文本 .pulse')
                records.extend(_decode_text(data, name))
            return records
    except (BadZipFile, UnicodeError, NotImplementedError, RuntimeError) as exc:
        raise ValueError('无法读取波形 ZIP，文件可能已损坏、加密或采用不支持的编码') from exc
