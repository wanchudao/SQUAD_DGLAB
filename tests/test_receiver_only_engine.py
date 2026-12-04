"""Offline receiver tests: no game, capture, GPU, sockets, or real APP."""
import copy
import sys
import time
import types
import unittest
from unittest.mock import patch

from squad_v2.config import DEFAULTS
from squad_v2.engine import Engine
from squad_v2.vehicle_config import COMPONENTS


class FakeAPP:
    supports_continuous=True
    paired=True
    error=''
    def __init__(self,ready=True):
        self.ready=ready;self.epoch=0;self.calls=[];self.accept=True
    def stop(self):self.calls.append(('stop',))
    def continuous_begin(self,task,generation,profile,channel):
        self.calls.append(('begin',task,generation,copy.deepcopy(profile),channel));return self.accept
    def continuous_cancel(self,task,generation):self.calls.append(('cancel',task,generation));return True
    def continuous_renew(self,task,generation):self.calls.append(('renew',task,generation));return self.accept
    def submit(self,*args):raise AssertionError('receiver must use leased vehicle feedback')


class FakeShare:
    def __init__(self,cfg):self.connected=True;self.running=False;self.pending=None
    def start(self):self.running=True
    def stop(self):self.running=False;self.pending=None
    def close(self):self.stop()
    def status(self):return dict(connected=self.connected,running=self.running)
    def poll(self,now):value,self.pending=self.pending,None;return value
    def pairing_info(self):return None
    def reset_vehicle(self):self.pending=None


class NoThread:
    def __init__(self,*args,**kwargs):pass
    def start(self):pass
    def is_alive(self):return True
    def join(self,*args):pass


def config(pure=True):
    cfg=copy.deepcopy(DEFAULTS)
    cfg.update(operation_mode='vehicle',vehicle_role='gunner',gunner_receive_only=pure)
    cfg['vehicle_share']['enabled']=True
    cfg['vehicle']['feedback_enabled']=True
    for part in cfg['vehicle']['components'].values():part['enabled']=False
    cfg['vehicle']['components']['hull']['enabled']=True
    cfg['vehicle']['components']['hull'].update(damage_max_strength=73,damage_waveform='death',low_strength=17,low_waveform='incap')
    return cfg


def packet(stamp,ratio=.8,**changes):
    parts={k:dict(present=False,readable=False,feedback_eligible=False,ratio=None) for k in COMPONENTS}
    parts['hull']=dict(present=True,readable=True,feedback_eligible=True,ratio=ratio)
    value=dict(timestamp=stamp,valid_until=stamp+1,source='driver-screen',generation=0,
               session_id='session-a',connection_epoch=1,seq=round(stamp*1000),result=dict(hud_valid=True,components=parts))
    value.update(changes);return value


