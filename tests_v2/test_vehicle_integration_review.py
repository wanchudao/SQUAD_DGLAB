"""Vehicle engine lifecycle checks using in-memory capture, reader and transport."""
import copy
import threading
import time
import unittest
from unittest.mock import patch
import numpy as np
from squad_v2.capture import Frame
from squad_v2.config import DEFAULTS
from squad_v2.engine import Engine
from tests_v2.test_engine import until
from tests_v2.test_thunder_feedback import RecordingTransport

class Capture:
    black=False
    def __init__(self,cfg,generation): self.generation=generation; self.source=cfg['capture_mode']; self.closed=False
    def start(self): pass
    def close(self): self.closed=True
    def valid_target(self): return '',False
    def read(self): return Frame(np.full((120,200,3),0 if type(self).black else 80,np.uint8),time.monotonic(),self.generation,self.source),''

class Detector:
    device='fixture'; classes=set()
    def __init__(self,*args): pass
    def run(self,*args): return [dict(name=x,score=.99,xyxy=[1,1,5,5]) for x in type(self).classes],1

class Reader:
    ratio=.2; valid=True; calls=0; gate=None; entered=None
    def __init__(self,*args,**kwargs):pass
    def clear(self):pass
    def run(self,pixels):
        type(self).calls+=1
        if type(self).entered: type(self).entered.set()
        if type(self).gate: type(self).gate.wait(3)
        return {'hud_valid':type(self).valid,'reason':'fixture','components':{'hull':{'present':True,'readable':True,'ratio':type(self).ratio,'feedback_eligible':True}}}

