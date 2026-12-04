"""Explicit offline package check. Never starts capture, relay, game or device output."""
import importlib.util
import json
from pathlib import Path
import sys
import time
from .config import resources,user_dir

def run_logs(kind):
    """Log/UI-only packaging check; never loads a model, starts capture or connects."""
    import copy
    import logging
    import socket
    from types import SimpleNamespace
    from .logging_utils import RecentLogHandler,event_log
    from .config import DEFAULTS
    from .win32 import foreground
    def deny(*args,**kwargs):raise RuntimeError('No network during the log check')
    socket.socket.connect=deny
    before=foreground();view=RecentLogHandler();logging.getLogger().addHandler(view)
    root=None;result=dict(kind=kind,state='failed',game_capture=False,device_output=False,model_inference=False,network_connections=False)
    try:
        if kind=='desktop':
            import tkinter as tk
            from tkinter import ttk
            from .gui import Desktop
            from .transport import Standalone
            root=tk.Tk();root.withdraw()
            window=SimpleNamespace(log_handler=view,log_cursor=0,export_buttons=[],export_diagnostics=lambda:None,clear_log_view=lambda:None)
            Desktop.build_logs(window,ttk.Frame(root))
            client=Standalone(copy.deepcopy(DEFAULTS))
            assert not client.submit('bleeding',dict(strength=10,duration=2),'A')
            if '--receive-only' in sys.argv:
                # Verify the actual dedicated laptop entry before any Engine or
                # transport is started. Keep every Tk window withdrawn.
                from unittest.mock import patch
                from . import gui,win32
                tk_init=tk.Tk.__init__
                def hidden_init(instance,*args,**kwargs):
                    tk_init(instance,*args,**kwargs);instance.withdraw()
                with patch.object(tk.Tk,'__init__',hidden_init), patch.object(win32,'adapters',deny), patch.object(win32,'windows',deny), patch.object(win32,'monitors',deny), patch.object(gui,'lan_addresses',lambda:[]):
                    pure_cfg=gui.startup_config()
                    assert gui.receive_only(pure_cfg) and pure_cfg['vehicle_share']['enabled']
                    pure=gui.Desktop(pure_cfg)
                    try:
                        assert pure.engine is None and pure.transport is None
                        assert str(pure.target_combo['state'])=='disabled'
                        assert str(pure.start_button['state'])=='disabled'
                        assert not pure.adapters
                        assert '纯接收' in pure.details.get()
                    finally:pure.destroy()
                result.update(dedicated_pure_startup=True,full_desktop_constructor=True,
                              local_source_enumeration=False,GPU_enumeration=False,
                              game_capture=False,model_inference=False)
        else:
            assert importlib.util.find_spec('tkinter') is None
            from .plugin import HostTransport
            host=HostTransport(SimpleNamespace(send=deny))
            assert not host.submit('incap',dict(duration=4),'A')
        marker='LOG_CHECK_NONFUNCTIONAL_VALUE'
        event_log('离线检查','日志检查标记 token='+marker)
        text='\n'.join(view.since(0)[1])
        assert marker not in text and '[REDACTED]' in text and '日志检查' in text
        if root is not None:
            Desktop.refresh_logs(window)
            assert '日志检查' in window.log_text.get('1.0','end')
            assert str(window.log_text['state'])=='disabled'
            Desktop.clear_log_view(window)
            assert window.log_text.get('1.0','end-1c')==''
        for handler in logging.getLogger().handlers:handler.flush()
        logfile=user_dir(kind)/('desktop.log' if kind=='desktop' else 'plugin.log')
        saved=logfile.read_text(encoding='utf-8')
        assert marker not in saved and '日志检查' in saved
        result.update(state='passed',chinese_file_log=True,token_redacted=True,hidden_log_widget=kind=='desktop',foreground_unchanged=foreground()==before)
    finally:
        if root is not None:root.destroy()
        logging.getLogger().removeHandler(view);view.close()
    output=Path(sys.argv[sys.argv.index('--output')+1]) if '--output' in sys.argv else user_dir(kind)/'logcheck.json'
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')

