"""Feedback lease regressions using real engine logic and independent sample clocks."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.module_feedback_replay import EngineReplay, feedback_config, observation


class MixedFeedbackReplay(EngineReplay):
    def sample(self, stamp, *, classes=None, hud=None, occlusion=None, renew=False):
        self.clock = stamp
        engine = self.engine
        self.frame = SimpleNamespace(timestamp=stamp, source='synthetic-local', generation=engine.generation)
        if classes is not None:
            engine.feedback_policy.observe_b(classes, 0, stamp, self.frame.source, engine.generation)
            engine.feedback_engine.observe_b(classes, stamp, stamp, occlusion=occlusion)
        if hud is not None:
            engine._publish_vehicle(hud, self.frame)
        engine.feedback_engine.advance(stamp)
        return self.sync(stamp, renew=renew)


class IndependentFeedbackInputs(unittest.TestCase):
    def setUp(self):
        self.config = feedback_config()
        self.config.update(operation_mode='infantry', frame_interval=.5)
        for event in ('bleeding', 'incap', 'death'):
            self.config['events'][event].update(enabled=True, strength=40)

    def test_stale_personal_sample_keeps_a_fresh_vehicle_task(self):
        with MixedFeedbackReplay(cfg=self.config) as replay:
            low_hud = observation({'mobility': .2})
            for index in range(6):
                view = replay.sample(100. + index * .2, classes=set(), hud=low_hud)
            self.assertEqual(view['event'], 'vehicle_low')
            task = replay.engine._feedback_task
            mark = len(replay.app.calls)

            for stamp in (101.2, 101.4, 101.6, 101.8, 102.02, 102.2, 102.4):
                view = replay.sample(stamp, hud=low_hud, renew=True)
                self.assertEqual(view['event'], 'vehicle_low')
                self.assertEqual(replay.engine._feedback_task, task)

            observed = replay.engine.feedback_engine
            self.assertFalse(observed.signals['incap'].fresh(replay.clock, observed.b_freshness))
            self.assertEqual(replay.app.calls[mark:], [('renew', task, replay.engine.generation)] * 7)

    def test_invalid_or_stale_vehicle_hud_does_not_cancel_bleeding(self):
        for invalid in (False, True):
            with self.subTest(invalid=invalid), MixedFeedbackReplay(cfg=self.config) as replay:
                view = replay.sample(100., classes={'bleeding'}, hud=observation({'mobility': .8}))
                self.assertEqual(view['event'], 'bleeding')
                task = replay.engine._feedback_task
                mark = len(replay.app.calls)

                if invalid:
                    view = replay.sample(100.4, classes={'bleeding'}, hud=observation(hud_valid=False), renew=True)
                    self.assertFalse(replay.engine.state['vehicle']['hud_valid'])
                else:
                    replay.sample(100.55, classes={'bleeding'})
                    view = replay.sample(101.1, classes={'bleeding'}, renew=True)
                    self.assertGreater(replay.clock - replay.engine.state['vehicle']['timestamp'], 1.)

                self.assertEqual(view['event'], 'bleeding')
                self.assertEqual(replay.engine._feedback_task, task)
                self.assertIn(('renew', task, replay.engine.generation), replay.app.calls[mark:])
                self.assertFalse(any(call[0] in ('stop', 'cancel', 'begin') for call in replay.app.calls[mark:]))

    def test_personal_model_error_cancels_bleeding_and_selects_current_vehicle(self):
        with MixedFeedbackReplay(cfg=self.config) as replay:
            low_hud = observation({'mobility': .2})
            for index in range(6):
                view = replay.sample(100. + index * .2, classes={'bleeding'}, hud=low_hud)
            self.assertEqual(view['event'], 'bleeding')
            engine = replay.engine
            task = engine._feedback_task
            mark = len(replay.app.calls)

            engine._invalidate_personal_observation(replay.clock)

            self.assertEqual(replay.view()['event'], 'vehicle_low')
            self.assertIn(('cancel', task, engine.generation), replay.app.calls[mark:])
            self.assertNotIn(('stop',), replay.app.calls[mark:])

    def test_invalid_suppression_does_not_cancel_bleeding(self):
        self.config.update(suppression_enabled=True, suppression_feedback_enabled=True)
        with MixedFeedbackReplay(cfg=self.config) as replay:
            replay.sample(100., classes={'bleeding'})
            replay.engine._publish_suppression({'state': 'absent', 'score': 0.}, replay.frame)
            self.assertEqual(replay.view()['event'], 'bleeding')
            task = replay.engine._feedback_task
            mark = len(replay.app.calls)

            replay.engine._invalidate_suppression('fixture observer stopped')
            self.assertEqual(replay.sample(100.2, classes={'bleeding'}, renew=True)['event'], 'bleeding')
            self.assertEqual(replay.engine._feedback_task, task)
            self.assertEqual(replay.app.calls[mark:], [('renew', task, replay.engine.generation)])

    def test_fresh_suppression_task_survives_stale_personal_sample(self):
        self.config.update(suppression_enabled=True, suppression_feedback_enabled=True)
        with MixedFeedbackReplay(cfg=self.config) as replay:
            replay.sample(100., classes=set())
            positive = {'state': 'present', 'score': .99}
            replay.engine._publish_suppression(positive, replay.frame)
            self.assertEqual(replay.view()['event'], 'suppression')
            task = replay.engine._feedback_task
            mark = len(replay.app.calls)

            for stamp in (100.2, 100.4, 100.6, 100.8, 101.02, 101.2):
                self.assertEqual(replay.sample(stamp, renew=True)['event'], 'suppression')
                replay.engine._publish_suppression(positive, replay.frame)
                self.assertEqual(replay.engine._feedback_task, task)

            self.assertEqual(replay.app.calls[mark:], [('renew', task, replay.engine.generation)] * 6)

    def test_short_incap_sampling_gap_keeps_task_but_long_expiry_cancels_locally(self):
        with MixedFeedbackReplay(cfg=self.config) as replay:
            self.assertEqual(replay.sample(100., classes={'incap'})['event'], 'incap')
            task = replay.engine._feedback_task
            mark = len(replay.app.calls)

            for stamp in (100.5, 101.02):
                self.assertEqual(replay.sample(stamp, renew=True)['event'], 'incap')
                self.assertEqual(replay.engine._feedback_task, task)
            self.assertEqual(replay.sample(101.08, classes={'incap'})['event'], 'incap')
            self.assertEqual(replay.engine._feedback_task, task)

            self.assertIsNone(replay.sample(104.2, renew=True)['event'])
            self.assertIsNone(replay.app.active)
            self.assertIn(('cancel', task, replay.engine.generation), replay.app.calls[mark:])
            self.assertFalse(any(call[0] in ('stop', 'begin') for call in replay.app.calls[mark:]))

            self.assertEqual(replay.sample(104.4, classes={'incap'})['event'], 'incap')
            self.assertNotEqual(replay.engine._feedback_task, task)

    def test_short_incap_grace_cannot_start_a_task_from_a_stale_sample(self):
        with MixedFeedbackReplay(cfg=self.config) as replay:
            replay.sample(100., classes={'incap'})
            replay.engine._cancel_feedback()
            mark = len(replay.app.calls)

            self.assertIsNone(replay.sample(101.05, renew=True)['event'])
            self.assertFalse(replay.app.calls[mark:])

    def test_short_incap_gap_preserves_asr_sustain(self):
        self.config['overlay_key_guard'].update(enabled=True, keys=['A'])
        self.config['events']['incap'].update(asr_enabled=True)
        self.config['events']['incap']['asr']['sustain_pct'] = 60
        with MixedFeedbackReplay(cfg=self.config) as replay:
            self.assertEqual(replay.sample(100., classes={'incap'})['strength'], 80)
            task = replay.engine._feedback_task
            self.assertEqual(replay.sample(100.75)['strength'], 24)
            mark = len(replay.app.calls)

            self.assertEqual(replay.sample(101.02, renew=True)['strength'], 24)
            self.assertEqual(replay.sample(101.1, classes={'incap'})['strength'], 24)
            self.assertEqual(replay.engine._feedback_task, task)
            self.assertEqual(replay.app.calls[mark:], [('renew', task, replay.engine.generation)])

    def test_confirmed_personal_negatives_cancel_incap_before_expiry(self):
        with MixedFeedbackReplay(cfg=self.config) as replay:
            replay.sample(100., classes={'incap'})
            task = replay.engine._feedback_task
            mark = len(replay.app.calls)

            self.assertEqual(replay.sample(100.5, classes=set())['event'], 'incap')
            self.assertIsNone(replay.sample(101., classes=set())['event'])
            self.assertIn(('cancel', task, replay.engine.generation), replay.app.calls[mark:])
            self.assertNotIn(('stop',), replay.app.calls[mark:])

    def test_confirmed_death_renews_through_personal_expiry_until_timeout(self):
        self.config['events']['death']['duration'] = 5.
        with MixedFeedbackReplay(cfg=self.config) as replay:
            engine = replay.engine
            replay.sample(100., classes={'incap'})
            engine.rules.observe({'incap'}, .4, 100.)
            for stamp in (100.5, 101., 101.5):
                replay.sample(stamp, classes=set())
                event = engine.rules.observe(set(), .99, stamp)
            self.assertEqual(event, 'death')
            engine._death_seen = True
            self.assertTrue(engine._submit_event(event, replay.clock))
            task = engine._feedback_task
            self.assertEqual(replay.view()['event'], 'death')
            mark = len(replay.app.calls)

            for stamp in (102.6, 103.6, 104.6, 105.6, 106.49):
                self.assertEqual(replay.sample(stamp, renew=True)['event'], 'death')
                self.assertEqual(engine._feedback_task, task)
            self.assertFalse(any(call[0] in ('stop', 'cancel', 'begin') for call in replay.app.calls[mark:]))

            self.assertIsNone(replay.sample(106.51)['event'])
            self.assertIn(('cancel', task, engine.generation), replay.app.calls[mark:])

    def test_actual_capture_loss_still_clears_all_output(self):
        with MixedFeedbackReplay(cfg=self.config) as replay:
            self.assertEqual(replay.sample(100., classes={'bleeding'})['event'], 'bleeding')
            mark = len(replay.app.calls)
            replay.frame = None

            self.assertIsNone(replay.sync(100.2)['event'])
            self.assertIn(('stop',), replay.app.calls[mark:])
            self.assertIsNone(replay.app.active)

    def test_app_disconnect_clears_output_and_requires_explicit_start(self):
        with MixedFeedbackReplay(cfg=self.config) as replay:
            engine = replay.engine
            self.assertEqual(replay.sample(100., classes={'bleeding'})['event'], 'bleeding')
            mark = len(replay.app.calls)
            replay.app.ready = False
            replay.app.epoch += 1

            with patch.object(engine.quit, 'wait', side_effect=[False, True]):
                engine._lease_loop()
            self.assertIn(('stop',), replay.app.calls[mark:])
            self.assertIsNone(replay.app.active)
            self.assertFalse(engine.output_armed)

            replay.app.ready = True
            self.assertIsNone(replay.sample(100.4, classes={'bleeding'})['event'])
            self.assertFalse(any(call[0] == 'begin' for call in replay.app.calls[mark:]))

    def test_manual_stop_and_exit_still_clear_all_output(self):
        with MixedFeedbackReplay(cfg=self.config) as replay:
            engine = replay.engine
            self.assertEqual(replay.sample(100., classes={'bleeding'})['event'], 'bleeding')
            mark = len(replay.app.calls)
            engine.stop_local_feedback()
            self.assertIn(('stop',), replay.app.calls[mark:])
            self.assertIsNone(replay.app.active)

            engine.start()
            engine.state['running'] = True
            self.assertEqual(replay.sample(100.5, classes={'bleeding'})['event'], 'bleeding')
            close_mark = len(replay.app.calls)

        self.assertIn(('stop',), replay.app.calls[close_mark:])
        self.assertIsNone(replay.app.active)


if __name__ == '__main__':
    unittest.main()