class Review(unittest.TestCase):
    def setUp(self):
        Reader.ratio=.2;Reader.valid=True;Reader.calls=0;Reader.gate=None;Reader.entered=None;Detector.classes=set();Capture.black=False
        self.transport=RecordingTransport();self.engine=None
        self.patches=[patch('squad_v2.capture.Capture',Capture),patch('squad_v2.inference.Detector',Detector),patch('squad_v2.vehicle_reader.VehicleReader',Reader)]
        for p in self.patches:p.start()
        self.cfg=copy.deepcopy(DEFAULTS);self.cfg.update(operation_mode='vehicle',vehicle_local_enabled=True,frame_interval=.1,preview=False)
        self.cfg['vehicle']['frame_interval']=.2
    def tearDown(self):
        if Reader.gate:Reader.gate.set()
        if self.engine:self.engine.close()
        for p in reversed(self.patches):p.stop()
    def make(self,feedback=True):
        self.cfg['vehicle']['feedback_enabled']=feedback
        self.engine=Engine(self.cfg,self.transport)
        until(lambda:self.engine.status()['model_ready']);self.engine.start()
        until(lambda:Reader.calls>=1 and self.engine.status()['running'])
        return self.engine
    def event(self,name):return [v for v in self.transport.log if v[0]=='begin' and v[3].get('_event')==name]
    def test_observation_without_phone_never_outputs_or_triggers(self):
        self.transport.ready=False;e=self.make(False)
        until(lambda:e.status()['vehicle']['components']['hull']['baseline_ready'])
        self.assertFalse(e.trigger('bleeding'));self.assertFalse(self.transport.events);self.assertFalse(self.transport.begins)

    def test_driver_preview_shows_valid_capture_without_hud_and_clears_when_unavailable(self):
        class DriverCapture(Capture):
            pixels = np.full((1080, 1920, 3), 80, np.uint8)
            stale = threading.Event()

            def read(self):
                timestamp = time.monotonic() - (2 if self.stale.is_set() else 0)
                return Frame(self.pixels, timestamp, self.generation, self.source), ''

        self.cfg.update(vehicle_role='driver', driver_local_personal=False, preview=True)
        Reader.valid = False
        self.transport.ready = False
        with patch('squad_v2.capture.Capture', DriverCapture):
            engine = self.make(False)
            until(lambda: engine.preview is not None)
            preview = engine.preview
            self.assertEqual(preview.shape, (450, 800, 3))
            self.assertTrue(np.all(preview == 80))
            self.assertFalse(np.shares_memory(preview, DriverCapture.pixels))
            self.assertIsNone(engine.detector)
            self.assertFalse(engine.status()['vehicle']['hud_valid'])

            with engine.lock:
                engine.cfg['preview'] = False
            until(lambda: engine.preview is None)
            self.assertTrue(engine.status()['capture_ready'])

            with engine.lock:
                engine.cfg['preview'] = True
            until(lambda: engine.preview is not None)
            DriverCapture.stale.set()
            until(lambda: engine.preview is None and not engine.status()['capture_ready'])

            DriverCapture.stale.clear()
            until(lambda: engine.preview is not None)
            engine.pause()
            self.assertIsNone(engine.preview)

    def test_observation_with_phone_preserves_person_event(self):
        e=self.make(False);self.assertTrue(e.trigger('bleeding'))
        self.assertEqual(e.status()['feedback']['event'],'bleeding');self.assertFalse(e.status()['vehicle']['feedback_active'])
    def test_observation_phone_connect_does_not_auto_arm(self):
        self.transport.ready=False;e=self.make(False)
        self.transport.ready=True;self.transport.epoch+=1;until(lambda:not e.desired)
        self.assertFalse(e.output_armed);self.assertFalse(e.trigger('bleeding'))
        self.assertFalse(self.transport.events);self.assertFalse(self.transport.begins)
    def test_disconnect_requires_restart(self):
        e=self.make();until(lambda:bool(self.event('vehicle_low')),timeout=4)
        self.transport.ready=False;self.transport.epoch+=1;until(lambda:not e.desired)
        count=len(self.transport.begins);self.transport.ready=True;time.sleep(.5)
        self.assertFalse(e.desired);self.assertEqual(count,len(self.transport.begins))
    def test_mode_change_rejects_inflight_result(self):
        Reader.gate=threading.Event();Reader.entered=threading.Event()
        self.cfg['vehicle']['feedback_enabled']=True;e=Engine(self.cfg,self.transport);self.engine=e
        until(lambda:e.status()['model_ready']);e.start();self.assertTrue(Reader.entered.wait(2))
        c=copy.deepcopy(self.cfg);c['operation_mode']='infantry';e.configure(c);Reader.gate.set();time.sleep(.3)
        self.assertFalse(e.desired);self.assertFalse(e.status()['vehicle']['hud_valid']);self.assertFalse(self.transport.begins)
    def test_new_vehicle_clears_baseline_and_preserves_challenge(self):
        self.cfg['death_mode']='challenge';e=self.make()
        until(lambda:e.status()['vehicle']['components']['hull']['baseline_ready'])
        with e.lock:e.challenge_latched=True;e.new_vehicle();v=e.state['vehicle']
        self.assertTrue(e.challenge_latched);self.assertFalse(v['components']['hull']['baseline_ready'])
    def test_invalid_hud_and_stop_cancel(self):
        e=self.make();until(lambda:bool(self.event('vehicle_low')),timeout=4)
        task=self.transport.begins[-1];Reader.valid=False;until(lambda:task in self.transport.cancels)
        Reader.valid=True;until(lambda:len(self.event('vehicle_low'))>=2,timeout=4)
        stops=self.transport.stops;e.stop();self.assertGreater(self.transport.stops,stops);self.assertFalse(e.desired)
    def test_missing_vehicle_hud_does_not_cancel_infantry_bleeding(self):
        self.cfg['operation_mode'] = 'infantry'
        Detector.classes = {'bleeding'}
        Reader.valid = False
        engine = self.make()
        until(lambda: bool(self.event('bleeding')))
        first_task = self.event('bleeding')[0][1]
        subsequent_read = Reader.calls + 4
        until(lambda: Reader.calls >= subsequent_read)
        with engine.lock:
            self.assertFalse(engine.state['vehicle']['hud_valid'])
            self.assertEqual([entry[1] for entry in self.event('bleeding')], [first_task])
            self.assertNotIn(first_task, self.transport.cancels)
            self.assertIn(first_task, self.transport.renews)
    def test_low_entry_then_continuous_and_worsen_then_continuous(self):
        e=self.make();until(lambda:bool(self.event('vehicle_low')),timeout=4)
        self.assertFalse(self.event('vehicle_low_entry'))
        Reader.ratio=.14;until(lambda:bool(self.event('vehicle_low_worsen')),timeout=4)
        until(lambda:len(self.event('vehicle_low'))>=2,timeout=3)
    def test_black_visible_vehicle_hud_does_not_trigger_new_death(self):
        self.cfg['vehicle']['feedback_enabled']=True;Capture.black=True;Detector.classes={'incap'}
        e=self.make();until(lambda:e.rules.incap_active);Detector.classes=set();time.sleep(1.4)
        self.assertFalse(self.event('death'));self.assertNotEqual(e.status()['last_event'],'death')
    def _priority_preempts(self,event):
        self.cfg['events'][event].update(strength=100,duration=1.5)
        e=self.make();until(lambda:bool(self.event('vehicle_low')),timeout=4)
        Reader.ratio=.14;until(lambda:e.vehicle_tracker.window is not None,timeout=3)
        with e.lock:self.assertTrue(e._submit_event(event,time.monotonic()))
        until(lambda:bool(self.event(event)));time.sleep(1.8)
        self.assertFalse(self.event('vehicle_low_worsen'))
    def test_death_suppresses_vehicle_short_without_late_replay(self):self._priority_preempts('death')
    def test_incap_suppresses_vehicle_short_without_late_replay(self):self._priority_preempts('incap')
    def test_brief_preemption_inside_pending_window_is_not_replayed(self):
        self.cfg['events']['bleeding'].update(strength=100,duration=.1)
        e=self.make();until(lambda:bool(self.event('vehicle_low')),timeout=4)
        Reader.ratio=.14
        until(lambda:e.vehicle_tracker.window is not None,timeout=3)
        with e.lock:
            self.assertTrue(e._submit_event('bleeding',time.monotonic()))
        until(lambda:bool(self.event('bleeding')))
        time.sleep(.7)
        self.assertFalse(self.event('vehicle_low_worsen'), '短暂抢占结束后不应补发合并窗口内的旧载具短反馈')
    def test_high_bleeding_suppresses_vehicle_short_without_late_replay(self):
        self.cfg['events']['bleeding'].update(strength=100,duration=1.5)
        e=self.make();until(lambda:bool(self.event('vehicle_low')),timeout=4)
        Reader.ratio=.14
        until(lambda:e.vehicle_tracker.window is not None,timeout=3)
        with e.lock:self.assertTrue(e._submit_event('bleeding',time.monotonic()))
        until(lambda:bool(self.event('bleeding')));time.sleep(1.8)
        self.assertFalse(self.event('vehicle_low_worsen'))

if __name__=='__main__':unittest.main()
