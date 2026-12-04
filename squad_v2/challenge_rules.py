"""Advanced feedback rules evaluated against confirmed observations.

The JSON rule schema uses `when` and optional `reset_when` condition trees.
Leaves are active, start, count, duration and absence. An unknown observation
breaks the observation interval for duration/absence. Count uses confirmed starts
in the inclusive lookback window. Composite conditions use all, any and not.

Effects activate on a condition's rising edge or on another qualifying start.
While effects clear when their condition stops matching. Temporary effects have
independent expiration times. Latched effects last until reset or disabled.
The default stack strategy replaces the active instance. An accumulating rule
keeps its newest instances up to max_stacks. Reset takes precedence over activation.

Rules run in ascending priority and declaration order. Strength adjustments and
waveform overrides apply in that order. The highest priority trigger/deny decides
permission, with deny winning equal priorities. Rule state actions run once per
activation, after all conditions have been evaluated for that observation.
The caller owns enabled events, output priority, safety and the final device cap.
"""
from __future__ import annotations

import copy
import math
import operator
from collections import deque
from dataclasses import dataclass, field

from .config import number


OBSERVED_EVENTS = ('bleeding', 'incap', 'death')
OUTPUT_EVENTS = (*OBSERVED_EVENTS, 'suppression')
COUNT_COMPARISONS = {
    '>=': operator.ge, '>': operator.gt, '==': operator.eq,
    '!=': operator.ne, '<=': operator.le, '<': operator.lt,
}
MAX_SECONDS = 86400
TIME_EPSILON = 1e-9


def _check_object(value, fields, name):
    if not isinstance(value, dict) or set(value) - set(fields):
        raise ValueError(f'{name}包含无效字段')


def _choice(value, choices, name):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f'{name}无效')
    return value


def _identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError('挑战规则 ID 无效')
    return value


def _condition(value, depth=0):
    if not isinstance(value, dict) or depth > 16:
        raise ValueError('挑战条件无效或组合层级过深')
    kind = _choice(value.get('type'),
                   ('all', 'any', 'not', 'active', 'start', 'count', 'duration', 'absence'),
                   '挑战条件类型')
    if kind in ('all', 'any'):
        _check_object(value, ('type', 'conditions'), '挑战条件组合')
        children = value.get('conditions')
        if not isinstance(children, list) or not children:
            raise ValueError('挑战条件组合必须包含子条件')
        return {'type': kind, 'conditions': [_condition(child, depth + 1) for child in children]}
    if kind == 'not':
        _check_object(value, ('type', 'condition'), '挑战取反条件')
        return {'type': kind, 'condition': _condition(value.get('condition'), depth + 1)}

    fields = ['type', 'event']
    result = {'type': kind, 'event': _choice(value.get('event'), OBSERVED_EVENTS, '挑战条件事件')}
    if kind in ('count', 'duration', 'absence'):
        fields.append('seconds')
        result['seconds'] = number(value.get('seconds'), .001, MAX_SECONDS, '挑战条件时长')
    if kind == 'count':
        fields.extend(('count', 'operator'))
        result['count'] = number(value.get('count'), 0, 1_000_000, '挑战事件次数', integer=True)
        result['operator'] = _choice(value.get('operator', '>='), COUNT_COMPARISONS, '挑战计数比较符')
    _check_object(value, fields, '挑战条件')
    return result


def _effect(value):
    _check_object(value, ('mode', 'seconds', 'stack', 'max_stacks'), '挑战效果')
    mode = _choice(value.get('mode', 'while'), ('while', 'temporary', 'latched'), '挑战效果时限')
    stack = _choice(value.get('stack', 'replace'), ('replace', 'accumulate'), '挑战叠加方式')
    maximum = 1 if stack == 'replace' else 100
    result = {
        'mode': mode, 'stack': stack,
        'max_stacks': number(value.get('max_stacks', maximum), 1, maximum, '挑战累计层数', integer=True),
    }
    if mode == 'temporary':
        result['seconds'] = number(value.get('seconds'), .001, MAX_SECONDS, '挑战效果持续时间')
    elif 'seconds' in value:
        raise ValueError('只有临时挑战效果可设置持续时间')
    return result


