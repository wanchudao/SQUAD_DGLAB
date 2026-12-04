"""Explicit process-exit regression: real QML/event loop, offline services only."""
import copy,json,socket,sys,time
from pathlib import Path


def main():
    from PySide6.QtCore import QTimer,Qt
    from shiboken6 import isValid
    from .config import DEFAULTS
    from .qt_preferences import UiPreferences
    from .qt_runner import create_application,create_ui,exec_ui
    from .qt_selfcheck import CheckEngine,CheckTransport
    output=Path(sys.argv[sys.argv.index('--output')+1]);output.parent.mkdir(parents=True,exist_ok=True)
    case=sys.argv[sys.argv.index('--exit-case')+1] if '--exit-case' in sys.argv else 'main'
    assert case in ('main','logs','mini','both','repeat','cleanup-retry','pending','real-backend')
    real=case=='real-backend'
    app=create_application(['SQUAD offline exit check'])
    cfg=copy.deepcopy(DEFAULTS)
    if '--receive-only' in sys.argv:
        cfg.update(operation_mode='vehicle',vehicle_role='gunner',gunner_receive_only=True)
    elif '--driver-share' in sys.argv:
        cfg.update(operation_mode='vehicle',vehicle_role='driver',driver_local_personal=False)
    if real:
        # Separate ephemeral ports and isolated data dir; never pair with an APP
        # or start recognition/sharing. Only our private relay is connected.
        ports=[]
        for _ in range(2):
            s=socket.socket();s.bind(('127.0.0.1',0));ports.append(s)
        cfg.update(relay_port=ports[0].getsockname()[1],api_port=ports[1].getsockname()[1])
        for s in ports:s.close()
        if cfg['operation_mode']=='infantry':cfg['suppression_enabled']=True
    class Backend(CheckEngine):
        close_calls=0
        def close(self):
            self.close_calls+=1
            if case=='cleanup-retry' and self.close_calls==1:
                raise RuntimeError('offline deliberate cleanup failure')
            if case=='repeat':time.sleep(.25)
            super().close()
    transport=CheckTransport();backend=Backend(cfg,transport)
    prefs=UiPreferences(output.parent/'ui_preferences.json')
    prefs.update('motion','off');prefs.update('logsVisible',case in ('logs','both'))
    from contextlib import nullcontext
    native=app.platformName()=='windows'
    ui_context=nullcontext()
    if native:
        import ctypes
        from ctypes import wintypes
        from unittest.mock import patch
        from PySide6.QtQml import QQmlApplicationEngine
        get_foreground=ctypes.windll.user32.GetForegroundWindow
        get_foreground.restype=wintypes.HWND
        original_foreground=get_foreground()
        class NonActivatingEngine(QQmlApplicationEngine):
            def __init__(self):
                super().__init__()
                self.setInitialProperties(dict(flags=(Qt.WindowType.Tool|Qt.WindowType.WindowDoesNotAcceptFocus).value))
        ui_context=patch('PySide6.QtQml.QQmlApplicationEngine',NonActivatingEngine)
    with ui_context:
        engine,bridge,provider,prefs=create_ui(cfg,offline=not real,preferences=prefs,
            services=None if real else dict(engine=backend,transport=transport,api=None))
    window=engine.rootObjects()[0]
    warnings=[];failures=[];observed={};started=time.monotonic()
    engine.warnings.connect(lambda items:warnings.extend(w.toString() for w in items))
    def guarded(fn):
        def invoke():
            try:fn()
            except Exception as error:
                failures.append(repr(error));app.exit(91)
        return invoke
    def first_close():
        if native:assert get_foreground()==original_foreground,'Exit check changed foreground'
        if case in ('mini','both'):
            bridge.setPreference('mini',True)
            observed['mini_visible_at_close']=any(w.objectName()=='miniWindow' and w.isVisible() for w in app.allWindows())
            if app.platformName()=='windows':assert observed['mini_visible_at_close']
        if case in ('logs','both'):
            assert any(w.objectName()=='logWindow' and w.isVisible() for w in app.allWindows())
        if case=='pending':bridge._enqueue('exit_check_pending',lambda:time.sleep(.25))
        window.close()
        if case=='repeat':
            QTimer.singleShot(25,guarded(window.close));QTimer.singleShot(50,guarded(window.close))
    def close_when_ready():
        nonlocal backend,transport
        if bridge.lastError:raise AssertionError(bridge.lastError)
        backend=bridge._services.get('engine');transport=bridge._services.get('transport')
        if bridge.busy or not backend or not backend.status()['model_ready'] or not transport.client_id:
            QTimer.singleShot(100,guarded(close_when_ready));return
        assert not backend.desired and backend.capture is None and not transport.paired
        observed.update(actual_backend_ready=True,relay_pid=transport.proc.pid,models_loaded=True,
                        capture_started=False,APP_paired=False)
        first_close()
    def retry_close():
        assert not backend.closed and not bridge._closed
        assert bridge.lastError and not window.property('closingNow')
        assert window.isVisible(),'Cleanup failure must keep the UI open'
        observed['failure_kept_UI_open']=True
        window.close()
    QTimer.singleShot(250,guarded(close_when_ready if real else first_close))
    if case=='cleanup-retry':QTimer.singleShot(1200,guarded(retry_close))
    # Parent also waits for the child process, so renderer/thread hangs after
    # event-loop return cannot masquerade as a successful check.
    deadline=QTimer();deadline.setSingleShot(True)
    deadline.timeout.connect(lambda:(failures.append('event loop did not exit'),app.exit(92)))
    deadline.start(60000 if real else 10000)
    code=exec_ui(app,engine,bridge,provider,prefs);deadline.stop()
    assert code==0 and not failures,(code,failures)
    if real:
        assert not backend.thread.is_alive() and not backend.lease_thread.is_alive()
        assert transport.closed and transport.proc.poll() is not None
        observed.update(actual_engine_threads_exited=True,private_relay_exited=True)
    else:assert backend.closed and transport.closed
    assert not bridge._worker.is_alive() and not bridge._monitor.is_alive()
    assert not isValid(engine) and not app.allWindows()
    if native:
        assert get_foreground()==original_foreground,'Exit check changed foreground'
        observed['foreground_unchanged']=True
    if not real:assert backend.close_calls==(2 if case=='cleanup-retry' else 1)
    assert not warnings,warnings
    result=dict(state='passed',case=case,event_loop_returned=True,services_closed=True,
        command_and_monitor_threads_exited=True,QML_destroyed=True,windows_remaining=0,
        seconds=time.monotonic()-started,close_calls=None if real else backend.close_calls,
        observations=observed,warnings=warnings,models_loaded=real,capture_started=False,
        APP_connected=False,device_output=False)
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
