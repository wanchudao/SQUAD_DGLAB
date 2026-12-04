"""Behavior regressions. Fake frames/virtual phone only; no game or real device."""
import copy
import json
import logging
from pathlib import Path
import tempfile
import time
import unittest
import numpy as np
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import Mock,patch
from squad_v2.config import DEFAULTS,load,validate
from squad_v2.capture import Capture
from squad_v2.engine import Engine
from squad_v2.inference import Detector
from squad_v2.plugin import HostTransport,host_config
from squad_v2.gui import Desktop
from test_engine import Transport,CaptureFixture,DetectorFixture,until
import test_protocol as protocol_fixtures


class MigrationTest(unittest.TestCase):
    def test_cpu_configuration_is_backed_up_once_and_preserves_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings.json';old=copy.deepcopy(DEFAULTS)
            old.update(schema_version=2,backend='cpu',preview=False)
            old.pop('death_mode');old['events']['death']['strength']=123
            raw=json.dumps(old,ensure_ascii=False);path.write_text(raw,encoding='utf-8')
            result=load(path);self.assertEqual(result['backend'],'directml');self.assertEqual(result['death_mode'],'timed')
            self.assertEqual(result['schema_version'],7);self.assertFalse(result['preview'])
            self.assertEqual(result['events']['death']['strength'],123)
            backups=list(Path(temp).glob('*.backup.*.json'));self.assertEqual(len(backups),1)
            self.assertEqual(backups[0].read_text(encoding='utf-8'),raw)
            load(path);self.assertEqual(len(list(Path(temp).glob('*.backup.*.json'))),1)
    def test_cpu_and_unimplemented_modes_are_rejected_before_model_load(self):
        with self.assertRaises(ValueError):Detector(Path('nonexistent.onnx'),'cpu')
        for field,value in [('backend','cpu'),('death_mode','until_revive')]:
            cfg=copy.deepcopy(DEFAULTS);cfg[field]=value
            with self.assertRaises(ValueError):validate(cfg)
        self.assertEqual(host_config({'backend':'cpu'})['backend'],'directml')
        with self.assertRaises(ValueError):host_config({'death_mode':'challenge'})
    def test_invalid_old_settings_are_not_rewritten(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings.json';old=copy.deepcopy(DEFAULTS);old.update(schema_version=2,backend='cpu')
            old['events']['death']['strength']=201;raw=json.dumps(old);path.write_text(raw)
            with self.assertRaises(ValueError):load(path)
            self.assertEqual(path.read_text(),raw)


class CapturePolicyTest(unittest.TestCase):
    def test_background_window_valid_but_minimized_and_replaced_are_not(self):
        target={'hwnd':123,'pid':8,'process':'game','title':'game'}
        with patch('squad_v2.capture.win32.find_window',return_value=target):
            cap=Capture(dict(capture_mode='window',window_process='game',window_title='game'),0)
        info=dict(cap.target,minimized=False)
        with patch('squad_v2.capture.win32.window_info',return_value=info),patch('squad_v2.capture.win32.foreground',return_value=456):
            self.assertEqual(cap.valid_target(),('',False))
            cap.monitor={'rect':(0,0,1920,1080)}
            self.assertIn('前台',cap.valid_target()[0]);cap.monitor=None
            info['minimized']=True;self.assertIn('最小化',cap.valid_target()[0])
            info['pid']=9;self.assertTrue(cap.valid_target()[1])

class FunctionalSettingsTest(unittest.TestCase):
    def test_hidden_settings_have_only_gpu_and_two_death_modes(self):
        root=tk.Tk();root.withdraw()
        try:
            window=SimpleNamespace(cfg=copy.deepcopy(DEFAULTS),apply_settings=Mock())
            with patch('squad_v2.gui.win32.adapters',return_value=[]):Desktop.build_settings(window,ttk.Frame(root))
            self.assertEqual(len(window.death_combo['values']),2)
            self.assertNotIn('F8',' '.join(window.death_combo['values']))
            window.death_mode.set('一次也不能死（需重启软件清除）');root.update_idletasks()
            self.assertEqual(str(window.death_duration_entry['state']),'disabled')
            self.assertEqual(window.backend.get(),'显卡 DirectML')
        finally:root.destroy()


class ChallengeTest(unittest.TestCase):
    def setUp(self):
        CaptureFixture.foreground=True;CaptureFixture.identity_changed=False;CaptureFixture.instances=[]
        DetectorFixture.gate=None;DetectorFixture.entered=None;DetectorFixture.failed_for=None
        self.cfg=copy.deepcopy(DEFAULTS);self.cfg.update(death_mode='challenge',frame_interval=.1)
        self.cfg['events']['bleeding']['enabled'] = False
        self.transport=Transport()
        self.p1=patch('squad_v2.inference.Detector',DetectorFixture);self.p2=patch('squad_v2.capture.Capture',CaptureFixture)
        self.p1.start();self.p2.start();self.engine=Engine(self.cfg,self.transport)
        until(lambda:self.engine.status()['model_ready']);self.engine.start();until(lambda:self.engine.status()['running'])
    def tearDown(self):self.engine.close();self.p2.stop();self.p1.stop()
    def latch(self):
        self.assertTrue(self.engine.trigger('death'));until(lambda:bool(self.transport.begins))
    def test_pause_stop_settings_disconnect_do_not_clear_and_mode_is_locked(self):
        self.latch();self.engine.pause();self.assertTrue(self.engine.challenge_latched)
        count=len(self.transport.begins);time.sleep(.25);self.assertEqual(len(self.transport.begins),count)
        self.engine.start();until(lambda:len(self.transport.begins)>count)
        self.engine.stop();self.assertTrue(self.engine.status()['challenge_latched'])
        cfg=copy.deepcopy(self.cfg);cfg['events']['death']['strength']=50;self.engine.configure(cfg)
        self.assertTrue(self.engine.challenge_latched)
        cfg['death_mode']='timed'
        with self.assertRaises(ValueError):self.engine.configure(cfg)
        self.engine.start();until(lambda:self.engine.status()['running'])
        self.transport.ready=False;self.transport.epoch+=1;until(lambda:not self.engine.desired)
        self.assertTrue(self.engine.challenge_latched);self.transport.ready=True;time.sleep(.25)
        self.assertFalse(self.engine.desired)
    def test_background_normal_frames_do_not_release_challenge_and_renew_uses_same_task(self):
        self.latch();task=self.transport.begins[-1];CaptureFixture.foreground=False
        until(lambda:len(self.transport.renews)>=2)
        self.assertTrue(self.engine.status()['running']);self.assertTrue(self.engine.challenge_latched)
        self.assertEqual(self.transport.begins,[task]);self.assertEqual(set(self.transport.renews),{task})
        self.assertFalse(self.engine.trigger('bleeding'))
    def test_only_new_engine_starts_a_fresh_challenge(self):
        self.latch();self.engine.close();self.assertTrue(self.engine.challenge_latched)
        self.engine=Engine(self.cfg,self.transport);until(lambda:self.engine.status()['model_ready'])
        self.assertFalse(self.engine.status()['challenge_latched'])
    def test_stale_frames_cancel_lease_and_do_not_resume_until_fresh(self):
        self.latch();capture=self.engine.capture
        frame,_=capture.read();stale=type(frame)(frame.pixels,time.monotonic()-2,frame.generation,frame.source)
        stops = self.transport.stops
        with patch.object(capture,'read',return_value=(stale,'')):
            until(lambda:self.transport.stops>stops);count=len(self.transport.begins);time.sleep(.3)
            self.assertEqual(len(self.transport.begins),count);self.assertTrue(self.engine.challenge_latched)
        until(lambda:len(self.transport.begins)>count)
    def test_observed_incap_then_continuous_black_latches_challenge(self):
        capture=self.engine.capture
        def black_frame():
            from squad_v2.capture import Frame
            return Frame(np.zeros((240,320,3),np.uint8),time.monotonic(),self.engine.generation,'window'),''
        with self.engine.lock:self.engine.rules.observe({'incap'},.1,time.monotonic())
        with patch.object(capture,'read',side_effect=black_frame):
            until(lambda:self.engine.challenge_latched,timeout=4)
            until(lambda:bool(self.transport.begins))


class SDKContractTest(unittest.TestCase):
    def test_trigger_only_uses_documented_sdk_fields_and_percent_limits(self):
        messages=[];host=HostTransport(Mock(send=lambda raw:messages.append(json.loads(raw))))
        host.ready=True;host.data={'death_preset':'example','death_delta_pct':100}
        self.assertTrue(host.submit('death',{'duration':5},'both'))
        message=messages[-1]
        self.assertEqual(message['delta_pct'],100)
        self.assertLessEqual(set(message),{'op','action','delta_pct','strength_mode','duration_s','preset','channel','label','username'})
        self.assertNotIn('event_id',message)
        with self.assertRaises(ValueError):host_config({'death_delta_pct':200})


class LeaseProtocolTest(unittest.TestCase):
    setUpClass=classmethod(protocol_fixtures.ProtocolTest.setUpClass.__func__)
    tearDownClass=classmethod(protocol_fixtures.ProtocolTest.tearDownClass.__func__)
    pair=protocol_fixtures.ProtocolTest.pair
    messages_for=protocol_fixtures.ProtocolTest.messages_for
    def test_continuous_renewal_does_not_restart_phase_and_lost_lease_expires(self):
        import uuid
        from squad_v2.waveforms import pulse_for
        phone=self.pair();task=uuid.uuid4().hex;profile={'strength':200,'duration':5,'waveform':'death'}
        try:
            self.assertTrue(self.client.continuous_begin(task,4,profile,'both'))
            messages=[]
            for _ in range(8):
                messages+=self.messages_for(phone,.18)
                self.assertTrue(self.client.continuous_renew(task,4))
            self.assertEqual(sum(m.get('message')=='clear-1' for m in messages),1)
            expected = pulse_for('death', profile)
            packets = [json.loads(m['message'].split(':', 1)[1]) for m in messages
                       if str(m.get('message', '')).startswith('pulse-A:')]
            self.assertEqual(packets, [expected[:10], expected[10:]])
            self.assertIn('strength-1+2+100',[m.get('message') for m in messages])
            self.assertEqual(self.client.last_effective,{'A':100,'B':100})
            expired=self.messages_for(phone,.8)
            self.assertIn('strength-1+2+0',[m.get('message') for m in expired])
            self.assertFalse(self.client.continuous_renew(task,4))
            self.assertFalse(self.client.continuous_begin(task,4,profile,'both'))
        finally:self.client.stop();phone.close();time.sleep(.1)
    def test_zero_200_and_out_of_range_strengths_and_relay_log_rotation(self):
        phone=self.pair()
        try:
            self.assertTrue(self.client.submit('bleeding',{'strength':0,'duration':.2},'A'))
            self.assertIn('strength-1+2+0',[m.get('message') for m in self.messages_for(phone,.2)])
            self.assertTrue(self.client.submit('death',{'strength':200,'duration':.2},'A'))
            self.assertIn('strength-1+2+100',[m.get('message') for m in self.messages_for(phone,.2)])
            self.assertFalse(self.client.submit('death',{'strength':201,'duration':.2},'A'))
            handler=self.client.log;self.assertEqual(handler.maxBytes,5*1024*1024);self.assertEqual(handler.backupCount,4)
            handler.maxBytes=128
            for _ in range(12):self.client.relay_logger.warning('轮换检查 token=NOT_A_REAL_TOKEN '+'x'*80)
            handler.flush();path=Path(handler.baseFilename)
            files=list(path.parent.glob('relay.log*'));self.assertLessEqual(len(files),5);self.assertGreater(len(files),1)
            self.assertNotIn('NOT_A_REAL_TOKEN',''.join(p.read_text(encoding='utf-8') for p in files))
            handler.maxBytes=5*1024*1024
        finally:self.client.stop();phone.close();time.sleep(.1)
    def test_cancel_and_stop_reject_old_messages_and_unequal_caps(self):
        import uuid
        phone=self.pair();task=uuid.uuid4().hex
        try:
            phone.send(json.dumps(dict(type='msg',clientId=self.client.client_id,targetId=phone.fixture_phone_id,message='strength-0+0+80+120')))
            until(lambda:self.client.caps=={'A':80,'B':120})
            self.assertTrue(self.client.continuous_begin(task,9,{'strength':200,'duration':5},'both'))
            self.messages_for(phone,.25);self.assertEqual(self.client.last_effective,{'A':80,'B':120})
            old_epoch=self.client.control_epoch
            self.assertTrue(self.client.continuous_cancel(task,9))
            self.assertFalse(self.client.continuous_renew(task,9))
            raw=dict(type='continuous_begin',task_id=task,generation=9,lease_ms=600,channel='A',strength=200,pulse=['0A0A0A0A00000000'],session_id=self.client.session_id,control_epoch=old_epoch,request_id='old')
            self.client.ws.send(json.dumps(raw))
            messages=self.messages_for(phone,.4)
            self.assertFalse(any(str(m.get('message','')).startswith('pulse-') for m in messages))
            self.assertTrue(self.client.stop())
        finally:self.client.stop();phone.close();time.sleep(.1)


if __name__=='__main__':unittest.main()
