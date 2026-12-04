"""Exercise the host startup handshake without network, capture, or a device."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from squad_v2 import plugin


class FakeSocket:
    def __init__(self, messages, before_receive=None):
        self.messages=iter(messages);self.sent=[];self.before_receive=before_receive;self.closed=False
    def send(self, raw): self.sent.append(json.loads(raw))
    def recv(self):
        message=next(self.messages)
        if self.before_receive:self.before_receive(message)
        return json.dumps(message)
    def close(self):self.closed=True


class FakeEngine:
    instances=[]
    initial_model_ready=True
    def __init__(self,cfg,transport):
        self.cfg=cfg;self.transport=transport;self.starts=0;self.closed=False
        self.lock=threading.RLock();self.state={'error':''};self.model_ready=self.initial_model_ready
        self.__class__.instances.append(self)
    def status(self):
        return dict(model_ready=self.model_ready,status='测试',error='',source='',device='',latency_ms=None,
                    capture_ready=False,suppression={},vehicle={})
    def start(self):
        if not self.model_ready: raise RuntimeError('model not ready')
        observer=self.cfg['operation_mode']=='vehicle' and self.cfg['vehicle']['feedback_enabled'] is False
        if not self.transport.ready and not observer: raise RuntimeError('device not ready')
        self.starts+=1
    def configure(self,cfg):self.cfg=cfg
    def pause(self):pass
    def close(self):self.closed=True


class VehicleHostStartTests(unittest.TestCase):
    def run_host(self,messages,model_ready=True,before_receive=None):
        FakeEngine.instances=[];FakeEngine.initial_model_ready=model_ready
        sock=FakeSocket(messages,before_receive)
        with tempfile.TemporaryDirectory() as d, \
             patch.dict(os.environ,{'DGHUB_HOST':'127.0.0.1','DGHUB_PORT':'12345','DGHUB_TOKEN':'test'},clear=False), \
             patch.object(plugin.websocket,'create_connection',return_value=sock), \
             patch('squad_v2.engine.Engine',FakeEngine), \
             patch.object(plugin,'event_log'), patch.object(plugin,'user_dir',return_value=Path(d)):
            plugin.run()
        self.assertTrue(sock.closed);self.assertEqual(len(FakeEngine.instances),1)
        engine=FakeEngine.instances[0];self.assertTrue(engine.closed)
        return engine,sock
    @staticmethod
    def init(mode):
        return [{'op':'hello_ack','accepted':True},
                {'op':'config','data':{'run_enabled':True,'operation_mode':mode}}]
    def test_infantry_without_device_waits(self):
        engine,_=self.run_host(self.init('infantry')+[{'op':'stop'}])
        self.assertEqual(engine.starts,0)
    def test_vehicle_observation_without_device_starts_once(self):
        engine,_=self.run_host(self.init('vehicle')+[{'op':'ping'},{'op':'stop'}])
        self.assertEqual(engine.starts,1)
    def test_vehicle_waits_until_model_ready(self):
        def ready(message):
            if message.get('t')==2:FakeEngine.instances[0].model_ready=True
        engine,_=self.run_host(self.init('vehicle')+[{'op':'ping','t':1},{'op':'ping','t':2},{'op':'stop'}],False,ready)
        self.assertEqual(engine.starts,1)
    def test_infantry_starts_after_device_ready(self):
        engine,_=self.run_host(self.init('infantry')+[{'op':'device_info','connected':True},{'op':'ping'},{'op':'stop'}])
        self.assertEqual(engine.starts,1)
    def test_infantry_waits_for_both_model_and_device(self):
        def ready(message):
            if message.get('t')==2:FakeEngine.instances[0].model_ready=True
        engine,_=self.run_host(self.init('infantry')+[{'op':'device_info','connected':True},{'op':'ping','t':1},{'op':'ping','t':2},{'op':'stop'}],False,ready)
        self.assertEqual(engine.starts,1)
    def test_mode_switch_requires_explicit_restart(self):
        messages=self.init('vehicle')+[{'op':'config_changed','key':'operation_mode','value':'infantry'},
                    {'op':'device_info','connected':True},{'op':'ping'},
                    {'op':'config_changed','key':'run_enabled','value':True},{'op':'stop'}]
        engine,sock=self.run_host(messages)
        self.assertEqual(engine.starts,2)
        self.assertTrue(any(x.get('op')=='set_config' and x.get('key')=='run_enabled' and x.get('value') is False for x in sock.sent))

if __name__=='__main__':unittest.main()
