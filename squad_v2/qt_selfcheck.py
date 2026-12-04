"""Explicit offline UI/package check; never uses game capture, APP or devices."""
from pathlib import Path
import copy,json,os,sys,time,types
from unittest.mock import patch

def pump(app,seconds=.25):
    end=time.monotonic()+seconds
    while time.monotonic()<end:app.processEvents();time.sleep(.005)

class CheckTransport:
    ready=True;paired=True;epoch=0;caps={'A':20,'B':100};error='';supports_continuous=True
    def __init__(self):self.closed=False;self.receipts={};self.cfg=None
    def qr_url(self,ip):return 'https://example.invalid/offline-ui-qr-fixture'
    def ui_status(self):
        return dict(ready=self.ready,paired=self.paired,epoch=self.epoch,caps=self.caps,error='',applied=copy.deepcopy(self.receipts),request=None)
    def close(self):self.closed=True
    def stop(self):pass

class CheckEngine:
    def __init__(self,cfg,transport):
        self.cfg=copy.deepcopy(cfg);self.transport=transport;self.closed=False;self.preview=None
        self.running=False;self.armed=False;self.shared=False;self.challenge=False;self.combined=False
    def status(self):
        now=time.monotonic();parts={}
        values={'hull':1.,'ammo':0.,'turret':None,'engine':.44,'mobility':.7}
        for k,v in values.items():parts[k]=dict(present=k!='turret',readable=v is not None,ratio=v,eligible=v is not None,feedback_eligible=v is not None,low=v is not None and v<.3,baseline_ready=v is not None)
        return dict(status='离线界面检查 · 状态示例' if self.running else '等待手动开始',model_ready=True,
            capture_ready=False,source='离线状态样本',size=[1920,1080],device='离线检查 · 未加载模型',error='',
            running=self.running,desired_running=self.running,generation=0,feedback_armed=self.armed,challenge_latched=self.challenge,
            feedback=dict(active=self.combined and self.armed,event='bleeding_suppression' if self.combined else None,strength=30,waveform='bleeding'),
            observations=dict(classes=['bleeding'] if self.combined else [],timestamp=now,generation=0,source='离线状态样本'),
            suppression=dict(model=self.cfg['suppression_model'],model_ready=self.cfg['suppression_enabled'],
                             state='present' if self.combined else 'invalid',frame_age_ms=0,score=.98),
            vehicle=dict(hud_valid=self.cfg['operation_mode']=='vehicle',components=parts,baseline_ready=True,frame_age_ms=0),
            vehicle_share=dict(running=self.shared,connected=self.shared,error='',data_age=.05))
    def pairing_info(self):return dict(port=8766,pair_code='OFFLINE-PAIRING-CHECK') if self.shared else None
    def configure(self,cfg):self.cfg=copy.deepcopy(cfg);self.running=False;self.armed=False;self.shared=False
    def start(self):
        self.running=True;self.armed=True
        now=time.monotonic();self.transport.receipts={c:dict(value=n,timestamp=now,epoch=0) for c,n in [('A',20),('B',30)]}
    def pause(self):self.running=False;self.armed=False
    def stop_local_feedback(self):self.armed=False;self.running=False
    def stop(self):self.pause()
    def start_share(self):self.shared=True;self.running=True
    def stop_share(self):self.shared=False;self.armed=False
    def new_vehicle(self):self.shared=False;self.armed=False
    def close(self):self.closed=True;self.pause()

