"""Feedback envelopes and confirmed events. The caller owns capture and the output gate."""
from __future__ import annotations

from collections import deque

from .challenge_rules import ChallengeRules
from .config import PERSONAL_ASR_EVENTS, local_personal_recognition
from .suppression_models import suppression_allowed, suppression_output_enabled

CONTINUOUS_EVENTS = ('incap', 'bleeding', 'suppression')
B_EVENTS = PERSONAL_ASR_EVENTS
HUD_HOLD_SECONDS = .8
SUPPRESSION_SAMPLE_SECONDS = .2
SUPPRESSION_FRESHNESS = .6
INCAP_REFRESH_GRACE = .25


def curve(name, position):
    t = max(0., min(1., position))
    if name == 'ease_in':
        return t * t
    if name == 'ease_out':
        return 1. - (1. - t) ** 2
    if name == 'smoothstep':
        return t * t * (3. - 2. * t)
    if name == 'step':
        return float(t >= 1.)
    return t


class ASREnvelope:
    def __init__(self, parameters):
        self.parameters = parameters
        self.reset()

    def reset(self):
        self.phase = 'idle'
        self.since = 0.
        self.release_from = 0.

    def start(self, now, *, resume=False):
        self.phase = 'sustain' if resume else 'attack'
        self.since = now

    def release(self, now):
        if self.phase in ('attack', 'sustain'):
            self.release_from = self.ratio(now)
            self.phase = 'release'
            self.since = now

    def ratio(self, now):
        p = self.parameters
        elapsed = now - self.since
        if self.phase == 'attack':
            if elapsed + 1e-9 >= p['attack_seconds']:
                self.phase = 'sustain'
            else:
                fraction = curve(p['attack_curve'], elapsed / p['attack_seconds'])
                return (p['attack_peak_pct'] + (p['sustain_pct'] - p['attack_peak_pct']) * fraction) / 100.
        if self.phase == 'sustain':
            return p['sustain_pct'] / 100.
        if self.phase == 'release':
            if elapsed + 1e-9 >= p['release_seconds']:
                self.reset()
            else:
                return self.release_from * (1. - curve(p['release_curve'], elapsed / p['release_seconds']))
        return 0.


class SuppressionASR(ASREnvelope):
    def reset(self):
        super().reset()
        self.negatives = 0

    def observe(self, positive, now, *, confirm_entry=True):
        self.ratio(now)
        if positive:
            self.negatives = 0
            if self.phase == 'release' or (self.phase == 'idle' and confirm_entry):
                self.start(now)
                return True
        elif self.phase in ('attack', 'sustain'):
            self.negatives += 1
            if self.negatives == 2:
                self.release(now)
        return False


class Signal:
    """Confirmed presence is retained during unknown input; output has its own expiry."""

    def __init__(self):
        self.confirmed = None
        self.clear_input()

    def clear_input(self):
        self.suspended = self.confirmed is True
        self.stamp = None
        self.hidden_since = None
        self.negatives = 0

    def sample(self, now, stamp, hidden):
        if self.stamp is not None and stamp <= self.stamp:
            return False
        self.stamp = stamp
        if hidden:
            if self.hidden_since is None:
                self.hidden_since = now
            self.negatives = 0
        else:
            self.hidden_since = None
        return True

    def observe(self, positive):
        started = positive and self.confirmed is not True
        if positive:
            self.confirmed = True
            self.suspended = False
            self.negatives = 0
        elif self.confirmed is True:
            self.negatives += 1
            if self.negatives >= 2:
                self.confirmed = False
                self.suspended = False
        else:
            self.confirmed = False
        return started

    def fresh(self, now, max_age):
        return self.stamp is not None and 0 <= now - self.stamp <= max_age

    def observable(self, now, max_age):
        return not self.suspended and self.hidden_since is None and self.fresh(now, max_age)

    def usable(self, now, max_age):
        return not self.suspended and self.fresh(now, max_age) and (self.hidden_since is None or now - self.hidden_since < HUD_HOLD_SECONDS)


