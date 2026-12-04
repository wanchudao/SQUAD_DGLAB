"""Packaged role readiness and optional read-only permissions check."""
from pathlib import Path
import json,sys,time,types
from unittest.mock import patch
from .qt_runner import startup_config

class NoAPP:
    ready=False;paired=False;epoch=0;error='';supports_continuous=True
    def stop(self):pass
    def continuous_cancel(self,*args):return True

def main():
    output=Path(sys.argv[sys.argv.index('--output')+1])
    driver='--driver-share' in sys.argv;pure='--receive-only' in sys.argv
    assert driver != pure
    cfg=startup_config()
    assert cfg['operation_mode']=='vehicle' and cfg['vehicle_share']['enabled']
    modules={};attempts=[]
    def forbidden(*args,**kwargs):
        attempts.append(True);raise AssertionError('role entry loaded a forbidden branch')
    for name,klass in [('capture','Capture'),('inference','Detector'),('suppression','SuppressionObserver')]+([('vehicle_reader','VehicleReader')] if pure else []):
        m=types.ModuleType('squad_v2.'+name);setattr(m,klass,forbidden);modules[m.__name__]=m
    from .engine import Engine
    engine=None
    with patch.dict(sys.modules,modules):
        try:
            engine=Engine(cfg,NoAPP());end=time.monotonic()+20
            while time.monotonic()<end and not engine.status()['model_ready']:
                if engine.status()['error']:raise AssertionError(engine.status()['error'])
                time.sleep(.02)
            state=engine.status();assert state['model_ready'],state
            assert not attempts and engine.detector is None and engine.capture is None and engine.suppression_observer is None
            assert not engine.desired and not engine.share_running and not engine.output_armed
            if driver:assert engine.vehicle_reader is not None and cfg['vehicle_role']=='driver' and not cfg['vehicle']['feedback_enabled']
            else:assert engine.vehicle_reader is None and cfg['gunner_receive_only']
            result=dict(state='passed',role='driver_share_only' if driver else 'pure_receiver',
                device=state['device'],HUD_model_loaded=engine.vehicle_reader is not None,
                B_or_thunder_loaded=False,capture_started=False,sharing_started=False,
                APP_connected=False,device_output=False,manual_start_required=True)
            if '--check-permission-status' in sys.argv:
                from .qt_bridge import Bridge
                probe = types.SimpleNamespace(_cfg=cfg, _engine=lambda: engine)
                result['permission_status'] = Bridge._permissions(probe, 'permissions_vehicle_status')['text']
        finally:
            if engine is not None:engine.close();assert not engine.thread.is_alive() and not engine.lease_thread.is_alive()
    result['threads_closed']=True
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