def _action(value, validate_waveform):
    if not isinstance(value, dict):
        raise ValueError('挑战动作必须为对象')
    kind = _choice(value.get('type'), ('trigger', 'deny', 'increase', 'decrease', 'waveform', 'set_rule'),
                   '挑战动作类型')
    if kind == 'set_rule':
        _check_object(value, ('type', 'rule_id', 'state'), '挑战规则状态动作')
        return {
            'type': kind, 'rule_id': _identifier(value.get('rule_id')),
            'state': _choice(value.get('state'), ('enable', 'disable', 'reset'), '挑战规则状态'),
        }
    fields = ['type', 'event']
    result = {'type': kind, 'event': _choice(value.get('event'), OUTPUT_EVENTS, '挑战动作的目标事件')}
    if kind in ('increase', 'decrease'):
        fields.extend(('amount', 'minimum', 'maximum'))
        for key, default in (('amount', None), ('minimum', 0), ('maximum', 200)):
            result[key] = number(value.get(key, default), 0, 200, '挑战强度 ' + key, integer=True)
        if result['minimum'] > result['maximum']:
            raise ValueError('挑战动作的强度下限不能超过上限')
    if kind == 'waveform':
        fields.append('waveform')
        result['waveform'] = validate_waveform(value.get('waveform'))
    _check_object(value, fields, '挑战动作')
    return result


def validate_rules(value, validate_waveform):
    """Return normalized, JSON-serializable rules for configuration storage."""
    if not isinstance(value, list):
        raise ValueError('挑战规则必须为列表')
    rules = []
    ids = set()
    for item in value:
        _check_object(item, ('id', 'enabled', 'priority', 'when', 'reset_when', 'effect', 'actions'), '挑战规则')
        rule_id = _identifier(item.get('id'))
        if rule_id in ids:
            raise ValueError(f'挑战规则 ID 重复：{rule_id}')
        ids.add(rule_id)
        enabled = item.get('enabled', True)
        if type(enabled) is not bool:
            raise ValueError('挑战规则启用状态必须为开关')
        actions = item.get('actions')
        if not isinstance(actions, list) or not actions:
            raise ValueError(f'挑战规则必须包含动作：{rule_id}')
        rules.append({
            'id': rule_id, 'enabled': enabled,
            'priority': number(item.get('priority', 0), -10000, 10000, '挑战规则优先级', integer=True),
            'when': _condition(item.get('when')),
            'reset_when': _condition(item['reset_when']) if item.get('reset_when') is not None else None,
            'effect': _effect(item.get('effect', {})),
            'actions': [_action(action, validate_waveform) for action in actions],
        })
    for rule in rules:
        for action in rule['actions']:
            if action['type'] == 'set_rule' and action['rule_id'] not in ids:
                raise ValueError(f"挑战动作引用了不存在的规则：{action['rule_id']}")
    return rules


@dataclass
class _RuleState:
    enabled: bool
    matched: bool | None = False
    expirations: list[float | None] = field(default_factory=list)


def _count_windows(condition, windows):
    if condition is None:
        return
    kind = condition['type']
    if kind == 'count':
        event = condition['event']
        windows[event] = max(windows[event], condition['seconds'])
    elif kind == 'not':
        _count_windows(condition['condition'], windows)
    elif kind in ('all', 'any'):
        for child in condition['conditions']:
            _count_windows(child, windows)


