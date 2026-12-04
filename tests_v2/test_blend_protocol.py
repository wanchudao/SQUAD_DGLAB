"""Local Node and virtual APP check: commands observed, no device execution claimed."""
import json
import time
import unittest
import uuid
import websocket
from tests_v2 import test_protocol as protocol
from squad_v2.feedback_policy import FeedbackPolicy
from squad_v2.waveforms import catalog

class BlendProtocolTest(unittest.TestCase):
    setUpClass=classmethod(protocol.ProtocolTest.setUpClass.__func__)
    tearDownClass=classmethod(protocol.ProtocolTest.tearDownClass.__func__)
    pair=protocol.ProtocolTest.pair
    messages_for=protocol.ProtocolTest.messages_for

    def test_max_caps_and_switch_to_bleeding_then_stop(self):
        p=self.pair(); gen=12; first=uuid.uuid4().hex; second=uuid.uuid4().hex
        try:
            p.send(json.dumps(dict(type='msg',clientId=self.client.client_id,targetId=p.fixture_phone_id,message='strength-0+0+23+61')))
            end=time.monotonic()+1
            while self.client.caps!={'A':23,'B':61} and time.monotonic()<end: time.sleep(.01)
            self.assertEqual(self.client.caps,{'A':23,'B':61})
            policy=FeedbackPolicy(.2,'max')
            policy.observe_b([],0,10,'game',1)
            policy.set_suppression(dict(state='present',raw_state='present',score=.99),10,'game',1,dict(strength=30,waveform='official_tease2',duration=2))
            policy.offer_timed('bleeding',dict(strength=200,waveform='bleeding',duration=5),10)
            blend=policy.select(10,1,'game')['profile']
            self.assertEqual((blend['strength'],blend['waveform']),(200,'official_tease2'))
            self.assertTrue(self.client.continuous_begin(first,gen,blend,'both'))
            before=self.messages_for(p,.3)
            values=[m.get('message') for m in before]
            self.assertIn('strength-1+2+23',values); self.assertIn('strength-2+2+61',values)
            for channel in ('A','B'):
                pulse=next(v for v in values if isinstance(v,str) and v.startswith('pulse-'+channel+':'))
                self.assertEqual(json.loads(pulse.split(':',1)[1]),catalog()['official_tease2']['pulse'][:10])
            policy.set_suppression(dict(state='uncertain',raw_state='uncertain',score=.3),10.1,'game',1,dict(strength=30,waveform='official_tease2',duration=2))
            fallback=policy.select(10.1,1,'game')['profile']
            self.assertEqual((fallback['strength'],fallback['waveform']),(200,'bleeding'))
            self.assertTrue(self.client.continuous_cancel(first,gen))
            self.assertTrue(self.client.continuous_begin(second,gen,fallback,'both'))
            self.assertFalse(self.client.continuous_renew(first,gen))
            observed=[]; started=time.monotonic(); deadline=started+.35
            while time.monotonic()<deadline:
                p.settimeout(min(.05,max(deadline-time.monotonic(),.01)))
                try:
                    message=json.loads(p.recv()).get('message')
                    observed.append((round((time.monotonic()-started)*1000,1),message))
                except websocket.WebSocketTimeoutException: pass
            values=[v for _,v in observed]
            print('\nvirtual APP switch received (ms):', [(ms, v.split(':',1)[0] if isinstance(v,str) else v) for ms,v in observed])
            self.assertIn('clear-1',values); self.assertIn('clear-2',values)
            self.assertIn('strength-1+2+23',values); self.assertIn('strength-2+2+61',values)
            for channel in ('A','B'):
                pulse=next(v for v in values if isinstance(v,str) and v.startswith('pulse-'+channel+':'))
                self.assertEqual(json.loads(pulse.split(':',1)[1]),catalog()['bleeding']['pulse'][:10])
            self.assertTrue(self.client.stop())
            self.assertFalse(self.client.continuous_renew(second,gen))
            self.assertFalse(any(str(m.get('message','')).startswith('pulse-') for m in self.messages_for(p,.3)))
        finally:
            self.client.stop();p.close();time.sleep(.1)

if __name__=='__main__': unittest.main()
