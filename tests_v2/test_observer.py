"""Regression checks for observer isolation and freshness; no device or desktop access."""
import copy
from dataclasses import replace
import threading
import time
import unittest
from unittest.mock import patch
import numpy as np
from squad_v2.config import DEFAULTS, validate
from squad_v2.capture import Frame
from squad_v2.engine import Engine
from squad_v2.suppression_models import DEFAULT_MODEL
from tests_v2.test_engine import Transport, until

class Capture:
    instances=[]; size=(1080,1920); stale=False; fixed=False
    def __init__(self,cfg,generation):
        self.generation=generation;self.source=cfg['capture_mode'];self.closed=False;self.frame=None
        self.instances.append(self)
    def start(self):pass
    def close(self):self.closed=True
    def valid_target(self):return '',False
    def read(self):
        if self.frame is None or not self.fixed:
            self.frame=Frame(np.full((*self.size,3),80,np.uint8),time.monotonic()-(2 if self.stale else 0),self.generation,self.source)
        return self.frame,''

class B:
    device='fixture';calls=0
    def __init__(self,*a,**k):pass
    def run(self,*a):self.__class__.calls+=1;return [],1

class Observer:
    device='fixture';profile_counts={};calls=0;fail=False;gate=None;entered=None
    def __init__(self,*a,**k):
        if self.fail:raise RuntimeError('observer load failure')
    def run(self,frame):
        self.__class__.calls+=1
        if self.entered:self.entered.set()
        if self.gate:self.gate.wait(3)
        return dict(state='present',raw_state='present',score=.99,excluded_fixed_seat=False,reason='',latency_ms=1,device=self.device,model_ready=True)

