import asyncio, copy, json, pathlib, sys, tempfile, threading, time, unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from squad_v2 import config
from squad_v2.vehicle_share import PROTOCOL_VERSION, SharedVehicleService

def obs(ratio=.5):
    p={'present':True,'readable':True,'feedback_eligible':True,'ratio':ratio,'kind':'bar','reason':'test'}
    return {'hud_valid':True,'components':{n:dict(p) for n in ('hull','ammo','turret','engine','mobility')}}
def cfg(role,port=8766):
    c=copy.deepcopy(config.DEFAULTS);c['vehicle_role']=role;c['vehicle_share'].update(enabled=True,port=port,peer_address='127.0.0.1',pair_code='test-secret');return c

def wait_until(fn, sec=3):
    end=time.monotonic()+sec
    while time.monotonic()<end:
        v=fn()
        if v:return v
        time.sleep(.015)
    return None

class ProtocolTest(unittest.TestCase):
    def test_memory_only_secret(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'settings.json';c=cfg('gunner');config.save(c,p)
            self.assertNotIn('test-secret',p.read_text(encoding='utf-8'));self.assertEqual(c['vehicle_share']['pair_code'],'test-secret')
            self.assertEqual(config.load(p)['vehicle_share']['pair_code'],'')
    def test_repeated_old_out_of_order_and_generation(self):
        s=SharedVehicleService(cfg('driver'));t=time.monotonic()-.1
        s.publish(obs(),t,'capture-A',4);first=s.status();self.assertEqual(first['seq'],1)
        s.publish(obs(.8),t,'capture-A',4);s.publish(obs(.8),t-.01,'capture-A',4)
        s.publish(obs(.8),t+.01,'capture-A',3);s.publish(obs(.8),t+.01,'capture-B',4)
        self.assertEqual(s.status()['seq'],1)
        s.publish(obs(.8),t+.02,'capture-B',5);self.assertEqual(s.status()['seq'],2);self.assertEqual(s.status()['generation'],1)
        self.assertEqual(s._latest['source'],'capture-B')
        s.publish(obs(),t+.03,'capture-A',4);self.assertEqual(s.status()['seq'],2)
        s.publish({'hud_valid':False},t+.04,'capture-B',5);self.assertIsNone(s._latest)
        before=s.status()['generation'];s.reset_vehicle();self.assertEqual(s.status()['generation'],before+1)
        self.assertNotIn('pair_code',repr(s.status()));self.assertNotIn('token',repr(s.status()))
    def _mock(self, messages, delay=0, *, welcome_version=PROTOCOL_VERSION,
              require_version=False, on_invalidation=None):
        ready=threading.Event();stop=threading.Event();box={}
        async def handler(ws):
            hello=json.loads(await ws.recv());box['version']=hello.get('protocol_version')
            if require_version and box['version'] != welcome_version:
                await ws.close(code=1008)
                return
            await ws.send(json.dumps({'type':'welcome','protocol_version':welcome_version,'token':'hidden','session':'s1'}))
            for msg in messages:
                await ws.recv()
                if delay:await asyncio.sleep(delay)
                try: await ws.send(json.dumps(msg))
                except Exception: return
            await asyncio.sleep(1.5)
        async def run():
            async with serve(handler,'127.0.0.1',0) as server:
                box['port']=server.sockets[0].getsockname()[1];ready.set()
                while not stop.is_set():await asyncio.sleep(.03)
        thread=threading.Thread(target=lambda:asyncio.run(run()),daemon=True);thread.start();self.assertTrue(ready.wait(2))
        s = SharedVehicleService(cfg('gunner', box['port']))
        if on_invalidation is not None:
            s.on_remote_invalidation = lambda: on_invalidation(s)
        s.start()
        return s,box,stop,thread
    def _msg(self,seq=1,age=0,session='s1',valid=True,version=PROTOCOL_VERSION,ratio=.5,generation=2):
        return {'type':'snapshot','protocol_version':version,'session':session,'seq':seq,'generation':generation,'valid':valid,'source':'capture-A','source_age':age,'result':obs(ratio)}
    def test_duplicate_and_older_sequence_do_not_renew(self):
        s,box,stop,thread=self._mock([self._msg(2),self._msg(2,ratio=.8),self._msg(1,ratio=.9)])
        try:
            one=wait_until(lambda:s.poll(time.monotonic()));self.assertIsNotNone(one);self.assertEqual(one['result']['components']['hull']['ratio'],.5)
            time.sleep(.55);self.assertIsNone(s.poll(time.monotonic()));self.assertEqual(s.status()['seq'],2);self.assertEqual(box['version'],PROTOCOL_VERSION)
        finally:s.close();stop.set();thread.join(3)
    def test_stale_and_delayed_responses_rejected(self):
        for age,delay in ((1.01,0),(.4,.7)):
            s,box,stop,thread=self._mock([self._msg(age=age)],delay)
            try:
                time.sleep(delay+.4);self.assertIsNone(s.poll(time.monotonic()))
            finally:s.close();stop.set();thread.join(3)
    def test_old_session_and_incompatible_version_disconnect(self):
        for message in (self._msg(session='old'),self._msg(version=1),self._msg(valid=False)):
            s,box,stop,thread=self._mock([message])
            try:
                time.sleep(.45);self.assertIsNone(s.poll(time.monotonic()))
                if message['valid']:self.assertFalse(s.status()['connected'])
            finally:s.close();stop.set();thread.join(3)
    def test_driver_rejects_legacy_gunner_and_distinguishes_pair_code_and_busy(self):
        service = SharedVehicleService(cfg('driver', 0))
        service.start()
        code = service.pairing_info()['pair_code']

        async def check(uri):
            for version, pair, close_code, error in (
                (1, code, 4406, 'protocol_mismatch'),
                (PROTOCOL_VERSION, 'wrong-code', 4401, 'pair_code_rejected'),
            ):
                async with connect(uri) as ws:
                    await ws.send(json.dumps({'type': 'hello', 'pair_code': pair, 'protocol_version': version}))
                    with self.assertRaises(ConnectionClosed) as rejected:
                        await ws.recv()
                    self.assertEqual(rejected.exception.rcvd.code, close_code)
                self.assertFalse(service.status()['connected'])
                self.assertEqual(service.status()['error'], error)
                self.assertTrue(await asyncio.to_thread(wait_until, lambda: service._socket is None))

            service.publish(obs(), time.monotonic(), 'capture-A', 0)
            async with connect(uri) as active:
                await active.send(json.dumps({'type': 'hello', 'pair_code': code, 'protocol_version': PROTOCOL_VERSION}))
                welcome = json.loads(await active.recv())
                self.assertEqual(welcome['protocol_version'], PROTOCOL_VERSION)
                self.assertTrue(service.status()['connected'])
                self.assertEqual(service.status()['error'], '')
                self.assertIsNone(service.status()['data_age'])
                request = json.dumps({'type': 'snapshot', 'token': welcome['token'],
                                      'protocol_version': PROTOCOL_VERSION})
                await active.send(request)
                self.assertFalse(json.loads(await active.recv())['valid'])
                service.publish(obs(), time.monotonic(), 'capture-A', 0)
                await active.send(request)
                self.assertTrue(json.loads(await active.recv())['valid'])
                self.assertIsNotNone(service.status()['data_age'])
                async with connect(uri) as second:
                    with self.assertRaises(ConnectionClosed) as rejected:
                        await second.recv()
                    self.assertEqual(rejected.exception.rcvd.code, 4409)
                self.assertTrue(service.status()['connected'])

        try:
            self.assertTrue(wait_until(lambda: service._server is not None))
            port = service._server.sockets[0].getsockname()[1]
            asyncio.run(check(f'ws://127.0.0.1:{port}'))
        finally:
            service.close()

    def test_gunner_never_connects_to_legacy_driver(self):
        for require_version, error in ((True, 'handshake_rejected'), (False, 'protocol_mismatch')):
            with self.subTest(require_version=require_version):
                service, box, stop, thread = self._mock([], welcome_version=1, require_version=require_version)
                try:
                    self.assertTrue(wait_until(lambda: service.status()['error'] == error))
                    self.assertEqual(box['version'], PROTOCOL_VERSION)
                    self.assertFalse(service.status()['connected'])
                    self.assertEqual(service.status()['connection_epoch'], 0)
                    self.assertIsNone(service.poll(time.monotonic()))
                finally:
                    service.close()
                    stop.set()
                    thread.join(3)

    def test_remote_invalidation_callback_runs_after_releasing_share_lock(self):
        states = []

        def on_invalidation(service):
            observed = []
            reader = threading.Thread(target=lambda: observed.append(service.status()), daemon=True)
            reader.start()
            reader.join(.5)
            states.append(observed[0] if observed else None)

        messages = [
            self._msg(seq=1),
            self._msg(seq=2, valid=False),
            self._msg(seq=3),
            self._msg(seq=4, generation=3),
            self._msg(seq=5, generation=3, age=1.1),
        ]
        service, _, stop, thread = self._mock(messages, on_invalidation=on_invalidation)
        try:
            self.assertTrue(wait_until(lambda: len(states) >= 4))
            self.assertTrue(all(state is not None for state in states[:4]), states)
            self.assertEqual([state['connected'] for state in states[:4]], [True, True, True, False])
            self.assertTrue(all(state['invalidating'] for state in states[:3]))
        finally:
            service.close()
            stop.set()
            thread.join(3)

    def test_timeout_disconnects(self):
        s,box,stop,thread=self._mock([self._msg()],1.2)
        try:
            time.sleep(1.1);self.assertFalse(s.status()['connected']);self.assertIsNone(s.poll(time.monotonic()))
        finally:s.close();stop.set();thread.join(3)
if __name__=='__main__':unittest.main(verbosity=2)
