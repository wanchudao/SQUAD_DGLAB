"""Device-free regression on the normal capture, inference and feedback entry points."""
import copy
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from squad_v2.capture import Frame
from squad_v2.config import ASR_DEFAULTS, DEFAULTS
from squad_v2.engine import Engine
from tests_v2.test_engine import Transport, until
from tests_v2.test_observer import B, Capture, Observer


class RecordingTransport(Transport):
    def __init__(self):
        super().__init__()
        self.log = []
        self.ready = self.calibrated = True
        self.epoch = 0

    def continuous_begin(self, task, generation, profile, channel):
        self.log.append(('begin', task, generation, dict(profile), channel))
        return super().continuous_begin(task, generation, profile, channel)

    def continuous_update(self, task, generation, strength):
        self.log.append(('update', task, generation, strength))
        return True

    def continuous_cancel(self, task, generation):
        self.log.append(('cancel', task, generation))
        return super().continuous_cancel(task, generation)

    def emergency_stop(self):
        self.log.append(('emergency_stop',))
        return True

    def stop(self):
        self.log.append(('stop',))
        return super().stop()


class FeedCapture(Capture):
    overlay = ''
    dark = False
    light_pixels = np.full((1080, 1920, 3), 80, np.uint8)
    dark_pixels = np.zeros((1080, 1920, 3), np.uint8)

    def read(self):
        timestamp = time.monotonic() - (2 if self.stale else 0)
        pixels = self.dark_pixels if self.dark else self.light_pixels
        return Frame(pixels, timestamp, self.generation, self.source, hud_overlay=self.overlay), ''


class DynamicB(B):
    classes = set()

    def run(self, *args):
        type(self).calls += 1
        return [dict(name=name, class_id=int(name == 'incap'), score=.99, xyxy=[1, 1, 5, 5])
                for name in self.classes], 1


class DynamicObserver(Observer):
    result_state = 'present'
    present_score = .99
    explode = False
    positive_after_one_negative = False

    def run(self, frame):
        type(self).calls += 1
        if self.entered:
            self.entered.set()
        if self.gate:
            self.gate.wait(3)
        if self.explode:
            raise RuntimeError('observer fixture failure')
        state = self.result_state
        if self.positive_after_one_negative:
            type(self).positive_after_one_negative = False
            state = 'absent'
        return dict(state=state, raw_state=state, score=self.present_score if state == 'present' else .3,
                    excluded_fixed_seat=False, reason='', latency_ms=1, device=self.device, model_ready=True)


