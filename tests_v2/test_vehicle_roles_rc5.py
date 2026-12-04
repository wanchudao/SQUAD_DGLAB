import copy
import time
import unittest
from unittest.mock import patch
from squad_v2.config import DEFAULTS
from squad_v2.engine import Engine
from tests_v2.test_engine import until
from tests_v2.test_vehicle_integration_review import Capture, Detector, Reader
from tests_v2.test_thunder_feedback import RecordingTransport

class Share:
    def __init__(self,cfg): self.running=False;self.connected=False;self.sent=[];self.feed=False;self.last=0;self.ratio=.2;self.invalid=False
    def start(self): self.running=True
    def stop(self): self.running=False;self.connected=False
    close=stop
    def publish(self,*args): self.sent.append(args)
    def reset_vehicle(self): pass
    def status(self): return {'running':self.running,'connected':self.connected}
    def pairing_info(self): return {'pair_code':'secret'}
    def poll(self,now):
        if self.connected and self.invalid:
            self.invalid=False
            return {'valid':False}
        if not self.connected or not self.feed or now-self.last<.2:return None
        self.last=now
        result={'hud_valid':True,'components':{'hull':{'present':True,'readable':True,'ratio':self.ratio,'feedback_eligible':True}}}
        return dict(result=result,source='driver',generation=1,timestamp=now,valid_until=now+1,
                    session_id='fixture-session',connection_epoch=1)

