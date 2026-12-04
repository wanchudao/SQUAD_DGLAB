"""Native WGC check against our own unactivated window only. No game/device test."""
import copy
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from squad_v2 import win32
from squad_v2.config import DEFAULTS
from squad_v2.gui import Desktop
from squad_v2.capture import Capture

win32.enable_dpi();before=win32.foreground();app=Desktop(copy.deepcopy(DEFAULTS));app.withdraw();app.update_idletasks()
U=win32.U;U.GetAncestor.argtypes=[W.HWND,W.UINT];U.GetAncestor.restype=W.HWND
hwnd=int(U.GetAncestor(app.winfo_id(),2))
U.GetWindowLongPtrW.argtypes=[W.HWND,C.c_int];U.GetWindowLongPtrW.restype=C.c_ssize_t
U.SetWindowLongPtrW.argtypes=[W.HWND,C.c_int,C.c_ssize_t];U.SetWindowLongPtrW.restype=C.c_ssize_t
U.SetWindowLongPtrW(hwnd,-20,U.GetWindowLongPtrW(hwnd,-20)|0x08000000)
app.deiconify();app.update();info=win32.window_info(hwnd)
result={'device_output':False,'game_capture':False,'fixture':'our own Tk window','initial_frame':False,'resized_frame':False,'minimized_paused':False,'closed_fatal':False,'errors':[]}
capture=None
try:
    with patch('squad_v2.win32.find_window',return_value=info):capture=Capture(copy.deepcopy(DEFAULTS),17)
    capture.start()
    def wait_size(expected):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            app.update();frame,error=capture.read()
            if frame is not None and frame.pixels.shape[1::-1]==expected and time.monotonic()-frame.timestamp<1:
                assert frame.generation==17;return True
            time.sleep(.01)
        raise RuntimeError('WGC frame timeout: '+str(capture.read()[1]))
    result['initial_frame']=wait_size((1120,760))
    app.geometry('1000x700');app.update();result['resized_frame']=wait_size((1000,700))
    app.iconify();app.update();reason,fatal=capture.valid_target();result['minimized_paused']=bool(reason) and not fatal
    app.destroy();reason,fatal=capture.valid_target();result['closed_fatal']=fatal
except Exception as e:result['errors'].append(repr(e))
finally:
    if capture:
        done=threading.Event()
        def close():
            try:capture.close()
            except Exception as e:result['errors'].append('close: '+repr(e))
            finally:done.set()
        threading.Thread(target=close,daemon=True).start()
        if not done.wait(5):result['errors'].append('capture shutdown timeout')
    try:app.destroy()
    except Exception:pass
result['foreground_unchanged']=before==win32.foreground()
result['state']='passed' if all(result[k] for k in ('initial_frame','resized_frame','minimized_paused','closed_fatal','foreground_unchanged')) and not result['errors'] else 'failed'
(Path(__file__).resolve().parents[1]/'reports/v2_build/native_capture.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False))
if result['state']!='passed':sys.exit(1)
