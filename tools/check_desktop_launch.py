"""Launch the actual desktop minimized with isolated ports; never click Start or pair a device."""
import argparse
import copy
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
import psutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from squad_v2.config import DEFAULTS,save
from squad_v2 import win32
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'reports/v2_build'
parser=argparse.ArgumentParser();parser.add_argument('--exe',type=Path,default=ROOT/'.build/frozen/SQUAD_DGLAB/SQUAD_DGLAB.exe');parser.add_argument('--report-dir',type=Path,default=OUT);args=parser.parse_args();OUT=args.report_dir;OUT.mkdir(parents=True,exist_ok=True)
data=OUT/'desktop_launch_appdata';(data/'desktop').mkdir(parents=True,exist_ok=True)
def port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
cfg=copy.deepcopy(DEFAULTS);cfg.update(relay_port=port(),api_port=port(),window_process='__SQUAD_OFFLINE_CHECK__.exe',lan_ip='192.0.2.1')
save(cfg,data/'desktop/settings.json')
env=os.environ.copy();env['SQUAD_DATA_DIR']=str(data)
for key in ('PYTHONHOME','PYTHONPATH','TCL_LIBRARY','TK_LIBRARY','NODE_OPTIONS','NODE_PATH'):env.pop(key,None)
env['PATH']=os.environ['SystemRoot']+'\\System32;'+os.environ['SystemRoot']
startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW;startup.wShowWindow=7
before=win32.foreground();proc=subprocess.Popen([str(args.exe)],env=env,startupinfo=startup)
result={'game_capture':False,'device_output':False,'errors':[]};children=[]
try:
    deadline=time.monotonic()+20;state=None
    while time.monotonic()<deadline:
        if proc.poll() is not None:raise RuntimeError('Desktop exited during startup')
        try:
            with urlopen(f"http://127.0.0.1:{cfg['api_port']}/dglab/status",timeout=.5) as response:state=json.load(response)
            if state['model_ready']:break
        except OSError:pass
        time.sleep(.1)
    assert state and state['model_ready'] and not state['capture_ready'] and not state['desired_running']
    time.sleep(.4)
    p=psutil.Process(proc.pid);children=p.children(recursive=True)
    node=[c for c in children if c.name().lower()=='node.exe'];assert len(node)==1
    result.update(model_ready=True,private_node_started=True,total_rss_bytes=sum(v.memory_info().rss for v in [p]+children))
    log=(data/'desktop/desktop.log').read_text(encoding='utf-8')
    assert 'ERROR' not in log,'Desktop callback/startup errors in log'
    windows=[w for w in win32.windows() if w['pid']==proc.pid];assert windows
    win32.U.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
    for window in windows:win32.U.PostMessageW(window['hwnd'],0x10,0,0)
    result['exit_code']=proc.wait(15)
    assert result['exit_code']==0
    time.sleep(.2)
    assert not any(c.is_running() for c in node),'Owned Node process did not exit'
    result['foreground_unchanged']=win32.foreground()==before
except Exception as e:result['errors'].append(repr(e))
finally:
    if proc.poll() is None:proc.terminate();proc.wait(5)
    # Only children of this explicitly launched test process are eligible for cleanup.
    for child in children:
        try:
            if child.is_running():child.terminate();child.wait(3)
        except psutil.Error:pass
result['state']='passed' if not result['errors'] else 'failed'
(OUT/'desktop_launch.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False))
if result['errors']:sys.exit(1)