class ReceiverEngineTests(unittest.TestCase):
    def setUp(self):
        self.clock=100.
        self.patches=[patch('squad_v2.engine.threading.Thread',NoThread),
                      patch('squad_v2.engine.SharedVehicleService',FakeShare),
                      patch('squad_v2.engine.time.monotonic',lambda:self.clock)]
        for item in self.patches:item.start()
        self.app=FakeAPP();self.engine=Engine(config(),self.app)
        self.engine.start_share();self.engine.start();self.engine.state['running']=True
    def tearDown(self):
        self.engine.stop()
        for item in reversed(self.patches):item.stop()
    def feed(self,stamp,ratio=.8,**changes):
        self.clock=stamp;self.engine.share.pending=packet(stamp,ratio,**changes)
        self.engine._poll_remote_vehicle(stamp,self.engine.generation)
        self.engine._sync_feedback(stamp)
    def begins(self):return [v for v in self.app.calls if v[0]=='begin']
    def baseline(self,start=100.,ratio=.8):
        for t in (start,start+.2,start+.4):self.feed(t,ratio)

    def test_join_low_has_only_receiver_low_no_entry(self):
        for i in range(7):self.feed(100+i*.2,.2)
        self.assertTrue(self.begins())
        self.assertEqual({v[3]['_event'] for v in self.begins()},{'vehicle_low'})
        self.assertEqual(self.begins()[-1][3]['strength'],17)
        self.assertEqual(self.begins()[-1][3]['waveform'],'incap')
        self.assertIsNone(self.engine.feedback_policy.b)

    def test_confirmed_drop_uses_receiver_strength_waveform_and_lease(self):
        self.baseline();self.feed(100.6,.6);self.feed(100.8,.6);self.feed(101.,.6);self.feed(101.21,.6)
        self.assertEqual(self.begins()[-1][3]['_event'],'vehicle_damage')
        self.assertEqual(self.begins()[-1][3]['strength'],58)
        self.assertEqual(self.begins()[-1][3]['waveform'],'death')
        self.engine._sync_feedback(self.clock,renew=True)
        self.assertTrue(any(c[0]=='renew' for c in self.app.calls))

    def test_expiry_cancels_and_drops_baseline(self):
        for i in range(7):self.feed(100+i*.2,.2)
        self.assertIsNotNone(self.engine._feedback_task)
        self.clock=102.21;self.engine._poll_remote_vehicle(self.clock,0);self.engine._sync_feedback(self.clock)
        self.assertIsNone(self.engine._feedback_task)
        self.assertFalse(self.engine.state['vehicle']['baseline_ready'])
        self.assertTrue(any(c[0]=='cancel' for c in self.app.calls))

    def test_invalid_and_expired_packets_cannot_build_or_replay_state(self):
        self.baseline()
        self.engine.share.pending=packet(98,.1)
        self.engine._poll_remote_vehicle(100.5,0)
        self.assertFalse(self.engine.state['vehicle']['baseline_ready'])
        self.engine.share.pending=packet(100.6,.1,result={'hud_valid':False})
        self.engine._poll_remote_vehicle(100.6,0);self.engine._sync_feedback(100.6)
        self.assertFalse(self.engine.state['vehicle']['hud_valid']);self.assertFalse(self.begins())

    def test_old_sequence_generation_source_and_connection_are_rejected(self):
        self.baseline();original=self.engine.vehicle_tracker.watermark
        self.feed(100.5,.1,seq=1)
        self.assertEqual(self.engine.vehicle_tracker.watermark,original)
        self.feed(100.6,.1,source='old-source')
        self.assertIsNone(self.engine.vehicle_tracker.watermark)
        self.assertIsNone(self.engine._feedback_task)
        self.feed(100.7,.7,generation=1)
        self.assertFalse(self.engine.state['vehicle']['baseline_ready'])
        self.feed(100.8,.1,generation=0)
        self.assertEqual(self.engine.vehicle_tracker.watermark,100.7)
        self.feed(100.9,.1,connection_epoch=0)
        self.assertEqual(self.engine.vehicle_tracker.watermark,100.7)

    def test_reconnect_rebuilds_baseline_without_historical_damage(self):
        self.baseline();self.feed(100.6,.6);self.feed(100.8,.6)
        self.engine.share.connected=False;self.engine._poll_remote_vehicle(100.81,0)
        self.assertIsNone(self.engine.vehicle_tracker.window)
        self.engine.share.connected=True
        for i in range(4):self.feed(101+i*.2,.4,session_id='session-b',connection_epoch=2)
        self.assertFalse(self.begins())
        self.assertTrue(self.engine.state['vehicle']['baseline_ready'])

    def test_app_failure_disarms_observation_and_requires_start(self):
        for i in range(7):self.feed(100+i*.2,.2)
        self.app.accept=False
        self.assertFalse(self.engine._sync_feedback(self.clock,renew=True))
        self.assertFalse(self.engine.output_armed);self.assertTrue(self.engine.desired)
        old=len(self.begins());self.app.accept=True
        for i in range(7):self.feed(102+i*.2,.2)
        self.assertEqual(len(self.begins()),old)
        self.engine.start();self.engine.state['running']=True
        for i in range(7):self.feed(104+i*.2,.2)
        self.assertGreater(len(self.begins()),old)

    def test_stop_restart_drops_pending_damage_and_challenge_stays_latched(self):
        self.baseline();self.feed(100.6,.6);self.feed(100.8,.6)
        self.engine.stop();self.assertFalse(self.engine.output_armed)
        self.assertIsNone(self.engine.vehicle_tracker.window)
        self.engine.start();self.engine.state['running']=True
        for i in range(4):self.feed(101+i*.2,.6)
        self.assertFalse(self.begins())
        self.engine.challenge_latched=True
        self.engine.pause();self.engine.start()
        self.assertTrue(self.engine.challenge_latched)
        self.assertFalse(self.engine._eligible_challenge())
        self.assertFalse(self.engine.trigger('death'))

    def test_no_app_can_observe_but_cannot_arm(self):
        self.engine.stop();self.app.ready=False
        self.engine.start_share();self.engine.state['running']=True
        self.assertTrue(self.engine.desired);self.assertFalse(self.engine.output_armed)
        for i in range(7):self.feed(100+i*.2,.2)
        self.assertTrue(self.engine.state['vehicle']['baseline_ready']);self.assertFalse(self.begins())
        with self.assertRaises(RuntimeError):self.engine.start()
        self.app.ready=True
        self.feed(101.5,.2)
        self.assertFalse(self.engine.output_armed);self.assertFalse(self.begins())

    def test_stop_local_feedback_preserves_pure_observation_and_requires_rearm(self):
        for i in range(7):self.feed(100+i*.2,.2)
        self.assertIsNotNone(self.engine._feedback_task)
        self.engine.stop_local_feedback()
        self.assertTrue(self.engine.desired);self.assertTrue(self.engine.share_running)
        self.assertFalse(self.engine.output_armed);self.assertIsNone(self.engine._feedback_task)
        before=len(self.begins())
        for i in range(7):self.feed(102+i*.2,.2)
        self.assertEqual(len(self.begins()),before)
        self.assertTrue(self.engine.state['vehicle']['baseline_ready'])

    def test_normal_gunner_keeps_shared_hud_output_without_local_b(self):
        self.engine.cfg['gunner_receive_only']=False
        now=self.clock
        frame=types.SimpleNamespace(timestamp=now,generation=self.engine.generation,source='mock-gunner')
        self.engine.capture=types.SimpleNamespace(source=frame.source,read=lambda:(frame,''),valid_target=lambda:('',False))
        for i in range(7):
            frame.timestamp=100+i*.2
            self.feed(frame.timestamp,.2)
        self.engine._sync_feedback(self.clock)
        self.assertEqual([task[3]['_event'] for task in self.begins()], ['vehicle_low'])
        self.assertIsNone(self.engine.feedback_policy.b)
        task = self.engine._feedback_task
        self.engine.feedback_policy.observe_b(set(),0,self.clock,frame.source,self.engine.generation)
        self.engine.feedback_engine.observe_b(set(),self.clock,frame.timestamp)
        self.engine._sync_feedback(self.clock)
        self.assertEqual(self.engine._feedback_task, task)


