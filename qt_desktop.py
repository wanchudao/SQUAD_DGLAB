"""Windowed Qt desktop; no browser, no auto-start feedback."""
import ctypes,logging,sys
from logging.handlers import RotatingFileHandler
from squad_v2.config import user_dir

def main():
    if '--firewall-helper' in sys.argv:
        if len(sys.argv)!=3 or sys.argv[1]!='--firewall-helper':raise SystemExit(50)
        from squad_v2.firewall_access import run_helper
        raise SystemExit(run_helper(sys.argv[2]))
    from squad_v2.win32 import enable_dpi
    enable_dpi()
    from squad_v2.logging_utils import RedactingFormatter,event_log
    log=RotatingFileHandler(user_dir()/'desktop.log',maxBytes=5*1024*1024,backupCount=4,encoding='utf-8')
    log.setFormatter(RedactingFormatter('%(asctime)s %(levelname)s %(message)s'))
    logging.basicConfig(level=logging.INFO,handlers=[log])
    from squad_v2 import VERSION
    event_log('软件','Qt桌面版启动',版本=VERSION)
    try:
        if '--self-check-exit' in sys.argv:
            from squad_v2.qt_exit_check import main as check
            check();return
        if '--self-check-overlay-native' in sys.argv:
            from squad_v2.qt_overlay_check import main as check
            check();return
        if '--self-check-shared-role' in sys.argv:
            from squad_v2.shared_package_check import main as check
            check();return
        if '--self-check-pure-receiver' in sys.argv:
            from squad_v2.pure_receiver_package_check import main as check
            check();return
        if '--self-check-vehicle-entry' in sys.argv:
            from squad_v2.vehicle_entry_check import main as check
            check();return
        if '--self-check-qt' in sys.argv or '--self-check' in sys.argv:
            from squad_v2.qt_selfcheck import main as check
            check();return
        from ctypes import wintypes as W
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.CreateMutexW.argtypes=[ctypes.c_void_p,W.BOOL,W.LPCWSTR];kernel.CreateMutexW.restype=W.HANDLE
        instance=kernel.CreateMutexW(None,False,'Local\\SQUAD_DGLAB_Desktop_v2')
        if not instance or ctypes.get_last_error()==183:raise RuntimeError('已有SQUAD桌面版正在运行，请使用现有窗口')
        from squad_v2.qt_runner import run
        raise SystemExit(run())
    except Exception as exc:
        logging.exception('Qt desktop startup failed')
        if any(arg.startswith('--self-check') for arg in sys.argv):raise
        ctypes.windll.user32.MessageBoxW(None,str(exc)+'\n日志：'+str(user_dir()),'SQUAD启动失败',0x10)

if __name__=='__main__':main()
