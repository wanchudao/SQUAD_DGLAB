"""Feedback relay checks using local simulated sockets."""
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from squad_v2.config import DEFAULTS
from squad_v2.transport import Standalone
from squad_v2.waveforms import import_waveforms, pulse_for, save_waveform
from tests_v2 import test_protocol as protocol


class FeedbackRelayTests(unittest.TestCase):
    setUpClass = classmethod(protocol.ProtocolTest.setUpClass.__func__)
    tearDownClass = classmethod(protocol.ProtocolTest.tearDownClass.__func__)
    pair = protocol.ProtocolTest.pair
    messages_for = protocol.ProtocolTest.messages_for

    def wait_for(self, predicate):
        end = time.monotonic() + 1
        while not predicate() and time.monotonic() < end:
            time.sleep(.01)
        self.assertTrue(predicate())

    def report_caps(self, phone, a, b):
        phone.send(json.dumps(dict(type='msg', clientId=self.client.client_id,
                                   targetId=phone.fixture_phone_id, message=f'strength-0+0+{a}+{b}')))

    def test_peak_and_live_updates_preserve_waveform_phase(self):
        phone = self.pair()
        task, generation = uuid.uuid4().hex, 4
        profile = dict(strength=80, waveform='official_tease2', _event='suppression')
        try:
            self.report_caps(phone, 60, 70)
            self.wait_for(lambda: self.client.caps == {'A': 60, 'B': 70})
            self.assertTrue(self.client.continuous_begin(task, generation, profile, 'both'))
            # Update immediately. The onset strength must still have reached the APP.
            self.assertTrue(self.client.continuous_update(task, generation, 50))
            self.assertFalse(self.client.continuous_update(task, generation + 1, 90))
            self.assertFalse(self.client.continuous_update(task, generation, 201))
            self.assertFalse(self.client.continuous_update(task, generation, True))
            messages = [m.get('message') for m in self.messages_for(phone, .2)]
            for channel, wire, cap in (('A', 1, 60), ('B', 2, 70)):
                self.assertEqual(messages.count(f'clear-{wire}'), 1)
                self.assertLess(messages.index(f'strength-{wire}+2+{cap}'),
                                messages.index(f'strength-{wire}+2+50'))
                self.assertEqual(sum(str(m).startswith(f'pulse-{channel}:') for m in messages), 1)
            self.assertEqual(self.client.ui_status()['request']['strength'], 50)
            self.assertTrue(self.client.continuous_update(task, generation, 0))
            release = [m.get('message') for m in self.messages_for(phone, .15)]
            self.assertIn('strength-1+2+0', release)
            self.assertIn('strength-2+2+0', release)
            self.assertFalse(any(str(m).startswith(('clear-', 'pulse-')) for m in release))
            self.assertTrue(self.client.continuous_cancel(task, generation))
            self.assertFalse(self.client.continuous_update(task, generation, 30))
        finally:
            self.client.stop()
            phone.close()
            self.wait_for(lambda: not self.client.paired)

    def test_invalid_caps_stop_output_and_invalidate_previous_device_scope(self):
        phone = self.pair()
        task, generation = uuid.uuid4().hex, 5
        profile = dict(strength=60, waveform='official_tease2', _event='suppression')
        try:
            self.assertTrue(self.client.calibrated)
            scope = self.client._output_scope()
            self.assertTrue(self.client.continuous_begin(task, generation, profile, 'A'))
            self.messages_for(phone, .1)
            self.report_caps(phone, 999, 100)
            self.wait_for(lambda: not self.client.calibrated)
            self.assertFalse(self.client.continuous_update(task, generation, 30))
            cleared = [m.get('message') for m in self.messages_for(phone, .12)]
            self.assertIn('clear-1', cleared)
            self.assertIn('strength-1+2+0', cleared)
            self.report_caps(phone, 100, 100)
            self.wait_for(lambda: self.client.calibrated)
            self.assertNotEqual(self.client._output_scope(), scope)
            self.assertFalse(self.client.continuous_update(task, generation, 30))
            self.assertFalse(self.client.request({'type': 'status'}, output_scope=scope))
        finally:
            self.client.stop()
            phone.close()
            self.wait_for(lambda: not self.client.paired)

    def test_emergency_clear_requires_explicit_rearm(self):
        phone = self.pair()
        task, generation = uuid.uuid4().hex, 6
        profile = dict(strength=60, waveform='official_tease2', _event='suppression')
        try:
            self.assertTrue(self.client.arm_output())
            self.assertTrue(self.client.continuous_begin(task, generation, profile, 'A'))
            self.messages_for(phone, .1)
            self.assertTrue(self.client.emergency_stop())
            next_task = uuid.uuid4().hex
            self.assertFalse(self.client.continuous_begin(next_task, generation, profile, 'A'))
            self.assertFalse(self.client.continuous_update(task, generation, 30))
            self.assertIsNone(self.client.ui_status()['request'])
            cleared = [m.get('message') for m in self.messages_for(phone, .15)]
            self.assertIn('strength-1+2+0', cleared)
            self.assertFalse(any(str(m).startswith('pulse-') for m in cleared))
            self.assertTrue(self.client.arm_output())
            self.assertTrue(self.client.continuous_begin(next_task, generation, profile, 'A'))
        finally:
            self.client.stop()
            phone.close()
            self.wait_for(lambda: not self.client.paired)

    def test_channel_receipts_follow_scoped_cancel_and_global_stop(self):
        phone = self.pair()
        task_a, task_b, replacement = (uuid.uuid4().hex for _ in range(3))
        profile = dict(strength=40, waveform='official_tease2', _event='suppression')

        def receipt(channel):
            return self.client.ui_status()['applied'].get(channel, {})

        try:
            self.assertTrue(self.client.continuous_begin(task_a, 1, profile, 'A'))
            self.assertTrue(self.client.continuous_begin(task_b, 1, dict(profile, strength=65), 'B'))
            self.wait_for(lambda: receipt('B').get('value') == 65)
            original_b = receipt('B')
            self.assertEqual(receipt('A').get('value'), 40)

            self.assertTrue(self.client.continuous_cancel(task_a, 1))
            self.wait_for(lambda: receipt('A').get('cleared') is True)
            self.assertEqual(receipt('A')['value'], 0)
            self.assertEqual(receipt('B'), original_b)

            self.assertTrue(self.client.continuous_begin(replacement, 1, profile, 'A'))
            self.wait_for(lambda: receipt('A').get('value') == 40)
            self.assertTrue(self.client.continuous_cancel(task_a, 1))
            self.assertFalse(receipt('A')['cleared'])
            self.assertEqual(receipt('A')['value'], 40)

            self.assertTrue(self.client.stop())
            self.wait_for(lambda: all(receipt(channel).get('cleared') is True for channel in ('A', 'B')))
            for channel in ('A', 'B'):
                self.assertEqual(receipt(channel)['value'], 0)
                self.assertEqual(receipt(channel)['control_epoch'], self.client.control_epoch)
            self.assertIsNone(self.client.ui_status()['request'])
        finally:
            self.client.stop()
            phone.close()
            self.wait_for(lambda: not self.client.paired)

    def test_channel_receipts_follow_lease_expiry_and_timed_end(self):
        phone = self.pair()
        profile = dict(strength=40, duration=.25, waveform='official_tease2', _event='suppression')

        def receipt(channel):
            return self.client.ui_status()['applied'].get(channel, {})

        try:
            self.assertTrue(self.client.continuous_begin(uuid.uuid4().hex, 1, profile, 'A'))
            self.assertTrue(self.client.submit('bleeding', profile, 'B'))
            for channel in ('A', 'B'):
                self.wait_for(lambda: receipt(channel).get('value') == 40)
            for channel in ('A', 'B'):
                self.wait_for(lambda: receipt(channel).get('cleared') is True)
                self.assertEqual(receipt(channel)['value'], 0)
            actual = [message.get('message') for message in self.messages_for(phone, .08)]
            for index in (1, 2):
                prefix = f'strength-{index}+2+'
                strengths = [message for message in actual if isinstance(message, str) and message.startswith(prefix)]
                self.assertEqual(strengths, [f'{prefix}0', f'{prefix}40', f'{prefix}0'])
        finally:
            self.client.stop()
            phone.close()
            self.wait_for(lambda: not self.client.paired)


