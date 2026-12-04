"""Thunder relay contract using private Node and a local simulated APP socket."""
import json
import time
import unittest
import uuid
from tests_v2 import test_protocol as protocol
from squad_v2.waveforms import catalog


class ThunderProtocolTest(unittest.TestCase):
    setUpClass=classmethod(protocol.ProtocolTest.setUpClass.__func__)
    tearDownClass=classmethod(protocol.ProtocolTest.tearDownClass.__func__)
    pair=protocol.ProtocolTest.pair
    messages_for=protocol.ProtocolTest.messages_for

    def test_long_pulse_transmits_ordered_chunks_and_cancels_pending_packets(self):
        phone=self.pair()
        frames=['0A0B0C0D'+f'{i % 101:02X}'*4 for i in range(3000)]
        try:
            self.assertTrue(self.client.request(dict(type='action',channel='B',strength=25,duration=5,pulse=frames)))
            messages=[m.get('message','') for m in self.messages_for(phone,1.35)]
            pulses=[json.loads(m.split(':',1)[1]) for m in messages if m.startswith('pulse-B:')]
            self.assertEqual(pulses,[frames[:10],frames[10:20]])
            self.assertTrue(self.client.stop())
            stopped=[m.get('message','') for m in self.messages_for(phone,1.05)]
            self.assertIn('strength-2+2+0',stopped)
            self.assertFalse(any(m.startswith('pulse-') for m in stopped))
        finally:
            self.client.stop();phone.close();time.sleep(.1)

    def test_medium_pulse_preserves_all_frames_across_chunks_and_repeat(self):
        phone = self.pair()
        frames = ['0A0B0C0D' + f'{i:02X}' * 4 for i in range(12)]
        try:
            self.assertTrue(self.client.request(dict(type='action', channel='A', strength=25, duration=5, pulse=frames)))
            messages = [m.get('message', '') for m in self.messages_for(phone, 2.55)]
            pulses = [json.loads(m.split(':', 1)[1]) for m in messages if m.startswith('pulse-A:')]
            self.assertEqual(pulses[:4], [frames[:10], frames[10:]] * 2)
            self.assertTrue(self.client.stop())
            remaining = [m.get('message', '') for m in self.messages_for(phone, .3)]
            self.assertIn('strength-1+2+0', remaining)
            self.assertFalse(any(m.startswith('pulse-') for m in remaining))
        finally:
            self.client.stop()
            phone.close()
            time.sleep(.1)

    def test_abrupt_app_loss_limits_prebuffer_and_repair_clears_both_channels(self):
        phone = self.pair()
        next_phone = None
        task = uuid.uuid4().hex
        frames = ['0A0B0C0D' + f'{i:02X}' * 4 for i in range(100)]
        try:
            self.assertTrue(self.client.arm_output())
            self.assertTrue(self.client.request(dict(type='continuous_begin', task_id=task, generation=4,
                lease_ms=600, envelope=True, channel='both', strength=25, pulse=frames)))
            messages = [m.get('message', '') for m in self.messages_for(phone, .25)]
            for channel in ('A', 'B'):
                pulses = [json.loads(m.split(':', 1)[1]) for m in messages if m.startswith(f'pulse-{channel}:')]
                self.assertEqual(pulses, [frames[:10]])
            phone.shutdown()
            deadline = time.monotonic() + 2
            while self.client.ready and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(self.client.ready)
            next_phone = self.pair()
            self.assertFalse(self.client.continuous_renew(task, 4))
            messages = [m.get('message', '') for m in self.messages_for(next_phone, .3)]
            self.assertFalse(any(m.startswith(('pulse-', 'strength-')) for m in messages))
        finally:
            self.client.stop()
            phone.close()
            if next_phone is not None:
                next_phone.close()
            time.sleep(.1)

    def test_relay_rejects_invalid_normalized_frequency_or_amplitude(self):
        phone=self.pair()
        try:
            for malformed in ('000A0A0A64646464','F10A0A0A64646464','0A0A0A0A65000000'):
                with self.subTest(malformed=malformed):
                    self.assertFalse(self.client.request(dict(type='action',channel='A',strength=25,duration=1,pulse=[malformed])))
            messages=[m.get('message','') for m in self.messages_for(phone,.3)]
            self.assertFalse(any(m.startswith('pulse-') for m in messages))
        finally:
            self.client.stop();phone.close();time.sleep(.1)

    def test_envelope_strength_updates_preserve_pulse_bytes_and_phase(self):
        phone=self.pair();task=uuid.uuid4().hex;generation=6
        profile={'strength':60,'waveform':'official_tease2','_event':'suppression'}
        try:
            self.assertTrue(self.client.continuous_begin(task,generation,profile,'A'))
            first=[m.get('message','') for m in self.messages_for(phone,.3)]
            self.assertIn('strength-1+2+60',first)
            pulse=next(m for m in first if m.startswith('pulse-A:'))
            self.assertEqual(json.loads(pulse.split(':',1)[1]),catalog()['official_tease2']['pulse'][:10])
            self.assertTrue(self.client.continuous_update(task,generation,30))
            self.assertTrue(self.client.continuous_update(task,generation,15))
            updated=[m.get('message','') for m in self.messages_for(phone,.2)]
            self.assertIn('strength-1+2+30',updated)
            self.assertIn('strength-1+2+15',updated)
            self.assertFalse(any(m=='clear-1' or m.startswith('pulse-') for m in updated))
            self.assertTrue(self.client.continuous_cancel(task,generation))
            self.assertFalse(self.client.continuous_update(task,generation,60))
        finally:
            self.client.stop();phone.close();time.sleep(.1)

    def test_thunder_waveform_renew_cancel_and_no_resurrection(self):
        p=self.pair();task=uuid.uuid4().hex;gen=3
        profile={'strength':37,'waveform':'official_tease2','_event':'suppression'}
        try:
            self.assertTrue(self.client.continuous_begin(task,gen,profile,'A'))
            first=self.messages_for(p,.25)
            pulse=next(m['message'] for m in first if str(m.get('message','')).startswith('pulse-A:'))
            self.assertEqual(json.loads(pulse[len('pulse-A:'):]),catalog()['official_tease2']['pulse'][:10])
            self.assertTrue(any(m.get('message')=='strength-1+2+37' for m in first))
            for _ in range(2):
                self.assertTrue(self.client.continuous_renew(task,gen))
                after=self.messages_for(p,.2)
                self.assertFalse(any(m.get('message') in ('clear-1','strength-1+2+0','strength-1+2+37') for m in after))
            self.assertTrue(self.client.continuous_cancel(task,gen))
            self.assertFalse(self.client.continuous_renew(task,gen))
            final=self.messages_for(p,.4)
            self.assertTrue(any(m.get('message')=='strength-1+2+0' for m in final))
            self.assertFalse(any(str(m.get('message','')).startswith('pulse-') for m in final))
        finally:self.client.stop();p.close();time.sleep(.1)

    def test_old_timed_end_cannot_clear_new_thunder(self):
        p=self.pair();task=uuid.uuid4().hex;gen=4
        try:
            self.assertTrue(self.client.submit('bleeding',{'strength':12,'duration':.3,'waveform':'bleeding'},'A'))
            self.messages_for(p,.2)
            self.assertTrue(self.client.continuous_begin(task,gen,{'strength':37,'waveform':'official_tease2','_event':'suppression'},'A'))
            messages=self.messages_for(p,.28)
            self.assertTrue(self.client.continuous_renew(task,gen))
            messages+=self.messages_for(p,.22)
            start=next(i for i,m in enumerate(messages) if m.get('message')=='strength-1+2+37')
            self.assertFalse(any(m.get('message') in ('clear-1','strength-1+2+0') for m in messages[start+1:]))
            self.assertTrue(any(str(m.get('message','')).startswith('pulse-A:') for m in messages[start:]))
        finally:self.client.stop();p.close();time.sleep(.1)

    def test_thunder_both_channels_respect_distinct_caps(self):
        p=self.pair();task=uuid.uuid4().hex;gen=5
        try:
            p.send(json.dumps(dict(type='msg',clientId=self.client.client_id,targetId=p.fixture_phone_id,
                                   message='strength-0+0+23+61')))
            end=time.monotonic()+1
            while self.client.caps!={'A':23,'B':61} and time.monotonic()<end:time.sleep(.01)
            self.assertEqual(self.client.caps,{'A':23,'B':61})
            self.assertTrue(self.client.continuous_begin(task,gen,{'strength':80,'waveform':'official_tease2','_event':'suppression'},'both'))
            messages=self.messages_for(p,.3)
            values=[m.get('message') for m in messages]
            self.assertIn('strength-1+2+23',values);self.assertIn('strength-2+2+61',values)
            for channel in ('A','B'):
                pulse=next(m for m in values if isinstance(m,str) and m.startswith(f'pulse-{channel}:'))
                self.assertEqual(json.loads(pulse.split(':',1)[1]),catalog()['official_tease2']['pulse'][:10])
        finally:self.client.stop();p.close();time.sleep(.1)

if __name__=='__main__':unittest.main()
