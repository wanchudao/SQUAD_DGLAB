"""Explicit two-process loopback check: no capture, APP, relay or device output."""
import copy,json,os,sys,time
from pathlib import Path
from unittest.mock import patch
from .config import DEFAULTS
from .vehicle_share import SharedVehicleService
from .vehicle_state import VehicleState

def main():
    role=sys.argv[sys.argv.index('--self-check-shared-role')+1]
    output=Path(sys.argv[sys.argv.index('--output')+1])
    port=int(os.environ['SQUAD_OFFLINE_SHARE_PORT'])
    code=os.environ['SQUAD_OFFLINE_SHARE_CODE']
    assert role in ('driver','gunner') and 1024<=port<=65535 and len(code)>=24
    cfg=copy.deepcopy(DEFAULTS);cfg.update(vehicle_role=role)
    cfg['vehicle_share'].update(enabled=True,port=port,peer_address=f'127.0.0.1:{port}',pair_code=code)
    cfg['vehicle']['feedback_enabled']=True
    cfg['vehicle']['components']['hull']['low_strength']=7
    cfg['vehicle']['components']['hull']['damage_max_strength']=13
    service=SharedVehicleService(cfg)
    service._pair=code # Dedicated offline check only; normal UI always generates its own code.
    result=dict(role=role,state='failed',capture_started=False,APP_connected=False,device_output=False)
    # Prevent the test server from exposing a LAN listener; wire protocol remains real.
    from . import vehicle_share
    original_serve=vehicle_share.serve
    def loopback_serve(handler,host,number,**kwargs):
        return original_serve(handler,'127.0.0.1',number,**kwargs)
    with patch.object(vehicle_share,'serve',loopback_serve):
        service.start();started=time.monotonic()
        try:
            if role=='driver':
                count=0
                while time.monotonic()-started<8:
                    now=time.monotonic();elapsed=now-started
                    ratio=1. if elapsed<2 else .7 if elapsed<3.5 else .2 if elapsed<6 else .4
                    parts={k:dict(present=k=='hull',readable=k=='hull',feedback_eligible=k=='hull',ratio=ratio if k=='hull' else None,kind='bar' if k=='hull' else None,reason='offline fixture') for k in ('hull','ammo','turret','engine','mobility')}
                    service.publish(dict(hud_valid=True,components=parts),now,'loopback-fixture',0)
                    count+=1;time.sleep(.2)
                service.publish({},time.monotonic(),'loopback-fixture',0);time.sleep(.3)
                result.update(state='passed',published_frames=count)
            else:
                tracker=VehicleState(cfg['vehicle']);count=0;baseline=False;damage=False;low=False;disconnected=False;previous_connection=False;events=[]
                while time.monotonic()-started<10:
                    now=time.monotonic();connected=service.status()['connected']
                    if previous_connection and not connected:
                        tracker.reset('connection_lost');disconnected=True
                    previous_connection=connected
                    packet=service.poll(now)
                    if packet:
                        tracker.observe(packet['result'],packet['timestamp'],'loopback-fixture',packet['generation'])
                        count+=1;baseline|=tracker.snapshot()['baseline_ready']
                    choice=tracker.select(now)
                    if choice:
                        event=choice['event'];strength=choice['profile']['strength']
                        if not events or events[-1]!=(event,strength):events.append((event,strength))
                        damage|=event=='vehicle_damage'
                        if event=='vehicle_low':
                            assert strength==7;low=True
                    time.sleep(.01)
                assert count>=15 and baseline and damage and low and disconnected
                assert tracker.select(time.monotonic()) is None
                result.update(state='passed',received_new_frames=count,baseline_ready_seen=baseline,damage_seen=damage,low_with_receiver_strength_seen=low,disconnect_cleared=disconnected,events=events)
        finally:service.close()
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