class EmergencySubmissionTests(unittest.TestCase):
    def test_emergency_wakes_inflight_update_without_a_relay_ack(self):
        sent = []
        updating = threading.Event()

        class SilentRelay:
            def send(self, raw):
                message = json.loads(raw)
                sent.append(message)
                if message['type'] == 'continuous_update':
                    updating.set()

        client = Standalone(copy.deepcopy(DEFAULTS))
        client.ws = SilentRelay()
        client.ready = True
        client.caps = {'A': 100, 'B': 100}
        task = uuid.uuid4().hex
        result = []
        worker = threading.Thread(target=lambda: result.append(client.continuous_update(task, 1, 30)))
        worker.start()
        try:
            self.assertTrue(updating.wait(1))
            self.assertTrue(client.emergency_stop())
            worker.join(.2)
            self.assertEqual(result, [False])
            self.assertEqual([packet['type'] for packet in sent], ['continuous_update', 'stop'])
            self.assertGreater(sent[1]['control_epoch'], sent[0]['control_epoch'])
            self.assertFalse(client.continuous_update(task, 1, 50))
        finally:
            worker.join(1)


class WaveformFeedbackTests(unittest.TestCase):
    setUpClass = classmethod(protocol.ProtocolTest.setUpClass.__func__)
    tearDownClass = classmethod(protocol.ProtocolTest.tearDownClass.__func__)
    pair = protocol.ProtocolTest.pair
    messages_for = protocol.ProtocolTest.messages_for
    wait_for = FeedbackRelayTests.wait_for

    def exercise_waveform(self, waveform, expected_packets):
        from squad_v2.engine import Engine
        from tests_v2.test_engine import until
        from tests_v2.test_observer import B, Capture, Observer

        class PositiveThenNegative(Observer):
            positive = True

            def run(self, frame):
                result = super().run(frame)
                if not self.positive:
                    result.update(state='absent', raw_state='absent', score=.2)
                return result

        class FreshCapture(Capture):
            size = (1080, 1920)
            stale = False
            fixed = False
            instances = []

        cfg = copy.deepcopy(DEFAULTS)
        cfg.update(suppression_enabled=True, suppression_feedback_enabled=True,
                   asr_custom_enabled=True, suppression_waveform=waveform,
                   frame_interval=.2, preview=False)
        phone = self.pair()
        engine = None
        try:
            with (
                patch('squad_v2.capture.Capture', FreshCapture),
                patch('squad_v2.inference.Detector', B),
                patch('squad_v2.engine.open_observer', PositiveThenNegative),
            ):
                engine = Engine(cfg, self.client)
                until(lambda: engine.status()['model_ready'])
                self.assertFalse(any(str(m.get('message')).startswith('pulse-')
                                     for m in self.messages_for(phone, .08)))
                engine.start()
                until(lambda: engine.status()['feedback']['active'])
                attack = [m.get('message') for m in self.messages_for(phone, 1.3)]
                self.assertIn('strength-1+2+60', attack)
                self.assertIn('strength-1+2+30', attack)
                self.assertEqual(attack.count('clear-1'), 1)
                packets = [json.loads(m.split(':', 1)[1]) for m in attack
                           if isinstance(m, str) and m.startswith('pulse-A:')]
                self.assertEqual(packets[:len(expected_packets)], expected_packets)
                self.assertEqual(engine.status()['feedback']['waveform'], waveform)
                PositiveThenNegative.positive = False
                released = [m.get('message') for m in self.messages_for(phone, .95)]
                strengths = [int(m.rsplit('+', 1)[1]) for m in released
                             if isinstance(m, str) and m.startswith('strength-1+2+')]
                self.assertTrue(any(0 < value < 30 for value in strengths))
                self.assertIn(0, strengths)
        finally:
            if engine is not None:
                engine.close()
            self.client.stop()
            phone.close()
            self.wait_for(lambda: not self.client.paired)

    def test_editor_waveform_combines_with_asr(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'SQUAD_DATA_DIR': directory}):
            rows = [dict(frequency=[20, 30, 40, 50], amplitude=[0, 11, 22, 33])] * 20
            key = save_waveform('', '测试编辑波形', rows)
            self.exercise_waveform(key, [['141E2832000B1621'] * 10] * 2)

    def test_app_import_waveform_keeps_chunk_offset_across_asr_updates(self):
        from squad_v2.waveform_import import DURATION_TICKS

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'SQUAD_DATA_DIR': directory}):
            source = Path(directory) / 'pulse-测试导入.pulse'
            duration = DURATION_TICKS.index(150)
            source.write_text(f'Dungeonlab+pulse:0,1,0=8,8,{duration},1,1/20-1,25-1,40-1', encoding='utf-8')
            key, = import_waveforms(source)
            pulse = pulse_for('suppression', {'waveform': key})
            self.assertEqual(len(pulse), 150)
            self.assertNotEqual(pulse[:10], pulse[10:20])
            self.exercise_waveform(key, [pulse[:10], pulse[10:20]])
