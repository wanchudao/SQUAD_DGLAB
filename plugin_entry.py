"""Frozen headless DGHub entry. No import path leads through Tkinter."""
import logging
from logging.handlers import RotatingFileHandler
import sys
from squad_v2.config import user_dir

def main():
    from squad_v2.win32 import enable_dpi
    enable_dpi()
    handler=RotatingFileHandler(user_dir('dghub')/'plugin.log',maxBytes=5*1024*1024,backupCount=4,encoding='utf-8')
    logging.basicConfig(level=logging.INFO,handlers=[handler],format='%(asctime)s %(levelname)s %(message)s')
    from squad_v2.logging_utils import RedactingFormatter,event_log
    handler.setFormatter(RedactingFormatter('%(asctime)s %(levelname)s %(message)s'))
    from squad_v2 import VERSION
    event_log('软件','DGHUB插件启动',版本=VERSION)
    try:
        if '--self-check-pure-receiver' in sys.argv:
            from squad_v2.pure_receiver_package_check import main as check_receiver
            check_receiver();return
        if '--self-check-shared-role' in sys.argv:
            from squad_v2.shared_package_check import main as check_shared
            check_shared();return
        if '--self-check-logs' in sys.argv:
            from squad_v2.selfcheck import run_logs
            run_logs('dghub');return
        if '--self-check' in sys.argv:
            from squad_v2.selfcheck import run
            run('dghub');return
        from squad_v2.plugin import run
        run()
    except Exception:
        logging.exception('Plugin stopped with error');raise

if __name__=='__main__':main()
