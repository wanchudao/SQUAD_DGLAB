"""Exercise the Qt stop paths through a real loopback relay and simulated APP."""
import copy
import json
import threading
import time
import unittest
from unittest.mock import patch

from squad_v2.config import DEFAULTS
from squad_v2.engine import Engine
from squad_v2.qt_bridge import Bridge, LiveImageProvider
from squad_v2.transport import Standalone
from tests_v2.test_observer import B
from tests_v2 import test_protocol as protocol
from tests_v2.test_qt_bridge import Preferences, until
from tests_v2.test_vehicle_integration_review import Capture, Detector
from tests_v2.test_vehicle_roles_rc5 import Share


class QtStopTransportTests(unittest.TestCase):
    pair = protocol.ProtocolTest.pair
    messages_for = protocol.ProtocolTest.messages_for

    def test_shared_vehicle_cancel_fences_and_wakes_an_unacknowledged_begin(self):
        transport = Standalone(DEFAULTS)
        transport.ready = True
        sent = []
        began = threading.Event()

        class Socket:
            def send(self, message):
                control = json.loads(message)
                sent.append(control)
                if control['type'] == 'continuous_begin':
                    began.set()

        transport.ws = Socket()
        task = '1' * 32
        result = []
        profile = {'strength': 10, 'waveform': 'bleeding', '_event': 'vehicle_low',
                   '_shared_vehicle_guard': lambda: True}
        begin = threading.Thread(target=lambda:result.append(transport.continuous_begin(task, 1, profile, 'A')))
        begin.start()
        self.assertTrue(began.wait(.6))
        transport.cancel_shared_vehicle(lambda: False)
        self.assertEqual(len(sent), 1)
        transport.cancel_shared_vehicle()
        begin.join(.4)
        self.assertFalse(begin.is_alive())
        self.assertEqual(result, [False])
        self.assertEqual([(m['type'], m['task_id']) for m in sent],
                         [('continuous_begin', task), ('continuous_cancel', task)])
        self.assertGreater(sent[-1]['control_epoch'], sent[0]['control_epoch'])
        self.assertIsNone(transport.current_request)
        self.assertFalse(transport.continuous_renew(task, 1, shared=True))
        self.assertFalse(transport.continuous_update(task, 1, 10, shared=True))
        self.assertEqual(len(sent), 2)

    def test_stop_pause_and_exit_zero_output_before_a_busy_command_finishes(self):
        for action in ('stop', 'pause', 'shutdown'):
            with self.subTest(action=action):
                self.check_stop_while_busy(action)

    def check_stop_while_busy(self, action):
        self.cfg = dict(copy.deepcopy(DEFAULTS), relay_port=protocol.free_port(), channel='both')
        self.client = Standalone(self.cfg)
        self.client.start()
        try:
            phone = self.pair()
            try:
                with patch('squad_v2.inference.Detector', B):
                    self.exercise_bridge(action, phone)
            finally:
                phone.close()
        finally:
            self.client.close()

    def test_vehicle_share_stops_output_before_queued_command_runs(self):
        for pure in (True, False):
            with self.subTest(pure=pure):
                self.check_share_stop_while_busy(pure)

    def check_share_stop_while_busy(self, pure):
        self.cfg = dict(copy.deepcopy(DEFAULTS), relay_port=protocol.free_port(),
                        operation_mode='vehicle', vehicle_role='gunner', gunner_receive_only=pure)
        self.cfg['vehicle']['feedback_enabled'] = True
        self.cfg['vehicle_share']['enabled'] = True
        self.client = Standalone(self.cfg)
        self.client.start()
        try:
            phone = self.pair()
            try:
                with patch('squad_v2.engine.SharedVehicleService', Share), \
                     patch('squad_v2.capture.Capture', Capture), patch('squad_v2.inference.Detector', Detector):
                    self.exercise_share_stop(phone)
            finally:
                phone.close()
        finally:
            self.client.close()

    def exercise_share_stop(self, phone):
        engine = Engine(self.cfg, self.client)
        bridge = Bridge(self.cfg, LiveImageProvider(), Preferences(), offline=True,
                        services=dict(engine=engine, transport=self.client))
        entered = threading.Event()
        release = threading.Event()

        def busy_command():
            entered.set()
            if not release.wait(5):
                raise TimeoutError('blocked command was never released')
            return []

        try:
            until(lambda: not bridge.busy and engine.status()['model_ready'])
            engine.start_share()
            engine.share.connected = engine.share.feed = True
            engine.start()
            until(lambda:engine.status()['feedback'].get('event') == 'vehicle_low', timeout=5)
            primed = [msg.get('message') for msg in self.messages_for(phone, .35)]
            self.assertIn('strength-1+2+10', primed)
            self.assertTrue(bridge._enqueue('refresh_devices', busy_command))
            self.assertTrue(entered.wait(2))
            bridge.action('share_stop')
            observed = [msg.get('message') for msg in self.messages_for(phone, .27)]
            self.assertIn('clear-1', observed)
            self.assertIn('strength-1+2+0', observed)
            self.assertNotIn('clear-2', observed)
            self.assertTrue(engine.share_running)
            self.assertTrue(bridge.busy)
            self.assertFalse(engine.status()['vehicle']['hud_valid'])
            after = [msg.get('message') for msg in self.messages_for(phone, .45)]
            self.assertNotIn('strength-1+2+10', after)
            if not self.cfg['gunner_receive_only']:
                Detector.classes = {'bleeding'}
                until(lambda:engine.status()['feedback'].get('event') == 'bleeding')
                self.assertTrue(engine.share_running)
        finally:
            Detector.classes = set()
            release.set()
            bridge.close_blocking()

    def exercise_bridge(self, action, phone):
        engine = Engine(self.cfg, self.client)
        bridge = Bridge(self.cfg, LiveImageProvider(), Preferences(), offline=True,
                        services=dict(engine=engine, transport=self.client))
        entered = threading.Event()
        release = threading.Event()

        def busy_command():
            entered.set()
            if not release.wait(5):
                raise TimeoutError('blocked command was never released')
            return []

        try:
            until(lambda: not bridge.busy and engine.status()['model_ready'])
            self.assertTrue(self.client.arm_output())
            profile = dict(strength=12, duration=5.)
            self.assertTrue(self.client.submit('bleeding', profile, 'both'))
            primed = [m.get('message') for m in self.messages_for(phone, .32)]
            for channel in (1, 2):
                self.assertIn(f'strength-{channel}+2+12', primed)
            until(lambda: bridge.view['channelA'] == bridge.view['channelB'] == '12')

            self.assertTrue(bridge._enqueue('refresh_devices', busy_command))
            self.assertTrue(entered.wait(2))
            started = time.monotonic()
            if action == 'shutdown':
                bridge.shutdown()
            else:
                bridge.action(action)

            cleared = {}
            while len(cleared) < 4 and time.monotonic() < started + .65:
                for message in self.messages_for(phone, .03):
                    value = message.get('message')
                    if value in ('clear-1', 'clear-2', 'strength-1+2+0', 'strength-2+2+0'):
                        cleared[value] = round((time.monotonic() - started) * 1000, 1)
            print(f'{action} while busy, loopback APP receive ms: {cleared}')
            self.assertEqual(set(cleared), {'clear-1', 'clear-2', 'strength-1+2+0', 'strength-2+2+0'})
            self.assertFalse(release.is_set())
            self.assertTrue(bridge.busy)
            self.assertFalse(self.client.submit('bleeding', profile, 'both'))
            with self.assertRaisesRegex(RuntimeError, '正在停止反馈'):
                engine.start()
            if action != 'shutdown':
                release.set()
                until(lambda: not bridge.busy and bridge.view['channelA'] == bridge.view['channelB'] == '0')
        finally:
            release.set()
            bridge.close_blocking()
