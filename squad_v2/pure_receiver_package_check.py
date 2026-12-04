"""Explicit loopback check of the real receiver Engine and sharing protocol.

The sender is a separate --self-check-shared-role driver process. Only the APP
transport is simulated; every local capture/model constructor is a forbidden trap.
No game, GPU inference, relay, APP, or physical device participates.
"""
import copy
import json
import os
from pathlib import Path
import sys
import time
import types
from unittest.mock import patch

from .config import DEFAULTS


class OfflineAPP:
    supports_continuous=True
    ready=True
    paired=True
    epoch=0
    error=''
    def __init__(self):self.calls=[];self.active={}
    def stop(self):self.calls.append(('stop',));self.active.clear()
    def continuous_begin(self,task,generation,profile,channel):
        self.calls.append(('begin',copy.deepcopy(profile),generation,channel))
        self.active[task]=copy.deepcopy(profile);return True
    def continuous_renew(self,task,generation):
        self.calls.append(('renew',generation));return task in self.active
    def continuous_cancel(self,task,generation):
        self.calls.append(('cancel',generation));self.active.pop(task,None);return True
    def submit(self,*args):raise AssertionError('pure receiver submitted an ordinary B event')


def main():
    output=Path(sys.argv[sys.argv.index('--output')+1])
    port=int(os.environ['SQUAD_OFFLINE_SHARE_PORT'])
    code=os.environ['SQUAD_OFFLINE_SHARE_CODE']
    assert 1024<=port<=65535 and len(code)>=24
    cfg=copy.deepcopy(DEFAULTS)
    cfg.update(operation_mode='vehicle',vehicle_role='gunner',gunner_receive_only=True)
    cfg['vehicle_share'].update(enabled=True,port=port,peer_address=f'127.0.0.1:{port}',pair_code=code)
    cfg['vehicle']['feedback_enabled']=True
    for value in cfg['vehicle']['components'].values():value['enabled']=False
    cfg['vehicle']['components']['hull'].update(enabled=True,damage_max_strength=13,
                                               low_strength=7,damage_waveform='death',low_waveform='incap')
    attempts=[]
    def forbidden(*args,**kwargs):
        attempts.append(True)
        raise AssertionError('pure receiver attempted local capture or model construction')
    modules={}
    for name,klass in (('capture','Capture'),('inference','Detector'),
                       ('suppression','SuppressionObserver'),('vehicle_reader','VehicleReader')):
        module=types.ModuleType('squad_v2.'+name);setattr(module,klass,forbidden)
        modules[module.__name__]=module
    result=dict(role='pure_receiver',state='failed',real_engine=True,real_websocket_protocol=True,
                APP_transport='mock',APP_connected=False,physical_device_output=False,
                local_recognition_constructor_attempts=0)
    engine=None
    with patch.dict(sys.modules,modules):
        try:
            from .engine import Engine
            app=OfflineAPP();engine=Engine(cfg,app)
            engine.start_share();engine.start()
            started=time.monotonic();last_stamp=None;count=0;baseline=False;damage=False;low=False
            connected_seen=False;invalid_cleared=False;stopped_at=None;stop_stamp=None
            stopped_observation=False;manual_rearmed=False;stopped_begin_count=0
            while time.monotonic()-started<10:
                now=time.monotonic()
                with engine.lock:
                    status=engine.status();vehicle=status['vehicle']
                    connected_seen|=bool(status['vehicle_share']['connected'])
                    stamp=vehicle.get('timestamp')
                    if stamp is not None and stamp!=last_stamp:last_stamp=stamp;count+=1
                    baseline|=bool(vehicle.get('baseline_ready'))
                    begins=[call for call in app.calls if call[0]=='begin']
                    damage|=any(call[1].get('_event')=='vehicle_damage' and call[1]['strength']==13
                                and call[1]['waveform']=='death' for call in begins)
                    low|=any(call[1].get('_event')=='vehicle_low' and call[1]['strength']==7
                             and call[1]['waveform']=='incap' for call in begins)
                    assert not attempts,'local recognition was constructed'
                    assert engine.detector is None and engine.capture is None and engine.suppression_observer is None and engine.vehicle_reader is None
                    assert status['model_ready'] and not status['capture_ready']
                    if damage and stopped_at is None:
                        engine.stop_local_feedback();stopped_at=now;stop_stamp=stamp
                        stopped_begin_count=len(begins)
                        assert engine.desired and engine.share_running and not engine.output_armed
                        assert not app.active and engine._feedback_task is None
                    elif stopped_at is not None and not manual_rearmed:
                        assert not engine.output_armed and len(begins)==stopped_begin_count
                        stopped_observation|=stamp is not None and stamp!=stop_stamp
                        if now-stopped_at>=.45 and stopped_observation:
                            engine.start();manual_rearmed=True
                    if connected_seen and count>=15 and not vehicle.get('hud_valid'):
                        invalid_cleared|=engine._feedback_task is None and not app.active and not vehicle.get('baseline_ready')
                time.sleep(.01)
            assert count>=15,'too few new shared observations'
            assert baseline and damage and low,'receiver baseline/damage/low output was not observed'
            assert stopped_observation and manual_rearmed,'local stop did not preserve observation and manual rearm'
            assert invalid_cleared,'remote invalidation did not clear receiver output and baseline'
            with engine.lock:
                engine.stop()
                assert not engine.output_armed and engine._feedback_task is None and not app.active
                events=[]
                for call in app.calls:
                    if call[0]=='begin':
                        item=dict(event=call[1]['_event'],strength=call[1]['strength'],waveform=call[1]['waveform'])
                        if not events or events[-1]!=item:events.append(item)
                result.update(state='passed',received_new_frames=count,baseline_ready_seen=baseline,
                              damage_with_receiver_profile_seen=damage,low_with_receiver_profile_seen=low,
                              stop_local_feedback_preserved_observation=stopped_observation,
                              explicit_manual_rearm_seen=manual_rearmed,remote_invalid_cleared=invalid_cleared,
                              stop_cleared=True,model_ready_without_models=True,model_references_all_none=True,
                              lease_renewals=sum(c[0]=='renew' for c in app.calls),events=events)
        except Exception as exc:
            result.update(error_type=type(exc).__name__,error=str(exc))
            raise
        finally:
            if engine is not None:engine.close()
            result['local_recognition_constructor_attempts']=len(attempts)
            output.parent.mkdir(parents=True,exist_ok=True)
            output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
