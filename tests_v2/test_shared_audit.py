"""Independent offline regression probes; fixtures never use game or device I/O."""
import copy
import json
import pathlib
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from squad_v2.config import DEFAULTS, load
from squad_v2.engine import Engine
from squad_v2.vehicle_share import SharedVehicleService
from tests_v2.test_engine import until
from tests_v2.test_thunder_feedback import RecordingTransport
from tests_v2.test_vehicle_integration_review import Capture, Detector, Reader
from tests_v2.test_vehicle_roles_rc5 import Share


class FatalCapture(Capture):
    fatal = False
    validations = 0

    def valid_target(self):
        type(self).validations += 1
        return ('fixture identity changed', True) if type(self).fatal else ('', False)


class ConnectionShare(Share):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.connection_epoch = 1
        self.session_id = 'fixture-driver-session'

    def poll(self, now):
        packet = super().poll(now)
        if packet:
            packet.update(session_id=self.session_id, connection_epoch=self.connection_epoch)
        return packet


class SharedAudit(unittest.TestCase):
    def setUp(self):
        Reader.ratio = .7
        Reader.valid = True
        Reader.calls = 0
        Reader.gate = Reader.entered = None
        Detector.classes = set()
        FatalCapture.fatal = False
        FatalCapture.validations = 0

    def test_share_restart_waits_for_previous_worker_to_exit(self):
        cfg = copy.deepcopy(DEFAULTS)
        cfg.update(operation_mode='vehicle', vehicle_role='driver')
        cfg['vehicle_share']['enabled'] = True
        service = SharedVehicleService(cfg)
        # stop() is bounded to four seconds; a websocket can still be inside
        # its close timeout after that join. Its finally still owns this object.
        previous_worker = Mock()
        previous_worker.is_alive.return_value = True
        service._thread = previous_worker
        with patch('squad_v2.vehicle_share.threading.Thread') as new_worker:
            try:
                service.start()
            except RuntimeError:
                pass  # Refusing restart until prior exit is also acceptable.
            new_worker.assert_not_called()

    def test_v6_vehicle_profile_keeps_local_vehicle_reader(self):
        old = copy.deepcopy(DEFAULTS)
        old.update(schema_version=6, operation_mode='vehicle', preview=False)
        old['vehicle']['feedback_enabled'] = True
        for key in ('vehicle_role', 'driver_local_personal', 'vehicle_local_enabled', 'vehicle_share'):
            old.pop(key)
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / 'settings.json'
            p.write_text(json.dumps(old), encoding='utf-8')
            cfg = load(p)
        with patch('squad_v2.engine.SharedVehicleService', ConnectionShare), patch('squad_v2.capture.Capture', Capture), patch('squad_v2.inference.Detector', Detector), patch('squad_v2.vehicle_reader.VehicleReader', Reader):
            engine = Engine(cfg, RecordingTransport())
            try:
                until(lambda: engine.status()['model_ready'])
                engine.start()
                until(lambda: engine.status()['running'])
                time.sleep(.45)
                self.assertGreater(Reader.calls, 0, 'Migrated vehicle mode must still read its local vehicle HUD')
            finally:
                engine.close()

    def test_driver_fatal_source_invalidates_share_and_retires_capture(self):
        cfg = copy.deepcopy(DEFAULTS)
        cfg.update(operation_mode='vehicle', vehicle_role='driver', preview=False)
        cfg['vehicle_share']['enabled'] = True
        cfg['vehicle']['frame_interval'] = .2
        with patch('squad_v2.engine.SharedVehicleService', Share), patch('squad_v2.capture.Capture', FatalCapture), patch('squad_v2.inference.Detector', Detector), patch('squad_v2.vehicle_reader.VehicleReader', Reader):
            engine = Engine(cfg, RecordingTransport())
            try:
                engine.start_share()
                until(lambda: engine.status()['vehicle']['hud_valid'])
                previous_capture = engine.capture
                sent_before = len(engine.share.sent)
                FatalCapture.fatal = True
                until(lambda: 'fixture identity changed' in engine.status()['status'])
                time.sleep(.05)
                invalid = [x for x in engine.share.sent[sent_before:] if x[0].get('hud_valid') is not True]
                self.assertTrue(invalid, 'Fatal source must immediately publish invalid data instead of retaining old shared HUD')
                self.assertTrue(previous_capture.closed, 'Fatal source must retire capture rather than spin on the same fatal object')
            finally:
                FatalCapture.fatal = False
                engine.close()

    def test_reconnect_same_source_generation_does_not_replay_old_damage(self):
        cfg = copy.deepcopy(DEFAULTS)
        cfg.update(operation_mode='vehicle', vehicle_role='gunner', preview=False, frame_interval=.1)
        cfg['vehicle_share']['enabled'] = True
        cfg['vehicle']['feedback_enabled'] = True
        transport = RecordingTransport()
        with patch('squad_v2.engine.SharedVehicleService', ConnectionShare), patch('squad_v2.capture.Capture', Capture), patch('squad_v2.inference.Detector', Detector), patch('squad_v2.vehicle_reader.VehicleReader', Reader):
            engine = Engine(cfg, transport)
            try:
                until(lambda: engine.status()['model_ready'])
                engine.start_share()
                engine.share.connected = engine.share.feed = True
                engine.share.ratio = .8
                engine.start()
                until(lambda: engine.status()['vehicle']['components']['hull']['baseline_ready'])
                # The network thread can disconnect/reconnect while Engine's
                # output lock is busy awaiting a transport operation. Real
                # client retries take .5 seconds; this simulates one such gap.
                with engine.lock:
                    engine.share.connected = False
                    time.sleep(.6)
                    engine.share.ratio = .5
                    engine.share.connection_epoch += 1
                    engine.share.connected = True
                time.sleep(1.15)
                events = [x[3].get('_event') for x in transport.log if x[0] == 'begin']
                self.assertNotIn('vehicle_damage', events, 'A reconnect must baseline current damage even when polling missed its disconnected interval')
            finally:
                engine.close()


if __name__ == '__main__':
    unittest.main()
