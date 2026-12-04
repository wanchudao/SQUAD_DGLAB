import copy
import json
import socket
import time
import unittest
import websocket
from squad_v2.config import DEFAULTS
from squad_v2.transport import Standalone

def free_port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]

class ProtocolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg=copy.deepcopy(DEFAULTS);cfg['relay_port']=free_port();cls.cfg=cfg
        cls.client=Standalone(cfg);cls.client.start()
    @classmethod
    def tearDownClass(cls):cls.client.close()
    def pair(self):
        c=self.client;p=websocket.create_connection(f"ws://127.0.0.1:{self.cfg['relay_port']}/{c.client_id}",timeout=1,http_no_proxy=['127.0.0.1'])
        hello=json.loads(p.recv());p.fixture_phone_id=hello['clientId'];p.send(json.dumps(dict(type='bind',clientId=c.client_id,targetId=hello['clientId'],message='DGLAB')))
        self.assertEqual(json.loads(p.recv())['message'],'200')
        resets = [json.loads(p.recv())['message'] for _ in range(4)]
        self.assertEqual(resets, ['clear-1', 'strength-1+2+0', 'clear-2', 'strength-2+2+0'])
        p.send(json.dumps(dict(type='msg',clientId=c.client_id,targetId=hello['clientId'],message='strength-0+0+100+100')))
        for _ in range(100):
            if c.ready:break
            time.sleep(.01)
        self.assertTrue(c.ready);return p
    def messages_for(self,p,seconds):
        messages=[];end=time.monotonic()+seconds
        while time.monotonic()<end:
            p.settimeout(min(.05,max(end-time.monotonic(),.01)))
            try:messages.append(json.loads(p.recv()))
            except websocket.WebSocketTimeoutException:pass
        return messages
    def test_owned_stop_cancels_delayed_and_repeated_waves(self):
        p=self.pair()
        try:
            self.assertTrue(self.client.submit('bleeding',{'strength':10,'duration':2.},'A'))
            self.assertTrue(self.client.stop())
            messages=self.messages_for(p,.4)
            self.assertFalse(any(str(m.get('message','')).startswith('pulse-') for m in messages))
            self.assertTrue(any(m.get('message')=='strength-1+2+0' for m in messages))
        finally:p.close();time.sleep(.1)
    def test_replacement_old_end_cannot_zero_new_action(self):
        p=self.pair()
        try:
            self.client.submit('bleeding',{'strength':10,'duration':.2},'A');self.messages_for(p,.19)
            self.client.submit('death',{'strength':40,'duration':.7},'A')
            messages=self.messages_for(p,.5)
            start=next(i for i,m in enumerate(messages) if m.get('message')=='strength-1+2+40')
            self.assertFalse(any(m.get('message')=='strength-1+2+0' for m in messages[start+1:]))
        finally:self.client.stop();p.close();time.sleep(.1)
    def test_role_hijack_and_unauthorized_controller_rejected(self):
        p=self.pair()
        try:
            c=websocket.create_connection(f"ws://127.0.0.1:{self.cfg['relay_port']}/control?token=invalid",timeout=1,http_no_proxy=['127.0.0.1'])
            self.assertEqual(c.recv(),'');c.close();c.shutdown()
            p.send(json.dumps(dict(type='action',channel='A',strength=100,duration=2,pulse=['0A0A0A0A00000000'])))
            self.assertFalse(any(str(m.get('message','')).startswith('pulse-') for m in self.messages_for(p,.2)))
        finally:p.close();time.sleep(.1)
    def test_unpaired_submit_reports_failure(self):
        self.assertFalse(self.client.submit('bleeding',{'strength':10,'duration':2.},'A'))
    def test_selected_template_reaches_virtual_phone_and_stop_clears_it(self):
        from squad_v2.waveforms import catalog
        p=self.pair()
        try:
            self.assertTrue(self.client.submit('bleeding',{'strength':12,'duration':2.,'waveform':'official_tease2'},'A'))
            messages=self.messages_for(p,.35)
            pulse=next(m['message'] for m in messages if str(m.get('message','')).startswith('pulse-A:'))
            self.assertEqual(json.loads(pulse[len('pulse-A:'):]),catalog()['official_tease2']['pulse'][:10])
            self.assertTrue(any(m.get('message')=='strength-1+2+12' for m in messages))
            self.client.stop()
            self.assertFalse(any(str(m.get('message','')).startswith('pulse-') for m in self.messages_for(p,.25)))
        finally:self.client.stop();p.close();time.sleep(.1)

if __name__=='__main__':unittest.main()
