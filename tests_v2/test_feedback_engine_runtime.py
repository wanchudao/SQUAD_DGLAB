"""Deterministic feedback tests with synthetic observations and no device I/O."""
import copy
import unittest

from squad_v2.config import ASR_DEFAULTS, DEFAULTS, validate
from squad_v2.feedback_engine import FeedbackEngine, HUD_HOLD_SECONDS, SuppressionASR


class SuppressionASRTest(unittest.TestCase):
    def test_attack_sustain_and_single_negative_recovery(self):
        asr = SuppressionASR(ASR_DEFAULTS)
        base = 30
        self.assertTrue(asr.observe(True, 0))
        self.assertEqual(base * asr.ratio(0), 60)
        self.assertAlmostEqual(base * asr.ratio(.35), 45)
        self.assertEqual(base * asr.ratio(.7), 30)
        self.assertEqual(asr.phase, 'sustain')
        self.assertFalse(asr.observe(False, .8))
        self.assertEqual((asr.negatives, base * asr.ratio(.8)), (1, 30))
        self.assertFalse(asr.observe(True, 1.0))
        self.assertEqual((asr.phase, asr.negatives), ('sustain', 0))
        self.assertEqual(base * asr.ratio(60), 30)

    def test_second_negative_starts_release_and_recovery_is_new_attack(self):
        asr = SuppressionASR(ASR_DEFAULTS)
        self.assertTrue(asr.observe(True, 0))
        self.assertFalse(asr.observe(False, .8))
        self.assertFalse(asr.observe(False, 1.0))
        self.assertEqual((asr.phase, asr.since), ('release', 1.0))
        self.assertEqual(asr.ratio(1.0), 1.0)
        self.assertAlmostEqual(asr.ratio(1.2), .5)
        self.assertGreater(asr.ratio(1.399), 0)
        self.assertEqual(asr.ratio(1.4), 0)
        self.assertEqual(asr.phase, 'idle')

        self.assertTrue(asr.observe(True, 2))
        asr.observe(False, 2.8)
        asr.observe(False, 3)
        self.assertEqual(asr.phase, 'release')
        self.assertTrue(asr.observe(True, 3.2))
        self.assertEqual((asr.phase, asr.ratio(3.2)), ('attack', 2.0))

    def test_release_starts_at_current_gain_during_attack(self):
        asr = SuppressionASR(ASR_DEFAULTS)
        asr.observe(True, 0)
        asr.observe(False, .2)
        expected = asr.ratio(.4)
        asr.observe(False, .4)
        self.assertEqual(asr.phase, 'release')
        self.assertAlmostEqual(asr.ratio(.4), expected)
        self.assertAlmostEqual(asr.ratio(.6), expected / 2)


