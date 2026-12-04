import copy
import threading
import time
import unittest
from unittest.mock import patch
import numpy as np
from squad_v2.config import DEFAULTS
from squad_v2.capture import Frame
from squad_v2.engine import Engine

def until(predicate,timeout=3):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if predicate():return
        time.sleep(.01)
    raise AssertionError('Timed out')

class Transport:
    ready=True;paired=True;epoch=0;error=''
    supports_continuous=True
    def __init__(self):self.events=[];self.stops=0;self.begins=[];self.renews=[];self.cancels=[]
    def continuous_begin(self,task,generation,profile,channel):self.begins.append(task);return True
    def continuous_renew(self,task,generation):self.renews.append(task);return True
    def continuous_update(self,task,generation,strength):return True
    def continuous_cancel(self,task,generation):self.cancels.append(task);return True
    def submit(self,event,profile,channel):self.events.append(event);return True
    def stop(self):self.stops+=1;return True

class CaptureFixture:
    foreground=True;closed=False;identity_changed=False;instances=[]
    def __init__(self,cfg,generation):self.generation=generation;self.source=cfg['capture_mode'];self.__class__.instances.append(self)
    def start(self):pass
    def close(self):self.closed=True
    def valid_target(self):
        return ('目标身份变化',True) if self.identity_changed else ('等待游戏前台',False) if self.source=='monitor' and not self.foreground else ('',False)
    def read(self):return Frame(np.full((240,320,3),80,np.uint8),time.monotonic(),self.generation,self.source),''

class DetectorFixture:
    gate=None;entered=None;calls=0;device='offline fixture';failed_for=None
    def __init__(self,*args):
        if len(args)>2 and args[2]==self.failed_for:raise RuntimeError('fixture load failure')
    def run(self,frame,threshold):
        self.__class__.calls+=1
        if self.entered:self.entered.set()
        if self.gate:self.gate.wait(2)
        return [{'name':'bleeding','class_id':0,'score':.99,'xyxy':[1,1,5,5]}],1

class EngineTest(unittest.TestCase):
    def setUp(self):
        CaptureFixture.foreground=True;CaptureFixture.identity_changed=False;CaptureFixture.instances=[]
        DetectorFixture.gate=None;DetectorFixture.entered=None;DetectorFixture.calls=0;DetectorFixture.failed_for=None
        self.p1=patch('squad_v2.inference.Detector',DetectorFixture);self.p2=patch('squad_v2.capture.Capture',CaptureFixture)
        self.p1.start();self.p2.start();self.transport=Transport();self.cfg=copy.deepcopy(DEFAULTS);self.cfg['frame_interval']=.1
        self.engine=Engine(self.cfg,self.transport);until(lambda:self.engine.status()['model_ready'])
    def tearDown(self):
        if DetectorFixture.gate:DetectorFixture.gate.set()
        self.engine.close();self.p2.stop();self.p1.stop()
    def test_focus_pause_preserves_run_intent(self):
        cfg=copy.deepcopy(self.cfg);cfg['capture_mode']='monitor';self.engine.configure(cfg)
        CaptureFixture.foreground=False;self.engine.start();time.sleep(.1)
        self.assertTrue(self.engine.desired);self.assertFalse(self.transport.begins)
        CaptureFixture.foreground=True;until(lambda:bool(self.transport.begins))
        CaptureFixture.foreground=False;until(lambda:not self.engine.status()['running'])
        self.assertTrue(self.engine.desired)
    def test_source_switch_drops_inflight_result_and_requires_start(self):
        DetectorFixture.gate=threading.Event();DetectorFixture.entered=threading.Event();self.engine.start();self.assertTrue(DetectorFixture.entered.wait(2))
        worker=self.engine.thread;c=copy.deepcopy(self.cfg);c['capture_mode']='monitor';self.engine.configure(c)
        DetectorFixture.gate.set();until(lambda:self.engine.capture is None)
        self.assertFalse(self.transport.begins);self.assertFalse(self.engine.desired);self.assertIs(self.engine.thread,worker)
        self.engine.start();until(lambda:bool(self.transport.begins));self.assertEqual(self.engine.capture.source,'monitor')
    def test_changed_target_disarms(self):
        self.engine.start();until(lambda:self.engine.status()['running'])
        CaptureFixture.identity_changed=True;until(lambda:not self.engine.desired)
        self.assertFalse(self.engine.status()['running'])
    def test_disconnect_requires_explicit_restart(self):
        self.engine.start();until(lambda:self.engine.status()['running'])
        self.transport.ready=False;self.transport.epoch+=1;until(lambda:not self.engine.desired)
        self.transport.ready=True;time.sleep(.1);self.assertFalse(self.engine.desired)
    def test_status_does_not_block_ui_during_output(self):
        locked=threading.Event();release=threading.Event()
        def occupy():
            with self.engine.lock:locked.set();release.wait(1)
        thread=threading.Thread(target=occupy);thread.start();self.assertTrue(locked.wait(1))
        try:
            start=time.monotonic();self.engine.status();self.assertLess(time.monotonic()-start,.05)
        finally:release.set();thread.join()
    def test_closed_worker_cannot_restart(self):
        self.engine.close()
        with self.assertRaises(RuntimeError):self.engine.start()
    def test_failed_backend_can_return_to_previous_device(self):
        DetectorFixture.failed_for=64;c=copy.deepcopy(self.cfg);c['adapter_index']=64;self.engine.configure(c)
        until(lambda:'fixture load failure' in self.engine.status()['error'])
        self.engine.configure(self.cfg);until(lambda:self.engine.status()['model_ready'])
        self.engine.start();until(lambda:bool(self.transport.begins))

if __name__=='__main__':unittest.main()
