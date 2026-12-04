"""External person events retain the experimental build's independent input checks."""
import unittest
from unittest.mock import patch

from tools.module_feedback_replay import EngineReplay, feedback_config


class ExternalPersonalFeedback(unittest.TestCase):
    def replay(self, death_mode='timed', **options):
        config = feedback_config()
        config.update(operation_mode='infantry', vehicle_local_enabled=False,
                      suppression_enabled=True, suppression_feedback_enabled=True,
                      death_mode=death_mode, **options)
        for event in ('bleeding', 'incap', 'death'):
            config['events'][event].update(enabled=True, strength=30)
        replay = self.enterContext(EngineReplay(cfg=config))
        replay.feed(100.)
        replay.engine._invalidate_suppression('test observer unavailable', 'invalid')
        return replay

    def test_external_person_event_uses_fresh_person_input_with_invalid_suppression(self):
        for event in ('bleeding', 'incap', 'death'):
            with self.subTest(event=event):
                replay = self.replay()
                self.assertTrue(replay.engine.trigger(event))
                self.assertEqual(replay.view()['event'], event)

    def test_external_challenge_uses_person_input_until_it_expires(self):
        replay = self.replay(death_mode='challenge')
        engine = replay.engine
        self.assertTrue(engine.trigger('death'))
        self.assertTrue(engine.challenge_latched)
        self.assertFalse(engine._challenge_from_black_screen)
        self.assertTrue(engine._eligible_challenge())
        replay.clock += engine.feedback_engine.b_freshness + .01
        replay.frame.timestamp = replay.clock
        self.assertFalse(engine._eligible_challenge())

    def test_expired_person_input_rejects_external_event_with_fresh_capture(self):
        replay = self.replay()
        replay.clock += replay.engine.feedback_engine.b_freshness + .01
        replay.frame.timestamp = replay.clock
        self.assertTrue(replay.engine._output_target_eligible(replay.clock))
        self.assertFalse(replay.engine.trigger('death'))
        self.assertFalse(replay.begins())

    def test_challenge_waveform_replacement_rechecks_capture_and_rule_after_cancel(self):
        rule = dict(id='change-wave', when=dict(type='active', event='bleeding'),
                    actions=[dict(type='waveform', event='death', waveform='incap')],
                    effect=dict(mode='temporary', seconds=.2))
        for delay, expected_waveforms in ((.4, ['death', 'death']), (2., ['death'])):
            with self.subTest(delay=delay):
                replay = self.replay('challenge', feedback_mode='advanced', challenge_rules=[rule])
                engine = replay.engine
                self.assertTrue(engine.trigger('death'))
                engine._sync_death_challenge(replay.clock)
                replay.clock += .05
                engine.feedback_engine.observe_b({'bleeding'}, replay.clock, replay.clock)
                self.assertEqual(engine.feedback_engine.resolve_profile('death', engine.cfg['events']['death'])['waveform'], 'incap')
                cancel = replay.app.continuous_cancel

                def slow_cancel(task, generation):
                    replay.clock += delay
                    return cancel(task, generation)

                with patch.object(replay.app, 'continuous_cancel', side_effect=slow_cancel):
                    engine._sync_death_challenge(replay.clock)
                self.assertEqual([call[3]['waveform'] for call in replay.begins()], expected_waveforms)
                self.assertTrue(engine.challenge_latched)
                self.assertEqual(replay.app.active is None, delay == 2.)

    def test_stale_capture_rejects_external_event_with_fresh_person_input(self):
        replay = self.replay()
        replay.frame.timestamp -= 2.
        self.assertFalse(replay.engine.trigger('death'))
        self.assertFalse(replay.begins())

    def test_changed_device_session_rejects_external_event(self):
        replay = self.replay()
        replay.app.epoch += 1
        self.assertFalse(replay.engine.trigger('death'))
        self.assertFalse(replay.begins())