class ObserverEngineTest(unittest.TestCase):
    def setUp(self):
        Capture.instances=[];Capture.size=(1080,1920);Capture.stale=False;Capture.fixed=False
        Observer.calls=0;Observer.fail=False;Observer.gate=None;Observer.entered=None;B.calls=0
        self.transport=Transport();self.engine=None
        self.patches=[patch('squad_v2.capture.Capture',Capture),patch('squad_v2.inference.Detector',B),patch('squad_v2.engine.open_observer',Observer)]
        for p in self.patches:p.start()
    def tearDown(self):
        if Observer.gate:Observer.gate.set()
        if self.engine:self.engine.close()
        for p in reversed(self.patches):p.stop()
    def make(self,enabled=True):
        cfg=copy.deepcopy(DEFAULTS);cfg['suppression_enabled']=enabled;cfg['preview']=False
        self.engine=Engine(cfg,self.transport);until(lambda:self.engine.status()['model_ready']);return self.engine
    def test_default_and_strict_switch(self):
        self.assertIs(DEFAULTS['suppression_enabled'],False)
        self.assertEqual(DEFAULTS['suppression_model'],DEFAULT_MODEL)
        for value in (1,0,'false',None,[]):
            c=copy.deepcopy(DEFAULTS);c['suppression_enabled']=value
            with self.assertRaises(ValueError):validate(c)
    def test_disabled_never_constructs_or_runs_observer(self):
        Observer.fail=True;e=self.make(False);e.start();until(lambda:B.calls>1)
        self.assertEqual(Observer.calls,0);self.assertTrue(e.status()['model_ready'])
    def test_positive_observer_never_submits_feedback(self):
        e=self.make();e.start();until(lambda:Observer.calls>=3 and e.status()['running'])
        self.assertEqual(self.transport.events,[]);self.assertEqual(self.transport.begins,[])
        self.assertTrue(e.status()['running'])
    def test_load_failure_only_disables_observer(self):
        Observer.fail=True;e=self.make();e.start();until(lambda:B.calls>=2 and e.status()['running'])
        self.assertTrue(e.status()['model_ready']);self.assertTrue(e.status()['running']);self.assertFalse(self.transport.events)
        self.assertEqual(e.status()['suppression']['state'],'error')
    def test_failed_switch_preserves_previous_model_and_requires_restart(self):
        e=self.make();e.start();until(lambda:e.status()['suppression']['state']=='present')
        previous=e.suppression_observer
        with patch('squad_v2.engine.open_observer', side_effect=RuntimeError('invalid candidate')):
            with self.assertRaisesRegex(RuntimeError,'invalid candidate'):
                e.configure(dict(e.cfg,suppression_model='round11_e5'))
        state=e.status()
        self.assertEqual(e.cfg['suppression_model'],DEFAULT_MODEL)
        self.assertIs(e.suppression_observer,previous)
        self.assertEqual(state['suppression']['model'],DEFAULT_MODEL)
        self.assertTrue(state['suppression']['model_ready'])
        self.assertFalse(state['desired_running'])
        self.assertFalse(state['running'])
    def test_disabled_switch_records_preference_until_model_is_enabled(self):
        e=self.make(False)
        with patch('squad_v2.engine.open_observer', return_value=Observer()) as load:
            e.configure(dict(e.cfg,suppression_model='round11_e5'))
            self.assertEqual(e.status()['suppression']['model'],'round11_e5')
            self.assertFalse(e.status()['suppression']['model_ready'])
            load.assert_not_called()
            e.configure(dict(e.cfg,suppression_enabled=True))
            load.assert_called_once_with('round11_e5',-1)
        self.assertTrue(e.status()['suppression']['model_ready'])
    def test_1440p_reaches_suppression_observer(self):
        Capture.size = (1440, 2560)
        engine = self.make()
        engine.start()
        until(lambda: engine.status()['suppression']['state'] == 'present')
        self.assertEqual(engine.status()['size'], [2560, 1440])

    def test_inflight_positive_rejected_after_same_size_move(self):
        epoch = [1]
        original_read = Capture.read
        def read(cap):
            frame, error = original_read(cap)
            return replace(frame, geometry_epoch=epoch[0]), error
        Observer.gate = threading.Event()
        Observer.entered = threading.Event()
        with patch.object(Capture, 'read', read):
            engine = self.make()
            with patch.object(engine, '_publish_suppression', wraps=engine._publish_suppression) as published:
                engine.start()
                self.assertTrue(Observer.entered.wait(3))
                epoch[0] += 1
                Observer.gate.set()
                until(lambda: any(call.args[1].geometry_epoch == 2 for call in published.call_args_list))
                self.assertTrue(all(call.args[1].geometry_epoch == 2 for call in published.call_args_list))

    def test_inflight_injury_rejected_on_resize_and_fresh_frames_resume(self):
        epoch = [1]
        entered, proceed = threading.Event(), threading.Event()
        original_read = Capture.read
        def read(cap):
            frame, error = original_read(cap)
            return replace(frame, geometry_epoch=epoch[0]), error
        def infer(detector, pixels, threshold):
            if pixels.shape[:2] == (1080,1920):
                entered.set()
                proceed.wait(3)
                return [dict(name='bleeding', score=.99, xyxy=[0,0,5,5])], 1.
            return [], 1.
        with patch.object(Capture,'read',read), patch.object(B,'run',infer):
            engine = self.make(False)
            with patch.object(engine, '_record_detections', wraps=engine._record_detections) as recorded:
                engine.start()
                self.assertTrue(entered.wait(3))
                epoch[0] += 1
                Capture.size = (1440,2560)
                proceed.set()
                until(lambda: engine.status().get('size') == [2560,1440])
                self.assertTrue(recorded.called)
                self.assertTrue(all(not call.args[0] for call in recorded.call_args_list))

    def test_unsupported_resolution_still_runs_B(self):
        Capture.size=(720,1280);e=self.make();e.start();until(lambda:B.calls>=2)
        self.assertEqual(Observer.calls,0);self.assertEqual(e.status()['suppression']['state'],'invalid')
    def test_repeated_frame_is_not_inferred_again(self):
        Capture.fixed=True;e=self.make();e.start();until(lambda:Observer.calls>=1);calls=Observer.calls;time.sleep(.45)
        self.assertEqual(Observer.calls,calls)
    def test_stale_frames_do_not_reach_observer(self):
        Capture.stale=True;e=self.make();e.start();time.sleep(.35)
        self.assertEqual(Observer.calls,0);self.assertFalse(e.status()['running'])
    def test_pause_rejects_inflight_positive(self):
        Observer.gate=threading.Event();Observer.entered=threading.Event();e=self.make();e.start()
        self.assertTrue(Observer.entered.wait(2));e.pause();Observer.gate.set();time.sleep(.15)
        self.assertFalse(e.status()['running']);self.assertNotEqual(e.status()['suppression']['state'],'present');self.assertFalse(self.transport.events)
    def test_source_change_rejects_inflight_positive(self):
        Observer.gate=threading.Event();Observer.entered=threading.Event();e=self.make();e.start()
        self.assertTrue(Observer.entered.wait(2));cfg=copy.deepcopy(e.cfg);cfg['capture_mode']='monitor';e.configure(cfg);Observer.gate.set()
        until(lambda:e.capture is None);self.assertNotEqual(e.status()['suppression']['state'],'present');self.assertFalse(self.transport.events)
    def test_disconnect_invalidates_observer(self):
        e=self.make();e.start();until(lambda:Observer.calls>=1);self.transport.ready=False;self.transport.epoch+=1
        until(lambda:not e.desired);self.assertNotEqual(e.status()['suppression']['state'],'present')

    def test_result_older_than_one_second_is_rejected(self):
        Observer.gate=threading.Event();Observer.entered=threading.Event();e=self.make();e.start()
        self.assertTrue(Observer.entered.wait(2));Capture.stale=True;time.sleep(1.05);Observer.gate.set();time.sleep(.1)
        self.assertNotEqual(e.status()['suppression']['state'],'present');self.assertFalse(self.transport.events)
    def test_stop_closes_shared_capture_and_observer_state(self):
        e=self.make();e.start();until(lambda:Observer.calls>=1);capture=e.capture;e.stop()
        until(lambda:capture.closed);self.assertIsNone(e.capture);self.assertNotEqual(e.status()['suppression']['state'],'present')
    def test_run_exception_disables_only_observer(self):
        with patch.object(Observer,'run',side_effect=RuntimeError('inference exploded')):
            e=self.make();e.start();until(lambda:e.status()['suppression']['state']=='error')
            before=B.calls;until(lambda:B.calls>=before+2)
            self.assertTrue(e.thread.is_alive());self.assertTrue(e.status()['model_ready']);self.assertTrue(e.status()['running'])
            self.assertIsNone(e.suppression_observer);self.assertFalse(self.transport.events)
    def test_busy_status_cache_ages_positive_observation(self):
        e=self.make();e.start();until(lambda:e.status()['suppression']['state']=='present');e.status()
        locked=threading.Event();release=threading.Event()
        def hold():
            with e.lock:locked.set();release.wait(3)
        t=threading.Thread(target=hold);t.start();self.assertTrue(locked.wait(1))
        try:
            time.sleep(1.05);begin=time.monotonic();status=e.status()
            self.assertLess(time.monotonic()-begin,.05);self.assertNotEqual(status['suppression']['state'],'present')
        finally:release.set();t.join()
if __name__=='__main__':unittest.main()




