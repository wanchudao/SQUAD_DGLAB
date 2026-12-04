"""Built-in and user waveforms as DG-LAB V3 100 ms protocol frames."""
from functools import lru_cache
import json
import logging
import os
import re
import tempfile
from threading import RLock
from uuid import uuid4

from .config import resources, user_dir

MAX_FRAMES = 3000
FRAME_PATTERN = re.compile(r'[0-9A-Fa-f]{16}')
CUSTOM_ID = re.compile(r'custom_[0-9a-f]{32}')
_LOCK = RLock()


def validate_frames(pulse):
    if not isinstance(pulse, list) or not 1 <= len(pulse) <= MAX_FRAMES:
        raise ValueError(f'每个波形需要 1–{MAX_FRAMES} 帧（最长 5 分钟）')
    frames = []
    for index, frame in enumerate(pulse, 1):
        if not isinstance(frame, str) or FRAME_PATTERN.fullmatch(frame) is None:
            raise ValueError(f'第 {index} 帧必须为 16 位十六进制字符串')
        data = bytes.fromhex(frame)
        if any(not 10 <= x <= 240 for x in data[:4]) or any(x > 100 for x in data[4:]):
            raise ValueError(f'第 {index} 帧数值越界，频率编码应为 10–240，相对强度应为 0–100')
        frames.append(frame.upper())
    return frames


def validate_name(value):
    if isinstance(value, str):
        value = value.strip()
        if 1 <= len(value) <= 100 and value.isprintable():
            return value
    raise ValueError('波形名称须包含 1–100 个可显示字符')


@lru_cache(maxsize=1)
def _builtins():
    value = json.loads((resources() / 'runtime/waveform_catalog.json').read_text(encoding='utf-8'))
    if not isinstance(value, dict) or not {'bleeding', 'incap', 'death'} <= value.keys():
        raise ValueError('波形模板目录不完整')
    names = set()
    for item in value.values():
        name = validate_name(item['name'])
        if name in names:
            raise ValueError('内置波形模板名称重复')
        names.add(name)
        item['pulse'] = validate_frames(item['pulse'])
    return value


@lru_cache(maxsize=4)
def _read_library(path, revision):
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('自定义波形库应为对象')
    for key, item in data.items():
        if CUSTOM_ID.fullmatch(key) is None or not isinstance(item, dict):
            raise ValueError('自定义波形记录无效')
        item['name'] = validate_name(item.get('name'))
        item['pulse'] = validate_frames(item.get('pulse'))
    return data


def read_custom_library(path):
    try:
        stat = path.stat()
        return _read_library(path, (stat.st_mtime_ns, stat.st_size, stat.st_ino))
    except FileNotFoundError:
        return {}


def catalog():
    builtins = _builtins()
    try:
        custom = read_custom_library(user_dir() / 'waveform_library.json')
    except (ValueError, OSError, RecursionError) as exc:
        logging.getLogger(__name__).warning('自定义波形库读取失败：%s', exc)
        custom = {}
    return {**builtins, **custom}


def validate_selection(key, *, custom_library=None):
    if isinstance(key, str):
        if key in _builtins():
            return key
        if CUSTOM_ID.fullmatch(key) and key in (catalog() if custom_library is None else custom_library):
            return key
    raise ValueError('找不到选中的波形，请选择可用的内置或自定义波形')


def pulse_for(event, profile):
    key = profile.get('waveform', event)
    item = _builtins().get(key) if isinstance(key, str) else None
    if item is None and isinstance(key, str) and is_custom(key):
        item = catalog().get(key)
    if item is None:
        raise ValueError('找不到选中的波形，请重新选择')
    return list(item['pulse'])


def is_custom(key):
    return CUSTOM_ID.fullmatch(key) is not None


def waveform_details(key):
    item = catalog().get(key)
    if item is None:
        return {}
    rows = []
    for frame in item['pulse']:
        data = bytes.fromhex(frame)
        rows.append(dict(frequency=list(data[:4]), amplitude=list(data[4:])))
    return dict(id=key, name=item['name'], custom=is_custom(key), rows=rows)


def _editor_values(row, key, index, low, high):
    values = row.get(key)
    if (not isinstance(values, list) or len(values) != 4
            or any(type(value) not in (int, float) or not low <= value <= high
                   or int(value) != value for value in values)):
        label = '频率编码' if key == 'frequency' else '相对强度'
        raise ValueError(f'第 {index} 帧需要 4 个 {low}–{high} 的整数{label}')
    return [int(value) for value in values]


def save_waveform(key, name, rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_FRAMES:
        raise ValueError(f'每个波形需要 1–{MAX_FRAMES} 帧')
    pulse = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f'第 {index} 帧格式无效')
        freq = _editor_values(row, 'frequency', index, 10, 240)
        amp = _editor_values(row, 'amplitude', index, 0, 100)
        pulse.append(bytes(freq + amp).hex().upper())
    return _save_records([(name, pulse)], key)[0]


def import_waveforms(path):
    from .waveform_import import read_waveform_file

    return _save_records(read_waveform_file(path))


def _save_records(records, edit_key=''):
    entries = [dict(name=validate_name(name), pulse=validate_frames(pulse))
               for name, pulse in records]
    path = user_dir() / 'waveform_library.json'
    with _LOCK:
        try:
            data = dict(read_custom_library(path))
        except (ValueError, OSError, RecursionError) as exc:
            raise ValueError('无法读取自定义波形库，原文件已保留') from exc
        if edit_key and edit_key not in data:
            raise ValueError('只能编辑已保存的自定义波形，内置波形可以另存')
        keys = []
        for entry in entries:
            key = edit_key or f'custom_{uuid4().hex}'
            data[key] = entry
            keys.append(key)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + '.', suffix='.tmp',
                                         mode='w', encoding='utf-8', delete=False) as stream:
            temp_path = stream.name
            try:
                json.dump(data, stream, ensure_ascii=False, separators=(',', ':'))
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()
                os.replace(temp_path, path)
            finally:
                stream.close()
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
        _read_library.cache_clear()
    return keys
