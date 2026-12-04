"""Native Qt Quick desktop entry. Backend work is never run on the GUI thread."""
import copy,logging,os,sys
from pathlib import Path
from .config import load,resources

PROGRAM_DISPLAY_NAME = 'SQUAD X DGLAB'

def startup_config():
    if '--receive-only' in sys.argv and '--driver-share' in sys.argv:
        raise ValueError('驾驶端与纯接收入口不能同时选择')
    cfg=load()
    if '--receive-only' in sys.argv:
        cfg=copy.deepcopy(cfg)
        cfg.update(operation_mode='vehicle',vehicle_role='gunner',gunner_receive_only=True)
        cfg['vehicle_share']['enabled']=True
    elif '--driver-share' in sys.argv:
        cfg=copy.deepcopy(cfg)
        cfg.update(operation_mode='vehicle',vehicle_role='driver',gunner_receive_only=False,
                   driver_local_personal=False,suppression_enabled=False,suppression_feedback_enabled=False)
        cfg['vehicle_share']['enabled']=True
        cfg['vehicle']['feedback_enabled']=False
    return cfg

def create_application(argv=None):
    os.environ.setdefault('QT_QUICK_CONTROLS_STYLE','Basic')
    from PySide6.QtGui import QGuiApplication, QFont, QFontDatabase, QIcon
    app=QGuiApplication.instance() or QGuiApplication(argv if argv is not None else sys.argv)
    app.setApplicationName('SQUAD DG-LAB');app.setOrganizationName('SQUAD_DGLAB')
    assets = resources() / 'squad_v2/qml/assets'
    app.setWindowIcon(QIcon(str(assets / 'squad_x_dglab_program_icon.png')))
    fallback = assets / 'fonts/NotoSansSC.ttf'
    if not fallback.is_file() or QFontDatabase.addApplicationFont(str(fallback))<0:
        raise RuntimeError('中文界面字体缺失或损坏，请完整解压软件')
    for family in ('Microsoft YaHei UI','Microsoft YaHei','Segoe UI','Consolas'):
        QFont.insertSubstitution(family,'Noto Sans SC')
    ui_font=QFont('Microsoft YaHei UI',10)
    ui_font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
    ui_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(ui_font)
    return app

def create_ui(cfg,*,offline=False,preferences=None,services=None):
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from .qt_bridge import Bridge,LiveImageProvider
    from .qt_preferences import UiPreferences
    provider=LiveImageProvider();preferences=preferences or UiPreferences()
    if not preferences.path.exists():preferences.update('preview',bool(cfg.get('preview',True)))
    bridge=Bridge(cfg,provider,preferences,offline=offline,services=services)
    engine=QQmlApplicationEngine();engine.addImageProvider('live',provider)
    engine.rootContext().setContextProperty('bridge',bridge)
    engine.warnings.connect(lambda warnings:[logging.warning('QML %s',warning.toString()) for warning in warnings])
    engine.load(str(resources()/'squad_v2/qml/Main.qml'))
    if not engine.rootObjects():
        bridge.shutdown()
        bridge.close_blocking()
        raise RuntimeError('新界面资源加载失败，请完整解压软件；旧版本仍可使用')
    from . import VERSION
    window = engine.rootObjects()[0]
    window.setTitle(f'{PROGRAM_DISPLAY_NAME}  {VERSION}')
    window.setIcon(QGuiApplication.windowIcon())
    return engine,bridge,provider,preferences

def exec_ui(app,engine,bridge,provider,preferences):
    """Exit only after backend confirmation; window close vetoes cannot trap quit."""
    from PySide6.QtCore import QCoreApplication,QEvent
    from .logging_utils import event_log
    # Keep owners alive until Qt finishes. Normal close waits for bridge shutdown.
    app._squad_owners=(engine,bridge,provider,preferences)
    def finish_shutdown():
        # Qt.quit() sends another close request, which the QML windows reject.
        # This GUI-thread callback runs only after all services close successfully.
        event_log('软件','后台清理完成，正在退出界面')
        for window in app.allWindows():window.hide()
        app.exit(0)
    bridge.shutdownComplete.connect(finish_shutdown)
    app.aboutToQuit.connect(bridge.shutdown)
    try:return app.exec()
    finally:
        # Also cover abnormal QML quit, not only the window close handler.
        try:
            if hasattr(bridge,'close_blocking'):bridge.close_blocking()
        finally:
            bridge.shutdownComplete.disconnect(finish_shutdown)
            app.aboutToQuit.disconnect(bridge.shutdown)
            for window in app.allWindows():window.hide()
            # Destroy QML while its context/bridge are still alive. Interpreter
            # teardown in the opposite order can leave render resources behind.
            engine.deleteLater()
            QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
            app._squad_owners=()
            event_log('软件','界面资源已释放，程序退出')


def run():
    cfg=startup_config();app=create_application()
    engine,bridge,provider,preferences=create_ui(cfg)
    return exec_ui(app,engine,bridge,provider,preferences)
