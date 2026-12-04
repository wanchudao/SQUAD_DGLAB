"""Desktop entry; windowed packaging does not rely on stdout/stderr."""
import sys
import logging
from logging.handlers import RotatingFileHandler
from squad_v2.config import user_dir

def main():
    # The elevated helper must never open the GUI, mutex, model or relay.
    if '--firewall-helper' in sys.argv:
        if len(sys.argv)!=3 or sys.argv[1]!='--firewall-helper':
            raise SystemExit(50)
        from squad_v2.firewall_access import run_helper
        raise SystemExit(run_helper(sys.argv[2]))
    from squad_v2.win32 import enable_dpi
    enable_dpi()
    log=RotatingFileHandler(user_dir()/'desktop.log',maxBytes=5*1024*1024,backupCount=4,encoding='utf-8')
    logging.basicConfig(level=logging.INFO,handlers=[log],format='%(asctime)s %(levelname)s %(message)s')
    from squad_v2.logging_utils import RedactingFormatter,event_log
    log.setFormatter(RedactingFormatter('%(asctime)s %(levelname)s %(message)s'))
    from squad_v2 import VERSION
    event_log('软件','独立版启动',版本=VERSION)
    try:
        if '--self-check-pure-receiver' in sys.argv:
            from squad_v2.pure_receiver_package_check import main as check_receiver
            check_receiver();return
        if '--self-check-shared-role' in sys.argv:
            from squad_v2.shared_package_check import main as check_shared
            check_shared();return
        if '--self-check-logs' in sys.argv:
            from squad_v2.selfcheck import run_logs
            run_logs('desktop');return
        if '--self-check' in sys.argv:
            from squad_v2.selfcheck import run
            run('desktop');return
        import ctypes as C
        from ctypes import wintypes as W
        kernel=C.WinDLL('kernel32',use_last_error=True)
        kernel.CreateMutexW.argtypes=[C.c_void_p,W.BOOL,W.LPCWSTR];kernel.CreateMutexW.restype=W.HANDLE
        instance=kernel.CreateMutexW(None,False,'Local\\SQUAD_DGLAB_Desktop_v2')
        if not instance or C.get_last_error()==183:raise RuntimeError('已有SQUAD桌面版正在运行，请使用现有窗口')
        from squad_v2.gui import run
        run()
    except Exception as e:
        logging.exception('Desktop startup failed')
        if any(arg.startswith('--self-check') for arg in sys.argv):raise
        import tkinter as tk
        from tkinter import messagebox
        root=tk.Tk();root.withdraw();messagebox.showerror('SQUAD启动失败',f'{e}\n日志：{user_dir()}');root.destroy()

if __name__=='__main__':main()
