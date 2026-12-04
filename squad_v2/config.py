"""Strict configuration and application-local resources; never modify training data."""
from __future__ import annotations
import configparser
import copy
from functools import partial
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time

from .suppression_models import DEFAULT_MODEL, MODELS_BY_ID

_SAVE_LOCK=threading.RLock()
MIGRATION_NOTICE = ''

EVENTS = ("bleeding", "incap", "death")
PERSONAL_ASR_EVENTS = ("incap", "bleeding")
ASR_DEFAULTS = {
    'attack_peak_pct': 200, 'attack_seconds': .7, 'attack_curve': 'linear',
    'sustain_pct': 100, 'release_seconds': .4, 'release_curve': 'linear',
}
ASR_CURVES = ('linear', 'ease_in', 'ease_out', 'smoothstep', 'step')

OVERLAY_GUARD_KEYS = (
    tuple(chr(n) for n in range(ord('A'), ord('Z') + 1))
    + tuple(str(n) for n in range(10))
    + tuple(f'F{n}' for n in range(1, 13))
    + ('Tab', 'CapsLock', 'Space', 'Backspace', 'Insert', 'Delete', 'Home', 'End',
       'PageUp', 'PageDown', 'Up', 'Down', 'Left', 'Right')
)
OVERLAY_GUARD_MAX_KEYS = 8
DEFAULTS = {
    "schema_version": 7, "vehicle_role": "local", "gunner_receive_only": False, "driver_local_personal": False, "vehicle_local_enabled": False,
    "vehicle_share": {"enabled": False, "port": 8766, "peer_address": "", "pair_code": ""}, "operation_mode": "infantry", "capture_mode": "window", "monitor_device": "",
    "window_process": "SquadGame.exe", "window_title": "", "backend": "directml",
    "adapter_index": -1, "frame_interval": .5, "confidence": .85, "preview": True,
    "suppression_enabled": False, "suppression_model": DEFAULT_MODEL, "suppression_onset": "single_frame",

    "overlay_key_guard": {"enabled": False, "keys": []},
    "feedback_mode": "simple", "global_strength_limit": 100,
    "asr_custom_enabled": False,
    "suppression_asr": ASR_DEFAULTS, "challenge_rules": [],
    "suppression_feedback_enabled": False, "suppression_strength": 30,
    "suppression_waveform": "official_compression", "suppression_blend": "max",
    "lan_ip": "", "relay_port": 9999, "api_port": 8000, "channel": "A", "death_mode": "timed",
    "events": {e: {"enabled": True, "strength": s, "duration": d, "waveform": e} for e,s,d in
               (("bleeding",40,2.),("incap",55,4.),("death",70,5.))},
}
for event in PERSONAL_ASR_EVENTS:
    DEFAULTS['events'][event].update(asr_enabled=False, asr=dict(ASR_DEFAULTS))

def resources() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))

def local_personal_recognition(cfg):
    if cfg['operation_mode'] != 'vehicle':
        return True
    role = cfg['vehicle_role']
    return not (role == 'gunner' and cfg['gunner_receive_only']
                or role == 'driver' and not cfg['driver_local_personal'])