class FeedbackEngine:
    """Arbitrate three continuous events and provide modifiers to independent death handling."""

    def __init__(self, config):
        self.config = config
        self.suppression_asr_enabled = config['asr_custom_enabled']
        self.suppression_asr_effective = self.suppression_asr_enabled and suppression_output_enabled(config)
        parameters = config['suppression_asr']
        if not self.suppression_asr_effective:
            # Keep P0 confirmation on a flat envelope with an immediate end.
            parameters = dict(parameters, attack_seconds=0., sustain_pct=100, release_seconds=0.)
        self.asr = SuppressionASR(parameters)
        self.personal_asr = {}
        if config['overlay_key_guard']['enabled'] and local_personal_recognition(config):
            self.personal_asr = {
                event: ASREnvelope(config['events'][event]['asr']) for event in B_EVENTS
                if config['events'][event]['enabled'] and config['events'][event]['asr_enabled']
            }
        self.challenges = ChallengeRules(config['challenge_rules'] if config['feedback_mode'] == 'advanced' else [])
        self.b_freshness = max(1., config['frame_interval'] + .25)
        self.reset()

    def reset(self):
        self.signals = {event: Signal() for event in CONTINUOUS_EVENTS}
        self.b_occlusion = None
        self.suppression_votes = deque(maxlen=3)
        self.asr.reset()
        for envelope in self.personal_asr.values():
            envelope.reset()
        self.challenges.reset()
        self.death = False
        self.occlusion = {}
        self.input_state = 'waiting'

    def interrupt(self, now, reason):
        self.asr.reset()
        self.suppression_votes.clear()
        for envelope in self.personal_asr.values():
            envelope.reset()
        for signal in self.signals.values():
            signal.clear_input()
        self.occlusion.clear()
        self.b_occlusion = None
        self.input_state = reason
        self.challenges.observe(now, dict.fromkeys((*CONTINUOUS_EVENTS, 'death')), ())

    def invalidate_b(self, now):
        for event in B_EVENTS:
            self.signals[event].clear_input()
            self.occlusion.pop(event, None)
            envelope = self.personal_asr.get(event)
            if envelope is not None:
                envelope.reset()
        self.b_occlusion = None
        self.input_state = 'b_inference_invalid'
        self.advance(now)

    def invalidate_suppression(self):
        self.signals['suppression'].clear_input()
        self.occlusion.pop('suppression', None)
        self.asr.reset()
        self.suppression_votes.clear()

    def _b_envelope_freshness(self, event):
        if event == 'incap' and self.signals[event].confirmed is True:
            return self.b_freshness + INCAP_REFRESH_GRACE
        return self.b_freshness

    def observe_b(self, classes, now, stamp, *, occlusion=None, death=False, death_started=False):
        starts = ['death'] if death_started else []
        self.death = death
        dark_injury = occlusion == 'black_transition' and not death
        for event in B_EVENTS:
            signal = self.signals[event]
            envelope = self.personal_asr.get(event)
            positive = event in classes
            visible_positive = positive and (occlusion == 'tactical_map' or dark_injury)
            hidden = occlusion is not None and not visible_positive
            if not signal.usable(now, self._b_envelope_freshness(event)):
                signal.suspended = signal.confirmed is True
                if envelope is not None:
                    envelope.reset()
            if signal.sample(now, stamp, hidden):
                self.b_occlusion = occlusion
                if hidden:
                    self.occlusion[event] = occlusion
                else:
                    self.occlusion.pop(event, None)
                    was_confirmed = signal.confirmed is True
                    started = signal.observe(positive)
                    if started:
                        starts.append(event)
                    if envelope is None:
                        continue
                    if started:
                        envelope.start(now)
                    elif was_confirmed and signal.confirmed is False:
                        envelope.release(now)
                    elif positive and envelope.phase == 'idle':
                        # Fresh evidence after an outage can resume a known injury.
                        envelope.start(now, resume=True)
        self.input_state = 'occluded' if occlusion else 'valid'
        self.advance(now, starts)

    def observe_suppression(self, observation, now, stamp, *, reason=None):
        if not suppression_allowed(self.config):
            return
        signal = self.signals['suppression']
        hidden = observation == 'occluded'
        if not signal.usable(now, SUPPRESSION_FRESHNESS):
            signal.suspended = signal.confirmed is True
            self.asr.reset()
            self.suppression_votes.clear()
        if not signal.sample(now, stamp, hidden):
            return
        starts = []
        if hidden:
            self.occlusion['suppression'] = reason or 'suppression_excluded'
            self.asr.negatives = 0
            self.suppression_votes.clear()
        else:
            self.occlusion.pop('suppression', None)
            positive = observation == 'positive'
            confirm_entry = True
            if self.config['suppression_onset'] == 'two_of_three':
                self.suppression_votes.append(positive)
                confirm_entry = sum(self.suppression_votes) >= 2
            if self.asr.observe(positive, now, confirm_entry=confirm_entry):
                starts.append('suppression')
            signal.suspended = False
            signal.confirmed = self.asr.phase in ('attack', 'sustain')
        self.advance(now, starts)

    def advance(self, now, starts=()):
        suppression = self.signals['suppression']
        if not suppression.usable(now, SUPPRESSION_FRESHNESS):
            suppression.suspended = suppression.confirmed is True
            self.asr.reset()
            self.suppression_votes.clear()
        self.asr.ratio(now)
        for event, envelope in self.personal_asr.items():
            if not self.signals[event].usable(now, self._b_envelope_freshness(event)):
                envelope.reset()
            else:
                envelope.ratio(now)
        state = {
            event: self.signals[event].confirmed if self.signals[event].observable(
                now, SUPPRESSION_FRESHNESS if event == 'suppression' else self.b_freshness
            ) else None for event in CONTINUOUS_EVENTS
        }
        state['death'] = self.death if self.signals['incap'].observable(now, self.b_freshness) or self.death and self.signals['incap'].fresh(now, self.b_freshness) else None
        self.challenges.observe(now, state, starts)

    def clamp(self, strength):
        return max(0, min(self.config['global_strength_limit'], round(strength)))

    def _resolve_profile(self, event, profile, *, active, gain):
        resolved = self.challenges.resolve(event, profile['strength'], profile['waveform'], active=active)
        if resolved is None:
            return None, None
        strength, waveform = resolved
        return dict(profile, strength=self.clamp(strength * gain), waveform=waveform), strength

    def resolve_profile(self, event, profile, *, active=True, gain=1.):
        rendered, _ = self._resolve_profile(event, profile, active=active, gain=gain)
        return rendered

    def select(self, now, *, hold_incap=False):
        release_choice = None
        for event in CONTINUOUS_EVENTS:
            envelope = None
            signal = self.signals[event]
            freshness = SUPPRESSION_FRESHNESS if event == 'suppression' else self.b_freshness
            if event == 'incap' and hold_incap:
                # An already playing, confirmed event can bridge a short B refresh gap.
                # Stale evidence cannot begin another task or feed challenge conditions.
                freshness = self._b_envelope_freshness(event)
            usable = signal.usable(now, freshness)
            if event == 'suppression':
                if not suppression_output_enabled(self.config) or not usable:
                    continue
                envelope = self.asr if self.suppression_asr_effective else None
                profile = {'strength': self.config['suppression_strength'],
                           'waveform': self.config['suppression_waveform'], 'duration': .2}
            else:
                profile = self.config['events'][event]
                if not profile['enabled']:
                    continue
                if usable:
                    envelope = self.personal_asr.get(event)
            active = signal.confirmed is True and usable
            gain = 1.
            releasing = False
            if envelope is not None:
                current_gain = envelope.ratio(now)
                releasing = envelope.phase == 'release'
                if active or releasing:
                    gain = current_gain
            # A rule may start an inactive event only with current observable evidence.
            if not active and not releasing and not signal.observable(now, freshness):
                continue
            resolved, unshaped_strength = self._resolve_profile(event, profile, active=active or releasing, gain=gain)
            if resolved and resolved['strength']:
                choice = dict(event=event, profile=resolved, origin='continuous')
                if envelope is not None and (active or releasing):
                    choice['asr'] = True
                    if event == 'bleeding':
                        choice['arbitration_strength'] = self.clamp(unshaped_strength)
                if not releasing:
                    return choice
                if release_choice is None:
                    release_choice = dict(choice, releasing=True)
        return release_choice

    def status(self, now):
        events = {}
        for event, signal in self.signals.items():
            age = SUPPRESSION_FRESHNESS if event == 'suppression' else self.b_freshness
            events[event] = dict(confirmed=signal.confirmed, observable=signal.observable(now, age),
                                 holding=signal.hidden_since is not None and signal.confirmed is True and signal.usable(now, age),
                                 occlusion=self.occlusion.get(event))
        incap = self.signals['incap']
        events['death'] = dict(confirmed=self.death,
                               observable=incap.observable(now, self.b_freshness)
                               or (self.death and incap.fresh(now, self.b_freshness)))
        event_asr = {}
        for event in B_EVENTS:
            envelope = self.personal_asr.get(event)
            profile = self.config['events'][event]
            event_asr[event] = dict(enabled=profile['asr_enabled'], effective=envelope is not None,
                                    source='custom' if envelope is not None else 'off',
                                    phase=envelope.phase if envelope is not None else 'idle',
                                    parameters=dict(profile['asr']))
        return dict(mode=self.config['feedback_mode'], global_strength_limit=self.config['global_strength_limit'],
                    events=events, input_state=self.input_state,
                    asr=dict(enabled=self.suppression_asr_enabled, effective=self.suppression_asr_effective,
                             phase=self.asr.phase if self.suppression_asr_effective else 'idle',
                             consecutive_negatives=self.asr.negatives,
                             source='custom' if self.suppression_asr_effective else 'off',
                             parameters=dict(self.config['suppression_asr'])), event_asr=event_asr,
                    challenges=self.challenges.status())