class FeedbackEngineTest(unittest.TestCase):
    def engine(self, **overrides):
        cfg = copy.deepcopy(DEFAULTS)
        cfg.update(suppression_enabled=True, suppression_feedback_enabled=True)
        cfg.update(overrides)
        return FeedbackEngine(validate(cfg))

    def assert_output(self, engine, now, event, strength, waveform=None):
        selected = engine.select(now)
        self.assertIsNotNone(selected)
        self.assertEqual(selected['event'], event)
        self.assertEqual(selected['profile']['strength'], strength)
        if waveform is not None:
            self.assertEqual(selected['profile']['waveform'], waveform)

    def test_default_profiles_priority_and_handoff(self):
        engine = self.engine()
        self.assertEqual(engine.config['suppression_model'], 'round9_e5')
        self.assertEqual(engine.config['global_strength_limit'], 100)
        self.assertEqual(engine.config['suppression_strength'], 30)
        self.assertEqual({e: p['strength'] for e, p in engine.config['events'].items()},
                         {'death': 70, 'incap': 55, 'bleeding': 40})
        self.assertIsNone(engine.select(0))
        engine.observe_b(set(), 0, 0)
        engine.observe_suppression('positive', 0, 0)
        self.assert_output(engine, 0, 'suppression', 30, DEFAULTS['suppression_waveform'])
        self.assertFalse(engine.status(0)['asr']['effective'])
        engine.observe_b({'bleeding'}, .2, .2)
        engine.observe_suppression('positive', .2, .2)
        self.assert_output(engine, .2, 'bleeding', 40, 'bleeding')
        engine.observe_b({'bleeding', 'incap'}, .4, .4)
        engine.observe_suppression('positive', .4, .4)
        self.assert_output(engine, .4, 'incap', 55, 'incap')
        engine.observe_b({'bleeding'}, .6, .6)
        engine.observe_suppression('positive', .6, .6)
        self.assert_output(engine, .6, 'incap', 55, 'incap')
        engine.observe_b({'bleeding'}, .8, .8)
        engine.observe_suppression('positive', .8, .8)
        self.assert_output(engine, .8, 'bleeding', 40)
        engine.observe_b(set(), 1.0, 1.0)
        engine.observe_b(set(), 1.2, 1.2)
        engine.observe_suppression('positive', 1.2, 1.2)
        self.assert_output(engine, 1.2, 'suppression', 30)

    def test_hidden_or_dead_input_does_not_confirm_a_new_incap(self):
        for occlusion, death in (('scoreboard', False), ('black_transition', True)):
            with self.subTest(occlusion=occlusion, death=death):
                engine = self.engine()
                engine.observe_b({'incap', 'bleeding'}, 0., 0., occlusion=occlusion, death=death)
                for event in ('incap', 'bleeding'):
                    signal = engine.status(0.)['events'][event]
                    self.assertIsNot(signal['confirmed'], True)
                    self.assertFalse(signal['observable'])
                self.assertIsNone(engine.select(0.))

    def test_event_switches_and_custom_waveform_route_independently(self):
        profiles = copy.deepcopy(DEFAULTS['events'])
        profiles['incap']['enabled'] = False
        profiles['bleeding'].update(waveform='incap', strength=49)
        engine = self.engine(events=profiles, global_strength_limit=45)
        engine.observe_b({'bleeding', 'incap'}, 0, 0)
        engine.observe_suppression('positive', 0, 0)
        self.assert_output(engine, 0, 'bleeding', 45, 'incap')

        profiles['bleeding']['enabled'] = False
        engine = self.engine(events=profiles)
        engine.observe_b({'bleeding', 'incap'}, 0, 0)
        engine.observe_suppression('positive', 0, 0)
        self.assert_output(engine, 0, 'suppression', 30)

        engine = self.engine(events=profiles, suppression_feedback_enabled=False)
        engine.observe_b({'bleeding', 'incap'}, 0, 0)
        engine.observe_suppression('positive', 0, 0)
        self.assertIsNone(engine.select(0))

    def test_occlusion_expires_output_without_false_end_or_new_count(self):
        engine = self.engine(feedback_mode='advanced', challenge_rules=[{
            'id': 'two-bleeds',
            'when': {'type': 'count', 'event': 'bleeding', 'seconds': 15, 'count': 2},
            'actions': [{'type': 'increase', 'event': 'bleeding', 'amount': 15}],
        }])
        engine.observe_b({'bleeding'}, 0, 0)
        engine.observe_b(set(), .3, .3, occlusion='scoreboard')
        self.assert_output(engine, .3, 'bleeding', 40)
        hidden = engine.status(.3)['events']['bleeding']
        self.assertTrue(hidden['holding'])
        self.assertFalse(hidden['observable'])
        self.assertTrue(hidden['confirmed'])

        after_hold = .31 + HUD_HOLD_SECONDS
        engine.observe_b(set(), after_hold, after_hold, occlusion='scoreboard')
        self.assertIsNone(engine.select(after_hold))
        hidden = engine.status(after_hold)['events']['bleeding']
        self.assertFalse(hidden['holding'])
        self.assertTrue(hidden['confirmed'])
        engine.observe_b({'bleeding'}, after_hold + .2, after_hold + .2)
        self.assert_output(engine, after_hold + .2, 'bleeding', 40)
        self.assertEqual(engine.status(after_hold + .2)['challenges'][0]['active_stacks'], 0)
        engine.observe_b(set(), after_hold + .4, after_hold + .4)
        engine.observe_b(set(), after_hold + .6, after_hold + .6)
        self.assertIsNone(engine.select(after_hold + .6))
        engine.observe_b({'bleeding'}, after_hold + .8, after_hold + .8)
        self.assert_output(engine, after_hold + .8, 'bleeding', 55)

    def test_two_of_three_confirms_only_entry_and_keeps_negative_debounce_and_release_retrigger(self):
        engine = self.engine(suppression_onset='two_of_three', asr_custom_enabled=True)

        def sample(when, state):
            engine.observe_b(set(), when, when)
            engine.observe_suppression(state, when, when)

        sample(0., 'positive')
        sample(.2, 'negative')
        self.assertIsNone(engine.select(.2))
        sample(.4, 'positive')
        self.assert_output(engine, .4, 'suppression', 60)
        sample(.6, 'negative')
        self.assert_output(engine, .6, 'suppression', 51)
        sample(.8, 'positive')
        self.assertEqual(engine.asr.since, .4)
        self.assertEqual(engine.asr.negatives, 0)
        sample(1., 'negative')
        sample(1.2, 'negative')
        self.assertEqual(engine.asr.phase, 'release')
        sample(1.4, 'positive')
        self.assertEqual((engine.asr.phase, engine.asr.since), ('attack', 1.4))

    def test_two_of_three_discards_duplicate_occluded_and_expired_evidence(self):
        engine = self.engine(suppression_onset='two_of_three')
        engine.observe_b(set(), 0., 0.)
        engine.observe_suppression('positive', 0., 0.)
        engine.observe_suppression('positive', .1, 0.)
        self.assertIsNone(engine.select(.1))
        engine.observe_suppression('occluded', .2, .2)
        engine.observe_suppression('positive', .4, .4)
        self.assertIsNone(engine.select(.4))
        engine.advance(1.05)
        engine.observe_b(set(), 1.05, 1.05)
        engine.observe_suppression('positive', 1.05, 1.05)
        self.assertIsNone(engine.select(1.05))
        engine.observe_suppression('positive', 1.25, 1.25)
        self.assert_output(engine, 1.25, 'suppression', 30)

    def test_missing_confirmation_setting_preserves_single_frame_trigger(self):
        old = copy.deepcopy(DEFAULTS)
        old.pop('suppression_onset')
        old.update(suppression_enabled=True, suppression_feedback_enabled=True)
        config = validate(old)
        self.assertEqual(config['suppression_onset'], 'single_frame')
        with self.assertRaises(ValueError):
            validate(dict(old, suppression_onset='invalid'))
        engine = FeedbackEngine(config)
        engine.observe_b(set(), 0., 0.)
        engine.observe_suppression('positive', 0., 0.)
        self.assert_output(engine, 0., 'suppression', 30)

    def test_expired_suppression_does_not_resume_on_an_occluded_frame(self):
        engine = self.engine()
        engine.observe_b(set(), 0., 0.)
        engine.observe_suppression('positive', 0., 0.)
        self.assert_output(engine, 0., 'suppression', 30)

        engine.observe_b(set(), .65, .65)
        self.assertIsNone(engine.select(.65))
        engine.observe_suppression('occluded', .7, .7, reason='black_transition')
        self.assertIsNone(engine.select(.7))

        engine.observe_suppression('positive', .9, .9)
        self.assert_output(engine, .9, 'suppression', 30)

    def test_hidden_suppression_samples_are_not_negatives(self):
        engine = self.engine()
        engine.observe_b(set(), 0, 0)
        for now in (0, .2, .4, .6, .8):
            engine.observe_suppression('positive', now, now)
        engine.observe_b(set(), .9, .9)
        engine.observe_suppression('negative', 1.0, 1.0)
        self.assertEqual(engine.status(1.)['asr']['consecutive_negatives'], 1)
        engine.observe_suppression('occluded', 1.2, 1.2, reason='tactical_map')
        self.assert_output(engine, 1.2, 'suppression', 30)
        self.assertFalse(engine.status(1.2)['events']['suppression']['observable'])
        engine.observe_suppression('negative', 1.4, 1.4)
        self.assert_output(engine, 1.4, 'suppression', 30)
        self.assertEqual(engine.status(1.4)['asr']['consecutive_negatives'], 1)
        engine.observe_suppression('negative', 1.6, 1.6)
        self.assertEqual(engine.status(1.6)['events']['suppression']['confirmed'], False)
        self.assertIsNone(engine.select(1.6))

    def test_input_interruption_does_not_play_release(self):
        engine = self.engine(asr_custom_enabled=True)
        engine.observe_b(set(), 0, 0)
        engine.observe_suppression('positive', 0, 0)
        self.assert_output(engine, .1, 'suppression', 56)
        engine.interrupt(.1, 'capture_failure')
        self.assertIsNone(engine.select(.1))
        state = engine.status(.1)
        self.assertEqual(state['input_state'], 'capture_failure')
        self.assertEqual(state['asr']['phase'], 'idle')
        self.assertFalse(state['events']['suppression']['observable'])
        engine.observe_b(set(), .2, .2)
        engine.observe_suppression('negative', .2, .2)
        self.assertIsNone(engine.select(.2))
        engine.observe_suppression('positive', .4, .4)
        self.assert_output(engine, .4, 'suppression', 60)

    def test_after_interruption_old_confirmed_event_requires_fresh_positive(self):
        engine = self.engine()
        engine.observe_b({'incap', 'bleeding'}, 0, 0)
        self.assert_output(engine, 0, 'incap', 55)
        engine.interrupt(.1, 'stale_frame')
        self.assertIsNone(engine.select(.1))
        engine.observe_b(set(), .2, .2, occlusion='scoreboard')
        self.assertIsNone(engine.select(.2))
        engine.observe_b(set(), .4, .4)
        self.assertIsNone(engine.select(.4))
        self.assertTrue(engine.status(.4)['events']['incap']['confirmed'])
        self.assertFalse(engine.status(.4)['events']['incap']['observable'])
        engine.observe_b({'bleeding'}, .6, .6)
        self.assert_output(engine, .6, 'bleeding', 40)

    def test_simple_mode_custom_asr_is_independent_from_challenge_rules(self):
        asr = dict(ASR_DEFAULTS, attack_peak_pct=180, attack_seconds=1.2,
                   sustain_pct=80, release_seconds=.8)
        custom = self.engine(asr_custom_enabled=True, suppression_asr=asr,
                             suppression_strength=30, global_strength_limit=100)
        baseline = self.engine(asr_custom_enabled=False, suppression_asr=asr,
                               suppression_strength=30, global_strength_limit=100)
        for engine in (custom, baseline):
            engine.observe_b(set(), 0, 0)
            engine.observe_suppression('positive', 0, 0)
        self.assert_output(custom, 0, 'suppression', 54)
        self.assert_output(baseline, 0, 'suppression', 30)
        self.assertEqual(custom.status(0)['asr']['source'], 'custom')
        self.assertEqual(baseline.status(0)['asr']['source'], 'off')
        self.assertEqual(custom.status(0)['challenges'], [])
        # 1.2 s attack: midway between 180% and 80% is 130% of base 30.
        for engine in (custom, baseline):
            engine.observe_suppression('positive', .6, .6)
        self.assert_output(custom, .6, 'suppression', 39)
        self.assert_output(baseline, .6, 'suppression', 30)

    def test_advanced_curves_rules_and_cap_are_separate_from_simple(self):
        asr = dict(ASR_DEFAULTS, attack_peak_pct=300, attack_seconds=.8,
                   attack_curve='ease_in', sustain_pct=50, release_seconds=.6,
                   release_curve='ease_out')
        rules = [{
            'id': 'death-amplifier',
            'when': {'type': 'start', 'event': 'death'},
            'effect': {'mode': 'temporary', 'seconds': 1},
            'actions': [
                {'type': 'increase', 'event': 'death', 'amount': 100},
                {'type': 'waveform', 'event': 'death', 'waveform': 'incap'},
            ],
        }]
        settings = dict(suppression_strength=40, suppression_asr=asr, challenge_rules=rules,
                        global_strength_limit=100)
        advanced = self.engine(feedback_mode='advanced', asr_custom_enabled=True, **settings)
        simple = self.engine(feedback_mode='simple', asr_custom_enabled=True, **settings)
        advanced_without_asr = self.engine(feedback_mode='advanced', **settings)
        for engine in (advanced, simple, advanced_without_asr):
            engine.observe_b(set(), 0, 0, death=True, death_started=True)
            engine.observe_suppression('positive', 0, 0)
        self.assert_output(advanced, 0, 'suppression', 100)
        self.assert_output(simple, 0, 'suppression', 100)
        self.assert_output(advanced_without_asr, 0, 'suppression', 40)
        for engine in (advanced, simple):
            engine.observe_suppression('positive', .2, .2)
        self.assert_output(advanced, .4, 'suppression', 95)
        self.assert_output(simple, .4, 'suppression', 95)
        self.assertEqual(advanced.resolve_profile('death', advanced.config['events']['death']),
                         dict(advanced.config['events']['death'], strength=100, waveform='incap'))
        self.assertEqual(simple.resolve_profile('death', simple.config['events']['death']),
                         simple.config['events']['death'])

        advanced.observe_b(set(), .6, .6)
        advanced.observe_suppression('positive', .6, .6)
        advanced.observe_suppression('negative', .8, .8)
        self.assert_output(advanced, .8, 'suppression', 20)
        advanced.observe_suppression('negative', 1.0, 1.0)
        self.assert_output(advanced, 1.3, 'suppression', 5)
        self.assertIsNone(advanced.select(1.6))
        self.assertEqual(advanced.resolve_profile('death', advanced.config['events']['death'])['strength'], 70)

    def test_personal_curves_require_guard_but_keep_configured_values(self):
        profiles = copy.deepcopy(DEFAULTS['events'])
        profiles['bleeding'].update(asr_enabled=True,
                                    asr=dict(ASR_DEFAULTS, attack_peak_pct=175))
        no_guard = self.engine(events=profiles, feedback_mode='advanced')
        no_guard.observe_b({'bleeding'}, 0, 0)
        self.assert_output(no_guard, 0, 'bleeding', 40)
        state = no_guard.status(0)['event_asr']['bleeding']
        self.assertTrue(state['enabled'])
        self.assertFalse(state['effective'])
        self.assertEqual(state['parameters']['attack_peak_pct'], 175)

        # A user may enable protection before entering their actual HUD keys.
        guard = {'enabled': True, 'keys': []}
        guarded = self.engine(events=profiles, overlay_key_guard=guard)
        guarded.observe_b({'bleeding'}, 0, 0)
        self.assert_output(guarded, 0, 'bleeding', 70)
        self.assertTrue(guarded.status(0)['event_asr']['bleeding']['effective'])
        self.assertFalse(guarded.status(0)['event_asr']['incap']['effective'])

        receiver = self.engine(events=profiles, overlay_key_guard=guard, operation_mode='vehicle',
                               vehicle_role='gunner', gunner_receive_only=True)
        self.assertFalse(receiver.status(0)['event_asr']['bleeding']['effective'])

    def test_personal_curves_follow_confirmed_edges_and_keep_lower_curve_on_handoff(self):
        profiles = copy.deepcopy(DEFAULTS['events'])
        profiles['bleeding'].update(asr_enabled=True, asr=dict(ASR_DEFAULTS,
                                    attack_peak_pct=175, attack_seconds=.4, sustain_pct=80))
        profiles['incap'].update(asr_enabled=True, asr=dict(ASR_DEFAULTS,
                                 attack_peak_pct=220, attack_seconds=.2))
        engine = self.engine(events=profiles, operation_mode='vehicle', global_strength_limit=90,
                             overlay_key_guard={'enabled': True, 'keys': ['Tab']})
        engine.observe_b({'bleeding'}, 0, 0)
        self.assert_output(engine, 0, 'bleeding', 70)
        self.assertEqual(engine.select(0)['arbitration_strength'], 40)
        engine.observe_b({'bleeding', 'incap'}, .2, .2)
        self.assert_output(engine, .2, 'incap', 90)

        engine.observe_b({'bleeding'}, .6, .6)
        self.assert_output(engine, .6, 'incap', 55)
        engine.observe_b({'bleeding'}, .8, .8)
        self.assert_output(engine, .8, 'bleeding', 32)
        event_asr = engine.status(.8)['event_asr']
        self.assertEqual(event_asr['bleeding']['phase'], 'sustain')
        self.assertEqual(event_asr['incap']['phase'], 'release')

        engine.observe_b(set(), 1., 1.)
        self.assert_output(engine, 1., 'bleeding', 32)
        engine.observe_b(set(), 1.2, 1.2)
        self.assertEqual(engine.status(1.2)['event_asr']['bleeding']['phase'], 'release')
        self.assertFalse(engine.status(1.2)['events']['bleeding']['confirmed'])
        self.assert_output(engine, 1.4, 'bleeding', 16)
        engine.observe_b({'bleeding'}, 1.45, 1.45)
        self.assert_output(engine, 1.45, 'bleeding', 70)

    def test_personal_asr_stops_when_hidden_or_interrupted_and_resumes_same_injury(self):
        profiles = copy.deepcopy(DEFAULTS['events'])
        profiles['incap']['asr_enabled'] = True
        engine = self.engine(events=profiles, overlay_key_guard={'enabled': True, 'keys': ['Tab']})
        engine.observe_b({'incap'}, 0, 0)
        engine.observe_b(set(), .3, .3, occlusion='scoreboard')
        self.assertEqual(engine.status(.3)['event_asr']['incap']['phase'], 'attack')
        self.assertTrue(engine.status(.3)['events']['incap']['holding'])
        after_hold = .31 + HUD_HOLD_SECONDS
        engine.observe_b(set(), after_hold, after_hold, occlusion='scoreboard')
        self.assertIsNone(engine.select(after_hold))
        self.assertEqual(engine.status(after_hold)['event_asr']['incap']['phase'], 'idle')
        engine.observe_b({'incap'}, 1.2, 1.2)
        self.assert_output(engine, 1.2, 'incap', 55)
        self.assertEqual(engine.status(1.2)['event_asr']['incap']['phase'], 'sustain')

        engine.interrupt(1.21, 'stale_frame')
        self.assertIsNone(engine.select(1.21))
        self.assertEqual(engine.status(1.21)['event_asr']['incap']['phase'], 'idle')
        engine.observe_b(set(), 1.3, 1.3)
        self.assertIsNone(engine.select(1.3))
        engine.observe_b({'incap'}, 1.4, 1.4)
        self.assert_output(engine, 1.4, 'incap', 55)

    def test_old_profiles_receive_independent_asr_defaults(self):
        previous = copy.deepcopy(DEFAULTS)
        previous['asr_custom_enabled'] = True
        for event in ('bleeding', 'incap'):
            del previous['events'][event]['asr_enabled']
            del previous['events'][event]['asr']
        new = validate(previous)
        self.assertTrue(new['asr_custom_enabled'])
        self.assertNotIn('asr_enabled', new['events']['death'])
        for event in ('bleeding', 'incap'):
            self.assertFalse(new['events'][event]['asr_enabled'])
            self.assertEqual(new['events'][event]['asr'], ASR_DEFAULTS)
        new['events']['bleeding']['asr']['release_seconds'] = 31
        self.assertEqual(new['events']['incap']['asr']['release_seconds'], .4)
        with self.assertRaises(ValueError):
            validate(new)


if __name__ == '__main__':
    unittest.main()