class Roles(unittest.TestCase):
    def setUp(self):
        Reader.ratio=.2;Reader.valid=True;Reader.calls=0;Reader.gate=None;Reader.entered=None
        Detector.classes=set();Capture.black=False
    def test_role_change_releases_unused_models(self):
        cfg=copy.deepcopy(DEFAULTS);cfg.update(vehicle_local_enabled=True,preview=False)
        transport=RecordingTransport()
        with patch('squad_v2.engine.SharedVehicleService',Share),patch('squad_v2.inference.Detector',Detector),patch('squad_v2.vehicle_reader.VehicleReader',Reader):
            engine=Engine(cfg,transport)
            try:
                until(lambda:engine.detector is not None and engine.vehicle_reader is not None)
                driver=copy.deepcopy(cfg);driver.update(operation_mode='vehicle',vehicle_role='driver')
                engine.configure(driver)
                until(lambda:engine.detector is None and engine.vehicle_reader is not None)
                gunner=copy.deepcopy(driver);gunner['vehicle_role']='gunner'
                engine.configure(gunner)
                until(lambda:engine.detector is not None and engine.vehicle_reader is None)
            finally:engine.close()
    def test_driver_shares_without_phone_or_b(self):
        cfg=copy.deepcopy(DEFAULTS);cfg.update(operation_mode='vehicle',vehicle_role='driver',preview=False)
        cfg['vehicle_share']['enabled']=True;cfg['suppression_enabled']=True
        transport=RecordingTransport();transport.ready=False
        with patch('squad_v2.engine.SharedVehicleService',Share), patch('squad_v2.capture.Capture',Capture), patch('squad_v2.inference.Detector',side_effect=AssertionError('B must not load')), patch('squad_v2.vehicle_reader.VehicleReader',Reader), patch('squad_v2.suppression.SuppressionObserver',side_effect=AssertionError('S must not load')):
            engine=Engine(cfg,transport)
            try:
                engine.start_share();until(lambda:bool(engine.share.sent))
                self.assertIsNone(engine.detector);self.assertIsNone(engine.suppression_observer)
                self.assertNotIn('secret',str(engine.status()))
                engine.stop_local_feedback();until(lambda:len(engine.share.sent)>1)
                self.assertTrue(engine.desired);self.assertFalse(engine.output_armed)
                engine.stop_share();self.assertFalse(engine.desired)
            finally:engine.close()

    def test_driver_phone_disconnect_keeps_share_and_requires_rearm(self):
        cfg=copy.deepcopy(DEFAULTS);cfg.update(operation_mode='vehicle',vehicle_role='driver',preview=False)
        cfg['vehicle_share']['enabled']=True;cfg['vehicle']['feedback_enabled']=True
        transport=RecordingTransport()
        with patch('squad_v2.engine.SharedVehicleService',Share), patch('squad_v2.capture.Capture',Capture), patch('squad_v2.inference.Detector',Detector), patch('squad_v2.vehicle_reader.VehicleReader',Reader):
            engine=Engine(cfg,transport)
            try:
                until(lambda:engine.status()['model_ready']);engine.start_share();engine.start()
                until(lambda:len(engine.share.sent)>1)
                until(lambda:any(x[0]=='begin' and x[3].get('_event')=='vehicle_low' for x in transport.log),timeout=4)
                before=len(engine.share.sent);transport.ready=False;transport.epoch+=1
                until(lambda:not engine.output_armed);until(lambda:len(engine.share.sent)>before+1)
                self.assertTrue(engine.desired);self.assertTrue(engine.share.running)
                transport.ready=True;transport.epoch+=1;time.sleep(.4)
                self.assertFalse(engine.output_armed);self.assertTrue(engine.desired)
            finally:engine.close()

    def test_driver_arming_never_replays_an_observed_drop(self):
        cfg=copy.deepcopy(DEFAULTS);cfg.update(operation_mode='vehicle',vehicle_role='driver',preview=False)
        cfg['vehicle_share']['enabled']=True;cfg['vehicle']['feedback_enabled']=True
        transport=RecordingTransport();transport.ready=False;Reader.ratio=.9
        with patch('squad_v2.engine.SharedVehicleService',Share), patch('squad_v2.capture.Capture',Capture), patch('squad_v2.vehicle_reader.VehicleReader',Reader):
            engine=Engine(cfg,transport)
            try:
                engine.start_share()
                until(lambda:engine.vehicle_tracker.parts['hull']['baseline'] is not None)
                self.assertAlmostEqual(engine.vehicle_tracker.parts['hull']['baseline'], .9)
                Reader.ratio=.8
                until(lambda:engine.vehicle_tracker.window is not None)
                self.assertFalse(engine.output_armed)
                transport.ready=True;transport.epoch+=1
                engine.start()
                self.assertTrue(engine.share.running)
                until(lambda:engine.vehicle_tracker.parts['hull']['baseline'] is not None)
                self.assertAlmostEqual(engine.vehicle_tracker.parts['hull']['baseline'], .8)
                self.assertFalse(any(item[0]=='begin' for item in transport.log))
                Reader.ratio=.7
                until(lambda:any(item[0]=='begin' and item[3]['_event']=='vehicle_damage' for item in transport.log))
            finally:engine.close()
    def test_gunner_incap_discards_remote_transient(self):
        cfg=copy.deepcopy(DEFAULTS);cfg.update(operation_mode='vehicle',vehicle_role='gunner',preview=False,frame_interval=.1)
        cfg['vehicle_share']['enabled']=True;cfg['vehicle']['feedback_enabled']=True
        transport=RecordingTransport();Detector.classes=set()
        with patch('squad_v2.engine.SharedVehicleService',Share), patch('squad_v2.capture.Capture',Capture), patch('squad_v2.inference.Detector',Detector), patch('squad_v2.vehicle_reader.VehicleReader',Reader):
            engine=Engine(cfg,transport)
            try:
                until(lambda:engine.status()['model_ready']);engine.start_share();engine.share.connected=True;engine.share.feed=True;engine.start()
                until(lambda:any(x[0]=='begin' and x[3].get('_event')=='vehicle_low' for x in transport.log),timeout=5)
                Detector.classes={'incap'};until(lambda:engine.feedback_policy.incap_block)
                engine.share.ratio=.1;time.sleep(1)
                Detector.classes=set();until(lambda:not engine.feedback_policy.incap_block,timeout=4)
                time.sleep(.5)
                self.assertFalse(any(x[0]=='begin' and x[3].get('_event') in ('vehicle_low_worsen','vehicle_damage','vehicle_low_entry') for x in transport.log))
            finally:Detector.classes=set();engine.close()
    def test_local_hud_feedback_with_infantry_mode(self):
        cfg=copy.deepcopy(DEFAULTS);cfg.update(operation_mode='infantry',vehicle_role='local',vehicle_local_enabled=True,preview=False,frame_interval=.1)
        cfg['vehicle']['feedback_enabled']=True;transport=RecordingTransport();Detector.classes=set()
        with patch('squad_v2.engine.SharedVehicleService',Share), patch('squad_v2.capture.Capture',Capture), patch('squad_v2.inference.Detector',Detector), patch('squad_v2.vehicle_reader.VehicleReader',Reader):
            engine=Engine(cfg,transport)
            try:
                until(lambda:engine.status()['model_ready']);engine.start()
                until(lambda:any(x[0]=='begin' and x[3].get('_event')=='vehicle_low' for x in transport.log),timeout=5)
            finally:engine.close()
    def test_driver_reader_failure_never_ready(self):
        cfg=copy.deepcopy(DEFAULTS);cfg.update(operation_mode='vehicle',vehicle_role='driver',preview=False)
        cfg['vehicle_share']['enabled']=True;transport=RecordingTransport()
        with patch('squad_v2.engine.SharedVehicleService',Share), patch('squad_v2.inference.Detector',Detector), patch('squad_v2.vehicle_reader.VehicleReader',side_effect=RuntimeError('fixture')):
            engine=Engine(cfg,transport)
            try:
                until(lambda:'载具读取器加载失败' in engine.status()['error'])
                self.assertFalse(engine.status()['model_ready'])
            finally:engine.close()
    def test_gunner_uses_local_parameters_and_stops_on_disconnect(self):
        cfg=copy.deepcopy(DEFAULTS);cfg.update(operation_mode='vehicle',vehicle_role='gunner',preview=False,frame_interval=.1)
        cfg['vehicle_share']['enabled']=True;cfg['vehicle']['feedback_enabled']=True
        cfg['vehicle']['components']['hull']['low_strength']=7
        transport=RecordingTransport()
        with patch('squad_v2.engine.SharedVehicleService',Share), patch('squad_v2.capture.Capture',Capture), patch('squad_v2.inference.Detector',Detector), patch('squad_v2.vehicle_reader.VehicleReader',side_effect=AssertionError('gunner must not load HUD')):
            engine=Engine(cfg,transport)
            try:
                until(lambda:engine.status()['model_ready']);engine.start_share();engine.share.connected=True;engine.share.feed=True;engine.start()
                until(lambda:any(x[0]=='begin' and x[3].get('_event')=='vehicle_low' for x in transport.log),timeout=5)
                output=next(x for x in transport.log if x[0]=='begin' and x[3].get('_event')=='vehicle_low')
                self.assertEqual(output[3]['strength'],7);self.assertIsNone(engine.vehicle_reader)
                task=transport.begins[-1];engine.share.feed=False;engine.share.invalid=True
                until(lambda:task in transport.cancels,timeout=.6)
                self.assertFalse(engine.status()['vehicle']['hud_valid'])
                self.assertTrue(engine.share.connected)
                engine.share.feed=True
                until(lambda:len(transport.begins)>=2,timeout=4)
                Detector.classes={'bleeding'}
                until(lambda:engine.status()['feedback'].get('event')=='bleeding')
                bleed=transport.begins[-1];engine.share.feed=False;engine.share.invalid=True
                until(lambda:not engine.status()['vehicle']['hud_valid'])
                self.assertEqual(engine.status()['feedback'].get('event'),'bleeding')
                self.assertNotIn(bleed,transport.cancels)
                Detector.classes=set();engine.share.feed=True
                until(lambda:engine.status()['feedback'].get('event')=='vehicle_low',timeout=4)
                task=transport.begins[-1];engine.share.connected=False
                until(lambda:task in transport.cancels)
                self.assertFalse(engine.status()['vehicle']['hud_valid'])
            finally:engine.close()

if __name__=='__main__':unittest.main()
