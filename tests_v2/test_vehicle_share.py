import copy, json, os, pathlib, socket, subprocess, sys, tempfile, threading, time, unittest
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from squad_v2 import config, firewall_access as fw
from squad_v2.vehicle_share import SharedVehicleService, _clean

def result():
    part={'present':True,'readable':True,'feedback_eligible':True,'ratio':.5,'kind':'bar','reason':'test'}
    return {'hud_valid':True,'components':{n:dict(part) for n in ('hull','ammo','turret','engine','mobility')}}

def cfg(role,port):
    c=copy.deepcopy(config.DEFAULTS);c['vehicle_role']=role;c['vehicle_share'].update(enabled=True,port=port);return c

class TestShare(unittest.TestCase):
    def test_migration_backup_and_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'settings.json'; old=copy.deepcopy(config.DEFAULTS);old['schema_version']=6
            for key in ('vehicle_role','driver_local_personal','vehicle_local_enabled','vehicle_share'): old.pop(key)
            old['vehicle']['feedback_enabled']=True
            p.write_text(json.dumps(old),encoding='utf-8')
            new=config.load(p);self.assertEqual(new['schema_version'],7);self.assertTrue(new['vehicle']['feedback_enabled']);self.assertFalse(new['vehicle_share']['enabled'])
            backup=list(pathlib.Path(d).glob('settings.v6.backup.*.json'));self.assertEqual(len(backup),1);self.assertEqual(json.loads(backup[0].read_text()),old)
    def test_firewall_scope(self):
        exe=pathlib.Path('C:/test/SQUAD.exe');p=fw.vehicle_policy(exe,8766)
        q=fw.vehicle_query_script(exe,8766);s=fw.vehicle_mutation_script(exe,8766,'configure')
        self.assertIn(p['name'],s);self.assertIn("LocalPort='8766'",s);self.assertIn("LocalPort -eq '8766'",q);self.assertIn("RemoteAddress='LocalSubnet'",s);self.assertIn("Profile='Private'",s)
        self.assertNotEqual(p['name'],fw.policy(exe)['name']);self.assertNotEqual(p['name'],fw.vehicle_policy(exe,8767)['name'])
        self.assertIsNone(fw._vehicle_operation('vehicle-configure-999999'))
    def test_invalid_observation(self):
        x=result();x['components']['hull']['ratio']=float('nan');self.assertIsNone(_clean(x))
        x=result();x['components']['hull']['readable']=False;self.assertIsNone(_clean(x))
    def test_two_processes(self):
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
        env=os.environ.copy()
        child=subprocess.Popen([sys.executable,__file__,'driver',str(port)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env)
        receiver=None
        try:
            first=json.loads(child.stdout.readline()); c=cfg('gunner',port);c['vehicle_share'].update(peer_address='127.0.0.1',pair_code=first['pair_code']);receiver=SharedVehicleService(c);receiver.start()
            def wait(predicate,timeout=4):
                end=time.monotonic()+timeout
                while time.monotonic()<end:
                    v=predicate()
                    if v:return v
                    time.sleep(.02)
                self.fail('timed out; status='+repr(receiver.status()))
            def driver(command):
                child.stdin.write(command+'\n')
                child.stdin.flush()
                return child.stdout.readline().strip()
            wait(lambda:receiver.status()['connected'])
            self.assertEqual(driver('publish'),'ok')
            obs=wait(lambda:receiver.poll(time.monotonic()));self.assertEqual(obs['result']['components']['hull']['ratio'],.5)
            self.assertIsNone(receiver.poll(time.monotonic()))
            self.assertEqual(driver('invalid'),'ok')
            self.assertEqual(wait(lambda:receiver.poll(time.monotonic())),{'valid':False})
            self.assertLess(time.monotonic(),obs['valid_until'])
            self.assertEqual(driver('invalid'),'ok')
            time.sleep(.5)
            self.assertTrue(receiver.status()['connected'])
            self.assertIsNone(receiver.status()['data_age'])
            self.assertIsNone(receiver.poll(time.monotonic()))
            self.assertEqual(driver('publish'),'ok')
            recovered=wait(lambda:receiver.poll(time.monotonic()))
            self.assertEqual(recovered['connection_epoch'],obs['connection_epoch'])
            self.assertEqual(recovered['session_id'],obs['session_id'])
            self.assertEqual(recovered['generation'],obs['generation']+1)
            self.assertEqual(driver('drop'),'ok')
            wait(lambda:not receiver.status()['connected'])
            self.assertIsNone(receiver.poll(time.monotonic()))
            wait(lambda:receiver.status()['connected'])
            time.sleep(.25)
            self.assertIsNone(receiver.poll(time.monotonic()))
            self.assertEqual(driver('publish'),'ok')
            reconnected=wait(lambda:receiver.poll(time.monotonic()))
            self.assertGreater(reconnected['connection_epoch'],recovered['connection_epoch'])
            self.assertEqual(reconnected['session_id'],obs['session_id'])
            new=json.loads(driver('reset'));self.assertNotEqual(first['pair_code'],new['pair_code'])
            time.sleep(.8);self.assertFalse(receiver.status()['connected'])
        finally:
            if receiver: receiver.close()
            if child.poll() is None:
                child.stdin.write('stop\n');child.stdin.flush()
            out,err=child.communicate(timeout=6)
            self.assertEqual(child.returncode,0,err)

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='driver':
        s=SharedVehicleService(cfg('driver',int(sys.argv[2])));s.start();print(json.dumps(s.pairing_info()),flush=True)
        for line in sys.stdin:
            op=line.strip()
            if op=='publish':s.publish(result(),time.monotonic(),'test',0);print('ok',flush=True)
            elif op=='invalid':s.publish({'hud_valid':False},time.monotonic(),'test',0);print('ok',flush=True)
            elif op=='drop':
                # Abort TCP without a WebSocket close handshake, keeping the driver alive.
                dropped=threading.Event()
                def abort():
                    s._socket.transport.abort()
                    dropped.set()
                s._loop.call_soon_threadsafe(abort)
                if not dropped.wait(2):raise RuntimeError('TCP abort not completed')
                print('ok',flush=True)
            elif op=='reset':s.reset_vehicle();print(json.dumps(s.pairing_info()),flush=True)
            elif op=='stop':break
        s.close()
    else:unittest.main(verbosity=2)