def run(kind):
    import socket
    def deny_network(*args,**kwargs):raise RuntimeError('Network is disabled during the offline package check')
    socket.socket.connect=deny_network
    import numpy as np
    from .inference import Detector
    from .suppression_models import CLASSIC_MODEL, MODEL_CHOICES, open_observer
    from .win32 import adapters,monitors
    start=time.monotonic();detector=Detector(resources()/'model/B_v2_fp32.onnx',profile=True)
    frame=np.full((1080,1920,3),80,np.uint8)
    predictions,ms=detector.run(frame)
    assert not predictions
    from .suppression import SuppressionObserver
    observer=SuppressionObserver(resources()/'model/suppression_thunder3',profile=True)
    observed=observer.run(frame)
    assert observed['model_ready'] and observed['state']!='error'
    observer_result=dict(model_ready=True,provider_nodes=observer.profile_counts,
                         known_local_image_checked=False,checked_images=0,device=observer.device)
    if '--observer-images' in sys.argv:
        import cv2
        fixture=Path(sys.argv[sys.argv.index('--observer-images')+1])
        for row in json.loads(fixture.read_text(encoding='utf-8-sig')):
            pixels=cv2.imdecode(np.fromfile(row['path'],np.uint8),cv2.IMREAD_COLOR)
            actual=observer.run(pixels)
            assert actual['state']==row['state'],(row['id'],actual)
            assert abs(actual['score']-row['score'])<=.001,(row['id'],actual)
            observer_result['checked_images']+=1
        assert observer_result['checked_images']>=6
        observer_result['known_local_image_checked']=True
    suppression_models={CLASSIC_MODEL: observer_result}
    del observer
    for choice in MODEL_CHOICES:
        model_id=choice['value']
        if model_id==CLASSIC_MODEL:
            continue
        observer=open_observer(model_id)
        observed=observer.run(frame)
        runtime=observer.observer
        provider=runtime.session.get_providers()[0]
        assert provider=='DmlExecutionProvider' and observed['model_ready'], (model_id, observed)
        assert 0<=observed['score']<=1
        assert (observed['raw_state']=='present')==bool(observed['score']>=runtime.threshold)
        suppression_models[model_id]=dict(model_ready=True, device=observed['device'], provider=provider,
                                         threshold=runtime.threshold, score=observed['score'], state=observed['state'])
        del runtime, observer
    import windows_capture
    from .waveforms import catalog
    assert len(catalog())==19
    vehicle_result=None
    if '--vehicle-images' in sys.argv:
        import cv2
        from .vehicle_reader import VehicleReader
        reader=VehicleReader();directory=Path(sys.argv[sys.argv.index('--vehicle-images')+1])
        outside={'20261031191641_1.jpg','20261031191647_1.jpg','20261031191703_1.jpg','20261031193919_1.jpg','20261031193923_1.jpg'}
        vehicle_result=dict(checked_images=0,hud_valid=0,hud_absent=0,hull_eligible=0,ring_eligible=0,calibration_sha256=reader.calibration_sha256)
        files=sorted(directory.glob('*.jpg'));assert len(files)==50
        for image in files:
            reader.clear()  # Independent static fixtures, not a continuous capture session.
            pixels=cv2.imdecode(np.fromfile(str(image),np.uint8),cv2.IMREAD_COLOR);actual=reader.run(pixels)
            assert actual['hud_valid']==(image.name not in outside),image.name
            vehicle_result['checked_images']+=1
            vehicle_result['hud_valid']+=int(actual['hud_valid']);vehicle_result['hud_absent']+=int(not actual['hud_valid'])
            vehicle_result['hull_eligible']+=int(actual['components']['hull']['feedback_eligible'])
            vehicle_result['ring_eligible']+=sum(int(actual['components'][k]['feedback_eligible']) for k in ('ammo','turret','engine','mobility'))
        assert vehicle_result['hull_eligible']==45 and vehicle_result['ring_eligible']>0
    if kind=='desktop':
        import tkinter as tk
        from PIL import ImageTk
        import qrcode
        window=tk.Tk();window.withdraw();window.update_idletasks();window.destroy()
        # Build every actual UI tab invisibly, without starting runtime/network.
        from unittest.mock import patch
        from .gui import Desktop
        from .config import DEFAULTS
        import copy
        initialize=tk.Tk.__init__
        def hidden_init(window,*args,**kwargs):
            initialize(window,*args,**kwargs);window.withdraw()
        with patch.object(tk.Tk,'__init__',hidden_init), patch('squad_v2.gui.lan_addresses',return_value=[]):
            desktop=Desktop(copy.deepcopy(DEFAULTS))
            desktop.update_idletasks();assert desktop.vehicle_status.get()
            desktop.destroy()
        assert (resources()/'runtime/node/node.exe').is_file()
    else:
        assert importlib.util.find_spec('tkinter') is None, 'Headless package unexpectedly contains Tkinter'
    for module in ('torch','ultralytics','mss'):
        assert importlib.util.find_spec(module) is None, module+' unexpectedly present'
    from .config import DEFAULTS
    result=dict(kind=kind,state='passed',device=detector.device,latency_ms=ms,provider_nodes=detector.profile_counts,observer=observer_result,suppression_models=suppression_models,vehicle=vehicle_result,
                default_config=dict(schema_version=DEFAULTS['schema_version'],operation_mode=DEFAULTS['operation_mode'],vehicle_feedback_enabled=DEFAULTS['vehicle']['feedback_enabled']),
                adapters=adapters(),monitors=monitors(),elapsed_s=time.monotonic()-start,capture_started=False,device_output=False)
    output=Path(sys.argv[sys.argv.index('--output')+1]) if '--output' in sys.argv else user_dir(kind)/'selfcheck.json'
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