class ReceiverWorkerTests(unittest.TestCase):
    def test_worker_never_constructs_capture_detector_observer_or_reader(self):
        attempts=[]
        def forbidden(*args,**kwargs):attempts.append(True);raise AssertionError('local recognition forbidden')
        modules={name:types.SimpleNamespace(**{klass:forbidden}) for name,klass in (
            ('squad_v2.capture','Capture'),('squad_v2.inference','Detector'),
            ('squad_v2.suppression','SuppressionObserver'),('squad_v2.vehicle_reader','VehicleReader'))}
        cfg=config();cfg.update(suppression_enabled=True,suppression_feedback_enabled=True)
        with patch.dict(sys.modules,modules),patch('squad_v2.engine.SharedVehicleService',FakeShare):
            app=FakeAPP(False);engine=Engine(cfg,app)
            try:
                engine.start_share()
                deadline=time.monotonic()+2
                while time.monotonic()<deadline and not engine.status()['running']:time.sleep(.01)
                self.assertTrue(engine.thread.is_alive());self.assertTrue(engine.status()['model_ready'])
                self.assertTrue(engine.status()['running']);self.assertFalse(engine.status()['capture_ready'])
                self.assertFalse(attempts);self.assertIsNone(engine.capture);self.assertIsNone(engine.detector)
                engine.share.pending=packet(time.monotonic(),.7)
                deadline=time.monotonic()+2
                while time.monotonic()<deadline and engine.state['vehicle']['components']['hull']['ratio']!=.7:time.sleep(.01)
                self.assertEqual(engine.state['vehicle']['components']['hull']['ratio'],.7)
                app.ready=True;engine.start()
                app.ready=False;app.epoch+=1
                deadline=time.monotonic()+2
                while time.monotonic()<deadline and engine.output_armed:time.sleep(.01)
                self.assertFalse(engine.output_armed);self.assertTrue(engine.desired)
                app.ready=True;time.sleep(.05)
                self.assertFalse(engine.output_armed);self.assertFalse(attempts)
            finally:engine.close()


if __name__=='__main__':unittest.main(verbosity=2)