def main():
    output=Path(sys.argv[sys.argv.index('--output')+1]);folder=output.parent
    folder.mkdir(parents=True,exist_ok=True)
    if '--self-check' in sys.argv and '--self-check-qt' not in sys.argv:
        return check_models(output)
    # Headless software rendering cannot take foreground from an existing app.
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen');os.environ.setdefault('QT_QUICK_BACKEND','software')
    from .config import DEFAULTS
    from .qt_runner import create_application,create_ui
    from .qt_preferences import UiPreferences
    from PySide6.QtCore import QObject
    from PySide6.QtQml import QQmlExpression
    cfg=copy.deepcopy(DEFAULTS);cfg.update(channel='both',suppression_enabled=True,suppression_feedback_enabled=True)
    if '--receive-only' in sys.argv:
        cfg.update(operation_mode='vehicle',vehicle_role='gunner',gunner_receive_only=True)
    transport=CheckTransport();backend=CheckEngine(cfg,transport)
    app=create_application(['SQUAD offline UI check'])
    warnings=[];screens=[];ui_engine=bridge=None
    def deny(*args,**kwargs):raise AssertionError('offline UI check attempted network/model/capture')
    forbidden={}
    for module,klass in [('capture','Capture'),('inference','Detector'),('suppression','SuppressionObserver'),('vehicle_reader','VehicleReader')]:
        item=types.ModuleType('squad_v2.'+module);setattr(item,klass,deny);forbidden[item.__name__]=item
    import socket
    with patch.dict(sys.modules,forbidden),patch.object(socket.socket,'connect',deny):
        try:
            ui_engine,bridge,provider,prefs=create_ui(cfg,offline=True,preferences=UiPreferences(folder/'check_ui_settings.json'),services=dict(engine=backend,transport=transport,api=None))
            ui_engine.warnings.connect(lambda items:warnings.extend(w.toString() for w in items))
            window=ui_engine.rootObjects()[0];window.setWidth(1180);window.setHeight(800)
            bridge.setPreference('motion','off');pump(app,.5)
            def wait_command():
                deadline=time.monotonic()+5
                while bridge.busy and time.monotonic()<deadline:pump(app,.03)
                assert not bridge.busy,bridge.lastError
                assert not bridge.lastError,bridge.lastError
                pump(app,.25)
            def capture(name,w=1180,h=800):
                window.setWidth(w);window.setHeight(h);pump(app,.3)
                image=window.grabWindow();assert not image.isNull(),'QML produced no image'
                path=folder/(name+'.png');assert image.save(str(path))
                for key in ('sidebar','statusStrip','modeSwitch','startButton','stopButton'):
                    item=window.findChild(QObject,key);assert item is not None,key
                screens.append(dict(name=name,path=str(path),logical_width=w,logical_height=h,pixel_width=image.width(),pixel_height=image.height()))
            backend.combined=True;bridge.action('start');wait_command()
            assert bridge.view['strength']==30 and bridge.view['channelA']=='20' and bridge.view['channelB']=='30'
            assert '流血' in bridge.view['tags'] and '受压制（BETA）' in bridge.view['tags']
            capture('步兵界面');capture('步兵窄窗',960,640)
            bridge.action('stop');assert bridge.view['strength']==0;wait_command()
            model_choices_checked=[]
            if not bridge.view['pure']:
                window.setProperty('page','feedback');pump(app,.2)
                selector=next(item for item in window.findChildren(QObject,'suppressionModelSelect')
                              if item.property('visible'))
                guide=next(item for item in window.findChildren(QObject,'suppressionModelGuideToggle')
                           if item.property('visible'))
                assert selector.property('count')==3
                expression=QQmlExpression(ui_engine.rootContext(),guide,'clicked()')
                expression.evaluate();assert not expression.hasError(),expression.error().toString()
                for model_id in ('round9_e5','round11_e5','s00'):
                    expression=QQmlExpression(ui_engine.rootContext(),selector,f"chosen('{model_id}')")
                    expression.evaluate();assert not expression.hasError(),expression.error().toString()
                    wait_command()
                    assert backend.cfg['suppression_model']==model_id
                    assert backend.cfg['suppression_feedback_enabled'] and not backend.armed
                    model_choices_checked.append(model_id)
                capture('模型选择指南')
                manager=window.findChild(QObject,'waveformManager')
                expression=QQmlExpression(ui_engine.rootContext(),manager,'openManager("bleeding")')
                expression.evaluate();assert not expression.hasError(),expression.error().toString();pump(app,.4)
                assert window.findChild(QObject,'waveformGraph') is not None
                capture('波形编辑器')
                QQmlExpression(ui_engine.rootContext(),manager,'close()').evaluate();pump(app,.2)
                window.setProperty('page','run');pump(app,.2)
            expression=QQmlExpression(ui_engine.rootContext(),window,"openSettings('asr','')")
            expression.evaluate();assert not expression.hasError(),expression.error().toString();pump(app,.2)
            asr_page=window.findChild(QObject,'settingsPage')
            assert asr_page is not None and not asr_page.property('advanced')
            capture('ASR简单提示')
            expression=QQmlExpression(ui_engine.rootContext(),asr_page,"setSettingsMode('advanced')")
            expression.evaluate();assert not expression.hasError(),expression.error().toString();pump(app,.2)
            curve=window.findChild(QObject,'asrCurve')
            assert curve is not None and curve.property('visible') and not curve.property('editable')
            capture('ASR曲线')
            expression=QQmlExpression(ui_engine.rootContext(),asr_page,'reloadDraft()')
            expression.evaluate();assert not expression.hasError(),expression.error().toString()
            assert not asr_page.property('dirty')
            window.setProperty('page','run');pump(app,.2)
            bridge.switchMode('vehicle');wait_command()
            assert bridge.view['strength']==0 and not backend.armed
            capture('载具界面')
            values={p['key']:p['value'] for p in bridge.view['components']}
            assert values['ammo']=='0%' and values['turret']=='未显示'
            expression=QQmlExpression(ui_engine.rootContext(),window,"openSettings('vehicle','engine')")
            expression.evaluate();assert not expression.hasError(),expression.error().toString();pump(app,.2)
            settings_page=window.findChild(QObject,'settingsPage')
            assert settings_page is not None
            assert settings_page.property('category')=='vehicle' and settings_page.property('selectedPart')=='engine'
            capture('模块设置');capture('模块设置窄窗',960,640)
            expression=QQmlExpression(ui_engine.rootContext(),window,"openSettings('interface','')")
            expression.evaluate();assert not expression.hasError(),expression.error().toString();pump(app,.2)
            assert window.findChild(QObject,'miniEnabledToggle') is not None
            assert window.findChild(QObject,'miniStyleChoice') is not None
            capture('界面设置')
            window.setProperty('page','pair');pump(app,.2);capture('配对界面')
            window.setProperty('page','run')
            bridge.setPreference('logsVisible',True);pump(app,.2)
            # Changes are isolated preferences/config; there is no real shared socket.
            bridge.applyConfig(dict(operation_mode='vehicle',vehicle_role='gunner',gunner_receive_only=True,vehicle_share=dict(enabled=True)))
            wait_command();assert bridge.view['pure']
            capture('笔记本纯接收')
            bridge.setPreference('logsVisible',False)
            critical=[w for w in warnings if any(t in w for t in ('ReferenceError','TypeError','Unable to assign','Binding loop','Cannot assign'))]
            assert not critical,critical
            bridge.close_blocking();assert backend.closed and transport.closed
            result=dict(state='passed',renderer='Qt Quick offscreen software',screenshots=screens,warnings=warnings,
                        real_backend_bridge=True,transport='offline substitute',models_loaded=False,
                        capture_started=False,network_connected=False,device_output=False,
                        stop_immediate=True,mode_change_did_not_arm=True,pure_receiver=True,
                        suppression_model_choices_checked=model_choices_checked,
                        current_request_vs_APP_limited_values=True,missing_distinct_from_zero=True,
                        quit_services_closed=True)
            output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        finally:
            if bridge is not None:bridge.close_blocking()
            if ui_engine is not None:
                for root in ui_engine.rootObjects():root.hide()

