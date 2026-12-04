"""Explicit native overlay check using only our own non-activating windows."""
from pathlib import Path
import ctypes as C
from ctypes import wintypes as W
import json,os,sys,time

def main():
    from PySide6.QtCore import QObject,Property,Signal,Slot,QUrl,QCoreApplication,QEvent,Qt
    from PySide6.QtQml import QQmlEngine,QQmlComponent
    from PySide6.QtGui import QWindow
    from .config import resources
    from .qt_runner import create_application
    from .qt_preferences import DEFAULTS
    from .qt_window_tools import configure_mini_window,verify_mini_window,_user32,HTTRANSPARENT,MA_NOACTIVATE,WM_NCHITTEST,WM_MOUSEACTIVATE
    output=Path(sys.argv[sys.argv.index('--output')+1]);output.parent.mkdir(parents=True,exist_ok=True)
    class ProbeBridge(QObject):
        changed=Signal()
        def __init__(self):super().__init__();self.values=dict(DEFAULTS,mini=True)
        @Property('QVariantMap',notify=changed)
        def ui(self):return dict(self.values)
        @Property('QVariantMap',notify=changed)
        def view(self):return dict(mode='infantry',status='本地悬浮窗检查',strength=0,channelA='—',channelB='—',phoneReady=False,running=False,error='')
        @Slot(QObject,result='QVariantMap')
        def registerMini(self,window):return configure_mini_window(window)
        @Slot(str,'QVariant')
        def setPreference(self,key,value):self.values[key]=value;self.changed.emit()
    app=create_application([]);app.setQuitOnLastWindowClosed(False)
    api=_user32()
    api.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    api.GetWindowThreadProcessId.restype = W.DWORD
    def foreground():
        hwnd = int(api.GetForegroundWindow() or 0)
        pid = W.DWORD()
        if hwnd:
            api.GetWindowThreadProcessId(hwnd, C.byref(pid))
        return dict(hwnd=hwnd, pid=pid.value)
    original = foreground()
    focus_changes = []
    api.SendMessageW.argtypes=[W.HWND,W.UINT,C.c_size_t,C.c_ssize_t];api.SendMessageW.restype=C.c_ssize_t
    engine=QQmlEngine();bridge=ProbeBridge();engine.rootContext().setContextProperty('bridge',bridge)
    component=QQmlComponent(engine)
    folder=resources()/'squad_v2/qml'
    text='import QtQuick\nimport "'+folder.as_uri()+'" as Product\nWindow {width:400;height:240;visible:false;flags:Qt.Window | Qt.WindowDoesNotAcceptFocus; Product.MiniWindow {objectName:"overlay"} }'
    component.setData(text.encode(),QUrl())
    if component.isError():raise RuntimeError('\n'.join(e.toString() for e in component.errors()))
    window=component.create();assert window is not None
    mini=window.findChild(QObject,'overlay');assert mini is not None
    underlay=QWindow();underlay.setTitle('SQUAD 本地置顶检查底窗')
    underlay.setFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
    stages=[]
    def sample_focus(stage):
        current = foreground()
        last = focus_changes[-1]['window'] if focus_changes else original
        if current != last:
            focus_changes.append(dict(stage=stage, window=current))
        if current['pid'] == os.getpid():
            owner = 'mini overlay' if current['hwnd'] == int(mini.winId()) else 'test window'
            raise AssertionError(f'{owner} took foreground at {stage}: {current}')
    def pump(stage, seconds=.15):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            sample_focus(stage)
            app.processEvents()
            sample_focus(stage)
            time.sleep(.005)
    def record(name):
        pump(name);report=verify_mini_window(mini)
        assert report['ready'] and report['topmost'] and report['frameless'] and report['independent'],report
        assert report['capture_excluded'] and report['native_visible'] and not report['active'],report
        stages.append(dict(stage=name,foreground_unchanged=not focus_changes,**report))
    try:
        window.show();api.ShowWindow(int(window.winId()),4);record('shown_independently')
        window.showMinimized();record('main_minimized')
        window.hide();record('main_hidden')
        window.showNormal();api.ShowWindow(int(window.winId()),4);record('main_restored')
        underlay.setPosition(mini.x(),mini.y());underlay.resize(mini.width(),mini.height());underlay.show()
        api.ShowWindow(int(underlay.winId()),4)
        api.SetWindowPos(int(underlay.winId()),W.HWND(-1),0,0,0,0,0x1|0x2|0x10)
        pump('cover_maintenance', 1.)
        cursor=int(api.GetWindow(int(mini.winId()),3) or 0)
        seen=set()
        while cursor and cursor not in seen:
            assert cursor!=int(underlay.winId()),'Own covering window remained above overlay'
            seen.add(cursor);cursor=int(api.GetWindow(cursor,3) or 0)
        record('restored_above_own_topmost_cover')
        assert api.SendMessageW(int(mini.winId()),WM_NCHITTEST,0,0)==HTTRANSPARENT
        assert api.SendMessageW(int(mini.winId()),WM_MOUSEACTIVATE,0,0)==MA_NOACTIVATE
        record('transparent_and_nonactivating')
        bridge.setPreference('mini',False);pump('disabled')
        assert not mini.isVisible()
        assert not getattr(mini,'_squad_mini_guard').maintenance.isActive()
        if focus_changes:
            raise InterruptedError('External foreground changed; repeat on a quiet desktop')
    except Exception as exc:
        state = 'inconclusive' if isinstance(exc, InterruptedError) else 'failed'
        output.write_text(json.dumps(dict(state=state, error=str(exc), original_foreground=original,
                                         foreground_changes=focus_changes, stages=stages), indent=2), encoding='utf-8')
        raise
    else:
        output.write_text(json.dumps(dict(state='passed',stages=stages,original_foreground=original,
            foreground_changes=focus_changes,models_loaded=False,capture_started=False,game=False,
            device_output=False,OS_input_injected=False,real_game_overlay_verified=False),ensure_ascii=False,indent=2),encoding='utf-8')
    finally:
        mini.hide();underlay.hide();window.hide()
        underlay.deleteLater();window.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
        engine.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