class ChallengeRules:
    def __init__(self, validated_rules):
        self.rules = sorted(copy.deepcopy(validated_rules), key=lambda item: item['priority'])
        self._windows = dict.fromkeys(OBSERVED_EVENTS, 0.)
        for rule in self.rules:
            _count_windows(rule['when'], self._windows)
            _count_windows(rule['reset_when'], self._windows)
        self.reset()

    def reset(self):
        """Clear session evidence/effects and restore configured rule switches."""
        self._states = {rule['id']: _RuleState(rule['enabled']) for rule in self.rules}
        self._starts = {event: deque() for event in OBSERVED_EVENTS}
        self._last_start = dict.fromkeys(OBSERVED_EVENTS)
        self._active_since = dict.fromkeys(OBSERVED_EVENTS)
        self._absent_since = dict.fromkeys(OBSERVED_EVENTS)
        self._now = None

    def _match(self, condition, active, starts):
        """Return (truth, qualifying start). None is unobservable."""
        kind = condition['type']
        if kind == 'not':
            value, fresh = self._match(condition['condition'], active, starts)
            return (None if value is None else not value), fresh
        if kind in ('all', 'any'):
            results = [self._match(child, active, starts) for child in condition['conditions']]
            values = [truth for truth, _ in results]
            decisive = kind == 'any'
            if decisive in values:
                return decisive, any(fresh for truth, fresh in results if truth is decisive)
            if None in values:
                return None, False
            return not decisive, any(fresh for _, fresh in results)

        event = condition['event']
        started = event in starts
        if kind == 'active':
            return active[event], started
        if kind == 'start':
            return started, started
        if kind == 'count':
            cutoff = self._now - condition['seconds'] - TIME_EPSILON
            count = sum(t >= cutoff for t in self._starts[event])
            return COUNT_COMPARISONS[condition['operator']](count, condition['count']), started
        if active[event] is None:
            return None, False
        since = self._active_since if kind == 'duration' else self._absent_since
        timestamp = since[event]
        return timestamp is not None and self._now + TIME_EPSILON >= timestamp + condition['seconds'], started

    def _observe_events(self, now, active, starts):
        fresh = set()
        for event in starts:
            if event in self._starts and self._last_start[event] != now:
                fresh.add(event)
                self._last_start[event] = now
                self._starts[event].append(now)
        for event, condition in active.items():
            history = self._starts[event]
            cutoff = now - self._windows[event] - TIME_EPSILON
            while history and history[0] < cutoff:
                history.popleft()
            for target, intervals in ((True, self._active_since), (False, self._absent_since)):
                if condition is not target:
                    intervals[event] = None
                elif intervals[event] is None or event in fresh:
                    intervals[event] = now
        return fresh

    def observe(self, now, active, starts=()):
        """Advance all rules with a monotonic timestamp and tri-state event observations."""
        if type(now) not in (int, float) or not math.isfinite(now) or (self._now is not None and now < self._now):
            raise ValueError('挑战规则时间无效或倒退')
        active = {event: active.get(event) for event in OBSERVED_EVENTS}
        if any(value is not None and type(value) is not bool for value in active.values()):
            raise ValueError('挑战事件状态必须为 true、false 或 null')
        self._now = now
        fresh = self._observe_events(now, active, starts)
        directives = []
        for rule in self.rules:
            state = self._states[rule['id']]
            if not state.enabled:
                continue
            effect = rule['effect']
            state.expirations = [end for end in state.expirations if end is None or now + TIME_EPSILON < end]
            matched, matched_start = self._match(rule['when'], active, fresh)
            activated = matched is True and (state.matched is not True or matched_start)
            state.matched = matched
            reset = rule['reset_when'] is not None and self._match(rule['reset_when'], active, fresh)[0] is True
            if reset or (effect['mode'] == 'while' and matched is not True):
                state.expirations.clear()
            elif activated:
                if effect['stack'] == 'replace':
                    state.expirations.clear()
                end = now + effect['seconds'] if effect['mode'] == 'temporary' else None
                state.expirations.append(end)
                del state.expirations[:-effect['max_stacks']]
                directives.extend(action for action in rule['actions'] if action['type'] == 'set_rule')
        for action in directives:
            state = self._states[action['rule_id']]
            if action['state'] in ('disable', 'reset'):
                state.expirations.clear()
            if action['state'] == 'enable':
                state.enabled = True
            elif action['state'] == 'disable':
                state.enabled = False
                state.matched = False

    def resolve(self, event, strength, waveform, *, active):
        """Return an allowed profile, or None. Death requires a real legacy trigger."""
        if event == 'death' and not active:
            return None
        permission = None
        for rule in self.rules:
            state = self._states[rule['id']]
            if not state.expirations:
                continue
            for action in rule['actions']:
                if action.get('event') != event:
                    continue
                kind = action['type']
                if kind in ('trigger', 'deny'):
                    permission = max(permission or (-math.inf, False), (rule['priority'], kind == 'deny'))
                elif kind in ('increase', 'decrease'):
                    sign = 1 if kind == 'increase' else -1
                    strength = min(action['maximum'], max(action['minimum'],
                                   strength + sign * action['amount'] * len(state.expirations)))
                elif kind == 'waveform':
                    waveform = action['waveform']
        allowed = active if permission is None else not permission[1]
        return (strength, waveform) if allowed else None

    def status(self):
        result = []
        for rule in self.rules:
            state = self._states[rule['id']]
            result.append({
                'id': rule['id'], 'enabled': state.enabled, 'condition': state.matched,
                'active_stacks': len(state.expirations),
                'remaining_seconds': [None if end is None else max(0., end - self._now)
                                      for end in state.expirations],
            })
        return result