def user_dir(kind="desktop") -> Path:
    # The override is also used by isolated package checks, never the training directory.
    base = Path(os.environ.get("SQUAD_DATA_DIR", Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SQUAD_DGLAB_Infantry2K_exp3"))
    # Dedicated launcher has its own settings, logs and API token, even in this new product.
    if kind == 'desktop' and '--receive-only' in sys.argv: kind = 'desktop_receiver'
    elif kind == 'desktop' and '--driver-share' in sys.argv: kind = 'desktop_driver'
    p = base / kind
    p.mkdir(parents=True, exist_ok=True)
    return p

def number(value, low, high, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name}必须是有效数字")
    if not low <= value <= high or (integer and int(value) != value):
        raise ValueError(f"{name}应在{low}～{high}之间" + ("，且为整数" if integer else ""))
    return int(value) if integer else float(value)

def validate_asr(parameters):
    if not isinstance(parameters, dict) or parameters.keys() - ASR_DEFAULTS.keys():
        raise ValueError('ASR配置无效')
    asr = dict(ASR_DEFAULTS, **parameters)
    for key in ('attack_peak_pct', 'sustain_pct'):
        asr[key] = number(asr[key], 0, 1000, key)
    for key in ('attack_seconds', 'release_seconds'):
        asr[key] = number(asr[key], 0, 30, key)
    for key in ('attack_curve', 'release_curve'):
        if asr[key] not in ASR_CURVES:
            raise ValueError('ASR曲线无效')
    return asr

from .vehicle_config import defaults as vehicle_defaults, validate_vehicle
DEFAULTS['vehicle'] = vehicle_defaults()

def validate(cfg, *, custom_library=None):
    c = copy.deepcopy(cfg)
    from .challenge_rules import validate_rules
    from .waveforms import validate_selection
    select_waveform = partial(validate_selection, custom_library=custom_library)
    if c.get('schema_version') != 7: raise ValueError('配置版本无效')

    guard = c.setdefault('overlay_key_guard', copy.deepcopy(DEFAULTS['overlay_key_guard']))
    if not isinstance(guard, dict) or set(guard) - {'enabled', 'keys'}:
        raise ValueError('键盘保护配置无效')
    guard.setdefault('enabled', False)
    guard.setdefault('keys', [])
    if type(guard['enabled']) is not bool:
        raise ValueError('键盘保护开关必须为开关')
    keys = guard['keys']
    if not isinstance(keys, list) or len(keys) > OVERLAY_GUARD_MAX_KEYS:
        raise ValueError('键盘保护按键必须为列表，最多8个单键')
    if any(type(key) is not str or key not in OVERLAY_GUARD_KEYS for key in keys):
        raise ValueError('键盘保护包含不支持的单键；Esc、修饰键和组合键不可选择')
    if len(set(keys)) != len(keys):
        raise ValueError('键盘保护按键不能重复')
    if c.get('operation_mode') not in ('infantry','vehicle'): raise ValueError('运行模式无效')
    c['vehicle'] = validate_vehicle(c.get('vehicle'), select_waveform)
    if c.get('vehicle_role') not in ('local', 'driver', 'gunner'): raise ValueError('载具角色无效')
    for key in ('driver_local_personal', 'vehicle_local_enabled', 'gunner_receive_only'):
        if type(c.get(key)) is not bool: raise ValueError(f'{key}必须为开关')
    share = c.get('vehicle_share')
    if not isinstance(share, dict) or set(share) != {'enabled', 'port', 'peer_address', 'pair_code'}: raise ValueError('共享配置无效')
    if type(share.get('enabled')) is not bool: raise ValueError('共享开关无效')
    share['port'] = number(share.get('port'), 1024, 65535, '共享端口', True)
    for key in ('peer_address', 'pair_code'):
        if not isinstance(share.get(key), str) or len(share[key]) > 512: raise ValueError(f'{key}无效')

    for k, choices in (("capture_mode",("window","monitor")),("backend",("directml",)),("channel",("A","B","both")),("death_mode",("timed","challenge"))):
        if c.get(k) not in choices: raise ValueError(f"{k}无效")
    for k in ("monitor_device","window_process","window_title","lan_ip"):
        if not isinstance(c.get(k), str) or len(c[k]) > 512: raise ValueError(f"{k}无效")
    for k in ("preview","suppression_enabled","suppression_feedback_enabled"):
        if not isinstance(c.get(k), bool): raise ValueError(f"{k}必须为开关")
    if c.setdefault('feedback_mode', 'simple') not in ('simple', 'advanced'):
        raise ValueError('反馈设置模式无效')
    c['global_strength_limit'] = number(c.get('global_strength_limit', 100), 0, 200, '全局强度上限', True)
    if type(c.setdefault('asr_custom_enabled', False)) is not bool:
        raise ValueError('压制 ASR 开关必须为开关')
    c['suppression_asr'] = validate_asr(c.get('suppression_asr', {}))
    c['challenge_rules'] = validate_rules(c.get('challenge_rules', []), select_waveform)
    model = c.setdefault('suppression_model', DEFAULT_MODEL)
    if not isinstance(model, str) or model not in MODELS_BY_ID:
        raise ValueError('雷霆模型无效')
    if c.setdefault('suppression_onset', 'single_frame') not in ('single_frame', 'two_of_three'):
        raise ValueError('压制触发确认方式无效')
    if c['suppression_feedback_enabled'] and not c['suppression_enabled']:
        raise ValueError('开启压制反馈前请先开启雷霆识别')
    c['suppression_strength']=number(c.get('suppression_strength'),0,200,'压制强度',True)
    c['suppression_waveform']=select_waveform(c.get('suppression_waveform'))
    if c.get('suppression_blend') not in ('max','sum'):raise ValueError('流血与压制的合成规则无效')
    c["frame_interval"] = number(c.get("frame_interval"), .1, 5, "识别间隔")
    c["confidence"] = number(c.get("confidence"), .01, 1, "置信度")
    c["adapter_index"] = number(c.get("adapter_index"), -1, 64, "显卡编号", True)
    for k in ("relay_port","api_port"): c[k] = number(c.get(k), 1024,65535,k,True)
    if c["relay_port"] == c["api_port"]: raise ValueError("两个服务端口不能相同")
    if not isinstance(c.get('events'), dict):
        raise ValueError('人物事件配置必须为对象')
    for e in EVENTS:
        p = c['events'].get(e)
        if not isinstance(p, dict):
            raise ValueError(f'{e} 事件配置缺失或无效')
        if type(p.setdefault('enabled', True)) is not bool:
            raise ValueError(f"{e}反馈必须为开关")
        p["strength"] = number(p["strength"],0,200,f"{e}强度",True)
        p["duration"] = number(p["duration"],.1,30,f"{e}时长")
        p["waveform"] = select_waveform(p.get("waveform", e))
        if e in PERSONAL_ASR_EVENTS:
            if type(p.setdefault('asr_enabled', False)) is not bool:
                raise ValueError(f'{e} ASR 开关必须为开关')
            p['asr'] = validate_asr(p.get('asr', {}))
    return c

def save(cfg, path=None):
    p = path or user_dir()/"settings.json"
    c = validate(cfg)
    # Pairing codes are session secrets; a receiver must enter one again after restart.
    c['vehicle_share']['pair_code'] = ''
    with _SAVE_LOCK:
        _write_json(p, c)


def _write_json(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + '.', suffix='.tmp',
                                     delete=False, mode='w', encoding='utf-8') as stream:
        tmp = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.close()
            tmp.replace(path)
        finally:
            stream.close()
            tmp.unlink(missing_ok=True)

def _copy_profile(source, destination):
    """Copy settings read-only, without duplicating an old session pairing secret."""
    data = json.loads(source.read_text(encoding='utf-8-sig'))
    if isinstance(data, dict) and isinstance(data.get('vehicle_share'), dict) and data['vehicle_share'].get('pair_code'):
        data['vehicle_share']['pair_code'] = ''
        destination.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    else:
        shutil.copy2(source, destination)


def _inherit_previous_2k(previous, destination):
    from .qt_preferences import UiPreferences
    from .waveforms import read_custom_library
    try:
        data = json.loads(previous.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict) or data.get('schema_version') != 7:
            raise ValueError('旧 2K 配置格式或版本无效')
        cfg = copy.deepcopy(DEFAULTS)
        cfg.update({key: data[key] for key in DEFAULTS if key in data})
        # Check imported references against the same library they will use after migration.
        library_path = destination.with_name('waveform_library.json')
        library = dict(read_custom_library(library_path))
        for key, item in read_custom_library(previous.with_name(library_path.name)).items():
            entry = {'name': item['name'], 'pulse': item['pulse']}
            if key in library and library[key] != entry:
                raise ValueError(f'自定义波形 {key} 在两个配置目录中的内容不同')
            library[key] = entry
        cfg = validate(cfg, custom_library=library)
        cfg['vehicle_share']['pair_code'] = ''
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, OSError) as exc:
        raise ValueError(f'无法继承步兵 2K exp.2 设置：{exc}。请检查 {previous} 和同目录的 '
                         f'waveform_library.json，或在 {destination} 恢复已确认的配置后重启。') from exc

    # Install dependencies first. The new settings file commits the migration and
    # a failed/interrupted first launch can safely repeat it from the original.
    if library:
        _write_json(library_path, library)
    ui_path = destination.with_name('ui_settings.json')
    old_ui = previous.with_name(ui_path.name)
    if old_ui.is_file() and not ui_path.exists():
        ui = UiPreferences(old_ui)
        if not ui.load_error:
            _write_json(ui_path, ui.snapshot())
    _write_json(destination, cfg)
    return cfg


def load(path=None, legacy=None):
    global MIGRATION_NOTICE
    MIGRATION_NOTICE = ''
    p = path or user_dir()/"settings.json"
    c = copy.deepcopy(DEFAULTS)
    # Inherit a valid profile by copying only; the source profile is never modified.
    # Copy the previous vehicle profile into the new product directory first;
    # the normal migration below backs up that copy before changing it.
    if path is None and not p.exists() and not os.environ.get('SQUAD_DATA_DIR'):
        base = Path(os.environ.get('LOCALAPPDATA', Path.home()))
        previous_2k = base / 'SQUAD_DGLAB_Infantry2K_exp2' / p.parent.name / p.name
        if previous_2k.is_file():
            migrated_2k = _inherit_previous_2k(previous_2k, p)
            MIGRATION_NOTICE = '已继承步兵 2K exp.2 的设置、强度上限和自定义波形，请重新配对并手动开始。'
            from .logging_utils import event_log
            event_log('配置迁移', MIGRATION_NOTICE)
            return migrated_2k
        for name in ('SQUAD_DGLAB_DSUI_rc6_2', 'SQUAD_DGLAB_VehicleTest_rc6_1', 'SQUAD_DGLAB_UI_rc6', 'SQUAD_DGLAB_SharedRing_rc5', 'SQUAD_DGLAB_SharedReceiver_rc5', 'SQUAD_DGLAB_SharedVehicle_rc5', 'SQUAD_DGLAB_Vehicle'):
            previous = base/name/('desktop_receiver' if '--receive-only' in sys.argv else 'desktop_driver' if '--driver-share' in sys.argv else 'desktop')/'settings.json'
            if not previous.is_file(): continue
            try:
                inherited = json.loads(previous.read_text(encoding='utf-8-sig'))
                if not isinstance(inherited, dict): continue
                candidate = copy.deepcopy(DEFAULTS); candidate.update(inherited)
                # Validate current profiles before selecting them; legacy validation happens below.
                if candidate.get('schema_version') == 7: validate(candidate)
                _copy_profile(previous, p)
                _copy_profile(previous, p.with_name('settings.inherited.backup.json'))
                break
            except (ValueError, TypeError, KeyError, json.JSONDecodeError): continue
    if path is None and not p.exists() and not os.environ.get('SQUAD_DATA_DIR'):
        base=Path(os.environ.get('LOCALAPPDATA',Path.home()))
        for name in ('SQUAD_DGLAB_Thunder','SQUAD_DGLAB_Observer_Epoch5','SQUAD_DGLAB'):
            old=base/name/'desktop'/'settings.json'
            if not old.is_file(): continue
            try:
                inherited=json.loads(old.read_text(encoding='utf-8-sig'))
                if not isinstance(inherited,dict): continue
                candidate=copy.deepcopy(DEFAULTS); candidate.update(inherited)
                version=number(inherited.get('schema_version',2),1,7,'配置版本',True)
                if version<5:
                    candidate['suppression_feedback_enabled']=False; candidate['suppression_blend']='max'
                if candidate.get('backend')=='cpu':candidate['backend']='directml'
                candidate['schema_version']=7
                # A new experiment always begins in infantry, with vehicle output disabled.
                candidate['operation_mode']='infantry';candidate['vehicle']=vehicle_defaults()
                candidate=validate(candidate)
            except (ValueError,TypeError,KeyError,json.JSONDecodeError): continue
            _copy_profile(old,p.with_name('settings.inherited.backup.json'))
            save(candidate,p); break
    if p.exists():
        data=json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data,dict): raise ValueError("设置文件应为对象")
        c.update(data)
        version=number(data.get('schema_version',2),1,7,'配置版本',True)
        migrated=version<7 or c.get('backend')=='cpu' or 'gunner_receive_only' not in data
        if migrated:
            c['schema_version']=7
            if version==6 and 'vehicle_local_enabled' not in data:
                c['vehicle_local_enabled']=c.get('operation_mode')=='vehicle'
            if version<6:
                c['operation_mode']='infantry';c['vehicle']=vehicle_defaults()
            if version<5:
                c['suppression_feedback_enabled']=False
                c['suppression_blend']='max'
            if c.get('backend')=='cpu':c['backend']='directml'
        c=validate(c)
        # Scrub a previously saved receiver code even for a current-version profile.
        persisted_code = bool(data.get('vehicle_share', {}).get('pair_code', '')) if isinstance(data.get('vehicle_share'), dict) else False
        c['vehicle_share']['pair_code'] = ''
        if persisted_code and not migrated: save(c, p)
        if migrated:
            with _SAVE_LOCK:
                backup=p.with_name(p.stem+f'.v{version}.backup.{time.time_ns()}.json')
                _copy_profile(p,backup);save(c,p)
            MIGRATION_NOTICE='旧配置已备份并兼容第七版；原设置保留，纯接收默认关闭，请手动开始。'
            from .logging_utils import event_log
            event_log('配置迁移',MIGRATION_NOTICE,备份文件=str(backup))
        return c
    explicit_legacy = legacy is not None
    legacy = legacy or (Path(sys.executable).parent/"config.ini" if getattr(sys,"frozen",False) else resources()/"config.ini")
    if legacy.is_file():
        backup=p.parent/"config.v1.backup.ini"
        if not backup.exists(): shutil.copy2(legacy,backup)
        old=configparser.ConfigParser(); old.read(legacy,encoding="utf-8-sig")
        legacy_strengths = (10, 20, 40)
        for e,k,stock in zip(EVENTS,("weak_pulse","strong_pulse","death_pulse"),legacy_strengths):
            for section,field in (("strength","strength"),("duration","duration")):
                if old.has_option(section,k):
                    n=float(old[section][k])
                    if section == 'strength' and not explicit_legacy and n == stock:
                        continue
                    c["events"][e][field] = int(n) if field=="strength" and n.is_integer() else n
    save(c,p)
    return validate(c)