def check_models(output):
    import cv2,numpy as np,importlib.util
    from .config import resources
    from .inference import Detector
    from .suppression_models import CLASSIC_MODEL, MODEL_CHOICES, open_observer
    from .vehicle_reader import VehicleReader
    detector=Detector(resources()/'model/B_v2_fp32.onnx',profile=True)
    frame=np.full((1080,1920,3),80,np.uint8)
    result,_=detector.run(frame);assert not result
    suppression_models={}
    for choice in MODEL_CHOICES:
        model_id=choice['value']
        observer=open_observer(model_id)
        observed=observer.run(frame)
        assert observed['model_ready'] and 0<=observed['score']<=1, (model_id, observed)
        runtime=observer if model_id==CLASSIC_MODEL else observer.observer
        provider=runtime.session.get_providers()[0]
        assert provider=='DmlExecutionProvider'
        entry=dict(model_ready=True, device=observed['device'], provider=provider,
                   score=observed['score'], state=observed['state'])
        if model_id!=CLASSIC_MODEL:
            assert (observed['raw_state']=='present')==bool(observed['score']>=runtime.threshold)
            entry['threshold']=runtime.threshold
        suppression_models[model_id]=entry
        del runtime, observer
    reader=VehicleReader();files=sorted(Path(r'E:\SQUAD_PICTURE').glob('*.jpg'));assert len(files)==50
    count=dict(hud_valid=0,hud_absent=0,ring_eligible=0)
    outside={'20261031191641_1.jpg','20261031191647_1.jpg','20261031191703_1.jpg','20261031193919_1.jpg','20261031193923_1.jpg'}
    for p in files:
        reader.clear();r=reader.run(cv2.imdecode(np.fromfile(str(p),np.uint8),1));assert r['hud_valid']==(p.name not in outside)
        count['hud_valid']+=int(r['hud_valid']);count['hud_absent']+=int(not r['hud_valid'])
        count['ring_eligible']+=sum(r['components'][k]['feedback_eligible'] for k in ('ammo','turret','engine','mobility'))
    assert count==dict(hud_valid=45,hud_absent=5,ring_eligible=147),count
    # Genuine adjacent source frames prove the cache fixes survive freezing.
    frames=Path(r'E:\SQUAD_MODEL\suppression_20261022\negative_material_20261101_v1\frames\V01')
    def frame(ms):return cv2.imdecode(np.fromfile(str(frames/f'V01_t{ms:09d}ms.jpg'),np.uint8),1)
    reader.clear()
    with patch('squad_v2.vehicle_reader.time.monotonic',return_value=1000.):assert not reader.run(frame(90000))['hud_valid']
    with patch('squad_v2.vehicle_reader.time.monotonic',return_value=1000.2):assert reader.run(frame(90200))['hud_valid']
    reader.clear()
    with patch('squad_v2.vehicle_reader.time.monotonic',return_value=2000.):assert reader.run(frame(228400))['hud_valid']
    with patch('squad_v2.vehicle_reader.time.monotonic',return_value=2000.1):
        switched=reader.run(frame(228600));assert not switched['hud_valid']
        assert all(p['ratio'] is None for p in switched['components'].values())
    for module in ('torch','ultralytics','mss','tkinter'):
        assert importlib.util.find_spec(module) is None,module+' unexpectedly in Qt package'
    output.write_text(json.dumps(dict(state='passed',models=count,suppression_models=suppression_models,device=detector.device,DML_nodes=detector.profile_counts,
        cache_transition_controls=dict(enter_next_frame=True,seat_changed_clear=True),game=False,device_output=False),ensure_ascii=False,indent=2),encoding='utf-8')
