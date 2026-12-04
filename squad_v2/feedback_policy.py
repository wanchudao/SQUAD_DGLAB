"""Pure output selection for frame-gated suppression and timed events.

Caller serializes access, validates actual capture/transport, and resets on interruption.
Selection is a desired output, not proof that a device executed it.
"""
from __future__ import annotations

import copy
import math

from .suppression_models import CLASSIC_MODEL, MODEL_THRESHOLDS


class FeedbackPolicy:
    def __init__(self, b_interval, blend='max', *, suppression_threshold=MODEL_THRESHOLDS[CLASSIC_MODEL]):
        if not isinstance(b_interval, (int, float)) or not math.isfinite(b_interval) or b_interval <= 0:
            raise ValueError('invalid B interval')
        if blend not in ('max', 'sum'):
            raise ValueError('invalid blend')
        if not self._valid_time(suppression_threshold) or not 0 < suppression_threshold < 1:
            raise ValueError('invalid suppression threshold')
        self.suppression_threshold = suppression_threshold
        self.b_freshness = 1.0
        self.recovery_gap = min(1.0, b_interval + .1)
        self.blend = blend
        self.reset()

    def reset(self):
        self.source = None
        self.generation = None
        self.b = None
        self.b_watermark = None
        self.suppression = None
        self.suppression_watermark = None
        self.vehicle = None
        self.incap_block = False
        self.recovery_since = None
        self.timed = {}

    def interrupt(self):
        # A gap invalidates all evidence and any in-progress recovery interval.
        # Keep the incap latch and frame watermarks until a new source generation.
        self.b = None
        self.suppression = None
        self.vehicle = None
        self.recovery_since = None
        self.timed.clear()

    def discard(self, event):
        self.timed.pop(event, None)

    def invalidate_suppression(self):
        self.suppression = None

    def set_vehicle(self, choice, frame_timestamp, source, generation):
        if not self._valid_time(frame_timestamp) or not self._scope(source, generation):
            return False
        if choice is None:
            self.vehicle = None
            return True
        if not isinstance(choice, dict) or choice.get('event') not in ('vehicle_damage', 'vehicle_low_entry', 'vehicle_low_worsen', 'vehicle_low'):
            return False
        profile = choice.get('profile')
        if not isinstance(profile, dict) or not self._valid_time(profile.get('strength')) or not 0 <= profile['strength'] <= 200:
            return False
        self.vehicle = dict(choice=copy.deepcopy(choice), timestamp=frame_timestamp)
        return True

    def _scope(self, source, generation):
        if not isinstance(source, str) or not source or not isinstance(generation, int) or isinstance(generation, bool) or generation < 0:
            return False
        if self.generation is None or generation > self.generation:
            self.reset()
            self.source, self.generation = source, generation
        return self.generation == generation and self.source == source

    @staticmethod
    def _valid_time(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    def set_suppression(self, result, frame_timestamp, source, generation, profile):
        if not self._valid_time(frame_timestamp) or not self._scope(source, generation):
            return False
        if self.suppression_watermark is not None and frame_timestamp <= self.suppression_watermark:
            return False
        if not isinstance(result, dict) or not isinstance(profile, dict):
            return False
        self.suppression_watermark = frame_timestamp
        self.suppression = dict(result=copy.deepcopy(result), timestamp=frame_timestamp, profile=copy.deepcopy(profile))
        return True

    def observe_b(self, classes, black_fraction, frame_timestamp, source, generation):
        if not self._valid_time(frame_timestamp) or not self._scope(source, generation):
            return False
        if self.b_watermark is not None and frame_timestamp <= self.b_watermark:
            return False
        self.b_watermark = frame_timestamp
        if not isinstance(classes, (set, frozenset, list, tuple)) or not self._valid_time(black_fraction) or not 0 <= black_fraction <= 1:
            self.recovery_since = None
            self.b = None
            return False
        if self.b and frame_timestamp - self.b['timestamp'] > self.recovery_gap:
            self.recovery_since = None
        classes = set(classes)
        self.b = dict(classes=classes, black=black_fraction, timestamp=frame_timestamp)
        if 'incap' in classes:
            self.incap_block = True
            self.recovery_since = None
        elif self.incap_block and black_fraction < .5:
            if self.recovery_since is None:
                self.recovery_since = frame_timestamp
            elif frame_timestamp - self.recovery_since >= 1.5:
                self.incap_block = False
                self.recovery_since = None
        else:
            self.recovery_since = None
        return True

    def offer_timed(self, event, profile, now):
        if event not in ('bleeding', 'incap', 'death') or not self._valid_time(now) or not isinstance(profile, dict):
            return False
        duration = profile.get('duration')
        if not self._valid_time(duration) or duration <= 0:
            return False
        self.timed[event] = dict(profile=copy.deepcopy(profile), end=now + duration)
        return True

    def blocked_reason(self, now, generation, source):
        if not self._valid_time(now) or self.generation != generation or self.source != source:
            return 'source_or_generation'
        s = self.suppression
        if not s:
            return 'no_suppression_result'
        if not 0 <= now - s['timestamp'] <= 1:
            return 'suppression_stale'
        result = s['result']
        score = result.get('score')
        if (result.get('state') != 'present' or result.get('raw_state') != 'present'
                or not self._valid_time(score) or not self.suppression_threshold <= score <= 1):
            return 'suppression_not_positive'
        b = self.b
        if not b or not 0 <= now - b['timestamp'] <= self.b_freshness or abs(b['timestamp'] - s['timestamp']) > self.b_freshness:
            return 'b_evidence_stale_or_missing'
        if self.incap_block:
            return 'incap_ui'
        return None

    def select(self, now, generation, source):
        if not self._valid_time(now) or generation != self.generation or source != self.source:
            return None
        for event in list(self.timed):
            if now >= self.timed[event]['end']:
                del self.timed[event]
        for event in ('death', 'incap'):
            if event in self.timed:
                return dict(event=event, profile=copy.deepcopy(self.timed[event]['profile']), origin='timed')
        if self.incap_block:
            return None
        vehicle = self.vehicle
        if vehicle and 0 <= now - vehicle['timestamp'] <= 1:
            candidate = copy.deepcopy(vehicle['choice'])
            bleeding = self.timed.get('bleeding')
            if not bleeding or candidate['profile']['strength'] >= bleeding['profile']['strength']:
                return candidate
            return dict(event='bleeding', profile=copy.deepcopy(bleeding['profile']), origin='timed')
        available = self.blocked_reason(now, generation, source) is None
        bleeding = self.timed.get('bleeding')
        if available and bleeding:
            bp = bleeding['profile']
            sp = self.suppression['profile']
            bs, ss = bp['strength'], sp['strength']
            # Suppression owns the waveform even when bleeding contributes more
            # strength. Do not mutate either profile:
            # the original bleeding waveform is needed as soon as suppression ends.
            profile = copy.deepcopy(sp)
            profile['strength'] = max(bs, ss) if self.blend == 'max' else min(200, bs + ss)
            return dict(event='bleeding_suppression', profile=profile, origin='combined')
        if bleeding:
            return dict(event='bleeding', profile=copy.deepcopy(bleeding['profile']), origin='timed')
        if available:
            return dict(event='suppression', profile=copy.deepcopy(self.suppression['profile']), origin='continuous')
        return None

