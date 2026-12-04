"""Independent configuration for driver HUD observations and feedback."""
from copy import deepcopy
import math

def number(value, low, high, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high or (integer and int(value) != value):
        raise ValueError(f"{name}无效")
    return int(value) if integer else float(value)

COMPONENTS = ('hull', 'ammo', 'turret', 'engine', 'mobility')
LABELS = {'hull':'车体', 'ammo':'弹药', 'turret':'炮塔', 'engine':'发动机', 'mobility':'行走装置'}

def defaults():
    item = dict(enabled=True, damage_enabled=True, low_enabled=True,
                damage_max_strength=40, damage_full_scale_pp=25, damage_duration=.8,
                damage_waveform='bleeding', low_threshold_pct=30, low_strength=10,
                low_waveform='bleeding', entry_strength=20, entry_duration=.4,
                entry_waveform='incap', worsen_strength=30, worsen_duration=.8,
                worsen_waveform='incap')
    return dict(feedback_enabled=False, frame_interval=.2,
                components={k:deepcopy(item) for k in COMPONENTS})

def validate_vehicle(value, select_waveform=None):
    if select_waveform is None:
        from .waveforms import validate_selection as select_waveform
    if not isinstance(value, dict): raise ValueError('载具配置必须为对象')
    c=deepcopy(value)
    if not isinstance(c.get('feedback_enabled'), bool): raise ValueError('载具反馈开关无效')
    c['frame_interval']=number(c.get('frame_interval'), .2, .2, '载具识别间隔（固定0.2秒）')
    parts=c.get('components')
    if not isinstance(parts,dict) or set(parts)!=set(COMPONENTS): raise ValueError('载具模块配置无效')
    for name in COMPONENTS:
        p=parts[name]
        if not isinstance(p,dict): raise ValueError('载具模块配置无效')
        for k in ('enabled','damage_enabled','low_enabled'):
            if not isinstance(p.get(k),bool): raise ValueError(f'{name}.{k}必须为开关')
        for k in ('damage_max_strength','low_strength','entry_strength','worsen_strength'):
            p[k]=number(p.get(k),0,200,f'{name}.{k}',True)
        for k in ('damage_duration','entry_duration','worsen_duration'):
            p[k]=number(p.get(k),.1,30,f'{name}.{k}')
        p['damage_full_scale_pp']=number(p.get('damage_full_scale_pp'),1,100,f'{name}.damage_full_scale_pp')
        p['low_threshold_pct']=number(p.get('low_threshold_pct'),1,95,f'{name}.low_threshold_pct')
        for k in ('damage_waveform','low_waveform','entry_waveform','worsen_waveform'):
            p[k]=select_waveform(p.get(k))
    return c