class ThunderEngineTest(unittest.TestCase):
    def setUp(self):
        FeedCapture.instances = []
        FeedCapture.stale = FeedCapture.dark = False
        FeedCapture.overlay = ''
        DynamicB.calls = 0
        DynamicB.classes = set()
        DynamicObserver.calls = 0
        DynamicObserver.gate = DynamicObserver.entered = None
        DynamicObserver.result_state = 'present'
        DynamicObserver.explode = DynamicObserver.positive_after_one_negative = False
        DynamicObserver.present_score = .99
        self.transport = RecordingTransport()
        self.engine = None
        for target, replacement in [('squad_v2.capture.Capture', FeedCapture),
                                    ('squad_v2.inference.Detector', DynamicB),
                                    ('squad_v2.engine.open_observer', DynamicObserver)]:
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg.update(suppression_enabled=True, suppression_feedback_enabled=True,
                        suppression_strength=37, suppression_waveform='bleeding',
                        frame_interval=.1, preview=False)

    def tearDown(self):
        if DynamicObserver.gate:
            DynamicObserver.gate.set()
        if self.engine:
            self.engine.close()

    def make(self, *, start=True):
        self.engine = Engine(self.cfg, self.transport)
        until(lambda: self.engine.status()['model_ready'])
        if start:
            self.engine.start()
        return self.engine

    def feedback(self):
        return self.engine.status()['feedback']

    def test_local_resize_preserves_current_remote_vehicle_lease_until_disconnect(self):
        from tools.module_feedback_replay import observation
        pixels = np.full((1080, 1920, 3), 80, np.uint8)
        epoch = 1
        connected = True
        last_packet = 0.

        def read(capture):
            return Frame(pixels, time.monotonic(), capture.generation, capture.source, geometry_epoch=epoch), ''

        def poll(now):
            nonlocal last_packet
            if not connected or now - last_packet < .195:
                return None
            last_packet = now
            return dict(timestamp=now, valid_until=now+1., source='driver', generation=0,
                        session_id='session', connection_epoch=2, result=observation({'mobility':.2}))

        self.cfg.update(operation_mode='vehicle', vehicle_role='gunner', gunner_receive_only=False)
        self.cfg['vehicle']['feedback_enabled'] = True
        with patch.object(FeedCapture, 'read', read):
            engine = self.make()
            with patch.object(engine.share, 'status', side_effect=lambda: dict(connected=connected, connection_epoch=2)), \
                    patch.object(engine.share, 'poll', side_effect=poll):
                engine.share_running = True
                until(lambda: self.feedback().get('event') == 'vehicle_low', 6)
                with engine.lock:
                    task = engine._feedback_task
                    stops = self.transport.stops
                    pixels = np.full((1440, 2560, 3), 80, np.uint8)
                    epoch += 1
                    # The lease tick can see the new frame before the inference worker.
                    engine._sync_feedback(time.monotonic(), renew=True)
                    self.assertEqual(engine._feedback_task, task)
                until(lambda: engine.status()['size'] == [2560, 1440])
                self.assertEqual(engine._feedback_task, task)
                self.assertEqual(self.transport.stops, stops)
                connected = False
                until(lambda: engine._feedback_task is None)
                self.assertIn(task, self.transport.cancels)

    def asr(self):
        return self.engine.status()['feedback_engine']['asr']

    def begins_for(self, event):
        return [entry for entry in self.transport.log if entry[0] == 'begin' and entry[3].get('_event') == event]

    def test_connection_and_calibration_require_explicit_start(self):
        self.transport.calibrated = False
        engine = self.make(start=False)
        with self.assertRaises(RuntimeError):
            engine.start()
        self.transport.calibrated = True
        self.assertFalse(engine.status()['feedback_armed'])
        self.assertEqual(self.transport.begins, [])
        engine.start()
        until(lambda: self.feedback()['active'])
        self.assertTrue(engine.status()['feedback_armed'])

    def test_vehicle_mode_releases_suppression_and_keeps_personal_feedback(self):
        with patch('squad_v2.engine.open_observer', side_effect=DynamicObserver) as load_observer:
            engine = self.make()
            until(lambda: bool(self.begins_for('suppression')))
            infantry_task = self.begins_for('suppression')[-1][1]
            observer_calls = DynamicObserver.calls
            stops_before = len([entry for entry in self.transport.log if entry[0] == 'stop'])

            engine.configure(dict(self.cfg, operation_mode='vehicle'))
            # The vehicle switch uses the single relay-wide stop; it must forget
            # both local task ids, reset visible feedback, and keep B running.
            self.assertGreater(len([entry for entry in self.transport.log if entry[0] == 'stop']), stops_before)
            self.assertIsNone(engine._feedback_task)
            self.assertIsNone(engine._challenge_task)
            self.assertFalse(engine.status()['feedback']['active'])
            self.assertIsNone(engine.suppression_observer)
            self.assertFalse(engine.status()['suppression']['enabled'])
            self.assertTrue(engine.cfg['suppression_feedback_enabled'])
            DynamicB.classes = {'bleeding'}
            engine.start()
            until(lambda: self.feedback()['event'] == 'bleeding')
            DynamicB.classes = {'incap'}
            until(lambda: self.feedback()['event'] == 'incap')
            self.assertEqual(DynamicObserver.calls, observer_calls)
            self.assertEqual(load_observer.call_count, 1)

            engine.configure(self.cfg)
            self.assertTrue(engine.status()['suppression']['model_ready'])
            self.assertEqual(load_observer.call_count, 2)

    def test_model_switch_uses_frozen_cutoff_and_stops_previous_output(self):
        with patch('squad_v2.engine.open_observer', side_effect=DynamicObserver) as open_observer:
            self.cfg['suppression_model'] = 'round11_e5'
            DynamicObserver.present_score = .80
            engine = self.make()
            until(lambda: self.feedback()['active'])
            self.assertEqual(engine.status()['suppression']['model'], 'round11_e5')

            engine.configure(dict(self.cfg, suppression_model='round9_e5'))
            self.assertFalse(engine.desired)
            self.assertFalse(self.feedback()['active'])
            self.assertIn(('stop',), self.transport.log)
            DynamicObserver.present_score = .87
            engine.start()
            until(lambda: engine.status()['suppression'].get('observation') == 'negative')
            self.assertFalse(self.feedback()['active'])
            self.assertEqual(engine.status()['suppression']['model'], 'round9_e5')
            self.assertEqual(len(self.begins_for('suppression')), 1)

            DynamicObserver.present_score = .90
            until(lambda: self.feedback()['active'])
            self.assertEqual(len(self.begins_for('suppression')), 2)
            self.assertEqual([call.args[0] for call in open_observer.call_args_list], ['round11_e5', 'round9_e5'])

    def test_asr_debounces_on_one_waveform_task_and_resumes_attack_during_release(self):
        self.cfg['asr_custom_enabled'] = True
        self.make()
        until(lambda: self.asr()['phase'] == 'sustain' and self.feedback().get('strength') == 37)
        began = self.begins_for('suppression')
        self.assertEqual(len(began), 1)
        _, task, _, profile, _ = began[0]
        self.assertEqual((profile['strength'], profile['waveform']), (74, 'bleeding'))
        until(lambda: len(self.transport.renews) > 0)

        DynamicObserver.positive_after_one_negative = True
        until(lambda: self.asr()['consecutive_negatives'] == 1)
        self.assertEqual(self.asr()['phase'], 'sustain')
        self.assertEqual(self.feedback()['strength'], 37)
        until(lambda: self.asr()['consecutive_negatives'] == 0)
        self.assertEqual(self.asr()['phase'], 'sustain')

        DynamicObserver.result_state = 'absent'
        until(lambda: self.asr()['phase'] == 'release')
        DynamicObserver.result_state = 'present'
        until(lambda: self.asr()['phase'] == 'attack')
        self.assertEqual(self.begins_for('suppression'), began)
        self.assertNotIn(task, self.transport.cancels)
        self.assertTrue(any(entry[0:2] == ('update', task) and 0 < entry[3] < 37 for entry in self.transport.log))

        until(lambda: self.asr()['phase'] == 'sustain')
        DynamicObserver.result_state = 'absent'
        until(lambda: self.asr()['phase'] == 'release')
        until(lambda: not self.feedback()['active'])
        self.assertIn(task, self.transport.cancels)

    def test_incap_bleeding_and_suppression_handoff_preserves_lower_state(self):
        self.cfg['asr_custom_enabled'] = True
        self.cfg['suppression_blend'] = 'sum'  # Existing saved profiles retain the field.
        self.cfg['events']['bleeding']['waveform'] = 'official_tease2'
        self.make()
        until(lambda: self.asr()['phase'] == 'sustain')
        suppression_task = self.begins_for('suppression')[-1][1]
        DynamicB.classes = {'bleeding'}
        until(lambda: self.feedback()['event'] == 'bleeding')
        self.assertIn(suppression_task, self.transport.cancels)
        self.assertEqual((self.feedback()['strength'], self.feedback()['waveform']), (40, 'official_tease2'))

        DynamicB.classes = {'bleeding', 'incap'}
        until(lambda: self.feedback()['event'] == 'incap')
        self.assertEqual((self.feedback()['strength'], self.feedback()['waveform']), (55, 'incap'))
        DynamicB.classes = {'bleeding'}
        until(lambda: self.feedback()['event'] == 'bleeding')
        DynamicB.classes = set()
        until(lambda: self.feedback()['event'] == 'suppression')
        self.assertEqual(self.feedback()['strength'], 37)
        self.assertEqual(self.asr()['phase'], 'sustain')

    def test_dark_incap_preempts_suppression_and_full_black_still_confirms_death(self):
        dim = FeedCapture.light_pixels.copy()
        dim[:648] = 0

        def detect_dark_incap(detector, pixels, threshold):
            if pixels is dim:
                return [dict(name=event, score=.984, xyxy=[1, 1, 5, 5])
                        for event in ('bleeding', 'incap')], 1
            return [], 1

        with patch.object(FeedCapture, 'dark_pixels', dim), patch.object(DynamicB, 'run', detect_dark_incap):
            engine = self.make()
            until(lambda: self.feedback()['event'] == 'suppression')
            suppression = self.begins_for('suppression')[0][1]
            FeedCapture.dark = True
            until(lambda: self.feedback()['event'] == 'incap')
            _, task, _, profile, _ = self.begins_for('incap')[0]
            self.assertEqual((profile['waveform'], profile['strength']), ('incap', 55))
            self.assertTrue(profile['_immediate'])
            events = [entry[:2] for entry in self.transport.log]
            self.assertLess(events.index(('cancel', suppression)), events.index(('begin', task)))
            until(lambda: engine.status()['suppression'].get('observation') == 'occluded')
            self.assertTrue(engine.status()['feedback_engine']['events']['bleeding']['observable'])
            self.assertFalse(self.begins_for('bleeding'))
            self.assertFalse(self.begins_for('death'))

        until(lambda: engine.rules.black_since is not None)
        self.assertFalse(self.begins_for('death'))
        until(lambda: self.feedback()['event'] == 'death')
        self.assertEqual(len(self.begins_for('incap')), 1)
        self.assertEqual(len(self.begins_for('death')), 1)

    def test_dark_bleeding_preempts_suppression_and_keeps_the_same_task(self):
        dim = FeedCapture.light_pixels.copy()
        dim[:648] = 0

        def detect_dark_bleeding(detector, pixels, threshold):
            detections = [dict(name='bleeding', score=.99, xyxy=[1, 1, 5, 5])] if pixels is dim else []
            return detections, 1.

        with patch.object(FeedCapture, 'dark_pixels', dim), patch.object(DynamicB, 'run', detect_dark_bleeding):
            engine = self.make()
            until(lambda: self.feedback()['event'] == 'suppression')
            suppression = self.begins_for('suppression')[0][1]
            FeedCapture.dark = True
            until(lambda: self.feedback()['event'] == 'bleeding')
            _, task, _, profile, _ = self.begins_for('bleeding')[0]
            self.assertEqual((profile['waveform'], profile['strength']), ('bleeding', 40))
            self.assertTrue(profile['_immediate'])
            self.assertIn(suppression, self.transport.cancels)
            until(lambda: self.transport.renews.count(task) >= 5)
            self.assertEqual([entry[1] for entry in self.begins_for('bleeding')], [task])
            self.assertEqual(engine.status()['suppression']['observation'], 'occluded')

    def test_expired_suppression_keeps_fresh_bleeding_then_stale_capture_stops_it(self):
        from squad_v2.feedback_engine import SUPPRESSION_FRESHNESS

        engine = self.make(start=False)
        with engine.lock:
            engine.capture = FeedCapture(self.cfg, engine.generation)
            engine.desired = engine.output_armed = engine.state['running'] = True
            engine._armed_transport_epoch = self.transport.epoch
            frame, _ = engine.capture.read()
            engine.feedback_engine.observe_b({'bleeding'}, frame.timestamp, frame.timestamp)
            engine._publish_suppression(engine.suppression_observer.run(frame.pixels), frame)
            task = engine._feedback_task
            self.assertEqual(engine.state['feedback']['event'], 'bleeding')
            stops = self.transport.stops
            time.sleep(SUPPRESSION_FRESHNESS + .05)

            now = time.monotonic()
            engine.feedback_engine.observe_b({'bleeding'}, now, now)
            self.assertTrue(engine._sync_feedback(now, renew=True))
            self.assertEqual(engine._feedback_task, task)
            self.assertIn(task, self.transport.renews)
            self.assertEqual(self.transport.stops, stops)

            FeedCapture.stale = True
            engine._sync_feedback(time.monotonic())
            self.assertEqual(self.transport.stops, stops + 1)
            self.assertIsNone(engine._feedback_task)

    def test_slow_cancel_does_not_submit_bleeding_after_input_expires(self):
        engine = self.make(start=False)
        with engine.lock:
            engine.capture = FeedCapture(self.cfg, engine.generation)
            engine.desired = engine.output_armed = engine.state['running'] = True
            engine._armed_transport_epoch = self.transport.epoch
            now = time.monotonic() + 1
            frame = Frame(FeedCapture.light_pixels, now - .02, engine.generation, engine.capture.source)
            observed = engine.feedback_engine

            def acknowledge_after_input_expires(task, generation):
                nonlocal now
                now += 1.4
                return RecordingTransport.continuous_cancel(self.transport, task, generation)

            with patch('squad_v2.engine.time.monotonic', side_effect=lambda: now), \
                    patch.object(engine.capture, 'read', return_value=(frame, '')), \
                    patch.object(self.transport, 'continuous_cancel', side_effect=acknowledge_after_input_expires):
                observed.observe_b(set(), now, frame.timestamp)
                engine._publish_suppression(engine.suppression_observer.run(frame.pixels), frame)
                self.assertEqual(engine.state['feedback']['event'], 'suppression')
                suppression = engine._feedback_task
                stops = self.transport.stops

                observed.observe_b({'bleeding'}, now, now - .01)
                self.assertEqual(engine._select_feedback(now)['event'], 'bleeding')
                engine._sync_feedback(now)

                self.assertIn(suppression, self.transport.cancels)
                self.assertFalse(observed.signals['bleeding'].fresh(now, observed.b_freshness))
                self.assertFalse(self.begins_for('bleeding'))
                self.assertEqual(self.transport.stops, stops + 1)
                self.assertFalse(engine.state['feedback']['active'])

    def test_slow_suppression_cancel_does_not_submit_expired_bleeding(self):
        self.cfg['overlay_key_guard']['enabled'] = True
        self.cfg['events']['bleeding'].update(asr_enabled=True, strength=25)
        self.cfg['events']['bleeding']['asr'] = dict(ASR_DEFAULTS, attack_seconds=0, release_seconds=3)
        engine = self.make(start=False)

        with engine.lock:
            engine.capture = FeedCapture(self.cfg, engine.generation)
            engine.desired = engine.output_armed = engine.state['running'] = True
            engine._armed_transport_epoch = self.transport.epoch
            now = time.monotonic() + 1
            frame = Frame(FeedCapture.light_pixels, now - .01, engine.generation, engine.capture.source)
            observed = engine.feedback_engine
            observed.observe_b({'bleeding'}, now - .6, now - .6)
            observed.observe_b(set(), now - .4, now - .4)
            observed.observe_b(set(), now - .2, now - .2)
            observed.observe_suppression('positive', now - .1, now - .1)

            def acknowledge_after_capture_expires(task, generation):
                nonlocal now
                now += 1.4
                return RecordingTransport.continuous_cancel(self.transport, task, generation)

            with patch('squad_v2.engine.time.monotonic', side_effect=lambda: now), \
                    patch.object(engine.capture, 'read', return_value=(frame, '')), \
                    patch.object(self.transport, 'continuous_cancel', side_effect=acknowledge_after_capture_expires):
                engine._sync_feedback(now)
                self.assertEqual(engine.state['feedback']['event'], 'suppression')
                suppression = engine._feedback_task
                stops = self.transport.stops

                engine._invalidate_suppression('invalid observer fixture', 'invalid')

                self.assertIn(suppression, self.transport.cancels)
                self.assertFalse(observed.signals['bleeding'].fresh(now, observed.b_freshness))
                self.assertFalse(self.begins_for('bleeding'))
                self.assertEqual(self.transport.stops, stops + 1)
                self.assertFalse(engine.state['feedback']['active'])

    def test_invalid_suppression_on_1440p_does_not_block_person_feedback(self):
        light = np.full((1440, 2560, 3), 80, np.uint8)
        with patch.object(FeedCapture, 'light_pixels', light):
            engine = self.make()
            until(lambda: self.feedback()['event'] == 'suppression')
            suppression = self.begins_for('suppression')[0][1]
            stops = self.transport.stops

            DynamicObserver.present_score = float('nan')
            until(lambda: engine.status()['suppression']['state'] == 'invalid'
                  and not self.feedback()['active'])
            self.assertIn(suppression, self.transport.cancels)

            DynamicB.classes = {'bleeding'}
            until(lambda: self.feedback()['event'] == 'bleeding')
            person = self.begins_for('bleeding')[0][1]
            until(lambda: self.transport.renews.count(person) >= 2)
            self.assertEqual(self.transport.stops, stops)
            self.assertNotIn(person, self.transport.cancels)
            self.assertEqual(len(self.begins_for('bleeding')), 1)

            FeedCapture.stale = True
            until(lambda: self.transport.stops > stops and not self.feedback()['active'])

    def test_slow_cancel_reselects_feedback_when_timed_event_expires(self):
        engine = self.make(start=False)
        with engine.lock:
            engine.capture = FeedCapture(self.cfg, engine.generation)
            engine.desired = engine.output_armed = engine.state['running'] = True
            engine._armed_transport_epoch = self.transport.epoch
            now = time.monotonic() + 1
            frame = Frame(FeedCapture.light_pixels, now - .01, engine.generation, engine.capture.source)
            engine.feedback_engine.observe_b(set(), frame.timestamp, frame.timestamp)

            def acknowledge_after_timed_event_expires(task, generation):
                nonlocal now
                now += .35
                return RecordingTransport.continuous_cancel(self.transport, task, generation)

            with patch('squad_v2.engine.time.monotonic', side_effect=lambda: now), \
                    patch.object(engine.capture, 'read', return_value=(frame, '')), \
                    patch.object(self.transport, 'continuous_cancel', side_effect=acknowledge_after_timed_event_expires):
                engine._publish_suppression(engine.suppression_observer.run(frame.pixels), frame)
                self.assertEqual(engine.state['feedback']['event'], 'suppression')
                suppression = engine._feedback_task
                stops = self.transport.stops

                profile = dict(self.cfg['events']['death'], duration=.25)
                self.assertTrue(engine.feedback_policy.offer_timed('death', profile, now))
                self.assertEqual(engine._select_feedback(now)['event'], 'death')
                engine._sync_feedback(now)

                self.assertIn(suppression, self.transport.cancels)
                self.assertTrue(engine._eligible_feedback(now))
                self.assertFalse(self.begins_for('death'))
                self.assertEqual(len(self.begins_for('suppression')), 2)
                self.assertEqual(engine.state['feedback']['event'], 'suppression')
                self.assertEqual(self.transport.stops, stops)

    def test_hud_overlay_holds_person_event_then_expires_without_an_end(self):
        DynamicB.classes = {'bleeding', 'incap'}
        engine = self.make()
        until(lambda: self.feedback()['event'] == 'incap')
        FeedCapture.overlay = 'scoreboard'
        DynamicB.classes = set()
        until(lambda: engine.status()['feedback_engine']['events']['incap']['holding'])
        self.assertEqual(self.feedback()['event'], 'incap')
        until(lambda: not self.feedback()['active'])
        state = engine.status()['feedback_engine']['events']
        for event in ('incap', 'bleeding'):
            self.assertTrue(state[event]['confirmed'])
            self.assertFalse(state[event]['observable'])

        FeedCapture.overlay = ''
        DynamicB.classes = {'bleeding'}
        until(lambda: self.feedback()['event'] == 'bleeding')

    def test_event_switches_and_cap_apply_in_advanced_and_simple(self):
        self.cfg.update(feedback_mode='advanced', global_strength_limit=50,
                        asr_custom_enabled=True,
                        suppression_asr=dict(ASR_DEFAULTS, attack_peak_pct=250, sustain_pct=40))
        self.cfg['events']['incap']['enabled'] = False
        DynamicB.classes = {'bleeding', 'incap'}
        engine = self.make()
        until(lambda: self.feedback()['event'] == 'bleeding')
        self.assertEqual(self.feedback()['strength'], 40)
        DynamicB.classes = set()
        until(lambda: self.asr()['phase'] == 'sustain' and self.feedback()['event'] == 'suppression')
        self.assertEqual(self.feedback()['strength'], 15)

        cfg = copy.deepcopy(self.cfg)
        cfg['feedback_mode'] = 'simple'
        cfg['asr_custom_enabled'] = False
        cfg['events']['incap']['enabled'] = True
        engine.configure(cfg)
        engine.start()
        until(lambda: self.feedback()['event'] == 'suppression')
        self.assertEqual(self.begins_for('suppression')[-1][3]['strength'], 37)
        self.assertFalse(self.asr()['effective'])
        DynamicB.classes = {'incap'}
        until(lambda: self.feedback()['event'] == 'incap')
        self.assertEqual(self.feedback()['strength'], 50)

    def test_personal_curve_starts_immediately_updates_one_task_and_disarms_with_guard(self):
        self.cfg['operation_mode'] = 'vehicle'
        self.cfg['overlay_key_guard']['enabled'] = True
        self.cfg['events']['bleeding'].update(asr_enabled=True,
                                              asr=dict(ASR_DEFAULTS, attack_seconds=.4, sustain_pct=75))
        DynamicB.classes = {'bleeding'}
        engine = self.make()
        until(lambda: self.feedback().get('strength') == 30)
        begins = self.begins_for('bleeding')
        self.assertEqual(len(begins), 1)
        _, task, _, profile, _ = begins[0]
        self.assertEqual(profile['strength'], 80)
        self.assertTrue(profile['_immediate'])
        self.assertIn(('update', task, engine.generation, 30), self.transport.log)
        self.assertTrue(engine.status()['feedback_engine']['event_asr']['bleeding']['effective'])

        cfg = copy.deepcopy(self.cfg)
        cfg['overlay_key_guard']['enabled'] = False
        engine.configure(cfg)
        self.assertFalse(self.feedback()['active'])
        state = engine.status()['feedback_engine']['event_asr']['bleeding']
        self.assertTrue(state['enabled'])
        self.assertFalse(state['effective'])
        engine.start()
        until(lambda: self.feedback()['event'] == 'bleeding')
        profile = self.begins_for('bleeding')[-1][3]
        self.assertEqual(profile['strength'], 40)
        self.assertFalse(profile['_immediate'])

    def test_vehicle_yields_by_bleeding_base_strength_and_ignores_personal_release(self):
        self.cfg['operation_mode'] = 'vehicle'
        self.cfg['vehicle']['feedback_enabled'] = True
        self.cfg['overlay_key_guard']['enabled'] = True
        for event in ('bleeding', 'incap'):
            self.cfg['events'][event]['asr_enabled'] = True
        engine = self.make(start=False)
        vehicle = dict(event='vehicle_low', component='hull', origin='continuous',
                       profile=dict(strength=60, waveform='bleeding'))
        with engine.lock, patch.object(engine.vehicle_tracker, 'select', return_value=vehicle):
            engine.state['vehicle']['timestamp'] = 10.
            engine.feedback_engine.observe_b({'bleeding'}, 10., 10.)
            self.assertEqual(engine.feedback_engine.select(10.)['profile']['strength'], 80)
            self.assertEqual(engine._select_feedback(10.)['event'], 'vehicle_low')

            engine.feedback_engine.observe_b({'bleeding', 'incap'}, 10.1, 10.1)
            self.assertEqual(engine._select_feedback(10.1)['event'], 'incap')
            for stamp in (10.2, 10.3):
                engine.feedback_engine.observe_b(set(), stamp, stamp)
            self.assertTrue(engine.feedback_engine.select(10.3)['releasing'])
            self.assertEqual(engine._select_feedback(10.3)['event'], 'vehicle_low')

    def test_inflight_result_cannot_restart_after_stop_or_source_change(self):
        DynamicObserver.gate = threading.Event()
        DynamicObserver.entered = threading.Event()
        engine = self.make()
        self.assertTrue(DynamicObserver.entered.wait(2))
        engine.stop()
        DynamicObserver.gate.set()
        until(lambda: engine.capture is None)
        self.assertEqual(self.transport.begins, [])
        self.assertIn(('emergency_stop',), self.transport.log)

        DynamicObserver.gate = DynamicObserver.entered = None
        engine.start()
        until(lambda: self.feedback()['active'])
        engine.configure(dict(self.cfg, capture_mode='monitor'))
        self.assertFalse(engine.desired)
        self.assertFalse(self.feedback()['active'])
        engine.start()
        until(lambda: self.feedback()['active'])
        self.assertEqual(engine.status()['source'], 'monitor')

    def test_stale_capture_and_disconnect_use_hard_stop(self):
        engine = self.make()
        until(lambda: self.feedback()['active'])
        stops = self.transport.stops
        FeedCapture.stale = True
        until(lambda: not self.feedback()['active'])
        self.assertGreater(self.transport.stops, stops)
        self.assertEqual(self.asr()['phase'], 'idle')

        FeedCapture.stale = False
        until(lambda: self.feedback()['active'])
        self.transport.ready = False
        self.transport.epoch += 1
        until(lambda: not engine.desired and not self.feedback()['active'])
        self.transport.ready = True
        self.assertFalse(engine.status()['feedback_armed'])

    def test_suppression_observer_error_keeps_existing_bleeding_task(self):
        DynamicB.classes = {'bleeding'}
        engine = self.make()
        until(lambda: self.feedback()['event'] == 'bleeding')
        task = self.begins_for('bleeding')[0][1]
        renewals = self.transport.renews.count(task)
        stops = self.transport.stops
        DynamicObserver.explode = True
        until(lambda: engine.status()['suppression']['state'] == 'error')
        before = DynamicB.calls
        until(lambda: DynamicB.calls >= before + 2)
        until(lambda: self.transport.renews.count(task) > renewals)
        self.assertEqual(self.transport.stops, stops)
        self.assertTrue(engine.status()['running'])
        self.assertEqual(self.feedback()['event'], 'bleeding')
        self.assertEqual([begin[1] for begin in self.begins_for('bleeding')], [task])

    def test_remote_vehicle_loss_preserves_the_gunners_local_bleeding_task(self):
        self.cfg.update(operation_mode='vehicle', vehicle_role='gunner', gunner_receive_only=False)
        DynamicB.classes = {'bleeding'}
        engine = self.make()
        until(lambda: self.feedback()['event'] == 'bleeding')
        task = self.begins_for('bleeding')[0][1]
        renewals = self.transport.renews.count(task)
        with engine.lock:
            engine.share_running = True
            engine._remote_session = ('previous-driver', 1, 'driver', 2)
            engine._remote_valid_until = time.monotonic() + 1
        until(lambda: engine._remote_session is None)
        until(lambda: self.transport.renews.count(task) > renewals)
        engine.stop_share()
        self.assertEqual(self.feedback()['event'], 'bleeding')
        self.assertNotIn(task, self.transport.cancels)
        self.assertEqual([entry[1] for entry in self.begins_for('bleeding')], [task])

    def test_dark_incap_keeps_feedback_and_restarts_death_timer_on_reappearance(self):
        self.cfg.update(suppression_enabled=False, suppression_feedback_enabled=False)
        self.cfg['events']['death']['duration'] = .25
        DynamicB.classes = {'incap'}
        FeedCapture.dark = True
        engine = self.make()
        until(lambda: self.feedback()['event'] == 'incap')
        task = self.begins_for('incap')[0][1]
        first = engine.status()['observations']['timestamp']
        until(lambda: engine.status()['observations']['timestamp'] >= first + 1.25)
        self.assertFalse(self.begins_for('death'))
        self.assertEqual(engine._feedback_task, task)
        self.assertIn(task, self.transport.renews)
        self.assertNotIn(task, self.transport.cancels)

        DynamicB.classes = set()
        until(lambda: engine.rules.black_since is not None)
        first_black = engine.rules.black_since
        until(lambda: (engine.rules.last_black_frame or 0) >= first_black + .3)
        DynamicB.classes = {'incap'}
        until(lambda: engine.rules.black_since is None)
        self.assertEqual(self.feedback()['event'], 'incap')
        self.assertFalse(self.begins_for('death'))

        DynamicB.classes = set()
        until(lambda: engine.rules.black_since is not None)
        final_black = engine.rules.black_since
        self.assertGreater(final_black, first_black)
        until(lambda: bool(self.begins_for('death')))
        self.assertGreaterEqual(engine.rules.last_black_frame - final_black, 1.)
        until(lambda: not self.feedback()['active'])
        self.assertEqual(len(self.begins_for('death')), 1)

    def test_legacy_death_requires_incapped_black_screen_and_stays_single_shot(self):
        self.cfg['suppression_feedback_enabled'] = False
        self.cfg['events']['death'].update(strength=70, waveform='official_tease2', duration=.25)
        self.cfg['global_strength_limit'] = 60
        DynamicB.classes = {'incap'}
        self.make()
        until(lambda: self.feedback()['event'] == 'incap')
        DynamicB.classes = set()
        FeedCapture.dark = True
        until(lambda: self.engine.rules.black_since is not None)
        self.assertFalse(self.begins_for('death'))
        until(lambda: self.feedback()['event'] == 'death')
        profile = self.begins_for('death')[0][3]
        self.assertEqual((profile['strength'], profile['waveform'], profile['duration']), (60, 'official_tease2', .25))
        until(lambda: not self.feedback()['active'])
        self.assertEqual(len(self.begins_for('death')), 1)

    def test_death_survives_slow_b_with_fresh_capture_but_stops_on_capture_loss(self):
        self.cfg.update(frame_interval=.5, suppression_enabled=False, suppression_feedback_enabled=False)
        self.cfg['events']['death']['duration'] = 3.
        DynamicB.classes = {'incap'}
        infer = DynamicB.run

        def slow_inference(detector, *args):
            detections = infer(detector, *args)
            time.sleep(.64)
            return detections

        with patch.object(DynamicB, 'run', slow_inference):
            engine = self.make()
            until(lambda: bool(self.begins_for('incap')))
            FeedCapture.dark = True
            DynamicB.classes = set()
            until(lambda: bool(self.begins_for('death')), timeout=5)
            first = self.begins_for('death')[0][1]
            self.assertEqual(self.transport.stops, 0)
            until(lambda: self.transport.renews.count(first) >= 4)
            self.assertEqual(self.feedback()['event'], 'death')
            self.assertEqual(len(self.begins_for('death')), 1)
            FeedCapture.stale = True
            until(lambda: not self.feedback()['active'])
            self.assertGreater(self.transport.stops, 0)
            self.assertIsNone(engine.rules.black_since)
            self.assertEqual(len(self.begins_for('death')), 1)

    def test_death_cancel_wait_with_lost_capture_does_not_consume_event(self):
        engine = self.make(start=False)
        with engine.lock:
            engine.capture = FeedCapture(self.cfg, engine.generation)
            engine.desired = engine.output_armed = engine.state['running'] = True
            engine._armed_transport_epoch = self.transport.epoch
            frame, _ = engine.capture.read()
            now = time.monotonic()
            engine.feedback_engine.observe_b({'bleeding'}, now, frame.timestamp)
            engine._publish_suppression(engine.suppression_observer.run(frame.pixels), frame)
            self.assertEqual(engine.state['feedback']['event'], 'bleeding')
            engine._death_seen = True

            def cancel_and_lose_capture(task, generation):
                FeedCapture.stale = True
                return RecordingTransport.continuous_cancel(self.transport, task, generation)

            with patch.object(self.transport, 'continuous_cancel', side_effect=cancel_and_lose_capture):
                self.assertFalse(engine._submit_event('death', now))
            self.assertFalse(engine.rules.death_sent)
            self.assertFalse(self.begins_for('death'))
            self.assertNotIn('death', engine.feedback_policy.timed)

    def test_capture_loss_breaks_black_interval_even_after_b_expired(self):
        self.cfg['suppression_feedback_enabled'] = False
        engine = self.make(start=False)
        with engine.lock:
            engine.capture = FeedCapture(self.cfg, engine.generation)
            engine.desired = engine.output_armed = engine.state['running'] = True
            engine._armed_transport_epoch = self.transport.epoch
            now = time.monotonic()
            engine.rules.observe({'incap'}, .5, now - 1.7)
            engine.rules.observe(set(), .916, now - .6)
            engine._input_safe = True
            engine._sync_feedback(now)
            self.assertTrue(engine._input_safe)
            self.assertEqual(self.transport.stops, 0)
            self.assertIsNotNone(engine.rules.black_since)

            FeedCapture.stale = True
            interrupted_at = time.monotonic()
            engine._sync_feedback(time.monotonic())
            self.assertIsNone(engine.rules.black_since)
            self.assertGreaterEqual(engine._death_frame_floor, interrupted_at)
            self.assertEqual(self.transport.stops, 1)

    def test_legacy_death_challenge_takes_priority(self):
        self.cfg['death_mode'] = 'challenge'
        engine = self.make()
        until(lambda: self.feedback()['active'])
        old = self.begins_for('suppression')[-1][1]
        with engine.lock:
            self.assertTrue(engine._submit_event('death', time.monotonic()))
        until(lambda: engine._challenge_task is not None)
        self.assertIn(old, self.transport.cancels)
        task = engine._challenge_task
        until(lambda: task in self.transport.renews)
        self.assertEqual(engine._challenge_task, task)
        self.assertFalse(self.feedback()['active'])

    def test_legacy_host_accepts_observer_only(self):
        self.transport.supports_continuous = False
        with self.assertRaises(ValueError):
            Engine(self.cfg, self.transport)
        self.cfg['suppression_feedback_enabled'] = False
        engine = self.make()
        until(lambda: engine.status()['suppression']['state'] == 'present')
        self.assertFalse(self.transport.begins)
        cfg = copy.deepcopy(self.cfg)
        cfg['suppression_feedback_enabled'] = True
        with self.assertRaises(ValueError):
            engine.configure(cfg)

    def test_feedback_submission_failure_pauses_without_automatic_retry(self):
        for failing_event, fail_update in [('suppression', False), ('incap', False), ('suppression', True)]:
            with self.subTest(failing_event=failing_event, fail_update=fail_update):
                if self.engine:
                    self.engine.close()
                self.transport = RecordingTransport()
                attempts = []
                begin = self.transport.continuous_begin

                def begin_or_error(task, generation, profile, channel):
                    if profile['_event'] == failing_event and not fail_update:
                        attempts.append(task)
                        return False
                    return begin(task, generation, profile, channel)

                def fail_strength(task, generation, strength):
                    attempts.append(task)
                    raise RuntimeError('transport fixture failure')

                self.transport.continuous_begin = begin_or_error
                if fail_update:
                    self.transport.continuous_update = fail_strength
                self.cfg['asr_custom_enabled'] = fail_update
                DynamicB.classes = {'incap'} if failing_event == 'incap' else set()
                engine = self.make()
                until(lambda: attempts and not engine.desired)
                self.assertFalse(self.feedback()['active'])
                self.assertEqual(len(attempts), 1)
                self.assertGreater(self.transport.stops, 0)


if __name__ == '__main__':
    unittest.main()
